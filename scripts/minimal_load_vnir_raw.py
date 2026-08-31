#!/usr/bin/env python3
"""Standalone minimal reader for PSI VNIR BIL/HDR acquisitions.

Dependency: numpy. This file intentionally does not import psi_export_rebuilder so it can be
copied into a deposited dataset and used on its own.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import numpy as np


def parse_custom_hdr(hdr_path: str | Path) -> dict[str, Any]:
    hdr_path = Path(hdr_path)
    params: dict[str, str] = {}
    wavelengths: list[float] = []
    wavelength_section = False
    with hdr_path.open('r', encoding='utf-8', errors='ignore') as stream:
        for raw_line in stream:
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
    required = {'NCOLS', 'NROWS', 'NBANDS', 'NBITS'}
    missing = required - set(params)
    if missing:
        raise ValueError(f'Header missing required keys: {sorted(missing)}')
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
    if nbits not in mapping:
        raise ValueError(f'Unsupported NBITS value: {nbits}')
    return np.dtype(mapping[nbits])


def load_bil_with_hdr(bil_path: str | Path, hdr_path: str | Path | None = None):
    bil_path = Path(bil_path)
    hdr_path = Path(hdr_path) if hdr_path is not None else bil_path.with_suffix('.hdr')
    meta = parse_custom_hdr(hdr_path)
    dtype = _dtype_from_nbits(int(meta['nbits']))
    expected = int(meta['lines']) * int(meta['bands']) * int(meta['samples'])
    data = np.fromfile(bil_path, dtype=dtype)
    if data.size != expected:
        raise ValueError(f'BIL size mismatch: expected {expected} elements, got {data.size}')
    cube = data.reshape((int(meta['lines']), int(meta['bands']), int(meta['samples'])))
    cube = np.transpose(cube, (0, 2, 1)).astype(np.float32, copy=False)
    return cube, list(meta['wavelengths']), meta


def main() -> int:
    parser = argparse.ArgumentParser(description='Standalone minimal PSI VNIR raw loader')
    parser.add_argument('bil', help='Path to *_Data.bil or other PSI VNIR .bil file')
    parser.add_argument('--hdr', default='', help='Optional custom PSI .hdr path')
    args = parser.parse_args()

    bil_path = Path(args.bil)
    hdr_path = Path(args.hdr) if args.hdr else None
    cube, wavelengths, meta = load_bil_with_hdr(bil_path, hdr_path)
    print({
        'bil': str(bil_path),
        'shape': list(cube.shape),
        'dtype': str(cube.dtype),
        'bands': meta['bands'],
        'samples': meta['samples'],
        'lines': meta['lines'],
        'wavelength_count': len(wavelengths),
        'first_wavelength': wavelengths[0] if wavelengths else None,
        'last_wavelength': wavelengths[-1] if wavelengths else None,
    })
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
