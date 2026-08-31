from pathlib import Path
import json

from psi_export_rebuilder.rocrate.wrapper import write_rocrate_wrapper


def test_write_rocrate_wrapper_creates_core_files(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    payload = {
        'dataset_id': 'hades-exp32-v1',
        'title': 'HADES exp32 rebuilt release',
        'version': '0.0.18',
        'citation': 'Example citation',
        'license': 'CC-BY-4.0',
        'created_utc': '2026-01-01T00:00:00+00:00',
    }
    (meta_dir / 'dataset.json').write_text(json.dumps(payload), encoding='utf-8')
    (tmp_path / 'README.md').write_text('hello', encoding='utf-8')
    res = write_rocrate_wrapper(tmp_path)
    assert (tmp_path / 'ro-crate-metadata.json').exists()
    assert (tmp_path / 'ro_crate' / 'ro-crate-preview.html').exists()
    crate = json.loads((tmp_path / 'ro-crate-metadata.json').read_text(encoding='utf-8'))
    assert crate['@graph'][0]['@id'] == 'ro-crate-metadata.json'
    root = next(e for e in crate['@graph'] if e.get('@id') == './')
    assert root['name'] == 'HADES exp32 rebuilt release'
    assert 'metadata_json' in res
    validation = json.loads((tmp_path / 'ro_crate' / 'ro_crate_validation.json').read_text(encoding='utf-8'))
    assert validation['valid'] is True
    assert crate['@context'] == 'https://w3id.org/ro/crate/1.1/context'


def test_rocrate_can_refresh_from_review_inputs_without_dataset_json(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    template = {
        'bundle': {
            'dataset_id': {'value': 'hades-exp32-v1'},
            'title': {'value': 'HADES Exp32 review-stage release'},
            'version': {'value': '2.0.0'},
            'citation': {'value': ''},
        },
        'investigation': {'license': {'value': 'CC-BY-4.0'}},
        'study': {'studyTitle': {'value': 'Exp32 study'}},
        'persons': [],
    }
    (meta_dir / 'dataset_metadata_template.json').write_text(json.dumps(template), encoding='utf-8')
    (meta_dir / 'external_metadata_template.csv').write_text(
        'study_id,tray_id,observation_unit_id,species,genotype,treatment,microbe_strain,inoculum,media\n'
        'Exp32,t1,ou1,Arabidopsis thaliana,Col-0,iron deficiency,none,none,medium A\n',
        encoding='utf-8',
    )
    (tmp_path / 'README.md').write_text('hello', encoding='utf-8')
    write_rocrate_wrapper(tmp_path)
    crate = json.loads((tmp_path / 'ro-crate-metadata.json').read_text(encoding='utf-8'))
    root = next(e for e in crate['@graph'] if e.get('@id') == './')
    assert root['name'] == 'HADES Exp32 review-stage release'
    assert root['identifier'] == 'hades-exp32-v1'
    assert root['version'] == '2.0.0'
    assert root['dateModified']


def test_rocrate_structured_people_do_not_shift_missing_ids(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    payload = {
        'dataset_id': 'hades-exp32-v1',
        'title': 'People alignment test',
        'version': '1.0.0',
        'persons': [
            {'personName': 'A', 'personEmail': 'a@example.org', 'personId': 'orcid.org/0000-0000-0000-0001', 'personRole': ['author', 'data submitter'], 'personAffiliation': ['Institute A']},
            {'personName': 'B', 'personEmail': 'b@example.org', 'personId': '', 'personRole': ['author'], 'personAffiliation': ['Institute B']},
            {'personName': 'C', 'personEmail': 'c@example.org', 'personId': 'orcid.org/0000-0000-0000-0003', 'personRole': ['corresponding author'], 'personAffiliation': ['Institute C']},
        ],
    }
    (meta_dir / 'dataset.json').write_text(json.dumps(payload), encoding='utf-8')
    (tmp_path / 'README.md').write_text('hello', encoding='utf-8')
    write_rocrate_wrapper(tmp_path)
    crate = json.loads((tmp_path / 'ro-crate-metadata.json').read_text(encoding='utf-8'))
    persons = [e for e in crate['@graph'] if e.get('@type') == 'Person']
    assert [p['name'] for p in persons] == ['A', 'B', 'C']
    assert persons[0]['@id'] == 'https://orcid.org/0000-0000-0000-0001'
    assert persons[1]['@id'] == '#person-2'
    assert persons[2]['@id'] == 'https://orcid.org/0000-0000-0000-0003'
    assert persons[0]['roleName'] == ['author', 'data submitter']
