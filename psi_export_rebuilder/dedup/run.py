from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from psi_export_rebuilder.indexing.hash import hash_file_bytes
from psi_export_rebuilder.utils.progress import iter_with_progress, progress_bar


def _iter_files(root: Path) -> Iterable[Path]:
    for p in root.rglob('*'):
        if p.is_file():
            yield p


def dedup_tree(
    source_root: Path,
    out_dir: Path,
    *,
    algo: str = 'sha256',
    keep_k: int = 2,
    include_patterns: Optional[List[str]] = None,
    exclude_patterns: Optional[List[str]] = None,
    compression: str = 'none',
    verbose: int = 1,
) -> Dict[str, Path]:
    """Deduplicate duplicate files in-place.

    The logical /data tree remains the primary dataset. For duplicate groups larger
    than keep_k, the first keep_k files are kept and later duplicates are removed.
    A restore manifest records how removed files can be recreated from canonical
    kept copies.
    """
    source_root = source_root.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    include_patterns = include_patterns or []
    exclude_patterns = exclude_patterns or []
    keep_k = max(int(keep_k), 1)

    groups: Dict[str, List[Tuple[Path, str, int]]] = {}
    total_bytes = 0
    files = list(_iter_files(source_root))
    for p in iter_with_progress(files, enabled=True, verbose=verbose, desc='Dedup hashing', unit='file', total=len(files)):
        rel = str(p.relative_to(source_root)).replace('\\', '/')
        if include_patterns and not any(s in rel for s in include_patterns):
            continue
        if exclude_patterns and any(s in rel for s in exclude_patterns):
            continue
        sz = p.stat().st_size
        total_bytes += sz
        digest = hash_file_bytes(p, algo=algo)
        groups.setdefault(digest, []).append((p, rel, sz))

    duplicate_group_count = 0
    removed_count = 0
    removed_bytes = 0
    removed_rows: List[Tuple[str, str, int, str]] = []

    with progress_bar(enabled=True, verbose=verbose, desc='Dedup pruning', unit='group', total=len(groups)) as pb:
        for digest, items in groups.items():
            items_sorted = sorted(items, key=lambda t: t[1])
            if len(items_sorted) > keep_k:
                duplicate_group_count += 1
                kept_rels = [rel for _, rel, _ in items_sorted[:keep_k]]
                for i, (p, rel, sz) in enumerate(items_sorted[keep_k:]):
                    canonical_rel = kept_rels[i % len(kept_rels)]
                    if p.exists():
                        p.unlink()
                    removed_rows.append((rel, canonical_rel, sz, digest))
                    removed_count += 1
                    removed_bytes += sz
            pb.update(1)

    dedup_map = out_dir / 'dedup_map.tsv'
    with dedup_map.open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, delimiter='\t')
        writer.writerow(['removed_logical_path', 'canonical_logical_path', 'size_bytes', 'digest'])
        for row in removed_rows:
            writer.writerow(row)

    deduped_bytes = 0
    deduped_file_count = 0
    for p in _iter_files(source_root):
        deduped_file_count += 1
        try:
            deduped_bytes += p.stat().st_size
        except OSError:
            pass

    report = {
        'source_root': str(source_root),
        'algo': algo,
        'compression': compression,
        'keep_k': keep_k,
        'file_count_before': len(files),
        'file_count_after': deduped_file_count,
        'total_input_bytes': total_bytes,
        'stored_bytes': deduped_bytes,
        'saved_bytes': removed_bytes,
        'saved_percent': round((removed_bytes / total_bytes * 100.0), 3) if total_bytes else None,
        'removed_duplicate_count': removed_count,
        'duplicate_group_count': duplicate_group_count,
    }
    report_path = out_dir / 'dedup_report.json'
    report_path.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return {'dedup_map': dedup_map, 'dedup_report': report_path}
