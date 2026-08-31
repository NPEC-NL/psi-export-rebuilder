from __future__ import annotations

import csv
import json
import os
import shutil
from pathlib import Path
from typing import Dict, Tuple


def _resolve_layout(root: Path) -> Tuple[Path, Path]:
    root = root.resolve()
    if (root / 'reports' / 'dedup' / 'dedup_map.tsv').exists() and (root / 'data').exists():
        return root / 'data', root / 'reports' / 'dedup'
    if (root / 'dedup_map.tsv').exists():
        source_root = root.parent.parent / 'data'
        if source_root.exists():
            return source_root, root
    raise FileNotFoundError(f'Could not resolve dedup layout under {root}')


def _materialize(src: Path, dst: Path, mode: str) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return 'skipped'
    if mode == 'copy':
        shutil.copy2(src, dst)
        return 'copy'
    if mode == 'hardlink':
        os.link(src, dst)
        return 'hardlink'
    if mode == 'symlink':
        os.symlink(src, dst)
        return 'symlink'
    if mode == 'auto':
        try:
            os.link(src, dst)
            return 'hardlink'
        except Exception:
            try:
                os.symlink(src, dst)
                return 'symlink'
            except Exception:
                shutil.copy2(src, dst)
                return 'copy'
    raise ValueError(f'Unsupported restore mode: {mode}')


def restore_dedup_tree(*, dedup_root: Path, restore_root: Path, mode: str = 'auto') -> Path:
    source_root, manifest_root = _resolve_layout(dedup_root)
    restore_root = restore_root.resolve()
    restore_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_root, restore_root, dirs_exist_ok=True)

    dedup_map = manifest_root / 'dedup_map.tsv'
    counts: Dict[str, int] = {'copy': 0, 'hardlink': 0, 'symlink': 0, 'skipped': 0, 'missing_canonical': 0}
    restored = 0
    with dedup_map.open('r', encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            removed_rel = (row.get('removed_logical_path') or '').replace('\\', '/')
            canonical_rel = (row.get('canonical_logical_path') or '').replace('\\', '/')
            if not removed_rel or not canonical_rel:
                continue
            src = restore_root / canonical_rel
            if not src.exists():
                counts['missing_canonical'] += 1
                continue
            dst = restore_root / removed_rel
            how = _materialize(src, dst, mode)
            counts[how] = counts.get(how, 0) + 1
            restored += 1

    report = {
        'source_root': str(source_root),
        'manifest_root': str(manifest_root),
        'restore_root': str(restore_root),
        'restored_entries': restored,
        'counts': counts,
    }
    out = restore_root / 'dedup_restore_report.json'
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return out
