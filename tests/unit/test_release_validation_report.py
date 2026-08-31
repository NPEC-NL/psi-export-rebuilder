from __future__ import annotations

import json
from pathlib import Path

from psi_export_rebuilder.qc.completeness import qc_completeness_hades
from psi_export_rebuilder.qc.technical_validation_report import build_technical_validation_report


def test_inventory_does_not_infer_missing_schedule(tmp_path: Path):
    root = tmp_path / 'export'
    measurement = root / 'ROOT1' / 'Measurement'
    measurement.mkdir(parents=True)

    (measurement / '1_1_2026-01-01_10-00-00_plateA_ROOT1_Original.tif').write_bytes(b'a')
    (measurement / '1_2_2026-01-02_10-00-00_plateB_ROOT1_Original.tif').write_bytes(b'b')

    out = tmp_path / 'qc_completeness.json'
    qc_completeness_hades(root, out)
    report = json.loads(out.read_text(encoding='utf-8'))

    assert report['schedule_completeness_assessed'] is False
    assert 'measurement_missing' not in report
    summary = report['measurement_summary']['ROOT1']
    assert summary['observed_plate_round_pairs'] == 2
    assert summary['possible_pairs_within_observed_axes'] == 4
    assert summary['coverage_fraction_within_observed_axes'] == 0.5
    assert 'missing_pairs' not in summary


def test_release_validation_report_excludes_downstream_claims(tmp_path: Path):
    root = tmp_path / 'product'
    qc = root / 'qc'
    qc.mkdir(parents=True)
    (qc / 'qc_completeness.json').write_text(
        json.dumps(
            {
                'schedule_completeness_assessed': False,
                'measurement_summary': {'ROOT1': {'observed_plate_round_pairs': 2}},
                'analysis_tables': [],
            }
        ),
        encoding='utf-8',
    )
    (qc / 'qc_round_consistency.json').write_text(
        json.dumps(
            {
                'analysis_rows_scanned': 10,
                'missing_measurement_count': 1,
                'timestamp_mismatch_count': 0,
            }
        ),
        encoding='utf-8',
    )

    out_json = qc / 'qc_technical_validation.json'
    out_md = qc / 'qc_technical_validation.md'
    build_technical_validation_report(out_root=root, out_json=out_json, out_md=out_md)
    report = json.loads(out_json.read_text(encoding='utf-8'))

    assert report['scope'] == 'release_level_technical_validation'
    assert report['observed_inventory']['schedule_completeness_assessed'] is False
    assert report['table_to_measurement_references']['status'] == 'warning'
    assert 'downstream_repeatability' not in report
    assert 'signal_to_noise' not in report
    assert 'cross_sensor_registration' not in report
    assert 'root segmentation accuracy' in report['not_assessed_here']
    assert 'Outside this report' in out_md.read_text(encoding='utf-8')
