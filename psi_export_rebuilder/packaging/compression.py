from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Optional

from psi_export_rebuilder.utils.progress import log, progress_bar

try:
    import zstandard as zstd  # type: ignore
except Exception:  # pragma: no cover - exercised via fallback path in container
    zstd = None


def _iter_archives(root: Path) -> Iterator[Path]:
    for p in root.rglob('*'):
        if not p.is_file():
            continue
        name = p.name.lower()
        if name.endswith('.tar') or name.endswith('.tar.zst'):
            yield p


@dataclass
class CompressionOptions:
    compress: str = 'zstd'
    level: int = 18
    threads: int = 1
    max_mem_mb: Optional[int] = None
    show_progress: bool = True
    verbose: int = 1


def _estimated_zstd_mem_mb(level: int, threads: int) -> int:
    # Soft guard only. Based on public zstd guidance that higher levels use more memory,
    # and a published `--ultra -22` example around ~3 GB on a benchmark.
    base = {1: 64, 3: 96, 6: 128, 9: 192, 12: 256, 15: 384, 18: 512, 19: 1024, 20: 1536, 21: 2048, 22: 3072}
    keys = sorted(base)
    eff = min(max(int(level), keys[0]), keys[-1])
    chosen = next(v for k, v in sorted(base.items()) if eff <= k)
    return chosen * max(1, int(threads))


def _apply_soft_memory_guard(options: CompressionOptions) -> CompressionOptions:
    if options.compress != 'zstd' or not options.max_mem_mb:
        return options
    level = int(options.level)
    while level > 1 and _estimated_zstd_mem_mb(level, options.threads) > int(options.max_mem_mb):
        level -= 1
    if level != int(options.level):
        log(
            f'Lowering zstd level from {options.level} to {level} to respect soft memory budget {options.max_mem_mb} MB',
            verbose=options.verbose,
            level=1,
        )
        options = CompressionOptions(
            compress=options.compress,
            level=level,
            threads=options.threads,
            max_mem_mb=options.max_mem_mb,
            show_progress=options.show_progress,
            verbose=options.verbose,
        )
    return options


def _iter_fs_entries(src_dir: Path, *, include_root: bool = True) -> list[tuple[Path, str]]:
    src_dir = src_dir.resolve()
    entries: list[tuple[Path, str]] = []
    base_arc = src_dir.name if include_root else ''
    entries.append((src_dir, base_arc or '.'))
    for dirpath, dirnames, filenames in os.walk(src_dir):
        dpath = Path(dirpath)
        rel = dpath.relative_to(src_dir)
        for name in sorted(dirnames):
            p = dpath / name
            arc = f'{base_arc}/{rel / name}' if base_arc and str(rel) != '.' else (f'{base_arc}/{name}' if base_arc else str(rel / name))
            entries.append((p, arc.replace('\\', '/')))
        for name in sorted(filenames):
            p = dpath / name
            arc = f'{base_arc}/{rel / name}' if base_arc and str(rel) != '.' else (f'{base_arc}/{name}' if base_arc else str(rel / name))
            entries.append((p, arc.replace('\\', '/')))
    return entries


def _total_file_bytes(entries: Iterable[tuple[Path, str]]) -> int:
    total = 0
    for p, _ in entries:
        if p.is_file():
            try:
                total += p.stat().st_size
            except Exception:
                pass
    return total


def _write_tar_from_entries(tf: tarfile.TarFile, entries: list[tuple[Path, str]], *, show_progress: bool, verbose: int, desc: str) -> None:
    total_bytes = _total_file_bytes(entries)
    with progress_bar(enabled=show_progress, verbose=verbose, desc=desc, total_bytes=total_bytes) as pb:
        for p, arc in entries:
            tf.add(p, arcname=arc, recursive=False)
            if p.is_file():
                try:
                    pb.update(p.stat().st_size)
                except Exception:
                    pb.update(1)


def _archive_to_temp_tar(src_dir: Path, *, include_root: bool = True, show_progress: bool = True, verbose: int = 1) -> Path:
    tmp = tempfile.NamedTemporaryFile(suffix='.tar', delete=False)
    tmp.close()
    tar_path = Path(tmp.name)
    entries = _iter_fs_entries(src_dir, include_root=include_root)
    with tarfile.open(tar_path, 'w') as tf:
        _write_tar_from_entries(tf, entries, show_progress=show_progress, verbose=verbose, desc=f'Tarring {src_dir.name}')
    return tar_path


def archive_directory(src_dir: Path, out_path: Path, *, compress: str = 'zstd', level: int = 18, include_root: bool = True, threads: int = 1, max_mem_mb: Optional[int] = None, show_progress: bool = True, verbose: int = 1) -> Path:
    src_dir = src_dir.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    options = _apply_soft_memory_guard(CompressionOptions(compress=compress, level=level, threads=threads, max_mem_mb=max_mem_mb, show_progress=show_progress, verbose=verbose))
    entries = _iter_fs_entries(src_dir, include_root=include_root)
    if options.compress == 'none':
        with tarfile.open(out_path, 'w') as tf:
            _write_tar_from_entries(tf, entries, show_progress=options.show_progress, verbose=options.verbose, desc=f'Tarring {src_dir.name}')
        return out_path

    if options.compress != 'zstd':
        raise ValueError(f'Unsupported compression: {options.compress}')

    if zstd is not None:
        log(f'Compressing {src_dir.name} -> {out_path.name} (zstd level={options.level}, threads={options.threads})', verbose=options.verbose, level=1)
        cctx = zstd.ZstdCompressor(level=options.level, threads=max(0, int(options.threads)))
        with out_path.open('wb') as raw_out:
            with cctx.stream_writer(raw_out) as zfh:
                with tarfile.open(fileobj=zfh, mode='w|') as tf:
                    _write_tar_from_entries(tf, entries, show_progress=options.show_progress, verbose=options.verbose, desc=f'Compressing {src_dir.name}')
        return out_path

    tar_path = _archive_to_temp_tar(src_dir, include_root=include_root, show_progress=options.show_progress, verbose=options.verbose)
    try:
        cmd = ['zstd', f'-{int(options.level)}']
        if int(options.level) > 19:
            cmd.append('--ultra')
        cmd.extend([f'-T{max(1, int(options.threads))}', '-q', '-f', str(tar_path), '-o', str(out_path)])
        log('Running: ' + ' '.join(cmd), verbose=options.verbose, level=2)
        subprocess.run(cmd, check=True)
    finally:
        tar_path.unlink(missing_ok=True)
    return out_path


def archive_files(files: Iterable[Path], root_dir: Path, out_path: Path, *, compress: str = 'zstd', level: int = 18, threads: int = 1, max_mem_mb: Optional[int] = None, show_progress: bool = True, verbose: int = 1) -> Path | None:
    files = [p.resolve() for p in files if p.exists() and p.is_file()]
    if not files:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    options = _apply_soft_memory_guard(CompressionOptions(compress=compress, level=level, threads=threads, max_mem_mb=max_mem_mb, show_progress=show_progress, verbose=verbose))
    entries = [(p, p.relative_to(root_dir).as_posix()) for p in files]

    if options.compress == 'none':
        with tarfile.open(out_path, 'w') as tf:
            _write_tar_from_entries(tf, entries, show_progress=options.show_progress, verbose=options.verbose, desc=f'Tarring {out_path.name}')
        return out_path

    if options.compress != 'zstd':
        raise ValueError(f'Unsupported compression: {options.compress}')

    if zstd is not None:
        log(f'Compressing {out_path.name} (zstd level={options.level}, threads={options.threads})', verbose=options.verbose, level=1)
        cctx = zstd.ZstdCompressor(level=options.level, threads=max(0, int(options.threads)))
        with out_path.open('wb') as raw_out:
            with cctx.stream_writer(raw_out) as zfh:
                with tarfile.open(fileobj=zfh, mode='w|') as tf:
                    _write_tar_from_entries(tf, entries, show_progress=options.show_progress, verbose=options.verbose, desc=f'Compressing {out_path.name}')
        return out_path

    tmp = tempfile.NamedTemporaryFile(suffix='.tar', delete=False)
    tmp.close()
    tar_path = Path(tmp.name)
    try:
        with tarfile.open(tar_path, 'w') as tf:
            _write_tar_from_entries(tf, entries, show_progress=options.show_progress, verbose=options.verbose, desc=f'Tarring {out_path.name}')
        cmd = ['zstd', f'-{int(options.level)}']
        if int(options.level) > 19:
            cmd.append('--ultra')
        cmd.extend([f'-T{max(1, int(options.threads))}', '-q', '-f', str(tar_path), '-o', str(out_path)])
        log('Running: ' + ' '.join(cmd), verbose=options.verbose, level=2)
        subprocess.run(cmd, check=True)
    finally:
        tar_path.unlink(missing_ok=True)
    return out_path


def extract_archive(archive_path: Path, dest_dir: Path, *, verbose: int = 1) -> Path:
    archive_path = archive_path.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    lower = archive_path.name.lower()
    if lower.endswith('.tar'):
        with tarfile.open(archive_path, 'r') as tf:
            try:
                tf.extractall(dest_dir, filter='data')
            except TypeError:
                tf.extractall(dest_dir)
        return dest_dir
    if lower.endswith('.tar.zst'):
        if zstd is not None:
            dctx = zstd.ZstdDecompressor()
            with archive_path.open('rb') as raw_in:
                with dctx.stream_reader(raw_in) as reader:
                    with tarfile.open(fileobj=reader, mode='r|') as tf:
                        try:
                            tf.extractall(dest_dir, filter='data')
                        except TypeError:
                            tf.extractall(dest_dir)
            return dest_dir
        tmp = tempfile.NamedTemporaryFile(suffix='.tar', delete=False)
        tmp.close()
        tar_path = Path(tmp.name)
        try:
            subprocess.run(['zstd', '-d', '-q', '-f', str(archive_path), '-o', str(tar_path)], check=True)
            with tarfile.open(tar_path, 'r') as tf:
                try:
                    tf.extractall(dest_dir, filter='data')
                except TypeError:
                    tf.extractall(dest_dir)
        finally:
            tar_path.unlink(missing_ok=True)
        return dest_dir
    raise ValueError(f'Unsupported archive: {archive_path}')


def extract_all_archives(root: Path, *, remove_archives: bool = False, verbose: int = 1) -> list[Path]:
    extracted: list[Path] = []
    archives = sorted(_iter_archives(root), key=lambda p: (len(p.parts), str(p)))
    for arc in archives:
        log(f'Extracting {arc.name}', verbose=verbose, level=1)
        extract_archive(arc, arc.parent, verbose=verbose)
        extracted.append(arc)
        if remove_archives:
            arc.unlink()
    return extracted
