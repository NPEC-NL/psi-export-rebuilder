"""Observation-unit and external-metadata helpers.

The canonical registry may span more variables than the PSI export rebuilder can
materialize. This module focuses on stable observation-unit metadata that *is*
derivable from the export itself, with optional researcher-provided enrichment.
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from psi_export_rebuilder.adapters.base import TrayPlantRow
from psi_export_rebuilder.adapters.hades import HadesAdapter


TEMPLATE_COLUMNS = [
    "study_id",
    "tray_id",
    "observation_unit_id",
    "position",
    "plant_name",
    "plant_info",
    "species",
    "genotype",
    "treatment",
    "microbe_strain",
    "inoculum",
    "media",
    "notes",
]

LEGACY_KEY_ALIASES = {
    "study_id": ("study_id", "Experiment ID"),
    "tray_id": ("tray_id", "Tray ID"),
    "observation_unit_id": ("observation_unit_id", "Plant ID"),
    "position": ("position", "Position"),
    "plant_name": ("plant_name", "Plant Name"),
    "plant_info": ("plant_info", "Plant Info"),
}

EXTERNAL_EXTRA_COLUMNS = [c for c in TEMPLATE_COLUMNS if c not in {"study_id", "tray_id", "observation_unit_id", "position", "plant_name", "plant_info"}]


def _infer_study_id(plate_name: str) -> str:
    token = plate_name.split("_")[0]
    return token if token.lower().startswith("exp") else token


def write_external_metadata_template(
    user_export_root: Path,
    out_csv: Path,
    *,
    extra_columns: List[str] | None = None,
    tray_rows_override: dict[str, list[TrayPlantRow]] | None = None,
) -> Path:
    """Write a normalized external metadata template keyed by observation_unit_id."""
    adapter = HadesAdapter(user_export_root)
    tray = tray_rows_override or adapter.load_trayprofiles()

    extra_columns = extra_columns or list(EXTERNAL_EXTRA_COLUMNS)
    header = [
        "study_id",
        "tray_id",
        "observation_unit_id",
        "position",
        "plant_name",
        "plant_info",
    ] + extra_columns

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        for plate_name, rows in sorted(tray.items(), key=lambda kv: kv[0]):
            study_id = _infer_study_id(plate_name)
            for r in rows:
                w.writerow(
                    [
                        study_id,
                        plate_name,
                        r.plant_id,
                        r.position,
                        r.plant_name or "",
                        r.plant_info or "",
                    ]
                    + ["" for _ in extra_columns]
                )
    return out_csv


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
        return list(csv.DictReader(f))


def _find_value(row: dict[str, str], aliases: Iterable[str]) -> str:
    for key in aliases:
        if key in row and row[key] not in (None, ""):
            return str(row[key]).strip()
    return ""


def load_external_metadata(path: Path) -> tuple[dict[str, dict[str, str]], list[str]]:
    rows = _read_csv_rows(path)
    if not rows:
        return {}, []

    merged: dict[str, dict[str, str]] = {}
    extra_cols: list[str] = []
    for row in rows:
        observation_unit_id = _find_value(row, LEGACY_KEY_ALIASES["observation_unit_id"])
        if not observation_unit_id:
            continue
        normalized = {
            "study_id": _find_value(row, LEGACY_KEY_ALIASES["study_id"]),
            "tray_id": _find_value(row, LEGACY_KEY_ALIASES["tray_id"]),
            "observation_unit_id": observation_unit_id,
            "position": _find_value(row, LEGACY_KEY_ALIASES["position"]),
            "plant_name": _find_value(row, LEGACY_KEY_ALIASES["plant_name"]),
            "plant_info": _find_value(row, LEGACY_KEY_ALIASES["plant_info"]),
        }
        for k, v in row.items():
            if k in {alias for aliases in LEGACY_KEY_ALIASES.values() for alias in aliases}:
                continue
            if k not in extra_cols:
                extra_cols.append(k)
            normalized[k] = "" if v is None else str(v).strip()
        merged[observation_unit_id] = normalized
    return merged, extra_cols


def build_observation_units(
    user_export_root: Path,
    *,
    external_metadata_csv: Path | None = None,
    tray_rows_override: dict[str, list[TrayPlantRow]] | None = None,
) -> tuple[list[dict[str, str]], dict]:
    adapter = HadesAdapter(user_export_root)
    tray = tray_rows_override or adapter.load_trayprofiles()
    external = {}
    external_cols: list[str] = []
    if external_metadata_csv and Path(external_metadata_csv).exists():
        external, external_cols = load_external_metadata(Path(external_metadata_csv))

    rows: list[dict[str, str]] = []
    counts_by_study = Counter()
    counts_by_tray = Counter()
    with_external = 0

    for tray_id, tray_rows in sorted(tray.items(), key=lambda kv: kv[0]):
        study_id = _infer_study_id(tray_id)
        for r in tray_rows:
            obs = {
                "study_id": study_id,
                "tray_id": tray_id,
                "observation_unit_id": r.plant_id,
                "position": r.position,
                "plant_name": r.plant_name or "",
                "plant_info": r.plant_info or "",
                "valid_from": r.valid_from or "",
                "valid_to": r.valid_to or "",
            }
            ext = external.get(r.plant_id, {})
            if ext:
                with_external += 1
            for col in external_cols:
                obs[col] = ext.get(col, "")
            rows.append(obs)
            counts_by_study[study_id] += 1
            counts_by_tray[tray_id] += 1

    summary = {
        "study_count": len(counts_by_study),
        "tray_count": len(counts_by_tray),
        "observation_unit_count": len(rows),
        "counts_by_study": dict(counts_by_study),
        "counts_by_tray": dict(counts_by_tray),
        "external_metadata_rows_merged": with_external,
        "external_metadata_columns": external_cols,
    }
    return rows, summary


def write_observation_units(
    user_export_root: Path,
    out_tsv: Path,
    *,
    external_metadata_csv: Path | None = None,
    tray_rows_override: dict[str, list[TrayPlantRow]] | None = None,
) -> dict[str, Path]:
    rows, summary = build_observation_units(
        user_export_root,
        external_metadata_csv=external_metadata_csv,
        tray_rows_override=tray_rows_override,
    )
    out_tsv.parent.mkdir(parents=True, exist_ok=True)

    # Deterministic field order.
    base_cols = [
        "study_id",
        "tray_id",
        "observation_unit_id",
        "position",
        "plant_name",
        "plant_info",
        "valid_from",
        "valid_to",
    ]
    extra_cols = sorted(set().union(*(r.keys() for r in rows)) - set(base_cols)) if rows else []
    fieldnames = base_cols + extra_cols
    with out_tsv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, delimiter="\t")
        w.writeheader()
        w.writerows(rows)

    summary_path = out_tsv.with_name(out_tsv.stem + "_summary.json")
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"observation_units": out_tsv, "summary": summary_path}
