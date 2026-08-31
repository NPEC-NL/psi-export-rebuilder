"""Hashing utilities.

We support two use cases:
- AUDIT hashes for publication/integrity (default: sha256)
- FAST internal hashes for large-scale matching/dedup (optional: blake3)

Design:
- call `hash_file_bytes()` for container hash
- call `hash_image_pixels_gdal()` for TIFF pixel hash (decoded content)

The mapping and dedup pipelines may compute both.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional


def _iter_file_bytes(path: Path, chunk_size: int = 1024 * 1024) -> Iterable[bytes]:
    with path.open("rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            yield b


def has_blake3() -> bool:
    try:
        import blake3  # noqa: F401

        return True
    except Exception:
        return False


def hash_file_bytes(path: Path, algo: str = "sha256", chunk_size: int = 1024 * 1024) -> str:
    """Hash container bytes."""
    algo = algo.lower()
    if algo == "blake3":
        import blake3  # type: ignore

        h = blake3.blake3()
        for b in _iter_file_bytes(path, chunk_size=chunk_size):
            h.update(b)
        return h.hexdigest()

    if algo == "sha256":
        h = hashlib.sha256()
    elif algo == "blake2b":
        h = hashlib.blake2b()
    elif algo == "md5":
        h = hashlib.md5()
    else:
        raise ValueError(f"Unsupported hash algo: {algo}")

    for b in _iter_file_bytes(path, chunk_size=chunk_size):
        h.update(b)
    return h.hexdigest()


def hash_image_pixels_gdal(path: Path, algo: str = "sha256", block_rows: int = 256) -> str:
    """Compute hash over decoded pixel bytes (stable across TIFF container rewrites).

    Requires GDAL+numpy.

    Includes shape, band count, dtype codes, and standardizes to little-endian.
    """
    algo = algo.lower()
    if algo not in ("md5", "sha256"):
        raise ValueError("pixel hash algo must be md5 or sha256")

    import warnings
    warnings.filterwarnings(
        "ignore",
        category=FutureWarning,
        message=r".*Neither gdal\\.UseExceptions\\(\\) nor gdal\\.DontUseExceptions\\(\\) has been explicitly called.*",
    )
    try:
        from osgeo import gdal  # type: ignore
    except Exception as e:
        raise RuntimeError("GDAL (osgeo) is required for pixel hashing") from e

    # Prefer explicit exceptions to reduce noisy warnings and future behavior changes.
    try:
        gdal.UseExceptions()
    except Exception:
        pass

    try:
        import numpy as np  # type: ignore
    except Exception as e:
        raise RuntimeError("numpy is required for pixel hashing") from e

    ds = gdal.Open(str(path), gdal.GA_ReadOnly)
    if ds is None:
        raise RuntimeError(f"GDAL failed to open: {path}")

    xsize = int(ds.RasterXSize)
    ysize = int(ds.RasterYSize)
    bands = int(ds.RasterCount)

    h = hashlib.md5() if algo == "md5" else hashlib.sha256()
    h.update(f"{xsize}x{ysize}|bands={bands}".encode("utf-8", "strict"))
    h.update(b"\0")

    for i in range(1, bands + 1):
        b = ds.GetRasterBand(i)
        dt_code = int(b.DataType)
        h.update(f"band={i}|dtype={dt_code}".encode("utf-8", "strict"))
        h.update(b"\0")

        y = 0
        while y < ysize:
            rows = min(block_rows, ysize - y)
            arr = b.ReadAsArray(0, y, xsize, rows)
            if arr is None:
                raise RuntimeError(f"ReadAsArray returned None for {path}, band {i}, y={y}")
            arr = np.ascontiguousarray(arr)

            bo = arr.dtype.byteorder
            if bo == ">":
                arr = arr.byteswap().newbyteorder("<")
            elif bo == "=" and __import__("sys").byteorder == "big":
                arr = arr.byteswap().newbyteorder("<")

            h.update(arr.tobytes(order="C"))
            y += rows

    return h.hexdigest()
