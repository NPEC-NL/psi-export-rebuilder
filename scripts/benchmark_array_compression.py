#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from psi_export_rebuilder.qc.compression_explore import benchmark_prefilters


def main() -> int:
    n = 2048 * 2048
    arr = (np.arange(n, dtype=np.uint16) % 4096).reshape(2048, 2048)
    trials = benchmark_prefilters(arr, zstd_level=6)
    print('Compression trials for synthetic uint16 array:')
    for t in trials:
        print(f"- {t.name}: {t.output_bytes} bytes, ratio={t.ratio:.2f}x")
    print('\nNote: bitshuffle is not in the main pipeline yet; this helper compares none/shuffle/delta/delta+shuffle.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
