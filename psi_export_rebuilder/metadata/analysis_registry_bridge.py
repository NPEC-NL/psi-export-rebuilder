"""Bridge PSI Analysis tables to canonical registry variables.

Purpose
-------
The HADES export contains wide-form Analysis tables whose value columns are only
machine-readable if they are explicitly linked to canonical variable IDs.

This module provides that middle layer for the PSI Analysis table families and
Boxeed Seeding table that are in scope for the rebuilder metadata step:

- FC*/Analysis/Fc_Plant.(xlsx|csv)
- FC*/Analysis/Kinetic.(xlsx|csv)
- VNIR*/Analysis/Hc_avgSpectrum.(xlsx|csv)
- VNIR*/Analysis/Hc_Plant.(xlsx|csv)
- Seeding.(xlsx|csv) raw Boxeed measurement columns

The shared PSI Analysis index columns are exported as structured index fields
instead of canonical variables. Value columns are mapped to registry variable
IDs, including dynamic VNIR/kinetic columns.  For Seeding.xlsx/csv, only the
raw Boxeed columns explicitly governed by the registry are treated as measured
variables; the remaining columns stay visible as source metadata.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, Sequence

from openpyxl import load_workbook

from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.metadata.canonical_registry import DEFAULT_INCLUDE_COMPONENTS, load_concrete_rows, select_package_scope_rows


BASE_INDEX_COLUMNS: list[tuple[str, str]] = [
    ("Measuring Date", "measuring_date"),
    ("Measuring Time", "measuring_time"),
    ("Experiment ID", "experiment_id"),
    ("Round Order", "round_order"),
    ("Tray ID", "tray_id"),
    ("Tray Info", "tray_info"),
    ("Plant ID", "observation_unit_id"),
    ("Position", "position"),
    ("Plant Name", "plant_name"),
    ("Plant Info", "plant_info"),
    ("PID", "pid"),
    ("Camera Position", "camera_position"),
]
BASE_INDEX_LOOKUP = {name: field for name, field in BASE_INDEX_COLUMNS}

TABLE_KIND_BY_NAME = {
    "fc_plant": {
        "filenames": {"fc_plant.xlsx", "fc_plant.csv"},
        "source_table_hint": "FC*/Analysis/Fc_Plant.(xlsx|csv)",
    },
    "kinetic": {
        "filenames": {"kinetic.xlsx", "kinetic.csv"},
        "source_table_hint": "FC*/Analysis/Kinetic.(xlsx|csv)",
    },
    "hc_avgspectrum": {
        "filenames": {"hc_avgspectrum.xlsx", "hc_avgspectrum.csv"},
        "source_table_hint": "VNIR*/Analysis/Hc_avgSpectrum.(xlsx|csv)",
    },
    "hc_plant": {
        "filenames": {"hc_plant.xlsx", "hc_plant.csv"},
        "source_table_hint": "VNIR*/Analysis/Hc_Plant.(xlsx|csv)",
    },
    "seeding": {
        "filenames": {"seeding.xlsx", "seeding.csv"},
        "source_table_hint": "Seeding.(xlsx|csv)",
    },
}

_BOXEED_HINT_RE = re.compile(r"^Seeding\.\(xlsx\|csv\) raw Boxeed column:\s*(?P<column>.+)$", re.IGNORECASE)


def _read_header(path: Path) -> list[str]:
    suf = path.suffix.lower()
    if suf == ".xlsx":
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb.worksheets[0]
            row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
            if row is None:
                return []
            return ["" if c is None else str(c).strip() for c in row]
        finally:
            try:
                wb.close()
            except Exception:
                pass
    if suf in {".csv", ".tsv"}:
        delimiter = "\t" if suf == ".tsv" else ","
        with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            try:
                row = next(reader)
            except StopIteration:
                return []
            return [str(c).strip() for c in row]
    return []


def _detect_table_kind(path: Path) -> str | None:
    name = path.name.lower()
    for kind, spec in TABLE_KIND_BY_NAME.items():
        if name in spec["filenames"]:
            return kind
    return None


def _registry_rows_by_var(registry_rows: Sequence[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {row.get("variable_id", ""): dict(row) for row in registry_rows if row.get("variable_id")}


def _registry_rows_by_hint(registry_rows: Sequence[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    for row in registry_rows:
        hint = row.get("source_table_hint") or ""
        out.setdefault(hint, []).append(dict(row))
    return out


def _normalize_stat(stat: str) -> str:
    return stat.strip().lower()


_HC_PLANT_RE = re.compile(r"^(?P<token>A\d+|Size)-(?P<stat>avg|stddev|median|min|max)$", re.IGNORECASE)


def _map_value_column(
    *,
    table_kind: str,
    column_name: str,
    registry_by_var: dict[str, dict[str, str]],
    direct_name_map: dict[str, str],
) -> dict[str, Any]:
    clean = column_name.strip()
    if table_kind == "fc_plant":
        variable_id = direct_name_map.get(clean)
        return {
            "variable_id": variable_id,
            "axis_name": "",
            "axis_value": "",
            "mapping_notes": "Direct PSI FluorCam scalar output.",
        }

    if table_kind == "kinetic":
        variable_id = "psi.fc.kinetic.series"
        return {
            "variable_id": variable_id if variable_id in registry_by_var else None,
            "axis_name": "kinetic_column",
            "axis_value": clean,
            "mapping_notes": "Wide-form kinetic series; header encodes protocol-dependent frame/time code.",
        }

    if table_kind == "hc_avgspectrum":
        variable_id = "psi.vnir.avg_spectrum.vector"
        return {
            "variable_id": variable_id if variable_id in registry_by_var else None,
            "axis_name": "wavelength_nm",
            "axis_value": clean,
            "mapping_notes": "Wide-form VNIR average spectrum; header is wavelength in nm.",
        }

    if table_kind == "hc_plant":
        m = _HC_PLANT_RE.match(clean)
        if not m:
            return {
                "variable_id": None,
                "axis_name": "",
                "axis_value": "",
                "mapping_notes": "Unrecognized Hc_Plant header pattern.",
            }
        token = m.group("token")
        stat = _normalize_stat(m.group("stat"))
        if token.lower() == "size":
            variable_id = f"psi.vnir.size.{stat}"
            note = f"Derived from Hc_Plant Size-{stat} summary column."
        else:
            variable_id = f"psi.vnir.band.{token.upper()}.{stat}"
            note = "Derived from Hc_Plant wavelength-stat summary column."
        return {
            "variable_id": variable_id if variable_id in registry_by_var else None,
            "axis_name": "",
            "axis_value": "",
            "mapping_notes": note,
        }

    return {
        "variable_id": None,
        "axis_name": "",
        "axis_value": "",
        "mapping_notes": "Unsupported table kind.",
    }


def _iter_registry_tables(adapter: HadesAdapter) -> Iterator[tuple[str, str, Path]]:
    """Yield registry-bearing exported tables, including root-level Boxeed Seeding."""
    seeding = adapter.seeding_xlsx()
    if seeding is not None and seeding.is_file():
        yield "BOXEED", "seeding", seeding

    for sensor in adapter.sensors():
        if not sensor.analysis_dir.exists():
            continue
        for path in sorted(sensor.analysis_dir.rglob("*")):
            if not path.is_file():
                continue
            kind = _detect_table_kind(path)
            if kind is None:
                continue
            yield sensor.name, kind, path


def build_analysis_registry_bridge(
    *,
    user_export_root: Path,
    registry_root: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    adapter = HadesAdapter(Path(user_export_root))
    registry_rows = select_package_scope_rows(
        load_concrete_rows(registry_root),
        include_components=DEFAULT_INCLUDE_COMPONENTS,
    )
    registry_by_var = _registry_rows_by_var(registry_rows)
    registry_by_hint = _registry_rows_by_hint(registry_rows)

    fc_hint = TABLE_KIND_BY_NAME["fc_plant"]["source_table_hint"]
    fc_rows = registry_by_hint.get(fc_hint, [])
    direct_name_map = {
        (row.get("reported_name") or row.get("variableName") or "").strip(): row.get("variable_id")
        for row in fc_rows
        if (row.get("reported_name") or row.get("variableName") or "").strip()
    }

    boxeed_column_map: dict[str, str] = {}
    boxeed_hint_by_column: dict[str, str] = {}
    for row in registry_rows:
        hint = str(row.get("source_table_hint") or "").strip()
        match = _BOXEED_HINT_RE.match(hint)
        if not match:
            continue
        column = match.group("column").strip()
        variable_id = str(row.get("variable_id") or "").strip()
        if column and variable_id:
            boxeed_column_map[column.casefold()] = variable_id
            boxeed_hint_by_column[column.casefold()] = hint

    bridge_rows: list[dict[str, Any]] = []
    table_counts: Counter[str] = Counter()
    value_column_count = 0
    matched_value_columns = 0
    unmatched_value_columns: list[dict[str, str]] = []

    for sensor_name, table_kind, path in _iter_registry_tables(adapter):
        rel_path = str(path.relative_to(adapter.user_export_root)).replace("\\", "/")
        header = _read_header(path)
        if not header:
            continue
        table_counts[table_kind] += 1
        source_hint = TABLE_KIND_BY_NAME[table_kind]["source_table_hint"]

        for idx, column_name in enumerate(header, start=1):
            clean = column_name.strip()
            if clean in BASE_INDEX_LOOKUP:
                bridge_rows.append(
                    {
                        "source_file": rel_path,
                        "source_table_name": path.name,
                        "sensor": sensor_name,
                        "table_kind": table_kind,
                        "source_table_hint": source_hint,
                        "column_index": idx,
                        "source_column": clean,
                        "column_role": "index",
                        "index_field": BASE_INDEX_LOOKUP[clean],
                        "variable_id": "",
                        "registry_label": "",
                        "registry_unit": "",
                        "registry_value_type": "",
                        "registry_observation_level": "",
                        "axis_name": "",
                        "axis_value": "",
                        "mapping_status": "index",
                        "mapping_notes": "Shared PSI analysis index column.",
                    }
                )
                continue

            if table_kind == "seeding":
                variable_id = boxeed_column_map.get(clean.casefold(), "")
                if not variable_id:
                    bridge_rows.append(
                        {
                            "source_file": rel_path,
                            "source_table_name": path.name,
                            "sensor": sensor_name,
                            "table_kind": table_kind,
                            "source_table_hint": source_hint,
                            "column_index": idx,
                            "source_column": clean,
                            "column_role": "source_metadata",
                            "index_field": "",
                            "variable_id": "",
                            "registry_label": "",
                            "registry_unit": "",
                            "registry_value_type": "",
                            "registry_observation_level": "",
                            "axis_name": "",
                            "axis_value": "",
                            "mapping_status": "source_metadata",
                            "mapping_notes": "Seeding column not declared as a raw Boxeed measurement in the canonical registry.",
                        }
                    )
                    continue

                value_column_count += 1
                matched_value_columns += 1
                reg = registry_by_var.get(variable_id, {})
                bridge_rows.append(
                    {
                        "source_file": rel_path,
                        "source_table_name": path.name,
                        "sensor": sensor_name,
                        "table_kind": table_kind,
                        "source_table_hint": boxeed_hint_by_column.get(clean.casefold(), source_hint),
                        "column_index": idx,
                        "source_column": clean,
                        "column_role": "value",
                        "index_field": "",
                        "variable_id": variable_id,
                        "registry_label": reg.get("label", reg.get("reported_name", reg.get("variableName", ""))),
                        "registry_unit": reg.get("unit", ""),
                        "registry_value_type": reg.get("value_type", ""),
                        "registry_observation_level": reg.get("observation_level", ""),
                        "axis_name": "",
                        "axis_value": "",
                        "mapping_status": "matched",
                        "mapping_notes": "Direct raw Boxeed Seeding column governed by the canonical registry.",
                    }
                )
                continue

            value_column_count += 1
            mapped = _map_value_column(
                table_kind=table_kind,
                column_name=clean,
                registry_by_var=registry_by_var,
                direct_name_map=direct_name_map,
            )
            variable_id = mapped.get("variable_id") or ""
            reg = registry_by_var.get(variable_id, {}) if variable_id else {}
            status = "matched" if variable_id else "unmapped"
            if variable_id:
                matched_value_columns += 1
            else:
                unmatched_value_columns.append(
                    {
                        "source_file": rel_path,
                        "table_kind": table_kind,
                        "source_column": clean,
                    }
                )
            bridge_rows.append(
                {
                    "source_file": rel_path,
                    "source_table_name": path.name,
                    "sensor": sensor_name,
                    "table_kind": table_kind,
                    "source_table_hint": source_hint,
                    "column_index": idx,
                    "source_column": clean,
                    "column_role": "value",
                    "index_field": "",
                    "variable_id": variable_id,
                    "registry_label": reg.get("label", reg.get("reported_name", reg.get("variableName", ""))),
                    "registry_unit": reg.get("unit", ""),
                    "registry_value_type": reg.get("value_type", ""),
                    "registry_observation_level": reg.get("observation_level", ""),
                    "axis_name": mapped.get("axis_name", ""),
                    "axis_value": mapped.get("axis_value", ""),
                    "mapping_status": status,
                    "mapping_notes": mapped.get("mapping_notes", ""),
                }
            )

    summary = {
        "export_root": str(adapter.user_export_root),
        "registry_root": str(Path(registry_root)),
        "supported_table_kinds": sorted(TABLE_KIND_BY_NAME),
        "recognized_table_count": int(sum(table_counts.values())),
        "recognized_tables_by_kind": dict(table_counts),
        "bridge_row_count": len(bridge_rows),
        "value_column_count": value_column_count,
        "matched_value_column_count": matched_value_columns,
        "unmapped_value_column_count": len(unmatched_value_columns),
        "unmapped_value_columns": unmatched_value_columns,
        "notes": [
            "Shared PSI Analysis index columns are exported as structured index fields instead of canonical measurement variables.",
            "Kinetic and Hc_avgSpectrum are wide-form vectors; axis metadata is stored in axis_name/axis_value.",
            "Seeding columns are mapped only when the canonical registry explicitly identifies them as raw Boxeed measurements; other Seeding columns remain source metadata.",
            "Header-only tables remain bridgeable because the mapping depends on headers, not on data rows.",
        ],
    }
    return bridge_rows, summary


def write_analysis_registry_bridge(
    *,
    user_export_root: Path,
    registry_root: Path,
    out_dir: Path,
) -> dict[str, Path]:
    bridge_rows, summary = build_analysis_registry_bridge(
        user_export_root=user_export_root,
        registry_root=registry_root,
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    bridge_path = out_dir / "analysis_table_registry_bridge.tsv"
    fieldnames = [
        "source_file",
        "source_table_name",
        "sensor",
        "table_kind",
        "source_table_hint",
        "column_index",
        "source_column",
        "column_role",
        "index_field",
        "variable_id",
        "registry_label",
        "registry_unit",
        "registry_value_type",
        "registry_observation_level",
        "axis_name",
        "axis_value",
        "mapping_status",
        "mapping_notes",
    ]
    with bridge_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter="\t")
        writer.writeheader()
        writer.writerows(bridge_rows)

    summary_path = out_dir / "analysis_table_registry_bridge_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"bridge": bridge_path, "summary": summary_path}
