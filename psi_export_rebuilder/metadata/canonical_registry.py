"""Helpers for consuming the canonical HADES variable registry.

This package no longer authors its own variable registry from a local XLSX table.
Instead, it consumes the governed HADES registry repository and exports the
subset that is actually in scope for the PSI export rebuilder.

Scope policy used here
----------------------
The rebuilder operates on PSI exports only. The canonical registry may contain
variables from both:

- PSI-export-backed outputs (sensor data and vendor-emitted analysis)
- downstream external pipelines (for example custom ML-derived traits)

Only the first class is in scope for this package, because those variables have
a direct data entity inside the PSI export tree. Downstream external-pipeline
variables remain part of the canonical registry, but are intentionally excluded
from this package-level metadata export.

This means:
- seed / Boxeed variables are IN scope (Boxeed is part of HADES and exported by PSI)
- PSI vendor analysis variables are IN scope
- downstream ML-derived variables are OUT of scope for this package
"""

from __future__ import annotations

import csv
import hashlib
import json
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence


CONCRETE_CSV = "variable_registry.concrete.csv"
INTERNAL_JSON = "exports/internal_registry.json"
MIAPPE_JSON = "exports/miappe_variables.json"
BRAPI_JSON = "exports/brapi_observation_variables.json"
RELEASE_MANIFEST = "release_manifest.yaml"

PACKAGE_SCOPE = "psi_export_only"
DEFAULT_INCLUDE_COMPONENTS = ("psi_export",)
DEFAULT_EXCLUDE_COMPONENTS = ("external_pipeline",)

# First public HADES registry baseline explicitly validated by this release.
SUPPORTED_REGISTRY_BASELINE = "1.0.0"
SUPPORTED_REGISTRY_COMMIT = "69bcf062271b603ecc558c77ab4eb13e01cee1d7"
BOXEED_PUBLIC_VARIABLE_IDS = {
    "seed.side",
    "seed.length.mm",
    "seed.ellipse_fit_sse",
    "seed.axes_angle.deg",
    "seed.width.mm",
    "seed.surface.mm2",
    "seed.pixel_count.px",
}


class RegistryCompatibilityError(ValueError):
    """Raised when an upstream registry release is incompatible with this rebuilder."""


_ROW_ALIASES = {
    "variableId": "variable_id",
    "variableName": "reported_name",
    "scaleName": "scale_name",
    "scaleClass": "scale_class",
    "methodName": "method_name",
    "methodDesc": "method_desc",
    "methodRef": "method_ref",
    "traitName": "label",
}


def _normalize_registry_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for src, dst in _ROW_ALIASES.items():
        if src in out and dst not in out:
            out[dst] = out.get(src)
    # Prefer variableName as a human-readable label when no explicit label column exists.
    if not out.get("label"):
        out["label"] = out.get("variableName") or out.get("reported_name") or ""
    if not out.get("reported_name"):
        out["reported_name"] = out.get("variableName") or ""
    if not out.get("variable_id"):
        out["variable_id"] = out.get("variableId") or ""
    return out


def _normalize_internal_variable(var: dict[str, Any]) -> dict[str, Any]:
    out = dict(var)
    if "variableId" in out and "variable_id" not in out:
        out["variable_id"] = out.get("variableId")
    if "variableName" in out and "reported_name" not in out:
        out["reported_name"] = out.get("variableName")
    return out


def _required_logical_columns(rows: Sequence[dict[str, Any]]) -> set[str]:
    present: set[str] = set()
    for row in rows:
        present.update(k for k, v in row.items() if v is not None)
    return present


def validate_registry_compatibility(registry_root: Path) -> dict[str, Any]:
    """Validate the registry interface consumed by the rebuilder.

    The public HADES registry 1.0.0 defines the stable 1.x export contract used by
    this release.  This guard intentionally validates that *interface* rather than
    requiring every HADES variable to be present: package-scoped registries and
    adapters for other PlantScreen systems may contain different variable sets.
    System/data-family anchors are checked only when that family is represented.
    """
    art = open_registry_artifacts(registry_root)
    concrete_rows = [_normalize_registry_row(r) for r in _read_csv_rows(art.concrete_csv)]
    if not concrete_rows:
        raise RegistryCompatibilityError(
            f"Registry concrete CSV is empty: {art.concrete_csv}"
        )

    present = _required_logical_columns(concrete_rows)
    required_columns = {"variable_id", "component", "in_bundle"}
    missing = sorted(c for c in required_columns if c not in present)
    if missing:
        raise RegistryCompatibilityError(
            "Registry schema is incompatible with this rebuilder. "
            f"Missing required logical columns: {', '.join(missing)}. "
            "The public 1.x contract must preserve variable identity, component, and bundle-selection fields."
        )

    internal = _read_json(art.internal_json)
    registry_meta = internal.get("metadata", {}) if isinstance(internal, dict) else {}
    registry_version = str(registry_meta.get("registry_version") or "").strip()
    export_schema_version = str(registry_meta.get("export_schema_version") or "").strip()

    # Metadata is optional for small local/test registries, but when version fields
    # are supplied they must advertise the public 1.x contract.  Official HADES
    # releases provide both fields; local system registries can remain lightweight.
    if export_schema_version and export_schema_version.split(".", 1)[0] != "1":
        raise RegistryCompatibilityError(
            "Registry export_schema_version is incompatible with the public 1.x contract; "
            f"found {export_schema_version}."
        )
    if registry_version and registry_version.split(".", 1)[0] != "1":
        raise RegistryCompatibilityError(
            "This rebuilder release expects a registry using the 1.x public identifier contract; "
            f"found registry_version {registry_version}."
        )

    psi_rows = [
        r for r in concrete_rows
        if (r.get("component") or "").strip() in set(DEFAULT_INCLUDE_COMPONENTS)
    ]
    if not psi_rows:
        raise RegistryCompatibilityError(
            "Registry schema is incompatible with this rebuilder. No in-scope PSI/Boxeed rows were found under the expected component(s): "
            f"{', '.join(DEFAULT_INCLUDE_COMPONENTS)}."
        )

    present_ids = {str(r.get("variable_id") or "").strip() for r in psi_rows}
    present_hints = {
        str(r.get("source_table_hint") or "").strip()
        for r in psi_rows
        if str(r.get("source_table_hint") or "").strip()
    }

    checked_anchors: list[str] = []
    checked_hints: list[str] = []

    # HADES FC and VNIR bridges have a few stable family anchors.  Enforce them
    # only when the corresponding family is present so the generic core remains
    # usable with other PlantScreen adapters/registries.
    if any(vid.startswith("psi.fc.") for vid in present_ids):
        fc_anchor = "psi.fc.kinetic.series"
        fc_hints = {
            "FC*/Analysis/Fc_Plant.(xlsx|csv)",
            "FC*/Analysis/Kinetic.(xlsx|csv)",
        }
        if fc_anchor not in present_ids:
            raise RegistryCompatibilityError(
                f"FC registry rows are present but required family anchor is missing: {fc_anchor}."
            )
        missing_hints = sorted(fc_hints - present_hints)
        if missing_hints:
            raise RegistryCompatibilityError(
                "FC registry rows are present but required source_table_hint value(s) are missing: "
                + ", ".join(missing_hints)
            )
        checked_anchors.append(fc_anchor)
        checked_hints.extend(sorted(fc_hints))

    if any(vid.startswith("psi.vnir.") for vid in present_ids):
        vnir_anchor = "psi.vnir.avg_spectrum.vector"
        vnir_hints = {
            "VNIR*/Analysis/Hc_avgSpectrum.(xlsx|csv)",
            "VNIR*/Analysis/Hc_Plant.(xlsx|csv)",
        }
        if vnir_anchor not in present_ids:
            raise RegistryCompatibilityError(
                f"VNIR registry rows are present but required family anchor is missing: {vnir_anchor}."
            )
        missing_hints = sorted(vnir_hints - present_hints)
        if missing_hints:
            raise RegistryCompatibilityError(
                "VNIR registry rows are present but required source_table_hint value(s) are missing: "
                + ", ".join(missing_hints)
            )
        checked_anchors.append(vnir_anchor)
        checked_hints.extend(sorted(vnir_hints))

    return {
        "registry_root": str(art.root),
        "registry_version": registry_version or None,
        "export_schema_version": export_schema_version or None,
        "source_commit": registry_meta.get("source_commit"),
        "public_release_ready": registry_meta.get("public_release_ready"),
        "row_count": len(concrete_rows),
        "psi_row_count": len(psi_rows),
        "logical_columns_present": sorted(present),
        "required_anchor_ids_checked": sorted(set(checked_anchors)),
        "expected_hints_checked": sorted(set(checked_hints)),
        "boxeed_public_ids_present": sorted(BOXEED_PUBLIC_VARIABLE_IDS & present_ids),
        "boxeed_public_ids_missing": sorted(BOXEED_PUBLIC_VARIABLE_IDS - present_ids),
    }


@dataclass(frozen=True)
class RegistryArtifacts:
    root: Path
    concrete_csv: Path
    internal_json: Path
    miappe_json: Path
    brapi_json: Path
    release_manifest: Path | None = None


@dataclass(frozen=True)
class RegistryMetadata:
    registry_version: str | None
    export_schema_version: str | None
    release_status: str | None
    source_commit: str | None
    public_release_ready: bool | None
    artifact: str | None
    source_root: str


def _read_csv_rows_raw(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Read the canonical CSV without changing its physical schema."""
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        return fieldnames, [dict(r) for r in reader]


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    _, rows = _read_csv_rows_raw(path)
    return [_normalize_registry_row(r) for r in rows]


def _write_csv_rows(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _read_json(path: Path) -> dict:
    obj = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(obj, dict) and isinstance(obj.get("variables"), list):
        obj = dict(obj)
        obj["variables"] = [_normalize_internal_variable(v) if isinstance(v, dict) else v for v in obj["variables"]]
    return obj


def _write_json(path: Path, obj: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _is_git_url(value: str) -> bool:
    text = str(value).strip()
    return text.startswith(("http://", "https://", "ssh://", "git@", "file://")) or text.endswith('.git')


def materialize_registry_source(source: str | Path, *, ref: str | None = None, cache_dir: Path | None = None) -> Path:
    """Return a local registry directory for either a local path or a git URL.

    Remote git sources are cloned into a cache directory so the rest of the
    metadata code can continue to work with a normal filesystem path.
    """
    if isinstance(source, Path):
        return source
    text = str(source).strip()
    if not _is_git_url(text):
        return Path(text)

    cache_root = Path(cache_dir) if cache_dir is not None else Path.home() / '.cache' / 'psi_export_rebuilder' / 'registry'
    cache_root.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{text}@{ref or 'HEAD'}".encode('utf-8')).hexdigest()[:16]
    dest = cache_root / key

    if not dest.exists():
        subprocess.run(['git', 'clone', '--depth', '1', text, str(dest)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ref:
        subprocess.run(['git', '-C', str(dest), 'fetch', '--depth', '1', 'origin', ref], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(['git', '-C', str(dest), 'checkout', ref], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return dest


_EXPECTED = (CONCRETE_CSV, INTERNAL_JSON)


def resolve_registry_root(path: Path) -> Path:
    """Resolve a canonical registry root.

    Accepts either:
    - the actual registry repo root, or
    - a parent directory containing exactly one extracted registry folder.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Registry root does not exist: {path}")

    def _looks_like_root(p: Path) -> bool:
        return all((p / rel).exists() for rel in _EXPECTED)

    if path.is_dir() and _looks_like_root(path):
        return path

    if path.is_dir():
        children = [p for p in path.iterdir() if p.is_dir()]
        if len(children) == 1 and _looks_like_root(children[0]):
            return children[0]

    raise FileNotFoundError(
        f"Could not find canonical registry files under {path}. Expected at least: {CONCRETE_CSV}, {INTERNAL_JSON}"
    )


def open_registry_artifacts(registry_root: Path) -> RegistryArtifacts:
    root = resolve_registry_root(registry_root)
    release_manifest = root / RELEASE_MANIFEST
    return RegistryArtifacts(
        root=root,
        concrete_csv=root / CONCRETE_CSV,
        internal_json=root / INTERNAL_JSON,
        miappe_json=root / MIAPPE_JSON,
        brapi_json=root / BRAPI_JSON,
        release_manifest=release_manifest if release_manifest.exists() else None,
    )


def load_registry_metadata(registry_root: Path) -> RegistryMetadata:
    validate_registry_compatibility(registry_root)
    art = open_registry_artifacts(registry_root)
    internal = _read_json(art.internal_json)
    meta = internal.get("metadata", {}) if isinstance(internal, dict) else {}
    return RegistryMetadata(
        registry_version=meta.get("registry_version"),
        export_schema_version=meta.get("export_schema_version"),
        release_status=meta.get("release_status"),
        source_commit=meta.get("source_commit"),
        public_release_ready=meta.get("public_release_ready") if isinstance(meta.get("public_release_ready"), bool) else None,
        artifact=meta.get("artifact"),
        source_root=str(art.root),
    )


def load_concrete_rows(registry_root: Path) -> list[dict[str, str]]:
    validate_registry_compatibility(registry_root)
    art = open_registry_artifacts(registry_root)
    return _read_csv_rows(art.concrete_csv)


def _truthy_flag(value: str | None) -> bool | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in {"yes", "true", "1"}:
        return True
    if text in {"no", "false", "0"}:
        return False
    return None


def select_package_scope_rows(
    rows: Sequence[dict[str, str]],
    *,
    include_components: Sequence[str] = DEFAULT_INCLUDE_COMPONENTS,
    require_in_bundle: bool | None = None,
) -> list[dict[str, str]]:
    include_set = set(include_components)
    selected: list[dict[str, str]] = []
    for row in rows:
        component = (row.get("component") or "").strip()
        if include_set and component not in include_set:
            continue
        if require_in_bundle is not None:
            flag = _truthy_flag(row.get("in_bundle"))
            if flag is None or flag != require_in_bundle:
                continue
        selected.append(dict(row))
    selected.sort(key=lambda r: r.get("variable_id", ""))
    return selected


def selected_variable_ids(rows: Sequence[dict[str, str]]) -> list[str]:
    ids = [r.get("variable_id", "") for r in rows if r.get("variable_id")]
    return sorted(set(ids))


_IDENTIFIER_KEYS = (
    "variable_id",
    "variableId",
    "observation_variable_id",
    "observationVariableDbId",
    "id",
)


def _item_identifier(item: dict[str, Any]) -> str:
    """Return the canonical variable identifier from supported registry shapes.

    The governed registry has used both snake_case and camelCase fields, and
    the MIAPPE-aligned and BrAPI-shaped exports have appeared as either a
    top-level ``variables`` array or a BrAPI ``result.data`` payload.  Package
    scoping must therefore key off the semantic identifier rather than one
    historical field name.
    """
    for key in _IDENTIFIER_KEYS:
        value = item.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _variables_array(obj: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(obj, dict) and isinstance(obj.get("variables"), list):
        return [v for v in obj["variables"] if isinstance(v, dict)]
    return []


def _brapi_data_array(obj: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(obj, dict):
        return []
    result = obj.get("result")
    if isinstance(result, dict) and isinstance(result.get("data"), list):
        return [v for v in result["data"] if isinstance(v, dict)]
    # Current governed registry export is a lightweight static artifact with a
    # top-level ``variables`` array, not a live BrAPI endpoint response.
    return _variables_array(obj)


def build_scope_report(
    concrete_rows: Sequence[dict[str, str]],
    selected_rows: Sequence[dict[str, str]],
    *,
    include_components: Sequence[str] = DEFAULT_INCLUDE_COMPONENTS,
) -> dict:
    total_by_component = Counter((r.get("component") or "") for r in concrete_rows)
    selected_by_component = Counter((r.get("component") or "") for r in selected_rows)
    excluded_by_component = {
        k: total_by_component.get(k, 0) - selected_by_component.get(k, 0)
        for k in sorted(total_by_component)
    }
    return {
        "package_scope": PACKAGE_SCOPE,
        "included_components": list(include_components),
        "excluded_components": sorted(
            k for k, v in excluded_by_component.items() if k and v > 0 and k not in include_components
        ),
        "selected_variable_count": len(selected_rows),
        "total_variable_count": len(concrete_rows),
        "counts_by_component": dict(total_by_component),
        "selected_counts_by_component": dict(selected_by_component),
        "excluded_counts_by_component": excluded_by_component,
        "notes": [
            "Only canonical registry rows backed directly by PSI export entities are included.",
            "Downstream external-pipeline variables remain part of the canonical registry but are excluded from this package scope.",
            "Boxeed seed traits and seed images are included because Boxeed is part of HADES and exported by PSI.",
        ],
    }


def _subset_internal_json(internal_obj: dict, selected_ids: set[str], scope_report: dict) -> dict:
    vars_in = _variables_array(internal_obj) if isinstance(internal_obj, dict) else []
    vars_out = [v for v in vars_in if _item_identifier(v) in selected_ids]
    meta = dict(internal_obj.get("metadata", {})) if isinstance(internal_obj, dict) else {}
    meta.update(
        {
            "artifact": "internal_registry.package_scope.json",
            "package_scope": PACKAGE_SCOPE,
            "selected_variable_count": len(vars_out),
        }
    )
    return {"metadata": meta, "scope": scope_report, "variables": vars_out}


def _subset_miappe_json(miappe_obj: dict, selected_ids: set[str], scope_report: dict) -> dict:
    vars_in = _variables_array(miappe_obj) if isinstance(miappe_obj, dict) else []
    vars_out = [v for v in vars_in if _item_identifier(v) in selected_ids]
    meta = dict(miappe_obj.get("metadata", {})) if isinstance(miappe_obj, dict) else {}
    meta.update(
        {
            "artifact": "miappe_variables.package_scope.json",
            "package_scope": PACKAGE_SCOPE,
            "selected_variable_count": len(vars_out),
        }
    )
    return {"metadata": meta, "scope": scope_report, "variables": vars_out}


def _subset_brapi_json(brapi_obj: dict, selected_ids: set[str], scope_report: dict) -> dict:
    data_in = _brapi_data_array(brapi_obj) if isinstance(brapi_obj, dict) else []
    data_out = [v for v in data_in if _item_identifier(v) in selected_ids]
    meta = dict(brapi_obj.get("metadata", {})) if isinstance(brapi_obj, dict) else {}
    meta.update(
        {
            "artifact": "brapi_observation_variables.package_scope.json",
            "package_scope": PACKAGE_SCOPE,
            "selected_variable_count": len(data_out),
            "source_payload_shape": "result.data" if isinstance((brapi_obj or {}).get("result"), dict) else "variables",
        }
    )
    # Package-scoped BrAPI remains a static BrAPI-shaped export, so normalize the
    # package output to the conventional response container even when the source
    # registry used a top-level variables array.
    return {"metadata": meta, "scope": scope_report, "result": {"data": data_out}}


def write_package_scope_registry(
    *,
    registry_root: Path,
    out_dir: Path,
    include_components: Sequence[str] = DEFAULT_INCLUDE_COMPONENTS,
    require_in_bundle: bool | None = None,
) -> dict[str, Path]:
    """Write package-scoped registry exports derived from the canonical repo."""
    out_dir.mkdir(parents=True, exist_ok=True)
    guard_report = validate_registry_compatibility(registry_root)
    art = open_registry_artifacts(registry_root)
    canonical_fieldnames, canonical_raw_rows = _read_csv_rows_raw(art.concrete_csv)
    concrete_rows = [_normalize_registry_row(r) for r in canonical_raw_rows]
    selected_rows = select_package_scope_rows(
        concrete_rows,
        include_components=include_components,
        require_in_bundle=require_in_bundle,
    )
    selected_ids = set(selected_variable_ids(selected_rows))
    scope_report = build_scope_report(concrete_rows, selected_rows, include_components=include_components)

    # CSV subset: preserve the canonical public 1.x column schema and source ordering.
    # Internal aliases used by the rebuilder must not leak into this upstream-shaped artifact.
    selected_ids_for_csv = set(selected_ids)
    selected_raw_rows = [
        row for row in canonical_raw_rows
        if str(_normalize_registry_row(row).get("variable_id") or "").strip() in selected_ids_for_csv
    ]
    concrete_out = out_dir / "variable_registry.package_scope.concrete.csv"
    _write_csv_rows(concrete_out, selected_raw_rows, canonical_fieldnames)

    internal_out = out_dir / "internal_registry.package_scope.json"
    _write_json(internal_out, _subset_internal_json(_read_json(art.internal_json), selected_ids, scope_report))

    out_paths: dict[str, Path] = {
        "concrete_csv": concrete_out,
        "internal_json": internal_out,
    }

    if art.miappe_json.exists():
        miappe_out = out_dir / "miappe_variables.package_scope.json"
        _write_json(miappe_out, _subset_miappe_json(_read_json(art.miappe_json), selected_ids, scope_report))
        out_paths["miappe_json"] = miappe_out

    if art.brapi_json.exists():
        brapi_out = out_dir / "brapi_observation_variables.package_scope.json"
        _write_json(brapi_out, _subset_brapi_json(_read_json(art.brapi_json), selected_ids, scope_report))
        out_paths["brapi_json"] = brapi_out

    scope_out = out_dir / "registry_scope.json"
    _write_json(scope_out, scope_report)
    out_paths["scope"] = scope_out

    source_meta = {
        "compatibility_guard": guard_report,
        "canonical_registry_root": str(art.root),
        "canonical_artifacts": {
            "concrete_csv": str(art.concrete_csv),
            "internal_json": str(art.internal_json),
            "miappe_json": str(art.miappe_json) if art.miappe_json.exists() else None,
            "brapi_json": str(art.brapi_json) if art.brapi_json.exists() else None,
            "release_manifest": str(art.release_manifest) if art.release_manifest else None,
        },
        "filter": {
            "package_scope": PACKAGE_SCOPE,
            "include_components": list(include_components),
            "require_in_bundle": require_in_bundle,
        },
    }
    source_meta_out = out_dir / "registry_source.json"
    _write_json(source_meta_out, source_meta)
    out_paths["source"] = source_meta_out
    return out_paths
