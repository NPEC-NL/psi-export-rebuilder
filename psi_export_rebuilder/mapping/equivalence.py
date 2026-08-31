"""Backup <-> user export equivalence mapping.

Refactored from your existing `rewrite_convert_report_pixelhash.py` script.

Goals:
- Build a name mapping between an internal backup export's flat folder `BackupedFiles/`
  and a PSI user export tree.
- TIFF identity uses decoded-pixel hash (GDAL) because container bytes may differ.
- Non-TIFF identity uses file byte hash.

This module intentionally focuses on mapping generation (logic). Materializing a linked
view (hardlink/symlink/copy) is separated into `mapping/materialize.py`.

NOTE: this module keeps a fast-hash option (blake3) but defaults to sha256 for auditability.
"""

from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import os
import re
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from psi_export_rebuilder.indexing.hash import hash_file_bytes, hash_image_pixels_gdal


_DT_PATTERNS = [
    re.compile(
        r"(?P<Y>\d{4})[-_](?P<M>\d{1,2})[-_](?P<D>\d{1,2})(?:[T\s\-_]+(?P<h>\d{1,2})[-_](?P<m>\d{1,2})[-_](?P<s>\d{1,2}))"
    ),
    re.compile(r"(?P<Y>\d{4})[-_](?P<M>\d{1,2})[-_](?P<D>\d{1,2})"),
]


def extract_datetime(s: str) -> Optional[dt.datetime]:
    for pat in _DT_PATTERNS:
        m = pat.search(s)
        if not m:
            continue
        gd = m.groupdict()
        try:
            Y = int(gd["Y"])
            M = int(gd["M"])
            D = int(gd["D"])
            if gd.get("h") is None:
                return dt.datetime(Y, M, D)
            h = int(gd["h"])
            mi = int(gd["m"])
            se = int(gd["s"])
            return dt.datetime(Y, M, D, h, mi, se)
        except Exception:
            continue
    return None


def _is_tiff(p: Path) -> bool:
    return p.suffix.lower() in (".tif", ".tiff")


@dataclass(frozen=True)
class FileInfo:
    abs_path: str
    rel_path: str
    size: int
    mtime: float
    identity_hash: str
    file_hash: Optional[str]
    pixel_hash: Optional[str]
    stamp: Optional[str]


@dataclass
class MapEntry:
    backup_name: str
    user_rel: str
    identity_hash: str
    match_type: str  # file_hash|pixel_hash
    size: int
    backup_file_hash: Optional[str] = None
    user_file_hash: Optional[str] = None
    pixel_hash: Optional[str] = None
    ambiguous: bool = False
    reused_source: bool = False
    score_seconds: Optional[float] = None


def iter_files_recursive(base_dir: Path) -> Iterable[Tuple[Path, str]]:
    base_dir = base_dir.resolve()
    for root, _, files in os.walk(base_dir):
        for fn in files:
            ap = Path(root) / fn
            rp = os.path.relpath(ap, base_dir).replace("\\", "/")
            yield ap, rp


def iter_files_flat(dir_path: Path) -> Iterable[Tuple[Path, str]]:
    dir_path = dir_path.resolve()
    for fn in os.listdir(dir_path):
        ap = dir_path / fn
        if ap.is_file():
            yield ap, fn


def _hash_worker(args: Tuple[str, str]) -> Tuple[str, str]:
    p, algo = args
    return p, hash_file_bytes(Path(p), algo=algo)


def _pixel_hash_worker(args: Tuple[str, str, int]) -> Tuple[str, str]:
    p, algo, block_rows = args
    return p, hash_image_pixels_gdal(Path(p), algo=algo, block_rows=block_rows)


def build_inventory(
    folder: Path,
    *,
    recursive: bool,
    file_hash_algo: str = "sha256",
    pixel_hash_algo: str = "sha256",
    pixel_block_rows: int = 256,
    workers: int = 0,
    tiff_identity: str = "pixel",
    compute_tiff_file_hash: bool = False,
) -> List[FileInfo]:
    """Build inventory and compute identity hashes.

    - Non-TIFF: identity = file hash
    - TIFF: identity = pixel hash by default (tiff_identity='pixel')

    Returns a list of FileInfo objects.

    NOTE: For large datasets, you may want persistent caching; not implemented here yet.
    """

    folder = folder.resolve()
    entries: List[Tuple[Path, str, int, float]] = []

    it = iter_files_recursive(folder) if recursive else iter_files_flat(folder)
    for ap, rp in it:
        st = ap.stat()
        entries.append((ap, rp, int(st.st_size), float(st.st_mtime)))

    if workers <= 0:
        workers = os.cpu_count() or 1

    # Decide which hashes we need
    need_file: List[Tuple[str, str]] = []
    need_pixel: List[Tuple[str, str, int]] = []

    for ap, _rp, _sz, _mt in entries:
        if _is_tiff(ap):
            if tiff_identity == "pixel":
                need_pixel.append((str(ap), pixel_hash_algo, pixel_block_rows))
                if compute_tiff_file_hash:
                    need_file.append((str(ap), file_hash_algo))
            else:
                need_file.append((str(ap), file_hash_algo))
        else:
            need_file.append((str(ap), file_hash_algo))

    file_hashes: Dict[str, str] = {}
    pixel_hashes: Dict[str, str] = {}

    if need_file:
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            for p, h in ex.map(_hash_worker, need_file, chunksize=16):
                file_hashes[p] = h

    if need_pixel:
        with cf.ProcessPoolExecutor(max_workers=workers) as ex:
            for p, h in ex.map(_pixel_hash_worker, need_pixel, chunksize=1):
                pixel_hashes[p] = h

    out: List[FileInfo] = []
    for ap, rp, sz, mt in entries:
        ap_s = str(ap)
        stamp_dt = extract_datetime(rp) or extract_datetime(ap.name)
        stamp = stamp_dt.isoformat(timespec="seconds") if stamp_dt else None

        fh = file_hashes.get(ap_s)
        ph = pixel_hashes.get(ap_s)

        if _is_tiff(ap) and tiff_identity == "pixel":
            if ph is None:
                raise RuntimeError(f"Missing pixel hash for TIFF: {ap}")
            ident = ph
            match_type = "pixel_hash"
        else:
            if fh is None:
                raise RuntimeError(f"Missing file hash for: {ap}")
            ident = fh
            match_type = "file_hash"

        out.append(
            FileInfo(
                abs_path=ap_s,
                rel_path=rp,
                size=sz,
                mtime=mt,
                identity_hash=ident,
                file_hash=fh,
                pixel_hash=ph,
                stamp=stamp,
            )
        )

    return out


def group_by_identity(files: List[FileInfo]) -> Dict[str, List[FileInfo]]:
    m: Dict[str, List[FileInfo]] = {}
    for fi in files:
        m.setdefault(fi.identity_hash, []).append(fi)
    return m


def build_name_mapping(
    backup_files: List[FileInfo],
    user_files: List[FileInfo],
    *,
    tolerance_seconds: int = 3600,
) -> Tuple[List[MapEntry], List[str], List[str]]:
    """Build mapping entries; handle duplicates by timestamp proximity if possible."""

    backup_by = group_by_identity(backup_files)
    user_by = group_by_identity(user_files)

    entries: List[MapEntry] = []
    unmatched_backup: List[str] = []
    unmatched_user: List[str] = []

    # Build set for quick membership
    backup_ids = set(backup_by.keys())

    def _sorted(files: List[FileInfo]) -> List[FileInfo]:
        def key(fi: FileInfo):
            has_stamp = 0 if fi.stamp else 1
            return (has_stamp, fi.stamp or "", len(fi.rel_path), fi.rel_path.lower())

        return sorted(files, key=key)

    def _choose_best(target_stamp: Optional[str], candidates: List[FileInfo], used: set) -> Tuple[FileInfo, Optional[float], bool, bool]:
        pool = [c for c in candidates if c.abs_path not in used]
        if not pool:
            pool = candidates

        if target_stamp:
            try:
                ts = dt.datetime.fromisoformat(target_stamp)
            except Exception:
                ts = None
            if ts is not None:
                scored = []
                for c in pool:
                    if not c.stamp:
                        continue
                    try:
                        cs = dt.datetime.fromisoformat(c.stamp)
                    except Exception:
                        continue
                    delta = abs((cs - ts).total_seconds())
                    scored.append((delta, len(c.rel_path), c.rel_path.lower(), c))
                if scored:
                    scored.sort(key=lambda x: (x[0], x[1], x[2]))
                    best_delta = scored[0][0]
                    ambiguous = len(scored) > 1 and abs(scored[1][0] - best_delta) < 1e-9
                    within = best_delta <= tolerance_seconds
                    return scored[0][3], best_delta, within, ambiguous

        pool_sorted = _sorted(pool)
        ambiguous = len(pool_sorted) > 1
        return pool_sorted[0], None, False, ambiguous

    for ident, b_list in backup_by.items():
        u_list = user_by.get(ident, [])
        if not u_list:
            for b in b_list:
                unmatched_backup.append(b.rel_path)
            continue

        b_sorted = _sorted(b_list)
        u_sorted = _sorted(u_list)

        used_user: set = set()
        for b in b_sorted:
            chosen, score, _within, ambiguous = _choose_best(b.stamp, u_sorted, used_user)
            reused = chosen.abs_path in used_user
            used_user.add(chosen.abs_path)

            match_type = "pixel_hash" if b.pixel_hash else "file_hash"
            entries.append(
                MapEntry(
                    backup_name=b.rel_path,
                    user_rel=chosen.rel_path,
                    identity_hash=ident,
                    match_type=match_type,
                    size=b.size,
                    backup_file_hash=b.file_hash,
                    user_file_hash=chosen.file_hash,
                    pixel_hash=b.pixel_hash,
                    ambiguous=ambiguous,
                    reused_source=reused,
                    score_seconds=score,
                )
            )

        # extra user files for this identity
        used_set = set(used_user)
        for u in u_sorted:
            if u.abs_path not in used_set:
                unmatched_user.append(u.rel_path)

    # user identities absent in backup
    for u in user_files:
        if u.identity_hash not in backup_ids:
            unmatched_user.append(u.rel_path)

    return entries, sorted(set(unmatched_backup)), sorted(set(unmatched_user))


def resolve_backupedfiles_dir(backup_root: Path) -> Path:
    """Accepts export root or BackupedFiles dir."""
    backup_root = backup_root.resolve()
    if backup_root.name.lower() == "backupedfiles" and backup_root.is_dir():
        return backup_root
    candidate = backup_root / "BackupedFiles"
    if candidate.is_dir():
        return candidate
    raise FileNotFoundError("Could not locate BackupedFiles")


def write_mapping_json(
    out_path: Path,
    *,
    backup_root: Path,
    user_root: Path,
    entries: List[MapEntry],
    unmatched_backup: List[str],
    unmatched_user: List[str],
    meta: Optional[dict] = None,
) -> None:
    obj = {
        "version": 1,
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "backup_root": str(backup_root),
        "user_root": str(user_root),
        "meta": meta or {},
        "stats": {
            "mapped": len(entries),
            "unmatched_backup": len(unmatched_backup),
            "unmatched_user": len(unmatched_user),
        },
        "entries": [asdict(e) for e in entries],
        "unmatched_backup": unmatched_backup,
        "unmatched_user": unmatched_user,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(obj, indent=2), encoding="utf-8")


def build_mapping(
    *,
    user_export_root: Path,
    backup_root: Path,
    out_dir: Path,
    algo: str = "sha256",
    max_workers: int = 8,
) -> dict:
    """High-level helper used by CLI.

    Outputs (under out_dir):
      - mapping.json (full mapping payload; legacy name kept)
      - mapping_summary.json (small summary for QC tooling)
      - equivalence_map.tsv (flat mapping, easy to inspect)

    Note: previous versions only wrote mapping.json. The additional outputs help
    downstream QC and make it easier to treat this as an integrity ledger.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    backup_files_dir = resolve_backupedfiles_dir(backup_root)

    backup = build_inventory(
        backup_files_dir,
        recursive=False,
        file_hash_algo=algo,
        pixel_hash_algo="sha256",
        workers=max_workers,
        tiff_identity="pixel",
        compute_tiff_file_hash=True,
    )
    user = build_inventory(
        user_export_root,
        recursive=True,
        file_hash_algo=algo,
        pixel_hash_algo="sha256",
        workers=max_workers,
        tiff_identity="pixel",
        compute_tiff_file_hash=True,
    )
    entries, ub, uu = build_name_mapping(backup, user)

    out_json = out_dir / "mapping.json"
    write_mapping_json(
        out_json,
        backup_root=backup_files_dir,
        user_root=user_export_root,
        entries=entries,
        unmatched_backup=ub,
        unmatched_user=uu,
        meta={"algo": algo, "max_workers": max_workers},
    )

    # Write a small summary for QC tooling
    match_type_counts: Dict[str, int] = {}
    ambiguous = 0
    for e in entries:
        match_type_counts[e.match_type] = match_type_counts.get(e.match_type, 0) + 1
        if e.ambiguous:
            ambiguous += 1

    summary = {
        "version": 1,
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "backup_root": str(backup_files_dir),
        "user_root": str(user_export_root),
        "algo": algo,
        "mapped": len(entries),
        "unmatched_backup": len(ub),
        "unmatched_user": len(uu),
        "ambiguous": ambiguous,
        "match_type_counts": match_type_counts,
    }
    out_summary = out_dir / "mapping_summary.json"
    out_summary.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Write TSV for quick inspection
    out_tsv = out_dir / "equivalence_map.tsv"
    with out_tsv.open("w", encoding="utf-8", newline="") as f:
        f.write("backup_name\tuser_rel\tmatch_type\tidentity_hash\tbackup_file_hash\tuser_file_hash\tpixel_hash\tambiguous\n")
        for e in entries:
            f.write(
                "\t".join(
                    [
                        e.backup_name,
                        e.user_rel,
                        e.match_type,
                        e.identity_hash,
                        e.backup_file_hash or "",
                        e.user_file_hash or "",
                        e.pixel_hash or "",
                        "1" if e.ambiguous else "0",
                    ]
                )
                + "\n"
            )

    return {"mapping_json": out_json, "mapping_summary": out_summary, "equivalence_tsv": out_tsv}
