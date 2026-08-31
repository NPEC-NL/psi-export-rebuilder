"""Path helpers."""

from __future__ import annotations

from pathlib import Path


def rel_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()
