from pathlib import Path
import csv
import json

from psi_export_rebuilder.metadata.canonical_registry import (
    load_registry_metadata,
    validate_registry_compatibility,
    write_package_scope_registry,
)


def _write_csv(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _make_current_shape_registry(tmp_path: Path) -> Path:
    root = tmp_path / "registry"
    (root / "exports").mkdir(parents=True)
    base = {
        "component": "psi_export",
        "in_bundle": "yes",
        "unit": "a.u.",
    }
    rows = [
        {**base, "variableId": "psi.fc.fo", "variableName": "Fo", "source_table_hint": "FC*/Analysis/Fc_Plant.(xlsx|csv)"},
        {**base, "variableId": "psi.fc.kinetic.series", "variableName": "Kinetic fluorescence series", "source_table_hint": "FC*/Analysis/Kinetic.(xlsx|csv)"},
        {**base, "variableId": "psi.vnir.avg_spectrum.vector", "variableName": "Average VNIR spectrum", "source_table_hint": "VNIR*/Analysis/Hc_avgSpectrum.(xlsx|csv)"},
        {**base, "variableId": "psi.vnir.size.avg", "variableName": "VNIR mean size", "source_table_hint": "VNIR*/Analysis/Hc_Plant.(xlsx|csv)", "unit": "px"},
        {**base, "variableId": "seed.side", "variableName": "Seed side", "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: Seed Side", "unit": "unitless"},
        {**base, "variableId": "seed.length.mm", "variableName": "Seed length", "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: Length", "unit": "mm"},
        {**base, "variableId": "seed.ellipse_fit_sse", "variableName": "Seed shape - SSE", "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: SSE", "unit": "unitless"},
        {**base, "variableId": "seed.axes_angle.deg", "variableName": "Axes angle", "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: AxesAngle", "unit": "deg"},
        {**base, "variableId": "seed.width.mm", "variableName": "Seed width", "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: Width", "unit": "mm"},
        {**base, "variableId": "seed.surface.mm2", "variableName": "Seed surface", "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: Surface", "unit": "mm2"},
        {**base, "variableId": "seed.pixel_count.px", "variableName": "Pixel count", "source_table_hint": "Seeding.(xlsx|csv) raw Boxeed column: PixelCount", "unit": "px"},
        {
            "variableId": "root.primary.length.px",
            "variableName": "Primary root length",
            "component": "external_pipeline",
            "in_bundle": "no",
            "source_table_hint": "external",
            "unit": "px",
        },
    ]
    _write_csv(root / "variable_registry.concrete.csv", rows)
    metadata = {
        "registry_version": "1.0.0",
        "export_schema_version": "1.0.0",
        "release_status": "public",
        "source_commit": "registry-v1.0.0",
        "public_release_ready": True,
    }
    (root / "exports" / "internal_registry.json").write_text(
        json.dumps({"metadata": metadata, "variables": rows}), encoding="utf-8"
    )
    (root / "exports" / "miappe_variables.json").write_text(
        json.dumps(
            {
                "metadata": metadata,
                "variables": [
                    {"variableId": r["variableId"], "variableName": r["variableName"]}
                    for r in rows
                ],
            }
        ),
        encoding="utf-8",
    )
    # Current static registry export uses a top-level variables array rather
    # than BrAPI result.data.
    (root / "exports" / "brapi_observation_variables.json").write_text(
        json.dumps(
            {
                "metadata": metadata,
                "variables": [
                    {"observationVariableDbId": r["variableId"], "observationVariableName": r["variableName"]}
                    for r in rows
                ],
            }
        ),
        encoding="utf-8",
    )
    return root


def test_package_scope_registry_accepts_100_miappe_and_brapi_shapes(tmp_path):
    root = _make_current_shape_registry(tmp_path)
    report = validate_registry_compatibility(root)
    assert report["registry_version"] == "1.0.0"
    assert report["public_release_ready"] is True

    paths = write_package_scope_registry(registry_root=root, out_dir=tmp_path / "out")

    internal = json.loads(paths["internal_json"].read_text(encoding="utf-8"))
    miappe = json.loads(paths["miappe_json"].read_text(encoding="utf-8"))
    brapi = json.loads(paths["brapi_json"].read_text(encoding="utf-8"))

    expected = {
        "psi.fc.fo",
        "psi.fc.kinetic.series",
        "psi.vnir.avg_spectrum.vector",
        "psi.vnir.size.avg",
        "seed.side",
        "seed.length.mm",
        "seed.ellipse_fit_sse",
        "seed.axes_angle.deg",
        "seed.width.mm",
        "seed.surface.mm2",
        "seed.pixel_count.px",
    }
    assert {v["variable_id"] for v in internal["variables"]} == expected
    assert {v["variableId"] for v in miappe["variables"]} == expected
    assert {v["observationVariableDbId"] for v in brapi["result"]["data"]} == expected
    assert brapi["metadata"]["selected_variable_count"] == len(expected)

    # The package-scoped canonical CSV must remain an upstream-shaped CSV.
    with (root / "variable_registry.concrete.csv").open("r", encoding="utf-8", newline="") as f:
        source_header = next(csv.reader(f))
    with paths["concrete_csv"].open("r", encoding="utf-8", newline="") as f:
        scoped_header = next(csv.reader(f))
    assert scoped_header == source_header
    assert "variable_id" not in scoped_header

    meta = load_registry_metadata(root)
    assert meta.registry_version == "1.0.0"
    assert meta.source_commit == "registry-v1.0.0"
    assert meta.public_release_ready is True
