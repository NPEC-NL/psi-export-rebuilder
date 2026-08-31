from pathlib import Path

import pytest

from psi_export_rebuilder.metadata.canonical_registry import RegistryCompatibilityError, resolve_registry_root, validate_registry_compatibility, write_package_scope_registry


def _write_registry(root: Path, *, csv_text: str, internal_json: str) -> Path:
    (root / "exports").mkdir(parents=True, exist_ok=True)
    (root / "variable_registry.concrete.csv").write_text(csv_text, encoding="utf-8")
    (root / "exports" / "internal_registry.json").write_text(internal_json, encoding="utf-8")
    (root / "exports" / "miappe_variables.json").write_text('{"metadata": {}, "variables": []}', encoding="utf-8")
    (root / "exports" / "brapi_observation_variables.json").write_text('{"metadata": {}, "result": {"data": []}}', encoding="utf-8")
    return root


def test_registry_guard_accepts_camelcase_aliases(tmp_path: Path):
    root = _write_registry(
        tmp_path / "reg",
        csv_text=(
            "variableId,variableName,component,in_bundle,source_table_hint,unit\n"
            "psi.fc.fo,Fo,psi_export,yes,FC*/Analysis/Fc_Plant.(xlsx|csv),a.u.\n"
            "psi.fc.kinetic.series,Kinetic,psi_export,yes,FC*/Analysis/Kinetic.(xlsx|csv),a.u.\n"
            "psi.vnir.avg_spectrum.vector,AvgSpec,psi_export,yes,VNIR*/Analysis/Hc_avgSpectrum.(xlsx|csv),a.u.\n"
            "psi.vnir.size.avg,Size-avg,psi_export,yes,VNIR*/Analysis/Hc_Plant.(xlsx|csv),a.u.\n"
        ),
        internal_json='{"metadata": {"registry_version": "1.0.0", "export_schema_version": "1.0.0"}, "variables": [{"variableId": "psi.fc.fo"}, {"variableId": "psi.fc.kinetic.series"}, {"variableId": "psi.vnir.avg_spectrum.vector"}, {"variableId": "psi.vnir.size.avg"}]}'
    )
    report = validate_registry_compatibility(root)
    assert report["psi_row_count"] == 4
    out = tmp_path / "out"
    paths = write_package_scope_registry(registry_root=root, out_dir=out)
    assert paths["concrete_csv"].exists()


def test_registry_guard_fails_when_required_logical_columns_missing(tmp_path: Path):
    root = _write_registry(
        tmp_path / "reg",
        csv_text=(
            "variableId,variableName,component,unit\n"
            "psi.fc.fo,Fo,psi_export,a.u.\n"
        ),
        internal_json='{"metadata": {}, "variables": [{"variableId": "psi.fc.fo"}]}'
    )
    with pytest.raises(RegistryCompatibilityError):
        validate_registry_compatibility(root)
