"""Command line interface."""

from __future__ import annotations

import argparse
from pathlib import Path

from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.backup.regen import regen_backup_from_dedup
from psi_export_rebuilder.backup.regen_tree import regen_backup_from_tree
from psi_export_rebuilder.dedup.restore import restore_dedup_tree
from psi_export_rebuilder.dedup.run import dedup_tree
from psi_export_rebuilder.indexing.index_manifest import build_hades_manifest
from psi_export_rebuilder.indexing.scan import scan_user_export
from psi_export_rebuilder.linking.row_to_measurement import link_analysis_rows
from psi_export_rebuilder.mapping.equivalence import build_mapping
from psi_export_rebuilder.metadata.canonical_registry import materialize_registry_source
from psi_export_rebuilder.packaging.bundle import build_metadata_bundle, build_metadata_review_bundle
from psi_export_rebuilder.packaging.finalize import cleanup_hades_tree, compress_hades_tree, decompress_hades_tree
from psi_export_rebuilder.qc.completeness import qc_completeness_hades
from psi_export_rebuilder.qc.convert_report import qc_convert_report_consistency
from psi_export_rebuilder.qc.mapping_integrity import qc_mapping_completeness
from psi_export_rebuilder.qc.round_consistency import qc_round_consistency_hades
from psi_export_rebuilder.qc.table_values import analyze_csv_tree
from psi_export_rebuilder.qc.technical_validation_report import build_technical_validation_report
from psi_export_rebuilder.rocrate.wrapper import write_rocrate_wrapper
from psi_export_rebuilder.qc.transform_hashes import qc_transforms
from psi_export_rebuilder.transforms.png_to_jxl import JxlToolchain, convert_tree
from psi_export_rebuilder.transforms.tif_chunk import chunk_tiffs
from psi_export_rebuilder.transforms.xlsx_to_csv import convert_tables_tree


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='psi-rebuild', description='PSI export rebuilder')
    sub = p.add_subparsers(dest='cmd', required=True)

    p_scan = sub.add_parser('scan', help='Scan a PSI user export and write a scan report')
    p_scan.add_argument('--user-export', required=True, help='Root folder of the PSI user export')
    p_scan.add_argument('--out', required=True, help='Output folder for scan report')
    p_scan.add_argument('--remove-empty', action='store_true', help='Remove empty sensor dirs / empty tables')
    p_scan.set_defaults(func=cmd_scan)

    p_map = sub.add_parser('map', help='Build backup<->user mapping via hashes')
    p_map.add_argument('--user-export', required=True)
    p_map.add_argument('--backup-export', required=True, help='Root of internal backup export')
    p_map.add_argument('--out', required=True)
    p_map.add_argument('--algo', default='sha256', help='sha256 (default) or blake3 for speed')
    p_map.set_defaults(func=cmd_map)

    p_transform = sub.add_parser('transform', help='Run lossless transforms (TIFF chunking, PNG->JXL, XLSX->CSV)')
    p_transform.add_argument('--user-export', required=True)
    p_transform.add_argument('--out', required=True)
    p_transform.add_argument('--tif-chunk', action='store_true', help='Chunk *_Original.tif into a chunk store')
    p_transform.add_argument('--png-jxl-dir', action='append', default=[], help='Directory to convert PNG->lossless JXL (recursive). Can be passed multiple times.')
    p_transform.add_argument('--xlsx-csv', action='store_true', help='Convert XLSX tables to CSV')
    p_transform.add_argument('--jxl-encode', default='cjxl', help='Path to cjxl')
    p_transform.add_argument('--jxl-decode', default='djxl', help='Path to djxl')
    p_transform.add_argument('--ffmpeg', default='ffmpeg', help='Path to ffmpeg (for validation)')
    p_transform.add_argument('--validate-jxl-sample', type=int, default=0)
    p_transform.set_defaults(func=cmd_transform)

    p_meta_init = sub.add_parser('metadata-init', help='Stage 1: generate metadata review templates')
    p_meta_init.add_argument('--user-export', required=True, help='Root folder of the PSI user export')
    p_meta_init.add_argument('--out', required=True, help='Output folder for review templates')
    p_meta_init.add_argument('--dataset-id', default='', help='Optional prefill for bundle dataset ID')
    p_meta_init.add_argument('--title', default='', help='Optional prefill for bundle title')
    p_meta_init.add_argument('--version', default='0.0.1', help='Optional prefill for bundle version (default: 0.0.1)')
    p_meta_init.set_defaults(func=cmd_metadata_init)

    p_meta_build = sub.add_parser('metadata-build', help='Stage 2: build metadata artifacts from reviewed templates')
    p_meta_build.add_argument('--user-export', required=True, help='Root folder of the PSI user export')
    p_meta_build.add_argument('--registry-root', required=True, help='Local root folder of the canonical HADES variable registry repo, or a git URL')
    p_meta_build.add_argument('--registry-ref', default='', help='Optional git branch/tag/commit when --registry-root is a remote git URL')
    p_meta_build.add_argument('--dataset-metadata', required=True, help='Filled dataset_metadata_template.json from `psi-rebuild metadata-init`')
    p_meta_build.add_argument('--out', required=True, help='Output folder for metadata artifacts')
    p_meta_build.add_argument('--manifest', default='', help='Optional manifest.jsonl from `psi-rebuild index`')
    p_meta_build.add_argument('--external-metadata', default='', help='Optional filled external metadata CSV')
    p_meta_build.add_argument('--trayprofiles-review', default='', help='Optional reviewed trayprofiles_review.csv')
    p_meta_build.add_argument('--mapping-dir', default='', help='Optional mapping output dir from `psi-rebuild map`')
    p_meta_build.add_argument('--qc-dir', default='', help='Optional QC output dir from `psi-rebuild qc`')
    p_meta_build.set_defaults(func=cmd_metadata_build)


    p_tv = sub.add_parser('technical-validation-report', help='Write a release-level package validation report')
    p_tv.add_argument('--out-root', required=True, help='Dataset product root containing qc/ outputs')
    p_tv.add_argument('--out-json', required=True, help='Path to write the machine-readable release-validation JSON')
    p_tv.add_argument('--out-md', default='', help='Optional path to write the human-readable release-validation Markdown')
    p_tv.set_defaults(func=cmd_technical_validation_report)
    p_ro = sub.add_parser('ro-crate-wrap', help='Generate a lightweight RO-Crate wrapper for a dataset root')
    p_ro.add_argument('--dataset-root', required=True, help='Dataset product root')
    p_ro.add_argument('--out-dir', default='', help='Optional auxiliary output directory for preview and notes (default: <dataset-root>/ro_crate)')
    p_ro.set_defaults(func=cmd_rocrate_wrap)
    p_qc = sub.add_parser('qc', help='Run mechanical QC (completeness + table checks)')
    p_qc.add_argument('--user-export', required=True)
    p_qc.add_argument('--out', required=True)
    p_qc.add_argument('--csv-root', default='', help='Optional CSV root (from transform --xlsx-csv) for table checks')
    p_qc.add_argument('--mapping-dir', default='', help='Optional mapping output dir (from `psi-rebuild map`) to QC mapping completeness')
    p_qc.add_argument('--tif-chunk-index', default='', help='Optional TIFF chunk store index.jsonl for transform QC')
    p_qc.add_argument('--validate-tif-sample', type=int, default=0, help='If provided, recompute TIFF pixel hashes for N samples to validate chunking')
    p_qc.add_argument('--png-jxl-log', action='append', default=[], help='Optional PNG->JXL conversion log jsonl (can pass multiple) for transform QC')
    p_qc.add_argument('--round-check', action='store_true', help='Check round consistency between Analysis tables and Measurement filenames')
    p_qc.set_defaults(func=cmd_qc)

    p_dedup = sub.add_parser('dedup', help='Deduplicate a tree in-place and write a restore manifest')
    p_dedup.add_argument('--source-root', required=True)
    p_dedup.add_argument('--out', required=True, help='Directory to write dedup manifest/report files')
    p_dedup.add_argument('--algo', default='sha256')
    p_dedup.add_argument('--keep-k', type=int, default=2, help='For duplicate groups with size > keep-k, keep the first keep-k copies and remove the rest.')
    p_dedup.set_defaults(func=cmd_dedup)

    p_restore = sub.add_parser('dedup-restore', help='Materialize a full tree from a deduplicated tree + restore manifest')
    p_restore.add_argument('--dedup-root', required=True)
    p_restore.add_argument('--restore-root', required=True)
    p_restore.add_argument('--mode', default='auto', choices=['auto', 'hardlink', 'symlink', 'copy'])
    p_restore.set_defaults(func=cmd_dedup_restore)

    p_index = sub.add_parser('index', help='Build a lightweight manifest.jsonl + tray profile index')
    p_index.add_argument('--user-export', required=True, help='Root folder of the PSI user export')
    p_index.add_argument('--out', required=True, help='Output folder for manifest/index')
    p_index.add_argument('--include-parameter-images', action='store_true', help='Include Analysis/ParameterImages')
    p_index.set_defaults(func=cmd_index)

    p_link = sub.add_parser('link', help='Link Analysis table rows to Measurement files (HADES)')
    p_link.add_argument('--user-export', required=True)
    p_link.add_argument('--out', required=True)
    p_link.add_argument('--include-header-only-tables', action='store_true', help='Include header-only analysis tables in output')
    p_link.set_defaults(func=cmd_link)

    p_regen = sub.add_parser('regen-backup', help='Regenerate a PSI internal backup from a deduplicated tree or product root')
    p_regen.add_argument('--original-backup', required=True, help='Original internal backup root (must contain convertReport.xml)')
    p_regen.add_argument('--dedup-root', required=True, help='Deduplicated product root or dedup manifest directory')
    p_regen.add_argument('--mapping-json', required=True, help='mapping.json from `psi-rebuild map`')
    p_regen.add_argument('--out-backup', required=True, help='Output backup folder to create')
    p_regen.add_argument('--link-mode', default='copy', choices=['copy', 'hardlink', 'symlink'])
    p_regen.add_argument('--qc-out', default='', help='Optional directory to write qc_convert_report_consistency.json')
    p_regen.set_defaults(func=cmd_regen_backup)

    p_regen_tree = sub.add_parser('regen-backup-tree', help='Regenerate internal backup from a decompressed dataset tree')
    p_regen_tree.add_argument('--original-backup', required=True)
    p_regen_tree.add_argument('--source-tree', required=True)
    p_regen_tree.add_argument('--mapping-json', required=True)
    p_regen_tree.add_argument('--out-backup', required=True)
    p_regen_tree.add_argument('--link-mode', default='copy', choices=['copy', 'hardlink', 'symlink'])
    p_regen_tree.add_argument('--qc-out', default='')
    p_regen_tree.set_defaults(func=cmd_regen_backup_tree)

    p_qc_cr = sub.add_parser('qc-convert-report', help='QC convertReport.xml against a BackupedFiles folder')
    p_qc_cr.add_argument('--convert-report', required=True, help='Path to convertReport.xml')
    p_qc_cr.add_argument('--backupedfiles', default='', help='Optional BackupedFiles directory to check')
    p_qc_cr.add_argument('--out', required=True, help='Output JSON path')
    p_qc_cr.set_defaults(func=cmd_qc_convert_report)

    p_finalize = sub.add_parser('finalize-tree', help='Cleanup + compress a HADES tree for distribution')
    p_finalize.add_argument('--user-export', required=True)
    p_finalize.add_argument('--tif-chunk', action='store_true', help='Chunk ROOT *_Original.tif files before compression')
    p_finalize.add_argument('--fc-fimg-chunk', action='store_true', help='Chunk FC Analysis/ParameterImages .fimg files into a chunk store')
    p_finalize.add_argument('--vnir-bil-chunk', action='store_true', help='Chunk VNIR Measurement .bil/.hdr files into a chunk store')
    p_finalize.add_argument('--chunk-prefilter', default='shuffle', choices=['none','shuffle','delta','delta+shuffle'])
    p_finalize.add_argument('--fc-fimg-prefilter', default='shuffle', choices=['none','shuffle','delta','delta+shuffle'])
    p_finalize.add_argument('--vnir-bil-prefilter', default='shuffle', choices=['none','shuffle','delta','delta+shuffle'])
    p_finalize.add_argument('--zstd-level', type=int, default=18)
    p_finalize.add_argument('--zstd-threads', type=int, default=1)
    p_finalize.add_argument('--max-mem-mb', type=int, default=None)
    p_finalize.add_argument('--verbose', type=int, default=1)
    p_finalize.set_defaults(func=cmd_finalize_tree)

    p_decompress = sub.add_parser('decompress-tree', help='Extract .tar/.tar.zst archives in a packaged HADES tree')
    p_decompress.add_argument('--user-export', required=True)
    p_decompress.add_argument('--remove-archives', action='store_true')
    p_decompress.add_argument('--verbose', type=int, default=1)
    p_decompress.set_defaults(func=cmd_decompress_tree)

    return p


def cmd_scan(args: argparse.Namespace) -> int:
    user_export = Path(args.user_export)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    adapter = HadesAdapter(user_export)
    report = scan_user_export(adapter=adapter, out_dir=out, remove_empty=bool(args.remove_empty))
    print(f'Wrote: {report}')
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    out = build_hades_manifest(Path(args.user_export), Path(args.out), include_parameter_images=bool(args.include_parameter_images))
    print('Index complete.')
    for k, v in out.items():
        print(f'  {k}: {v}')
    return 0


def cmd_map(args: argparse.Namespace) -> int:
    res = build_mapping(user_export_root=Path(args.user_export), backup_root=Path(args.backup_export), out_dir=Path(args.out), algo=str(args.algo))
    print('Mapping complete.')
    for k, v in res.items():
        print(f'  {k}: {v}')
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    res = link_analysis_rows(user_export_root=Path(args.user_export), out_dir=out, include_header_only_tables=bool(args.include_header_only_tables))
    print('Linking complete.')
    for k, v in res.items():
        print(f'  {k}: {v}')
    return 0


def cmd_transform(args: argparse.Namespace) -> int:
    user_export = Path(args.user_export)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.tif_chunk:
        chunk_root = out / 'tif_chunk_store'
        idx = chunk_tiffs(user_root=user_export, chunk_root=chunk_root)
        print(f'TIFF chunking done. index: {idx}')
    if args.xlsx_csv:
        res = convert_tables_tree(user_export, out / 'tables')
        print(f"XLSX->CSV done. csv_root={res['csv_root']}")
    if args.png_jxl_dir:
        tool = JxlToolchain(cjxl=args.jxl_encode, djxl=args.jxl_decode, ffmpeg=args.ffmpeg)
        for d in args.png_jxl_dir:
            src = Path(d)
            if not src.is_absolute():
                src = user_export / src
            if not src.exists():
                raise SystemExit(f'PNG->JXL source dir does not exist: {src}')
            try:
                rel = src.relative_to(user_export).as_posix()
            except Exception:
                rel = src.name
            out_jxl_root = out / 'png_jxl' / rel.replace('/', '_')
            log_jsonl = out / 'png_jxl_logs' / (rel.replace('/', '_') + '.jsonl')
            rep = convert_tree(input_root=src, out_root=out_jxl_root, tool=tool, validate_sample=int(args.validate_jxl_sample), log_jsonl=log_jsonl)
            rep_path = out / 'png_jxl_reports' / (rel.replace('/', '_') + '.json')
            rep_path.parent.mkdir(parents=True, exist_ok=True)
            rep_path.write_text(__import__('json').dumps(rep, indent=2), encoding='utf-8')
        print('PNG->JXL conversion done.')
    return 0




def cmd_technical_validation_report(args: argparse.Namespace) -> int:
    out_md = Path(args.out_md) if args.out_md else None
    p = build_technical_validation_report(out_root=Path(args.out_root), out_json=Path(args.out_json), out_md=out_md)
    print(f'Wrote: {p}')
    if out_md is not None:
        print(f'Wrote: {out_md}')
    return 0



def cmd_rocrate_wrap(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir) if args.out_dir else None
    rep = write_rocrate_wrapper(dataset_root=Path(args.dataset_root), out_dir=out_dir)
    print('RO-Crate wrapper generated.')
    for k, v in rep.items():
        print(f'  {k}: {v}')
    return 0

def cmd_qc(args: argparse.Namespace) -> int:
    user_export = Path(args.user_export)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    print(f'QC completeness: {qc_completeness_hades(user_export, out / "qc_completeness.json")}')
    if args.round_check:
        print(f'QC round consistency: {qc_round_consistency_hades(user_export, out / "qc_round_consistency.json")}')
    if args.csv_root:
        csv_root = Path(args.csv_root)
        if csv_root.exists():
            print(f'QC table values: {analyze_csv_tree(csv_root, out / "qc_table_values.json")}')
    if args.mapping_dir:
        print(f'QC mapping integrity: {qc_mapping_completeness(Path(args.mapping_dir), out / "qc_mapping_integrity.json")}')
    if args.tif_chunk_index or args.png_jxl_log:
        tif_idx = Path(args.tif_chunk_index) if args.tif_chunk_index else None
        print(f'QC transform hashes: {qc_transforms(out_path=out / "qc_transform_hashes.json", tif_chunk_index=tif_idx, png_jxl_logs=[Path(x) for x in args.png_jxl_log] if args.png_jxl_log else None, user_export_root=user_export, validate_tif_sample=int(args.validate_tif_sample))}')
    return 0


def cmd_dedup(args: argparse.Namespace) -> int:
    res = dedup_tree(Path(args.source_root), Path(args.out), algo=str(args.algo), keep_k=int(args.keep_k))
    print('In-place dedup complete.')
    for k, v in res.items():
        print(f'  {k}: {v}')
    return 0


def cmd_dedup_restore(args: argparse.Namespace) -> int:
    rep = restore_dedup_tree(dedup_root=Path(args.dedup_root), restore_root=Path(args.restore_root), mode=str(args.mode))
    print(f'Dedup restore report: {rep}')
    return 0


def cmd_regen_backup(args: argparse.Namespace) -> int:
    original_backup = Path(args.original_backup)
    dedup_root = Path(args.dedup_root)
    mapping_json = Path(args.mapping_json)
    out_backup = Path(args.out_backup)
    qc_out = Path(args.qc_out) if args.qc_out else None
    rep = regen_backup_from_dedup(original_backup_root=original_backup, dedup_root=dedup_root, mapping_json=mapping_json, out_backup_root=out_backup, link_mode=str(args.link_mode), qc_out_dir=qc_out)
    print(f'Regen complete. Report: {rep}')
    print(f'QC convert report consistency: {(qc_out or out_backup) / "qc_convert_report_consistency.json"}')
    return 0


def cmd_regen_backup_tree(args: argparse.Namespace) -> int:
    qc_out = Path(args.qc_out) if args.qc_out else None
    rep = regen_backup_from_tree(original_backup_root=Path(args.original_backup), source_tree_root=Path(args.source_tree), mapping_json=Path(args.mapping_json), out_backup_root=Path(args.out_backup), link_mode=str(args.link_mode), qc_out_dir=qc_out)
    print(f'Regen complete. Report: {rep}')
    print(f'QC convert report consistency: {(qc_out or Path(args.out_backup)) / "qc_convert_report_consistency.json"}')
    return 0


def cmd_qc_convert_report(args: argparse.Namespace) -> int:
    p = qc_convert_report_consistency(convert_report_xml=Path(args.convert_report), backupedfiles_dir=Path(args.backupedfiles) if args.backupedfiles else None, out_path=Path(args.out))
    print(f'Wrote: {p}')
    return 0


def cmd_metadata_init(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    res = build_metadata_review_bundle(user_export_root=Path(args.user_export), out_dir=out_dir, dataset_id=(args.dataset_id or None), title=(args.title or None), version=args.version)
    print('Metadata review init complete.')
    for k, v in res.items():
        print(f'  {k}: {v}')
    return 0


def cmd_metadata_build(args: argparse.Namespace) -> int:
    user_export = Path(args.user_export)
    registry_root = args.registry_root
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = Path(args.manifest) if args.manifest else None
    external = Path(args.external_metadata) if args.external_metadata else None
    tray_review = Path(args.trayprofiles_review) if args.trayprofiles_review else None
    mapping_dir = Path(args.mapping_dir) if args.mapping_dir else None
    qc_dir = Path(args.qc_dir) if args.qc_dir else None
    res = build_metadata_bundle(user_export_root=user_export, registry_root=registry_root, dataset_metadata_json=Path(args.dataset_metadata), registry_ref=(args.registry_ref or None), out_dir=out, external_metadata_csv=external, trayprofiles_review_csv=tray_review, manifest_path=manifest, mapping_dir=mapping_dir, qc_dir=qc_dir)
    print('Metadata build complete.')
    for k, v in res.items():
        print(f'  {k}: {v}')
    return 0


def cmd_finalize_tree(args: argparse.Namespace) -> int:
    cleanup = cleanup_hades_tree(
        Path(args.user_export),
        tif_chunk=bool(args.tif_chunk),
        fc_fimg_chunk=bool(getattr(args, 'fc_fimg_chunk', False)),
        vnir_bil_chunk=bool(getattr(args, 'vnir_bil_chunk', False)),
        chunk_prefilter=str(getattr(args, 'chunk_prefilter', 'shuffle')),
        fc_fimg_prefilter=str(getattr(args, 'fc_fimg_prefilter', 'shuffle')),
        vnir_bil_prefilter=str(getattr(args, 'vnir_bil_prefilter', 'shuffle')),
        verbose=int(getattr(args, 'verbose', 1)),
    )
    compression = compress_hades_tree(Path(args.user_export), zstd_level=int(args.zstd_level), zstd_threads=int(args.zstd_threads), max_mem_mb=getattr(args, 'max_mem_mb', None), verbose=int(getattr(args, 'verbose', 1)))
    print(f'Cleanup report: {cleanup}')
    print(f'Compression report: {compression}')
    return 0


def cmd_decompress_tree(args: argparse.Namespace) -> int:
    rep = decompress_hades_tree(Path(args.user_export), remove_archives=bool(args.remove_archives), verbose=int(getattr(args, 'verbose', 1)))
    print(f'Decompression report: {rep}')
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    raise SystemExit(main())
