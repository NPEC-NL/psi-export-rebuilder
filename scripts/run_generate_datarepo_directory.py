#!/usr/bin/env python3
"""Guided generator for repository-browsable HADES data directories.

This script is the "data repository" counterpart to run_generate_output_product.py.
It preserves the experiment file tree for repositories whose access model expects
per-file browsing or API fetching.  It intentionally does not deduplicate, chunk,
or folder-compress the public data tree. Optional PNG-to-JXL conversion is treated
as a transform-layer choice and is reported under transform/jxl/; it is not part of
the native HADES source-export adapter.
"""
from __future__ import annotations

import hashlib
import json
import random
import shutil
import sys
import textwrap
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import run_generate_output_product as a  # reuse shared guided-workflow helpers

from psi_export_rebuilder.indexing.index_manifest import build_hades_manifest
from psi_export_rebuilder.metadata.canonical_registry import RegistryCompatibilityError
from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source, load_reviewed_trayprofiles, warn_for_trayprofiles_source
from psi_export_rebuilder.metadata.review import load_filled_dataset_metadata, validate_filled_dataset_metadata
from psi_export_rebuilder.packaging.bundle import build_metadata_bundle, build_metadata_review_bundle
from psi_export_rebuilder.reporting.run_report import RunReportBuilder, describe_path, load_run_report, merge_run_reports, write_run_report
from psi_export_rebuilder.selection.subset import copy_hades_subset, load_selected_trays, populate_extra_for_reconstruct, write_selection_manifest
from psi_export_rebuilder.transforms.profile_correction import write_profile_corrected_tables
from psi_export_rebuilder.transforms.png_to_jxl import JxlToolchain, decode, encode_lossless, pillow_pixel_sha256
from psi_export_rebuilder.transforms.xlsx_to_csv import convert_tables_tree

REPORT_BASENAME = 'run_generate_datarepo_directory'
a.REPORT_BASENAME = REPORT_BASENAME


def ask_text(prompt: str, default: str = '') -> str:
    suffix = f' [{default}]' if default else ''
    raw = input(f'{prompt}{suffix}: ')
    value = a._normalize_input_path(raw) or default
    return value


def _report_path(out_root: Path) -> Path:
    return out_root / 'reports' / f'{REPORT_BASENAME}.json'


def _iter_selected_pngs(data_root: Path, scope: str, custom_roots: list[str]) -> list[Path]:
    if scope == 'all_png':
        return sorted(p for p in data_root.rglob('*.png') if p.is_file())
    if scope == 'root_measurement_png':
        out: list[Path] = []
        for sensor in ('ROOT1', 'ROOT2'):
            root = data_root / sensor / 'Measurement'
            if root.exists():
                out.extend(p for p in root.rglob('*.png') if p.is_file())
        return sorted(out)
    if scope == 'custom_roots':
        out: list[Path] = []
        for rel in custom_roots:
            rel = rel.strip().strip('/').replace('\\', '/')
            if not rel:
                continue
            root = (data_root / rel).resolve()
            try:
                root.relative_to(data_root.resolve())
            except Exception:
                raise SystemExit(f'Custom PNG root is outside data/: {rel}')
            if root.is_file() and root.suffix.lower() == '.png':
                out.append(root)
            elif root.exists():
                out.extend(p for p in root.rglob('*.png') if p.is_file())
        return sorted(set(out))
    raise SystemExit(f'Unknown PNG->JXL scope: {scope}')


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _convert_png_to_jxl_in_place(
    *,
    data_root: Path,
    out_root: Path,
    tool: JxlToolchain,
    scope: str,
    custom_roots: list[str],
    validate_all: bool,
    validate_sample: int,
    seed: int,
    remove_png: bool,
) -> Path:
    data_root = data_root.resolve()
    pngs = _iter_selected_pngs(data_root, scope, custom_roots)
    report_dir = out_root / 'transform' / 'jxl'
    report_dir.mkdir(parents=True, exist_ok=True)
    log_jsonl = report_dir / 'png_to_jxl_datarepo_events.jsonl'
    report_json = report_dir / 'png_to_jxl_datarepo_report.json'
    tmp_restore = report_dir / '_tmp_restore'

    rng = random.Random(seed)
    indices = list(range(len(pngs)))
    if validate_all:
        sample_idx = set(indices)
    elif validate_sample > 0:
        sample_idx = set(rng.sample(indices, min(validate_sample, len(indices))))
    else:
        sample_idx = set()
    if sample_idx:
        tmp_restore.mkdir(parents=True, exist_ok=True)

    before_png_bytes = sum(p.stat().st_size for p in pngs if p.exists())
    converted = 0
    removed = 0
    validated = 0
    failures: list[str] = []

    with log_jsonl.open('w', encoding='utf-8') as log_f:
        for i, png in enumerate(pngs):
            rel = png.relative_to(data_root)
            jxl = png.with_suffix('.jxl')
            rec: dict[str, object] = {
                'input_png': str(rel).replace('\\', '/'),
                'output_jxl': str(jxl.relative_to(data_root)).replace('\\', '/'),
                'remove_png_after_conversion': remove_png,
            }
            try:
                rec['input_png_size_bytes'] = png.stat().st_size
                rec['input_png_sha256'] = _file_sha256(png)
                try:
                    rec['input_png_pixel_sha256'] = pillow_pixel_sha256(png)
                except Exception as e:
                    rec['input_png_pixel_sha256_error'] = str(e)

                if jxl.exists():
                    raise RuntimeError(f'Output JXL already exists: {jxl}')
                encode_lossless(tool, png, jxl)
                converted += 1
                rec['output_jxl_size_bytes'] = jxl.stat().st_size
                rec['output_jxl_sha256'] = _file_sha256(jxl)

                if i in sample_idx:
                    tmp_png = (tmp_restore / rel).with_suffix('.png')
                    tmp_png.parent.mkdir(parents=True, exist_ok=True)
                    decode(tool, jxl, tmp_png)
                    restored_hash = pillow_pixel_sha256(tmp_png)
                    rec['restored_pixel_sha256'] = restored_hash
                    if rec.get('input_png_pixel_sha256'):
                        ok = restored_hash == rec.get('input_png_pixel_sha256')
                        rec['pixel_hash_match'] = ok
                        if not ok:
                            raise RuntimeError('JXL validation failed: restored pixel hash does not match original PNG')
                    validated += 1

                if remove_png:
                    png.unlink()
                    removed += 1
                rec['ok'] = True
            except Exception as e:
                rec['ok'] = False
                rec['error'] = str(e)
                failures.append(str(rel).replace('\\', '/'))
            log_f.write(json.dumps(rec, ensure_ascii=False) + '\n')

    if tmp_restore.exists():
        shutil.rmtree(tmp_restore)
    after_jxl_bytes = sum(p.with_suffix('.jxl').stat().st_size for p in pngs if p.with_suffix('.jxl').exists())
    report = {
        'profile': 'repository_browsable',
        'scope': scope,
        'custom_roots': custom_roots,
        'png_count_selected': len(pngs),
        'converted': converted,
        'removed_original_png': removed,
        'validated': validated,
        'validate_all': validate_all,
        'validate_sample': validate_sample,
        'seed': seed,
        'input_png_total_bytes_before': before_png_bytes,
        'output_jxl_total_bytes': after_jxl_bytes,
        'estimated_saved_bytes_if_png_removed': before_png_bytes - after_jxl_bytes if remove_png else 0,
        'failures': failures,
        'events_jsonl': str(log_jsonl),
    }
    report_json.write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report_json


def _ask_jxl_settings() -> dict[str, object]:
    convert_png = a.ask_yes_no('Apply optional lossless PNG->JXL conversion in data/', False)
    settings: dict[str, object] = {'png_jxl_enable': convert_png}
    if not convert_png:
        return settings
    scope = a.ask_choice('PNG->JXL selection scope', ['root_measurement_png', 'all_png', 'custom_roots'], 'root_measurement_png')
    custom_roots: list[str] = []
    if scope == 'custom_roots':
        raw = ask_text('Comma-separated paths under data/ to scan for PNG files')
        custom_roots = [x.strip() for x in raw.split(',') if x.strip()]
        if not custom_roots:
            raise SystemExit('Custom PNG->JXL scope was selected but no paths were supplied.')
    remove_png = a.ask_yes_no('Remove original PNG after successful JXL conversion', True)
    validate_all = a.ask_yes_no('Validate every converted JXL by decoding and comparing pixel hashes', False)
    validate_sample = 0 if validate_all else a.ask_int('Validate this many converted PNG/JXL pairs', 25)
    cjxl = ask_text('cjxl executable', 'cjxl')
    djxl = ask_text('djxl executable', 'djxl')
    settings.update({
        'png_jxl_scope': scope,
        'png_jxl_custom_roots': custom_roots,
        'png_jxl_remove_png': remove_png,
        'png_jxl_validate_all': validate_all,
        'png_jxl_validate_sample': validate_sample,
        'png_jxl_seed': 123,
        'png_jxl_cjxl': cjxl,
        'png_jxl_djxl': djxl,
    })
    return settings


def _write_next_steps_datarepo(out_root: Path) -> Path:
    review_dir = out_root / 'metadata_review'
    txt = textwrap.dedent(f'''\
    Stage 1 has completed the repository-browsable data-directory build.

    Review files are under:
      {review_dir}

    Please review first:
      - {review_dir / 'trayprofiles_review.csv'}

    Then fill/update:
      - {review_dir / 'dataset_metadata_template.json'}
      - {review_dir / 'external_metadata_template.csv'}  (optional but recommended)

    This datarepo profile preserves the file-level data tree under data/ and intentionally skips deduplication, chunk stores, and final folder-level tar.zst bundling.
    If PNG->JXL conversion was enabled, review the report under transform/jxl/ before final deposition.

    To continue, re-run scripts/run_generate_datarepo_directory.py and choose second-run mode.
    Stage 2 refreshes the manifest/index over the deposited file-level tree, profile-corrected tables, metadata bundle, dataset README, and optional RO-Crate wrapper.
    ''')
    path = out_root / 'NEXT_STEPS.txt'
    path.write_text(txt, encoding='utf-8')
    return path


def _finish_with_optional_merge(report: RunReportBuilder, out_root: Path, *, status: str, mode: str) -> dict[str, Path]:
    previous = None
    previous_path = _report_path(out_root)
    if mode in {'second', 'repair'} and previous_path.exists():
        previous = load_run_report(previous_path)
    paths = report.finish(status=status)
    if previous is not None:
        current = load_run_report(paths['json'])
        merged = merge_run_reports(previous, current, mode=('stage2' if mode == 'second' else 'repair'))
        paths = write_run_report(merged, out_root / 'reports' / REPORT_BASENAME)
    return paths


def _run_stage1() -> int:
    print('PSI Export Rebuilder - repository-browsable data directory run (stage 1)')
    print('This profile preserves individual files for repositories with browsable/API-facing content pages.')
    print('It does not perform deduplication, chunk-store transforms, or final tar.zst bundling.')
    user_export = a.ask_path('User export directory')
    backup_export = a.ask_path('Internal backup directory')
    out_root = a.ask_path('Output datarepo directory root', str((Path.cwd() / 'hades_datarepo_directory').resolve()))
    is_full_batch = a.ask_yes_no('Is this the full experiment/export to be released', True)
    selected_trays: list[str] = []
    make_full_backup = False
    selection_file = None
    if not is_full_batch:
        selection_file = a.ask_path('Tray selection file (txt/csv/tsv/json listing selected tray IDs)')
        selected_trays = load_selected_trays(selection_file)
        if not selected_trays:
            raise SystemExit('Tray selection file did not contain any tray IDs.')
        print('Subset note: ExtraForReconstruct can make a subset more reconstructable, but it adds data that may not belong in a browsable public data repository.')
        print('Use it only when the selected subset must retain a facility-side reanalysis route.')
        make_full_backup = a.ask_yes_no('Include ExtraForReconstruct using internal backup for this subset release', False)

    jxl_settings = _ask_jxl_settings()
    verbose = a.ask_int('Verbose level (0=quiet, 1=normal, 2=chatty)', 1)

    out_root.mkdir(parents=True, exist_ok=True)
    settings = {
        'mode': 'first',
        'release_profile': 'repository_browsable',
        'is_full_batch': is_full_batch,
        'selected_trays': selected_trays,
        'selection_file': str(selection_file) if selection_file else '',
        'make_full_backup': make_full_backup,
        'dedup_enable': False,
        'tif_chunk': False,
        'fc_fimg_chunk': False,
        'vnir_bil_chunk': False,
        'final_folder_compression': False,
        'verbose': verbose,
        'default_registry_url': a.DEFAULT_REGISTRY_URL,
        'default_registry_ref': a.DEFAULT_REGISTRY_REF,
        'default_rebuilder_repo_url': a.DEFAULT_REBUILDER_REPO,
        'default_faketotron_repo_url': a.DEFAULT_FAKETOTRON_REPO,
        **jxl_settings,
    }
    report = RunReportBuilder(
        REPORT_BASENAME,
        out_root / 'reports',
        inputs={'user_export': str(user_export), 'backup_export': str(backup_export), 'out_root': str(out_root)},
        settings=settings,
    )
    report.add_note('Repository-browsable profile selected: no deduplication, no chunk stores, and no final tar.zst folder bundling will be applied to data/.')

    data_root = out_root / 'data'
    if is_full_batch:
        if not data_root.exists():
            with report.step('copy_user_export', before=describe_path(user_export)) as details:
                a.ensure_copy(user_export, data_root)
                details['data_root'] = describe_path(data_root)
        else:
            report.add_note('Existing data/ tree was reused.')
    else:
        selection_report = out_root / '_selection_report.json'
        if not data_root.exists():
            with report.step('copy_selected_subset', selected_trays=selected_trays) as details:
                res = copy_hades_subset(source_root=user_export, out_root=out_root, selected_trays=selected_trays, selection_report_path=selection_report)
                details['selection_report'] = describe_path(selection_report)
                details['result_keys'] = sorted(res.keys())
                details['data_root'] = describe_path(data_root)
        else:
            report.add_note('Existing selected data/ tree was reused.')
        if not selection_report.exists():
            write_selection_manifest(source_root=user_export, selected_tree_root=data_root, selected_trays=selected_trays, out_json=selection_report)

    from psi_export_rebuilder.packaging.storage import record_original_size
    record_original_size(out_root, data_root)

    if is_full_batch or make_full_backup:
        if not (out_root / 'mapping' / 'mapping.json').exists():
            with report.step('build_mapping', mapping_dir=str(out_root / 'mapping')) as details:
                res = a.build_mapping(user_export_root=user_export, backup_root=backup_export, out_dir=out_root / 'mapping')
                details['mapping_dir'] = describe_path(out_root / 'mapping')
                details['result_keys'] = sorted(res.keys())
        else:
            report.add_note('Existing mapping outputs were reused.')
    else:
        report.add_note('Subset release without ExtraForReconstruct: backup mapping was intentionally skipped.')

    if (not is_full_batch) and make_full_backup:
        extra_report = out_root / 'ExtraForReconstruct' / '_extra_for_reconstruct_report.json'
        if not extra_report.exists():
            with report.step('populate_extra_for_reconstruct') as details:
                p = populate_extra_for_reconstruct(original_backup_root=backup_export, mapping_json=out_root / 'mapping' / 'mapping.json', selected_tree_root=data_root, out_root=out_root)
                details['extra_for_reconstruct_report'] = describe_path(p)
        else:
            report.add_note('Existing ExtraForReconstruct outputs were reused.')

    if bool(jxl_settings.get('png_jxl_enable')):
        jxl_report = out_root / 'transform' / 'jxl' / 'png_to_jxl_datarepo_report.json'
        if not jxl_report.exists():
            with report.step('png_to_jxl_in_place', before=describe_path(data_root)) as details:
                p = _convert_png_to_jxl_in_place(
                    data_root=data_root,
                    out_root=out_root,
                    tool=JxlToolchain(cjxl=Path(str(jxl_settings.get('png_jxl_cjxl', 'cjxl'))), djxl=Path(str(jxl_settings.get('png_jxl_djxl', 'djxl')))),
                    scope=str(jxl_settings.get('png_jxl_scope', 'root_measurement_png')),
                    custom_roots=list(jxl_settings.get('png_jxl_custom_roots', []) or []),
                    validate_all=bool(jxl_settings.get('png_jxl_validate_all', False)),
                    validate_sample=int(jxl_settings.get('png_jxl_validate_sample', 0) or 0),
                    seed=int(jxl_settings.get('png_jxl_seed', 123) or 123),
                    remove_png=bool(jxl_settings.get('png_jxl_remove_png', True)),
                )
                details['png_to_jxl_report'] = describe_path(p)
                details['after'] = describe_path(data_root)
        else:
            report.add_note('Existing PNG->JXL conversion report was reused.')

    review_template = out_root / 'metadata_review' / 'dataset_metadata_template.json'
    tray_review_csv = out_root / 'metadata_review' / 'trayprofiles_review.csv'
    if not review_template.exists() or not tray_review_csv.exists():
        with report.step('metadata_review_stage1') as details:
            res = build_metadata_review_bundle(user_export_root=data_root, out_dir=out_root / 'metadata_review')
            details['metadata_review_dir'] = describe_path(out_root / 'metadata_review')
            details['result_keys'] = sorted(res.keys())
            details['trayprofiles_diagnostics'] = res.get('trayprofiles_diagnostics', {})
            helper = a._write_metadata_helper_ui(out_root)
            if helper is not None:
                details['metadata_helper_ui'] = describe_path(helper)
                a._try_open_in_browser(helper)
            details['env_protocol_dir'] = describe_path(a._ensure_env_protocol_folder(out_root))
    else:
        tray_diag = inspect_trayprofiles_source(data_root)
        warn_for_trayprofiles_source(tray_diag)
        if tray_diag.get('warning'):
            report.add_note(str(tray_diag['warning']))
        helper = a._write_metadata_helper_ui(out_root)
        if helper is not None:
            report.add_note(f'Existing metadata review templates were reused. Helper UI refreshed at {helper}.')
            a._try_open_in_browser(helper)
        a._ensure_env_protocol_folder(out_root)

    csv_root = out_root / 'transform' / 'tables' / 'csv'
    if not csv_root.exists():
        with report.step('convert_tables_to_csv') as details:
            res = convert_tables_tree(data_root, out_root / 'transform' / 'tables')
            details['tables_root'] = describe_path(out_root / 'transform' / 'tables')
            details['csv_root'] = describe_path(res.get('csv_root'))
    else:
        report.add_note('Existing table conversions were reused.')

    qc_dir = out_root / 'qc'
    if not (qc_dir / 'qc_completeness.json').exists():
        with report.step('run_qc') as details:
            details.update(a._run_qc_bundle(data_root, out_root))
    else:
        if not (qc_dir / 'qc_technical_validation.json').exists():
            a.build_technical_validation_report(out_root=out_root, out_json=qc_dir / 'qc_technical_validation.json', out_md=qc_dir / 'qc_technical_validation.md')
        report.add_note('Existing QC outputs were reused.')

    report.add_path_output('next_steps', _write_next_steps_datarepo(out_root))
    a._add_common_outputs(report, out_root)
    report.add_note('Stage 1 complete. Review metadata files, then rerun this script in second-run mode. No final compression/chunking/deduplication was performed.')
    paths = report.finish(status='waiting_for_review')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0


def _run_stage2(out_root_override: Path | None = None) -> int:
    print('PSI Export Rebuilder - repository-browsable data directory run (stage 2)')
    out_root = Path(out_root_override).resolve() if out_root_override is not None else a.ask_path('Existing datarepo directory root', str((Path.cwd() / 'hades_datarepo_directory').resolve()))
    prev_report_path = _report_path(out_root)
    if not prev_report_path.exists():
        raise SystemExit(f'Previous stage-1 report not found: {prev_report_path}')
    prev = load_run_report(prev_report_path)
    settings = dict(prev.get('settings', {}) or {})
    data_root = out_root / 'data'
    if not data_root.exists():
        raise SystemExit(f'Missing data tree: {data_root}')

    migration_summary = a.migrate_legacy_nested_metadata(out_root)
    try:
        review_inputs = a.locate_review_inputs(out_root)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from exc

    settings2 = dict(settings)
    settings2['mode'] = 'second'
    build_rocrate = a.ask_yes_no('Generate/update optional RO-Crate wrapper', True)
    settings2['rocrate_enable'] = build_rocrate
    report = RunReportBuilder(REPORT_BASENAME, out_root / 'reports', inputs={'out_root': str(out_root)}, settings=settings2)
    report.add_note(f'Review metadata source before canonicalization: {review_inputs.source_kind} ({review_inputs.source_dir}).')
    if migration_summary.get('present'):
        report.add_note(f'Legacy metadata/metadata migration: {migration_summary}.')

    review_inputs = a.promote_review_inputs_to_metadata(out_root, review_inputs)
    report.add_note(f'Canonical Stage-2 metadata source: {review_inputs.source_dir}.')
    tray_review_csv = review_inputs.trayprofiles_review
    dataset_meta = review_inputs.dataset_metadata
    external_csv = review_inputs.external_metadata

    with report.step('copy_minimal_loaders') as details:
        details['copied_loader_scripts'] = a._copy_minimal_loader_scripts(out_root)

    # Stage 2 always refreshes all metadata artifacts that can be derived from the canonical
    # reviewed inputs. dataset.json remains gated by required-field validation, but incomplete
    # citation/study fields do not suppress the observation-unit, registry or bridge outputs.
    tray_rows_override, tray_review_summary = load_reviewed_trayprofiles(tray_review_csv, user_export_root=None)
    report.add_note(
        f"TrayProfiles review loaded. Changed name rows: {tray_review_summary.get('changed_name_rows', 0)}, "
        f"changed info rows: {tray_review_summary.get('changed_info_rows', 0)}"
    )
    filled = load_filled_dataset_metadata(dataset_meta)
    metadata_errors = validate_filled_dataset_metadata(filled)
    if metadata_errors:
        print('Metadata template has incomplete required fields; Stage 2 will still refresh all buildable metadata artifacts:')
        for err in metadata_errors:
            print(f'  - {err}')
        report.add_note(
            'Dataset metadata template has incomplete required fields. Stage 2 still refreshed observation-unit, registry and analysis-bridge artifacts; dataset.json was not regenerated.'
        )

    with report.step('build_reviewed_index_manifest_datarepo') as details:
        res = build_hades_manifest(data_root, out_root / 'index', tray_rows_override=tray_rows_override, include_all_files=True, include_parameter_images=True)
        details['index_dir'] = describe_path(out_root / 'index')
        details['result_keys'] = sorted(res.keys())
        details['manifest_mode'] = 'include_all_files'

    csv_root = out_root / 'transform' / 'tables' / 'csv'
    if not csv_root.exists():
        raise SystemExit(f'Missing converted tables from stage 1: {csv_root}')

    with report.step('profile_correct_tables') as details:
        profile_report = out_root / 'transform' / 'tables' / 'profile_correction_report.json'
        p = write_profile_corrected_tables(csv_root=csv_root, review_csv=tray_review_csv, out_report=profile_report, user_export_root=None)
        details['profile_correction_report'] = describe_path(p)

    registry_local_root, registry_source_spec, registry_source_ref = a._resolve_registry_source_for_stage2(report, out_root, settings)
    with report.step('metadata_build_stage2', dataset_metadata_json=str(dataset_meta), registry_source=registry_source_spec, registry_ref=(registry_source_ref or '')) as details:
        try:
            res = build_metadata_bundle(
                user_export_root=data_root,
                registry_root=registry_local_root,
                dataset_metadata_json=dataset_meta,
                out_dir=out_root / 'metadata',
                external_metadata_csv=external_csv,
                trayprofiles_review_csv=tray_review_csv,
                manifest_path=(out_root / 'index' / 'manifest.jsonl'),
                mapping_dir=(out_root / 'mapping') if (out_root / 'mapping').exists() else None,
                qc_dir=(out_root / 'qc') if (out_root / 'qc').exists() else None,
                allow_incomplete=True,
            )
        except RegistryCompatibilityError as e:
            raise SystemExit(
                'Registry schema is not compatible with this rebuilder version.\n'
                f'Chosen registry source: {registry_source_spec}\n'
                + (f'Pinned ref: {registry_source_ref}\n' if registry_source_ref else '')
                + f'Reason: {e}\n\n'
                + 'Use a registry release that preserves the public 1.x API/schema contract, or upgrade the rebuilder if that contract changes.'
            )
        details['metadata_dir'] = describe_path(out_root / 'metadata')
        details['canonical_review_source'] = describe_path(review_inputs.source_dir)
        details['result_keys'] = sorted(res.keys())
        details['dataset_json_generated'] = bool(res.get('dataset_json'))
        details['validation_errors'] = list(res.get('validation_errors') or [])

    # Refresh README/RO-Crate/Stage-2 handoff on every second-stage pass, including
    # review iterations where the full generated metadata bundle is still pending.
    a._refresh_stage2_dataset_root(
        report, out_root, settings,
        build_rocrate=build_rocrate,
        release_profile='repository_browsable',
    )

    a._add_common_outputs(report, out_root)
    paths = _finish_with_optional_merge(report, out_root, status='ok', mode='second')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0

def _run_repair() -> int:
    print('PSI Export Rebuilder - repository-browsable repair / incremental run')
    out_root = a.ask_path('Existing datarepo directory root', str((Path.cwd() / 'hades_datarepo_directory').resolve()))
    prev_report_path = _report_path(out_root)
    if not prev_report_path.exists():
        raise SystemExit(f'Previous report not found: {prev_report_path}')
    data_root = out_root / 'data'
    if not data_root.exists():
        raise SystemExit(f'Missing data tree: {data_root}')
    step = a.ask_choice('Repair / continue from step', ['png_to_jxl', 'metadata_review_stage1', 'convert_tables_to_csv', 'run_qc', 'stage2_metadata_refresh'], 'run_qc')
    if step == 'stage2_metadata_refresh':
        return _run_stage2(out_root_override=out_root)

    report = RunReportBuilder(REPORT_BASENAME, out_root / 'reports', inputs={'out_root': str(out_root)}, settings={'mode': 'repair', 'repair_start': step, 'release_profile': 'repository_browsable'})

    if step == 'png_to_jxl':
        settings = _ask_jxl_settings()
        if not bool(settings.get('png_jxl_enable')):
            report.add_note('PNG->JXL was not enabled during repair; no conversion was performed.')
        else:
            with report.step('png_to_jxl_repair', before=describe_path(data_root)) as details:
                p = _convert_png_to_jxl_in_place(
                    data_root=data_root,
                    out_root=out_root,
                    tool=JxlToolchain(cjxl=Path(str(settings.get('png_jxl_cjxl', 'cjxl'))), djxl=Path(str(settings.get('png_jxl_djxl', 'djxl')))),
                    scope=str(settings.get('png_jxl_scope', 'root_measurement_png')),
                    custom_roots=list(settings.get('png_jxl_custom_roots', []) or []),
                    validate_all=bool(settings.get('png_jxl_validate_all', False)),
                    validate_sample=int(settings.get('png_jxl_validate_sample', 0) or 0),
                    seed=int(settings.get('png_jxl_seed', 123) or 123),
                    remove_png=bool(settings.get('png_jxl_remove_png', True)),
                )
                details['png_to_jxl_report'] = describe_path(p)
                details['after'] = describe_path(data_root)
    elif step == 'metadata_review_stage1':
        with report.step('metadata_review_stage1_repair') as details:
            res = build_metadata_review_bundle(user_export_root=data_root, out_dir=out_root / 'metadata_review')
            details['metadata_review_dir'] = describe_path(out_root / 'metadata_review')
            details['result_keys'] = sorted(res.keys())
            details['trayprofiles_diagnostics'] = res.get('trayprofiles_diagnostics', {})
            helper = a._write_metadata_helper_ui(out_root)
            if helper is not None:
                details['metadata_helper_ui'] = describe_path(helper)
                a._try_open_in_browser(helper)
            details['env_protocol_dir'] = describe_path(a._ensure_env_protocol_folder(out_root))
    elif step == 'convert_tables_to_csv':
        with report.step('convert_tables_to_csv_repair') as details:
            res = convert_tables_tree(data_root, out_root / 'transform' / 'tables')
            details['tables_root'] = describe_path(out_root / 'transform' / 'tables')
            details['csv_root'] = describe_path(res.get('csv_root'))
    elif step == 'run_qc':
        with report.step('run_qc_repair') as details:
            details.update(a._run_qc_bundle(data_root, out_root))

    report.add_path_output('next_steps', _write_next_steps_datarepo(out_root))
    a._add_common_outputs(report, out_root)
    paths = _finish_with_optional_merge(report, out_root, status='repaired', mode='repair')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0


def main() -> int:
    mode = a.ask_choice('Choose run mode', ['first', 'second', 'repair'], 'first')
    if mode == 'first':
        return _run_stage1()
    if mode == 'second':
        return _run_stage2()
    return _run_repair()


if __name__ == '__main__':
    raise SystemExit(main())
