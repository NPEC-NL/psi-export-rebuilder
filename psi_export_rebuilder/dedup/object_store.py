"""Content-addressed object store + dedup mapping.

Public release notes:
- store unique objects under objects/<algo>/<aa>/<bb>/<digest>
- optionally compress object payloads with zstd for cold storage
- restore scripts can materialize a full directory view
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from shutil import which
from typing import Optional

from psi_export_rebuilder.indexing.hash import hash_file_bytes


@dataclass(frozen=True)
class ObjectRef:
    algo: str
    digest: str
    replica: int = 0


def object_relpath(ref: ObjectRef) -> str:
    d = ref.digest
    name = d if ref.replica == 0 else f"{d}.r{ref.replica}"
    return f"objects/{ref.algo}/{d[:2]}/{d[2:4]}/{name}"


def object_abspath(store_root: Path, ref: ObjectRef) -> Path:
    return store_root / object_relpath(ref)


def _zstd_available() -> bool:
    return which('zstd') is not None


def _copy_or_compress(src: Path, dst: Path, *, compression: str) -> None:
    if compression == 'none':
        shutil.copy2(src, dst)
        return
    if compression != 'zstd':
        raise ValueError(f'Unsupported object-store compression: {compression}')
    if not _zstd_available():
        # Fallback to uncompressed copy if zstd CLI is unavailable.
        shutil.copy2(src, dst)
        return
    with dst.open('wb') as out:
        subprocess.run(['zstd', '-q', '-f', '-c', str(src)], stdout=out, check=True)


def decompress_object_to_file(src: Path, dst: Path, *, compression: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if compression == 'none':
        shutil.copy2(src, dst)
        return
    if compression != 'zstd':
        raise ValueError(f'Unsupported object-store compression: {compression}')
    if not _zstd_available():
        raise FileNotFoundError('zstd CLI is required to restore compressed dedup objects')
    with dst.open('wb') as out:
        subprocess.run(['zstd', '-q', '-d', '-f', '-c', str(src)], stdout=out, check=True)


class ObjectStore:
    def __init__(self, root: Path, *, algo: str = 'sha256', compression: str = 'zstd') -> None:
        self.root = root
        self.algo = algo
        self.compression = compression if compression in {'none', 'zstd'} else 'zstd'
        (self.root / 'objects' / algo).mkdir(parents=True, exist_ok=True)

    def put(self, src: Path, *, digest: Optional[str] = None, replica: int = 0) -> ObjectRef:
        if digest is None:
            digest = hash_file_bytes(src, algo=self.algo)
        ref = ObjectRef(algo=self.algo, digest=digest, replica=int(replica))
        dst = object_abspath(self.root, ref)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            _copy_or_compress(src, dst, compression=self.compression)
        return ref

    def has(self, ref: ObjectRef) -> bool:
        return object_abspath(self.root, ref).exists()
