from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Iterable, Sequence

from openpyxl import Workbook, load_workbook

from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.backup.regen import _load_mapping_entries
from psi_export_rebuilder.utils.progress import ProgressBar


def load_selected_trays(path: Path) -> list[str]:
    path = Path(path)
    if path.suffix.lower() == '.json':
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, dict):
            trays = data.get('selected_trays', [])
        else:
            trays = data
        return sorted({str(x).strip() for x in trays if str(x).strip()})
    if path.suffix.lower() in {'.csv', '.tsv'}:
        delim = '	' if path.suffix.lower() == '.tsv' else ','
        with path.open('r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f, delimiter=delim)
            values = []
            for row in reader:
                for key in ('tray_id', 'Tray ID', 'tray'):
                    if key in row and str(row[key]).strip():
                        values.append(str(row[key]).strip())
                        break
        return sorted(set(values))
    values = []
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            values.append(line)
    return sorted(set(values))


def _copy_file(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _filter_csv_or_tsv(src: Path, dst: Path, *, selected_trays: set[str]) -> int:
    delim = '	' if src.suffix.lower() == '.tsv' else ','
    with src.open('r', encoding='utf-8-sig', newline='') as f:
        rows = list(csv.reader(f, delimiter=delim))
    if not rows:
        _copy_file(src, dst)
        return 0
    header = rows[0]
    try:
        tray_idx = header.index('Tray ID')
    except ValueError:
        _copy_file(src, dst)
        return len(rows) - 1
    kept = [header]
    for row in rows[1:]:
        if tray_idx < len(row) and row[tray_idx] in selected_trays:
            kept.append(row)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, delimiter=delim)
        writer.writerows(kept)
    return len(kept) - 1


def _filter_xlsx_by_tray(src: Path, dst: Path, *, selected_trays: set[str]) -> int:
    wb = load_workbook(src, read_only=True, data_only=False)
    try:
        ws = wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        try:
            wb.close()
        except Exception:
            pass
    if not rows:
        _copy_file(src, dst)
        return 0
    header = ["" if c is None else str(c) for c in rows[0]]
    if 'Tray ID' not in header:
        _copy_file(src, dst)
        return max(0, len(rows) - 1)
    tray_idx = header.index('Tray ID')
    out_wb = Workbook()
    out_ws = out_wb.active
    out_ws.append(header)
    kept = 0
    for row in rows[1:]:
        if row is None:
            continue
        if tray_idx < len(row) and row[tray_idx] in selected_trays:
            out_ws.append(list(row))
            kept += 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    out_wb.save(dst)
    return kept


def copy_hades_subset(user_export_root: Path, out_root: Path, *, selected_trays: Sequence[str], verbose: int = 1) -> Path:
    adapter = HadesAdapter(user_export_root)
    selected = set(selected_trays)
    out_root.mkdir(parents=True, exist_ok=True)
    report = {'selected_trays': sorted(selected), 'copied': [], 'filtered_tables': [], 'skipped': []}

    # root-level files
    for p in adapter.iter_root_files():
        if p.name.lower().startswith('seed_') and p.suffix.lower() == '.jpg':
            bx = adapter.parse_boxeed_seed_image_name(p.name)
            if bx is not None:
                plant_id = bx.get('plant_id', '')
                if not any(plant_id.startswith(t + '_') or plant_id == t for t in selected):
                    report['skipped'].append(str(p.relative_to(user_export_root)).replace('\\', '/'))
                    continue
        _copy_file(p, out_root / p.relative_to(user_export_root))
        report['copied'].append(str(p.relative_to(user_export_root)).replace('\\', '/'))

    # trayprofiles
    for p in adapter.iter_trayprofile_files():
        tray_id = adapter.parse_plate_name_from_trayprofile(p)
        if tray_id in selected:
            _copy_file(p, out_root / p.relative_to(user_export_root))
            report['copied'].append(str(p.relative_to(user_export_root)).replace('\\', '/'))

    sensor_files = []
    for s in adapter.sensors():
        sensor_files.extend(adapter.sensor_measurement_files(s.name))
        sensor_files.extend(adapter.sensor_analysis_files(s.name, include_parameter_images=True))
    pb = ProgressBar(total=len(sensor_files), enabled=verbose >= 1, prefix='Subset copy')
    for p in sensor_files:
        rel = p.relative_to(user_export_root)
        dst = out_root / rel
        lower = p.suffix.lower()
        parsed = adapter.parse_sensor_filename(p.name)
        if lower in {'.xlsx', '.csv'} and 'Analysis' in p.parts:
            # Filter per-tray table if possible
            if lower == '.xlsx':
                kept = _filter_xlsx_by_tray(p, dst, selected_trays=selected)
            else:
                kept = _filter_csv_or_tsv(p, dst, selected_trays=selected)
            report['filtered_tables'].append({'source': str(rel).replace('\\', '/'), 'rows_kept': kept})
        else:
            if parsed is not None and parsed.plate_name not in selected:
                report['skipped'].append(str(rel).replace('\\', '/'))
                pb.advance()
                continue
            _copy_file(p, dst)
            report['copied'].append(str(rel).replace('\\', '/'))
        pb.advance()
    pb.close()

    out = out_root / '_selection_report.json'
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return out


def write_selection_manifest(out_json: Path, *, selected_trays: Sequence[str], is_full_batch: bool, make_full_backup: bool) -> Path:
    data = {
        'is_full_batch': bool(is_full_batch),
        'make_full_backup': bool(make_full_backup),
        'selected_trays': sorted({str(t) for t in selected_trays}),
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(data, indent=2), encoding='utf-8')
    return out_json


def populate_extra_for_reconstruct(*, original_backup_root: Path, mapping_json: Path, selected_tree_root: Path, out_root: Path) -> Path:
    backup_to_user = _load_mapping_entries(mapping_json)
    src_backuped = original_backup_root / 'BackupedFiles'
    dst_backuped = out_root / 'ExtraForReconstruct' / 'BackupedFiles'
    dst_backuped.mkdir(parents=True, exist_ok=True)
    copied = []
    missing = []
    for backup_name, user_rel in backup_to_user.items():
        if (selected_tree_root / user_rel).exists():
            continue
        src = src_backuped / backup_name
        if not src.exists():
            missing.append(backup_name)
            continue
        _copy_file(src, dst_backuped / backup_name)
        copied.append(backup_name)
    cr = original_backup_root / 'convertReport.xml'
    if cr.exists():
        _copy_file(cr, out_root / 'ExtraForReconstruct' / 'convertReport.xml')
    report = {'copied_backup_files': copied, 'missing_backup_files': missing, 'copied_count': len(copied), 'missing_count': len(missing)}
    out = out_root / 'ExtraForReconstruct' / '_extra_for_reconstruct_report.json'
    out.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return out
