from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional
import csv

from psi_export_rebuilder.backup.regen import _load_mapping_entries, _parse_convert_report_requested_files
from psi_export_rebuilder.qc.convert_report import qc_convert_report_consistency


@dataclass
class RegenTreeReport:
    convert_report_xml: str
    source_tree: str
    out_backup: str
    convert_report_copied: bool
    requested_file_count: int
    copied_file_count: int
    missing_equivalence_count: int
    missing_source_count: int
    missing_equivalence: list[str]
    missing_source: list[str]
    note: str


def _read_dedup_map(path: Optional[Path]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if path is None or not path.exists():
        return out
    with path.open('r', encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            removed = (row.get('removed_logical_path') or '').replace('\\', '/')
            canonical = (row.get('canonical_logical_path') or '').replace('\\', '/')
            if removed and canonical:
                out[removed] = canonical
    return out


def regen_backup_from_tree(
    *,
    convert_report_xml: Path | None = None,
    original_backup_root: Path | None = None,
    source_tree_root: Path,
    mapping_json: Path,
    out_backup_root: Path,
    link_mode: str = 'copy',
    qc_out_dir: Optional[Path] = None,
    dedup_manifest_dir: Optional[Path] = None,
) -> Path:
    if convert_report_xml is None:
        if original_backup_root is None:
            raise ValueError('Either convert_report_xml or original_backup_root must be provided')
        convert_report_xml = Path(original_backup_root).resolve() / 'convertReport.xml'
    convert_report_xml = Path(convert_report_xml).resolve()
    source_tree_root = source_tree_root.resolve()
    out_backup_root = out_backup_root.resolve()
    alias_map = _read_dedup_map((dedup_manifest_dir / 'dedup_map.tsv') if dedup_manifest_dir else None)

    convert_report = convert_report_xml
    if not convert_report.exists():
        raise FileNotFoundError(f'convertReport.xml not found: {convert_report_xml}')

    out_backup_root.mkdir(parents=True, exist_ok=True)
    (out_backup_root / 'BackupedFiles').mkdir(parents=True, exist_ok=True)
    shutil.copy2(convert_report, out_backup_root / 'convertReport.xml')

    backup_to_user: Dict[str, str] = _load_mapping_entries(mapping_json)
    requested_count, requested_files = _parse_convert_report_requested_files(convert_report)

    missing_equivalence: list[str] = []
    missing_source: list[str] = []
    copied = 0

    def _materialize(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            return
        if link_mode == 'copy':
            shutil.copy2(src, dst)
        elif link_mode == 'hardlink':
            import os
            os.link(src, dst)
        elif link_mode == 'symlink':
            import os
            os.symlink(src, dst)
        else:
            raise ValueError(f'Unsupported link_mode: {link_mode}')

    for backup_name in requested_files:
        user_rel = backup_to_user.get(backup_name)
        if not user_rel:
            missing_equivalence.append(backup_name)
            continue
        src = source_tree_root / user_rel
        if not src.exists():
            alt = alias_map.get(user_rel)
            src = source_tree_root / alt if alt else src
        if not src.exists():
            missing_source.append(backup_name)
            continue
        _materialize(src, out_backup_root / 'BackupedFiles' / backup_name)
        copied += 1

    report = RegenTreeReport(
        convert_report_xml=str(convert_report_xml),
        source_tree=str(source_tree_root),
        out_backup=str(out_backup_root),
        convert_report_copied=True,
        requested_file_count=requested_count,
        copied_file_count=copied,
        missing_equivalence_count=len(missing_equivalence),
        missing_source_count=len(missing_source),
        missing_equivalence=sorted(missing_equivalence),
        missing_source=sorted(missing_source),
        note='BackupedFiles were reconstructed from a decompressed dataset tree using mapping.json and dedup_map.tsv where needed.',
    )

    out_report = out_backup_root / 'regen_report.json'
    out_report.write_text(json.dumps(report.__dict__, indent=2), encoding='utf-8')

    qc_dir = qc_out_dir if qc_out_dir is not None else out_backup_root
    qc_convert_report_consistency(
        convert_report_xml=out_backup_root / 'convertReport.xml',
        backupedfiles_dir=out_backup_root / 'BackupedFiles',
        out_path=qc_dir / 'qc_convert_report_consistency.json',
    )
    return out_report
