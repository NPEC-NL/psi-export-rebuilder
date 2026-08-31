from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from psi_export_rebuilder.packaging.compression import archive_directory, archive_files, extract_all_archives
from psi_export_rebuilder.transforms.tif_chunk import chunk_tiffs, restore_tiffs, is_target_tif
from psi_export_rebuilder.transforms.binary_chunk import chunk_directory, restore_all_binary_chunkstores
from psi_export_rebuilder.utils.progress import log
from psi_export_rebuilder.loaders.vnir_raw import parse_custom_hdr

ROOT_SENSORS = ('ROOT1', 'ROOT2')
ALL_SENSORS = ('FC1', 'FC2', 'ROOT1', 'ROOT2', 'VNIR', 'VNIR2')
SEED_IMAGE_GLOB = 'Seed_*_Side-*.jpg'


def _tree_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for p in path.rglob('*'):
        if p.is_file():
            total += p.stat().st_size
    return total


def _size_summary(before: int, after: int) -> dict[str, Any]:
    saved = before - after
    pct = (saved / before * 100.0) if before > 0 else None
    return {
        'before_size_bytes': before,
        'after_size_bytes': after,
        'saved_bytes': saved,
        'saved_percent': round(pct, 3) if pct is not None else None,
    }


def _remove_empty_dirs(root: Path) -> None:
    for p in sorted((x for x in root.rglob('*') if x.is_dir()), key=lambda q: len(q.parts), reverse=True):
        try:
            next(p.iterdir())
        except StopIteration:
            p.rmdir()
        except Exception:
            pass


def _cleanup_root_measurement_dir(
    measurement_dir: Path,
    *,
    tif_chunk: bool,
    chunk_compressor: str = 'zstd',
    chunk_level: int = 6,
    chunk_prefilter: str = 'shuffle',
    show_progress: bool = True,
    verbose: int = 1,
) -> dict[str, Any]:
    before_size = _tree_size(measurement_dir)
    report: dict[str, Any] = {
        'measurement_dir': str(measurement_dir),
        'unused_removed_files': [],
        'unused_cleanup': _size_summary(0, 0),
        'chunking': _size_summary(0, 0),
        'chunk_index': None,
    }
    if not measurement_dir.exists():
        report.update(_size_summary(0, 0))
        return report

    sensor_root = measurement_dir.parent
    files = [p for p in measurement_dir.rglob('*') if p.is_file()]
    preferred_files = [p for p in files if is_target_tif(p)]
    preferred_set = {p.resolve() for p in preferred_files}
    preferred_size = sum(p.stat().st_size for p in preferred_files)
    report['unused_cleanup'] = _size_summary(before_size, preferred_size)

    if tif_chunk:
        chunk_root = sensor_root / '_chunkstores' / 'Measurement_chunkstore'
        idx = chunk_tiffs(
            user_root=measurement_dir,
            chunk_root=chunk_root,
            compressor=chunk_compressor,
            level=chunk_level,
            prefilter=chunk_prefilter,
            show_progress=show_progress,
            verbose=verbose,
        )
        report['chunk_index'] = str(idx)
        for fp in files:
            if fp.resolve() not in preferred_set:
                report['unused_removed_files'].append(str(fp.relative_to(sensor_root)))
        for p in list(measurement_dir.rglob('*')):
            if not p.is_file():
                continue
            if p.suffix.lower() in {'.tif', '.tiff', '.png'}:
                p.unlink()
        report['chunking'] = _size_summary(preferred_size, _tree_size(sensor_root / '_chunkstores'))
    else:
        originals = {p.name.lower() for p in measurement_dir.rglob('*') if p.is_file() and (p.name.lower().endswith('_original.tif') or p.name.lower().endswith('_original.tiff'))}
        for p in list(measurement_dir.rglob('*')):
            if not p.is_file():
                continue
            name = p.name.lower()
            keep = name.endswith('_original.tif') or name.endswith('_original.tiff')
            if not keep and (name.endswith('_fisheyecorrected.tif') or name.endswith('_fisheyecorrected.tiff')):
                orig_name = re.sub(r'_fisheyecorrected(\.tif|\.tiff)$', lambda m: '_original' + m.group(1), name)
                keep = orig_name not in originals
            if not keep:
                report['unused_removed_files'].append(str(p.relative_to(sensor_root)))
                p.unlink()
        kept_size = _tree_size(measurement_dir)
        report['unused_cleanup'] = _size_summary(before_size, kept_size)
        report['chunking'] = _size_summary(kept_size, kept_size)

    _remove_empty_dirs(measurement_dir)
    if measurement_dir.exists() and not any(measurement_dir.rglob('*')):
        measurement_dir.rmdir()
    after_size = _tree_size(sensor_root / '_chunkstores') + _tree_size(measurement_dir)
    report.update(_size_summary(before_size, after_size))
    return report


def cleanup_hades_tree(
    user_root: Path,
    *,
    tif_chunk: bool = True,
    fc_fimg_chunk: bool = False,
    vnir_bil_chunk: bool = False,
    chunk_compressor: str = 'zstd',
    chunk_level: int = 6,
    chunk_prefilter: str = 'shuffle',
    fc_fimg_prefilter: str = 'shuffle',
    vnir_bil_prefilter: str = 'shuffle',
    show_progress: bool = True,
    verbose: int = 1,
) -> Path:
    user_root = user_root.resolve()
    before_total = _tree_size(user_root)
    report: dict[str, Any] = {
        'root_sensors_processed': [],
        'tif_chunk_enabled': bool(tif_chunk),
        'chunk_compressor': chunk_compressor,
        'chunk_level': int(chunk_level),
        'chunk_prefilter': chunk_prefilter,
        'fc_fimg_chunk_enabled': bool(fc_fimg_chunk),
        'fc_fimg_prefilter': fc_fimg_prefilter,
        'vnir_bil_chunk_enabled': bool(vnir_bil_chunk),
        'vnir_bil_prefilter': vnir_bil_prefilter,
        'fc_chunkstores': [],
        'vnir_chunkstores': [],
        'unused_cleanup_totals': _size_summary(0, 0),
        'chunking_totals': _size_summary(0, 0),
    }
    for sensor in ROOT_SENSORS:
        measurement_dir = user_root / sensor / 'Measurement'
        if measurement_dir.exists():
            log(f'Cleaning {sensor}/Measurement', verbose=verbose, level=1)
            report['root_sensors_processed'].append(
                _cleanup_root_measurement_dir(
                    measurement_dir,
                    tif_chunk=tif_chunk,
                    chunk_compressor=chunk_compressor,
                    chunk_level=chunk_level,
                    chunk_prefilter=chunk_prefilter,
                    show_progress=show_progress,
                    verbose=verbose,
                )
            )

    for sensor in ('FC1', 'FC2'):
        analysis_dir = user_root / sensor / 'Analysis'
        if analysis_dir.exists():
            rep = _chunk_fc_parameter_images(analysis_dir, enable=fc_fimg_chunk, compressor=chunk_compressor, level=chunk_level, prefilter=fc_fimg_prefilter, show_progress=show_progress, verbose=verbose)
            if rep is not None:
                report['fc_chunkstores'].append({'sensor': sensor, **rep})

    for sensor in ('VNIR', 'VNIR2'):
        measurement_dir = user_root / sensor / 'Measurement'
        if measurement_dir.exists():
            rep = _chunk_vnir_measurement(measurement_dir, enable=vnir_bil_chunk, compressor=chunk_compressor, level=chunk_level, prefilter=vnir_bil_prefilter, show_progress=show_progress, verbose=verbose)
            if rep is not None:
                report['vnir_chunkstores'].append({'sensor': sensor, **rep})

    unused_before = sum(int(r.get('unused_cleanup', {}).get('before_size_bytes', 0)) for r in report['root_sensors_processed'])
    unused_after = sum(int(r.get('unused_cleanup', {}).get('after_size_bytes', 0)) for r in report['root_sensors_processed'])
    report['unused_cleanup_totals'] = _size_summary(unused_before, unused_after)
    chunk_before = sum(int(r.get('chunking', {}).get('before_size_bytes', 0)) for r in report['root_sensors_processed'])
    chunk_after = sum(int(r.get('chunking', {}).get('after_size_bytes', 0)) for r in report['root_sensors_processed'])
    chunk_before += sum(int(r.get('before_size_bytes', 0)) for r in report['fc_chunkstores'])
    chunk_after += sum(int(r.get('after_size_bytes', 0)) for r in report['fc_chunkstores'])
    chunk_before += sum(int(r.get('before_size_bytes', 0)) for r in report['vnir_chunkstores'])
    chunk_after += sum(int(r.get('after_size_bytes', 0)) for r in report['vnir_chunkstores'])
    report['chunking_totals'] = _size_summary(chunk_before, chunk_after)

    report.update(_size_summary(before_total, _tree_size(user_root)))
    out = user_root / '_cleanup_report.json'
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return out


def restore_binary_measurements_from_chunkstores(user_root: Path, *, overwrite: bool = False, verbose: int = 1) -> Path:
    user_root = user_root.resolve()
    reports = restore_all_binary_chunkstores(user_root, overwrite=overwrite, verbose=verbose)
    out = user_root / '_binary_chunk_restore_reports.json'
    out.write_text(json.dumps({'reports': [str(p.relative_to(user_root)) for p in reports]}, indent=2), encoding='utf-8')
    return out


def _is_chunk_store_dir(path: Path) -> bool:
    return (path / 'index.jsonl').exists() or ((path / 'objects').exists() and any((path / 'objects').iterdir()))


def _chunk_fc_parameter_images(analysis_dir: Path, *, enable: bool, compressor: str, level: int, prefilter: str, show_progress: bool, verbose: int) -> dict[str, Any] | None:
    src = analysis_dir / 'ParameterImages'
    if not src.exists():
        alt = analysis_dir / 'ParametersImages'
        src = alt if alt.exists() else src
    if not enable or not src.exists():
        return None
    before_size = _tree_size(src)
    dst = analysis_dir / 'ParameterImages_chunkstore'
    def resolver(path: Path) -> tuple[int, str]:
        if path.suffix.lower() == '.fimg':
            return 4, prefilter
        return 1, 'none'
    idx = chunk_directory(source_root=src, chunk_root=dst, resolver=resolver, compressor=compressor, level=level, show_progress=show_progress, verbose=verbose)
    shutil.rmtree(src)
    rep = {'source': str(src), 'chunkstore': str(dst), 'index': str(idx), 'prefilter': prefilter}
    rep.update(_size_summary(before_size, _tree_size(dst)))
    return rep


def _chunk_vnir_measurement(measurement_dir: Path, *, enable: bool, compressor: str, level: int, prefilter: str, show_progress: bool, verbose: int) -> dict[str, Any] | None:
    if not enable or not measurement_dir.exists():
        return None
    before_size = _tree_size(measurement_dir)
    sensor_root = measurement_dir.parent
    dst = sensor_root / '_chunkstores' / 'Measurement_chunkstore'
    def resolver(path: Path) -> tuple[int, str]:
        if path.suffix.lower() == '.bil':
            hdr = path.with_suffix('.hdr')
            try:
                meta = parse_custom_hdr(hdr)
                itemsize = max(1, int(meta['nbits']) // 8)
            except Exception:
                itemsize = 2
            return itemsize, prefilter
        return 1, 'none'
    idx = chunk_directory(source_root=measurement_dir, chunk_root=dst, resolver=resolver, compressor=compressor, level=level, show_progress=show_progress, verbose=verbose)
    shutil.rmtree(measurement_dir)
    rep = {'source': str(measurement_dir), 'chunkstore': str(dst), 'index': str(idx), 'prefilter': prefilter}
    rep.update(_size_summary(before_size, _tree_size(dst)))
    return rep


def compress_hades_tree(
    user_root: Path,
    *,
    zstd_level: int = 18,
    zstd_threads: int = 1,
    max_mem_mb: int | None = None,
    show_progress: bool = True,
    verbose: int = 1,
) -> Path:
    user_root = user_root.resolve()
    before_total = _tree_size(user_root)
    report: dict[str, Any] = {
        'sensor_archives': {},
        'root_archives': {},
        'zstd_level': int(zstd_level),
        'zstd_threads': int(zstd_threads),
        'max_mem_mb': max_mem_mb,
    }

    for sensor in ALL_SENSORS:
        sensor_root = user_root / sensor
        if not sensor_root.exists():
            continue
        sensor_rep: dict[str, Any] = {'measurement': None, 'analysis_subdirs': []}
        chunkstores_dir = sensor_root / '_chunkstores'
        measurement_dir = sensor_root / 'Measurement'
        if chunkstores_dir.exists():
            out = sensor_root / 'Measurement.tar'
            archive_directory(chunkstores_dir, out, compress='none', include_root=True, show_progress=show_progress, verbose=verbose)
            shutil.rmtree(chunkstores_dir)
            sensor_rep['measurement'] = out.name
            if measurement_dir.exists() and not any(measurement_dir.rglob('*')):
                shutil.rmtree(measurement_dir)
        elif measurement_dir.exists():
            out = sensor_root / 'Measurement.tar.zst'
            archive_directory(
                measurement_dir,
                out,
                compress='zstd',
                level=zstd_level,
                include_root=True,
                threads=zstd_threads,
                max_mem_mb=max_mem_mb,
                show_progress=show_progress,
                verbose=verbose,
            )
            shutil.rmtree(measurement_dir)
            sensor_rep['measurement'] = out.name

        analysis_dir = sensor_root / 'Analysis'
        if analysis_dir.exists():
            for child in sorted(analysis_dir.iterdir()):
                if not child.is_dir():
                    continue
                if _is_chunk_store_dir(child):
                    out = analysis_dir / f'{child.name}.tar'
                    archive_directory(child, out, compress='none', include_root=True, show_progress=show_progress, verbose=verbose)
                else:
                    out = analysis_dir / f'{child.name}.tar.zst'
                    archive_directory(
                        child,
                        out,
                        compress='zstd',
                        level=zstd_level,
                        include_root=True,
                        threads=zstd_threads,
                        max_mem_mb=max_mem_mb,
                        show_progress=show_progress,
                        verbose=verbose,
                    )
                shutil.rmtree(child)
                sensor_rep['analysis_subdirs'].append(out.name)
        report['sensor_archives'][sensor] = sensor_rep

    root_txts = sorted([p for p in user_root.iterdir() if p.is_file() and p.suffix.lower() == '.txt'])
    txt_archive = archive_files(
        root_txts,
        user_root,
        user_root / 'ActionProtocols.tar.zst',
        compress='zstd',
        level=zstd_level,
        threads=zstd_threads,
        max_mem_mb=max_mem_mb,
        show_progress=show_progress,
        verbose=verbose,
    )
    if txt_archive:
        for p in root_txts:
            p.unlink()
        report['root_archives']['action_protocols'] = txt_archive.name

    seed_images = sorted(user_root.glob(SEED_IMAGE_GLOB))
    seed_archive = archive_files(
        seed_images,
        user_root,
        user_root / 'SeedImages.tar.zst',
        compress='zstd',
        level=zstd_level,
        threads=zstd_threads,
        max_mem_mb=max_mem_mb,
        show_progress=show_progress,
        verbose=verbose,
    )
    if seed_archive:
        for p in seed_images:
            p.unlink()
        report['root_archives']['seed_images'] = seed_archive.name

    trayprofiles_dir = user_root / 'TrayProfiles'
    if trayprofiles_dir.exists():
        out = user_root / 'TrayProfiles.tar.zst'
        archive_directory(
            trayprofiles_dir,
            out,
            compress='zstd',
            level=zstd_level,
            include_root=True,
            threads=zstd_threads,
            max_mem_mb=max_mem_mb,
            show_progress=show_progress,
            verbose=verbose,
        )
        shutil.rmtree(trayprofiles_dir)
        report['root_archives']['trayprofiles'] = out.name

    report.update(_size_summary(before_total, _tree_size(user_root)))
    out = user_root / '_compression_report.json'
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return out


def decompress_hades_tree(user_root: Path, *, remove_archives: bool = False, verbose: int = 1) -> Path:
    user_root = user_root.resolve()
    extracted = extract_all_archives(user_root, remove_archives=remove_archives, verbose=verbose)
    out = user_root / '_decompression_report.json'
    out.write_text(json.dumps({'extracted': [str(p.relative_to(user_root)) for p in extracted]}, indent=2), encoding='utf-8')
    return out


def restore_root_measurements_from_chunkstores(user_root: Path, *, overwrite: bool = False, verbose: int = 1) -> Path:
    user_root = user_root.resolve()
    report: dict[str, Any] = {'restored': []}
    for sensor in ROOT_SENSORS:
        sensor_root = user_root / sensor
        chunkstores_root = sensor_root / '_chunkstores'
        if not chunkstores_root.exists():
            continue
        for chunk_store in sorted(chunkstores_root.iterdir()):
            if not chunk_store.is_dir():
                continue
            if not (chunk_store / 'index.jsonl').exists():
                continue
            log(f'Restoring TIFFs from {chunk_store}', verbose=verbose, level=1)
            res = restore_tiffs(chunk_root=chunk_store, restore_root=sensor_root / 'Measurement', overwrite=overwrite)
            report['restored'].append({'sensor': sensor, 'chunk_store': str(chunk_store.relative_to(user_root)), **res})
    out = user_root / '_chunk_restore_report.json'
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return out
