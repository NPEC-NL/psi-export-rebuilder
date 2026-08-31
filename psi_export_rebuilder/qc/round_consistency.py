"""Referential-integrity check for vendor tables and measurement records.

The check asks whether a tray/round reference found in a vendor analysis table can
be resolved to an observed measurement filename or chunk-store entry. Optional
timestamp comparison is a diagnostic only. The result does not infer an expected
acquisition schedule and must not be described as biological or instrument
consistency.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from openpyxl import load_workbook

from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.qc.measurement_inventory import logical_measurement_refs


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


def _read_table_rows(path: Path, *, max_rows: int = 2000) -> Tuple[List[str], List[List[str]]]:
    """Read header and up to max_rows data rows from CSV or XLSX."""
    suf = path.suffix.lower()
    if suf == ".csv":
        with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            r = csv.reader(f)
            try:
                hdr = next(r)
            except StopIteration:
                return [], []
            rows = []
            for i, row in enumerate(r):
                if i >= max_rows:
                    break
                if not row:
                    continue
                rows.append([c for c in row])
            return [h.strip() for h in hdr], rows

    if suf == ".xlsx":
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            it = ws.iter_rows(values_only=True)
            try:
                hdr_row = next(it)
            except StopIteration:
                return [], []
            hdr = ["" if c is None else str(c).strip() for c in hdr_row]
            rows: List[List[str]] = []
            for i, r0 in enumerate(it):
                if i >= max_rows:
                    break
                if r0 is None:
                    continue
                row = ["" if v is None else str(v) for v in r0]
                if not any(c.strip() for c in row):
                    continue
                rows.append(row)
            return hdr, rows
        finally:
            try:
                wb.close()
            except Exception:
                pass

    return [], []


def _parse_dt(date_s: str, time_s: str) -> Optional[datetime]:
    try:
        return datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def _measurement_tuples_for_sensor(adapter: HadesAdapter, sensor_name: str) -> Dict[Tuple[str, str, int], List[str]]:
    """Collect measurement tuples from the logical record, independent of storage form."""
    meas: Dict[Tuple[str, str, int], List[str]] = defaultdict(list)
    for ref in logical_measurement_refs(adapter, sensor_name):
        parsed = adapter.parse_sensor_filename(ref.name)
        if parsed is None:
            continue
        key = (parsed.sensor, parsed.plate_name, parsed.round)
        meas[key].append(parsed.ts)
    return meas


def qc_round_consistency_hades(user_export_root: Path, out_path: Path, *, timestamp_check: bool = True) -> Path:
    adapter = HadesAdapter(Path(user_export_root))

    # Measurement tuples
    meas: Dict[Tuple[str, str, int], List[str]] = defaultdict(list)  # (sensor, tray_id, round) -> [ts]
    for s in adapter.sensors():
        for key, ts_list in _measurement_tuples_for_sensor(adapter, s.name).items():
            meas[key].extend(ts_list)

    meas_keys = set(meas.keys())

    # Analysis tuples
    missing_measurement: List[Dict] = []
    missing_measurement_seen: Set[Tuple[str, str, int, str]] = set()
    timestamp_mismatches: List[Dict] = []
    total_rows = 0

    for s in adapter.sensors():
        if not s.analysis_dir.exists():
            continue
        tables = list(s.analysis_dir.rglob("*.xlsx")) + list(s.analysis_dir.rglob("*.csv"))
        for tab in sorted([p for p in tables if p.is_file()]):
            hdr, rows = _read_table_rows(tab, max_rows=5000)
            if not hdr:
                continue
            idx = {h: i for i, h in enumerate(hdr) if h}
            # require core columns
            if "Round Order" not in idx or "Tray ID" not in idx or "Experiment ID" not in idx:
                continue

            for row in rows:
                total_rows += 1
                tray_id = row[idx["Tray ID"]].strip() if idx["Tray ID"] < len(row) else ""
                round_s = row[idx["Round Order"]].strip() if idx["Round Order"] < len(row) else ""
                if not tray_id or not round_s:
                    continue
                try:
                    round_i = int(float(round_s))
                except Exception:
                    continue

                key = (s.name, tray_id, round_i)
                if key not in meas_keys:
                    missing_key = (s.name, tray_id, round_i, str(tab.relative_to(user_export_root)).replace("\\", "/"))
                    if missing_key not in missing_measurement_seen:
                        missing_measurement_seen.add(missing_key)
                        missing_measurement.append(
                            {
                                "sensor": s.name,
                                "tray_id": tray_id,
                                "round": round_i,
                                "table": missing_key[3],
                            }
                        )
                    continue

                if timestamp_check and "Measuring Date" in idx and "Measuring Time" in idx:
                    date_s = row[idx["Measuring Date"]].strip() if idx["Measuring Date"] < len(row) else ""
                    time_s = row[idx["Measuring Time"]].strip() if idx["Measuring Time"] < len(row) else ""
                    dt0 = _parse_dt(date_s, time_s)
                    if dt0 is None:
                        continue
                    # compare to first measurement ts for that key
                    ts_list = sorted(meas[key])
                    if not ts_list:
                        continue
                    try:
                        dt1 = datetime.strptime(ts_list[0].replace("_", " "), "%Y-%m-%d %H-%M-%S")
                    except Exception:
                        continue
                    delta = abs((dt1 - dt0).total_seconds())
                    # 5 minutes threshold for a "warning"
                    if delta > 300:
                        timestamp_mismatches.append(
                            {
                                "sensor": s.name,
                                "tray_id": tray_id,
                                "round": round_i,
                                "table": str(tab.relative_to(user_export_root)).replace("\\", "/"),
                                "table_dt": dt0.isoformat(sep=" "),
                                "file_dt": dt1.isoformat(sep=" "),
                                "abs_delta_seconds": delta,
                            }
                        )

    report = {
        "report_type": "table_to_measurement_referential_integrity",
        "interpretation": "Unresolved references and timestamp discrepancies are diagnostics; this report does not infer schedule completeness.",
        "export_root": str(user_export_root),
        "analysis_rows_scanned": total_rows,
        "measurement_key_count": len(meas_keys),
        "missing_measurement_links": missing_measurement,
        "missing_measurement_count": len(missing_measurement),
        "timestamp_mismatch_count": len(timestamp_mismatches),
        "timestamp_mismatches": timestamp_mismatches,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path
