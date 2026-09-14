"""Safe, streaming extraction of top-level repository transport ZIPs.

No native ZIPs inside data/ are expanded. Both `data/...` and content-only
`ROOT1/...` member layouts are accepted, but ambiguous mixed layouts are not.
Only the Python standard library is required; ZIP64 is supported.
"""
from __future__ import annotations

import os
import re
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any


def _error(message: str):
    from .restore_plain import RestoreError
    return RestoreError(message)


def _safe_path(name: str) -> Path:
    from .restore_plain import _relative
    path = _relative(name)
    for part in path.parts:
        # Reject names Windows normalizes or interprets as devices/streams.
        if (part.endswith((' ', '.')) or any(ord(c) < 32 for c in part)
                or any(c in part for c in '<>"|?*')
                or re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part)):
            raise _error(f'Unsafe Windows-compatible ZIP member: {name!r}')
    return path


def _members(archive: zipfile.ZipFile, component: str):
    entries = []
    rooted = []
    for member in archive.infolist():
        if member.filename in ('', '.', './') and member.is_dir():
            continue
        if member.orig_filename != member.filename:
            raise _error(f"ZIP filename was truncated or normalized by the ZIP reader: {member.orig_filename!r}")
        rel = _safe_path(member.filename)
        mode = member.external_attr >> 16
        kind = stat.S_IFMT(mode)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise _error(f'ZIP links/special files are not accepted: {member.filename!r}')
        if bool(mode & stat.S_IFDIR) and not member.is_dir():
            raise _error(f'ZIP directory attribute disagrees with filename: {member.filename!r}')
        if member.flag_bits & 1:
            raise _error(f'Encrypted ZIP is not supported: {member.filename!r}')
        entries.append((member, rel))
        rooted.append(rel.parts[0].casefold() == component.casefold())
    if any(rooted) and not all(rooted):
        raise _error(f'Ambiguous ZIP layout for {component}.zip: mixed prefixed and content-only paths')
    strip = bool(rooted) and all(rooted)
    seen: dict[str, tuple[str, bool]] = {}
    mapped = []
    for member, rel in entries:
        if strip:
            rel = Path(*rel.parts[1:])
            if rel == Path('.'):
                if not member.is_dir():
                    raise _error('ZIP component root must be a directory')
                continue
        target = Path(component) / rel
        key = target.as_posix().casefold()
        if key in seen:
            # Duplicate members are not silently last-wins, including casing.
            raise _error(f'Duplicate/case-colliding ZIP member: {member.filename!r}')
        seen[key] = (target.as_posix(), member.is_dir())
        mapped.append((member, target))
    # Detect file-vs-directory and case-only collisions in implied parents.
    nodes: dict[str, tuple[str, bool]] = {}
    for member, target in mapped:
        chain = [(p, True) for p in reversed(target.parents) if p != Path('.')]
        chain.append((target, member.is_dir()))
        for path, is_dir in chain:
            label, key = path.as_posix(), path.as_posix().casefold()
            previous = nodes.get(key)
            if previous is not None and previous != (label, is_dir):
                raise _error(f'Conflicting ZIP paths: {previous[0]!r} and {label!r}')
            nodes[key] = (label, is_dir)
    return mapped, 'component-prefixed' if strip else 'contents-only'


def inspect_bundles(product: Path) -> list[dict[str, Any]]:
    """Read central directories, not whole payloads. Fail before making a copy."""
    from .restore_plain import RESERVED
    candidates = sorted(p for p in product.iterdir() if p.is_file() and p.suffix.lower() == '.zip')
    # Do not mistake raw sensor archives for separate deposited components.
    if not (product / 'data').is_dir() and not any(p.stem.casefold() == 'data' for p in candidates):
        return []
    records = []
    components = set()
    for path in candidates:
        component = path.stem
        _safe_path(component)
        if len(Path(component).parts) != 1 or component.casefold() in {n.casefold() for n in RESERVED}:
            raise _error(f'Reserved/unsupported ZIP component: {path.name}')
        if component.casefold() in components:
            raise _error(f'Case-colliding top-level ZIP components: {component}')
        components.add(component.casefold())
        if component.casefold() in {'data','reports','metadata'} and component != component.lower():
            raise _error(f'Use canonical lowercase component name: {path.name}')
        try:
            with zipfile.ZipFile(path) as archive:
                entries, layout = _members(archive, component)
                records.append({'archive': path.name, 'component': component, 'layout': layout,
                                'files': sum(not m.is_dir() for m, _ in entries),
                                'uncompressed_bytes': sum(m.file_size for m, _ in entries if not m.is_dir())})
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
            raise _error(f'Cannot read transport ZIP {path}: {exc}') from exc
    return records


def extract_bundle(source: Path, stage: Path) -> dict[str, Any]:
    """Extract directly from the read-only source ZIP, with atomic file writes.

    Reading each member to EOF validates its CRC. An existing file must match
    SHA-256, not just CRC/length. A failed or interrupted extraction is retryable.
    Archive permissions/ownership are not imported into the output.
    """
    from .restore_plain import _inside, _sha256
    count = reused = total = 0
    case_cache: dict[Path, dict[str, str]] = {}
    try:
        with zipfile.ZipFile(source) as archive:
            entries, layout = _members(archive, source.stem)
            (stage / source.stem).mkdir(parents=True, exist_ok=True)
            for member, rel in entries:
                target = stage / rel
                if not _inside(stage.resolve(), target.resolve()):
                    raise _error(f'ZIP member escapes staging: {member.filename!r}')
                # Protect mixed loose/ZIP trees from platform-dependent casing.
                parent = stage
                for part in rel.parts:
                    if parent not in case_cache:
                        names: dict[str, str] = {}
                        if parent.is_dir():
                            for child in parent.iterdir():
                                key = child.name.casefold()
                                if key in names and names[key] != child.name:
                                    raise _error(f'Case-colliding loose directory: {parent}')
                                names[key] = child.name
                        case_cache[parent] = names
                    previous = case_cache[parent].get(part.casefold())
                    if previous is not None and previous != part:
                        raise _error(f'Case-colliding loose/ZIP path: {rel}')
                    case_cache[parent][part.casefold()] = part
                    parent = parent / part
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, name = tempfile.mkstemp(prefix='.restore-file-', dir=target.parent)
                temp = Path(name)
                try:
                    with os.fdopen(fd, 'wb') as out:
                        with archive.open(member) as incoming:
                            while True:
                                block = incoming.read(1024 * 1024)
                                if not block:
                                    break
                                out.write(block)
                        out.flush(); os.fsync(out.fileno())
                    if temp.stat().st_size != member.file_size:
                        raise _error(f'Truncated ZIP member: {member.filename!r}')
                    if target.exists():
                        if not target.is_file() or _sha256(target) != _sha256(temp):
                            raise _error(f'Conflicting loose/ZIP file: {rel}')
                        reused += 1
                    else:
                        os.replace(temp, target)
                    count += 1; total += member.file_size
                finally:
                    temp.unlink(missing_ok=True)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise _error(f'Failed to unpack transport ZIP {source}: {exc}') from exc
    return {'archive': source.name, 'files': count, 'reused_files': reused,
            'bytes': total, 'layout': layout, 'source_zip_removed': False}
