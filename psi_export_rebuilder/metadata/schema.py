"""Dataset-level metadata helpers."""

from __future__ import annotations

import json
import platform
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from psi_export_rebuilder import __version__
from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.indexing.tables import is_header_only_table
from psi_export_rebuilder.metadata.canonical_registry import (
    DEFAULT_EXCLUDE_COMPONENTS,
    DEFAULT_INCLUDE_COMPONENTS,
    PACKAGE_SCOPE,
    load_registry_metadata,
)


@dataclass
class DatasetMeta:
    dataset_id: str
    title: str
    version: str
    module: str
    created_utc: str
    license: str
    citation: str
    miappe_version: str | None = None
    investigation: dict[str, Any] = field(default_factory=dict)
    study: dict[str, Any] = field(default_factory=dict)
    persons: list[dict[str, Any]] = field(default_factory=list)
    generated_by: dict[str, Any] = field(default_factory=dict)
    source_exports: dict[str, Any] = field(default_factory=dict)
    scope_policy: dict[str, Any] = field(default_factory=dict)
    experimental_indexing: dict[str, Any] = field(default_factory=dict)
    data_records: dict[str, Any] = field(default_factory=dict)
    external_metadata: dict[str, Any] = field(default_factory=dict)
    qc: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _rel_or_abs(path: Path | None, base: Path) -> str | None:
    if path is None:
        return None
    try:
        return str(path.relative_to(base)).replace("\\", "/")
    except Exception:
        return str(path)


def _load_manifest_records(manifest_path: Path) -> list[dict]:
    rows: list[dict] = []
    if not manifest_path.exists():
        return rows
    with manifest_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _summarize_hades_export(user_export_root: Path, manifest_path: Path | None = None) -> dict[str, Any]:
    adapter = HadesAdapter(user_export_root)
    tray = adapter.load_trayprofiles()
    sensors_declared = ["FC1", "FC2", "ROOT1", "ROOT2", "VNIR", "VNIR2"]
    sensors_present = sorted([s.name for s in adapter.sensors()])
    sensors_removed = sorted(adapter.detect_unused_sensors())
    sensors_used = sorted([s for s in sensors_present if s not in sensors_removed])

    plate_count = len(tray)
    observation_unit_count = sum(len(rows) for rows in tray.values())
    study_ids = sorted({plate.split("_")[0] for plate in tray.keys() if plate})

    boxeed_image_count = 0
    action_protocol_count = 0
    for p in adapter.iter_root_files():
        if adapter.parse_boxeed_seed_image_name(p.name) is not None:
            boxeed_image_count += 1
        if adapter.parse_action_protocol_name(p.name) is not None:
            action_protocol_count += 1

    seeding_table = user_export_root / "Seeding.xlsx"
    liquid_table = user_export_root / "LiquidHandling.xlsx"

    result: dict[str, Any] = {
        "study_ids": study_ids,
        "plate_count": plate_count,
        "observation_unit_count": observation_unit_count,
        "sensors_declared": sensors_declared,
        "sensors_present": sensors_present,
        "sensors_used": sensors_used,
        "sensors_removed_as_empty": sensors_removed,
        "boxeed_image_count": boxeed_image_count,
        "action_protocol_count": action_protocol_count,
        "seeding_table_present": seeding_table.exists(),
        "seeding_table_used": seeding_table.exists() and not is_header_only_table(seeding_table),
        "liquid_handling_table_present": liquid_table.exists(),
        "liquid_handling_table_used": liquid_table.exists() and not is_header_only_table(liquid_table),
    }

    if manifest_path and Path(manifest_path).exists():
        records = _load_manifest_records(Path(manifest_path))
        rounds_by_sensor: dict[str, list[int]] = {}
        file_counts_by_sensor: dict[str, int] = {}
        for sensor in sensors_declared:
            sensor_recs = [r for r in records if r.get("sensor") == sensor]
            file_counts_by_sensor[sensor] = len(sensor_recs)
            rounds = sorted({int(r["round"]) for r in sensor_recs if r.get("round") not in (None, "")})
            if rounds:
                rounds_by_sensor[sensor] = rounds
        result["file_counts_by_sensor"] = file_counts_by_sensor
        result["rounds_by_sensor"] = rounds_by_sensor
        result["manifest_file_count"] = len(records)

    return result


def build_dataset_metadata(
    *,
    user_export_root: Path,
    registry_root: Path,
    dataset_id: str,
    title: str,
    version: str,
    module: str = "HADES",
    manifest_path: Path | None = None,
    dataset_metadata_input_path: Path | None = None,
    external_metadata_template_path: Path | None = None,
    external_metadata_filled_path: Path | None = None,
    observation_units_path: Path | None = None,
    registry_paths: Mapping[str, Path] | None = None,
    registry_ref: str | None = None,
    analysis_registry_bridge_path: Path | None = None,
    analysis_registry_bridge_summary_path: Path | None = None,
    mapping_dir: Path | None = None,
    qc_dir: Path | None = None,
    license_text: str = "TBD",
    citation_text: str = "TBD",
    miappe_version: str | None = None,
    investigation: Mapping[str, Any] | None = None,
    study: Mapping[str, Any] | None = None,
    persons: list[dict[str, Any]] | None = None,
    notes: Iterable[str] | None = None,
    artifact_root: Path | None = None,
) -> DatasetMeta:
    registry_meta = load_registry_metadata(registry_root)
    artifact_root = Path(artifact_root) if artifact_root is not None else None
    export_summary = _summarize_hades_export(user_export_root, manifest_path=manifest_path)

    qc_records: dict[str, str] = {}
    if qc_dir and Path(qc_dir).exists():
        for p in sorted(Path(qc_dir).glob("*.json")):
            qc_records[p.stem] = _rel_or_abs(p, Path(qc_dir)) or str(p)

    source_exports = {
        "user_export_root_name": Path(user_export_root).name,
        "registry_root_name": Path(registry_meta.source_root).name,
        "registry_version": registry_meta.registry_version,
        "registry_export_schema_version": registry_meta.export_schema_version,
        "registry_release_status": registry_meta.release_status,
        "registry_source_commit": registry_meta.source_commit,
        "registry_public_release_ready": registry_meta.public_release_ready,
        "registry_ref": registry_ref,
        "internal_backup_mapping_present": bool(mapping_dir and Path(mapping_dir).exists()),
    }
    if mapping_dir and Path(mapping_dir).exists():
        source_exports["mapping_artifacts_root"] = str(mapping_dir)

    rel_base = artifact_root or Path(user_export_root)
    data_records: dict[str, Any] = {}
    if manifest_path:
        data_records["manifest"] = _rel_or_abs(Path(manifest_path), rel_base)
    if dataset_metadata_input_path:
        data_records["dataset_metadata_input"] = _rel_or_abs(Path(dataset_metadata_input_path), rel_base)
    if observation_units_path:
        data_records["observation_units"] = _rel_or_abs(Path(observation_units_path), rel_base)
    if external_metadata_template_path:
        data_records["external_metadata_template"] = _rel_or_abs(Path(external_metadata_template_path), rel_base)
    if external_metadata_filled_path:
        data_records["external_metadata_filled"] = _rel_or_abs(Path(external_metadata_filled_path), rel_base)
    if registry_paths:
        data_records["package_scope_registry"] = {k: _rel_or_abs(Path(v), rel_base) for k, v in registry_paths.items()}
    if analysis_registry_bridge_path:
        data_records["analysis_table_registry_bridge"] = _rel_or_abs(Path(analysis_registry_bridge_path), rel_base)
    if analysis_registry_bridge_summary_path:
        data_records["analysis_table_registry_bridge_summary"] = _rel_or_abs(Path(analysis_registry_bridge_summary_path), rel_base)

    scope_policy = {
        "package_scope": PACKAGE_SCOPE,
        "included_registry_components": list(DEFAULT_INCLUDE_COMPONENTS),
        "excluded_registry_components": list(DEFAULT_EXCLUDE_COMPONENTS),
        "scope_notes": [
            "PSI export is the primary data source for this package.",
            "PSI vendor-emitted analysis and Boxeed seed traits are in scope.",
            "Downstream ML-derived variables may exist in the canonical registry but are out of scope for this package because they have no direct PSI-export data entity.",
        ],
    }

    external_meta = {
        "expected_fields": ["species", "genotype", "treatment", "microbe_strain", "inoculum", "media", "notes"],
        "template_path": _rel_or_abs(Path(external_metadata_template_path), rel_base) if external_metadata_template_path else None,
        "filled_path": _rel_or_abs(Path(external_metadata_filled_path), rel_base) if external_metadata_filled_path else None,
    }

    generated_by = {
        "tool": "psi-export-rebuilder",
        "tool_version": __version__,
        "python_version": platform.python_version(),
    }

    return DatasetMeta(
        dataset_id=dataset_id,
        title=title,
        version=version,
        module=module,
        created_utc=now_utc_iso(),
        license=license_text,
        citation=citation_text,
        miappe_version=miappe_version,
        investigation=dict(investigation or {}),
        study=dict(study or {}),
        persons=list(persons or []),
        generated_by=generated_by,
        source_exports=source_exports,
        scope_policy=scope_policy,
        experimental_indexing=export_summary,
        data_records=data_records,
        external_metadata=external_meta,
        qc=qc_records,
        notes=list(notes or []),
    )


def write_dataset_metadata(path: Path, meta: DatasetMeta) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(meta), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
