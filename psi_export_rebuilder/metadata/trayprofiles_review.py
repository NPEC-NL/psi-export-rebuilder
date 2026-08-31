from __future__ import annotations

import csv
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from openpyxl import load_workbook

from psi_export_rebuilder.adapters.base import TrayPlantRow
from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.metadata.observation_units import _infer_study_id

EXPECTED_TRAYPROFILE_COLUMNS = [
    "Position",
    "Plant ID",
    "Plant Name",
    "Plant Info",
    "Valid From",
    "Valid To",
]


def _trayprofile_header(path: Path) -> tuple[list[str] | None, str | None]:
    """Read the first row using only the supported PSI CSV/XLSX realization."""
    try:
        if path.suffix.lower() == ".xlsx":
            wb = load_workbook(path, read_only=True, data_only=True)
            try:
                ws = wb.worksheets[0]
                row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
                if row is None:
                    return [], None
                return [str(v).strip() if v is not None else "" for v in row], None
            finally:
                wb.close()
        if path.suffix.lower() == ".csv":
            with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
                reader = csv.reader(f)
                try:
                    row = next(reader)
                except StopIteration:
                    return [], None
                return [str(v).strip() for v in row], None
        return None, f"unsupported file type: {path.suffix or '<none>'}"
    except Exception as exc:
        return None, f"could not read table: {exc}"


def inspect_trayprofiles_source(user_export_root: Path) -> dict[str, Any]:
    """Diagnose TrayProfiles input without broadening the accepted vendor format.

    This intentionally does not sniff alternate CSV delimiters or repair malformed
    vendor output. It only distinguishes the user-facing failure cases that would
    otherwise produce header-only Stage-1 review templates.
    """
    root = Path(user_export_root)
    adapter = HadesAdapter(root)
    tray_dir = adapter.tray_profiles_dir()

    if tray_dir is None:
        return {
            "status": "missing_folder",
            "trayprofiles_dir": str(root / "TrayProfiles"),
            "table_files": [],
            "parsed_row_count": 0,
            "warning": (
                f"WARNING: No TrayProfiles folder was found at {root / 'TrayProfiles'}. "
                "Stage-1 TrayProfiles-derived metadata cannot be populated."
            ),
        }

    all_files = sorted(p for p in tray_dir.iterdir() if p.is_file())
    if not all_files:
        return {
            "status": "empty_or_header_only",
            "trayprofiles_dir": str(tray_dir),
            "table_files": [],
            "parsed_row_count": 0,
            "warning": (
                f"WARNING: TrayProfiles exists at {tray_dir}, but the folder is empty. "
                "Stage-1 TrayProfiles-derived metadata will contain no data rows."
            ),
        }

    supported = adapter.iter_trayprofile_files()
    supported_set = set(supported)
    wrong_files: list[dict[str, str]] = []
    for path in all_files:
        if path not in supported_set:
            wrong_files.append({"file": path.name, "reason": "unsupported file type"})
            continue
        header, error = _trayprofile_header(path)
        normalized_header = list(header) if header is not None else None
        if normalized_header is not None:
            # PSI CSV exports can contain one or more trailing empty columns
            # (for example a final comma after ``Valid To``). The actual
            # TrayProfiles parser ignores empty header cells, so the diagnostic
            # must not reject a table that the parser correctly accepts.
            while normalized_header and normalized_header[-1] == "":
                normalized_header.pop()
        if error is not None or normalized_header != EXPECTED_TRAYPROFILE_COLUMNS:
            wrong_files.append({
                "file": path.name,
                "reason": error or f"unexpected header: {header!r}",
            })

    parsed = adapter.load_trayprofiles() if supported else {}
    parsed_rows = sum(len(rows) for rows in parsed.values())

    if wrong_files:
        names = ", ".join(item["file"] for item in wrong_files)
        return {
            "status": "wrong_format",
            "trayprofiles_dir": str(tray_dir),
            "table_files": [p.name for p in supported],
            "parsed_row_count": parsed_rows,
            "wrong_format_files": wrong_files,
            "warning": (
                f"WARNING: TrayProfiles contains non-empty table/file content that is not in the expected PSI format ({names}). "
                "Expected direct .csv or .xlsx tables with columns: Position | Plant ID | Plant Name | Plant Info | Valid From | Valid To. "
                "Please check the vendor output and export it again. The rebuilder does not reinterpret alternate delimiters or malformed TrayProfiles tables."
            ),
        }

    if parsed_rows == 0:
        return {
            "status": "empty_or_header_only",
            "trayprofiles_dir": str(tray_dir),
            "table_files": [p.name for p in supported],
            "parsed_row_count": 0,
            "warning": (
                f"WARNING: TrayProfiles exists at {tray_dir}, but its table(s) are empty, contain only headers, or contain no usable data rows. "
                "Stage-1 TrayProfiles-derived metadata will contain no data rows."
            ),
        }

    return {
        "status": "ok",
        "trayprofiles_dir": str(tray_dir),
        "table_files": [p.name for p in supported],
        "parsed_row_count": parsed_rows,
        "warning": "",
    }


def warn_for_trayprofiles_source(diagnostics: dict[str, Any]) -> None:
    message = str(diagnostics.get("warning") or "").strip()
    if message:
        print(message)


REVIEW_COLUMNS = [
    "study_id",
    "tray_id",
    "source_table",
    "position",
    "plant_id",
    "plant_name_original",
    "plant_info_original",
    "plant_name_reviewed",
    "plant_info_reviewed",
    "notes",
]


def write_trayprofiles_review_csv(
    user_export_root: Path,
    out_csv: Path,
    *,
    tray_rows_override: Dict[str, List[TrayPlantRow]] | None = None,
) -> Path:
    adapter = HadesAdapter(user_export_root)
    tray = tray_rows_override or adapter.load_trayprofiles()
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=REVIEW_COLUMNS)
        w.writeheader()
        for src in adapter.iter_trayprofile_files():
            tray_id = adapter.parse_plate_name_from_trayprofile(src)
            rows = tray.get(tray_id, [])
            study_id = _infer_study_id(tray_id)
            for row in rows:
                w.writerow({
                    'study_id': study_id,
                    'tray_id': tray_id,
                    'source_table': src.name,
                    'position': row.position,
                    'plant_id': row.plant_id,
                    'plant_name_original': row.plant_name or '',
                    'plant_info_original': row.plant_info or '',
                    'plant_name_reviewed': row.plant_name or '',
                    'plant_info_reviewed': row.plant_info or '',
                    'notes': '',
                })
    return out_csv


def _base_tray_map(user_export_root: Path | None) -> Dict[tuple[str, str, str], TrayPlantRow]:
    if user_export_root is None:
        return {}
    adapter = HadesAdapter(user_export_root)
    out: Dict[tuple[str, str, str], TrayPlantRow] = {}
    for tray_id, rows in adapter.load_trayprofiles().items():
        for r in rows:
            out[(tray_id, r.plant_id, r.position)] = r
    return out


def load_reviewed_trayprofiles(
    review_csv: Path,
    *,
    user_export_root: Path | None = None,
) -> tuple[dict[str, list[TrayPlantRow]], dict]:
    base = _base_tray_map(user_export_root)
    corrected: dict[str, list[TrayPlantRow]] = {}
    changed_name = 0
    changed_info = 0
    reviewed_rows = 0
    with review_csv.open('r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        for row in reader:
            tray_id = (row.get('tray_id') or '').strip()
            plant_id = (row.get('plant_id') or '').strip()
            position = (row.get('position') or '').strip()
            if not tray_id or not plant_id or not position:
                continue
            original = base.get((tray_id, plant_id, position))
            orig_name = (row.get('plant_name_original') or '').strip()
            orig_info = (row.get('plant_info_original') or '').strip()
            if original is not None:
                if not orig_name:
                    orig_name = original.plant_name or ''
                if not orig_info:
                    orig_info = original.plant_info or ''
            reviewed_name = (row.get('plant_name_reviewed') or '').strip() or orig_name
            reviewed_info = (row.get('plant_info_reviewed') or '').strip() or orig_info
            if reviewed_name != orig_name:
                changed_name += 1
            if reviewed_info != orig_info:
                changed_info += 1
            reviewed_rows += 1
            corrected.setdefault(tray_id, []).append(
                TrayPlantRow(
                    position=position,
                    plant_id=plant_id,
                    plant_name=reviewed_name or None,
                    plant_info=reviewed_info or None,
                    valid_from=original.valid_from if original is not None else None,
                    valid_to=original.valid_to if original is not None else None,
                )
            )
    for tray_id in corrected:
        corrected[tray_id] = sorted(corrected[tray_id], key=lambda r: (r.position, r.plant_id))
    summary = {
        'tray_count': len(corrected),
        'reviewed_rows': reviewed_rows,
        'changed_name_rows': changed_name,
        'changed_info_rows': changed_info,
        'any_profile_changes': bool(changed_name or changed_info),
    }
    return corrected, summary


def write_review_summary(review_csv: Path, out_json: Path, *, user_export_root: Path | None = None) -> Path:
    _, summary = load_reviewed_trayprofiles(review_csv, user_export_root=user_export_root)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(summary, indent=2), encoding='utf-8')
    return out_json
