from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np


def parse_custom_hdr(hdr_path: str | Path) -> dict[str, Any]:
    hdr_path = Path(hdr_path)
    params: dict[str, str] = {}
    wavelengths: list[float] = []
    wavelength_section = False
    with hdr_path.open('r', encoding='utf-8', errors='ignore') as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith('WAVELENGTHS'):
                wavelength_section = True
                continue
            if wavelength_section:
                try:
                    wavelengths.append(float(line))
                    continue
                except ValueError:
                    wavelength_section = False
            if ' ' in line:
                key, value = line.split(maxsplit=1)
                params[key.upper()] = value.strip()
    if not {'NCOLS', 'NROWS', 'NBANDS', 'NBITS'} <= set(params):
        missing = {'NCOLS', 'NROWS', 'NBANDS', 'NBITS'} - set(params)
        raise ValueError(f"Header missing required keys: {sorted(missing)}")
    return {
        'samples': int(params['NCOLS']),
        'lines': int(params['NROWS']),
        'bands': int(params['NBANDS']),
        'nbits': int(params['NBITS']),
        'wavelengths': wavelengths,
        'header_path': str(hdr_path),
    }


def _dtype_from_nbits(nbits: int) -> np.dtype:
    mapping = {8: np.uint8, 12: np.uint16, 16: np.uint16, 32: np.float32, 64: np.float64}
    try:
        return np.dtype(mapping[nbits])
    except KeyError as exc:
        raise ValueError(f"Unsupported NBITS value: {nbits}") from exc


def load_bil_with_hdr(bil_path: str | Path, hdr_path: str | Path | None = None) -> tuple[np.ndarray, list[float], dict[str, Any]]:
    bil_path = Path(bil_path)
    hdr_path = Path(hdr_path) if hdr_path is not None else bil_path.with_suffix('.hdr')
    meta = parse_custom_hdr(hdr_path)
    dtype = _dtype_from_nbits(int(meta['nbits']))
    expected = int(meta['lines']) * int(meta['bands']) * int(meta['samples'])
    data = np.fromfile(bil_path, dtype=dtype)
    if data.size != expected:
        raise ValueError(f"BIL size mismatch: expected {expected} elements, got {data.size}")
    cube = data.reshape((int(meta['lines']), int(meta['bands']), int(meta['samples'])))
    cube = np.transpose(cube, (0, 2, 1)).astype(np.float32, copy=False)
    return cube, list(meta['wavelengths']), meta
