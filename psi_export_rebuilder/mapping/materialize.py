"""Materialize a mapping as a filesystem view.

Given:
- a mapping JSON produced by mapping/equivalence.py
- a backup export root (contains BackupedFiles) and a user export root

Create either:
- a restore-ready BackupedFiles view that reuses user-export files
- or a user-style tree that reuses backup files

Hardlinks are preferred when possible, but may fail across drives.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Literal


LinkMode = Literal["hardlink", "symlink", "copy"]


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def link_or_copy(src: Path, dst: Path, mode: LinkMode) -> None:
    ensure_parent(dst)
    if dst.exists():
        return
    if mode == "copy":
        shutil.copy2(src, dst)
        return
    if mode == "hardlink":
        os.link(src, dst)
        return
    if mode == "symlink":
        os.symlink(src, dst)
        return
    raise ValueError(f"Unsupported link mode: {mode}")


def materialize_to_backup(mapping_json: Path, user_root: Path, out_root: Path, *, link_mode: LinkMode = "hardlink") -> Path:
    """Create out_root/BackupedFiles/<backup_name> entries pointing to user files."""
    mapping = json.loads(mapping_json.read_text(encoding="utf-8"))
    entries = mapping.get("entries", [])
    out_backuped = out_root / "BackupedFiles"
    out_backuped.mkdir(parents=True, exist_ok=True)

    created = 0
    for e in entries:
        src = user_root / Path(e["user_rel"])
        dst = out_backuped / Path(e["backup_name"])
        if not src.exists():
            # mapping may reference a file that wasn't copied; skip
            continue
        link_or_copy(src, dst, link_mode)
        created += 1
    return out_backuped


def materialize_to_user(mapping_json: Path, backupedfiles_dir: Path, out_root: Path, *, link_mode: LinkMode = "hardlink") -> Path:
    """Create out_root/<user_rel> entries pointing to backup files."""
    mapping = json.loads(mapping_json.read_text(encoding="utf-8"))
    entries = mapping.get("entries", [])
    out_root.mkdir(parents=True, exist_ok=True)

    created = 0
    for e in entries:
        src = backupedfiles_dir / Path(e["backup_name"])
        dst = out_root / Path(e["user_rel"])
        if not src.exists():
            continue
        link_or_copy(src, dst, link_mode)
        created += 1
    return out_root
