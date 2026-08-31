from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Iterable

import json
from pathlib import Path

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

try:
    import zstandard as zstd
except Exception:  # pragma: no cover
    zstd = None

from psi_export_rebuilder.transforms.tif_chunk import _apply_prefilter


@dataclass
class CompressionTrial:
    name: str
    input_bytes: int
    output_bytes: int
    ratio: float


def benchmark_prefilters(array, *, zstd_level: int = 6, itemsize: int | None = None) -> list[CompressionTrial]:
    if np is None:
        raise RuntimeError('numpy is required')
    if zstd is None:
        raise RuntimeError('zstandard is required')
    arr = np.asarray(array)
    raw = arr.tobytes(order='C')
    itemsize = int(itemsize or arr.dtype.itemsize)
    cctx = zstd.ZstdCompressor(level=int(zstd_level), threads=1)
    trials: list[CompressionTrial] = []
    for name in ['none', 'shuffle', 'delta', 'delta+shuffle']:
        pre = raw if name == 'none' else _apply_prefilter(raw, name, itemsize)
        comp = cctx.compress(pre)
        trials.append(CompressionTrial(name=name, input_bytes=len(raw), output_bytes=len(comp), ratio=(len(raw) / max(1, len(comp)))))
    return trials


def write_benchmark_report(array, out_json: Path, *, zstd_level: int = 6) -> Path:
    trials = benchmark_prefilters(array, zstd_level=zstd_level)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps([asdict(t) for t in trials], indent=2), encoding='utf-8')
    return out_json
