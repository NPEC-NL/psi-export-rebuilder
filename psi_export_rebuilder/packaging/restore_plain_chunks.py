"""Explicit Script A chunk adapters, validation, and per-file resume checkpoints.

ROOT v3: index.jsonl maps rel_path to pixel_hash; o/<hash>/manifest.json is
object metadata, never a second file index. The upstream TIFF writer and
canonical GDAL pixel hasher are reused. Binary records are decoded using the
upstream reversible filters. No native-file extension whitelist is applied.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterator

# Imported lazily by restore_plain, after these definitions exist there.
from .restore_plain import (
    Backends, RestoreError, _chunk_roots, _files, _inside, _relative,
    _reject_links, _sha256, _write_json,
)


def _json(path: Path) -> dict[str, Any]:
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise RestoreError(f"Cannot read chunk metadata {path}: {exc}") from exc
    if not isinstance(obj, dict):
        raise RestoreError(f"Expected an object in {path}")
    return obj


def _integer(value: Any, label: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise RestoreError(f"Invalid {label}: {value!r}")
    return value


def _hex(value: Any, label: str, lengths: tuple[int, ...] = (32, 64)) -> str:
    if not isinstance(value, str) or len(value) not in lengths or not re.fullmatch(r"[0-9a-fA-F]+", value):
        raise RestoreError(f"Invalid {label}: {value!r}")
    return value.lower()


def normalize_legacy_layout(data: Path) -> list[dict[str, str]]:
    """Undo only the previous wrapper's known extra Measurement/ component.

    Work is restricted to the staging tree. Rename files/directories; do not
    copy the dataset. Merge only byte-identical conflicts, never choose a side.
    """
    changes = []
    for sensor in sorted(data.iterdir()):
        if not sensor.is_dir():
            continue
        old = sensor / "Measurement" / "_chunkstores"
        new = sensor / "_chunkstores"
        if not old.is_dir():
            continue
        if not new.exists():
            old.rename(new)
        else:
            for directory, dirs, names in os.walk(old):
                base = Path(directory)
                for name in dirs:
                    (new / (base / name).relative_to(old)).mkdir(parents=True, exist_ok=True)
                for name in names:
                    src = base / name
                    dst = new / src.relative_to(old)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if dst.exists():
                        if not dst.is_file() or _sha256(src) != _sha256(dst):
                            raise RestoreError(f"Conflicting legacy chunk-store relocation: {dst}")
                        src.unlink()
                    else:
                        src.rename(dst)
            shutil.rmtree(old)
        changes.append({"from": old.relative_to(data).as_posix(), "to": new.relative_to(data).as_posix()})
    return changes


def _store_target(store: Path, data: Path) -> Path:
    """Use explicit package layout, never a producer's absolute source path."""
    if store.name == "Measurement_chunkstore" and store.parent.name == "_chunkstores":
        target = store.parent.parent / "Measurement"
    elif store.name in {"ParameterImages_chunkstore", "ParametersImages_chunkstore"}:
        name = store.name.removesuffix("_chunkstore")
        report = store / "report.json"
        if report.exists():
            src = _json(report).get("source_root")
            if src:
                source_name = str(src).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                if source_name not in {"ParameterImages", "ParametersImages"}:
                    raise RestoreError(f"Unexpected FC source_root basename in {report}: {source_name!r}")
                name = source_name
        target = store.parent / name
    else:
        raise RestoreError(f"Unsupported chunk-store placement: {store.relative_to(data)}")
    if not _inside(data.resolve(), target.resolve()):
        raise RestoreError(f"Chunk target escapes data/: {target}")
    return target


def _root_manifest(row: dict[str, Any], manifest: dict[str, Any], where: Path) -> None:
    required = {"version", "pixel_hash_algo", "pixel_hash", "meta", "chunk_rows", "chunk_count",
                "chunk_compressor", "compressor_level", "prefilter", "storage_endian", "vendor_tiff"}
    if required - manifest.keys():
        raise RestoreError(f"Incomplete ROOT object manifest {where}: missing {sorted(required - manifest.keys())}")
    if manifest["version"] != 3:
        raise RestoreError(f"Unsupported ROOT object manifest version in {where}: {manifest['version']}")
    algo = str(manifest["pixel_hash_algo"]).lower()
    # These are the algorithms supported by the canonical upstream pixel hasher.
    if algo not in {"sha256", "md5"}:
        raise RestoreError(f"Canonical upstream pixel hasher does not support {algo!r}: {where}")
    expected = _hex(manifest["pixel_hash"], "pixel_hash", (64,) if algo == "sha256" else (32,))
    if row.get("hash_algo", "").lower() != algo or _hex(row.get("pixel_hash"), "index pixel_hash") != expected:
        raise RestoreError(f"ROOT index/object pixel hash disagreement: {where}")
    meta = manifest["meta"]
    if not isinstance(meta, dict):
        raise RestoreError(f"Invalid ROOT meta in {where}")
    for key in ("width", "height", "bands"):
        value = _integer(meta.get(key), key, 1)
        if row.get(key) != value:
            raise RestoreError(f"ROOT index/object {key} disagreement: {where}")
    dtypes = {1: "uint8", 2: "uint16", 3: "int16", 4: "uint32", 5: "int32", 6: "float32", 7: "float64"}
    if dtypes.get(meta.get("gdal_dtype")) != meta.get("dtype_str") or row.get("dtype") != meta.get("dtype_str"):
        raise RestoreError(f"ROOT index/object dtype disagreement or unsupported dtype: {where}")
    rows = _integer(manifest["chunk_rows"], "chunk_rows", 1)
    count = _integer(manifest["chunk_count"], "chunk_count", 1)
    if count != (meta["height"] + rows - 1) // rows:
        raise RestoreError(f"ROOT chunk_count does not cover the image: {where}")
    if manifest["storage_endian"] != "<":
        raise RestoreError(f"Unsupported ROOT storage_endian: {where}")
    if manifest["chunk_compressor"] not in {"zlib", "zstd", "zstandard"}:
        raise RestoreError(f"Unsupported ROOT compressor: {where}")
    if manifest["prefilter"] not in {"none", "shuffle", "delta", "delta+shuffle", "shuffle+delta"}:
        raise RestoreError(f"Unsupported ROOT prefilter: {where}")


def build_plan(data: Path) -> dict[str, Any]:
    roots = _chunk_roots(data)
    stores: list[Path] = []
    for root in roots:
        if root.name == "_chunkstores":
            for entry in sorted(root.iterdir()):
                if not entry.is_dir():
                    raise RestoreError(f"Unexpected file in chunk-store container: {entry}")
                stores.append(entry)
        else:
            stores.append(root)
    entries: dict[str, dict[str, Any]] = {}
    store_names = []
    index_hashes = {}
    for store in stores:
        index = store / "index.jsonl"
        if not index.is_file():
            if any(_files(store)):
                raise RestoreError(f"Chunk store has no index.jsonl mapping original filenames: {store}")
            store_names.append(store.relative_to(data).as_posix())
            continue
        base = _store_target(store, data)
        store_rel = store.relative_to(data).as_posix()
        store_names.append(store_rel)
        index_hashes[store_rel] = _sha256(index)
        rows = []
        with index.open(encoding="utf-8-sig") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError as exc:
                    raise RestoreError(f"Malformed index row {index}:{number}") from exc
                if not isinstance(row, dict):
                    raise RestoreError(f"Expected an object at {index}:{number}")
                rows.append(row)
        if not rows:
            # Empty stores with no payload can be removed; orphan payload is not
            # a substitute for a filename index.
            if any(p.name not in {"index.jsonl", "report.json"} for p in _files(store)):
                raise RestoreError(f"Chunk index has no source records but payload remains: {store}")
            continue
        manifest_lookup: dict[str, tuple[Path, dict[str, Any]]] | None = None
        store_kind = None
        for row in rows:
            if "rel_path" in row and "pixel_hash" in row:
                kind = "root"
                rel = _relative(row["rel_path"])
                if rel.suffix.lower() not in {".tif", ".tiff"}:
                    raise RestoreError(f"ROOT index target is not a TIFF: {rel}")
                ph = _hex(row["pixel_hash"], "index pixel_hash")
                # Object manifests are looked up by their own declared content
                # hash. They are not interpreted as logical file records.
                if manifest_lookup is None:
                    manifest_lookup = {}
                    for path in sorted(store.rglob("manifest.json")):
                        if "t" in path.relative_to(store).parts[:-1]:
                            continue  # builder's abandoned temporary objects
                        obj = _json(path)
                        key = _hex(obj.get("pixel_hash"), "object pixel_hash")
                        if key in manifest_lookup:
                            raise RestoreError(f"Ambiguous ROOT object manifests for hash {key}: {store}")
                        manifest_lookup[key] = (path, obj)
                if ph not in manifest_lookup:
                    raise RestoreError(f"Missing ROOT object manifest for {ph} in {store}")
                path, obj = manifest_lookup[ph]
                _root_manifest(row, obj, path)
                item = {"kind": kind, "store": store_rel, "row": row, "manifest": obj,
                        "object_dir": path.parent.relative_to(data).as_posix(),
                        "expected": ph, "algorithm": obj["pixel_hash_algo"].lower()}
            elif "relative_path" in row and "chunks" in row:
                kind = "binary"
                rel = _relative(row["relative_path"])
                _integer(row.get("size_bytes"), "binary size_bytes")
                _integer(row.get("itemsize"), "binary itemsize", 1)
                _integer(row.get("chunk_size"), "binary chunk_size", 1)
                if row.get("compressor") not in {"zlib", "zstd", "zstandard"}:
                    raise RestoreError(f"Unsupported binary compressor: {index}")
                if row.get("prefilter") not in {"none", "shuffle", "delta", "delta+shuffle", "shuffle+delta"}:
                    raise RestoreError(f"Unsupported binary prefilter: {index}")
                if not isinstance(row["chunks"], list):
                    raise RestoreError(f"Invalid binary chunks list: {index}")
                total = 0
                for chunk in row["chunks"]:
                    if not isinstance(chunk, dict):
                        raise RestoreError(f"Invalid binary chunk: {index}")
                    _hex(chunk.get("object"), "binary object key")
                    total += _integer(chunk.get("raw_nbytes"), "raw_nbytes", 1)
                    _integer(chunk.get("comp_nbytes"), "comp_nbytes", 1)
                if total != row["size_bytes"]:
                    raise RestoreError(f"Binary chunk lengths do not sum to file size: {index}")
                item = {"kind": kind, "store": store_rel, "row": row}
            else:
                raise RestoreError(f"Unsupported chunk INDEX row in {index}: {sorted(row)}")
            if store_kind is not None and store_kind != kind:
                raise RestoreError(f"Mixed ROOT/binary index schemas in {index}")
            store_kind = kind
            target = base / rel
            logical = target.relative_to(data).as_posix()
            if any(part == "_chunkstores" or part.endswith("_chunkstore") for part in target.relative_to(data).parts):
                raise RestoreError(f"Index target points inside a chunk store: {logical}")
            item["target"] = logical
            # The TIFF producer appends on reruns; identical repeated records
            # are harmless. Conflicting mappings must never be silently chosen.
            previous = entries.get(logical)
            if previous:
                old = dict(previous["row"]); old.pop("created_utc", None)
                new = dict(row); new.pop("created_utc", None)
                if previous["kind"] != kind or old != new or previous["store"] != store_rel:
                    raise RestoreError(f"Conflicting chunk index records for {logical}")
            else:
                entries[logical] = item
    # Guard Windows even when testing on a case-sensitive filesystem.
    folded: dict[str, str] = {}
    for target in entries:
        prior = folded.setdefault(target.casefold(), target)
        if prior != target:
            raise RestoreError(f"Case-colliding chunk targets: {prior!r} and {target!r}")
    return {"schema": "psi-plain-chunk-plan/2", "stores": store_names,
            "store_index_sha256": index_hashes,
            "containers": [p.relative_to(data).as_posix() for p in roots if p.name == "_chunkstores"],
            "entries": list(entries.values())}


def _pixel_digest(path: Path, algo: str, hooks: Backends) -> str:
    if hooks.pixel_hash is not None:
        return hooks.pixel_hash(path, algo=algo, block_rows=256)
    try:
        from psi_export_rebuilder.indexing.hash import hash_image_pixels_gdal
    except ImportError as exc:
        raise RestoreError("Cannot import the repository's canonical pixel hasher; install in the existing checkout") from exc
    return hash_image_pixels_gdal(path, algo=algo, block_rows=256)


def _write_root(path: Path, obj_dir: Path, hooks: Backends) -> None:
    if hooks.root_writer is not None:
        hooks.root_writer(path, obj_dir)
        return
    try:
        from psi_export_rebuilder.transforms.tif_chunk import _load_manifest, _write_vendor_tif
    except ImportError as exc:
        raise RestoreError("Cannot import upstream ROOT writer; this patch requires transforms/tif_chunk.py") from exc
    _write_vendor_tif(out_path=path, obj_dir=obj_dir, manifest=_load_manifest(obj_dir),
                      overwrite=False, tif_predictor=1)


def _verify_object_key(comp: bytes, key: str) -> str:
    """Prove an object-name digest by equality, not by assuming its algorithm.

    The upstream binary report omits hash_algo. Script A defaults to SHA-256.
    The low-level writer can use MD5 or BLAKE3, so those are accepted only when
    computing that digest actually reproduces the object key.
    """
    if len(key) == 32 and hashlib.md5(comp).hexdigest() == key:
        return "md5"
    if len(key) == 64 and hashlib.sha256(comp).hexdigest() == key:
        return "sha256"
    if len(key) == 64:
        try:
            import blake3
        except ImportError:
            pass
        else:
            if blake3.blake3(comp).hexdigest() == key:
                return "blake3"
    raise RestoreError(f"Binary object hash mismatch or unavailable hash algorithm: {key}. "
                       "For BLAKE3-built products, the blake3 package is required.")


def _binary_blocks(data: Path, item: dict[str, Any], algorithms: set[str]) -> Iterator[bytes]:
    try:
        from psi_export_rebuilder.transforms.tif_chunk import _make_compressor, _invert_prefilter
    except ImportError as exc:
        raise RestoreError("Cannot import upstream reversible chunk filters") from exc
    row = item["row"]
    _, _, decompress = _make_compressor(row["compressor"], 1)
    objects = data / _relative(item["store"]) / "objects"
    for number, chunk in enumerate(row["chunks"]):
        obj = objects / chunk["object"]
        comp = obj.read_bytes()
        if len(comp) != chunk["comp_nbytes"]:
            raise RestoreError(f"Compressed chunk length mismatch: {obj}")
        algorithms.add(_verify_object_key(comp, chunk["object"].lower()))
        decoded = _invert_prefilter(decompress(comp), row["prefilter"], row["itemsize"])
        # Do not silently truncate excess bytes as the low-level helper does.
        if len(decoded) != chunk["raw_nbytes"]:
            raise RestoreError(f"Decoded chunk length mismatch for {item['target']} chunk {number}")
        yield decoded


def _load_verified(path: Path) -> dict[str, dict[str, Any]]:
    records = {}
    if not path.exists():
        return records
    with path.open("rb+") as handle:
        while True:
            start = handle.tell()
            line = handle.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                # A killed process may leave only the LAST line incomplete.
                handle.seek(start); handle.truncate()
                break
            try:
                row = json.loads(line)
                records[row["target"]] = row
            except (ValueError, KeyError, TypeError) as exc:
                raise RestoreError(f"Corrupt verification checkpoint: {path}") from exc
    return records


def _append_verified(path: Path, row: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def restore_and_verify(data: Path, audit: Path, hooks: Backends, *, repair: bool, verbose: int) -> dict[str, Any]:
    plan_path = audit / "chunks_plan.json"
    if plan_path.exists():
        plan = _json(plan_path)
        if plan.get("schema") != "psi-plain-chunk-plan/2":
            raise RestoreError("Unsupported stored chunk-plan schema")
    else:
        plan = build_plan(data)
        _write_json(plan_path, plan)
    for store, digest in plan.get("store_index_sha256", {}).items():
        index = data / _relative(store) / "index.jsonl"
        if index.exists() and _sha256(index) != digest:
            raise RestoreError(f"Chunk index changed since the restoration plan: {index}")
    journal = audit / "chunks_verified.jsonl"
    verified = _load_verified(journal)
    counts = {"root_pixel_hash_verified": 0, "binary_sha256_verified": 0,
              "reused_files": 0, "created_files": 0, "repaired_files": 0}
    for number, item in enumerate(plan["entries"], 1):
        target = data / _relative(item["target"])
        if not _inside(data.resolve(), target.resolve()):
            raise RestoreError(f"Checkpoint target escapes data/: {target}")
        if target.exists() and not target.is_file():
            raise RestoreError(f"Expected a regular output file: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists()
        prior = verified.get(item["target"])
        actual = None
        action = "reused"
        object_algorithms: set[str] = set()
        if item["kind"] == "root":
            expected = item["expected"]
            if existed:
                try:
                    actual = _pixel_digest(target, item["algorithm"], hooks)
                except RestoreError:
                    raise
                except Exception:
                    if not repair:
                        raise
            if actual != expected:
                if existed and not repair:
                    raise RestoreError(f"Existing ROOT TIFF pixel hash mismatch: {item['target']}; "
                                       "resume or --repair-existing can rebuild it from the intact store")
                obj_dir = data / _relative(item["object_dir"])
                # A partially cleaned store is usable only for already verified
                # outputs. Never regenerate from absent or changed evidence.
                obj_manifest = _json(obj_dir / "manifest.json")
                if obj_manifest != item["manifest"]:
                    raise RestoreError(f"ROOT manifest changed after the restore plan: {obj_dir}")
                with tempfile.TemporaryDirectory(prefix=".restore-root-", dir=target.parent) as tmp:
                    candidate = Path(tmp) / "image.tif"
                    _write_root(candidate, obj_dir, hooks)
                    actual = _pixel_digest(candidate, item["algorithm"], hooks)
                    if actual != expected:
                        raise RestoreError(f"Restored ROOT pixel hash mismatch for {item['target']}: "
                                           f"expected {expected}, got {actual}; chunk store retained")
                    os.replace(candidate, target)
                action = "repaired" if existed else "created"
            counts["root_pixel_hash_verified"] += 1
            record = {"target": item["target"], "kind": "root", "algorithm": item["algorithm"],
                      "expected": expected, "observed": actual,
                      "basis": "upstream-canonical-decoded-pixels-shape-bands-dtype", "action": action}
        else:
            expected = None
            if prior and prior.get("kind") == "binary" and prior.get("row_sha256") == _row_digest(item):
                expected = prior.get("expected")
                object_algorithms.update(prior.get("object_hash_algorithms", []))
                if existed and target.stat().st_size == item["row"]["size_bytes"]:
                    actual = _sha256(target)
            if not expected or actual != expected:
                # Decode once into a candidate while hashing. Existing valid
                # files are kept (not replaced). This costs reads, not a second
                # dataset copy; later resumes can use the verified digest.
                with tempfile.TemporaryDirectory(prefix=".restore-binary-", dir=target.parent) as tmp:
                    candidate = Path(tmp) / "file"
                    h = hashlib.sha256(); count = 0
                    with candidate.open("wb") as handle:
                        for raw in _binary_blocks(data, item, object_algorithms):
                            handle.write(raw); h.update(raw); count += len(raw)
                        handle.flush(); os.fsync(handle.fileno())
                    if count != item["row"]["size_bytes"]:
                        raise RestoreError(f"Restored binary size mismatch: {item['target']}")
                    decoded_sha = h.hexdigest()
                    if expected is not None and decoded_sha != expected:
                        raise RestoreError(f"Binary store changed since its verified checkpoint: {item['target']}")
                    expected = decoded_sha
                    actual = _sha256(target) if existed else None
                    if actual != expected:
                        if existed and not repair:
                            raise RestoreError(f"Existing binary file differs from decoded chunks: {item['target']}")
                        if _sha256(candidate) != expected:
                            raise RestoreError(f"Binary candidate read-back failed: {item['target']}")
                        os.replace(candidate, target)
                        actual = expected
                        action = "repaired" if existed else "created"
            counts["binary_sha256_verified"] += 1
            record = {"target": item["target"], "kind": "binary", "algorithm": "sha256",
                      "expected": expected, "observed": actual, "row_sha256": _row_digest(item),
                      "basis": "exact-decoded-chunk-bytes", "object_hash_algorithms": sorted(object_algorithms),
                      "action": action}
        counts[{"reused": "reused_files", "created": "created_files", "repaired": "repaired_files"}[action]] += 1
        _append_verified(journal, record)
        verified[item["target"]] = record
        if verbose and (number == 1 or number % 100 == 0 or number == len(plan["entries"])):
            print(f"Verified chunk outputs {number}/{len(plan['entries'])}: {item['target']} ({action})", flush=True)
    return {"detected": bool(plan["stores"]), "index_records": len(plan["entries"]),
            "native_files_present": len(plan["entries"]), **counts,
            "plan": "reports/restore/chunks_plan.json", "verification": "reports/restore/chunks_verified.jsonl",
            "verification_scope": "ROOT canonical pixel hashes; binary exact decoded bytes and object digests. "
                                  "Not original ROOT TIFF container-byte identity or biological validation."}


def _row_digest(item: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(item["row"], sort_keys=True).encode()).hexdigest()


def cleanup_verified_stores(data: Path, audit: Path, *, retain_root: Path | None = None) -> list[str]:
    plan = _json(audit / "chunks_plan.json")
    verified = _load_verified(audit / "chunks_verified.jsonl")
    if any(item["target"] not in verified for item in plan["entries"]):
        raise RestoreError("Cannot remove chunk stores before all planned outputs have verification records")
    removed = []
    for value in plan["stores"]:
        store = data / _relative(value)
        if store.exists():
            if retain_root is None:
                shutil.rmtree(store)
            else:
                saved = retain_root / "chunkstores" / _relative(value)
                saved.parent.mkdir(parents=True, exist_ok=True)
                if saved.exists():
                    raise RestoreError(f"Conflicting retained chunk store: {saved}")
                store.rename(saved)
        removed.append(value)
    for value in plan["containers"]:
        container = data / _relative(value)
        if container.exists():
            # rmdir, not rmtree: unexpected material is preserved and reported.
            try:
                container.rmdir()
            except OSError as exc:
                raise RestoreError(f"Unexpected material remains in {container}; not removed") from exc
    return removed
