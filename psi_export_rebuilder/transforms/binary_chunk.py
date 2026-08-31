from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Callable, Any

from psi_export_rebuilder.transforms.tif_chunk import _apply_prefilter, _invert_prefilter, _make_compressor, _hash_ctor
from psi_export_rebuilder.utils.progress import progress_bar, log

ChunkResolver = Callable[[Path], tuple[int, str]]


@dataclass
class BinaryChunkStoreReport:
    source_root: str
    chunk_root: str
    file_count: int
    chunk_count: int
    object_count: int
    chunk_size: int
    compressor: str
    level: int


def _default_resolver(path: Path) -> tuple[int, str]:
    return 1, 'none'


def chunk_directory(
    *,
    source_root: Path,
    chunk_root: Path,
    resolver: ChunkResolver | None = None,
    chunk_size: int = 4 * 1024 * 1024,
    compressor: str = 'zstd',
    level: int = 6,
    hash_algo: str = 'sha256',
    show_progress: bool = True,
    verbose: int = 1,
) -> Path:
    source_root = source_root.resolve()
    chunk_root = chunk_root.resolve()
    if not source_root.exists():
        raise FileNotFoundError(source_root)
    resolver = resolver or _default_resolver
    chunk_root.mkdir(parents=True, exist_ok=True)
    objects_dir = chunk_root / 'objects'
    objects_dir.mkdir(parents=True, exist_ok=True)
    index_path = chunk_root / 'index.jsonl'
    c_name, compress_fn, _ = _make_compressor(compressor, level)

    files = sorted([p for p in source_root.rglob('*') if p.is_file()])
    total_bytes = sum(p.stat().st_size for p in files)
    chunk_count = 0
    object_count = 0
    with index_path.open('w', encoding='utf-8') as out, progress_bar(
        enabled=show_progress,
        verbose=verbose,
        desc=f'Chunking {source_root.name}',
        total_bytes=total_bytes,
    ) as pb:
        for path in files:
            itemsize, prefilter = resolver(path)
            rel = path.relative_to(source_root).as_posix()
            entry: dict[str, Any] = {
                'relative_path': rel,
                'size_bytes': path.stat().st_size,
                'itemsize': int(itemsize),
                'prefilter': str(prefilter),
                'compressor': c_name,
                'chunk_size': int(chunk_size),
                'chunks': [],
            }
            with path.open('rb') as fh:
                while True:
                    raw = fh.read(chunk_size)
                    if not raw:
                        break
                    transformed = _apply_prefilter(raw, prefilter, int(itemsize)) if itemsize > 1 or prefilter != 'none' else raw
                    comp = compress_fn(transformed)
                    h = _hash_ctor(hash_algo)
                    h.update(comp)
                    key = h.hexdigest()
                    obj = objects_dir / key
                    if not obj.exists():
                        obj.write_bytes(comp)
                        object_count += 1
                    entry['chunks'].append({'object': key, 'raw_nbytes': len(raw), 'comp_nbytes': len(comp)})
                    chunk_count += 1
                    pb.update(len(raw))
            out.write(json.dumps(entry) + '\n')

    report = BinaryChunkStoreReport(
        source_root=str(source_root),
        chunk_root=str(chunk_root),
        file_count=len(files),
        chunk_count=chunk_count,
        object_count=object_count,
        chunk_size=int(chunk_size),
        compressor=c_name,
        level=int(level),
    )
    (chunk_root / 'report.json').write_text(json.dumps(asdict(report), indent=2), encoding='utf-8')
    log(f'Chunked {len(files)} files into {chunk_root}', verbose=verbose, level=1)
    return index_path


def restore_chunk_directory(*, chunk_root: Path, restore_root: Path, overwrite: bool = False, verbose: int = 1) -> Path:
    chunk_root = chunk_root.resolve()
    restore_root = restore_root.resolve()
    index_path = chunk_root / 'index.jsonl'
    objects_dir = chunk_root / 'objects'
    if not index_path.exists():
        raise FileNotFoundError(index_path)
    if not objects_dir.exists():
        raise FileNotFoundError(objects_dir)

    restored = 0
    with index_path.open('r', encoding='utf-8') as fh:
        for line in fh:
            if not line.strip():
                continue
            entry = json.loads(line)
            _, _, decompress_fn = _make_compressor(entry['compressor'], 1)
            rel = entry['relative_path']
            out_path = restore_root / rel
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if out_path.exists() and not overwrite:
                continue
            with out_path.open('wb') as out:
                for ch in entry['chunks']:
                    comp = (objects_dir / ch['object']).read_bytes()
                    transformed = decompress_fn(comp)
                    raw = _invert_prefilter(transformed, entry.get('prefilter', 'none'), int(entry.get('itemsize', 1)))
                    if len(raw) != int(ch['raw_nbytes']):
                        raw = raw[: int(ch['raw_nbytes'])]
                    out.write(raw)
            restored += 1
    report = {'chunk_root': str(chunk_root), 'restore_root': str(restore_root), 'restored_files': restored}
    out = restore_root / '_binary_chunk_restore_report.json'
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    log(f'Restored {restored} files from {chunk_root}', verbose=verbose, level=1)
    return out


def restore_all_binary_chunkstores(root: Path, *, overwrite: bool = False, verbose: int = 1) -> list[Path]:
    root = root.resolve()
    reports: list[Path] = []
    for idx in sorted(root.rglob('index.jsonl')):
        chunk_root = idx.parent
        if not (chunk_root / 'objects').exists():
            continue
        # Skip TIFF chunkstores; they have different schema and are handled elsewhere.
        try:
            first = idx.read_text(encoding='utf-8').splitlines()[0]
        except Exception:
            continue
        if 'relative_path' not in first:
            continue
        parent = chunk_root.parent
        target = parent
        source_name = None
        report_path = chunk_root / 'report.json'
        if report_path.exists():
            try:
                payload = json.loads(report_path.read_text(encoding='utf-8'))
                src_root = payload.get('source_root')
                if src_root:
                    source_name = Path(src_root).name
            except Exception:
                source_name = None
        if chunk_root.name == 'Measurement_chunkstore' and parent.name == '_chunkstores':
            target = parent.parent / (source_name or 'Measurement')
        elif chunk_root.name.endswith('_chunkstore'):
            target = parent / (source_name or chunk_root.name.removesuffix('_chunkstore'))
        reports.append(restore_chunk_directory(chunk_root=chunk_root, restore_root=target, overwrite=overwrite, verbose=verbose))
    return reports
