from pathlib import Path
import json

from psi_export_rebuilder.reporting.dataset_readme import build_dataset_readme_text, write_dataset_readme


def test_build_dataset_readme_text_mentions_key_artifacts(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    payload = {
        'dataset_id': 'hades-exp32-v1',
        'title': 'HADES exp32 rebuilt release',
        'version': '0.0.9',
        'citation': 'Example citation',
        'license': 'CC-BY-4.0',
        'created_utc': '2026-01-01T00:00:00+00:00',
        'study': {'studyTitle': 'Arabidopsis multimodal release'},
        'investigation': {'investigationTitle': 'HADES release'},
        'experimental_indexing': {'sensors_used': ['ROOT1', 'FC1'], 'plate_count': 12, 'observation_unit_count': 60, 'study_ids': ['Exp32']},
    }
    (meta_dir / 'dataset.json').write_text(json.dumps(payload), encoding='utf-8')
    text = build_dataset_readme_text(tmp_path)
    assert 'HADES exp32 rebuilt release' in text
    assert 'observation_units.tsv' in text
    assert 'scripts/' in text


def test_build_dataset_readme_text_mentions_env_protocol_and_rocrate(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    payload = {
        'dataset_id': 'hades-exp32-v1',
        'title': 'HADES exp32 rebuilt release',
        'version': '0.0.18',
        'citation': 'Example citation',
        'license': 'CC-BY-4.0',
        'created_utc': '2026-01-01T00:00:00+00:00',
        'study': {'studyTitle': 'Arabidopsis multimodal release'},
        'investigation': {'investigationTitle': 'HADES release'},
        'experimental_indexing': {'sensors_used': ['ROOT1', 'FC1'], 'plate_count': 12, 'observation_unit_count': 60, 'study_ids': ['Exp32']},
    }
    (meta_dir / 'dataset.json').write_text(json.dumps(payload), encoding='utf-8')
    env_dir = tmp_path / 'env_protocol'
    env_dir.mkdir()
    (env_dir / 'run.fyt').write_text('dummy', encoding='utf-8')
    (tmp_path / 'ro-crate-metadata.json').write_text('{}', encoding='utf-8')
    text = build_dataset_readme_text(tmp_path)
    assert 'env_protocol/' in text
    assert 'Faketotron' in text
    assert 'RO-Crate wrapper' in text


def test_write_dataset_readme_uses_standard_root_readme_name(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    (meta_dir / 'dataset.json').write_text(json.dumps({'title': 'Dataset title'}), encoding='utf-8')
    (tmp_path / 'README_DATASET.md').write_text('legacy', encoding='utf-8')
    out = write_dataset_readme(tmp_path)
    assert out == tmp_path / 'README.md'
    assert out.exists()
    assert not (tmp_path / 'README_DATASET.md').exists()


def test_readme_refreshes_from_canonical_review_inputs_without_dataset_json(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    template = {
        'bundle': {
            'dataset_id': {'value': 'hades-exp32-v1'},
            'title': {'value': 'HADES Exp32 public release'},
            'version': {'value': '1.2.3'},
            'citation': {'value': ''},
        },
        'investigation': {
            'investigationTitle': {'value': 'HADES reference investigation'},
            'license': {'value': 'CC-BY-4.0'},
        },
        'study': {'studyTitle': {'value': 'Exp32 coumarin study'}},
        'persons': [],
    }
    (meta_dir / 'dataset_metadata_template.json').write_text(json.dumps(template), encoding='utf-8')
    (meta_dir / 'trayprofiles_review.csv').write_text('tray_id\ntray1\ntray2\n', encoding='utf-8')
    (meta_dir / 'external_metadata_template.csv').write_text(
        'study_id,tray_id,observation_unit_id,position,plant_name,plant_info,species,genotype,treatment,microbe_strain,inoculum,media,notes\n'
        'Exp32,tray1,ou1,A1,col,,Arabidopsis thaliana,Col-0,iron deficiency,none,none,medium A,\n'
        'Exp32,tray1,ou2,A2,f6h1,,Arabidopsis thaliana,f6h1,iron deficiency,none,none,medium A,\n'
        'Exp32,tray2,ou3,A1,col,,Arabidopsis thaliana,Col-0,iron deficiency,none,none,medium A,\n',
        encoding='utf-8',
    )
    qc_dir = tmp_path / 'qc'
    qc_dir.mkdir()
    (qc_dir / 'qc_completeness.json').write_text(json.dumps({
        'trayprofiles_plate_count': 2,
        'trayprofiles_total_plants': 3,
        'measurement_summary': {
            'ROOT1': {'measurement_files_parsed': 6, 'rounds': [1, 2, 3]},
            'FC1': {'measurement_files_parsed': 4, 'rounds': [2, 4]},
        },
    }), encoding='utf-8')
    text = build_dataset_readme_text(tmp_path)
    assert 'Bundle version:** 1.2.3' in text
    assert 'Physical trays/plates represented:** 2' in text
    assert 'Observation units represented:** 3' in text
    assert '| Genotype | 2 |' in text
    assert 'Distinct biological condition combinations:** 2' in text
    assert '`ROOT1`: 3 distinct rounds (1, 2, 3)' in text
    assert 'transmitted-light RootCam imaging' in text
    assert 'fluorescence imaging' in text
    assert 'README refreshed (UTC)' in text
    assert 'psi_export_rebuilder version' in text
