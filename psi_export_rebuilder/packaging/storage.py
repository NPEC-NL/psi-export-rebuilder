"""Dataset size provenance and conservative, volume-local space preflight.

All sizes are logical file lengths, not allocated blocks. Estimates are advisory:
filesystem quotas, concurrent writers and TIFF re-encoding can change requirements.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import sys
import uuid
import zipfile
from pathlib import Path
from typing import Any

SIZE_SCHEMA = 'psi-dataset-size/1'
SIZE_MARKER = re.compile(r'<!--\s*psi-original-dataset-size-bytes:\s*(\d+)\s*-->')
SIZE_SCOPE = ('Selected data/ export before cleanup, table conversion, chunking, deduplication '
              'and archive compression; excludes product metadata and ExtraForReconstruct. '
              'This is a planning reference, not an exact restored TIFF-container size.')


def tree_bytes(root: Path) -> int:
    if root.is_file():
        return root.stat().st_size
    if not root.is_dir():
        return 0
    return sum(p.stat().st_size for directory, _, files in os.walk(root, followlinks=False)
               for name in files if (p := Path(directory) / name).is_file() and not p.is_symlink())


def human_bytes(value: int) -> str:
    number = float(value)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'):
        if number < 1024 or unit == 'PiB':
            return f'{number:,.2f} {unit}' if unit != 'B' else f'{int(number):,} B'
        number /= 1024
    raise AssertionError('unreachable')


def record_original_size(product: Path, data: Path) -> Path | None:
    """Record once, before destructive storage steps. Do not invent old sizes.

    A restart with existing cleanup/compression evidence must not relabel the
    reduced physical size as the original. Existing records are never replaced.
    """
    target = product / 'reports/dataset_size.json'
    if target.exists():
        return target
    if any((data / name).exists() for name in ('_cleanup_report.json', '_compression_report.json')):
        return None
    if (product / 'reports/dedup/dedup_map.tsv').exists():
        return None
    if any(p.name == '_chunkstores' or p.name.endswith('_chunkstore') or p.name.endswith('.tar.zst')
           for p in data.rglob('*')):
        return None
    if (product / 'transform/jxl/png_to_jxl_datarepo_report.json').exists():
        return None
    size = tree_bytes(data)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({'schema': SIZE_SCHEMA, 'original_dataset_size_bytes': size,
                                 'scope': SIZE_SCOPE}, indent=2) + '\n', encoding='utf-8')
    return target


def original_size_readme(product: Path) -> str:
    path = product / 'reports/dataset_size.json'
    if not path.is_file():
        return ('- **Original dataset size:** not recorded before optimization. '
                'Restoration estimates use a conservative expansion range.\n')
    obj = json.loads(path.read_text(encoding='utf-8-sig'))
    value = obj.get('original_dataset_size_bytes')
    if obj.get('schema') != SIZE_SCHEMA or type(value) is not int or value < 0:
        raise ValueError(f'Invalid dataset size record: {path}')
    return (f'- **Original dataset size:** {human_bytes(value)} ({value:,} bytes), before storage optimization.\n'
            f'<!-- psi-original-dataset-size-bytes: {value} -->\n'
            f'- **Size reference scope:** {obj.get("scope", SIZE_SCOPE)}\n')


def read_product_text(product: Path, relative: str, *, limit: int = 2 * 1024 * 1024) -> str | None:
    """Read small context files loose, in a C provenance tree, or component ZIPs.

    No ZIP extraction is performed here. Both component-prefixed and bare member
    layouts are accepted. Conflicting copies are rejected, not silently chosen.
    """
    relative_path = Path(relative)
    values: list[str] = []
    for base in (product, product / 'source_package'):
        path = base / relative_path
        if path.is_file():
            if path.stat().st_size > limit:
                raise ValueError(f'Context file is too large for preflight: {path}')
            values.append(path.read_text(encoding='utf-8-sig'))
        if len(relative_path.parts) > 1:
            component, *parts = relative_path.parts
            archive = base / (component + '.zip')
            if archive.is_file():
                with zipfile.ZipFile(archive) as handle:
                    names = [relative_path.as_posix(), '/'.join(parts)]
                    for name in names:
                        try:
                            member = handle.getinfo(name)
                        except KeyError:
                            continue
                        if member.file_size > limit:
                            raise ValueError(f'Context ZIP member is too large for preflight: {name}')
                        values.append(handle.read(member).decode('utf-8-sig'))
    if not values:
        return None
    if len(set(values)) != 1:
        # C's own README is intentionally different from its source README.
        if relative == 'README.md':
            return values[0]
        raise ValueError(f'Conflicting context copies of {relative}')
    return values[0]


def read_original_size(product: Path) -> tuple[int | None, str]:
    """Prefer the human-facing README; support the companion JSON in reports.zip."""
    for relative in ('README.md', 'README_DATASET.md'):
        text = read_product_text(product, relative)
        if text:
            values = {int(n) for n in SIZE_MARKER.findall(text)}
            if len(values) > 1:
                raise ValueError(f'Conflicting original-size markers in {relative}')
            if values:
                return values.pop(), relative
            match = re.search(r'Original dataset size[^\n]*?\(([\d,]+) bytes\)', text, re.I)
            if match:
                return int(match.group(1).replace(',', '')), relative
    text = read_product_text(product, 'reports/dataset_size.json')
    if text:
        obj = json.loads(text)
        value = obj.get('original_dataset_size_bytes')
        if obj.get('schema') != SIZE_SCHEMA or type(value) is not int or value < 0:
            raise ValueError('Invalid reports/dataset_size.json original-size record')
        return value, 'reports/dataset_size.json (loose or bundled)'
    return None, 'No original-size record'


def preparation_required(plan: dict[str, Any]) -> bool:
    if plan['input_layout']['already_plain']:
        return False
    return bool(plan.get('visible_jxl_replacements') or plan['input_layout']['bundles'] or plan['visible_wrappers'] or
                plan['visible_chunkstores'] or plan['dedup_targets'] or
                plan['dedup_requested_in_available_reports'] or
                plan['dedup_check_deferred_until_unzip'])


def existing_parent(path: Path) -> Path:
    parent = path.expanduser().resolve()
    while not parent.exists():
        parent = parent.parent
    if not parent.is_dir():
        parent = parent.parent
    return parent


def normal_stage(output: Path) -> Path:
    """Create with ordinary parent-inherited access, not mkdtemp's mode 0700.

    This is not an ACL repair operation and does not broaden parent permissions.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(10):
        path = output.parent / f'.{output.name}.{uuid.uuid4().hex[:12]}.partial'
        try:
            path.mkdir(mode=0o777)
            return path
        except FileExistsError:
            continue
    raise FileExistsError('Could not allocate a unique staging directory')


def estimate_space(product: Path, output: Path, *, task: str = 'restore',
                   keep_intermediates: bool = False, keep_prepared: bool = False,
                   stage: Path | None = None, backup_fanout: int = 1,
                   backup_bytes: int | None = None) -> dict[str, Any]:
    """Return a conservative peak *additional* byte estimate on the output volume.

    The source already occupies disk and is not charged twice. Hidden TAR/chunk
    expansion and re-encoded TIFF lengths cannot be predicted exactly.
    """
    from .restore_plain import inspect_product
    product, output = product.resolve(), output.resolve()
    plan = inspect_product(product)
    spec = plan['input_layout']
    stored = tree_bytes(product)
    data_size = tree_bytes(Path(spec['data_root']))
    expanded_transport = 0
    for bundle in spec['bundles']:
        with zipfile.ZipFile(product / bundle['archive']) as handle:
            amount = sum(item.file_size for item in handle.infolist() if not item.is_dir())
        expanded_transport += amount
        if bundle['component'] == 'data':
            data_size = max(data_size, amount)
    context = max(0, stored - tree_bytes(Path(spec['data_root'])))
    # ZIP file lengths are already counted in stored; do not add them as retained
    # context, because transport archives stream from source and are not copied.
    context = max(0, context - sum((product / b['archive']).stat().st_size for b in spec['bundles']))
    needs_restore = preparation_required(plan)
    reference, evidence = read_original_size(product)
    if not needs_restore:
        low = data_size
        high = math.ceil(data_size * 1.10)
        basis = 'Measured visible plain data; no archive/chunk/dedup expansion detected'
    elif reference is not None:
        low = reference
        high = max(math.ceil(reference * 1.25), data_size, expanded_transport)
        basis = f'Original dataset size from {evidence}; 25% size uncertainty allowance'
    else:
        low = max(stored * 3, data_size, expanded_transport)
        high = max(stored * 6, data_size, expanded_transport)
        basis = 'Fallback estimate: 3-6 times the stored product size (not a guaranteed upper bound)'
    representation = max(data_size, expanded_transport) if needs_restore else 0
    # While expanding, verified data and a compressed representation may coexist.
    peak = high + representation + context
    if keep_intermediates:
        peak += representation
    if task == 'backup':
        if backup_bytes is not None and not needs_restore and not keep_prepared:
            low = backup_bytes
            high = math.ceil(backup_bytes * 1.10)
            peak = high
        else:
            fanout = max(1, backup_fanout)
            peak += max(0, fanout - 1) * high
            if keep_prepared:
                peak += high
    headroom = max(64 * 1024 * 1024, math.ceil(peak * 0.15))
    # Reused staged bytes are already allocated. Limit credit to the lower plain
    # estimate so stale compressed representations cannot erase the warning.
    reuse = min(tree_bytes(stage), low) if stage and stage.is_dir() else 0
    required = max(0, peak - reuse) + headroom
    volume = existing_parent(output.parent)
    usage = shutil.disk_usage(volume)
    return {'schema': 'psi-space-plan/1', 'task': task, 'source': str(product),
            'destination': str(output), 'volume_probe': str(volume),
            'stored_product_bytes': stored, 'original_dataset_size_bytes': reference,
            'original_size_evidence': evidence, 'estimate_basis': basis,
            'plain_size_low_bytes': low, 'plain_size_high_bytes': high,
            'estimated_peak_new_bytes': required, 'headroom_bytes': headroom,
            'staged_reuse_credit_bytes': reuse, 'available_bytes': usage.free,
            'risk': required > usage.free, 'preparation_required': needs_restore,
            'keep_intermediates': keep_intermediates, 'keep_prepared': keep_prepared,
            'limitations': 'Estimates, not reservations: quotas, concurrent writes, compression ratios, '
                          'TIFF container sizes and large individual temporary files can exceed them.'}


def confirm_space(plan: dict[str, Any], *, allow_low_space: bool = False,
                  interactive: bool = False, verbose: int = 1) -> None:
    if verbose or plan['risk']:
        print(f"Storage estimate: {plan['estimate_basis']}", flush=True)
        if plan['original_dataset_size_bytes'] is not None:
            print('Recorded original size: ' + human_bytes(plan['original_dataset_size_bytes']), flush=True)
        print('Expected data size: ' + human_bytes(plan['plain_size_low_bytes']) + ' - ' +
              human_bytes(plan['plain_size_high_bytes']), flush=True)
        print('Estimated peak additional space (including headroom): ' +
              human_bytes(plan['estimated_peak_new_bytes']), flush=True)
        print(f"Available at {plan['volume_probe']}: {human_bytes(plan['available_bytes'])}", flush=True)
    if plan['risk']:
        print('WARNING: available disk space may be insufficient. The source stays unchanged, '
              'but a partial output can fill this volume.', file=sys.stderr, flush=True)
        if allow_low_space:
            return
        if interactive and input('Proceed despite the disk-space warning? [y/N]: ').strip().lower() in {'y', 'yes'}:
            return
        raise ValueError('Insufficient estimated free space. Choose a larger volume, remove unneeded copies, '
                         'or explicitly pass --allow-low-space to accept the risk.')
    elif interactive:
        if input('Continue with this storage plan? [Y/n]: ').strip().lower() in {'n', 'no'}:
            raise ValueError('Cancelled before dataset writes')
