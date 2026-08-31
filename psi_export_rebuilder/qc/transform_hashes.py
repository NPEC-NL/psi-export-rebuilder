"""QC: lossless transform hash checks.

This module consumes logs produced by transforms:
- TIFF chunk store index.jsonl
- PNG->JXL conversion jsonl logs

and produces a summary report suitable for a Data Descriptor's
"Technical Validation".

Design:
- We do NOT recompute hashes for *all* large files by default.
- We summarize what was computed during transforms.
- Optional sampling (future): recompute pixel hashes from originals.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

import random
from psi_export_rebuilder.indexing.hash import hash_image_pixels_gdal


def _pixel_hash_tif_streaming(tif_path: Path, *, algo: str = "sha256") -> str:
    """Compute pixel hash for TIFF using the same algorithm as the chunk store.

    IMPORTANT: Must match `indexing.hash.hash_image_pixels_gdal` and the pixel_hash stored
    in `transforms.tif_chunk` index.jsonl.
    """
    return hash_image_pixels_gdal(tif_path, algo=algo, block_rows=256)


def _read_jsonl(path: Path) -> List[dict]:
    out: List[dict] = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            out.append(json.loads(ln))
    return out


def qc_tif_chunk_index(index_jsonl: Path) -> Dict:
    entries = _read_jsonl(index_jsonl)
    algo = None
    for e in entries:
        algo = e.get("hash_algo") or e.get("pixel_hash_algo") or algo
        break
    return {
        "tif_chunk_index": str(index_jsonl),
        "entry_count": len(entries),
        "hash_algo": algo,
        "unique_pixel_hash_count": len({e.get("pixel_hash") for e in entries if e.get("pixel_hash")}),
        "missing_pixel_hash_count": sum(1 for e in entries if not e.get("pixel_hash")),
    }


def qc_png_jxl_logs(log_jsonl: Path) -> Dict:
    entries = _read_jsonl(log_jsonl)
    converted = sum(1 for e in entries if e.get("ok"))
    failed = sum(1 for e in entries if not e.get("ok"))
    validated = sum(1 for e in entries if "pixel_hash_match" in e)
    mismatched = sum(1 for e in entries if e.get("pixel_hash_match") is False)

    return {
        "png_jxl_log": str(log_jsonl),
        "entry_count": len(entries),
        "converted": converted,
        "failed": failed,
        "validated": validated,
        "pixel_hash_mismatched": mismatched,
    }


def qc_transforms(
    *,
    out_path: Path,
    tif_chunk_index: Optional[Path] = None,
    png_jxl_logs: Optional[List[Path]] = None,
    user_export_root: Optional[Path] = None,
    validate_tif_sample: int = 0,
    seed: int = 123,
) -> Path:
    report: Dict = {
        "tif_chunk": None,
        "png_jxl": [],
    }

    if tif_chunk_index is not None and Path(tif_chunk_index).exists():
        idx_path = Path(tif_chunk_index)
        report["tif_chunk"] = qc_tif_chunk_index(idx_path)

        # Optional: recompute pixel hashes for a sample of original TIFFs to validate chunking.
        if validate_tif_sample > 0 and user_export_root is not None:
            entries = _read_jsonl(idx_path)
            rng = random.Random(seed)
            sample = rng.sample(entries, k=min(validate_tif_sample, len(entries)))
            mismatches = []
            validated = 0
            for e in sample:
                rel = e.get("rel_path") or e.get("tif_rel_path") or e.get("path")
                ph = e.get("pixel_hash")
                algo = (e.get("hash_algo") or e.get("pixel_hash_algo") or "sha256").lower()
                if not rel or not ph:
                    continue
                tif_path = Path(user_export_root) / rel
                if not tif_path.exists():
                    mismatches.append({"rel_path": rel, "reason": "missing_original"})
                    continue
                try:
                    ph2 = _pixel_hash_tif_streaming(tif_path, algo="sha256" if algo == "sha256" else "md5")
                except Exception as ex:
                    mismatches.append({"rel_path": rel, "reason": "hash_error", "error": str(ex)})
                    continue
                validated += 1
                if ph2 != ph:
                    mismatches.append({"rel_path": rel, "expected": ph, "got": ph2})
            report["tif_chunk_validation"] = {
                "validated": validated,
                "mismatch_count": len([m for m in mismatches if m.get("expected")]),
                "mismatches": mismatches,
            }

    if png_jxl_logs:
        for p in png_jxl_logs:
            p = Path(p)
            if p.exists():
                report["png_jxl"].append(qc_png_jxl_logs(p))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path
