from __future__ import annotations

import csv
import json
from pathlib import Path

from openpyxl import Workbook

from psi_export_rebuilder.qc.table_values import analyze_csv_table
from psi_export_rebuilder.qc.round_consistency import qc_round_consistency_hades


def test_qc_table_values_trayprofiles_schema(tmp_path: Path):
    p = tmp_path / 'transform' / 'tables' / 'csv' / 'TrayProfiles' / 'exp.csv'
    p.parent.mkdir(parents=True)
    with p.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Position', 'Plant ID', 'Plant Name', 'Plant Info', 'Valid From', 'Valid To'])
        w.writerow(['A1', 'P1', 'col', '-Fe', '1', ''])
    rep = analyze_csv_table(p)
    assert rep['schema'] == 'trayprofiles'
    assert rep['missing_trayprofiles_columns'] == []
    assert 'missing_base_columns' not in rep
    assert rep['numeric_parse_summary'] == {}


def test_round_consistency_vnir_chunkstore_measurements_are_seen(tmp_path: Path):
    root = tmp_path / 'export'
    analysis = root / 'VNIR2' / 'Analysis'
    chunk = root / 'VNIR2' / '_chunkstores' / 'Measurement_chunkstore'
    analysis.mkdir(parents=True)
    chunk.mkdir(parents=True)

    # Analysis table
    wb = Workbook()
    ws = wb.active
    ws.append(['Measuring Date', 'Measuring Time', 'Experiment ID', 'Round Order', 'Tray ID', 'Tray Info', 'Plant ID', 'Position', 'Plant Name', 'Plant Info', 'PID', 'Camera Position'])
    ws.append(['2024-10-04', '11:38:51', '90', '8', 'Exp32_coumarins_01', '', 'Exp32_coumarins_01_A3', 'A3', 'col', '-Fe', 'VNIR2', '0'])
    wb.save(analysis / 'Hc_avgSpectrum.xlsx')

    # Chunkstore index referencing original measurement filenames
    (chunk / 'objects').mkdir()
    with (chunk / 'index.jsonl').open('w', encoding='utf-8') as f:
        f.write(json.dumps({'relative_path': '90_8_2024-10-04_11-38-51_Exp32_coumarins_01_VNIR2_Data.bil', 'chunks': []}) + '\n')
    (chunk / 'report.json').write_text(json.dumps({'source_root': str(root / 'VNIR2' / 'Measurement')}), encoding='utf-8')

    out = tmp_path / 'qc.json'
    qc_round_consistency_hades(root, out, timestamp_check=False)
    rep = json.loads(out.read_text(encoding='utf-8'))
    assert rep['missing_measurement_count'] == 0
    assert rep['missing_measurement_links'] == []


def test_qc_completeness_root_tiff_chunkstore_measurements_are_seen(tmp_path: Path):
    from psi_export_rebuilder.qc.completeness import qc_completeness_hades

    root = tmp_path / 'export'
    chunk = root / 'ROOT1' / '_chunkstores' / 'Measurement_chunkstore'
    chunk.mkdir(parents=True)
    (chunk / 'objects').mkdir()
    rows = [
        {'rel_path': 'Original/122_1_2025-06-30_14-47-23_Exp32_coumarins_01_ROOT1_Original.tif', 'pixel_hash': 'a'},
        {'rel_path': 'Original/122_2_2025-07-01_14-47-23_Exp32_coumarins_01_ROOT1_Original.tif', 'pixel_hash': 'b'},
        {'rel_path': 'Original/122_1_2025-06-30_14-47-24_Exp32_coumarins_02_ROOT1_Original.tif', 'pixel_hash': 'c'},
    ]
    (chunk / 'index.jsonl').write_text('\n'.join(json.dumps(x) for x in rows) + '\n', encoding='utf-8')

    out = tmp_path / 'qc.json'
    qc_completeness_hades(root, out)
    rep = json.loads(out.read_text(encoding='utf-8'))
    s = rep['measurement_summary']['ROOT1']
    assert s['measurement_files_parsed'] == 3
    assert s['plates'] == ['Exp32_coumarins_01', 'Exp32_coumarins_02']
    assert s['rounds'] == [1, 2]
    assert s['measurement_inventory_representation'] == ['chunkstore_index']


def test_qc_completeness_vnir_binary_chunkstore_measurements_are_seen(tmp_path: Path):
    from psi_export_rebuilder.qc.completeness import qc_completeness_hades

    root = tmp_path / 'export'
    chunk = root / 'VNIR' / '_chunkstores' / 'Measurement_chunkstore'
    chunk.mkdir(parents=True)
    (chunk / 'objects').mkdir()
    names = [
        '90_8_2024-10-04_11-38-51_Exp32_coumarins_01_VNIR_Data.bil',
        '90_8_2024-10-04_11-38-51_Exp32_coumarins_01_VNIR_Data.hdr',
        '90_8_2024-10-04_11-38-51_Exp32_coumarins_01_VNIR_DarkCalibration.bil',
        '90_8_2024-10-04_11-38-51_Exp32_coumarins_01_VNIR_WhiteCalibration.bil',
    ]
    (chunk / 'index.jsonl').write_text(
        '\n'.join(json.dumps({'relative_path': n, 'chunks': []}) for n in names) + '\n',
        encoding='utf-8',
    )

    out = tmp_path / 'qc.json'
    qc_completeness_hades(root, out)
    rep = json.loads(out.read_text(encoding='utf-8'))
    s = rep['measurement_summary']['VNIR']
    assert s['measurement_files_parsed'] == 4
    assert s['plates'] == ['Exp32_coumarins_01']
    assert s['rounds'] == [8]
    assert s['measurement_inventory_representation'] == ['chunkstore_index']


def test_qc_completeness_packaged_chunkstore_tar_is_seen(tmp_path: Path):
    import tarfile
    from psi_export_rebuilder.qc.completeness import qc_completeness_hades

    root = tmp_path / 'export'
    sensor = root / 'ROOT1'
    sensor.mkdir(parents=True)
    index_text = '\n'.join([
        json.dumps({'rel_path': 'Original/122_1_2025-06-30_14-47-23_Exp32_coumarins_01_ROOT1_Original.tif'}),
        json.dumps({'rel_path': 'Original/122_2_2025-07-01_14-47-23_Exp32_coumarins_01_ROOT1_Original.tif'}),
    ]) + '\n'
    index_file = tmp_path / 'index.jsonl'
    index_file.write_text(index_text, encoding='utf-8')
    with tarfile.open(sensor / 'Measurement.tar', 'w') as tf:
        tf.add(index_file, arcname='_chunkstores/Measurement_chunkstore/index.jsonl')

    out = tmp_path / 'qc.json'
    qc_completeness_hades(root, out)
    rep = json.loads(out.read_text(encoding='utf-8'))
    s = rep['measurement_summary']['ROOT1']
    assert s['measurement_files_parsed'] == 2
    assert s['rounds'] == [1, 2]
    assert s['measurement_inventory_representation'] == ['measurement_tar:chunkstore_index']


def test_qc_completeness_packaged_measurement_tar_zst_is_seen(tmp_path: Path):
    from psi_export_rebuilder.packaging.compression import archive_directory
    from psi_export_rebuilder.qc.completeness import qc_completeness_hades

    root = tmp_path / 'export'
    sensor = root / 'VNIR2'
    measurement = tmp_path / 'Measurement'
    measurement.mkdir(parents=True)
    for name in [
        '90_8_2024-10-04_11-38-51_Exp32_coumarins_01_VNIR2_Data.bil',
        '90_8_2024-10-04_11-38-51_Exp32_coumarins_01_VNIR2_Data.hdr',
    ]:
        (measurement / name).write_bytes(b'x')
    sensor.mkdir(parents=True)
    archive_directory(measurement, sensor / 'Measurement.tar.zst', level=1, threads=1, show_progress=False, verbose=0)

    out = tmp_path / 'qc.json'
    qc_completeness_hades(root, out)
    rep = json.loads(out.read_text(encoding='utf-8'))
    s = rep['measurement_summary']['VNIR2']
    assert s['measurement_files_parsed'] == 2
    assert s['rounds'] == [8]
    assert s['measurement_inventory_representation'] == ['measurement_tar_zst']


def test_round_consistency_root_tiff_chunkstore_measurements_are_seen(tmp_path: Path):
    root = tmp_path / 'export'
    analysis = root / 'ROOT1' / 'Analysis'
    chunk = root / 'ROOT1' / '_chunkstores' / 'Measurement_chunkstore'
    analysis.mkdir(parents=True)
    chunk.mkdir(parents=True)
    (chunk / 'objects').mkdir()

    wb = Workbook()
    ws = wb.active
    ws.append(['Measuring Date', 'Measuring Time', 'Experiment ID', 'Round Order', 'Tray ID', 'Tray Info', 'Plant ID', 'Position', 'Plant Name', 'Plant Info', 'PID', 'Camera Position'])
    ws.append(['2025-06-30', '14:47:23', '122', '1', 'Exp32_coumarins_01', '', 'P1', 'A1', 'col', '-Fe', 'ROOT1', '0'])
    wb.save(analysis / 'root_table.xlsx')

    (chunk / 'index.jsonl').write_text(
        json.dumps({'rel_path': 'Original/122_1_2025-06-30_14-47-23_Exp32_coumarins_01_ROOT1_Original.tif'}) + '\n',
        encoding='utf-8',
    )

    out = tmp_path / 'qc.json'
    qc_round_consistency_hades(root, out, timestamp_check=False)
    rep = json.loads(out.read_text(encoding='utf-8'))
    assert rep['measurement_key_count'] == 1
    assert rep['missing_measurement_count'] == 0
