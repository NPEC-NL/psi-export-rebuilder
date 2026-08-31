"""Logical measurement inventory across live and archive-optimized HADES products.

The archive workflow can replace ROOT/VNIR ``Measurement`` files with sensor-local
chunk stores before release QC runs, and final packaging can replace ``Measurement``
directories with ``Measurement.tar`` or ``Measurement.tar.zst``.  QC should report
the logical acquisition files, not the physical chunk/object files.  This module
recovers those logical paths without restoring the scientific payload.
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import subprocess
from typing import Iterable

try:
    import zstandard as zstd  # type: ignore
except Exception:  # pragma: no cover - source-tree tests may rely on the zstd CLI fallback
    zstd = None

from psi_export_rebuilder.adapters.hades import HadesAdapter


@dataclass(frozen=True)
class LogicalMeasurementRef:
    sensor: str
    logical_path: str
    representation: str

    @property
    def name(self) -> str:
        return PurePosixPath(self.logical_path).name


def _read_index_lines(lines: Iterable[str], sensor: str, representation: str) -> list[LogicalMeasurementRef]:
    out: list[LogicalMeasurementRef] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except Exception:
            continue
        rel = entry.get('relative_path') or entry.get('rel_path')
        if not rel:
            continue
        out.append(LogicalMeasurementRef(sensor=sensor, logical_path=str(rel).replace('\\', '/'), representation=representation))
    return out


def _read_live_chunkstore(sensor_root: Path, sensor: str) -> list[LogicalMeasurementRef]:
    idx = sensor_root / '_chunkstores' / 'Measurement_chunkstore' / 'index.jsonl'
    if not idx.exists():
        return []
    try:
        return _read_index_lines(idx.read_text(encoding='utf-8').splitlines(), sensor, 'chunkstore_index')
    except Exception:
        return []


def _measurement_member_is_logical(sensor: str, member_name: str) -> bool:
    """Apply the same conservative file-family selection used by HadesAdapter."""
    p = PurePosixPath(member_name)
    name = p.name
    lower = name.lower()

    if sensor.startswith('FC'):
        return lower.endswith('.tar') or ('protocol' in lower and lower.endswith('.txt'))

    if sensor.startswith('ROOT'):
        return (
            lower.endswith('_original.tif')
            or lower.endswith('_original.tiff')
            or lower.endswith('_fisheyecorrected.tif')
            or lower.endswith('_fisheyecorrected.tiff')
        )

    if sensor.startswith('VNIR'):
        if not (lower.endswith('.bil') or lower.endswith('.hdr')):
            return False
        return any(token in lower for token in ('_data.', 'whitecalibration', 'darkcalibration')) or lower in {'data.bil', 'data.hdr'}

    return True


def _normalize_archive_member(member_name: str) -> str:
    """Remove the outer Measurement directory name while preserving inner paths."""
    parts = list(PurePosixPath(member_name).parts)
    if parts and parts[0] == 'Measurement':
        parts = parts[1:]
    return PurePosixPath(*parts).as_posix() if parts else PurePosixPath(member_name).name


def _scan_tar_stream(tf: tarfile.TarFile, sensor: str, representation: str) -> list[LogicalMeasurementRef]:
    ordinary: list[LogicalMeasurementRef] = []
    indexed: list[LogicalMeasurementRef] = []
    for member in tf:
        if not member.isfile():
            continue
        name = member.name.replace('\\', '/')
        if name.endswith('/Measurement_chunkstore/index.jsonl') or name.endswith('Measurement_chunkstore/index.jsonl'):
            try:
                fh = tf.extractfile(member)
                if fh is not None:
                    text = fh.read().decode('utf-8', errors='replace')
                    indexed.extend(_read_index_lines(text.splitlines(), sensor, representation + ':chunkstore_index'))
            except Exception:
                pass
            continue
        if _measurement_member_is_logical(sensor, name):
            ordinary.append(
                LogicalMeasurementRef(
                    sensor=sensor,
                    logical_path=_normalize_archive_member(name),
                    representation=representation,
                )
            )
    return indexed if indexed else ordinary


def _read_measurement_archive(sensor_root: Path, sensor: str) -> list[LogicalMeasurementRef]:
    tar_path = sensor_root / 'Measurement.tar'
    zst_path = sensor_root / 'Measurement.tar.zst'
    try:
        if tar_path.exists():
            with tarfile.open(tar_path, mode='r|') as tf:
                return _scan_tar_stream(tf, sensor, 'measurement_tar')
        if zst_path.exists():
            if zstd is not None:
                dctx = zstd.ZstdDecompressor()
                with zst_path.open('rb') as raw:
                    with dctx.stream_reader(raw) as reader:
                        with tarfile.open(fileobj=reader, mode='r|') as tf:
                            return _scan_tar_stream(tf, sensor, 'measurement_tar_zst')
            proc = subprocess.Popen(['zstd', '-d', '-q', '-c', str(zst_path)], stdout=subprocess.PIPE)
            try:
                if proc.stdout is None:
                    return []
                with tarfile.open(fileobj=proc.stdout, mode='r|') as tf:
                    refs = _scan_tar_stream(tf, sensor, 'measurement_tar_zst')
                rc = proc.wait()
                return refs if rc == 0 else []
            finally:
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.poll() is None:
                    proc.kill()
    except Exception:
        return []
    return []


def logical_measurement_refs(adapter: HadesAdapter, sensor_name: str) -> list[LogicalMeasurementRef]:
    """Return logical measurement records independent of physical release form.

    Precedence is intentional:
    1. a live chunk-store index, when cleanup has already replaced source files;
    2. a live ``Measurement`` directory;
    3. the final sensor-local ``Measurement.tar[.zst]`` package.

    The result is de-duplicated by logical path.  Physical object hashes/chunks are
    never counted as acquisition files.
    """
    sensor_root = adapter.user_export_root / sensor_name

    refs = _read_live_chunkstore(sensor_root, sensor_name)
    if not refs:
        sensor_decl = next((x for x in adapter.sensors() if x.name == sensor_name), None)
        if sensor_decl is not None and sensor_decl.measurement_dir.exists():
            refs = [
                LogicalMeasurementRef(
                    sensor=sensor_name,
                    logical_path=str(p.relative_to(sensor_decl.measurement_dir)).replace('\\', '/'),
                    representation='live_measurement',
                )
                for p in adapter.sensor_measurement_files(sensor_name)
            ]
    if not refs:
        refs = _read_measurement_archive(sensor_root, sensor_name)

    unique: dict[str, LogicalMeasurementRef] = {}
    for ref in refs:
        unique.setdefault(ref.logical_path, ref)
    return [unique[k] for k in sorted(unique)]
