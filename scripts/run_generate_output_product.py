#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import stat
import shutil
import sys
import textwrap
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from psi_export_rebuilder.dedup.run import dedup_tree
from psi_export_rebuilder.indexing.index_manifest import build_hades_manifest
from psi_export_rebuilder.mapping.equivalence import build_mapping
from psi_export_rebuilder.metadata.canonical_registry import (
    RegistryCompatibilityError,
    materialize_registry_source,
    validate_registry_compatibility,
)
from psi_export_rebuilder.metadata.review import load_filled_dataset_metadata, validate_filled_dataset_metadata
from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source, load_reviewed_trayprofiles, warn_for_trayprofiles_source
from psi_export_rebuilder.packaging.bundle import build_metadata_bundle, build_metadata_review_bundle
from psi_export_rebuilder.packaging.finalize import cleanup_hades_tree, compress_hades_tree
from psi_export_rebuilder.packaging.dataset_state import (
    locate_review_inputs,
    promote_review_inputs_to_metadata,
    migrate_legacy_nested_metadata,
)
from psi_export_rebuilder.qc.completeness import qc_completeness_hades
from psi_export_rebuilder.qc.mapping_integrity import qc_mapping_completeness
from psi_export_rebuilder.qc.round_consistency import qc_round_consistency_hades
from psi_export_rebuilder.qc.table_values import analyze_csv_tree
from psi_export_rebuilder.qc.technical_validation_report import build_technical_validation_report
from psi_export_rebuilder.reporting.stage2_handoff import refresh_stage2_handoff
from psi_export_rebuilder.reporting.metadata_form import write_metadata_helper_page
from psi_export_rebuilder.reporting.run_report import (
    RunReportBuilder,
    describe_path,
    load_run_report,
    merge_run_reports,
    size_savings,
    write_run_report,
)
from psi_export_rebuilder.selection.subset import (
    copy_hades_subset,
    load_selected_trays,
    populate_extra_for_reconstruct,
    write_selection_manifest,
)
from psi_export_rebuilder.transforms.profile_correction import write_profile_corrected_tables
from psi_export_rebuilder.transforms.xlsx_to_csv import convert_tables_tree

DEFAULT_REGISTRY_URL = 'https://github.com/NPEC-NL/hades-registry.git'
DEFAULT_REGISTRY_REF = '69bcf062271b603ecc558c77ab4eb13e01cee1d7'
REPORT_BASENAME = 'run_generate_output_product'
DEFAULT_REBUILDER_REPO = 'https://github.com/NPEC-NL/psi-export-rebuilder'
DEFAULT_FAKETOTRON_REPO = 'https://github.com/NPEC-NL/Faketotron'
DEFAULT_REGISTRY_REPO = 'https://github.com/NPEC-NL/hades-registry'


def _normalize_input_path(text: str) -> str:
    text = (text or '').strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()
    return text


def ask_path(prompt: str, default: str = '') -> Path:
    suffix = f' [{default}]' if default else ''
    raw = input(f'{prompt}{suffix}: ')
    value = _normalize_input_path(raw) or default
    return Path(value).expanduser().resolve()


def ask_yes_no(prompt: str, default: bool = True) -> bool:
    hint = 'Y/n' if default else 'y/N'
    value = input(f'{prompt} [{hint}]: ').strip().lower()
    if not value:
        return default
    return value in {'y', 'yes'}


def ask_int(prompt: str, default: int) -> int:
    value = input(f'{prompt} [{default}]: ').strip() or str(default)
    return int(value)


def ask_choice(prompt: str, options: list[str], default: str) -> str:
    value = input(f"{prompt} {options} [{default}]: ").strip() or default
    if value not in options:
        raise SystemExit(f'Invalid choice: {value}')
    return value


def ensure_copy(src: Path, dst: Path) -> None:
    if dst.exists():
        print(f'Using existing dataset copy: {dst}')
        return
    print(f'Copying user export to working product tree...\n  src={src}\n  dst={dst}')
    shutil.copytree(src, dst)


def write_next_steps(out_root: Path) -> Path:
    review_dir = out_root / 'metadata_review'
    helper_html = review_dir / 'dataset_metadata_template_helper.html'
    txt = textwrap.dedent(f'''\
    Stage 1 has completed the heavy release-building work.

    Review files are under:
      {review_dir}

    Please review first:
      - {review_dir / 'trayprofiles_review.csv'}
        Confirm/correct Plant Name and Plant Info here before the reviewed index and metadata are refreshed.

    Then fill/update:
      - {review_dir / 'dataset_metadata_template.json'}
      - {review_dir / 'external_metadata_template.csv'}  (optional but recommended)

    Optional helper UI:
      - {helper_html}
        This browser helper edits dataset_metadata_template.json in a more user-friendly way and can save back to JSON in browsers that support the File System Access API.

    Optional environmental protocols:
      - {out_root / 'env_protocol'}
        If chamber/environment protocol files are available (for example PSI `.fyt` files and any open JSON/CSV summaries), place them in this folder before Stage 2.
        They can be inspected or transformed with Faketotron: {DEFAULT_FAKETOTRON_REPO}

    To continue, re-run this same script and choose the second-run mode.
    Stage 2 is metadata-facing only: it refreshes the reviewed manifest/index, `_ProfileCorrected.csv` derivatives, metadata bundle, and dataset README using your current reviewed files and registry selection.

    You can run Stage 2 multiple times if:
      - metadata are updated
      - TrayProfiles review changes
      - the pinned registry release changes slightly and you want to rebuild metadata against it

    If a stage-1 step failed, you can rerun this script in repair mode and continue from a chosen step.
    ''')
    path = out_root / 'NEXT_STEPS.txt'
    path.write_text(txt, encoding='utf-8')
    return path


def _copy_minimal_loader_scripts(out_root: Path) -> dict[str, str]:
    scripts_root = out_root / 'scripts'
    scripts_root.mkdir(parents=True, exist_ok=True)
    copied: dict[str, str] = {}
    for name in ('minimal_load_fc_raw.py', 'minimal_load_vnir_raw.py'):
        src = ROOT / 'scripts' / name
        if src.exists():
            dst = scripts_root / name
            shutil.copy2(src, dst)
            copied[name] = str(dst)
    return copied


def _cleanup_registry_cache(out_root: Path) -> dict[str, object]:
    """Best-effort removal of the legacy dataset-local registry cache.

    Registry clones used by current Stage 2 runs live in the user's normal rebuilder
    cache, outside the dataset.  Pre-release products may still contain
    ``metadata/_registry_cache``.  On Windows, git pack/index files can carry a
    read-only attribute or be temporarily held by filesystem/antivirus software;
    cleanup of this legacy cache must never abort an otherwise successful Stage 2
    refresh.
    """
    cache_dir = out_root / 'metadata' / '_registry_cache'
    if not cache_dir.exists():
        return {'removed': False, 'path': str(cache_dir), 'legacy_cache': True}

    summary = describe_path(cache_dir)
    retried_paths: list[str] = []

    def _clear_readonly_and_retry(func, path, exc_info):
        # ``shutil.rmtree(..., onerror=...)`` is available on all supported
        # Python versions (>=3.10).  Clear the Windows read-only bit and retry the
        # exact failing operation.  If the file is genuinely locked, the retry
        # may still fail and the outer handler below turns that into a warning.
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            retried_paths.append(str(path))
            func(path)
        except Exception:
            raise

    try:
        shutil.rmtree(cache_dir, onerror=_clear_readonly_and_retry)
    except OSError as exc:
        return {
            'removed': False,
            'path': str(cache_dir),
            'before': summary,
            'legacy_cache': True,
            'warning': (
                'Legacy metadata/_registry_cache could not be completely removed. '
                'Stage 2 continued because this cache is not part of the dataset metadata. '
                'It can be deleted manually after any process holding git cache files releases them.'
            ),
            'error': f'{type(exc).__name__}: {exc}',
            'readonly_retries': retried_paths,
        }

    return {
        'removed': True,
        'path': str(cache_dir),
        'before': summary,
        'legacy_cache': True,
        'readonly_retries': retried_paths,
    }


def _refresh_stage2_dataset_root(
    report: RunReportBuilder,
    out_root: Path,
    settings: dict,
    *,
    build_rocrate: bool,
    release_profile: str,
) -> None:
    """Refresh root handoff artifacts on every Stage-2 pass."""
    with report.step('postprocess_dataset_root') as details:
        details['env_protocol'] = _finalize_env_protocol_folder(out_root)
        canonical_template = out_root / 'metadata' / 'dataset_metadata_template.json'
        if canonical_template.exists():
            helper = write_metadata_helper_page(
                dataset_template_json=canonical_template,
                out_html=out_root / 'metadata' / 'dataset_metadata_template_helper.html',
            )
            details['metadata_helper_ui'] = describe_path(helper)

        handoff = refresh_stage2_handoff(
            out_root,
            build_rocrate=build_rocrate,
            release_profile=release_profile,
            rebuilder_repo_url=str(settings.get('default_rebuilder_repo_url') or DEFAULT_REBUILDER_REPO),
            registry_repo_url=DEFAULT_REGISTRY_REPO,
            faketotron_repo_url=str(settings.get('default_faketotron_repo_url') or DEFAULT_FAKETOTRON_REPO),
        )
        details['dataset_readme'] = describe_path(handoff['dataset_readme'])
        if handoff.get('ro_crate'):
            details['ro_crate'] = {k: describe_path(v) for k, v in handoff['ro_crate'].items()}
        if handoff.get('stage1_review_marker'):
            details['stage1_review_marker'] = describe_path(handoff['stage1_review_marker'])
        details['metadata_refresh_guide'] = describe_path(handoff['metadata_refresh_guide'])
        details['registry_cache_cleanup'] = _cleanup_registry_cache(out_root)


def _ensure_env_protocol_folder(out_root: Path) -> Path:
    env_dir = out_root / 'env_protocol'
    env_dir.mkdir(parents=True, exist_ok=True)
    hint = env_dir / '_ADD_ENV_PROTOCOL_FILES_HERE.txt'
    if not hint.exists():
        hint.write_text(
            'Optional: place chamber/environment protocol artifacts here, such as PSI .fyt files and any open derived JSON/CSV summaries.\n'
            'These files will be kept in the final dataset only if at least one real file is present.\n'
            f'You can inspect or transform .fyt files with Faketotron: {DEFAULT_FAKETOTRON_REPO}\n',
            encoding='utf-8',
        )
    return env_dir


def _meaningful_env_protocol_files(env_dir: Path) -> list[Path]:
    if not env_dir.exists():
        return []
    ignore = {'_ADD_ENV_PROTOCOL_FILES_HERE.txt', '.DS_Store'}
    return [p for p in sorted(env_dir.rglob('*')) if p.is_file() and p.name not in ignore]


def _finalize_env_protocol_folder(out_root: Path) -> dict[str, object]:
    env_dir = out_root / 'env_protocol'
    if not env_dir.exists():
        return {'present': False, 'path': str(env_dir)}
    meaningful = _meaningful_env_protocol_files(env_dir)
    hint = env_dir / '_ADD_ENV_PROTOCOL_FILES_HERE.txt'
    if meaningful:
        if hint.exists():
            hint.unlink()
        return {
            'present': True,
            'path': str(env_dir),
            'file_count': len(meaningful),
            'files': [str(p.relative_to(out_root)).replace('\\', '/') for p in meaningful[:25]],
        }
    shutil.rmtree(env_dir)
    return {'present': False, 'removed': True, 'path': str(env_dir)}


def _write_metadata_helper_ui(out_root: Path) -> Path | None:
    review_dir = out_root / 'metadata_review'
    template_json = review_dir / 'dataset_metadata_template.json'
    if not template_json.exists():
        return None
    return write_metadata_helper_page(dataset_template_json=template_json, out_html=review_dir / 'dataset_metadata_template_helper.html')


def _try_open_in_browser(path: Path | None) -> None:
    if path is None:
        return
    try:
        webbrowser.open(path.resolve().as_uri())
    except Exception:
        pass


def _report_path(out_root: Path) -> Path:
    return out_root / 'reports' / f'{REPORT_BASENAME}.json'


def _parse_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def _report_summary_from_json(path: Path) -> dict:
    try:
        payload = _parse_json(path)
    except Exception:
        return {'report_path': str(path)}
    out = {'report_path': str(path)}
    for k in ('before_size_bytes', 'after_size_bytes', 'saved_bytes', 'saved_percent', 'stored_bytes', 'stored_savings_bytes', 'stored_savings_percent', 'compression'):
        if k in payload:
            out[k] = payload[k]
    if 'unused_cleanup_totals' in payload:
        out['unused_cleanup_totals'] = payload['unused_cleanup_totals']
    if 'chunking_totals' in payload:
        out['chunking_totals'] = payload['chunking_totals']
    return out


def _resolve_registry_source_for_stage2(report: RunReportBuilder, out_root: Path, prev_settings: dict) -> tuple[Path, str, str | None]:
    default_url = str(prev_settings.get('default_registry_url') or DEFAULT_REGISTRY_URL)
    default_ref = str(prev_settings.get('default_registry_ref') or DEFAULT_REGISTRY_REF)
    commit_link = default_url.replace('.git', '') + f'/commit/{default_ref}' if default_url.endswith('.git') else default_url
    print('Registry source for metadata build:')
    print(f'  repo: {default_url}')
    print(f'  ref : {default_ref}')
    print(f'  link: {commit_link}')
    use_default = ask_yes_no('Use this pinned registry source for Stage 2', True)

    source_spec = default_url
    source_ref: str | None = default_ref
    if not use_default:
        local_root = ask_path('Local registry directory')
        source_spec = str(local_root)
        source_ref = None

    try:
        local_root = materialize_registry_source(source_spec, ref=source_ref)
        validate_registry_compatibility(local_root)
    except Exception as e:
        print('Selected registry source could not be used for Stage 2 metadata build:')
        print(f'  {e}')
        fallback = ask_yes_no('Use a local registry directory instead', True)
        if not fallback:
            raise SystemExit('Stage 2 stopped because no compatible registry source was selected.')
        local_root = ask_path('Local registry directory')
        source_spec = str(local_root)
        source_ref = None
        try:
            local_root = materialize_registry_source(source_spec, ref=None)
            validate_registry_compatibility(local_root)
        except RegistryCompatibilityError as e2:
            raise SystemExit(
                'Registry schema is not compatible with this rebuilder version.\n'
                f'Chosen registry source: {source_spec}\n'
                f'Reason: {e2}\n\n'
                'Use a registry release that preserves the current PSI/Boxeed-facing schema, or upgrade the rebuilder to a version that supports the new registry schema.'
            )
    report.add_note(f'Registry source used for Stage 2 metadata refresh: {source_spec}' + (f' @ {source_ref}' if source_ref else ''))
    return Path(local_root), source_spec, source_ref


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


def _run_qc_bundle(data_root: Path, out_root: Path) -> dict[str, object]:
    csv_root = out_root / 'transform' / 'tables' / 'csv'
    qc_dir = out_root / 'qc'
    qc_dir.mkdir(parents=True, exist_ok=True)
    qc_completeness_hades(data_root, qc_dir / 'qc_completeness.json')
    qc_round_consistency_hades(data_root, qc_dir / 'qc_round_consistency.json')
    if csv_root.exists():
        analyze_csv_tree(csv_root, qc_dir / 'qc_table_values.json')
    if (out_root / 'mapping').exists():
        qc_mapping_completeness(out_root / 'mapping', qc_dir / 'qc_mapping_integrity.json')
    build_technical_validation_report(out_root=out_root, out_json=qc_dir / 'qc_technical_validation.json', out_md=qc_dir / 'qc_technical_validation.md')
    return {'qc_dir': describe_path(qc_dir), 'technical_validation_report': describe_path(qc_dir / 'qc_technical_validation.json')}


def _data_tree_has_archives(data_root: Path) -> bool:
    return any(data_root.rglob('*.tar')) or any(data_root.rglob('*.tar.zst'))


def _repair_requires_live_tree(step: str) -> bool:
    return step in {
        'cleanup', 'cleanup_root_chunking', 'cleanup_fc_chunking', 'cleanup_vnir_chunking',
        'metadata_review_stage1', 'convert_tables_to_csv', 'dedup_tree', 'compress_tree'
    }


def _add_common_outputs(report: RunReportBuilder, out_root: Path) -> None:
    report.add_path_output('data_root', out_root / 'data')
    report.add_path_output('mapping', out_root / 'mapping')
    report.add_path_output('index', out_root / 'index')
    report.add_path_output('transform_tables', out_root / 'transform' / 'tables')
    report.add_path_output('qc', out_root / 'qc')
    report.add_path_output('dedup_manifest', out_root / 'reports' / 'dedup')
    if (out_root / 'metadata_review').exists():
        report.add_path_output('metadata_review', out_root / 'metadata_review')
    report.add_path_output('metadata', out_root / 'metadata')
    helper_ui = out_root / 'metadata' / 'dataset_metadata_template_helper.html'
    if not helper_ui.exists():
        helper_ui = out_root / 'metadata_review' / 'dataset_metadata_template_helper.html'
    if helper_ui.exists():
        report.add_path_output('metadata_helper_ui', helper_ui)
    if (out_root / 'ExtraForReconstruct').exists():
        report.add_path_output('extra_for_reconstruct', out_root / 'ExtraForReconstruct')
    if (out_root / 'env_protocol').exists():
        report.add_path_output('env_protocol', out_root / 'env_protocol')
    if (out_root / 'ro-crate-metadata.json').exists():
        report.add_path_output('ro_crate_metadata', out_root / 'ro-crate-metadata.json')
    if (out_root / 'ro_crate').exists():
        report.add_path_output('ro_crate_aux', out_root / 'ro_crate')


def _run_stage1() -> int:
    print('PSI Export Rebuilder - guided data product run (stage 1)')
    user_export = ask_path('User export directory')
    backup_export = ask_path('Internal backup directory')
    out_root = ask_path('Output product root', str((Path.cwd() / 'hades_dataset_product').resolve()))
    is_full_batch = ask_yes_no('Is this the full batch / full export to be released', True)
    selected_trays: list[str] = []
    make_full_backup = False
    selection_file = None
    if not is_full_batch:
        selection_file = ask_path('Tray selection file (txt/csv/tsv/json listing selected tray IDs)')
        selected_trays = load_selected_trays(selection_file)
        if not selected_trays:
            raise SystemExit('Tray selection file did not contain any tray IDs.')
        make_full_backup = ask_yes_no('Include ExtraForReconstruct using internal backup for subset release', False)

    tif_chunk = ask_yes_no('Apply TIFF chunking for ROOT cameras', True)
    fc_fimg_chunk = ask_yes_no('Apply optional chunk-store to FC Analysis/ParameterImages .fimg files', True)
    vnir_bil_chunk = ask_yes_no('Apply optional chunk-store to VNIR Measurement .bil files', True)
    zstd_level = ask_int('Final zstd compression level (safe default 18)', 18)
    zstd_threads = ask_int('Final zstd compression threads (safe default 1)', 1)
    max_mem_mb_raw = input('Soft memory budget in MB for final compression [blank=none]: ').strip()
    max_mem_mb = int(max_mem_mb_raw) if max_mem_mb_raw else None
    verbose = ask_int('Verbose level (0=quiet, 1=normal, 2=chatty)', 1)
    dedup_enable = ask_yes_no('Apply optional in-place file-level dedup in stage 1', False)
    dedup_keep_k = ask_int('Dedup keep_k (keep up to this many identical copies)', 2) if dedup_enable else 0
    if dedup_enable:
        print('NOTE: dedup now works in-place on /data. It removes redundant identical files beyond keep_k and writes a restore manifest under reports/dedup.')
        print('NOTE: the main /data tree remains the operable dataset and can be restored later using script C (run_restore_plain_dataset.py).')

    print('Chunking guidance:')
    print('- Default plain zstd 18 is safest.')
    print('- FC/VNIR chunk-stores are enabled by default because these binary raws often benefit from numeric-aware storage reduction.')
    print('- Shuffle is the first thing to try. Delta can help when neighboring numeric values change smoothly.')
    fc_prefilter = ask_choice('FC .fimg chunk prefilter', ['none', 'shuffle', 'delta', 'delta+shuffle'], 'shuffle') if fc_fimg_chunk else 'none'
    vnir_prefilter = ask_choice('VNIR .bil chunk prefilter', ['none', 'shuffle', 'delta', 'delta+shuffle'], 'shuffle') if vnir_bil_chunk else 'none'

    out_root.mkdir(parents=True, exist_ok=True)
    report = RunReportBuilder(
        REPORT_BASENAME,
        out_root / 'reports',
        inputs={'user_export': str(user_export), 'backup_export': str(backup_export), 'out_root': str(out_root)},
        settings={
            'mode': 'first',
            'is_full_batch': is_full_batch,
            'selected_trays': selected_trays,
            'selection_file': str(selection_file) if selection_file else '',
            'make_full_backup': make_full_backup,
            'tif_chunk': tif_chunk,
            'fc_fimg_chunk': fc_fimg_chunk,
            'vnir_bil_chunk': vnir_bil_chunk,
            'zstd_level': zstd_level,
            'zstd_threads': zstd_threads,
            'max_mem_mb': max_mem_mb,
            'verbose': verbose,
            'fc_prefilter': fc_prefilter,
            'vnir_prefilter': vnir_prefilter,
            'dedup_enable': dedup_enable,
            'dedup_keep_k': dedup_keep_k,
            'default_registry_url': DEFAULT_REGISTRY_URL,
            'default_registry_ref': DEFAULT_REGISTRY_REF,
            'default_rebuilder_repo_url': DEFAULT_REBUILDER_REPO,
            'default_faketotron_repo_url': DEFAULT_FAKETOTRON_REPO,
        },
    )

    data_root = out_root / 'data'
    if is_full_batch:
        with report.step('copy_user_export', source=describe_path(user_export), destination=str(data_root)) as details:
            ensure_copy(user_export, data_root)
            details['copy_summary'] = size_savings(user_export, data_root)
            details['data_root'] = describe_path(data_root)
    else:
        with report.step('copy_selected_subset', source=describe_path(user_export), destination=str(data_root)) as details:
            if not data_root.exists():
                selection_report = copy_hades_subset(user_export, data_root, selected_trays=selected_trays, verbose=verbose)
                write_selection_manifest(out_root / 'selection_manifest.json', selected_trays=selected_trays, is_full_batch=False, make_full_backup=make_full_backup)
                details['selection_report'] = describe_path(selection_report)
            else:
                details['selection_report'] = describe_path(data_root / '_selection_report.json')
            details['copy_summary'] = size_savings(user_export, data_root)
            details['data_root'] = describe_path(data_root)

    if is_full_batch or make_full_backup:
        if not (out_root / 'mapping' / 'mapping.json').exists():
            with report.step('build_mapping', mapping_dir=str(out_root / 'mapping')) as details:
                res = build_mapping(user_export_root=user_export, backup_root=backup_export, out_dir=out_root / 'mapping')
                details['mapping_dir'] = describe_path(out_root / 'mapping')
                details['result_keys'] = sorted(res.keys())
        else:
            report.add_note('Existing mapping outputs were reused.')
    else:
        report.add_note('Subset release without full-backup reconstruction: backup mapping was intentionally skipped.')

    if (not is_full_batch) and make_full_backup:
        extra_report = out_root / 'ExtraForReconstruct' / '_extra_for_reconstruct_report.json'
        if not extra_report.exists():
            with report.step('populate_extra_for_reconstruct') as details:
                p = populate_extra_for_reconstruct(original_backup_root=backup_export, mapping_json=out_root / 'mapping' / 'mapping.json', selected_tree_root=data_root, out_root=out_root)
                details['extra_for_reconstruct_report'] = describe_path(p)
        else:
            report.add_note('Existing ExtraForReconstruct outputs were reused.')

    from psi_export_rebuilder.packaging.storage import record_original_size
    record_original_size(out_root, data_root)

    cleanup_report_path = data_root / '_cleanup_report.json'
    if not cleanup_report_path.exists():
        with report.step('cleanup_tree', before=describe_path(data_root)) as details:
            cleanup_report = cleanup_hades_tree(data_root, tif_chunk=tif_chunk, fc_fimg_chunk=fc_fimg_chunk, vnir_bil_chunk=vnir_bil_chunk, fc_fimg_prefilter=fc_prefilter, vnir_bil_prefilter=vnir_prefilter, verbose=verbose)
            details['cleanup_report'] = describe_path(cleanup_report)
            details['cleanup_summary'] = _report_summary_from_json(cleanup_report)
            details['after'] = describe_path(data_root)
    else:
        report.add_note('Existing cleanup report was reused.')

    review_template = out_root / 'metadata_review' / 'dataset_metadata_template.json'
    tray_review_csv = out_root / 'metadata_review' / 'trayprofiles_review.csv'
    if not review_template.exists() or not tray_review_csv.exists():
        with report.step('metadata_review_stage1') as details:
            res = build_metadata_review_bundle(user_export_root=data_root, out_dir=out_root / 'metadata_review')
            details['metadata_review_dir'] = describe_path(out_root / 'metadata_review')
            details['result_keys'] = sorted(res.keys())
            details['trayprofiles_diagnostics'] = res.get('trayprofiles_diagnostics', {})
            helper = _write_metadata_helper_ui(out_root)
            if helper is not None:
                details['metadata_helper_ui'] = describe_path(helper)
                _try_open_in_browser(helper)
            details['env_protocol_dir'] = describe_path(_ensure_env_protocol_folder(out_root))
    else:
        tray_diag = inspect_trayprofiles_source(data_root)
        warn_for_trayprofiles_source(tray_diag)
        if tray_diag.get('warning'):
            report.add_note(str(tray_diag['warning']))
        helper = _write_metadata_helper_ui(out_root)
        if helper is not None:
            report.add_note(f'Existing metadata review templates were reused. Helper UI refreshed at {helper}.')
            _try_open_in_browser(helper)
        else:
            report.add_note('Existing metadata review templates were reused.')
        _ensure_env_protocol_folder(out_root)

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
            details.update(_run_qc_bundle(data_root, out_root))
    else:
        if not (qc_dir / 'qc_technical_validation.json').exists():
            build_technical_validation_report(out_root=out_root, out_json=qc_dir / 'qc_technical_validation.json', out_md=qc_dir / 'qc_technical_validation.md')
        report.add_note('Existing QC outputs were reused.')

    if dedup_enable and not (out_root / 'reports' / 'dedup' / 'dedup_map.tsv').exists():
        with report.step('dedup_tree', source=describe_path(data_root), before=describe_path(data_root)) as details:
            res = dedup_tree(data_root, out_root / 'reports' / 'dedup', keep_k=dedup_keep_k or 2, compression='none', verbose=verbose)
            details['dedup_manifest_dir'] = describe_path(out_root / 'reports' / 'dedup')
            details['dedup_summary'] = _report_summary_from_json(res['dedup_report'])
            details['after'] = describe_path(data_root)
            details['result_keys'] = sorted(res.keys())
    elif dedup_enable:
        report.add_note('Existing dedup outputs were reused.')

    compression_report = data_root / '_compression_report.json'
    if not compression_report.exists():
        with report.step('compress_tree', before=describe_path(data_root)) as details:
            comp_report = compress_hades_tree(data_root, zstd_level=zstd_level, zstd_threads=zstd_threads, max_mem_mb=max_mem_mb, verbose=verbose)
            details['compression_report'] = describe_path(comp_report)
            details['compression_summary'] = _report_summary_from_json(comp_report)
            details['after'] = describe_path(data_root)
    else:
        report.add_note('Existing compression report was reused.')

    report.add_path_output('next_steps', write_next_steps(out_root))
    _add_common_outputs(report, out_root)
    report.add_note('Stage 1 complete. Heavy build steps are finished. Review trayprofiles_review.csv, fill dataset metadata, and optionally place chamber/environment protocol files in env_protocol/ before running stage 2. Stage 2 is metadata-facing only and can be rerun to refresh the reviewed index, profile-corrected tables, metadata bundle, dataset README, and the optional RO-Crate wrapper. A small browser helper for dataset_metadata_template.json is also written into metadata_review/ and opened automatically when possible.')
    paths = report.finish(status='waiting_for_review')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0


def _run_stage2(out_root_override: Path | None = None) -> int:
    print('PSI Export Rebuilder - guided data product run (stage 2)')
    out_root = Path(out_root_override).resolve() if out_root_override is not None else ask_path('Existing output product root', str((Path.cwd() / 'hades_dataset_product').resolve()))
    prev_report_path = _report_path(out_root)
    if not prev_report_path.exists():
        raise SystemExit(f'Previous stage-1 report not found: {prev_report_path}')
    prev = load_run_report(prev_report_path)
    settings = dict(prev.get('settings', {}) or {})

    data_root = out_root / 'data'
    if not data_root.exists():
        raise SystemExit(f'Missing working data tree: {data_root}')

    # Repair <=0.0.25 products that stored generated metadata under metadata/metadata/.
    migration_summary = migrate_legacy_nested_metadata(out_root)
    try:
        review_inputs = locate_review_inputs(out_root)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from exc

    settings2 = dict(settings)
    settings2['mode'] = 'second'
    build_rocrate = ask_yes_no('Generate/update optional RO-Crate wrapper', True)
    settings2['rocrate_enable'] = build_rocrate
    report = RunReportBuilder(REPORT_BASENAME, out_root / 'reports', inputs={'out_root': str(out_root)}, settings=settings2)
    report.add_note(f'Review metadata source before canonicalization: {review_inputs.source_kind} ({review_inputs.source_dir}).')
    if migration_summary.get('present'):
        report.add_note(f'Legacy metadata/metadata migration: {migration_summary}.')

    # Entering Stage 2 establishes root/metadata as the canonical editable metadata
    # location even if some required citation/study fields are still being completed.
    review_inputs = promote_review_inputs_to_metadata(out_root, review_inputs)
    report.add_note(f'Canonical Stage-2 metadata source: {review_inputs.source_dir}.')
    tray_review_csv = review_inputs.trayprofiles_review
    dataset_meta = review_inputs.dataset_metadata
    external_csv = review_inputs.external_metadata

    # Dataset deliverables and handoff state should refresh on every Stage-2 pass, not
    # only after the full machine-readable metadata bundle validates.
    with report.step('copy_minimal_loaders') as details:
        details['copied_loader_scripts'] = _copy_minimal_loader_scripts(out_root)

    # Stage 2 always refreshes all metadata artifacts that can be derived from the canonical
    # reviewed inputs. dataset.json itself remains gated by required-field validation, but an
    # incomplete citation/study field must not suppress observation_units.tsv, the registry
    # snapshot, or the analysis-table registry bridge.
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

    with report.step('build_reviewed_index_manifest') as details:
        res = build_hades_manifest(data_root, out_root / 'index', tray_rows_override=tray_rows_override)
        details['index_dir'] = describe_path(out_root / 'index')
        details['result_keys'] = sorted(res.keys())

    csv_root = out_root / 'transform' / 'tables' / 'csv'
    if not csv_root.exists():
        raise SystemExit(f'Missing converted tables from stage 1: {csv_root}')

    with report.step('profile_correct_tables') as details:
        profile_report = out_root / 'transform' / 'tables' / 'profile_correction_report.json'
        p = write_profile_corrected_tables(csv_root=csv_root, review_csv=tray_review_csv, out_report=profile_report, user_export_root=None)
        details['profile_correction_report'] = describe_path(p)

    registry_local_root, registry_source_spec, registry_source_ref = _resolve_registry_source_for_stage2(report, out_root, settings)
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

    # Root handoff artifacts are refreshed on every Stage-2 run, including metadata-review
    # iterations where dataset.json cannot yet be regenerated.
    _refresh_stage2_dataset_root(
        report, out_root, settings,
        build_rocrate=build_rocrate,
        release_profile='archive_optimized',
    )

    _add_common_outputs(report, out_root)
    paths = _finish_with_optional_merge(report, out_root, status='ok', mode='second')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0

def _run_repair() -> int:
    print('PSI Export Rebuilder - guided repair / incremental run')
    out_root = ask_path('Existing output product root', str((Path.cwd() / 'hades_dataset_product').resolve()))
    prev_report_path = _report_path(out_root)
    if not prev_report_path.exists():
        raise SystemExit(f'Previous report not found: {prev_report_path}')
    prev = load_run_report(prev_report_path)
    settings = dict(prev.get('settings', {}) or {})
    inputs = dict(prev.get('inputs', {}) or {})
    data_root = out_root / 'data'
    if not data_root.exists():
        raise SystemExit(f'Missing working data tree: {data_root}')

    step = ask_choice('Repair / continue from step', [
        'cleanup', 'cleanup_root_chunking', 'cleanup_fc_chunking', 'cleanup_vnir_chunking',
        'metadata_review_stage1', 'convert_tables_to_csv', 'run_qc', 'dedup_tree', 'compress_tree', 'stage2_metadata_refresh'
    ], 'run_qc')
    if step == 'stage2_metadata_refresh':
        return _run_stage2(out_root_override=out_root)

    if _repair_requires_live_tree(step) and _data_tree_has_archives(data_root):
        raise SystemExit(
            'The chosen repair step expects a live, uncompressed working tree, but the dataset already contains packaged archives.\n'
            'Decompress the data tree first with `psi-rebuild decompress-tree --user-export <data root>` or repair from an earlier working copy.'
        )

    report = RunReportBuilder(REPORT_BASENAME, out_root / 'reports', inputs={'out_root': str(out_root), 'user_export': str(inputs.get('user_export', '')), 'backup_export': str(inputs.get('backup_export', ''))}, settings={**settings, 'mode': 'repair', 'repair_start': step})
    order = ['cleanup', 'metadata_review_stage1', 'convert_tables_to_csv', 'run_qc', 'dedup_tree', 'compress_tree']
    start_map = {
        'cleanup': 'cleanup',
        'cleanup_root_chunking': 'cleanup',
        'cleanup_fc_chunking': 'cleanup',
        'cleanup_vnir_chunking': 'cleanup',
        'metadata_review_stage1': 'metadata_review_stage1',
        'convert_tables_to_csv': 'convert_tables_to_csv',
        'run_qc': 'run_qc',
        'dedup_tree': 'dedup_tree',
        'compress_tree': 'compress_tree',
    }
    start_idx = order.index(start_map[step])
    tif_chunk = bool(settings.get('tif_chunk', True))
    fc_fimg_chunk = bool(settings.get('fc_fimg_chunk', True))
    vnir_bil_chunk = bool(settings.get('vnir_bil_chunk', True))
    fc_prefilter = str(settings.get('fc_prefilter', 'shuffle'))
    vnir_prefilter = str(settings.get('vnir_prefilter', 'shuffle'))
    verbose = int(settings.get('verbose', 1))
    zstd_level = int(settings.get('zstd_level', 18))
    zstd_threads = int(settings.get('zstd_threads', 1))
    max_mem_mb = settings.get('max_mem_mb')
    dedup_enable = bool(settings.get('dedup_enable', False))
    dedup_keep_k = int(settings.get('dedup_keep_k', 2) or 2)

    if 'cleanup' in order[start_idx:]:
        with report.step('cleanup_tree_repair', before=describe_path(data_root), requested_step=step) as details:
            cleanup_report = cleanup_hades_tree(data_root, tif_chunk=tif_chunk, fc_fimg_chunk=fc_fimg_chunk, vnir_bil_chunk=vnir_bil_chunk, fc_fimg_prefilter=fc_prefilter, vnir_bil_prefilter=vnir_prefilter, verbose=verbose)
            details['cleanup_report'] = describe_path(cleanup_report)
            details['cleanup_summary'] = _report_summary_from_json(cleanup_report)

    if 'metadata_review_stage1' in order[start_idx:]:
        with report.step('metadata_review_stage1_repair') as details:
            res = build_metadata_review_bundle(user_export_root=data_root, out_dir=out_root / 'metadata_review')
            details['metadata_review_dir'] = describe_path(out_root / 'metadata_review')
            details['result_keys'] = sorted(res.keys())
            details['trayprofiles_diagnostics'] = res.get('trayprofiles_diagnostics', {})
            helper = _write_metadata_helper_ui(out_root)
            if helper is not None:
                details['metadata_helper_ui'] = describe_path(helper)
                _try_open_in_browser(helper)
            details['env_protocol_dir'] = describe_path(_ensure_env_protocol_folder(out_root))

    if 'convert_tables_to_csv' in order[start_idx:]:
        with report.step('convert_tables_to_csv_repair') as details:
            res = convert_tables_tree(data_root, out_root / 'transform' / 'tables')
            details['tables_root'] = describe_path(out_root / 'transform' / 'tables')
            details['csv_root'] = describe_path(res.get('csv_root'))

    if 'run_qc' in order[start_idx:]:
        with report.step('run_qc_repair') as details:
            details.update(_run_qc_bundle(data_root, out_root))

    if dedup_enable and 'dedup_tree' in order[start_idx:]:
        with report.step('dedup_tree_repair', source=describe_path(data_root), before=describe_path(data_root)) as details:
            res = dedup_tree(data_root, out_root / 'reports' / 'dedup', keep_k=dedup_keep_k, compression='none', verbose=verbose)
            details['dedup_manifest_dir'] = describe_path(out_root / 'reports' / 'dedup')
            details['dedup_summary'] = _report_summary_from_json(res['dedup_report'])
            details['after'] = describe_path(data_root)
    elif 'dedup_tree' in order[start_idx:] and not dedup_enable:
        report.add_note('Dedup is disabled in the saved stage-1 settings; repair skipped the dedup step.')

    if 'compress_tree' in order[start_idx:]:
        with report.step('compress_tree_repair', before=describe_path(data_root)) as details:
            comp_report = compress_hades_tree(data_root, zstd_level=zstd_level, zstd_threads=zstd_threads, max_mem_mb=max_mem_mb, verbose=verbose)
            details['compression_report'] = describe_path(comp_report)
            details['compression_summary'] = _report_summary_from_json(comp_report)
            details['after'] = describe_path(data_root)

    report.add_path_output('next_steps', write_next_steps(out_root))
    _add_common_outputs(report, out_root)
    report.add_note('Repair run complete. Stage 2 remains the metadata-facing refresh step and can still be rerun separately.')
    paths = _finish_with_optional_merge(report, out_root, status='repaired', mode='repair')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0


def main() -> int:
    mode = ask_choice('Choose run mode', ['first', 'second', 'repair'], 'first')
    if mode == 'first':
        return _run_stage1()
    if mode == 'second':
        return _run_stage2()
    return _run_repair()


if __name__ == '__main__':
    raise SystemExit(main())
