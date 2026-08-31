from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return None
    return value if isinstance(value, dict) else None


def _status(*, available: bool, warnings: int = 0, failures: int = 0) -> str:
    if not available:
        return 'not_run'
    if failures > 0:
        return 'failed'
    if warnings > 0:
        return 'warning'
    return 'completed_no_reported_exceptions'


def build_technical_validation_report(
    *, out_root: Path, out_json: Path, out_md: Path | None = None
) -> Path:
    """Summarize release-level validation already produced by the rebuilder.

    Despite the historical function name, this report is intentionally limited to
    package, mapping, transform, table and identifier validation. It does not claim
    downstream repeatability, biological signal quality, segmentation accuracy or
    cross-sensor registration accuracy.
    """
    out_root = Path(out_root)
    qc_dir = out_root / 'qc'

    completeness = _load_json(qc_dir / 'qc_completeness.json')
    linkage = _load_json(qc_dir / 'qc_round_consistency.json')
    mapping = _load_json(qc_dir / 'qc_mapping_integrity.json')
    table_values = _load_json(qc_dir / 'qc_table_values.json')
    transforms = _load_json(qc_dir / 'qc_transform_hashes.json')

    analysis_tables = (completeness or {}).get('analysis_tables', []) or []
    table_read_errors = [row for row in analysis_tables if row.get('read_error')]
    header_only_tables = [row for row in analysis_tables if row.get('header_only')]

    unresolved_links = int((linkage or {}).get('missing_measurement_count', 0) or 0)
    timestamp_discrepancies = int((linkage or {}).get('timestamp_mismatch_count', 0) or 0)

    mapping_errors = 0
    if mapping:
        mapping_errors += int(bool(mapping.get('mapping_summary_error')))
        mapping_errors += int(bool(mapping.get('equivalence_read_error')))
        mapping_errors += int(bool(mapping.get('mapping_json_error')))

    table_reports = (table_values or {}).get('tables', []) or []
    table_schema_warnings = 0
    numeric_parse_warnings = 0
    for row in table_reports:
        table_schema_warnings += len(row.get('missing_base_columns', []) or [])
        table_schema_warnings += len(row.get('missing_trayprofiles_columns', []) or [])
        numeric_parse_warnings += len(row.get('numeric_parse_summary', {}) or {})

    transform_failures = 0
    transform_warnings = 0
    if transforms:
        tif_validation = transforms.get('tif_chunk_validation') or {}
        transform_failures += int(tif_validation.get('mismatch_count', 0) or 0)
        transform_warnings += len(tif_validation.get('mismatches', []) or []) - transform_failures
        for row in transforms.get('png_jxl', []) or []:
            transform_failures += int(row.get('failed', 0) or 0)
            transform_failures += int(row.get('pixel_hash_mismatched', 0) or 0)

    report: dict[str, Any] = {
        'scope': 'release_level_technical_validation',
        'out_root': str(out_root),
        'scope_note': (
            'This report summarizes package integrity and record linkage. It does '
            'not assess downstream biological repeatability, segmentation, signal-to-noise '
            'or cross-sensor alignment.'
        ),
        'observed_inventory': {
            'status': _status(
                available=completeness is not None,
                warnings=len(table_read_errors),
            ),
            'schedule_completeness_assessed': (completeness or {}).get(
                'schedule_completeness_assessed', False
            ),
            'measurement_summary': (completeness or {}).get('measurement_summary', {}),
            'trayprofiles_plate_count': (completeness or {}).get('trayprofiles_plate_count'),
            'trayprofiles_total_plants': (completeness or {}).get('trayprofiles_total_plants'),
            'table_read_error_count': len(table_read_errors),
            'header_only_table_count': len(header_only_tables),
            'header_only_tables': [row.get('path') for row in header_only_tables],
        },
        'table_to_measurement_references': {
            'status': _status(
                available=linkage is not None,
                warnings=unresolved_links + timestamp_discrepancies,
            ),
            'analysis_rows_scanned': (linkage or {}).get('analysis_rows_scanned'),
            'unresolved_reference_count': unresolved_links,
            'timestamp_discrepancy_count': timestamp_discrepancies,
            'interpretation': (
                'Referential-integrity check only; it does not infer whether the '
                'experimental acquisition schedule was complete.'
            ),
        },
        'mapping_integrity': {
            'status': _status(available=mapping is not None, failures=mapping_errors),
            'summary': (mapping or {}).get('mapping_summary', {}),
            'equivalence_rows': (mapping or {}).get('equivalence_rows'),
            'report_errors': mapping_errors,
        },
        'table_structure_and_values': {
            'status': _status(
                available=table_values is not None,
                warnings=table_schema_warnings + numeric_parse_warnings,
            ),
            'tables_scanned': len(table_reports),
            'missing_required_column_count': table_schema_warnings,
            'columns_with_numeric_parse_warnings': numeric_parse_warnings,
        },
        'transform_hash_validation': {
            'status': _status(
                available=transforms is not None,
                warnings=max(transform_warnings, 0),
                failures=transform_failures,
            ),
            'summary': transforms or {},
            'failure_count': transform_failures,
        },
        'not_assessed_here': [
            'biological or instrument repeatability',
            'root segmentation accuracy',
            'fluorescence signal quality',
            'ROOT-to-FC registration accuracy',
            'ROOT-to-VNIR registration accuracy',
            'hyperspectral biological interpretation',
        ],
    }

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')

    if out_md is not None:
        lines = [
            '# Release-level technical validation',
            '',
            f'Output root: `{out_root}`',
            '',
            report['scope_note'],
            '',
            '## Observed inventory',
            f"Status: **{report['observed_inventory']['status']}**",
            f"Schedule completeness assessed: {report['observed_inventory']['schedule_completeness_assessed']}",
            f"Table read errors: {report['observed_inventory']['table_read_error_count']}",
            f"Header-only vendor tables: {report['observed_inventory']['header_only_table_count']}",
            '',
            '## Table-to-measurement references',
            f"Status: **{report['table_to_measurement_references']['status']}**",
            f"Unresolved references: {report['table_to_measurement_references']['unresolved_reference_count']}",
            f"Timestamp discrepancies: {report['table_to_measurement_references']['timestamp_discrepancy_count']}",
            '',
            '## Mapping integrity',
            f"Status: **{report['mapping_integrity']['status']}**",
            '',
            '## Table structure and value parsing',
            f"Status: **{report['table_structure_and_values']['status']}**",
            f"Tables scanned: {report['table_structure_and_values']['tables_scanned']}",
            '',
            '## Transform hash validation',
            f"Status: **{report['transform_hash_validation']['status']}**",
            f"Reported failures: {report['transform_hash_validation']['failure_count']}",
            '',
            '## Outside this report',
        ]
        lines.extend(f'- {item}' for item in report['not_assessed_here'])
        lines.append('')
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text('\n'.join(lines), encoding='utf-8')

    return out_json
