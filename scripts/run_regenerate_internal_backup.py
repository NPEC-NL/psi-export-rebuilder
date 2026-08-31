#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path
import hashlib

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import shutil
import tempfile

from psi_export_rebuilder.packaging.finalize import decompress_hades_tree, restore_root_measurements_from_chunkstores, restore_binary_measurements_from_chunkstores
from psi_export_rebuilder.backup.regen_tree import regen_backup_from_tree
from psi_export_rebuilder.reporting.run_report import RunReportBuilder, describe_path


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


def ask_int(prompt: str, default: int) -> int:
    value = input(f'{prompt} [{default}]: ').strip() or str(default)
    return int(value)


def ask_choice(prompt: str, options: list[str], default: str) -> str:
    value = input(f"{prompt} {options} [{default}]: ").strip() or default
    if value not in options:
        raise SystemExit(f'Invalid choice: {value}')
    return value


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    print('Regenerate internal backup from final packaged dataset')
    product_root = ask_path('Final dataset product root', str((Path.cwd() / 'hades_dataset_product').resolve()))
    convert_report_xml = ask_path('Trusted convertReport.xml path')
    trusted_mapping_json = ask_path('Trusted mapping.json path')
    out_backup = ask_path('Output regenerated backup directory', str((Path.cwd() / 'regen_backup').resolve()))
    link_mode = ask_choice('Backup materialization mode', ['copy', 'hardlink', 'symlink'], 'copy')
    verbose = ask_int('Verbose level (0=quiet, 1=normal, 2=chatty)', 1)

    data_root = product_root / 'data'
    product_mapping_json = product_root / 'mapping' / 'mapping.json'
    if not data_root.exists():
        raise SystemExit(f'Missing packaged data tree: {data_root}')
    if not convert_report_xml.exists():
        raise SystemExit(f'Missing trusted convertReport.xml: {convert_report_xml}')
    if not trusted_mapping_json.exists():
        raise SystemExit(f'Missing trusted mapping.json: {trusted_mapping_json}')
    mapping_hash_match = None
    if product_mapping_json.exists():
        mapping_hash_match = (_sha256(product_mapping_json) == _sha256(trusted_mapping_json))
        if not mapping_hash_match:
            raise SystemExit('Trusted mapping.json does not match the dataset mapping.json. Refusing to regenerate backup.')

    report = RunReportBuilder(
        'run_regenerate_internal_backup',
        product_root / 'reports',
        inputs={'product_root': str(product_root), 'convert_report_xml': str(convert_report_xml), 'trusted_mapping_json': str(trusted_mapping_json), 'out_backup': str(out_backup)},
        settings={'link_mode': link_mode, 'verbose': verbose, 'mapping_hash_match': mapping_hash_match},
    )

    tmp_parent = product_root / '_tmp'
    tmp_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(tmp_parent)) as tmpd:
        tmp_data = Path(tmpd) / 'data'
        with report.step('copy_packaged_tree', source=describe_path(data_root)) as details:
            shutil.copytree(data_root, tmp_data)
            details['tmp_data'] = describe_path(tmp_data)
        print('Decompressing packaged dataset tree...')
        with report.step('decompress_tree') as details:
            decompress_hades_tree(tmp_data, remove_archives=False, verbose=verbose)
            details['tmp_data'] = describe_path(tmp_data)
        print('Restoring ROOT TIFFs from chunk stores (if present)...')
        with report.step('restore_root_chunkstores') as details:
            rep1 = restore_root_measurements_from_chunkstores(tmp_data, overwrite=False, verbose=verbose)
            details['restore_report'] = describe_path(rep1)
        print('Restoring FC/VNIR chunk-stored files (if present, including shuffle/delta-prefiltered stores)...')
        with report.step('restore_binary_chunkstores') as details:
            rep2 = restore_binary_measurements_from_chunkstores(tmp_data, overwrite=False, verbose=verbose)
            details['restore_report'] = describe_path(rep2)
        with report.step('regen_backup') as details:
            rep = regen_backup_from_tree(
                convert_report_xml=convert_report_xml,
                source_tree_root=tmp_data,
                mapping_json=trusted_mapping_json,
                out_backup_root=out_backup,
                link_mode=link_mode,
                dedup_manifest_dir=(product_root / 'reports' / 'dedup') if (product_root / 'reports' / 'dedup' / 'dedup_map.tsv').exists() else None,
            )
            details['regen_report'] = describe_path(rep)
            details['out_backup'] = describe_path(out_backup)
            print(f'Regenerated backup report: {rep}')

    report.add_path_output('out_backup', out_backup)
    paths = report.finish(status='ok')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
