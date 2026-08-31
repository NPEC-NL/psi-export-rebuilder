"""Convert PSI tabular outputs (XLSX or CSV) into canonical CSV.

Motivation:
- XLSX is less friendly for programmatic reuse.
- PSI uses a consistent "Plant table" prefix across sensors, followed by
  sensor-specific columns.

This transform is intentionally lossless at the cell-string level (we stringify
all values). Downstream users can cast columns as needed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

import shutil

from psi_export_rebuilder.indexing.tables import (
    is_header_only_csv,
    is_header_only_xlsx,
    table_header,
    xlsx_to_csv,
)


def convert_tables_tree(
    user_export_root: Path,
    out_dir: Path,
    *,
    include_trayprofiles: bool = True,
    include_analysis: bool = True,
    include_root_tables: bool = True,
    skip_header_only: bool = True,
) -> Dict[str, Path]:
    """Convert relevant tabular files under a PSI export to CSV.

    Output folder mirrors the original tree under `out_dir/csv/`.
    Writes a `tables_report.json` with per-file conversion stats.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_root = out_dir / "csv"
    csv_root.mkdir(parents=True, exist_ok=True)

    table_files: List[Path] = []
    if include_root_tables:
        # Root-level tables may be exported as either .xlsx or .csv.
        for base in ("LiquidHandling", "Seeding"):
            for suf in (".xlsx", ".csv"):
                p = user_export_root / f"{base}{suf}"
                if p.exists():
                    table_files.append(p)

    if include_trayprofiles:
        tp = user_export_root / "TrayProfiles"
        if tp.exists():
            table_files.extend(sorted(list(tp.glob("*.xlsx")) + list(tp.glob("*.csv"))))

    if include_analysis:
        for p in user_export_root.rglob("Analysis"):
            if p.is_dir():
                table_files.extend(sorted([x for x in p.rglob("*.xlsx") if x.is_file()]))
                table_files.extend(sorted([x for x in p.rglob("*.csv") if x.is_file()]))

    report = {
        "user_export_root": str(user_export_root),
        "converted": [],
        "skipped": [],
    }

    for tab in sorted(set(table_files)):
        rel = tab.relative_to(user_export_root)
        if skip_header_only:
            try:
                if tab.suffix.lower() == ".xlsx" and is_header_only_xlsx(tab):
                    report["skipped"].append({"path": str(rel).replace("\\", "/"), "reason": "header_only"})
                    continue
                if tab.suffix.lower() == ".csv" and is_header_only_csv(tab):
                    report["skipped"].append({"path": str(rel).replace("\\", "/"), "reason": "header_only"})
                    continue
            except Exception:
                # If we fail to read it, skip conversion but record.
                report["skipped"].append({"path": str(rel).replace("\\", "/"), "reason": "unreadable"})
                continue

        csv_path = (csv_root / rel).with_suffix(".csv")
        if tab.suffix.lower() == ".xlsx":
            stats = xlsx_to_csv(tab, csv_path)
        else:
            # Already CSV: copy into canonical location.
            csv_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tab, csv_path)
            stats = {"rows_written": None, "cols": None}
        report["converted"].append(
            {
                "source": str(rel).replace("\\", "/"),
                "csv": str(csv_path.relative_to(out_dir)).replace("\\", "/"),
                "rows": stats.get("rows_written"),
                "cols": stats.get("cols"),
                "header": table_header(tab),
            }
        )

    report_path = out_dir / "tables_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"csv_root": csv_root, "report": report_path}
