"""Table utilities (XLSX and CSV).

PSI exports use many XLSX files for tabular outputs. For broader reuse, we
prefer CSV for rebuilt bundles.

This module provides:
- row counting
- detection of "header only" tables (common when an auto-measurement step
  was not enabled)
- XLSX -> CSV conversion (first worksheet)

Assumptions for PSI Plant tables:
- first worksheet contains the primary table
- first row is the header

If a sheet contains only the header row, we treat it as *empty*.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable, List, Tuple

from openpyxl import load_workbook


def iter_xlsx_rows(path: Path) -> Iterable[Tuple[object, ...]]:
    """Iterate rows (values_only) from the first sheet."""
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        for r in ws.iter_rows(values_only=True):
            yield tuple(r) if r is not None else tuple()
    finally:
        try:
            wb.close()
        except Exception:
            pass


def xlsx_header(path: Path) -> List[str]:
    """Return header cells from first row."""
    it = iter_xlsx_rows(path)
    try:
        first = next(it)
    except StopIteration:
        return []
    return [str(c).strip() if c is not None else "" for c in first]


def xlsx_effective_row_count(path: Path) -> int:
    """Count non-empty rows.

    A row is considered non-empty if any cell is not None/"".
    """
    ct = 0
    for r in iter_xlsx_rows(path):
        if not r:
            continue
        if any(v not in (None, "") for v in r):
            ct += 1
    return ct


def is_header_only_xlsx(path: Path) -> bool:
    """True if table contains only a header row (or nothing)."""
    return xlsx_effective_row_count(path) <= 1


def xlsx_to_csv(
    xlsx_path: Path,
    csv_path: Path,
    *,
    delimiter: str = ",",
    encoding: str = "utf-8",
) -> dict:
    """Convert first worksheet of XLSX to CSV.

    Returns a conversion report: rows_written, cols.
    """
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    rows_written = 0
    cols = 0
    with csv_path.open("w", newline="", encoding=encoding) as f:
        w = csv.writer(f, delimiter=delimiter)
        for r in iter_xlsx_rows(xlsx_path):
            # Normalize datetimes/times to string for stable CSV.
            out = ["" if v is None else str(v) for v in r]
            if rows_written == 0:
                cols = len(out)
            w.writerow(out)
            rows_written += 1
    return {"rows_written": rows_written, "cols": cols}


# -------------------------
# CSV helpers
# -------------------------


def csv_header(path: Path, *, encoding: str = "utf-8") -> List[str]:
    """Return header cells from first row of a CSV."""
    with path.open("r", encoding=encoding, errors="replace", newline="") as f:
        r = csv.reader(f)
        try:
            first = next(r)
        except StopIteration:
            return []
    return [c.strip() for c in first]


def csv_effective_row_count(path: Path, *, encoding: str = "utf-8") -> int:
    """Count non-empty rows in a CSV."""
    ct = 0
    with path.open("r", encoding=encoding, errors="replace", newline="") as f:
        r = csv.reader(f)
        for row in r:
            if not row:
                continue
            if any(c not in (None, "") and str(c).strip() != "" for c in row):
                ct += 1
    return ct


def is_header_only_csv(path: Path, *, encoding: str = "utf-8") -> bool:
    """True if CSV contains only a header row (or nothing)."""
    return csv_effective_row_count(path, encoding=encoding) <= 1


# -------------------------
# Unified helpers
# -------------------------


def table_header(path: Path) -> List[str]:
    """Read a header from XLSX or CSV."""
    suf = path.suffix.lower()
    if suf == ".xlsx":
        return xlsx_header(path)
    if suf in (".csv", ".tsv"):
        return csv_header(path)
    return []


def is_header_only_table(path: Path) -> bool:
    """True if a tabular file is present but contains only a header row."""
    suf = path.suffix.lower()
    if suf == ".xlsx":
        return is_header_only_xlsx(path)
    if suf in (".csv", ".tsv"):
        return is_header_only_csv(path)
    return False
