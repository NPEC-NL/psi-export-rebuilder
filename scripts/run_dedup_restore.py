#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from psi_export_rebuilder.dedup.restore import restore_dedup_tree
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


def ask_choice(prompt: str, options: list[str], default: str) -> str:
    value = input(f"{prompt} {options} [{default}]: ").strip() or default
    if value not in options:
        raise SystemExit(f'Invalid choice: {value}')
    return value


def main() -> int:
    print('Restore full logical dataset from deduplicated dataset tree + manifest')
    dedup_root = ask_path('Dataset product root (or reports/dedup directory)', str((Path.cwd() / 'hades_dataset_product').resolve()))
    restore_root = ask_path('Restore output directory', str((Path.cwd() / 'restored_dataset').resolve()))
    mode = ask_choice('Restore mode', ['auto', 'hardlink', 'symlink', 'copy'], 'auto')

    report = RunReportBuilder(
        'run_dedup_restore',
        restore_root.parent / 'reports',
        inputs={'dedup_root': str(dedup_root), 'restore_root': str(restore_root)},
        settings={'mode': mode},
    )
    with report.step('restore_dedup_tree', dedup_root=describe_path(dedup_root)) as details:
        rep = restore_dedup_tree(dedup_root=dedup_root, restore_root=restore_root, mode=mode)
        details['restore_report'] = describe_path(rep)
        details['restore_root'] = describe_path(restore_root)
        print(f'Dedup restore report: {rep}')
    report.add_path_output('restore_root', restore_root)
    paths = report.finish(status='ok')
    print('Run report written:')
    for k, v in paths.items():
        print(f'  {k}: {v}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
