#!/usr/bin/env python3
"""B: regenerate a backup from packaged, repository, restored or raw input."""
from __future__ import annotations
import argparse
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from psi_export_rebuilder.backup.workflow import regenerate_product, read_backup_resume
from psi_export_rebuilder.packaging.restore_plain import RestoreError
from psi_export_rebuilder.packaging.storage import estimate_space


def _path(value: str) -> Path:
    value = value.strip().strip('"').strip("'")
    if not value:
        raise argparse.ArgumentTypeError('A path is required')
    return Path(value).expanduser()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--product-root', type=_path)
    parser.add_argument('--convert-report', type=_path, help='Trusted convertReport.xml')
    parser.add_argument('--mapping', type=_path, help='Trusted mapping.json')
    parser.add_argument('--output-root', type=_path, help='New backup output; source is never changed')
    parser.add_argument('--resume-staging', '--resume', type=_path, help='Resume an exact managed B .partial directory')
    parser.add_argument('--keep-prepared', action=argparse.BooleanOptionalAction, default=None,
                        help='Retain an additional plain product; default: backup only')
    parser.add_argument('--prepared-output', type=_path, help='Retained plain directory on the output volume')
    parser.add_argument('--discard-on-failure', action='store_true', help='Remove this run\'s failed stage instead of retaining it for resume')
    parser.add_argument('--allow-low-space', action='store_true', help='Explicitly accept a low-disk-space warning')
    parser.add_argument('--dry-run', action='store_true', help='Read inputs and show storage estimate without writing')
    parser.add_argument('--quiet', action='store_true')
    args = parser.parse_args(argv)
    interactive = sys.stdin.isatty()
    try:
        if args.resume_staging:
            saved = read_backup_resume(args.resume_staging)['identity']
            for field, key in (('product_root','source'), ('output_root','destination'),
                               ('convert_report','convert_report'), ('mapping','mapping'),
                               ('prepared_output','prepared_output')):
                if getattr(args, field) is None and saved.get(key):
                    setattr(args, field, Path(saved[key]))
            if args.keep_prepared is None:
                args.keep_prepared = saved['keep_prepared']
        if interactive:
            print('B) Regenerate an internal backup; the source product remains unchanged')
        for field, label in (('product_root','Input product or raw export root'),
                             ('convert_report','Trusted convertReport.xml'), ('mapping','Trusted mapping.json'),
                             ('output_root','New regenerated backup directory')):
            if getattr(args, field) is None:
                if not interactive:
                    parser.error(f'--{field.replace("_", "-")} is required')
                setattr(args, field, _path(input(label + ': ')))
        if args.keep_prepared is None:
            args.keep_prepared = (input('Also keep a separate restored plain product? [y/N]: ').strip().lower() in {'y','yes'}
                                  if interactive and not args.dry_run else False)
        if interactive and not args.dry_run and not args.discard_on_failure:
            args.discard_on_failure = input('Keep unfinished work for resume if the run fails? [Y/n]: ').strip().lower() in {'n','no'}
        if args.dry_run:
            import json
            from psi_export_rebuilder.backup.workflow import _trusted_inputs
            from psi_export_rebuilder.packaging.restore_plain import inspect_product
            _, fanout, _ = _trusted_inputs(args.product_root.resolve(), args.convert_report.resolve(), args.mapping.resolve())
            print(json.dumps({'inspection': inspect_product(args.product_root),
                              'space_plan': estimate_space(args.product_root, args.output_root, task='backup',
                                                           keep_prepared=args.keep_prepared, stage=args.resume_staging,
                                                           backup_fanout=fanout)}, indent=2))
            return 0
        report = regenerate_product(args.product_root, args.convert_report, args.mapping, args.output_root,
                                    keep_prepared=args.keep_prepared, prepared_output=args.prepared_output,
                                    resume_staging=args.resume_staging, discard_on_failure=args.discard_on_failure,
                                    allow_low_space=args.allow_low_space, interactive=interactive,
                                    verbose=0 if args.quiet else 1)
        print(f'Regenerated backup report: {report}')
        return 0
    except KeyboardInterrupt:
        print('Regeneration interrupted. Managed partial work is retained unless --discard-on-failure was selected.', file=sys.stderr)
        return 130
    except (RestoreError, OSError, ValueError, KeyError) as exc:
        print(f'REGENERATION FAILED: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
