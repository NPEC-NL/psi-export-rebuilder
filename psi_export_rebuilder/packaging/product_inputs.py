"""Physical-layout detection shared by Script C and Script B preparation.

This identifies observable layouts, not biological completeness. A raw export
without recovery mappings is not sufficient to recreate vendor-internal IDs.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator


def input_layout(product: Path) -> dict[str, Any]:
    from .restore_plain import RestoreError
    from .product_bundles import inspect_bundles
    if not product.is_dir():
        raise RestoreError(f'Dataset root is not a directory: {product}')
    if (product / '.restore-audit').exists() or (product / 'RESTORE_FAILED.json').exists():
        raise RestoreError('This is an unfinished staging tree; use --resume-staging, not --product-root')
    bundles = inspect_bundles(product)
    data = product / 'data'
    completion = product / 'reports/restore/restore.json'
    if completion.is_file():
        try:
            report = json.loads(completion.read_text(encoding='utf-8-sig'))
        except ValueError as exc:
            raise RestoreError(f'Invalid restoration completion report: {completion}') from exc
        if report.get('schema') in {'psi-plain-restore/1','psi-plain-restore/2'}:
            if report.get('status') != 'completed' or not data.is_dir():
                raise RestoreError('An incomplete restored product is not a fresh restoration source')
            if bundles:
                raise RestoreError('Mixed completed Script C output and component ZIPs is ambiguous')
            compatible = report.get('context_layout') == 'product'
            if not compatible and not (product / 'source_package').is_dir():
                raise RestoreError('Completed plain product is missing source_package provenance')
            return {'kind': 'regeneration-ready' if compatible else 'plain-restored',
                    'data_root': str(data), 'bundles': [], 'already_plain': True}
    if (product / 'source_package').exists():
        raise RestoreError('source_package exists without a recognized Script C completion report')
    if data.is_dir() or any(b['component'] == 'data' for b in bundles):
        return {'kind': 'zip-bundled' if bundles else 'product-directory',
                'data_root': str(data), 'bundles': bundles, 'already_plain': False}
    sensors = [p for p in product.iterdir() if p.is_dir()
               and re.fullmatch(r'(ROOT|FC|VNIR|RGB|SWIR)\d*', p.name, re.IGNORECASE)
               and any((p / name).exists() for name in ('Measurement','Analysis','Measurement.tar','Measurement.tar.zst','_chunkstores'))]
    if sensors:
        return {'kind': 'raw-export', 'data_root': str(product), 'bundles': [], 'already_plain': False}
    raise RestoreError('Supply a product containing data/ or data.zip, a completed Script C product, '
                       'or a raw sensor export (ROOT*/FC*/VNIR* with Measurement/Analysis)')


def copy_roots(product: Path, spec: dict[str, Any]) -> Iterator[tuple[Path, Path]]:
    """Source trees and paths under staging. No symlinks or hardlinks are made."""
    if spec['kind'] == 'raw-export':
        yield product, Path('data')
    elif spec['kind'] == 'plain-restored':
        from .restore_plain import RestoreError, RESERVED
        forbidden = RESERVED | {'data', 'previous_restore'}
        if any(p.name in forbidden for p in (product / 'source_package').iterdir()):
            raise RestoreError('Original context contains a reserved normalization target')
        yield product / 'data', Path('data')
        # Lift historical context for B's existing relative-path conventions.
        yield product / 'source_package', Path('.')
        yield product / 'reports/restore', Path('previous_restore')
    else:
        yield product, Path('.')
