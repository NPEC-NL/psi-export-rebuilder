"""Link Analysis table rows to Measurement files for HADES exports.

Goal
----
Produce a machine-readable mapping so that downstream users (and a future Data Descriptor)
can trace:

  Analysis table row (Tray ID, Plant ID, Round Order) -> source Measurement file(s)

Constraints / assumptions (from user)
------------------------------------
- `Round Order` in Analysis tables is the authoritative round identifier.
- A given round may include *no measurements* or measurements for a subset of sensors.
- For any (tray_id, round, sensor) there is **at most one measurement set**.
  (But the set may include multiple files, e.g. FC has tar+protocol; VNIR has bil+hdr + calib files.)

This module does **not** depend on precise timestamps; timestamp agreement is treated as QC elsewhere.

Outputs
-------
- `row_to_measurement.jsonl`: one record per analysis row (or per row subset)
- `row_to_measurement_summary.json`: counts and missing-link stats

"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from openpyxl import load_workbook

from psi_export_rebuilder.adapters.hades import HadesAdapter


BASE_COLS = [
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


def _read_table_iter(path: Path, *, max_rows: int = 1_000_000) -> Iterator[Tuple[List[str], List[str]]]:
    """Yield (header, row) for CSV/XLSX.

    Header is yielded once as the first item with row=[].
    """
    suf = path.suffix.lower()

    if suf == ".csv":
        with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            r = csv.reader(f)
            try:
                hdr = [h.strip() for h in next(r)]
            except StopIteration:
                return
            yield hdr, []
            for i, row in enumerate(r):
                if i >= max_rows:
                    break
                if not row:
                    continue
                yield hdr, ["" if v is None else str(v) for v in row]
        return

    if suf == ".xlsx":
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            it = ws.iter_rows(values_only=True)
            try:
                hdr_row = next(it)
            except StopIteration:
                return
            hdr = ["" if c is None else str(c).strip() for c in hdr_row]
            yield hdr, []
            for i, r0 in enumerate(it):
                if i >= max_rows:
                    break
                if r0 is None:
                    continue
                row = ["" if v is None else str(v) for v in r0]
                if not any(c.strip() for c in row):
                    continue
                yield hdr, row
        finally:
            try:
                wb.close()
            except Exception:
                pass
        return


def _table_rows_as_dicts(path: Path, *, required: List[str]) -> Iterator[Dict[str, str]]:
    header: Optional[List[str]] = None
    idx: Dict[str, int] = {}

    for hdr, row in _read_table_iter(path):
        if header is None:
            header = hdr
            idx = {h: i for i, h in enumerate(header) if h}
            # Ensure required columns exist
            if any(col not in idx for col in required):
                return
            continue

        out: Dict[str, str] = {}
        for col in required:
            j = idx[col]
            out[col] = row[j].strip() if j < len(row) else ""
        # Optional helpful fields
        for col in ("Measuring Date", "Measuring Time"):
            if col in idx:
                j = idx[col]
                out[col] = row[j].strip() if j < len(row) else ""
        yield out


def build_measurement_index(adapter: HadesAdapter) -> Dict[Tuple[str, int, str], List[str]]:
    """Index measurement files by (tray_id, round, sensor)."""
    root = adapter.root
    idx: Dict[Tuple[str, int, str], List[str]] = defaultdict(list)

    for s in adapter.sensors():
        for p in adapter.sensor_measurement_files(s.name):
            parsed = adapter.parse_sensor_filename(p.name)
            if parsed is None:
                continue
            key = (parsed.plate_name, parsed.round, parsed.sensor)
            rel = str(p.relative_to(root)).replace("\\", "/")
            idx[key].append(rel)

    # Sort for stability
    for k in list(idx.keys()):
        idx[k] = sorted(set(idx[k]))
    return idx


def measurement_index_warnings(meas_idx: Dict[Tuple[str, int, str], List[str]]) -> List[Dict[str, object]]:
    """Heuristic warnings for unexpected multiplicity.

    We allow multiple files per measurement set (e.g. FC tar + protocol, VNIR bil+hdr+calibs),
    but for some key file types we expect at most one per (tray, round, sensor).
    """
    warns: List[Dict[str, object]] = []
    for (tray_id, round_i, sensor), files in meas_idx.items():
        orig_tif = [p for p in files if p.lower().endswith("_original.tif")]
        fctar = [p for p in files if p.lower().endswith("_fctar.tar")]
        vnir_data = [p for p in files if p.lower().endswith("_data.bil")]
        if len(orig_tif) > 1:
            warns.append({"tray_id": tray_id, "round": round_i, "sensor": sensor, "kind": "ROOT_Original.tif", "count": len(orig_tif)})
        if len(fctar) > 1:
            warns.append({"tray_id": tray_id, "round": round_i, "sensor": sensor, "kind": "FC_FcTar.tar", "count": len(fctar)})
        if len(vnir_data) > 1:
            warns.append({"tray_id": tray_id, "round": round_i, "sensor": sensor, "kind": "VNIR_Data.bil", "count": len(vnir_data)})
    return warns


def link_analysis_rows(
    user_export_root: Path,
    out_dir: Path,
    *,
    include_header_only_tables: bool = False,
    max_rows_per_table: int = 1_000_000,
) -> Dict[str, Path]:
    """Generate row->measurement mapping for all Analysis tables."""

    out_dir.mkdir(parents=True, exist_ok=True)
    adapter = HadesAdapter(Path(user_export_root))
    meas_idx = build_measurement_index(adapter)
    meas_warns = measurement_index_warnings(meas_idx)

    out_jsonl = out_dir / "row_to_measurement.jsonl"

    total_rows = 0
    linked_rows = 0
    missing_rows = 0
    table_counts: Dict[str, Dict[str, int]] = defaultdict(lambda: {"rows": 0, "linked": 0, "missing": 0})

    with out_jsonl.open("w", encoding="utf-8") as f:
        for s in adapter.sensors():
            if not s.analysis_dir.exists():
                continue
            tables = list(s.analysis_dir.rglob("*.xlsx")) + list(s.analysis_dir.rglob("*.csv"))
            for tab in sorted([p for p in tables if p.is_file()]):
                rel_tab = str(tab.relative_to(adapter.root)).replace("\\", "/")

                # Skip header-only tables unless explicitly included
                if not include_header_only_tables:
                    # cheap check: if there are no data rows, _table_rows_as_dicts yields nothing
                    pass

                req = ["Round Order", "Tray ID", "Plant ID", "Position"]
                row_iter = _table_rows_as_dicts(tab, required=req)

                row_i = 0
                for row in row_iter:
                    row_i += 1
                    if row_i > max_rows_per_table:
                        break

                    tray_id = row.get("Tray ID", "").strip()
                    round_s = row.get("Round Order", "").strip()
                    if not tray_id or not round_s:
                        continue
                    try:
                        round_i = int(float(round_s))
                    except Exception:
                        continue

                    plant_id = row.get("Plant ID", "").strip()
                    pos = row.get("Position", "").strip()

                    # Key: (tray_id, round, sensor)
                    key = (tray_id, round_i, s.name)
                    mfiles = meas_idx.get(key, [])

                    rec = {
                        "table": rel_tab,
                        "row_index": row_i,
                        "sensor": s.name,
                        "tray_id": tray_id,
                        "round": round_i,
                        "plant_id": plant_id,
                        "position": pos,
                        "measurement_files": mfiles,
                        "has_measurement": bool(mfiles),
                    }
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")

                    total_rows += 1
                    table_counts[rel_tab]["rows"] += 1
                    if mfiles:
                        linked_rows += 1
                        table_counts[rel_tab]["linked"] += 1
                    else:
                        missing_rows += 1
                        table_counts[rel_tab]["missing"] += 1

    summary = {
        "export_root": str(adapter.root),
        "output": str(out_jsonl),
        "total_rows": total_rows,
        "linked_rows": linked_rows,
        "missing_rows": missing_rows,
        "table_counts": table_counts,
        "measurement_index_warnings": meas_warns,
        "note": "Links are per (Tray ID, Round Order, Sensor). A round may have 0..N sensors measured.",
    }

    out_summary = out_dir / "row_to_measurement_summary.json"
    out_summary.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    return {"row_to_measurement": out_jsonl, "summary": out_summary}
