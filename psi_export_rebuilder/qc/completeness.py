"""Mechanical inventory and structural coverage for PSI exports.

This module deliberately avoids inferring an experimental schedule from the data.
The Cartesian product of observed plates and rounds is useful as a coverage view,
but an unobserved plate/round pair is not called "missing" unless a separately
supplied schedule says it was expected.

The report answers:
- Which sensors were observed?
- Which plate/round combinations were observed for each sensor?
- Which vendor analysis tables are readable or header-only?
- How many TrayProfiles plates and plant rows were present?
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Set, Tuple

from psi_export_rebuilder.adapters.hades import HadesAdapter
from psi_export_rebuilder.indexing.tables import is_header_only_table, table_header
from psi_export_rebuilder.qc.measurement_inventory import logical_measurement_refs


def qc_completeness_hades(user_export_root: Path, out_path: Path) -> Path:
    """Write a neutral inventory/coverage report for a HADES-style export.

    The historical function name is retained for API compatibility. The output is
    an observed-coverage report, not a claim that all scheduled acquisitions are
    present. Schedule completeness requires an external expected-acquisition plan.
    """
    adapter = HadesAdapter(Path(user_export_root))
    tray = adapter.load_trayprofiles()

    observed: Dict[str, Set[Tuple[str, int]]] = defaultdict(set)
    rounds_by_sensor: Dict[str, Set[int]] = defaultdict(set)
    plates_by_sensor: Dict[str, Set[str]] = defaultdict(set)
    parsed_file_count: Dict[str, int] = defaultdict(int)
    unparsed_files: Dict[str, List[str]] = defaultdict(list)

    representation_by_sensor: Dict[str, Set[str]] = defaultdict(set)
    for sensor in adapter.sensors():
        for ref in logical_measurement_refs(adapter, sensor.name):
            representation_by_sensor[sensor.name].add(ref.representation)
            parsed = adapter.parse_sensor_filename(ref.name)
            if parsed is None:
                if len(unparsed_files[sensor.name]) < 200:
                    unparsed_files[sensor.name].append(ref.logical_path)
                continue
            observed[parsed.sensor].add((parsed.plate_name, parsed.round))
            rounds_by_sensor[parsed.sensor].add(parsed.round)
            plates_by_sensor[parsed.sensor].add(parsed.plate_name)
            parsed_file_count[parsed.sensor] += 1

    coverage_summary: Dict[str, Dict] = {}
    unobserved_cross_product: Dict[str, List[Dict[str, object]]] = {}
    sensor_names = sorted({s.name for s in adapter.sensors()} | set(observed))
    for sensor in sensor_names:
        present = observed.get(sensor, set())
        plates = sorted(plates_by_sensor.get(sensor, set()))
        rounds = sorted(rounds_by_sensor.get(sensor, set()))
        cross_product = {(plate, round_no) for plate in plates for round_no in rounds}
        not_observed = sorted(cross_product - present)
        denominator = len(cross_product)
        coverage_summary[sensor] = {
            'measurement_files_parsed': parsed_file_count.get(sensor, 0),
            'plates': plates,
            'rounds': rounds,
            'observed_plate_round_pairs': len(present),
            'possible_pairs_within_observed_axes': denominator,
            'coverage_fraction_within_observed_axes': (
                len(present) / denominator if denominator else None
            ),
            'unparsed_measurement_file_count': len(unparsed_files.get(sensor, [])),
            'measurement_inventory_representation': sorted(representation_by_sensor.get(sensor, set())),
            'interpretation': (
                'Observed coverage only. Unobserved combinations are not classified '
                'as missing without an external acquisition schedule.'
            ),
        }
        unobserved_cross_product[sensor] = [
            {'plate': plate, 'round': round_no} for plate, round_no in not_observed
        ]

    analysis_tables: List[Dict] = []
    for sensor in adapter.sensors():
        if not sensor.analysis_dir.exists():
            continue
        tables = list(sensor.analysis_dir.rglob('*.xlsx')) + list(sensor.analysis_dir.rglob('*.csv'))
        for table in sorted(path for path in tables if path.is_file()):
            rel = str(table.relative_to(user_export_root)).replace('\\', '/')
            try:
                header_only = is_header_only_table(table)
                headers = table_header(table)
            except Exception as exc:
                analysis_tables.append(
                    {'path': rel, 'sensor': sensor.name, 'read_error': str(exc)}
                )
                continue
            analysis_tables.append(
                {
                    'path': rel,
                    'sensor': sensor.name,
                    'header_only': header_only,
                    'header_count': len(headers),
                    'headers': headers,
                    'meaning_of_header_only': (
                        'vendor_table_without_rows; may indicate an unused analysis '
                        'output rather than missing acquisition data'
                        if header_only else None
                    ),
                }
            )

    report = {
        'module': adapter.module_name(),
        'logical_measurement_inventory_version': 2,
        'export_root': str(user_export_root),
        'report_type': 'observed_inventory_and_structural_coverage',
        'schedule_completeness_assessed': False,
        'schedule_completeness_note': (
            'No expected acquisition schedule was supplied. This report inventories '
            'observed records and does not infer missing acquisitions.'
        ),
        'trayprofiles_plate_count': len(tray),
        'trayprofiles_total_plants': sum(len(rows) for rows in tray.values()),
        'measurement_summary': coverage_summary,
        'unobserved_pairs_within_observed_axes': unobserved_cross_product,
        'unparsed_measurement_files': dict(unparsed_files),
        'analysis_tables': analysis_tables,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    return out_path
