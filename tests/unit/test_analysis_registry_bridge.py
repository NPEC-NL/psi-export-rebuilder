from pathlib import Path
import csv
import json

from openpyxl import Workbook

from psi_export_rebuilder.metadata.analysis_registry_bridge import write_analysis_registry_bridge


REGISTRY_FIELDS = [
    "variable_id",
    "label",
    "unit",
    "value_type",
    "observation_level",
    "reported_name",
    "source_table_hint",
    "component",
    "in_bundle",
]

BASE = [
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


def _write_xlsx(path: Path, header: list[str], row: list[object] | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.append(header)
    if row is not None:
        ws.append(row)
    wb.save(path)


def _write_registry(root: Path):
    (root / "exports").mkdir(parents=True)
    rows = [
        {
            "variable_id": "psi.fc.size.px",
            "label": "FC size",
            "unit": "px",
            "value_type": "float",
            "observation_level": "plant x round",
            "reported_name": "Size",
            "source_table_hint": "FC*/Analysis/Fc_Plant.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.fc.fo",
            "label": "Fo",
            "unit": "a.u.",
            "value_type": "float",
            "observation_level": "plant x round",
            "reported_name": "Fo",
            "source_table_hint": "FC*/Analysis/Fc_Plant.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.fc.fo_gauss",
            "label": "Fo gauss",
            "unit": "a.u.",
            "value_type": "float",
            "observation_level": "plant x round",
            "reported_name": "Fo_gauss",
            "source_table_hint": "FC*/Analysis/Fc_Plant.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.fc.fo_median",
            "label": "Fo median",
            "unit": "a.u.",
            "value_type": "float",
            "observation_level": "plant x round",
            "reported_name": "Fo_median",
            "source_table_hint": "FC*/Analysis/Fc_Plant.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.fc.kinetic.series",
            "label": "FC kinetic series",
            "unit": "a.u.",
            "value_type": "array<float>",
            "observation_level": "plant x round",
            "reported_name": "Kinetic columns (e.g., 16000000)",
            "source_table_hint": "FC*/Analysis/Kinetic.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.vnir.avg_spectrum.vector",
            "label": "VNIR avg spectrum",
            "unit": "a.u.",
            "value_type": "array<float>",
            "observation_level": "plant x round",
            "reported_name": "Hc_avgSpectrum wavelength columns (e.g., 349.9 … 899.12)",
            "source_table_hint": "VNIR*/Analysis/Hc_avgSpectrum.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.vnir.band.A570.avg",
            "label": "A570 avg",
            "unit": "a.u.",
            "value_type": "float",
            "observation_level": "plant x round",
            "reported_name": "A570-average",
            "source_table_hint": "VNIR*/Analysis/Hc_Plant.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.vnir.band.A570.stddev",
            "label": "A570 stddev",
            "unit": "a.u.",
            "value_type": "float",
            "observation_level": "plant x round",
            "reported_name": "A570-standard deviation",
            "source_table_hint": "VNIR*/Analysis/Hc_Plant.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "psi.vnir.size.avg",
            "label": "VNIR size avg",
            "unit": "px",
            "value_type": "float",
            "observation_level": "plant x round",
            "reported_name": "Size-average",
            "source_table_hint": "VNIR*/Analysis/Hc_Plant.(xlsx|csv)",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "seed.side",
            "label": "Seed side",
            "unit": "unitless",
            "value_type": "integer",
            "observation_level": "seed",
            "reported_name": "Seed side",
            "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: Seed Side",
            "component": "psi_export",
            "in_bundle": "yes",
        },
        {
            "variable_id": "seed.length.mm",
            "label": "Seed length",
            "unit": "mm",
            "value_type": "float",
            "observation_level": "seed",
            "reported_name": "Seed length",
            "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: Length",
            "component": "psi_export",
            "in_bundle": "yes",
        },
    ]
    with (root / "variable_registry.concrete.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=REGISTRY_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (root / "exports" / "internal_registry.json").write_text(json.dumps({"metadata": {"registry_version": "1.2.1"}, "variables": rows}), encoding="utf-8")
    (root / "exports" / "miappe_variables.json").write_text(json.dumps({"metadata": {}, "variables": []}), encoding="utf-8")
    (root / "exports" / "brapi_observation_variables.json").write_text(json.dumps({"metadata": {}, "result": {"data": []}}), encoding="utf-8")


def _make_export(root: Path):
    common_row = ["2025-01-01", "10:00:00", "122", "1", "exp62_col_01", "", "exp62_col_01_A1", "A1", "col", "ph7", "FC1", "0"]
    _write_xlsx(root / "FC1" / "Analysis" / "Fc_Plant.xlsx", BASE + ["Size", "Fo", "Fo_gauss", "Fo_median"], common_row + [1, 2, 3, 4])
    _write_xlsx(root / "FC1" / "Analysis" / "Kinetic.xlsx", BASE + ["16000000", "17000000"], common_row + [5, 6])
    _write_xlsx(root / "VNIR" / "Analysis" / "Hc_avgSpectrum.xlsx", BASE + ["349.9", "351.05"], common_row + [7, 8])
    _write_xlsx(root / "VNIR" / "Analysis" / "Hc_Plant.xlsx", BASE + ["A570-avg", "A570-stddev", "Size-avg"], common_row + [9, 10, 11])
    _write_xlsx(root / "Seeding.xlsx", ["Plant ID", "Seed Side", "Length", "Operator note"], ["seed-1", 0, 1.23, "kept as source metadata"])


def test_analysis_registry_bridge_maps_analysis_and_boxeed_tables(tmp_path: Path):
    export_root = tmp_path / "USER_EXPORT"
    registry_root = tmp_path / "registry"
    out_dir = tmp_path / "out"
    _make_export(export_root)
    _write_registry(registry_root)

    paths = write_analysis_registry_bridge(
        user_export_root=export_root,
        registry_root=registry_root,
        out_dir=out_dir,
    )

    bridge_rows = []
    with paths["bridge"].open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        bridge_rows = list(reader)

    assert any(r["source_table_name"] == "Fc_Plant.xlsx" and r["source_column"] == "Fo" and r["variable_id"] == "psi.fc.fo" for r in bridge_rows)
    assert any(r["source_table_name"] == "Kinetic.xlsx" and r["source_column"] == "16000000" and r["variable_id"] == "psi.fc.kinetic.series" and r["axis_name"] == "kinetic_column" for r in bridge_rows)
    assert any(r["source_table_name"] == "Hc_avgSpectrum.xlsx" and r["source_column"] == "349.9" and r["variable_id"] == "psi.vnir.avg_spectrum.vector" and r["axis_name"] == "wavelength_nm" for r in bridge_rows)
    assert any(r["source_table_name"] == "Hc_Plant.xlsx" and r["source_column"] == "A570-avg" and r["variable_id"] == "psi.vnir.band.A570.avg" for r in bridge_rows)
    assert any(r["source_table_name"] == "Hc_Plant.xlsx" and r["source_column"] == "Size-avg" and r["variable_id"] == "psi.vnir.size.avg" for r in bridge_rows)
    assert any(r["source_column"] == "Plant ID" and r["column_role"] == "index" and r["index_field"] == "observation_unit_id" for r in bridge_rows)
    assert any(r["source_table_name"] == "Seeding.xlsx" and r["source_column"] == "Seed Side" and r["variable_id"] == "seed.side" for r in bridge_rows)
    assert any(r["source_table_name"] == "Seeding.xlsx" and r["source_column"] == "Length" and r["variable_id"] == "seed.length.mm" for r in bridge_rows)
    assert any(r["source_table_name"] == "Seeding.xlsx" and r["source_column"] == "Operator note" and r["column_role"] == "source_metadata" for r in bridge_rows)

    summary = json.loads(paths["summary"].read_text(encoding="utf-8"))
    assert summary["recognized_table_count"] == 5
    assert summary["recognized_tables_by_kind"]["seeding"] == 1
    assert summary["matched_value_column_count"] == 13
    assert summary["unmapped_value_column_count"] == 0
