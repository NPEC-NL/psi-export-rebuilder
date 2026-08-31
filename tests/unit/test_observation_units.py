from pathlib import Path
from openpyxl import Workbook
from psi_export_rebuilder.metadata.observation_units import write_external_metadata_template, build_observation_units


def _make_fake_export(tmp_path: Path) -> Path:
    root = tmp_path / 'USER_EXPORT'
    (root / 'TrayProfiles').mkdir(parents=True)
    wb = Workbook()
    ws = wb.active
    ws.append(['Position', 'Plant ID', 'Plant Name', 'Plant Info', 'Valid From', 'Valid To'])
    ws.append(['A1', 'exp62_col_01_A1', 'mutant', 'ph7', '2025-06-25 10:54:51', ''])
    ws.append(['A2', 'exp62_col_01_A2', 'mutant', 'ph7', '2025-06-25 10:54:51', ''])
    wb.save(root / 'TrayProfiles' / 'exp62_col_01.xlsx')
    return root


def test_template_and_observation_units(tmp_path):
    root = _make_fake_export(tmp_path)
    template = write_external_metadata_template(root, tmp_path / 'external.csv')
    assert template.exists()
    rows, summary = build_observation_units(root)
    assert summary['observation_unit_count'] == 2
    assert rows[0]['study_id'] == 'exp62'
    assert rows[0]['observation_unit_id'] == 'exp62_col_01_A1'
