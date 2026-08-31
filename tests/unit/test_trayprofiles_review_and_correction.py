from pathlib import Path
import csv
import json

from openpyxl import Workbook

from psi_export_rebuilder.metadata.trayprofiles_review import load_reviewed_trayprofiles, write_trayprofiles_review_csv
from psi_export_rebuilder.transforms.profile_correction import write_profile_corrected_tables


def _make_fake_export(tmp_path: Path) -> Path:
    root = tmp_path / 'USER_EXPORT'
    (root / 'TrayProfiles').mkdir(parents=True)
    (root / 'FC1' / 'Analysis').mkdir(parents=True)
    wb = Workbook()
    ws = wb.active
    ws.append(['Position', 'Plant ID', 'Plant Name', 'Plant Info', 'Valid From', 'Valid To'])
    ws.append(['A1', 'exp62_col_01_A1', 'old_name', 'old_info', '2025-06-25 10:54:51', ''])
    wb.save(root / 'TrayProfiles' / 'exp62_col_01.xlsx')
    with (root / 'FC1' / 'Analysis' / 'Fc_Plant.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Measuring Date','Measuring Time','Experiment ID','Round Order','Tray ID','Tray Info','Plant ID','Position','Plant Name','Plant Info','PID','Camera Position','Fo'])
        w.writerow(['2025-01-01','10:00:00','1','1','exp62_col_01','','exp62_col_01_A1','A1','old_name','old_info','FC1','0','12'])
    return root


def test_trayprofile_review_and_profile_corrected_tables(tmp_path: Path):
    root = _make_fake_export(tmp_path)
    review_csv = write_trayprofiles_review_csv(root, tmp_path / 'trayprofiles_review.csv')
    rows = list(csv.DictReader(review_csv.open('r', encoding='utf-8')))
    assert rows[0]['plant_name_reviewed'] == 'old_name'

    rows[0]['plant_name_reviewed'] = 'new_name'
    rows[0]['plant_info_reviewed'] = 'new_info'
    with review_csv.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)

    tray_rows, summary = load_reviewed_trayprofiles(review_csv, user_export_root=root)
    assert summary['any_profile_changes'] is True
    assert tray_rows['exp62_col_01'][0].plant_name == 'new_name'

    csv_root = tmp_path / 'csv_root'
    (csv_root / 'FC1' / 'Analysis').mkdir(parents=True)
    src = root / 'FC1' / 'Analysis' / 'Fc_Plant.csv'
    dst = csv_root / 'FC1' / 'Analysis' / 'Fc_Plant.csv'
    dst.write_text(src.read_text(encoding='utf-8'), encoding='utf-8')

    report = write_profile_corrected_tables(csv_root=csv_root, review_csv=review_csv, out_report=tmp_path / 'profile_report.json', user_export_root=root)
    payload = json.loads(report.read_text(encoding='utf-8'))
    assert payload['summary']['any_profile_changes'] is True
    corrected = csv_root / 'FC1' / 'Analysis' / 'Fc_Plant_ProfileCorrected.csv'
    assert corrected.exists()
    corrected_rows = list(csv.DictReader(corrected.open('r', encoding='utf-8')))
    assert corrected_rows[0]['Plant Name'] == 'new_name'
    assert corrected_rows[0]['Plant Info'] == 'new_info'


def test_trayprofiles_diagnostic_missing_folder(tmp_path: Path):
    from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source

    root = tmp_path / 'USER_EXPORT'
    root.mkdir()
    diag = inspect_trayprofiles_source(root)
    assert diag['status'] == 'missing_folder'
    assert diag['parsed_row_count'] == 0
    assert 'No TrayProfiles folder' in diag['warning']


def test_trayprofiles_diagnostic_empty_or_header_only(tmp_path: Path):
    from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source

    root = tmp_path / 'USER_EXPORT'
    tray_dir = root / 'TrayProfiles'
    tray_dir.mkdir(parents=True)
    path = tray_dir / 'exp32_col_01.csv'
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Position', 'Plant ID', 'Plant Name', 'Plant Info', 'Valid From', 'Valid To'])
    diag = inspect_trayprofiles_source(root)
    assert diag['status'] == 'empty_or_header_only'
    assert diag['parsed_row_count'] == 0
    assert 'only headers' in diag['warning']


def test_trayprofiles_diagnostic_wrong_vendor_format_does_not_sniff_delimiter(tmp_path: Path):
    from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source

    root = tmp_path / 'USER_EXPORT'
    tray_dir = root / 'TrayProfiles'
    tray_dir.mkdir(parents=True)
    path = tray_dir / 'exp32_col_01.csv'
    path.write_text(
        'Position;Plant ID;Plant Name;Plant Info;Valid From;Valid To\n'
        'A1;exp32_col_01_A1;Col-0;;;\n',
        encoding='utf-8',
    )
    diag = inspect_trayprofiles_source(root)
    assert diag['status'] == 'wrong_format'
    assert diag['parsed_row_count'] == 0
    assert 'check the vendor output' in diag['warning']
    assert 'does not reinterpret alternate delimiters' in diag['warning']


def test_trayprofiles_diagnostic_valid_standard_csv_with_trailing_empty_column(tmp_path: Path):
    from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source

    root = tmp_path / 'USER_EXPORT'
    tray_dir = root / 'TrayProfiles'
    tray_dir.mkdir(parents=True)
    path = tray_dir / 'exp61_batch8_001.csv'
    path.write_text(
        'Position,Plant ID,Plant Name,Plant Info,Valid From,Valid To,\n'
        'A1,Exp61_batch8_001_A1,col,417lib,2025-06-11 09:49:53,,\n'
        'A2,Exp61_batch8_001_A2,col,417lib,2025-06-11 09:49:53,,\n',
        encoding='utf-8',
    )
    diag = inspect_trayprofiles_source(root)
    assert diag['status'] == 'ok'
    assert diag['parsed_row_count'] == 2
    assert diag['warning'] == ''


def test_trayprofiles_diagnostic_valid_standard_csv(tmp_path: Path):
    from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source

    root = tmp_path / 'USER_EXPORT'
    tray_dir = root / 'TrayProfiles'
    tray_dir.mkdir(parents=True)
    path = tray_dir / 'exp32_col_01.csv'
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Position', 'Plant ID', 'Plant Name', 'Plant Info', 'Valid From', 'Valid To'])
        w.writerow(['A1', 'exp32_col_01_A1', 'Col-0', '', '', ''])
    diag = inspect_trayprofiles_source(root)
    assert diag['status'] == 'ok'
    assert diag['parsed_row_count'] == 1
    assert diag['warning'] == ''


def test_trayprofiles_diagnostic_valid_standard_xlsx(tmp_path: Path):
    from psi_export_rebuilder.metadata.trayprofiles_review import inspect_trayprofiles_source

    root = tmp_path / 'USER_EXPORT'
    tray_dir = root / 'TrayProfiles'
    tray_dir.mkdir(parents=True)
    wb = Workbook()
    ws = wb.active
    ws.append(['Position', 'Plant ID', 'Plant Name', 'Plant Info', 'Valid From', 'Valid To'])
    ws.append(['A1', 'exp32_col_01_A1', 'Col-0', '', '', ''])
    wb.save(tray_dir / 'exp32_col_01.xlsx')
    diag = inspect_trayprofiles_source(root)
    assert diag['status'] == 'ok'
    assert diag['parsed_row_count'] == 1
    assert diag['warning'] == ''
