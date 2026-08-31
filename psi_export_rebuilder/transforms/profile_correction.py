from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, Tuple

from psi_export_rebuilder.metadata.trayprofiles_review import load_reviewed_trayprofiles

KEY_COLS = ('Tray ID', 'Plant ID', 'Position')
NAME_COL = 'Plant Name'
INFO_COL = 'Plant Info'


def _corrections_map(review_csv: Path, *, user_export_root: Path | None = None) -> tuple[dict[tuple[str, str, str], tuple[str, str]], dict]:
    tray_rows, summary = load_reviewed_trayprofiles(review_csv, user_export_root=user_export_root)
    corr = {}
    for tray_id, rows in tray_rows.items():
        for r in rows:
            corr[(tray_id, r.plant_id, r.position)] = (r.plant_name or '', r.plant_info or '')
    return corr, summary


def write_profile_corrected_tables(*, csv_root: Path, review_csv: Path, out_report: Path, user_export_root: Path | None = None) -> Path:
    corr, summary = _corrections_map(review_csv, user_export_root=user_export_root)
    report = {'summary': summary, 'generated': []}
    changed_any = bool(summary.get('any_profile_changes'))
    for src in sorted(csv_root.rglob('*.csv')):
        if src.name.endswith('_ProfileCorrected.csv'):
            continue
        rel = src.relative_to(csv_root)
        with src.open('r', encoding='utf-8-sig', newline='') as f:
            rows = list(csv.reader(f))
        if not rows:
            continue
        header = rows[0]
        if not all(col in header for col in KEY_COLS) or NAME_COL not in header or INFO_COL not in header:
            if changed_any and 'Analysis' in rel.parts:
                dst = src.with_name(src.stem + '_ProfileCorrected.csv')
                dst.parent.mkdir(parents=True, exist_ok=True)
                with dst.open('w', encoding='utf-8', newline='') as f:
                    csv.writer(f).writerows(rows)
                report['generated'].append({'source': str(rel).replace('\\', '/'), 'corrected': str(dst.relative_to(csv_root)).replace('\\', '/'), 'rows_changed': 0})
            continue
        idx = {h: i for i, h in enumerate(header)}
        out_rows = [header]
        changed = 0
        for row in rows[1:]:
            key = tuple(row[idx[col]] if idx[col] < len(row) else '' for col in KEY_COLS)
            name, info = corr.get(key, ('', ''))
            row2 = list(row)
            if idx[NAME_COL] < len(row2):
                if row2[idx[NAME_COL]] != name:
                    row2[idx[NAME_COL]] = name
                    changed += 1
            if idx[INFO_COL] < len(row2):
                if row2[idx[INFO_COL]] != info:
                    row2[idx[INFO_COL]] = info
                    changed += 1
            out_rows.append(row2)
        if changed_any or changed:
            dst = src.with_name(src.stem + '_ProfileCorrected.csv')
            dst.parent.mkdir(parents=True, exist_ok=True)
            with dst.open('w', encoding='utf-8', newline='') as f:
                csv.writer(f).writerows(out_rows)
            report['generated'].append({'source': str(rel).replace('\\', '/'), 'corrected': str(dst.relative_to(csv_root)).replace('\\', '/'), 'rows_changed': changed})
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return out_report
