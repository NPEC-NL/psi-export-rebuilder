"""Shared storage-aware Script B workflow; restoration is delegated to Script C.

Only this workflow's own staging subtree is disposable. Original products and
user-supplied prepared/plain products are always treated as read-only sources.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
from collections import Counter
from pathlib import Path
from typing import Any

from .regen import _load_mapping_entries, _parse_convert_report_requested_files
from .regen_tree import regen_backup_from_tree
from psi_export_rebuilder.packaging.restore_plain import (
    Backends, RestoreError, _inside, _relative, _sha256, _source_signature, _write_json,
    _reject_links, inspect_product, find_resumable_stages, restore_plain_dataset,
)
from psi_export_rebuilder.packaging.storage import (
    confirm_space, estimate_space, existing_parent, normal_stage, preparation_required,
    read_product_text, tree_bytes,
)

SCHEMA = 'psi-backup-workflow/1'


def read_backup_resume(stage: Path) -> dict[str, Any]:
    stage = stage.expanduser().resolve()
    state = json.loads((stage / 'regeneration_state.json').read_text(encoding='utf-8'))
    if state.get('schema') != SCHEMA or (state.get('status') == 'completed' and not stage.name.endswith('.partial')):
        raise RestoreError('Not an unfinished managed backup staging tree')
    return state


def _trusted_inputs(source: Path, convert: Path, mapping: Path) -> tuple[int, int, int | None]:
    if not convert.is_file() or not mapping.is_file():
        raise RestoreError('Trusted convertReport.xml and mapping.json must be readable files')
    saved = read_product_text(source, 'mapping/mapping.json', limit=128 * 1024 * 1024)
    if saved is not None:
        # Compare parsed JSON to allow BOM/newline transport changes only. The
        # exact trusted-file SHA-256 is separately bound into the recovery plan.
        if json.loads(saved) != json.loads(mapping.read_text(encoding='utf-8-sig')):
            raise RestoreError('Trusted mapping.json differs from the dataset mapping; regeneration refused')
    entries = _load_mapping_entries(mapping)
    _, requested = _parse_convert_report_requested_files(convert)
    if len(set(requested)) != len(requested):
        raise RestoreError('convertReport.xml contains duplicate local filenames')
    for name in requested:
        if len(_relative(name).parts) != 1:
            raise RestoreError(f'Invalid backup filename: {name}')
    for value in entries.values():
        _relative(value)
    counts = Counter(entries[name] for name in requested if name in entries)
    return len(requested), max(counts.values(), default=1), None


def _copy_audit(prepared: Path, stage: Path) -> None:
    source = prepared / 'reports/restore'
    destination = stage / 'reports/input_restore'
    if source.is_dir() and not destination.exists():
        shutil.copytree(source, destination)


def regenerate_product(
    product_root: Path, convert_report_xml: Path, trusted_mapping_json: Path, output_root: Path,
    *, keep_prepared: bool = False, prepared_output: Path | None = None,
    resume_staging: Path | None = None, discard_on_failure: bool = False,
    allow_low_space: bool = False, interactive: bool = False, verbose: int = 1,
    backends: Backends | None = None,
) -> Path:
    source, output = product_root.expanduser().resolve(), output_root.expanduser().resolve()
    convert, mapping = convert_report_xml.expanduser().resolve(), trusted_mapping_json.expanduser().resolve()
    if _inside(source, output) or _inside(output, source):
        raise RestoreError('Source product and backup output must be disjoint')
    if output.exists():
        raise RestoreError(f'Output already exists and will not be overwritten: {output}')
    # Trusted recovery files must not be inside the output under construction.
    if _inside(output, mapping) or _inside(output, convert):
        raise RestoreError('Trusted recovery material must be outside the new output')
    plan = inspect_product(source)
    _, fanout, _ = _trusted_inputs(source, convert, mapping)
    saved_plain = (prepared_output.expanduser().resolve() if prepared_output else
                   output.with_name(output.name + '_plain')) if keep_prepared else None
    if saved_plain is not None:
        if any(_inside(a, b) or _inside(b, a) for a, b in ((source, saved_plain), (output, saved_plain))):
            raise RestoreError('Retained plain output must be disjoint from source and backup')
        if existing_parent(saved_plain).stat().st_dev != existing_parent(output.parent).stat().st_dev:
            raise RestoreError('Retained plain output must be on the backup output volume (publication uses rename)')
    elif prepared_output is not None:
        raise RestoreError('--prepared-output requires --keep-prepared')
    signature = _source_signature(source)
    identity = {'source': str(source), 'destination': str(output), 'source_signature': signature,
                'convert_report': str(convert), 'mapping': str(mapping),
                'convert_report_sha256': _sha256(convert), 'mapping_sha256': _sha256(mapping),
                'keep_prepared': keep_prepared, 'prepared_output': str(saved_plain) if saved_plain else None}
    stage = resume_staging.expanduser().resolve() if resume_staging else None
    state: dict[str, Any] = {}
    if stage:
        state = read_backup_resume(stage)
        if stage.parent != output.parent or not stage.name.startswith('.' + output.name + '.') or not stage.name.endswith('.partial'):
            raise RestoreError('Resume path is not a matching sibling backup stage')
        if state.get('identity') != identity:
            raise RestoreError('Resume inputs/settings differ from the checkpoint, or source/recovery files changed')
        _reject_links(stage)
    if saved_plain and saved_plain.exists() and not (state.get('plain_published') and str(saved_plain) == state.get('plain_published')):
        raise RestoreError(f'Retained plain output already exists: {saved_plain}')
    owned = preparation_required(plan) or keep_prepared
    measured_backup = None
    if not owned:
        entries = _load_mapping_entries(mapping)
        _, requested = _parse_convert_report_requested_files(convert)
        root = Path(plan['input_layout']['data_root'])
        paths = [root / _relative(entries[name]) for name in requested if name in entries]
        if len(paths) == len(requested) and all(p.is_file() for p in paths):
            measured_backup = sum(p.stat().st_size for p in paths)
    space = estimate_space(source, output, task='backup', keep_prepared=keep_prepared,
                           stage=stage, backup_fanout=fanout, backup_bytes=measured_backup)
    confirm_space(space, allow_low_space=allow_low_space, interactive=interactive, verbose=verbose)
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.parent / f'.{output.name}.backup.lock'
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RestoreError(f'Backup lock exists: {lock}; do not remove while another run is active') from exc
    with os.fdopen(fd, 'w') as handle:
        handle.write(f'pid={os.getpid()}\nhost={socket.gethostname()}\n')
    try:
        if stage is None:
            stage = normal_stage(output)
            state = {'schema': SCHEMA, 'identity': identity, 'owned_preparation': owned,
                     'status': 'running', 'input_layout': plan['input_layout']['kind']}
        state['space_plan'] = space
        state['status'] = 'running'
        _write_json(stage / 'regeneration_state.json', state)
        if verbose:
            print(f'B) Working output: {stage}', flush=True)
        prepared = stage / '_prepared'
        if not state.get('materialized'):
            recovery_dir = stage / 'reports'
            recovery_dir.mkdir(exist_ok=True)
            if not (recovery_dir / 'trusted_mapping.json').exists():
                shutil.copy2(mapping, recovery_dir / 'trusted_mapping.json')
            if owned:
                if not prepared.exists():
                    candidates = find_resumable_stages(source, prepared)
                    if len(candidates) > 1:
                        raise RestoreError('Ambiguous nested preparation stages; preserve them for inspection')
                    if verbose:
                        print('B) Restoring once through the shared C engine; no second whole-tree copy.', flush=True)
                    restore_plain_dataset(source, prepared, context_layout='product', verbose=verbose,
                                          resume_staging=candidates[0] if candidates else None,
                                          space_check=False, backends=backends)
                _copy_audit(prepared, stage)
                data_root = prepared / 'data'
                context = prepared
            else:
                data_root = Path(plan['input_layout']['data_root'])
                context = source / 'source_package' if plan['input_layout']['kind'] == 'plain-restored' else source
                if verbose:
                    print('B) Reading the existing plain data directly; no preparation copy.', flush=True)
            extra = context / 'ExtraForReconstruct/BackupedFiles'
            mode = 'move' if owned and not keep_prepared else 'copy'
            # Consumable data are always internal to this privately owned stage.
            regen_backup_from_tree(convert_report_xml=convert, source_tree_root=data_root,
                                   mapping_json=mapping, out_backup_root=stage, link_mode=mode,
                                   consume_source=owned, strict=True,
                                   extra_backup_root=extra if extra.is_dir() else None)
            state['materialized'] = True
            state['materialization_mode'] = mode
            _write_json(stage / 'regeneration_state.json', state)
        if _source_signature(source) != signature:
            raise RestoreError('Source product changed during regeneration; publication refused')
        if _sha256(convert) != identity['convert_report_sha256'] or _sha256(mapping) != identity['mapping_sha256']:
            raise RestoreError('Trusted recovery inputs changed during regeneration; publication refused')
        if keep_prepared:
            if not state.get('plain_published'):
                if saved_plain.exists():
                    raise RestoreError(f'Retained output appeared during regeneration: {saved_plain}')
                saved_plain.parent.mkdir(parents=True, exist_ok=True)
                prepared.rename(saved_plain)
                state['plain_published'] = str(saved_plain)
                _write_json(stage / 'regeneration_state.json', state)
        elif prepared.exists():
            # Only this run's owned directory is deleted. Source/product inputs
            # named *_for_regeneration are not automatically deleted.
            shutil.rmtree(prepared)
        report_path = stage / 'regen_report.json'
        report = json.loads(report_path.read_text(encoding='utf-8'))
        report.update(out_backup=str(output), source_product=str(source), source_modified=False,
                      input_layout=plan['input_layout']['kind'], keep_prepared=keep_prepared,
                      retained_plain_product=str(saved_plain) if saved_plain else None,
                      temporary_preparation_removed=owned and not keep_prepared, space_plan=space)
        _write_json(report_path, report)
        qc_path = stage / 'qc_convert_report_consistency.json'
        qc = json.loads(qc_path.read_text(encoding='utf-8'))
        qc['convert_report']['path'] = str(output / 'convertReport.xml')
        qc['backupedfiles']['path'] = str(output / 'BackupedFiles')
        _write_json(qc_path, qc)
        size = tree_bytes(stage / 'BackupedFiles')
        (stage / 'README.md').write_text(
            '# Regenerated internal backup\n\n'
            '## Dataset at a glance\n\n'
            f'- BackupedFiles size: {size:,} bytes.\n'
            f'- Requested files: {report["requested_file_count"]:,}.\n'
            f'- Source product: `{source}` (unchanged).\n\n'
            '`convertReport.xml` and the trusted mapping define the local backup names. '
            '`regeneration_plan.json` records the materialized file sizes and SHA-256 digests. '
            '`qc_convert_report_consistency.json` reports file-count consistency.\n\n'
            'ROOT restoration verifies decoded pixels, not original TIFF-container identity. '
            'No biological validity or vendor-application round-trip is asserted by these checks.\n\n'
            + (f'A separate plain product was explicitly retained at `{saved_plain}`.\n\n' if saved_plain else
               'No temporary plain working product is retained after success.\n\n')
            + 'On some Windows systems, inherited permissions may require administrator approval '
              'on first access. No ACL reset or ownership change is performed.\n', encoding='utf-8')
        state['status'] = 'completed'
        _write_json(stage / 'regeneration_state.json', state)
        if output.exists():
            raise RestoreError('Backup output appeared during the run; not overwritten')
        stage.rename(output)
        stage = None
        return output / 'regen_report.json'
    except BaseException as exc:
        if stage is not None and stage.exists():
            state['status'] = 'failed'
            state['last_error'] = f'{type(exc).__name__}: {exc}'
            try:
                _write_json(stage / 'regeneration_state.json', state)
            except OSError:
                pass
            if discard_on_failure:
                try:
                    shutil.rmtree(stage)
                except OSError as cleanup:
                    raise RestoreError(f'{exc}\nCould not remove failed owned stage {stage}: {cleanup}') from exc
                suffix = 'Failed working output removed (--discard-on-failure).'
            else:
                suffix = f'Resume using --resume-staging "{stage}". Source left unchanged.'
        else:
            suffix = 'Source left unchanged.'
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        raise RestoreError(f'{exc}\n{suffix}') from exc
    finally:
        lock.unlink(missing_ok=True)
