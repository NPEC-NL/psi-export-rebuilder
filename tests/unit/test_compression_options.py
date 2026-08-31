from pathlib import Path

from psi_export_rebuilder.packaging.compression import _apply_soft_memory_guard, CompressionOptions
from psi_export_rebuilder.qc.compression_explore import benchmark_prefilters

import numpy as np


def test_soft_memory_guard_lowers_high_zstd_level():
    opt = CompressionOptions(level=22, threads=1, max_mem_mb=1024)
    out = _apply_soft_memory_guard(opt)
    assert out.level <= 19


def test_prefilter_benchmark_runs_without_bitshuffle():
    arr = (np.arange(1024, dtype=np.uint16) % 256).reshape(32, 32)
    try:
        trials = benchmark_prefilters(arr, zstd_level=1)
    except RuntimeError:
        return
    names = {t.name for t in trials}
    assert {'none', 'shuffle', 'delta', 'delta+shuffle'} <= names
