"""Lossless PNG <-> JXL conversion utilities.

Refactored from your existing `jxl_test.py` script.

Design goals:
- Provide a programmatic API plus a small CLI wrapper later.
- Keep conversions *lossless* (cjxl -d 0 --lossless_jpeg=0).
- Provide optional pixel validation via ffmpeg framehash (sha256).

Important:
- Do NOT assume any PSI-specific directory (e.g., /Analysis). This converter is
  generic and can be applied to *any* directory tree that contains PNGs.
- Conversion events and (optionally) pixel hashes are logged for audit/QC.

Notes:
- This module shells out to external tools `cjxl` and `djxl`.
- Validation also requires `ffmpeg`.

- Provide a pure-python pixel hash (Pillow) fallback if ffmpeg is unavailable.
"""

from __future__ import annotations

import json
import random
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

import hashlib

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None


@dataclass
class JxlToolchain:
    cjxl: Path
    djxl: Path
    ffmpeg: str = "ffmpeg"


def _run(cmd: List[str], cwd: Optional[Path] = None) -> str:
    p = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd)}\nSTDERR:\n{p.stderr}")
    return p.stdout


def list_pngs(input_dir: Path, *, only_original: bool = True) -> List[Path]:
    imgs: List[Path] = []
    for p in input_dir.iterdir():
        if not p.is_file():
            continue
        if p.suffix.lower() != ".png":
            continue
        if only_original and not p.name.endswith("_Original.png"):
            continue
        imgs.append(p)
    imgs.sort()
    return imgs


def iter_pngs_recursive(root: Path) -> Iterable[Path]:
    for p in root.rglob("*.png"):
        if p.is_file():
            yield p


def encode_lossless(tool: JxlToolchain, png: Path, out_jxl: Path) -> None:
    out_jxl.parent.mkdir(parents=True, exist_ok=True)
    _run([str(tool.cjxl), str(png), str(out_jxl), "-d", "0", "--lossless_jpeg=0"])


def decode(tool: JxlToolchain, jxl: Path, out_png: Path) -> None:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    _run([str(tool.djxl), str(jxl), str(out_png)])


def ffmpeg_framehash_sha256(ffmpeg: str, image_path: Path) -> str:
    out = _run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(image_path),
            "-vf",
            "format=rgb24",
            "-f",
            "framehash",
            "-hash",
            "sha256",
            "pipe:1",
        ]
    )
    lines = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.startswith("#")]
    if not lines:
        raise RuntimeError(f"No framehash produced for {image_path}")
    parts = [x.strip() for x in lines[-1].split(",")]
    if len(parts) < 6:
        raise RuntimeError(f"Unexpected framehash line: {lines[-1]}")
    return parts[5]


def pillow_pixel_sha256(png_path: Path) -> str:
    """Compute a pixel hash for PNG using Pillow.

    Returns sha256 over (mode, size, raw_bytes).
    """
    if Image is None:
        raise RuntimeError("Pillow is not available; cannot compute pixel hash via Pillow")
    with Image.open(png_path) as im:
        im.load()
        mode = im.mode
        size = im.size
        raw = im.tobytes()
    h = hashlib.sha256()
    h.update(mode.encode("utf-8"))
    h.update(b"\0")
    h.update(str(size[0]).encode("ascii"))
    h.update(b"x")
    h.update(str(size[1]).encode("ascii"))
    h.update(b"\0")
    h.update(raw)
    return h.hexdigest()


def convert_dir(
    *,
    input_dir: Path,
    tool: JxlToolchain,
    out_jxl_dir: Optional[Path] = None,
    only_original: bool = True,
    validate_sample: int = 0,
    validate_all: bool = False,
    seed: int = 123,
) -> dict:
    """Convert all matching PNGs in a directory to lossless JXL.

    Returns a report dict (also suitable for writing as JSON).
    """
    input_dir = input_dir.resolve()
    out_jxl_dir = (out_jxl_dir or (input_dir / "jxl_lossless"))
    out_jxl_dir.mkdir(parents=True, exist_ok=True)

    pngs = list_pngs(input_dir, only_original=only_original)
    jxls: List[Path] = []

    for png in pngs:
        out = out_jxl_dir / (png.stem + ".jxl")
        encode_lossless(tool, png, out)
        jxls.append(out)

    failures: List[str] = []
    validated = 0

    if validate_all or validate_sample > 0:
        rng = random.Random(seed)
        indices = list(range(len(pngs)))
        if validate_all:
            sample_idx = indices
        else:
            k = min(validate_sample, len(indices))
            sample_idx = rng.sample(indices, k)

        tmp_restore = out_jxl_dir / "_tmp_restore"
        tmp_restore.mkdir(parents=True, exist_ok=True)

        for idx in sample_idx:
            orig = pngs[idx]
            jxl = out_jxl_dir / (orig.stem + ".jxl")
            tmp_png = tmp_restore / orig.name
            if not tmp_png.exists():
                decode(tool, jxl, tmp_png)
            h1 = ffmpeg_framehash_sha256(tool.ffmpeg, orig)
            h2 = ffmpeg_framehash_sha256(tool.ffmpeg, tmp_png)
            if h1 != h2:
                failures.append(orig.name)
            validated += 1

    report = {
        "input_dir": str(input_dir),
        "count_png": len(pngs),
        "count_jxl": len(jxls),
        "out_jxl_dir": str(out_jxl_dir),
        "validated_count": validated,
        "failures": failures,
    }
    return report


def convert_tree(
    *,
    input_root: Path,
    out_root: Path,
    tool: JxlToolchain,
    validate_sample: int = 0,
    validate_all: bool = False,
    seed: int = 123,
    log_jsonl: Optional[Path] = None,
    compute_png_pixel_hash: bool = True,
) -> dict:
    """Convert all PNGs under input_root (recursive) to lossless JXL.

    - Output mirrors the relative tree under out_root.
    - Writes a JSONL log of conversion events if log_jsonl is provided.
    - Pixel hash of original PNG can be computed (Pillow) and logged.
    - Optional validation decodes JXL back to PNG and compares pixel hashes.
    """
    input_root = input_root.resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    if log_jsonl is not None:
        log_jsonl.parent.mkdir(parents=True, exist_ok=True)

    pngs = sorted(iter_pngs_recursive(input_root))
    rng = random.Random(seed)
    indices = list(range(len(pngs)))
    if validate_all:
        sample_idx = set(indices)
    elif validate_sample > 0:
        k = min(validate_sample, len(indices))
        sample_idx = set(rng.sample(indices, k))
    else:
        sample_idx = set()

    tmp_restore = out_root / "_tmp_restore"
    if sample_idx:
        tmp_restore.mkdir(parents=True, exist_ok=True)

    failures: List[str] = []
    converted = 0
    validated = 0

    log_f = None
    if log_jsonl is not None:
        log_f = log_jsonl.open("w", encoding="utf-8")

    try:
        for i, png in enumerate(pngs):
            rel = png.relative_to(input_root)
            out_jxl = (out_root / rel).with_suffix(".jxl")
            out_jxl.parent.mkdir(parents=True, exist_ok=True)

            rec = {
                "input_png": str(rel).replace("\\", "/"),
                "output_jxl": str(out_jxl.relative_to(out_root)).replace("\\", "/"),
            }

            try:
                if compute_png_pixel_hash:
                    try:
                        rec["png_pixel_sha256"] = pillow_pixel_sha256(png)
                    except Exception as e:
                        rec["png_pixel_sha256_error"] = str(e)

                encode_lossless(tool, png, out_jxl)
                converted += 1

                # Optional validation
                if i in sample_idx:
                    tmp_png = (tmp_restore / rel).with_suffix(".png")
                    tmp_png.parent.mkdir(parents=True, exist_ok=True)
                    decode(tool, out_jxl, tmp_png)
                    try:
                        rec["jxl_restored_pixel_sha256"] = pillow_pixel_sha256(tmp_png)
                    except Exception as e:
                        rec["jxl_restored_pixel_sha256_error"] = str(e)

                    if rec.get("png_pixel_sha256") and rec.get("jxl_restored_pixel_sha256"):
                        ok = rec["png_pixel_sha256"] == rec["jxl_restored_pixel_sha256"]
                        rec["pixel_hash_match"] = ok
                        if not ok:
                            failures.append(str(rel).replace("\\", "/"))
                    validated += 1

                rec["ok"] = True
            except Exception as e:
                rec["ok"] = False
                rec["error"] = str(e)
                failures.append(str(rel).replace("\\", "/"))

            if log_f is not None:
                log_f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    finally:
        if log_f is not None:
            log_f.close()

    return {
        "input_root": str(input_root),
        "out_root": str(out_root),
        "png_count": len(pngs),
        "converted": converted,
        "validated": validated,
        "failures": failures,
        "log_jsonl": str(log_jsonl) if log_jsonl is not None else None,
    }
