from __future__ import annotations

import io
import struct
import tarfile
from pathlib import Path
from typing import BinaryIO

import numpy as np


def _read_dumm_stream(stream: BinaryIO, *, pad_width_right: int = 90) -> tuple[np.ndarray, int, int, int]:
    header = stream.read(16)
    if len(header) != 16:
        raise ValueError("DUMM header is truncated")
    width, height, bits_per_pixel, bytes_per_pixel = struct.unpack("iiii", header)
    dtype_map = {1: np.uint8, 2: np.uint16, 4: np.float32}
    dtype = dtype_map.get(bytes_per_pixel)
    if dtype is None:
        raise ValueError(f"Unsupported bytes_per_pixel={bytes_per_pixel}")
    data = np.frombuffer(stream.read(), dtype=dtype)
    expected_pixels = width * height
    if data.size != expected_pixels:
        raise ValueError(f"Pixel count mismatch: expected {expected_pixels}, got {data.size}")
    image = data.reshape((height, width))
    if pad_width_right > 0:
        padding = np.zeros((height, pad_width_right), dtype=image.dtype)
        image = np.concatenate((image, padding), axis=1)
    return image, width + pad_width_right, height, bits_per_pixel


def load_dumm_image(filepath: str | Path, *, pad_width_right: int = 90) -> tuple[np.ndarray, int, int, int]:
    with Path(filepath).open('rb') as f:
        return _read_dumm_stream(f, pad_width_right=pad_width_right)


def load_first_dumm_from_tar(tar_path: str | Path, *, pad_width_right: int = 90, member_suffix: str = '.dumm') -> tuple[np.ndarray, int, int, int, str]:
    tar_path = Path(tar_path)
    with tarfile.open(tar_path, 'r') as tar:
        members = [m for m in tar.getmembers() if m.isfile() and m.name.lower().endswith(member_suffix.lower())]
        if not members:
            raise FileNotFoundError(f"No {member_suffix} member found in {tar_path}")
        member = members[0]
        stream = tar.extractfile(member)
        if stream is None:
            raise FileNotFoundError(f"Could not extract {member.name} from {tar_path}")
        raw = stream.read()
    image, width, height, bits = _read_dumm_stream(io.BytesIO(raw), pad_width_right=pad_width_right)
    return image, width, height, bits, member.name


def read_fimg(filepath: str | Path, *, pad_width_right: int = 90) -> np.ndarray:
    filepath = Path(filepath)
    with filepath.open('rb') as f:
        width = struct.unpack('i', f.read(4))[0]
        height = struct.unpack('i', f.read(4))[0]
        data = np.fromfile(f, dtype=np.float32, count=width * height)
    image = data.reshape((height, width))
    if pad_width_right > 0:
        padding = np.zeros((height, pad_width_right), dtype=image.dtype)
        image = np.concatenate((image, padding), axis=1)
    return image
