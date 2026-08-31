"""Scan PSI user export.

This module implements Step 1 of the work plan:
- remove empty dirs / empty tables (optional)
- emit a high-level manifest-style summary of sensor usage

For now this writes simple JSON summaries; later steps will build a full manifest.jsonl.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from psi_export_rebuilder.adapters.base import PsiAdapter
from psi_export_rebuilder.indexing.tables import is_header_only_table


@dataclass
class SensorUsage:
    name: str
    present: bool
    measurement_exists: bool
    measurement_file_count: int
    analysis_exists: bool
    analysis_file_count: int
    used: bool
    notes: Optional[str] = None


def _count_files(p: Path) -> int:
    if not p.exists():
        return 0
    return sum(1 for x in p.rglob("*") if x.is_file())


def is_empty_table(path: Path) -> bool:
    """True if a tabular file contains only a header row."""
    try:
        return is_header_only_table(path)
    except Exception:
        return False


def scan_user_export(adapter: PsiAdapter, out_dir: Path, remove_empty: bool = False) -> Path:
    root = adapter.user_export_root
    out_dir.mkdir(parents=True, exist_ok=True)

    sensors = adapter.sensors()
    usage: List[SensorUsage] = []
    removed_paths: List[str] = []
    empty_tables: List[Dict[str, Any]] = []

    # --- sensor folders ---
    for s in sensors:
        meas_ct = _count_files(s.measurement_dir)
        ana_ct = _count_files(s.analysis_dir)
        measurement_exists = s.measurement_dir.exists()
        analysis_exists = s.analysis_dir.exists()
        used = meas_ct > 0
        notes = None
        if not measurement_exists:
            notes = "Measurement dir missing"
        elif meas_ct == 0:
            notes = "Measurement empty; sensor likely unused"

        usage.append(
            SensorUsage(
                name=s.name,
                present=True,
                measurement_exists=measurement_exists,
                measurement_file_count=meas_ct,
                analysis_exists=analysis_exists,
                analysis_file_count=ana_ct,
                used=used,
                notes=notes,
            )
        )

        if remove_empty and measurement_exists and meas_ct == 0:
            # Remove entire sensor folder (safe for HADES by your description)
            try:
                shutil.rmtree(root / s.name)
                removed_paths.append(str((root / s.name).relative_to(root)))
            except Exception as e:
                removed_paths.append(f"FAILED_REMOVE:{s.name}:{e}")

    # --- root-level empty tables ---
    for base in ["LiquidHandling", "Seeding"]:
        # Root-level tables may be exported as XLSX or CSV.
        p = None
        for suf in (".xlsx", ".csv"):
            cand = root / f"{base}{suf}"
            if cand.exists():
                p = cand
                break
        if p is not None and p.exists():
            empty = is_empty_table(p)
            if empty:
                empty_tables.append(
                    {
                        "path": p.name,
                        "kind": "root_table",
                        "meaning_of_empty_sheet": "auto_feature_unused",
                        "notes": "Header-only table; feature not used in this batch.",
                    }
                )
            if remove_empty and empty:
                try:
                    p.unlink()
                    removed_paths.append(p.name)
                except Exception as e:
                    removed_paths.append(f"FAILED_REMOVE:{p.name}:{e}")

    # --- sensor-side Analysis xlsx tables ---
    # These can be header-only even when Measurement exists: indicates PSI auto-measurement was not enabled.
    for s in adapter.sensors():
        if not s.analysis_dir.exists():
            continue
        for p in list(s.analysis_dir.rglob("*.xlsx")) + list(s.analysis_dir.rglob("*.csv")):
            if not p.is_file():
                continue
            rel = str(p.relative_to(root)).replace("\\", "/")
            empty = is_empty_table(p)
            if empty:
                empty_tables.append(
                    {
                        "path": rel,
                        "kind": "analysis_table",
                        "sensor": s.name,
                        "meaning_of_empty_sheet": "auto_measurement_unused",
                        "notes": "Header-only table; PSI auto-measurement likely disabled for this table.",
                    }
                )
                if remove_empty:
                    try:
                        p.unlink()
                        removed_paths.append(rel)
                    except Exception as e:
                        removed_paths.append(f"FAILED_REMOVE:{rel}:{e}")

    # --- tray profiles presence ---
    tray_dir = adapter.tray_profiles_dir()
    tray_present = bool(tray_dir and tray_dir.exists())

    # --- boxeed seed images ---
    boxeed_seed_images = []
    try:
        if hasattr(adapter, "boxeed_seed_images"):
            boxeed_seed_images = [p.name for p in getattr(adapter, "boxeed_seed_images")()]
    except Exception:
        boxeed_seed_images = []

    # --- action protocols ---
    action_protocols = []
    try:
        if hasattr(adapter, "action_protocol_files"):
            action_protocols = [p.name for p in getattr(adapter, "action_protocol_files")()]
    except Exception:
        action_protocols = []

    report: Dict[str, Any] = {
        "module": adapter.module_name(),
        "export_root": str(root),
        "tray_profiles_present": tray_present,
        "action_protocol_files": action_protocols,
        "boxeed_seed_images_at_root": boxeed_seed_images,
        "sensors": [asdict(u) for u in usage],
        "empty_tables": empty_tables,
        "removed_paths": removed_paths,
        "notes": {
            "meaning_of_empty_sensor": "If <SENSOR>/Measurement is empty, that sensor was unused in this batch.",
            "meaning_of_empty_liquidhandling": "LiquidHandling.xlsx may be present with only header row when auto liquid handling was not applied.",
            "meaning_of_empty_seeding": "Seeding.xlsx may be present with only header row when Boxeed was not used.",
            "meaning_of_empty_analysis_table": "Analysis/*.xlsx may be present with only header row when PSI auto-measurement for that output was not enabled.",
        },
    }

    out_path = out_dir / "scan_report.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Also write a minimal 'sensor_usage.json' for quick consumption
    sensor_usage_path = out_dir / "sensor_usage.json"
    sensor_usage_path.write_text(
        json.dumps({u.name: u.used for u in usage}, indent=2), encoding="utf-8"
    )

    return out_path
