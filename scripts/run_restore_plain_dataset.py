#!/usr/bin/env python3
"""C: restore a plain logical dataset or resume an exact managed staging tree."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from psi_export_rebuilder.packaging.restore_plain import (
    RestoreError, find_resumable_stages, inspect_product, read_resume_info, restore_plain_dataset,
)
from psi_export_rebuilder.packaging.storage import estimate_space


def _path(text: str) -> Path:
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1].strip()
    if not text:
        raise argparse.ArgumentTypeError('A path is required')
    return Path(text).expanduser()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--product-root', type=_path, help='Product root with data/ or data.zip and accompanying components')
    parser.add_argument('--output-root', type=_path, help='New disjoint output directory; the developing tree becomes this output')
    parser.add_argument('--resume-staging', '--resume', type=_path, help='Resume the exact managed .partial tree; source/output inferred')
    parser.add_argument('--dry-run', action='store_true', help='Inspect product and disk-space estimate; no writes')
    parser.add_argument('--keep-intermediates', action=argparse.BooleanOptionalAction, default=None,
                        help='Keep inner archives/chunk stores outside data/; default: remove after verification')
    parser.add_argument('--discard-on-failure', action='store_true', help='Delete this run\'s failed stage instead of keeping it for resume')
    parser.add_argument('--allow-low-space', action='store_true', help='Explicitly accept a disk-space warning')
    parser.add_argument('--extra-archive', action='append', default=[], metavar='DATA_RELATIVE_PATH',
                        help='Explicit additional .tar/.tar.zst packaging wrapper (not native acquisition tar)')
    repairs = parser.add_mutually_exclusive_group()
    repairs.add_argument('--repair-existing', action='store_true', default=None,
                         help='Repair invalid planned staged files from retained stores; enabled on resume')
    repairs.add_argument('--no-repair-existing', action='store_false', dest='repair_existing')
    parser.add_argument('--quiet', action='store_true')
    args = parser.parse_args(argv)
    interactive = sys.stdin.isatty()
    try:
        if args.resume_staging:
            info = read_resume_info(args.resume_staging)
            args.product_root = args.product_root or Path(info['source'])
            args.output_root = args.output_root or Path(info['destination'])
            if args.keep_intermediates is None:
                args.keep_intermediates = bool(info.get('keep_intermediates', False))
        if args.product_root is None:
            if not interactive:
                parser.error('--product-root or --resume-staging is required')
            print('C) Restore a plain logical dataset; source package is not modified')
            args.product_root = _path(input('Dataset PRODUCT root (data/ or data.zip and accompanying components): '))
        if args.output_root is None:
            default = args.product_root.resolve().with_name(args.product_root.resolve().name + '_plain')
            if interactive and not args.dry_run:
                args.output_root = _path(input(f'New output directory [{default}]: ').strip() or str(default))
            elif args.dry_run:
                args.output_root = default
            else:
                parser.error('--output-root is required for a new noninteractive restore')
        if interactive and not args.resume_staging and not args.dry_run:
            candidates = find_resumable_stages(args.product_root, args.output_root)
            if candidates:
                for i, candidate in enumerate(candidates, 1):
                    print(f'  {i}: {candidate}')
                choice = input("Resume number, or 'new' for a new output [1]: ").strip() or '1'
                if choice.lower() != 'new':
                    number = int(choice)
                    if number < 1 or number > len(candidates):
                        raise RestoreError('Invalid staging selection')
                    args.resume_staging = candidates[number-1]
                    if args.keep_intermediates is None:
                        args.keep_intermediates = bool(read_resume_info(args.resume_staging).get('keep_intermediates', False))
        if args.keep_intermediates is None:
            args.keep_intermediates = (input('Also retain inner archives and chunk stores in the output? [y/N]: ').strip().lower() in {'y','yes'}
                                       if interactive and not args.dry_run else False)
        if interactive and not args.dry_run and not args.discard_on_failure:
            args.discard_on_failure = input('Keep unfinished work for resume if the run fails? [Y/n]: ').strip().lower() in {'n','no'}
        if args.dry_run:
            value = inspect_product(args.product_root)
            value['space_plan'] = estimate_space(args.product_root, args.output_root,
                                                 keep_intermediates=args.keep_intermediates, stage=args.resume_staging)
            if args.resume_staging:
                value['resume'] = read_resume_info(args.resume_staging)
            print(json.dumps(value, indent=2))
            return 0
        report = restore_plain_dataset(args.product_root, args.output_root,
                                       extra_archives=tuple(args.extra_archive), resume_staging=args.resume_staging,
                                       repair_existing=args.repair_existing, keep_intermediates=args.keep_intermediates,
                                       discard_on_failure=args.discard_on_failure, allow_low_space=args.allow_low_space,
                                       interactive=interactive, verbose=0 if args.quiet else 1)
        print(f'Plain data tree: {report.parents[2] / "data"}')
        print(f'Restore report: {report}')
        return 0
    except KeyboardInterrupt:
        print('Restore interrupted. Managed partial work is retained unless --discard-on-failure was selected.', file=sys.stderr)
        return 130
    except (RestoreError, OSError, ValueError, KeyError) as exc:
        print(f'RESTORE FAILED: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
