from pathlib import Path
import json

from psi_export_rebuilder.indexing.index_manifest import build_hades_manifest


def test_manifest_include_all_files_indexes_repository_extra_files(tmp_path: Path):
    export = tmp_path / 'export'
    meas = export / 'ROOT1' / 'Measurement'
    analysis = export / 'ROOT1' / 'Analysis' / 'ExtraPreview'
    tray = export / 'TrayProfiles'
    meas.mkdir(parents=True)
    analysis.mkdir(parents=True)
    tray.mkdir(parents=True)
    # A normal HADES root file family plus a repository-browsable extra file.
    (meas / '123_1_2026-01-01_01-02-03_exp32_col_01_ROOT1_Original.tif').write_bytes(b'tif')
    (analysis / 'preview.jxl').write_bytes(b'jxl')
    (tray / 'exp32_col_01.csv').write_text('Position,Plant ID,Plant Name,Plant Info\n1,P1,Col-0,WT\n', encoding='utf-8')

    out = tmp_path / 'index'
    build_hades_manifest(export, out, include_all_files=True)
    records = [json.loads(line) for line in (out / 'manifest.jsonl').read_text(encoding='utf-8').splitlines()]
    rels = {r['rel_path'] for r in records}
    assert 'ROOT1/Measurement/123_1_2026-01-01_01-02-03_exp32_col_01_ROOT1_Original.tif' in rels
    assert 'ROOT1/Analysis/ExtraPreview/preview.jxl' in rels
    assert json.loads((out / 'manifest_summary.json').read_text(encoding='utf-8'))['include_all_files'] is True
