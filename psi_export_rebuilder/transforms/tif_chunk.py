"""TIFF chunk store (lossless, content-addressed).

Refactored from your existing `tiff_chunk_store_v3.py` script.

Core idea:
- For single-page TIFFs matching *_Original.tif, decode pixels with GDAL in row blocks.
- Store compressed chunks in a content-addressed object directory keyed by pixel hash.
- Record an index.jsonl that maps relative TIFF paths to pixel_hash.
- Provide a restore function to materialize vendor-style TIFFs.

Notes:
- This module is intended for *lossless* space optimization. It does NOT change pixel values.
- Pixel hash can be sha256 (recommended for audit) or blake3 (fast).

Dependencies:
- GDAL (osgeo.gdal)
- numpy
Optional:
- zstandard
- tqdm
- blake3

- Replace the ad-hoc index.jsonl with the project-wide manifest.jsonl.
"""

from __future__ import annotations

import re

# The implementation below is largely preserved from the original script, with:
# - CLI removed
# - public functions exposed: chunk_tiffs(), restore_tiffs()

import datetime as dt
import hashlib
import json
import shutil
import sys
import tempfile
import time
import warnings
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from psi_export_rebuilder.utils.progress import iter_with_progress, log


_GDAL = None
_NP = None


def _try_import_gdal():
    global _GDAL
    if _GDAL is not None:
        return _GDAL
    warnings.filterwarnings(
        "ignore",
        category=FutureWarning,
        message=r".*Neither gdal\\.UseExceptions\\(\\) nor gdal\\.DontUseExceptions\\(\\) has been explicitly called.*",
    )
    try:
        from osgeo import gdal  # type: ignore
    except Exception as e:
        raise RuntimeError("GDAL Python bindings not found. Install GDAL (osgeo.gdal).") from e
    try:
        gdal.UseExceptions()
    except Exception:
        pass
    _GDAL = gdal
    return gdal


def _try_import_numpy():
    global _NP
    if _NP is not None:
        return _NP
    try:
        import numpy as np  # type: ignore
    except Exception as e:
        raise RuntimeError("numpy not found. pip install numpy") from e
    _NP = np
    return np


# ----------------------------
# Hashing
# ----------------------------


class _HashLike:
    def update(self, data: bytes) -> None: ...

    def hexdigest(self) -> str: ...


def _hash_ctor(algo: str) -> _HashLike:
    algo = algo.lower()
    if algo == "md5":
        return hashlib.md5()
    if algo == "sha256":
        return hashlib.sha256()
    if algo == "blake3":
        try:
            import blake3  # type: ignore
        except Exception as e:
            raise RuntimeError("blake3 selected but not installed. pip install blake3") from e
        return blake3.blake3()
    raise ValueError("hash-algo must be md5, sha256, or blake3")


# ----------------------------
# Compression
# ----------------------------

_CompressFn = Callable[[bytes], bytes]
_DecompressFn = Callable[[bytes], bytes]


def _make_compressor(compressor: str, level: int) -> Tuple[str, _CompressFn, _DecompressFn]:
    compressor = compressor.lower()
    if compressor == "zlib":
        import zlib

        level = int(level)

        def _c(b: bytes) -> bytes:
            return zlib.compress(b, level)

        def _d(b: bytes) -> bytes:
            return zlib.decompress(b)

        return "zlib", _c, _d

    if compressor in ("zstd", "zstandard"):
        try:
            import zstandard as zstd  # type: ignore
        except Exception as e:
            raise RuntimeError("zstandard selected but not installed. pip install zstandard") from e

        level = int(level)
        cctx = zstd.ZstdCompressor(level=level)
        dctx = zstd.ZstdDecompressor()

        def _c(b: bytes) -> bytes:
            return cctx.compress(b)

        def _d(b: bytes) -> bytes:
            return dctx.decompress(b)

        return "zstd", _c, _d

    raise ValueError("compressor must be zlib or zstd")


# ----------------------------
# Prefilters (reversible)
# ----------------------------


def _shuffle_bytes(buf: bytes, itemsize: int) -> bytes:
    if itemsize <= 1:
        return buf
    n_items = len(buf) // itemsize
    if n_items * itemsize != len(buf):
        raise ValueError("shuffle: buffer length not divisible by itemsize")
    mv = memoryview(buf)
    out = bytearray(len(buf))
    for j in range(itemsize):
        out[j * n_items : (j + 1) * n_items] = mv[j::itemsize]
    return bytes(out)


def _unshuffle_bytes(buf: bytes, itemsize: int) -> bytes:
    if itemsize <= 1:
        return buf
    n_items = len(buf) // itemsize
    if n_items * itemsize != len(buf):
        raise ValueError("unshuffle: buffer length not divisible by itemsize")
    mv = memoryview(buf)
    out = bytearray(len(buf))
    for j in range(itemsize):
        out[j::itemsize] = mv[j * n_items : (j + 1) * n_items]
    return bytes(out)


def _delta_bytes(buf: bytes, itemsize: int) -> bytes:
    if itemsize <= 1:
        return buf
    np = _try_import_numpy()
    dt_map = {1: np.dtype('<u1'), 2: np.dtype('<u2'), 4: np.dtype('<u4'), 8: np.dtype('<u8')}
    dt = dt_map.get(itemsize)
    if dt is None:
        return buf
    arr = np.frombuffer(buf, dtype=dt).copy()
    if arr.size > 1:
        arr[1:] = (arr[1:] - arr[:-1])
    return arr.tobytes(order='C')


def _undelta_bytes(buf: bytes, itemsize: int) -> bytes:
    if itemsize <= 1:
        return buf
    np = _try_import_numpy()
    dt_map = {1: np.dtype('<u1'), 2: np.dtype('<u2'), 4: np.dtype('<u4'), 8: np.dtype('<u8')}
    dt = dt_map.get(itemsize)
    if dt is None:
        return buf
    arr = np.frombuffer(buf, dtype=dt).copy()
    if arr.size > 1:
        arr = arr.cumsum(dtype=dt)
    return arr.tobytes(order='C')


def _apply_prefilter(buf: bytes, prefilter: str, itemsize: int) -> bytes:
    prefilter = prefilter.lower()
    if prefilter == 'none':
        return buf
    if prefilter == 'shuffle':
        return _shuffle_bytes(buf, itemsize)
    if prefilter == 'delta':
        return _delta_bytes(buf, itemsize)
    if prefilter in {'delta+shuffle', 'shuffle+delta'}:
        return _shuffle_bytes(_delta_bytes(buf, itemsize), itemsize)
    raise ValueError('prefilter must be none, shuffle, delta, or delta+shuffle')


def _invert_prefilter(buf: bytes, prefilter: str, itemsize: int) -> bytes:
    prefilter = prefilter.lower()
    if prefilter == 'none':
        return buf
    if prefilter == 'shuffle':
        return _unshuffle_bytes(buf, itemsize)
    if prefilter == 'delta':
        return _undelta_bytes(buf, itemsize)
    if prefilter in {'delta+shuffle', 'shuffle+delta'}:
        return _undelta_bytes(_unshuffle_bytes(buf, itemsize), itemsize)
    raise ValueError('prefilter must be none, shuffle, delta, or delta+shuffle')


# ----------------------------
# TIFF helpers
# ----------------------------


@dataclass
class TiffMeta:
    width: int
    height: int
    bands: int
    gdal_dtype: int
    dtype_str: str
    photometric: str
    x_resolution: Optional[float] = None
    y_resolution: Optional[float] = None
    resolution_unit: Optional[int] = None
    color_profile: Optional[Dict[str, str]] = None


@dataclass
class ObjectManifest:
    version: int
    pixel_hash_algo: str
    pixel_hash: str
    created_utc: str
    meta: TiffMeta
    chunk_rows: int
    chunk_count: int
    chunk_compressor: str
    compressor_level: int
    prefilter: str
    storage_endian: str
    vendor_tiff: Dict[str, object]


def _object_dir(chunk_root: Path, pixel_hash: str) -> Path:
    """Return a short Windows-friendly object path.

    Older internal builds used nested hash fan-out directories. Public release builds
    use a flatter path to reduce the risk of Windows path-length failures during
    temporary-directory moves inside deep dataset trees.
    """
    return chunk_root / "o" / pixel_hash


def is_target_tif(p: Path) -> bool:
    name = p.name.lower()
    if not (name.endswith(".tif") or name.endswith(".tiff")):
        return False
    if name.endswith("_original.tif") or name.endswith("_original.tiff"):
        return True
    if name.endswith("_fisheyecorrected.tif") or name.endswith("_fisheyecorrected.tiff"):
        # Fallback for exports that only retained vendor FEC outputs.
        stem = re.sub(r"_fisheyecorrected\.tiff?$", "", p.name, flags=re.IGNORECASE)
        parent = p.parent
        original_candidates = [parent / f"{stem}_Original.tif", parent / f"{stem}_Original.tiff"]
        return not any(c.exists() for c in original_candidates)
    return False


def _gdal_to_numpy_dtype(dt_code: int):
    np = _try_import_numpy()
    mapping = {
        1: np.uint8,
        2: np.uint16,
        3: np.int16,
        4: np.uint32,
        5: np.int32,
        6: np.float32,
        7: np.float64,
    }
    if dt_code not in mapping:
        raise ValueError(f"Unsupported GDAL data type code: {dt_code}")
    return np.dtype(mapping[dt_code])


def _canonical_bytes(buf: bytes, dtype) -> bytes:
    np = _try_import_numpy()
    dt_np = np.dtype(dtype)
    if dt_np.itemsize == 1:
        return buf
    arr = np.frombuffer(buf, dtype=dt_np)
    arr_le = arr.astype(dt_np.newbyteorder("<"), copy=False)
    return arr_le.tobytes(order="C")


def _decode_chunk_bytes(chunk_bytes: bytes, dtype, width: int, rows: int):
    np = _try_import_numpy()
    dt_native = np.dtype(dtype)
    dt_le = dt_native.newbyteorder("<")
    arr = np.frombuffer(chunk_bytes, dtype=dt_le)
    if sys.byteorder == "little" and dt_native.byteorder in ("=", "<"):
        arr_native = arr
    else:
        arr_native = arr.astype(dt_native, copy=False)
    return arr_native.reshape((rows, width))


def _read_resolution_tags(ds) -> Tuple[Optional[float], Optional[float], Optional[int]]:
    md = ds.GetMetadata() or {}

    def _f(k):
        v = md.get(k)
        if v is None:
            return None
        try:
            return float(v)
        except Exception:
            return None

    def _i(k):
        v = md.get(k)
        if v is None:
            return None
        try:
            return int(v)
        except Exception:
            return None

    return _f("TIFFTAG_XRESOLUTION"), _f("TIFFTAG_YRESOLUTION"), _i("TIFFTAG_RESOLUTIONUNIT")


def _read_color_profile(ds) -> Optional[Dict[str, str]]:
    try:
        md = ds.GetMetadata("COLOR_PROFILE") or {}
    except Exception:
        md = {}
    if not md:
        return None
    out: Dict[str, str] = {}
    for k, v in md.items():
        if isinstance(v, str):
            out[str(k)] = v
    return out or None


def _choose_photometric(bands: int, override: Optional[str]) -> str:
    if override:
        return override.upper()
    if bands == 1:
        return "MINISBLACK"
    if bands in (3, 4):
        return "RGB"
    return "MINISBLACK"


def _stream_tif_to_chunks(
    tif_path: Path,
    tmp_obj_dir: Path,
    chunk_rows: int,
    pixel_hash_algo: str,
    compressor: str,
    level: int,
    prefilter: str,
    photometric_override: Optional[str],
) -> Tuple[str, ObjectManifest]:
    gdal = _try_import_gdal()

    ds = gdal.Open(str(tif_path), gdal.GA_ReadOnly)
    if ds is None:
        raise RuntimeError(f"GDAL failed to open: {tif_path}")

    width = int(ds.RasterXSize)
    height = int(ds.RasterYSize)
    bands = int(ds.RasterCount)
    if bands < 1:
        raise RuntimeError(f"No raster bands found in: {tif_path}")

    b1 = ds.GetRasterBand(1)
    gdal_dtype = int(b1.DataType)
    dt_np = _gdal_to_numpy_dtype(gdal_dtype)
    dtype_str = str(dt_np)
    itemsize = int(dt_np.itemsize)

    xres, yres, resunit = _read_resolution_tags(ds)
    color_profile = _read_color_profile(ds)
    photometric = _choose_photometric(bands, photometric_override)

    # Pixel hash is computed using the canonical implementation shared with QC/mapping.
    # We intentionally compute it via a separate pass to guarantee exact agreement.

    comp_name, compress_fn, _ = _make_compressor(compressor, level)
    tmp_obj_dir.mkdir(parents=True, exist_ok=True)

    chunk_idx = 0
    for yoff in range(0, height, chunk_rows):
        rows = min(chunk_rows, height - yoff)

        chunk_parts: List[bytes] = []
        for bi in range(1, bands + 1):
            band = ds.GetRasterBand(bi)
            dt_code = int(band.DataType)
            # Read using the band's native dtype to match hash_image_pixels_gdal.
            buf = band.ReadRaster(0, yoff, width, rows, buf_xsize=width, buf_ysize=rows, buf_type=dt_code)
            if buf is None:
                raise RuntimeError(f"ReadRaster failed for {tif_path} band {bi} at y={yoff}")
            dt_band_np = _gdal_to_numpy_dtype(dt_code)
            canon = _canonical_bytes(buf, dt_band_np)
            chunk_parts.append(canon)

        chunk_raw = b"".join(chunk_parts)
        chunk_store = _apply_prefilter(chunk_raw, prefilter=prefilter, itemsize=itemsize)
        chunk_comp = compress_fn(chunk_store)
        (tmp_obj_dir / f"chunk_{chunk_idx:06d}.bin").write_bytes(chunk_comp)
        chunk_idx += 1

    from psi_export_rebuilder.indexing.hash import hash_image_pixels_gdal
    pixel_hash = hash_image_pixels_gdal(tif_path, algo=pixel_hash_algo, block_rows=256)

    meta = TiffMeta(
        width=width,
        height=height,
        bands=bands,
        gdal_dtype=gdal_dtype,
        dtype_str=dtype_str,
        photometric=photometric,
        x_resolution=xres,
        y_resolution=yres,
        resolution_unit=resunit,
        color_profile=color_profile,
    )

    manifest = ObjectManifest(
        version=3,
        pixel_hash_algo=pixel_hash_algo,
        pixel_hash=pixel_hash,
        created_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        meta=meta,
        chunk_rows=chunk_rows,
        chunk_count=chunk_idx,
        chunk_compressor=comp_name,
        compressor_level=int(level),
        prefilter=prefilter.lower(),
        storage_endian="<",
        vendor_tiff={
            "driver": "GTiff",
            "compress": "DEFLATE",
            "rows_per_strip": 1,
            "photometric": photometric,
        },
    )
    return pixel_hash, manifest


def _load_manifest(obj_dir: Path) -> ObjectManifest:
    p = obj_dir / "manifest.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["meta"] = TiffMeta(**d["meta"])
    return ObjectManifest(**d)


def _iter_index(index_path: Path) -> Iterator[dict]:
    with open(index_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def _write_vendor_tif(
    out_path: Path,
    obj_dir: Path,
    manifest: ObjectManifest,
    overwrite: bool,
    tif_predictor: int,
) -> None:
    gdal = _try_import_gdal()
    np = _try_import_numpy()

    if out_path.exists():
        if overwrite:
            out_path.unlink()
        else:
            return

    out_path.parent.mkdir(parents=True, exist_ok=True)

    meta = manifest.meta
    width, height, bands = meta.width, meta.height, meta.bands
    gdal_dtype = meta.gdal_dtype
    dt_np = np.dtype(meta.dtype_str)
    itemsize = dt_np.itemsize

    options = [
        "COMPRESS=DEFLATE",
        "TILED=NO",
        "BLOCKYSIZE=1",
        f"PHOTOMETRIC={meta.photometric}",
        "INTERLEAVE=PIXEL",
        "BIGTIFF=IF_SAFER",
        "PROFILE=BASELINE",
    ]
    if int(tif_predictor) == 2 and dt_np.kind in ("u", "i") and dt_np.itemsize >= 2:
        options.append("PREDICTOR=2")

    drv = gdal.GetDriverByName("GTiff")
    if drv is None:
        raise RuntimeError("GTiff driver not found in GDAL build")

    ds_out = drv.Create(str(out_path), width, height, bands, gdal_dtype, options=options)
    if ds_out is None:
        raise RuntimeError(f"Failed to create output TIFF: {out_path}")

    if meta.x_resolution is not None:
        ds_out.SetMetadataItem("TIFFTAG_XRESOLUTION", str(meta.x_resolution))
    if meta.y_resolution is not None:
        ds_out.SetMetadataItem("TIFFTAG_YRESOLUTION", str(meta.y_resolution))
    if meta.resolution_unit is not None:
        ds_out.SetMetadataItem("TIFFTAG_RESOLUTIONUNIT", str(meta.resolution_unit))

    if meta.color_profile:
        for k, v in meta.color_profile.items():
            ds_out.SetMetadataItem(k, v, "COLOR_PROFILE")

    chunk_rows = manifest.chunk_rows
    chunk_count = manifest.chunk_count
    _, _, decompress_fn = _make_compressor(manifest.chunk_compressor, int(manifest.compressor_level))

    for chunk_idx in range(chunk_count):
        yoff = chunk_idx * chunk_rows
        rows = min(chunk_rows, height - yoff)
        chunk_comp = (obj_dir / f"chunk_{chunk_idx:06d}.bin").read_bytes()
        chunk_store = decompress_fn(chunk_comp)
        chunk_raw = _invert_prefilter(chunk_store, prefilter=manifest.prefilter, itemsize=itemsize)

        expected = width * rows * itemsize * bands
        if len(chunk_raw) != expected:
            raise RuntimeError(
                f"Chunk size mismatch for {obj_dir.name} chunk {chunk_idx}: got {len(chunk_raw)} bytes, expected {expected}"
            )

        band_bytes = width * rows * itemsize
        for bi in range(1, bands + 1):
            start = (bi - 1) * band_bytes
            end = start + band_bytes
            arr = _decode_chunk_bytes(chunk_raw[start:end], dt_np, width, rows)
            ds_out.GetRasterBand(bi).WriteArray(arr, xoff=0, yoff=yoff)

    ds_out.FlushCache()
    ds_out = None


# ----------------------------
# Public API
# ----------------------------


def chunk_tiffs(
    *,
    user_root: Path,
    chunk_root: Path,
    chunk_rows: int = 256,
    compressor: str = "zstd",
    level: int = 6,
    pixel_hash_algo: str = "sha256",
    prefilter: str = "shuffle",
    photometric: Optional[str] = None,
    show_progress: bool = True,
    verbose: int = 1,
) -> Path:
    """Scan user_root and chunk preferred ROOT TIFFs (prefer ``*_Original.tif`` and fall back to ``*_FishEyeCorrected.tif`` when Original is absent).

    Returns path to the generated index.jsonl.
    """

    user_root = user_root.resolve()
    chunk_root = chunk_root.resolve()
    chunk_root.mkdir(parents=True, exist_ok=True)

    index_path = chunk_root / "index.jsonl"

    tifs: List[Path] = [p for p in user_root.rglob("*") if p.is_file() and is_target_tif(p)]
    if not tifs:
        return index_path

    # Append mode is used so reruns extend the same index safely in the current workflow.
    for tif in iter_with_progress(tifs, enabled=show_progress, verbose=verbose, desc='Chunking ROOT TIFFs', unit='file'):
        log(f'Chunking {tif.name} (prefilter={prefilter}, level={level})', verbose=verbose, level=2)
        rel_path = tif.relative_to(user_root).as_posix()

        rows = int(chunk_rows)
        if rows <= 0:
            gdal = _try_import_gdal()
            ds = gdal.Open(str(tif), gdal.GA_ReadOnly)
            if ds is None:
                continue
            rows = int(ds.RasterYSize)
            ds = None

        tmp_dir_parent = chunk_root / "t"
        tmp_dir_parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=str(tmp_dir_parent)) as tmpd:
            tmp_obj_dir = Path(tmpd)
            pixel_hash, manifest = _stream_tif_to_chunks(
                tif_path=tif,
                tmp_obj_dir=tmp_obj_dir,
                chunk_rows=rows,
                pixel_hash_algo=pixel_hash_algo,
                compressor=compressor,
                level=int(level),
                prefilter=prefilter,
                photometric_override=photometric,
            )

            obj_dir = _object_dir(chunk_root, pixel_hash)
            if not obj_dir.exists():
                obj_dir.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.move(str(tmp_obj_dir), str(obj_dir))
                except FileNotFoundError:
                    # Windows can fail on long nested destination paths during move/copytree.
                    # Fall back to an explicit copy after ensuring the destination parent exists.
                    obj_dir.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(str(tmp_obj_dir), str(obj_dir))
                (obj_dir / "manifest.json").write_text(json.dumps(asdict(manifest), indent=2), encoding="utf-8")

            entry = {
                "rel_path": rel_path,
                "pixel_hash": pixel_hash,
                "hash_algo": pixel_hash_algo,
                "width": manifest.meta.width,
                "height": manifest.meta.height,
                "bands": manifest.meta.bands,
                "dtype": manifest.meta.dtype_str,
                "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            }
            with open(index_path, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    return index_path


def restore_tiffs(
    *,
    chunk_root: Path,
    restore_root: Path,
    rel_path: Optional[str] = None,
    pixel_hash: Optional[str] = None,
    overwrite: bool = False,
    tif_predictor: int = 1,
) -> Dict[str, int]:
    """Restore TIFF(s) from chunk store.

    Returns summary dict.
    """

    chunk_root = chunk_root.resolve()
    restore_root = restore_root.resolve()
    index_path = chunk_root / "index.jsonl"

    wanted_rel = rel_path.replace("\\", "/") if rel_path else None
    wanted_hash = pixel_hash.lower() if pixel_hash else None

    entries: List[dict] = []
    if index_path.exists():
        for entry in _iter_index(index_path):
            rp = entry["rel_path"]
            ph = entry["pixel_hash"]
            if wanted_rel is not None and rp != wanted_rel:
                continue
            if wanted_hash is not None and ph != wanted_hash:
                continue
            entries.append(entry)

    restored = 0
    skipped = 0
    for entry in entries:
        rp = entry["rel_path"]
        ph = entry["pixel_hash"]
        obj_dir = _object_dir(chunk_root, ph)
        if not obj_dir.exists():
            continue
        out_path = restore_root / Path(rp)
        before = out_path.exists()
        manifest = _load_manifest(obj_dir)
        _write_vendor_tif(
            out_path=out_path,
            obj_dir=obj_dir,
            manifest=manifest,
            overwrite=overwrite,
            tif_predictor=int(tif_predictor),
        )
        after = out_path.exists()
        if before and not overwrite:
            skipped += 1
        elif after:
            restored += 1

    return {"restored": restored, "skipped": skipped, "matched": len(entries)}
