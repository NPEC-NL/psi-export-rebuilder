"""Regenerate named vendor backup files from a readable, trusted source tree.

The guided B workflow can consume its own disposable preparation with ``move``.
User-supplied source trees continue to default to independent copies. A saved
plan and output digests make interrupted materialization resumable.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
from collections import Counter
from pathlib import Path
from typing import Dict, Optional

from .regen import _load_mapping_entries, _parse_convert_report_requested_files
from psi_export_rebuilder.packaging.restore_plain import _relative, _inside, _sha256, _write_json
from psi_export_rebuilder.qc.convert_report import qc_convert_report_consistency


def _read_dedup_map(path: Optional[Path]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if path is None or not path.exists():
        return out
    with path.open('r', encoding='utf-8-sig', newline='') as handle:
        for row in csv.DictReader(handle, delimiter='\t'):
            removed = (row.get('removed_logical_path') or '').replace('\\', '/')
            canonical = (row.get('canonical_logical_path') or '').replace('\\', '/')
            if removed and canonical:
                out[_relative(removed).as_posix()] = _relative(canonical).as_posix()
    return out


def regen_backup_from_tree(
    *, convert_report_xml: Path | None = None, original_backup_root: Path | None = None,
    source_tree_root: Path, mapping_json: Path, out_backup_root: Path,
    link_mode: str = 'copy', qc_out_dir: Optional[Path] = None,
    dedup_manifest_dir: Optional[Path] = None, consume_source: bool = False,
    strict: bool = False, extra_backup_root: Path | None = None,
) -> Path:
    """Write a backup and return its report.

    ``move`` is opt-in and requires ``consume_source=True``. Only B's privately
    owned disposable working data should use it. Repeated source references are
    copied until the last one, which is moved. There are no dangling links or
    hardlinks to the original source. Other modes preserve the low-level API.
    """
    if link_mode not in {'copy', 'hardlink', 'symlink', 'move'}:
        raise ValueError(f'Unsupported materialization mode: {link_mode}')
    if link_mode == 'move' and not consume_source:
        raise ValueError('move requires explicit consume_source=True for disposable working data')
    if convert_report_xml is None:
        if original_backup_root is None:
            raise ValueError('Either convert_report_xml or original_backup_root must be provided')
        convert_report_xml = Path(original_backup_root) / 'convertReport.xml'
    convert = Path(convert_report_xml).resolve()
    mapping_json = Path(mapping_json).resolve()
    source = Path(source_tree_root).resolve()
    output = Path(out_backup_root).resolve()
    extra = Path(extra_backup_root).resolve() if extra_backup_root else None
    if _inside(source, output) or _inside(output, source):
        # B places _prepared beside BackupedFiles but under its private stage;
        # its source tree is under output/_prepared/data, so permit only the
        # explicitly consuming private-workspace call.
        if not (consume_source and _inside(output, source) and source != output):
            raise ValueError('Source tree and backup output must be disjoint')
    if not convert.is_file() or not mapping_json.is_file():
        raise FileNotFoundError('Trusted convertReport.xml and mapping.json must both exist')
    alias_map = _read_dedup_map(dedup_manifest_dir / 'dedup_map.tsv' if dedup_manifest_dir else None)
    requested_count, requested = _parse_convert_report_requested_files(convert)
    if len(set(requested)) != len(requested):
        raise ValueError('convertReport.xml repeats local backup filenames')
    names = set()
    for name in requested:
        rel = _relative(name)
        if len(rel.parts) != 1:
            raise ValueError(f'Backup local filename must be a single filename: {name}')
        if name.casefold() in names:
            raise ValueError('Case-colliding backup filenames are not supported')
        names.add(name.casefold())
    mapping = _load_mapping_entries(mapping_json)
    for value in mapping.values():
        _relative(value)
    identity = {'source': str(source), 'mapping_sha256': _sha256(mapping_json),
                'convert_report_sha256': _sha256(convert), 'mode': link_mode,
                'extra_source': str(extra) if extra else None}
    plan_path = output / 'regeneration_plan.json'
    if plan_path.is_file():
        plan = json.loads(plan_path.read_text(encoding='utf-8'))
        if plan.get('schema') != 'psi-backup-plan/1' or plan.get('identity') != identity:
            raise ValueError('Existing regeneration plan belongs to different inputs or settings')
    else:
        records = []
        missing_equivalence = []
        missing_source = []
        hashes: dict[Path, str] = {}
        for name in requested:
            logical = mapping.get(name)
            basis = 'data'
            if logical:
                src = source / _relative(logical)
                if not src.is_file() and logical in alias_map:
                    logical = alias_map[logical]
                    src = source / _relative(logical)
            else:
                src = None
            if (src is None or not src.is_file()) and extra and (extra / name).is_file():
                src, logical, basis = extra / name, name, 'extra'
            if src is None:
                missing_equivalence.append(name)
                continue
            if not src.is_file():
                missing_source.append(name)
                continue
            base = source if basis == 'data' else extra
            if src.is_symlink() or not _inside(base, src.resolve()):
                raise ValueError(f'Unsafe source path: {src}')
            if src not in hashes:
                hashes[src] = _sha256(src)
            records.append({'backup_name': name, 'source_rel': _relative(logical).as_posix(),
                            'basis': basis, 'size': src.stat().st_size, 'sha256': hashes[src]})
        plan = {'schema': 'psi-backup-plan/1', 'identity': identity, 'records': records,
                'missing_equivalence': missing_equivalence, 'missing_source': missing_source}
        if strict and (missing_equivalence or missing_source):
            raise ValueError(f'Backup cannot be complete: {len(missing_equivalence)} missing mappings, '
                             f'{len(missing_source)} missing sources. No source data were consumed.')
        output.mkdir(parents=True, exist_ok=True)
        _write_json(plan_path, plan)
    if strict and (plan['missing_equivalence'] or plan['missing_source']):
        raise ValueError('Stored regeneration plan contains missing records')
    destination = output / 'BackupedFiles'
    destination.mkdir(parents=True, exist_ok=True)
    target_convert = output / 'convertReport.xml'
    if target_convert.exists():
        if _sha256(target_convert) != identity['convert_report_sha256']:
            raise ValueError('Existing output convertReport.xml differs from trusted input')
    else:
        shutil.copy2(convert, target_convert)
    # Every pre-existing target must match the saved, pre-move source digest.
    todo = []
    for row in plan['records']:
        name = _relative(row['backup_name'])
        if len(name.parts) != 1:
            raise ValueError('Unsafe stored backup filename')
        dst = destination / name
        if dst.exists():
            if dst.is_symlink() and link_mode != 'symlink':
                raise ValueError(f'Unexpected output symlink: {dst}')
            if not dst.is_file() or dst.stat().st_size != row['size'] or _sha256(dst) != row['sha256']:
                raise ValueError(f'Existing backup file is invalid; not overwritten: {dst}')
        else:
            todo.append(row)
    remaining = Counter((r['basis'], r['source_rel']) for r in todo)
    for row in todo:
        base = source if row['basis'] == 'data' else extra
        if base is None:
            raise ValueError('Missing extra-recovery source for saved plan')
        src = base / _relative(row['source_rel'])
        dst = destination / _relative(row['backup_name'])
        if not _inside(base, src.resolve()) or src.is_symlink():
            raise ValueError('Saved regeneration source escapes its root')
        if not src.is_file() or src.stat().st_size != row['size'] or _sha256(src) != row['sha256']:
            raise ValueError(f'Regeneration source is missing or changed: {src}')
        key = (row['basis'], row['source_rel'])
        last = remaining[key] == 1
        temporary = dst.with_name('.regen-copy-' + dst.name)
        if temporary.exists():
            if not temporary.is_file() or temporary.is_symlink():
                raise ValueError(f'Unsafe temporary backup path: {temporary}')
            temporary.unlink()
        if link_mode == 'move' and last and src.stat().st_dev == destination.stat().st_dev:
            # Atomic same-volume move: does not allocate a third full data copy.
            os.replace(src, dst)
        elif link_mode in {'copy', 'move'}:
            shutil.copy2(src, temporary)
            if _sha256(temporary) != row['sha256']:
                raise ValueError(f'Backup copy verification failed: {row["backup_name"]}')
            os.replace(temporary, dst)
            if link_mode == 'move' and last:
                src.unlink()
        elif link_mode == 'hardlink':
            os.link(src, dst)
        else:
            os.symlink(src, dst)
        if dst.stat().st_size != row['size'] or _sha256(dst) != row['sha256']:
            raise ValueError(f'Backup read-back verification failed: {dst}')
        remaining[key] -= 1
    report = {'convert_report_xml': str(convert), 'source_tree': str(source),
              'out_backup': str(output), 'convert_report_copied': True,
              'requested_file_count': requested_count, 'copied_file_count': len(plan['records']),
              'missing_equivalence_count': len(plan['missing_equivalence']),
              'missing_source_count': len(plan['missing_source']),
              'missing_equivalence': plan['missing_equivalence'], 'missing_source': plan['missing_source'],
              'materialization_mode': link_mode, 'consumed_working_source': link_mode == 'move',
              'note': 'Reconstructed from trusted mappings; every output is checked against the saved '
                      'readable-source SHA-256. Re-encoded image containers need not equal original vendor bytes.'}
    out_report = output / 'regen_report.json'
    _write_json(out_report, report)
    qc = qc_convert_report_consistency(convert_report_xml=target_convert, backupedfiles_dir=destination,
                                      out_path=(qc_out_dir or output) / 'qc_convert_report_consistency.json')
    checks = json.loads(qc.read_text(encoding='utf-8'))
    if strict and (not checks['convert_report']['file_number_matches_entries'] or
                   checks['backupedfiles']['missing_from_folder_count'] or
                   checks['backupedfiles']['extra_in_folder_count']):
        raise ValueError('Regenerated backup failed convertReport.xml file-count consistency')
    return out_report
