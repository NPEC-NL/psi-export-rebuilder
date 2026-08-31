"""Lightweight table value checks.

Goal: catch obvious issues early without heavy biology assumptions.

Checks implemented:
- empty tables (header-only)
- presence of required base columns for PSI Plant tables
- TrayProfiles-specific schema check
- basic numeric parse stats for sensor-specific columns

This produces a JSON summary suitable for a future Data Descriptor
"Technical Validation" section.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Dict, List, Optional


BASE_COLUMNS = [
    "Measuring Date",
    "Measuring Time",
    "Experiment ID",
    "Round Order",
    "Tray ID",
    "Tray Info",
    "Plant ID",
    "Position",
    "Plant Name",
    "Plant Info",
    "PID",
    "Camera Position",
]

TRAYPROFILE_COLUMNS = [
    "Position",
    "Plant ID",
    "Plant Name",
    "Plant Info",
    "Valid From",
    "Valid To",
]


def _is_nan_str(s: str) -> bool:
    return s.strip().lower() in ("nan", "na", "none", "null")


def _is_trayprofiles_table(path: Path) -> bool:
    return any(part.lower() == "trayprofiles" for part in path.parts)


def analyze_csv_table(path: Path, *, max_rows: Optional[int] = None) -> Dict:
    """Analyze a CSV table produced by xlsx_to_csv."""
    with path.open("r", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        try:
            header = next(r)
        except StopIteration:
            return {"path": str(path).replace("\\", "/"), "rows": 0, "cols": 0, "empty": True}

        rows = 0
        if _is_trayprofiles_table(path):
            for row in r:
                if max_rows is not None and rows >= max_rows:
                    break
                if not row:
                    continue
                rows += 1
            missing = [c for c in TRAYPROFILE_COLUMNS if c not in header]
            return {
                "path": str(path).replace("\\", "/"),
                "rows": rows + 1,
                "cols": len(header),
                "schema": "trayprofiles",
                "missing_trayprofiles_columns": missing,
                "nan_cells_in_numeric_candidates": 0,
                "numeric_parse_summary": {},
            }

        nan_cells = 0
        numeric_cols = {i: {"ok": 0, "bad": 0} for i in range(len(header))}

        base_set = set(BASE_COLUMNS)
        numeric_candidate_idx = [i for i, h in enumerate(header) if h not in base_set]

        for row in r:
            if max_rows is not None and rows >= max_rows:
                break
            rows += 1
            for i in numeric_candidate_idx:
                if i >= len(row):
                    continue
                v = row[i]
                if v == "" or _is_nan_str(v):
                    nan_cells += 1
                    continue
                try:
                    float(v)
                    numeric_cols[i]["ok"] += 1
                except Exception:
                    numeric_cols[i]["bad"] += 1

        missing_base = [c for c in BASE_COLUMNS if c not in header]
        return {
            "path": str(path).replace("\\", "/"),
            "rows": rows + 1,
            "cols": len(header),
            "schema": "psi_table",
            "missing_base_columns": missing_base,
            "nan_cells_in_numeric_candidates": nan_cells,
            "numeric_parse_summary": {
                header[i]: numeric_cols[i] for i in numeric_candidate_idx if numeric_cols[i]["bad"] > 0
            },
        }


def analyze_csv_tree(csv_root: Path, out_path: Path, *, max_rows: Optional[int] = None) -> Path:
    """Analyze all CSV files under a root."""
    results: List[Dict] = []
    for p in sorted(csv_root.rglob("*.csv")):
        if p.is_file():
            results.append(analyze_csv_table(p, max_rows=max_rows))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"tables": results}, indent=2), encoding="utf-8")
    return out_path
