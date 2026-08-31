"""Metadata-oriented bundle assembly helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Any

from psi_export_rebuilder.metadata.analysis_registry_bridge import write_analysis_registry_bridge
from psi_export_rebuilder.metadata.canonical_registry import RegistryCompatibilityError, materialize_registry_source, validate_registry_compatibility, write_package_scope_registry
from psi_export_rebuilder.metadata.observation_units import write_external_metadata_template, write_observation_units
from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source, load_reviewed_trayprofiles, warn_for_trayprofiles_source, write_trayprofiles_review_csv
from psi_export_rebuilder.metadata.review import init_metadata_review, load_filled_dataset_metadata, validate_filled_dataset_metadata
from psi_export_rebuilder.metadata.schema import build_dataset_metadata, write_dataset_metadata


def build_metadata_review_bundle(
    *,
    user_export_root: Path,
    out_dir: Path,
    dataset_id: str | None = None,
    title: str | None = None,
    version: str = "0.0.1",
) -> dict[str, Any]:
    trayprofiles_diagnostics = inspect_trayprofiles_source(user_export_root)
    warn_for_trayprofiles_source(trayprofiles_diagnostics)
    paths = init_metadata_review(
        user_export_root=user_export_root,
        out_dir=out_dir,
        dataset_id=dataset_id,
        title=title,
        version=version,
        external_template_writer=write_external_metadata_template,
        trayprofile_review_writer=write_trayprofiles_review_csv,
    )
    return {
        "review_dir": paths.review_dir,
        "dataset_metadata_template": paths.dataset_template_json,
        "external_metadata_template": paths.external_template_csv,
        "trayprofiles_review": paths.trayprofiles_review_csv,
        "trayprofiles_diagnostics": trayprofiles_diagnostics,
    }


def build_metadata_bundle(
    *,
    user_export_root: Path,
    registry_root: Path | str,
    dataset_metadata_json: Path,
    out_dir: Path,
    external_metadata_csv: Path | None = None,
    trayprofiles_review_csv: Path | None = None,
    manifest_path: Path | None = None,
    mapping_dir: Path | None = None,
    qc_dir: Path | None = None,
    notes: Iterable[str] | None = None,
    registry_ref: str | None = None,
    allow_incomplete: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    registry_local_root = materialize_registry_source(registry_root, ref=registry_ref)
    validate_registry_compatibility(registry_local_root)

    # ``out_dir`` is the metadata directory itself. Older releases added a second
    # ``metadata`` component, yielding ``metadata/metadata`` in guided products.
    metadata_dir = Path(out_dir)
    registry_dir = metadata_dir / "registry"
    metadata_dir.mkdir(parents=True, exist_ok=True)
    registry_dir.mkdir(parents=True, exist_ok=True)

    filled = load_filled_dataset_metadata(dataset_metadata_json)
    errors = validate_filled_dataset_metadata(filled)
    if errors and not allow_incomplete:
        joined = "\n".join(f"- {e}" for e in errors)
        raise ValueError(f"Dataset metadata template is incomplete:\n{joined}")

    # Stage 2 can still refresh all metadata artifacts that do not depend on complete
    # citation/study fields. This prevents an otherwise minor incomplete field from reducing
    # metadata/ to only the three human-review inputs. dataset.json remains validation-gated.
    review_dir = Path(dataset_metadata_json).resolve().parent
    template_csv = review_dir / "external_metadata_template.csv"
    if not template_csv.exists():
        template_csv = None  # type: ignore[assignment]

    tray_rows_override = None
    if trayprofiles_review_csv and Path(trayprofiles_review_csv).exists():
        tray_rows_override, _ = load_reviewed_trayprofiles(Path(trayprofiles_review_csv), user_export_root=user_export_root)

    obs_paths = write_observation_units(
        user_export_root,
        metadata_dir / "observation_units.tsv",
        external_metadata_csv=external_metadata_csv,
        tray_rows_override=tray_rows_override,
    )

    registry_paths = write_package_scope_registry(
        registry_root=registry_local_root,
        out_dir=registry_dir,
    )

    analysis_bridge_paths = write_analysis_registry_bridge(
        user_export_root=user_export_root,
        registry_root=registry_local_root,
        out_dir=metadata_dir,
    )

    bundle = filled.get("bundle", {})
    investigation = filled.get("investigation", {})
    study = filled.get("study", {})
    persons = [p for p in filled.get("persons", []) if isinstance(p, dict) and any(str(v).strip() for v in p.values())]

    dataset_json: Path | None = None
    if not errors:
        dataset_meta = build_dataset_metadata(
            user_export_root=user_export_root,
            registry_root=registry_local_root,
            dataset_id=str(bundle.get("dataset_id", "")),
            title=str(bundle.get("title", "")),
            version=str(bundle.get("version", "")),
            manifest_path=manifest_path,
            dataset_metadata_input_path=dataset_metadata_json,
            external_metadata_template_path=template_csv,
            external_metadata_filled_path=external_metadata_csv,
            observation_units_path=obs_paths["observation_units"],
            registry_paths=registry_paths,
            registry_ref=registry_ref,
            analysis_registry_bridge_path=analysis_bridge_paths["bridge"],
            analysis_registry_bridge_summary_path=analysis_bridge_paths["summary"],
            mapping_dir=mapping_dir,
            qc_dir=qc_dir,
            license_text=str(investigation.get("license", "")),
            citation_text=str(bundle.get("citation", "")),
            miappe_version=str(investigation.get("miappeVersion", "")) or None,
            investigation=investigation,
            study=study,
            persons=persons,
            notes=notes,
            artifact_root=metadata_dir.parent,
        )
        dataset_json = write_dataset_metadata(metadata_dir / "dataset.json", dataset_meta)

    validation_path = metadata_dir / "metadata_validation.json"
    validation_path.write_text(
        json.dumps({
            "complete": not errors,
            "dataset_json_generated": dataset_json is not None,
            "errors": errors,
        }, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return {
        "metadata_dir": metadata_dir,
        "dataset_metadata_input": Path(dataset_metadata_json),
        "external_metadata_template": template_csv if template_csv else review_dir / "external_metadata_template.csv",
        "observation_units": obs_paths["observation_units"],
        "observation_units_summary": obs_paths["summary"],
        "dataset_json": dataset_json,
        "metadata_validation": validation_path,
        "validation_errors": errors,
        "analysis_registry_bridge": analysis_bridge_paths["bridge"],
        "analysis_registry_bridge_summary": analysis_bridge_paths["summary"],
        **{f"registry_{k}": v for k, v in registry_paths.items()},
    }
