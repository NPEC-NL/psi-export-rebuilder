"""MIME and role inference.

These functions are deliberately simple. They can be refined later.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class MimeInfo:
    content_type: str
    kind: str  # image|table|text|archive|binary


_EXT_MAP = {
    ".tif": ("image/tiff", "image"),
    ".tiff": ("image/tiff", "image"),
    ".png": ("image/png", "image"),
    ".jpg": ("image/jpeg", "image"),
    ".jpeg": ("image/jpeg", "image"),
    ".jxl": ("image/jxl", "image"),
    # ENVI .hdr is a plain-text header describing the paired .bil payload.
    # Treat as text for better UX and grep-ability.
    ".hdr": ("text/plain", "text"),
    ".bil": ("application/x-envi-bil", "binary"),
    ".tar": ("application/x-tar", "archive"),
    ".zip": ("application/zip", "archive"),
    ".7z": ("application/x-7z-compressed", "archive"),
    ".zst": ("application/zstd", "archive"),
    ".txt": ("text/plain", "text"),
    ".json": ("application/json", "text"),
    ".jsonl": ("application/jsonlines", "text"),
    ".csv": ("text/csv", "table"),
    ".tsv": ("text/tab-separated-values", "table"),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "table"),
    ".xsel": ("application/xml", "text"),
}


def guess_mime(path: Path) -> MimeInfo:
    ext = path.suffix.lower()
    if ext in _EXT_MAP:
        ct, k = _EXT_MAP[ext]
        return MimeInfo(content_type=ct, kind=k)
    return MimeInfo(content_type="application/octet-stream", kind="binary")


def guess_role(rel_path: str) -> str:
    """Guess high-level role: raw / derived / metadata.

    - Anything under */Measurement is treated as raw
    - Anything under */Analysis is treated as derived
    - TrayProfiles and root-level protocols are treated as metadata
    """
    rp = rel_path.replace("\\", "/").lower()
    if "/measurement/" in rp or rp.endswith("/measurement"):
        return "raw"
    if rp.endswith("/measurement.tar") or rp.endswith("/measurement.tar.zst"):
        return "raw"
    if "/analysis/" in rp or rp.endswith("/analysis"):
        return "derived"
    if rp.endswith(".tar") or rp.endswith(".tar.zst"):
        if "/analysis/" in rp:
            return "derived"
    if rp.startswith("trayprofiles/") or rp in ("trayprofiles.tar", "trayprofiles.tar.zst"):
        return "metadata"
    if rp.endswith("_actionprotocol.txt") or rp in ("actionprotocols.tar", "actionprotocols.tar.zst"):
        return "metadata"
    if rp in ("liquidhandling.xlsx", "liquidhandling.csv", "seeding.xlsx", "seeding.csv"):
        return "metadata"
    if rp.startswith("seed_") and rp.endswith(".jpg"):
        return "raw"  # source images
    if rp in ("seedimages.tar", "seedimages.tar.zst"):
        return "raw"
    return "other"


def guess_modality(rel_path: str) -> Optional[str]:
    rp = rel_path.replace("\\", "/")
    parts = rp.split("/")
    if not parts:
        return None
    top = parts[0].upper()
    if top.startswith("FC"):
        return "fluorescence"
    if top.startswith("ROOT"):
        return "rootcam"
    if top.startswith("VNIR"):
        return "hyperspectral"
    if top == "TRAYPROFILES":
        return "trayprofiles"
    return None
