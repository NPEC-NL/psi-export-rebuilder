"""Reverse D's recorded PNG-to-JXL replacements with the existing decoder.

Only explicit successful replacement events are interpreted. Native/unknown JXL
files are not guessed to be missing PNGs. Pixel evidence is required because
re-encoding a PNG need not reproduce its original container bytes.
"""
from __future__ import annotations
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from .restore_plain import RestoreError, _relative, _sha256


def restore_recorded_pngs(product: Path, *, repair: bool = False,
                          retain_root: Path | None = None) -> dict[str, Any]:
    events = product / 'transform/jxl/png_to_jxl_datarepo_events.jsonl'
    if not events.is_file():
        summary = product / 'transform/jxl/png_to_jxl_datarepo_report.json'
        if summary.is_file() and json.loads(summary.read_text(encoding='utf-8-sig')).get('removed_original_png'):
            raise RestoreError('Recorded PNG-to-JXL replacements require the missing event log')
        return {'detected': False, 'restored': 0, 'verified': 0}
    from psi_export_rebuilder.transforms.png_to_jxl import JxlToolchain, decode, pillow_pixel_sha256
    records: dict[str, dict[str, Any]] = {}
    with events.open(encoding='utf-8-sig') as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not row.get('ok') or not row.get('remove_png_after_conversion'):
                continue
            png = _relative(row['input_png'])
            jxl = _relative(row['output_jxl'])
            expected = row.get('input_png_pixel_sha256')
            encoded = row.get('output_jxl_sha256')
            if png.suffix.lower() != '.png' or jxl.suffix.lower() != '.jxl':
                raise RestoreError(f'Invalid PNG/JXL event paths at {events}:{number}')
            if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
                raise RestoreError(f'JXL replacement has no valid original pixel hash: {png}')
            if not isinstance(encoded, str) or not re.fullmatch('[0-9a-f]{64}', encoded):
                raise RestoreError(f'JXL replacement has no encoded-file digest: {jxl}')
            key = png.as_posix()
            if key in records and records[key] != row:
                raise RestoreError(f'Conflicting PNG replacement records: {key}')
            records[key] = row
    restored = verified = 0
    for row in records.values():
        png_rel, jxl_rel = _relative(row['input_png']), _relative(row['output_jxl'])
        png, jxl = product / 'data' / png_rel, product / 'data' / jxl_rel
        if png.exists() and not png.is_file():
            raise RestoreError(f'PNG target is not a file: {png}')
        matches = False
        if png.is_file():
            try:
                matches = pillow_pixel_sha256(png) == row['input_png_pixel_sha256']
            except Exception:
                if not repair:
                    raise
        if not matches:
            if png.exists() and not repair:
                raise RestoreError(f'Existing PNG pixel hash differs from replacement event: {png}')
            if not jxl.is_file() or _sha256(jxl) != row['output_jxl_sha256']:
                raise RestoreError(f'JXL replacement is missing or changed: {jxl}')
            png.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='.restore-file-', dir=png.parent) as directory:
                candidate = Path(directory) / 'image.png'
                decode(JxlToolchain(cjxl=Path('cjxl'), djxl=Path('djxl')), jxl, candidate)
                if pillow_pixel_sha256(candidate) != row['input_png_pixel_sha256']:
                    raise RestoreError(f'Decoded PNG pixel hash mismatch: {png}')
                os.replace(candidate, png)
            restored += 1
        verified += 1
        if jxl.exists():
            if _sha256(jxl) != row['output_jxl_sha256']:
                raise RestoreError(f'Changed JXL representation not removed: {jxl}')
            if retain_root is None:
                jxl.unlink()
            else:
                saved = retain_root / 'jxl' / jxl_rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                if saved.exists():
                    if _sha256(saved) != _sha256(jxl):
                        raise RestoreError(f'Conflicting retained JXL: {saved}')
                    jxl.unlink()
                else:
                    jxl.rename(saved)
    return {'detected': bool(records), 'restored': restored, 'verified': verified,
            'events_sha256': _sha256(events), 'verification': 'Original PNG pixel hash using the existing Pillow helper; not container-byte identity'}
