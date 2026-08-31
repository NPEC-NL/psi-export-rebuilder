"""Build a lightweight manifest and index for a PSI user export.

This is a pragmatic "Step 1.5" between scan and full rebuilding.

It produces:
  - trayprofiles_index.json   (plate -> plant mapping)
  - manifest.jsonl            (one record per file with parsed metadata)

The manifest is intentionally not a full Data Descriptor 'Data Records'.
It is designed to:
  - make the export queryable
  - allow stable linking from derived tables -> source images
  - support later dedup/transforms without re-parsing

For now this module is HADES-focused, but the core logic is adapter-driven.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from psi_export_rebuilder.adapters.base import TrayPlantRow
from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.indexing.mime import guess_mime, guess_modality, guess_role
from psi_export_rebuilder.indexing.tables import is_header_only_table, table_header


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def build_hades_manifest(
    user_export_root: Path,
    out_dir: Path,
    *,
    include_parameter_images: bool = False,
    include_all_files: bool = False,
    tray_rows_override: Dict[str, list[TrayPlantRow]] | None = None,
) -> Dict[str, Path]:
    """Build manifest + tray profile index for a HADES user export.

    Parameters
    ----------
    include_all_files:
        When false, index the curated HADES file families used by the normal
        rebuilt-product workflow.  When true, also add every remaining file
        under ``user_export_root``.  This is intended for repository-browsable
        deposits where each deposited file should be represented in the manifest,
        including transform-layer outputs such as optional JXL files without
        adding those formats to the native HADES adapter grammar.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    adapter = HadesAdapter(user_export_root)

    tray = tray_rows_override or adapter.load_trayprofiles()
    tray_out = out_dir / "trayprofiles_index.json"
    _write_json(
        tray_out,
        {
            plate: [asdict(r) for r in rows]
            for plate, rows in sorted(tray.items(), key=lambda kv: kv[0])
        },
    )

    manifest_out = out_dir / "manifest.jsonl"
    n = 0
    seen: set[str] = set()

    def write_record(f, p: Path, *, sensor: str | None, plate: str | None = None) -> bool:
        rel = str(p.relative_to(user_export_root)).replace("\\", "/")
        if rel in seen:
            return False
        seen.add(rel)
        rec = _build_record_for_path(adapter, tray, p, rel, sensor=sensor)
        if plate is not None:
            rec["plate_name"] = plate
            rec["plant_count"] = len(tray.get(plate, []))
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True

    with manifest_out.open("w", encoding="utf-8") as f:
        # --- root-level files ---
        for p in adapter.iter_root_files():
            if write_record(f, p, sensor=None):
                n += 1

        # --- tray profile xlsx ---
        for p in adapter.iter_trayprofile_files():
            plate = adapter.parse_plate_name_from_trayprofile(p)
            if write_record(f, p, sensor="TRAYPROFILES", plate=plate):
                n += 1

        # --- per-sensor files ---
        for s in adapter.sensors():
            for p in adapter.sensor_measurement_files(s.name):
                if write_record(f, p, sensor=s.name):
                    n += 1
            for p in adapter.sensor_analysis_files(s.name, include_parameter_images=include_parameter_images):
                if write_record(f, p, sensor=s.name):
                    n += 1

            # The final output product may be indexed after packaging, when
            # large sensor subtrees have been converted to archives such as
            # FC1/Measurement.tar.zst.  These are deposited files and must be
            # represented in the package manifest even though the open
            # Measurement/Analysis folders are no longer present.
            for p in adapter.sensor_packaged_archive_files(s.name):
                if write_record(f, p, sensor=s.name):
                    n += 1

        if include_all_files:
            sensor_names = {s.name for s in adapter.sensors()}
            for p in sorted(user_export_root.rglob("*")):
                if not p.is_file():
                    continue
                try:
                    first = p.relative_to(user_export_root).parts[0]
                except Exception:
                    first = ""
                sensor = first if first in sensor_names else ("TRAYPROFILES" if first == "TrayProfiles" else None)
                if write_record(f, p, sensor=sensor):
                    n += 1

    summary_out = out_dir / "manifest_summary.json"
    _write_json(
        summary_out,
        {
            "module": adapter.module_name(),
            "export_root": str(user_export_root),
            "manifest": str(manifest_out),
            "trayprofiles_index": str(tray_out),
            "file_count": n,
            "include_all_files": bool(include_all_files),
        },
    )

    return {"manifest": manifest_out, "trayprofiles_index": tray_out, "summary": summary_out}


def _build_record_for_path(
    adapter: HadesAdapter,
    tray: Dict[str, Any],
    p: Path,
    rel: str,
    *,
    sensor: Optional[str],
) -> Dict[str, Any]:
    mi = guess_mime(p)
    rec: Dict[str, Any] = {
        "rel_path": rel,
        "name": p.name,
        "size_bytes": p.stat().st_size,
        "content_type": mi.content_type,
        "kind": mi.kind,
        "role": guess_role(rel),
        "modality": guess_modality(rel),
        "sensor": sensor,
    }

    # filename parsing for measurement acquisitions
    parsed = adapter.parse_sensor_filename(p.name)
    if parsed is not None:
        # External experiment id often appears as prefix in plate_name (e.g., exp62_...)
        ext_exp = None
        for token in parsed.plate_name.split("_"):
            if token.lower().startswith("exp") and token[3:].isdigit():
                ext_exp = token
                break
        rec.update(
            {
                "machine_expid": parsed.machine_expid,
                "round": parsed.round,
                "ts": parsed.ts,
                "external_expid": ext_exp,
                "plate_name": parsed.plate_name,
                "sensor": parsed.sensor,
                "rest": parsed.rest,
                "plant_count": len(tray.get(parsed.plate_name, [])),
            }
        )

    ap = adapter.parse_action_protocol_name(p.name)
    if ap is not None:
        rec.update(ap)

    bx = adapter.parse_boxeed_seed_image_name(p.name)
    if bx is not None:
        rec.update({"boxeed_ts": bx["ts"], "plant_id": bx["plant_id"], "side": bx["side"]})

    # Lightweight table introspection for Analysis tables (XLSX or CSV)
    if p.suffix.lower() in (".xlsx", ".csv") and "/analysis/" in rel.lower():
        try:
            hdr = table_header(p)
            rec["table_headers"] = hdr
            rec["table_header_count"] = len(hdr)
            rec["table_header_only"] = is_header_only_table(p)
        except Exception as e:
            rec["table_read_error"] = str(e)

    return rec
