from pathlib import Path
import json

from psi_export_rebuilder.backup.regen_tree import regen_backup_from_tree


def test_regen_backup_from_tree_uses_convert_report_xml_directly(tmp_path: Path):
    source = tmp_path / 'data'
    source.mkdir()
    (source / 'a.bin').write_text('x', encoding='utf-8')
    convert = tmp_path / 'convertReport.xml'
    convert.write_text('<ConvertReport><FileConvertTable FileNumber="1"><File local="b1" /></FileConvertTable></ConvertReport>', encoding='utf-8')
    mapping = tmp_path / 'mapping.json'
    mapping.write_text(json.dumps({'entries': [{'backup_rel': 'b1', 'user_rel': 'a.bin'}]}), encoding='utf-8')
    out = tmp_path / 'out'
    rep = regen_backup_from_tree(convert_report_xml=convert, source_tree_root=source, mapping_json=mapping, out_backup_root=out)
    assert rep.exists()
    assert (out / 'convertReport.xml').exists()
    assert (out / 'BackupedFiles' / 'b1').exists()
