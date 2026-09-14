"""Conservative, transactional plain-tree restoration for Script A products.

Reuses the upstream ROOT writer, canonical pixel hash and reversible chunk
filters, with in-staging recorded-dedup restoration and resumable verification.
Source packages are never modified. Unknown manifest layouts
are rejected rather than silently claiming a complete restore.

Supports the upstream ROOT v3 object/index contract and binary index contract.
Checkpointed staging can be resumed, including legacy failed candidates.
Pixel hashes use the upstream canonical GDAL implementation, not TIFF bytes.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator


class RestoreError(RuntimeError):
    """A restore cannot be completed safely or its prerequisites are missing."""


@dataclass
class Backends:
    """Dependency injection for tests; default functions are loaded lazily."""
    dedup: Callable[..., Any] | None = None
    root: Callable[..., Any] | None = None
    binary: Callable[..., Any] | None = None
    root_writer: Callable[..., Any] | None = None
    pixel_hash: Callable[..., str] | None = None


NATIVE_SUFFIXES = {".tif", ".tiff", ".fimg", ".bil", ".hdr"}
SOURCE_KEYS = (
    "source_relpath", "src_relpath", "original_relpath", "original_relative_path",
    "logical_relpath", "relative_path", "rel_path", "relpath", "source_path",
    "original_path", "src_path", "path", "filename", "source", "src",
)
# Exact columns emitted by dedup.run.dedup_tree(). Logical paths are relative
# to PRODUCT/data/, not PRODUCT/ and not the manifest's own directory.
DEDUP_UPSTREAM_COLUMNS = (
    "removed_logical_path", "canonical_logical_path", "size_bytes", "digest",
)
DEDUP_TARGET_KEYS = (
    "removed_logical_path",
    "relpath", "relative_path", "rel_path", "original_relpath", "logical_relpath",
    "original_path", "logical_path", "path", "removed_relpath", "duplicate_relpath",
)
CHUNK_DIR_NAMES = {"_chunkstores", "tif_chunk_store", "binary_chunk_store"}
TEMP_NAME = re.compile(r"^\.restore-(?:root|binary|file|copy|json)-[A-Za-z0-9_]+$")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".restore-json-", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_file() and os.name != "nt":
            temp.chmod(path.stat().st_mode & 0o777)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _relative(value: str) -> Path:
    """Validate a *relative* path, including Windows paths on POSIX hosts."""
    value = str(value).replace("\\", "/")
    if not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise RestoreError(f"Expected a relative path, got {value!r}")
    parts = PurePosixPath(value).parts
    if not parts or any(p in {"..", ""} or ":" in p or "\x00" in p for p in parts):
        raise RestoreError(f"Unsafe relative path: {value!r}")
    if any(TEMP_NAME.fullmatch(p) for p in parts):
        raise RestoreError(f"Reserved restoration-temporary path: {value!r}")
    return Path(*parts)


def _inside(parent: Path, child: Path) -> bool:
    return child == parent or parent in child.parents


def _files(root: Path) -> Iterator[Path]:
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            p = Path(directory) / name
            if p.is_file():
                yield p


def _reject_links(root: Path) -> None:
    if root.is_symlink() or (root.exists() and getattr(root.lstat(), "st_reparse_tag", 0)):
        raise RestoreError(f"Source/staging root must not be a reparse point or link: {root}")
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            junction = bool(getattr(path.lstat(), "st_reparse_tag", 0))
            if path.is_symlink() or junction or (hasattr(path, "is_junction") and path.is_junction()):
                raise RestoreError(f"Symlinks are not accepted in a source/staging tree: {path}")
            if name in files and not path.is_file():
                raise RestoreError(f"Not a regular file: {path}")


def _archive_stem(path: Path) -> str | None:
    for suffix in (".tar.zst", ".tar"):
        if path.name.endswith(suffix):
            return path.name[:-len(suffix)]
    return None


def _is_wrapper(path: Path, data: Path, extras: set[Path]) -> bool:
    rel = path.relative_to(data)
    if rel in extras:
        return True
    stem = _archive_stem(path)
    if stem is None:
        return False
    parts = rel.parts
    if len(parts) == 1:
        return stem in {"ActionProtocols", "SeedImages", "TrayProfiles"}
    if len(parts) == 2 and stem == "Measurement":
        return True
    # Deliberately excludes FC*/Measurement/*_FcTar.tar (native acquisition).
    return len(parts) == 3 and parts[1] == "Analysis"


def _wrappers(data: Path, extras: set[Path]) -> list[Path]:
    return [p for p in _files(data) if _is_wrapper(p, data, extras)]


@contextmanager
def _tar_stream(path: Path) -> Iterator[tarfile.TarFile]:
    """Streaming extraction; use Python zstandard or the zstd executable."""
    if not path.name.endswith(".zst"):
        with tarfile.open(path, mode="r|*") as tf:
            yield tf
        return
    try:
        import zstandard as zstd
    except ImportError:
        executable = shutil.which("zstd")
        if not executable:
            raise RestoreError("Install zstandard (pip install zstandard) to read .tar.zst")
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                [executable, "-d", "-q", "-c", "--", str(path)],
                stdout=subprocess.PIPE, stderr=errors,
            )
            assert process.stdout is not None
            try:
                with tarfile.open(fileobj=process.stdout, mode="r|") as tf:
                    yield tf
                # Drain so a truncated/corrupt zstd trailer is not overlooked.
                while process.stdout.read(1024 * 1024):
                    pass
                code = process.wait()
                if code:
                    errors.seek(0)
                    raise RestoreError(f"zstd failed for {path}: {errors.read().decode(errors='replace')}")
            finally:
                process.stdout.close()
                if process.poll() is None:
                    process.kill()
                    process.wait()
    else:
        with path.open("rb") as raw:
            with zstd.ZstdDecompressor().stream_reader(raw) as stream:
                with tarfile.open(fileobj=stream, mode="r|") as tf:
                    yield tf
                while stream.read(1024 * 1024):
                    pass


def _unpack_one(path: Path, data: Path, retain_root: Path | None = None) -> dict[str, Any]:
    stem = _archive_stem(path)
    if stem is None:
        raise RestoreError(f"Unsupported wrapper: {path}")
    grouped = path.parent == data and stem in {"ActionProtocols", "SeedImages"}
    destination = data if grouped else path.parent / stem
    logical_prefix = destination.relative_to(data).parts
    base: Path | None = data if grouped else None
    count = total = 0
    with _tar_stream(path) as tf:
        for member in tf:
            if member.name in {".", "./", ""} and member.isdir():
                continue
            rel = _relative(member.name)
            if base is None:
                # Script A's Measurement.tar contains _chunkstores/, NOT
                # Measurement/. Never add an extra Measurement path component.
                if stem == "Measurement" and rel.parts[0] == "_chunkstores":
                    base = path.parent
                elif logical_prefix and rel.parts[:len(logical_prefix)] == logical_prefix:
                    base = data
                elif rel.parts[0] == stem:
                    base = path.parent
                else:
                    base = destination
            target = base / rel
            if not _inside(data.resolve(), target.resolve()):
                raise RestoreError(f"Archive member escapes data/: {member.name!r}")
            # Never accept special files or links from archives.
            if not (member.isdir() or member.isfile()):
                raise RestoreError(f"Unsupported archive member type: {member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            handle = tf.extractfile(member)
            if handle is None:
                raise RestoreError(f"Unreadable archive member: {member.name!r}")
            fd, temporary = tempfile.mkstemp(prefix=".restore-file-", dir=target.parent)
            tmp = Path(temporary)
            try:
                with os.fdopen(fd, "wb") as out, handle:
                    shutil.copyfileobj(handle, out, length=1024 * 1024)
                if tmp.stat().st_size != member.size:
                    raise RestoreError(f"Truncated archive member: {member.name!r}")
                if target.exists():
                    if not target.is_file() or _sha256(target) != _sha256(tmp):
                        raise RestoreError(f"Conflicting pre-existing file: {target.relative_to(data)}")
                else:
                    tmp.replace(target)
                    # Retain useful ordinary permission bits, not setuid/setgid.
                    target.chmod((member.mode & 0o777) | 0o600)
                count += 1
                total += member.size
            finally:
                tmp.unlink(missing_ok=True)
    destination.mkdir(parents=True, exist_ok=True)
    record = {"archive": path.relative_to(data).as_posix(), "files": count, "bytes": total}
    # This is the staging copy only. The source archive always remains intact.
    if retain_root is None:
        path.unlink()
    else:
        saved = retain_root / "archives" / path.relative_to(data)
        saved.parent.mkdir(parents=True, exist_ok=True)
        if saved.exists():
            if not saved.is_file() or _sha256(saved) != _sha256(path):
                raise RestoreError(f"Conflicting retained archive: {saved}")
            path.unlink()
        else:
            path.rename(saved)
        record["retained"] = saved.relative_to(retain_root).as_posix()
    return record


def _unpack(data: Path, extras: set[Path], records: list[dict[str, Any]],
            retain_root: Path | None = None) -> None:
    for _ in range(32):
        pending = _wrappers(data, extras)
        if not pending:
            return
        for path in pending:
            records.append(_unpack_one(path, data, retain_root))
    raise RestoreError("More than 32 wrapper layers; refusing recursive archive expansion")


def _report_result(value: Any, destination: Path, name: str) -> dict[str, Any]:
    """Retain backend reports and reject explicit failure signals.

This is NOT a substitute for independent hash/pixel round-trip verification.
Unknown report fields are retained rather than interpreted as proof of fidelity.
"""
    if isinstance(value, dict):
        content = value
    elif isinstance(value, (str, os.PathLike)) and Path(value).is_file():
        original = Path(value)
        if original.suffix.lower() != ".json":
            raise RestoreError(f"Backend returned a non-JSON report: {original}")
        content = json.loads(original.read_text(encoding="utf-8-sig"))
    else:
        raise RestoreError(f"{name} did not return a readable JSON report")
    _write_json(destination / f"{name}.json", content)
    bad_keys = {
        "errors", "error", "failures", "failed", "missing", "missing_files",
        "missing_chunks", "missing_canonical", "hash_mismatch", "hash_mismatches", "mismatches",
        "unresolved", "files_failed", "n_failed", "n_errors", "n_missing",
    }

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for key, item in node.items():
                key_lower = str(key).lower()
                if key_lower in bad_keys and item not in (None, False, 0, "", "0", [], {}):
                    raise RestoreError(f"{name} reports {key}={str(item)[:200]}")
                if key_lower == "status" and str(item).lower() in {"error", "failed", "failure", "partial", "incomplete"}:
                    raise RestoreError(f"{name} reports status={item}")
                if key_lower in {"success", "ok"} and item is False:
                    raise RestoreError(f"{name} reports {key}=false")
                visit(item)
        elif isinstance(node, list):
            for item in node:
                visit(item)
    visit(content)
    return {"report": f"reports/restore/{name}.json", "explicit_failure_signals": False}


def _dedup_targets(manifest: Path) -> list[Path]:
    """Validate manifest paths before the backend copies or creates any files.

    The upstream map uses removed_logical_path -> canonical_logical_path.
    Both are data-relative paths. size_bytes and digest are retained, not
    reinterpreted as a particular hash algorithm (the algo is in its report).
    The candidate's previous target aliases remain for injected legacy backends;
    their presence alone does not make the upstream backend support those schemas.
    """
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)):
            raise RestoreError(f"Duplicate dedup_map.tsv columns: {fields}")
        upstream = any(key in fields for key in DEDUP_UPSTREAM_COLUMNS[:2])
        if upstream:
            missing = [key for key in DEDUP_UPSTREAM_COLUMNS if key not in fields]
            if missing:
                raise RestoreError(f"Incomplete upstream dedup_map.tsv; missing columns: {missing}")
            column = "removed_logical_path"
        else:
            column = next((key for key in DEDUP_TARGET_KEYS if key in fields), None)
        if column is None:
            raise RestoreError(
                f"Unrecognized dedup_map.tsv columns: {fields}. "
                "Expected the upstream columns removed_logical_path, "
                "canonical_logical_path, size_bytes, digest."
            )
        targets = []
        canonical_by_target: dict[Path, Path] = {}
        for number, row in enumerate(reader, 2):
            if None in row:
                raise RestoreError(f"Extra fields at {manifest.name}:{number}")
            if not row.get(column):
                raise RestoreError(f"Missing dedup target at {manifest.name}:{number}")
            target = _relative(row[column])
            if upstream:
                if not row.get("canonical_logical_path"):
                    raise RestoreError(f"Missing canonical_logical_path at {manifest.name}:{number}")
                canonical = _relative(row["canonical_logical_path"])
                if canonical == target:
                    raise RestoreError(f"Dedup target equals canonical at {manifest.name}:{number}")
                prior = canonical_by_target.get(target)
                if prior is not None and prior != canonical:
                    raise RestoreError(f"Conflicting canonical paths for dedup target {target}")
                canonical_by_target[target] = canonical
                try:
                    size = int(row.get("size_bytes") or "")
                except ValueError as exc:
                    raise RestoreError(f"Invalid size_bytes at {manifest.name}:{number}") from exc
                if size < 0:
                    raise RestoreError(f"Negative size_bytes at {manifest.name}:{number}")
                if not row.get("digest"):
                    raise RestoreError(f"Missing digest at {manifest.name}:{number}")
            targets.append(target)
    return sorted(set(targets))


def _dedup_hint(product: Path) -> bool:
    """Hints only: manifests and on-disk objects remain authoritative."""
    keys = {"dedup", "dedup_enabled", "enable_dedup", "use_dedup", "apply_dedup", "do_dedup"}

    def requested(node: Any) -> bool:
        if isinstance(node, dict):
            return any(
                (k in keys and (v is True or str(v).lower() in {"true", "yes", "1"}))
                or requested(v) for k, v in node.items()
            )
        if isinstance(node, list):
            return any(requested(v) for v in node)
        return False
    for path in (product / "reports").glob("run_*.json"):
        try:
            if requested(json.loads(path.read_text(encoding="utf-8-sig"))):
                return True
        except (ValueError, OSError):
            # A broken report must not be used as a source of restoration paths.
            continue
    return False


def _restore_dedup_legacy(product: Path, reports: Path, backends: Backends) -> dict[str, Any]:
    manifest = product / "reports" / "dedup" / "dedup_map.tsv"
    if not manifest.exists():
        if _dedup_hint(product):
            raise RestoreError("A run report enables dedup, but reports/dedup/dedup_map.tsv is missing")
        return {"detected": False, "note": "No dedup manifest. This does not prove that missing manifests never existed."}
    targets = _dedup_targets(manifest)
    if not targets:
        return {"detected": True, "targets": 0}
    backend = backends.dedup
    if backend is None:
        try:
            from psi_export_rebuilder.dedup.restore import restore_dedup_tree
        except ImportError as exc:
            raise RestoreError("Install this patch in the psi-export-rebuilder checkout and install its dependencies") from exc
        backend = restore_dedup_tree
    data = product / "data"
    with tempfile.TemporaryDirectory(prefix=".dedup-", dir=product) as temp:
        restored = Path(temp) / "restored"
        result = backend(dedup_root=product, restore_root=restored, mode="copy")
        result_info = _report_result(result, reports, "dedup_backend")
        _reject_links(restored)
        made = 0
        for rel in targets:
            target = data / rel
            candidates = [p for p in (restored / rel, restored / "data" / rel) if p.is_file()]
            if not candidates:
                if target.is_file():
                    continue
                raise RestoreError(f"Dedup backend did not materialize {rel}")
            incoming = candidates[0]
            for other in candidates[1:]:
                if _sha256(other) != _sha256(incoming):
                    raise RestoreError(f"Ambiguous dedup output layout for {rel}")
            if target.exists():
                if not target.is_file() or _sha256(target) != _sha256(incoming):
                    raise RestoreError(f"Dedup result conflicts with an existing file: {rel}")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(incoming, target)
                made += 1
    return {"detected": True, "targets": len(targets), "new_files": made, **result_info}


def _chunk_roots(data: Path) -> list[Path]:
    roots = []
    for directory, dirs, _ in os.walk(data, followlinks=False):
        for name in list(dirs):
            if name in CHUNK_DIR_NAMES or name.endswith("_chunkstore"):
                roots.append(Path(directory) / name)
                dirs.remove(name)
    return sorted(roots)


def inspect_product(product_root: Path) -> dict[str, Any]:
    from .product_inputs import input_layout
    product = product_root.expanduser().resolve()
    _reject_links(product)
    spec = input_layout(product)
    data = Path(spec["data_root"])
    for directory, dirs, files in os.walk(product):
        for name in dirs + files:
            if TEMP_NAME.fullmatch(name):
                raise RestoreError(f"Source contains a reserved restoration-temporary name: {Path(directory) / name}")
    manifest = product / "reports/dedup/dedup_map.tsv"
    historical = spec["already_plain"]
    dedup_targets = len(_dedup_targets(manifest)) if manifest.is_file() and not historical else None
    dedup_requested = _dedup_hint(product) if not historical else False
    reports_bundled = any(b["component"] == "reports" for b in spec["bundles"])
    if dedup_requested and not manifest.is_file() and not reports_bundled:
        raise RestoreError("A run report enables dedup, but reports/dedup/dedup_map.tsv is missing")
    from .storage import read_product_text
    jxl_report = read_product_text(product, 'transform/jxl/png_to_jxl_datarepo_report.json') if not historical else None
    jxl_replacements = bool(json.loads(jxl_report).get('removed_original_png')) if jxl_report else False
    return {
        "visible_jxl_replacements": jxl_replacements,
        "product_root": str(product), "input_layout": spec,
        "visible_wrappers": [p.relative_to(data).as_posix() for p in _wrappers(data, set())] if data.is_dir() else [],
        "visible_chunkstores": [p.relative_to(data).as_posix() for p in _chunk_roots(data)] if data.is_dir() else [],
        "dedup_manifest": manifest.is_file(), "dedup_targets": dedup_targets,
        "dedup_requested_in_available_reports": dedup_requested,
        "dedup_check_deferred_until_unzip": reports_bundled,
        "note": "ZIP central directories are inspected, not payload CRCs. Hidden stores and reports are checked after extraction.",
    }



def _copy_atomic(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".restore-copy-", dir=target.parent)
    os.close(fd)
    temp = Path(name)
    try:
        shutil.copy2(source, temp)
        if temp.stat().st_size != source.stat().st_size:
            raise RestoreError(f"Incomplete copy: {source}")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _restore_dedup(product: Path, reports: Path, backends: Backends, *, repair: bool = False) -> dict[str, Any]:
    """Restore exact upstream file-map rows in place IN STAGING, not via a
    second full-tree copy. Verify retained copies and every existing duplicate.
    Legacy injected test backends retain their previous contract.
    """
    manifest = product / "reports/dedup/dedup_map.tsv"
    if not manifest.exists():
        if _dedup_hint(product):
            raise RestoreError("Dedup enabled but reports/dedup/dedup_map.tsv is missing")
        return {"detected": False}
    targets = _dedup_targets(manifest)
    if not targets:
        return {"detected": True, "targets": 0}
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if "removed_logical_path" not in (reader.fieldnames or []):
            if backends.dedup is None:
                raise RestoreError("Only the explicit upstream dedup schema is supported without a custom backend")
            return _restore_dedup_legacy(product, reports, backends)
        rows = list(reader)
    data = product / "data"
    made = reused = repaired = 0
    # The digest algorithm is not encoded in the map header. Equality of
    # canonical and target bytes is checked using a fresh SHA-256. Do not
    # reinterpret the recorded digest without its algorithm declaration.
    digests: dict[Path, tuple[str, int]] = {}
    unique: set[Path] = set()
    for row in rows:
        rel = _relative(row["removed_logical_path"])
        if rel in unique:
            continue
        unique.add(rel)
        canonical = data / _relative(row["canonical_logical_path"])
        target = data / rel
        if not canonical.is_file():
            raise RestoreError(f"Missing dedup canonical file: {row['canonical_logical_path']}")
        size = int(row["size_bytes"])
        if canonical.stat().st_size != size:
            raise RestoreError(f"Dedup canonical size mismatch: {row['canonical_logical_path']}")
        if canonical not in digests:
            digests[canonical] = (_sha256(canonical), size)
        expected = digests[canonical][0]
        if target.exists():
            if not target.is_file():
                raise RestoreError(f"Dedup target is not a regular file: {rel}")
            if target.stat().st_size == size and _sha256(target) == expected:
                reused += 1
                continue
            if not repair:
                raise RestoreError(f"Dedup result conflicts with an existing file: {rel}")
            repaired += 1
        else:
            made += 1
        _copy_atomic(canonical, target)
        if target.stat().st_size != size or _sha256(target) != expected:
            raise RestoreError(f"Dedup copy validation failed: {rel}")
    result = {"detected": True, "targets": len(targets), "new_files": made,
              "reused_files": reused, "repaired_files": repaired,
              "verification": "target bytes compared with retained canonical bytes using SHA-256; "
                              "not independent validation of a digest whose algorithm was not declared"}
    _write_json(reports / "dedup_backend.json", result)
    return result


STATE_SCHEMA = "psi-plain-restore-state/2"
RESERVED = {".restore-audit", "source_package", "RESTORE_FAILED.json", "storage_intermediates"}


def _source_signature(product: Path) -> dict[str, Any]:
    """Lightweight change guard: relative names, lengths and nanosecond mtimes.

    This avoids rehashing all source archives on every resume. It is not a
    cryptographic proof against content changes preserving those attributes.
    """
    h = hashlib.sha256(); count = total = 0
    for path in _files(product):
        stat = path.stat()
        h.update(json.dumps([path.relative_to(product).as_posix(), stat.st_size, stat.st_mtime_ns]).encode())
        h.update(b"\n"); count += 1; total += stat.st_size
    return {"algorithm": "sha256(relative-path,size,mtime_ns)", "digest": h.hexdigest(),
            "files": count, "bytes": total}


def _audit_dir(stage: Path) -> Path:
    paths = [p for p in (stage / ".restore-audit", stage / "reports/restore")
             if (p / "state.json").is_file()]
    if len(paths) > 1:
        raise RestoreError("More than one restoration state exists in staging")
    if paths:
        return paths[0]
    return stage / ".restore-audit"


def read_resume_info(stage_root: Path) -> dict[str, Any]:
    """Read identity without changing the staging tree (also used by the CLI)."""
    stage = stage_root.expanduser().resolve()
    audit = _audit_dir(stage)
    state = audit / "state.json"
    if state.is_file():
        obj = json.loads(state.read_text(encoding="utf-8-sig"))
        if obj.get("schema") != STATE_SCHEMA:
            raise RestoreError(f"Unsupported restoration state schema in {state}")
        return obj
    failed = stage / "RESTORE_FAILED.json"
    if not failed.is_file():
        raise RestoreError("Resume requires state.json or the legacy RESTORE_FAILED.json; "
                           "an arbitrary existing directory is not accepted")
    obj = json.loads(failed.read_text(encoding="utf-8-sig"))
    if obj.get("schema") != "psi-plain-restore/1" or obj.get("status") != "failed":
        raise RestoreError("This is not a recognized legacy failed staging tree")
    if not (stage / ".restore-audit/restore.json").is_file():
        raise RestoreError("Legacy staging has no completed initial-copy evidence")
    if (stage / "source_package").exists():
        raise RestoreError("Legacy failure occurred during finalization; automatic adoption is not supported")
    return {"schema": "legacy-candidate", "source": obj["source"], "destination": obj["destination"],
            "legacy_result": obj}


def find_resumable_stages(product_root: Path, output_root: Path) -> list[Path]:
    product, output = product_root.resolve(), output_root.resolve()
    candidates = []
    for stage in output.parent.glob(f".{output.name}.*.partial"):
        try:
            obj = read_resume_info(stage)
            if Path(obj["source"]).resolve() == product and Path(obj["destination"]).resolve() == output:
                candidates.append(stage)
        except (RestoreError, OSError, ValueError, KeyError):
            continue
    return sorted(candidates, key=lambda p: p.stat().st_mtime_ns, reverse=True)


def _copy_package(product: Path, stage: Path, *, resumed: bool) -> dict[str, int]:
    """Copy loose files once; read transport ZIPs directly into staging later."""
    from .product_inputs import input_layout, copy_roots
    spec = input_layout(product)
    zipped = {product / b["archive"] for b in spec["bundles"]}
    copied = reused = 0
    for source_root, destination_root in copy_roots(product, spec):
        for directory, dirs, files in os.walk(source_root):
            srcdir = Path(directory)
            destdir = stage / destination_root / srcdir.relative_to(source_root)
            destdir.mkdir(parents=True, exist_ok=True)
            for name in dirs:
                (destdir / name).mkdir(exist_ok=True)
            for name in sorted(files):
                src, dst = srcdir / name, destdir / name
                if src in zipped:
                    continue
                if resumed and dst.is_file() and dst.stat().st_size == src.stat().st_size and _sha256(dst) == _sha256(src):
                    reused += 1
                elif dst.exists() and (not resumed or not dst.is_file()):
                    raise RestoreError(f"Conflicting normalized product context: {dst}")
                else:
                    _copy_atomic(src, dst); copied += 1
    return {"copied_files_this_attempt": copied, "reused_files_this_attempt": reused,
            "transport_archives_not_copied": len(zipped)}


def _remove_abandoned_temps(stage: Path) -> int:
    """Only names reserved for this program's atomic candidates are removed.

    Source files and archive/index paths using these names are rejected before
    operations. This prevents crash leftovers leaking into the plain dataset.
    """
    count = 0
    for directory, dirs, files in os.walk(stage, followlinks=False):
        for name in list(dirs):
            if TEMP_NAME.fullmatch(name):
                shutil.rmtree(Path(directory) / name)
                dirs.remove(name)
                count += 1
        for name in files:
            if TEMP_NAME.fullmatch(name):
                (Path(directory) / name).unlink()
                count += 1
    return count


def _validate_resume_identity(stage: Path, product: Path, output: Path, info: dict[str, Any]) -> None:
    if not stage.is_dir() or stage.parent != output.parent or not stage.name.startswith(f".{output.name}.") or not stage.name.endswith(".partial"):
        raise RestoreError("Resume staging must be the matching sibling .<output>.*.partial directory")
    if _inside(product, stage) or _inside(stage, product) or stage == output:
        raise RestoreError("Source, output and staging must be disjoint")
    if Path(info["source"]).expanduser().resolve() != product or Path(info["destination"]).expanduser().resolve() != output:
        raise RestoreError("Resume source/destination do not match the recorded restoration identity")
    _reject_links(stage)


def _save_failure(stage: Path, audit: Path, state: dict[str, Any], result: dict[str, Any], exc: BaseException) -> None:
    state["status"] = "failed"
    state["last_error"] = f"{type(exc).__name__}: {exc}"
    result.update(status="failed", error=state["last_error"])
    # Finalization may already have moved .restore-audit to reports/restore.
    if not audit.exists():
        audit = _audit_dir(stage)
    try:
        _write_json(audit / "state.json", state)
        _write_json(stage / "RESTORE_FAILED.json", result)
        (audit / "last_error_traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")
    except OSError:
        pass


def _finalize_plain(stage: Path, audit: Path, product: Path, output: Path,
                    state: dict[str, Any], result: dict[str, Any]) -> Path:
    context_layout = state.get("context_layout", "plain")
    context = stage / "source_package"
    if context_layout == "plain":
        context.mkdir(exist_ok=True)
    # Failure logs remain audit evidence, not an apparent failed final product.
    failed = stage / "RESTORE_FAILED.json"
    if failed.exists():
        history = audit / "failures"
        history.mkdir(exist_ok=True)
        shutil.move(str(failed), str(history / f"failure-{state['attempt']}.json"))
    if not state["phases"].get("context_moved"):
        # A interrupted move is resumed entry-by-entry. Never nest a second
        # metadata/reports directory inside an already moved one.
        for entry in (list(stage.iterdir()) if context_layout == "plain" else []):
            if entry.name in {"data", ".restore-audit", "source_package", "storage_intermediates"}:
                continue
            dst = context / entry.name
            if dst.exists():
                raise RestoreError(f"Finalization conflict; retained for inspection: {dst}")
            entry.rename(dst)
        state["phases"]["context_moved"] = True
        _write_json(audit / "state.json", state)
    # Copy checkpoints only by moving their directory; no data-tree copy.
    destination_audit = stage / "reports/restore"
    if audit != destination_audit:
        destination_audit.parent.mkdir(exist_ok=True)
        if destination_audit.exists():
            previous = stage / "previous_restore_source"
            if previous.exists():
                raise RestoreError(f"Restoration report conflict: {previous}")
            destination_audit.rename(previous)
        audit.rename(destination_audit)
        audit = destination_audit
    inventory = audit / "plain_manifest.jsonl"
    temp = audit / "plain_manifest.jsonl.tmp"
    count = total = 0
    with temp.open("w", encoding="utf-8") as handle:
        for path in _files(stage / "data"):
            row = {"path": path.relative_to(stage).as_posix(), "size": path.stat().st_size, "sha256": _sha256(path)}
            handle.write(json.dumps(row) + "\n"); count += 1; total += row["size"]
        handle.flush(); os.fsync(handle.fileno())
    os.replace(temp, inventory)
    result.update(status="completed", output_files=count, output_bytes=total,
                  inventory="reports/restore/plain_manifest.jsonl", context_layout=context_layout)
    state["status"] = "ready_to_publish"
    _write_json(audit / "state.json", state)
    _write_json(audit / "restore.json", result)
    (audit / "restore.md").write_text(
        "# Plain logical dataset restoration\n\n"
        f"Source: `{product}`\n\nFiles under data/: {count}\n\n"
        "ROOT validation uses the canonical decoded-pixel hash, including image shape, bands and dtype. "
        "It does not require byte-identical TIFF containers. Binary chunk outputs are checked against "
        "exact decoded chunk bytes. See chunks_plan.json and chunks_verified.jsonl.\n\n"
        "The source package was not changed. plain_manifest.jsonl inventories the output bytes; it is "
        "not proof that every source-export container was reproduced identically.\n", encoding="utf-8")
    readme = stage / ("README.md" if context_layout == "plain" else "RESTORATION_README.md")
    context_description = (
        "`source_package/` retains original metadata, mappings and reports as provenance; these describe "
        "the original package layout, not this working copy. " if context_layout == "plain" else
        "Original metadata, mappings and reports remain at their top-level locations for Script B. "
        "Those historical manifests describe the source package, not this working copy. "
    )
    readme.write_text(
        "# Restored plain logical dataset\n\n"
        f"## Dataset at a glance\n\n- **Restored data size:** {total:,} bytes in {count:,} files.\n"
        f"<!-- psi-original-dataset-size-bytes: {total} -->\n"
        "This size reference describes the current restored data/ tree.\n\n"
        "`data/` contains the released logical data after reversing packaging, recorded deduplication, "
        "and supported ROOT/FC/VNIR chunk stores. Native acquisition tar records remain intact.\n\n"
        + context_description + "`reports/restore/` contains the restore "
        "report, verification checkpoints, chunk evidence and a current SHA-256 inventory.\n\n"
        "ROOT pixel equivalence is checked using the repository's canonical GDAL hash. Container-byte "
        "identity is not asserted for reconstructed TIFFs. Deliberately excluded/deleted scientific "
        "files and original workbooks cannot be recovered by undoing storage transforms alone.\n",
        encoding="utf-8")
    with readme.open("a", encoding="utf-8") as handle:
        if state.get("keep_intermediates"):
            handle.write("\n`storage_intermediates/` contains the inner archives and chunk stores explicitly retained during restoration. "
                         "Transport ZIPs remain only in the source product. These are not part of the plain data/ inventory.\n")
        handle.write("\nOn some Windows systems, inherited permissions can require administrator approval on first access. "
                     "No automatic ACL reset or ownership change is performed.\n")
    if context_layout == "product":
        with readme.open("a", encoding="utf-8") as handle:
            handle.write("\nThis B working product retains original metadata/mappings/reports at their "
                         "top-level locations for the existing regeneration engine. Historical manifests "
                         "describe the source representation; they are not a current inventory.\n")
    result["access_policy"] = "Normal parent-inherited staging directory; no ACL repair or ownership changes"
    _write_json(audit / "restore.json", result)
    if output.exists():
        raise RestoreError("Output appeared while restoration was running; not overwritten")
    stage.rename(output)
    return output / "reports/restore/restore.json"


def restore_plain_dataset(
    product_root: Path,
    output_root: Path,
    *,
    extra_archives: tuple[str, ...] = (),
    verbose: int = 1,
    backends: Backends | None = None,
    resume_staging: Path | None = None,
    repair_existing: bool | None = None,
    context_layout: str = "plain",
    keep_intermediates: bool | None = None,
    discard_on_failure: bool = False,
    space_check: bool = True,
    allow_low_space: bool = False,
    interactive: bool = False,
) -> Path:
    """Restore to a new output, or resume the SAME managed partial staging tree.

    Resume enables repair of invalid planned outputs in staging by default.
    Candidates are verified before replacing existing files. Source files and
    a pre-existing final destination are never modified. A checkpointed source
    change guard is metadata-based, not a full content rehash of the source.
    """
    from .restore_plain_chunks import normalize_legacy_layout, restore_and_verify, cleanup_verified_stores
    product = product_root.expanduser().resolve()
    output = output_root.expanduser().resolve()
    if _inside(product, output) or _inside(output, product):
        raise RestoreError("Source and output directories must be disjoint")
    if output.exists():
        raise RestoreError(f"Output already exists; refusing to overwrite: {output}")
    if context_layout not in {"plain", "product"}:
        raise RestoreError("context_layout must be plain or product")
    plan = inspect_product(product)
    spec = plan["input_layout"]
    extras = {_relative(value) for value in extra_archives}
    if any(_archive_stem(p) is None for p in extras):
        raise RestoreError("--extra-archive requires a .tar or .tar.zst wrapper path")
    source_signature = _source_signature(product)
    hooks = backends or Backends()
    repair = bool(resume_staging) if repair_existing is None else repair_existing
    stage = resume_staging.expanduser().resolve() if resume_staging else None
    info = None
    if stage is not None:
        info = read_resume_info(stage)
        _validate_resume_identity(stage, product, output, info)
        if info.get("source_signature") and info["source_signature"] != source_signature:
            raise RestoreError("Source package changed since the staging checkpoint; resume refused")
        if info.get("context_layout", "plain") != context_layout:
            raise RestoreError("Resume context layout does not match the original attempt")
        if info.get("schema") == STATE_SCHEMA:
            requested = sorted(p.as_posix() for p in extras)
            # Additional explicitly identified wrappers can repair a failed
            # discovery pass. Previously recorded wrapper settings are retained.
            extras.update(_relative(p) for p in info.get("extra_archives", []))
    if info is not None and keep_intermediates is not None and bool(info.get("keep_intermediates", False)) != keep_intermediates:
        raise RestoreError("Resume must use the original keep_intermediates setting")
    keep_intermediates = bool(info.get("keep_intermediates", False)) if keep_intermediates is None and info else bool(keep_intermediates)
    from .storage import estimate_space, confirm_space, normal_stage
    space_plan = None
    if space_check:
        space_plan = estimate_space(product, output, keep_intermediates=keep_intermediates, stage=stage)
        confirm_space(space_plan, allow_low_space=allow_low_space, interactive=interactive, verbose=verbose)
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.parent / f".{output.name}.restore.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RestoreError(f"Restore lock exists: {lock}. Do not remove it while another restore is running.") from exc
    with os.fdopen(fd, "w") as handle:
        handle.write(f"pid={os.getpid()}\nhost={socket.gethostname()}\n")
    started = time.monotonic()
    audit = None
    state: dict[str, Any] = {}
    result: dict[str, Any] = {}
    try:
        if stage is None:
            stage = normal_stage(output)
            audit = stage / ".restore-audit"
            audit.mkdir()
            state = {"schema": STATE_SCHEMA, "source": str(product), "destination": str(output),
                     "source_signature": source_signature, "phases": {}, "attempt": 1,
                     "extra_archives": sorted(p.as_posix() for p in extras), "status": "running"}
            result = {"schema": "psi-plain-restore/2", "source": str(product), "destination": str(output),
                      "started_utc": datetime.now(timezone.utc).isoformat(), "source_modified": False,
                      "inspection": plan, "archives": [], "status": "running"}
        else:
            audit = _audit_dir(stage)
            if info["schema"] == "legacy-candidate":
                result = info["legacy_result"]
                result["schema"] = "psi-plain-restore/2"
                state = {"schema": STATE_SCHEMA, "source": str(product), "destination": str(output),
                         "source_signature": source_signature, "phases": {"copied": True}, "attempt": 1,
                         "extra_archives": sorted(p.as_posix() for p in extras), "legacy_adopted": True}
                # Old versions recorded dedup success before building chunk
                # expectations. Recheck it in-place after fixing path layout.
                result["legacy_resume_note"] = (
                    "Adopted a legacy completed-copy staging tree. No pre-failure source signature existed; "
                    "the original product must not have been edited since that failed run.")
            else:
                state = info
                state["attempt"] += 1
                result_path = audit / "restore.json"
                result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {}
            state["status"] = "running"
            result["resumed_staging"] = str(stage)
            if verbose:
                print(f"Resuming existing staging tree (no full dataset recopy): {stage}", flush=True)
        state["context_layout"] = context_layout
        state["keep_intermediates"] = keep_intermediates
        retain_root = stage / "storage_intermediates" if keep_intermediates else None
        result["keep_intermediates"] = keep_intermediates
        if space_plan is not None:
            result["space_plan"] = space_plan
        state["extra_archives"] = sorted(p.as_posix() for p in extras)
        state["repair_existing"] = repair
        state.pop("last_error", None)
        result.pop("error", None)
        result["status"] = "running"
        result["attempt"] = state["attempt"]
        result["source_signature_scope"] = "relative paths, byte lengths, mtimes; not a source-content hash"
        _write_json(audit / "state.json", state)
        _write_json(audit / "restore.json", result)

        def checkpoint(phase: str) -> None:
            state["phases"][phase] = True
            _write_json(audit / "restore.json", result)
            _write_json(audit / "state.json", state)

        if resume_staging is not None:
            result["abandoned_temporary_items_removed"] = _remove_abandoned_temps(stage)
        if not state["phases"].get("copied"):
            if verbose:
                if spec["bundles"]:
                    print(f"Preparing staging; copying loose files only (ZIPs read directly): {stage}", flush=True)
                else:
                    print(f"Copying source package to isolated staging tree: {stage}", flush=True)
            result["copy"] = _copy_package(product, stage, resumed=resume_staging is not None)
            if _source_signature(product) != source_signature:
                raise RestoreError("Source package changed during the initial copy")
            checkpoint("copied")
        if not state["phases"].get("bundles_unpacked"):
            from .product_bundles import extract_bundle
            finished = state.setdefault("completed_bundles", [])
            for bundle in spec["bundles"]:
                if bundle["archive"] in finished:
                    continue
                if verbose:
                    print(f"Unpacking transport ZIP directly into staging: {bundle['archive']}", flush=True)
                result.setdefault("transport_zips", []).append(extract_bundle(product / bundle["archive"], stage))
                finished.append(bundle["archive"])
                _write_json(audit / "restore.json", result)
                _write_json(audit / "state.json", state)
            if spec["bundles"] and _source_signature(product) != source_signature:
                raise RestoreError("Source package changed during transport ZIP extraction")
            checkpoint("bundles_unpacked")
        data = stage / "data"
        if not data.is_dir():
            raise RestoreError("Staging data/ is missing")
        _reject_links(stage)
        if not state["phases"].get("unpacked"):
            if verbose:
                print("Unpacking remaining packaging wrappers (not native FC tar records)...", flush=True)
            _unpack(data, extras, result.setdefault("archives", []), retain_root)
            result.setdefault("layout_repairs", []).extend(normalize_legacy_layout(data))
            checkpoint("unpacked")
        if not state["phases"].get("dedup"):
            if verbose:
                print("Restoring/checking deduplication in staging without a second dataset copy...", flush=True)
            if spec["already_plain"]:
                result["dedup"] = {"detected": False, "skipped": "historical dedup evidence in already-restored input"}
            else:
                result["dedup"] = _restore_dedup(stage, audit, hooks, repair=repair)
            _unpack(data, extras, result.setdefault("archives", []), retain_root)
            result.setdefault("layout_repairs", []).extend(normalize_legacy_layout(data))
            checkpoint("dedup")
        if not state["phases"].get("jxl_verified"):
            from .restore_jxl import restore_recorded_pngs
            result["jxl"] = ({"detected": False, "skipped": "already restored input"}
                             if spec["already_plain"] else
                             restore_recorded_pngs(stage, repair=repair, retain_root=retain_root))
            checkpoint("jxl_verified")
        # New --extra-archive entries may have been supplied on resume after
        # a previous unknown-wrapper failure. Do not repeat successful copies.
        if _wrappers(data, extras):
            _unpack(data, extras, result.setdefault("archives", []), retain_root)
            result.setdefault("layout_repairs", []).extend(normalize_legacy_layout(data))
        unresolved = [p.relative_to(data).as_posix() for p in _files(data) if p.name.endswith(".tar.zst")]
        if unresolved:
            raise RestoreError(f"Unrecognized .tar.zst wrappers remain: {unresolved[:10]}; use --extra-archive")
        # Always revalidate planned outputs, including after partially completed
        # cleanup. Existing verified files survive; missing/corrupt ones are
        # rebuilt only when their source objects remain available.
        if verbose:
            print("Restoring/checking ROOT pixel hashes and binary chunk bytes...", flush=True)
        result["chunks"] = restore_and_verify(data, audit, hooks, repair=repair, verbose=verbose)
        checkpoint("chunks_verified")
        result["chunks"]["removed_stores"] = cleanup_verified_stores(data, audit, retain_root=retain_root)
        checkpoint("stores_removed")
        unresolved = [p.relative_to(data).as_posix() for p in _files(data) if p.name.endswith(".tar.zst")]
        if unresolved:
            raise RestoreError(f"Unrecognized .tar.zst wrappers remain: {unresolved[:10]}; use --extra-archive")
        if _chunk_roots(data):
            raise RestoreError("Unrecognized chunk stores remain; plain output not published")
        result["retained_tar_files"] = [p.relative_to(data).as_posix() for p in _files(data) if p.name.endswith(".tar")]
        _reject_links(stage)
        result["elapsed_seconds_this_attempt"] = round(time.monotonic() - started, 3)
        report = _finalize_plain(stage, audit, product, output, state, result)
        stage = None
        return report
    except BaseException as exc:
        if stage is not None and stage.exists() and audit is not None:
            _save_failure(stage, audit, state, result, exc)
        if discard_on_failure and stage is not None and stage.exists():
            # Only the exact stage acquired/validated by this invocation is removed.
            try:
                shutil.rmtree(stage)
            except OSError as cleanup_error:
                raise RestoreError(f"Restore failed: {exc}. Could not remove managed stage {stage}: {cleanup_error}") from exc
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            raise RestoreError(f"{exc}\nSource unchanged. Failed staging tree removed (--discard-on-failure).") from exc
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        raise RestoreError(f"{exc}\nSource left unchanged. Partial staging tree: {stage}\n"
                           "Resume this exact tree with --resume-staging; do not use it as --product-root.") from exc
    finally:
        lock.unlink(missing_ok=True)
