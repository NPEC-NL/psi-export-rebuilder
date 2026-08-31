#!/usr/bin/env python3
"""Standalone minimal reader for PSI/FluorCam .dumm, acquisition .tar, and .fimg files.

Dependency: numpy. This file intentionally does not import psi_export_rebuilder so it can be
copied into a deposited dataset and used on its own.
"""
from __future__ import annotations

import argparse
import io
import struct
import tarfile
from pathlib import Path
from typing import BinaryIO

import numpy as np


def _read_dumm_stream(stream: BinaryIO, *, pad_width_right: int = 90):
    header = stream.read(16)
    if len(header) != 16:
        raise ValueError('DUMM header is truncated')
    width, height, bits_per_pixel, bytes_per_pixel = struct.unpack('iiii', header)
    dtype_map = {1: np.uint8, 2: np.uint16, 4: np.float32}
    dtype = dtype_map.get(bytes_per_pixel)
    if dtype is None:
        raise ValueError(f'Unsupported bytes_per_pixel={bytes_per_pixel}')
    data = np.frombuffer(stream.read(), dtype=dtype)
    expected_pixels = width * height
    if data.size != expected_pixels:
        raise ValueError(f'Pixel count mismatch: expected {expected_pixels}, got {data.size}')
    image = data.reshape((height, width))
    if pad_width_right > 0:
        image = np.concatenate((image, np.zeros((height, pad_width_right), dtype=image.dtype)), axis=1)
    return image, width + pad_width_right, height, bits_per_pixel


def load_dumm_image(filepath: str | Path, *, pad_width_right: int = 90):
    with Path(filepath).open('rb') as stream:
        return _read_dumm_stream(stream, pad_width_right=pad_width_right)


def load_first_dumm_from_tar(tar_path: str | Path, *, pad_width_right: int = 90):
    tar_path = Path(tar_path)
    with tarfile.open(tar_path, 'r') as tar:
        members = [m for m in tar.getmembers() if m.isfile() and m.name.lower().endswith('.dumm')]
        if not members:
            raise FileNotFoundError(f'No .dumm member found in {tar_path}')
        member = members[0]
        stream = tar.extractfile(member)
        if stream is None:
            raise FileNotFoundError(f'Could not extract {member.name} from {tar_path}')
        raw = stream.read()
    image, width, height, bits = _read_dumm_stream(io.BytesIO(raw), pad_width_right=pad_width_right)
    return image, width, height, bits, member.name


def read_fimg(filepath: str | Path, *, pad_width_right: int = 90):
    filepath = Path(filepath)
    with filepath.open('rb') as stream:
        width_raw = stream.read(4)
        height_raw = stream.read(4)
        if len(width_raw) != 4 or len(height_raw) != 4:
            raise ValueError('FIMG header is truncated')
        width = struct.unpack('i', width_raw)[0]
        height = struct.unpack('i', height_raw)[0]
        data = np.fromfile(stream, dtype=np.float32, count=width * height)
    if data.size != width * height:
        raise ValueError(f'FIMG pixel count mismatch: expected {width * height}, got {data.size}')
    image = data.reshape((height, width))
    if pad_width_right > 0:
        image = np.concatenate((image, np.zeros((height, pad_width_right), dtype=image.dtype)), axis=1)
    return image


def main() -> int:
    parser = argparse.ArgumentParser(description='Standalone minimal PSI FC raw loader')
    parser.add_argument('input', help='Path to .dumm, .tar, or .fimg')
    parser.add_argument('--pad-width-right', type=int, default=90, help='Compatibility padding added to the right side (default: 90; use 0 for native width)')
    args = parser.parse_args()

    path = Path(args.input)
    if path.suffix.lower() == '.dumm':
        image, width, height, bits = load_dumm_image(path, pad_width_right=args.pad_width_right)
        source = str(path)
    elif path.suffix.lower() == '.tar':
        image, width, height, bits, member = load_first_dumm_from_tar(path, pad_width_right=args.pad_width_right)
        source = f'{path}!{member}'
    elif path.suffix.lower() == '.fimg':
        image = read_fimg(path, pad_width_right=args.pad_width_right)
        height, width = image.shape
        bits = 32
        source = str(path)
    else:
        raise SystemExit('Unsupported input. Use .dumm, .tar, or .fimg')

    print({'source': source, 'shape': list(image.shape), 'width': width, 'height': height, 'bits_per_pixel': bits, 'dtype': str(image.dtype)})
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
