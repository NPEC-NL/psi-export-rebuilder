from pathlib import Path
import json
import csv

from openpyxl import Workbook

from psi_export_rebuilder.metadata.review import (
    DEFAULT_HADES_STUDY_VALUES,
    build_dataset_metadata_template,
    load_filled_dataset_metadata,
    normalize_persons,
    validate_filled_dataset_metadata,
)
from psi_export_rebuilder.packaging.bundle import build_metadata_bundle, build_metadata_review_bundle


def _write_csv(path: Path, rows: list[dict]):
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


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


def _make_fake_registry(tmp_path: Path) -> Path:
    root = tmp_path / 'registry'
    (root / 'exports').mkdir(parents=True)
    rows = [
        {
            'variable_id': 'seed.length.mm',
            'component': 'psi_export',
            'in_bundle': 'yes',
            'label': 'Seed length (mm)',
        },
    ]
    _write_csv(root / 'variable_registry.concrete.csv', rows)
    (root / 'exports' / 'internal_registry.json').write_text(
        json.dumps({'metadata': {'registry_version': '1.2.1', 'export_schema_version': '1.1.0', 'release_status': 'draft', 'artifact': 'internal_registry.json'}, 'variables': rows}),
        encoding='utf-8',
    )
    (root / 'exports' / 'miappe_variables.json').write_text(
        json.dumps({'metadata': {'registry_version': '1.2.1'}, 'variables': [{'observation_variable_id': 'seed.length.mm'}]}),
        encoding='utf-8',
    )
    (root / 'exports' / 'brapi_observation_variables.json').write_text(
        json.dumps({'metadata': {'registry_version': '1.2.1'}, 'result': {'data': [{'observationVariableDbId': 'seed.length.mm'}]}}),
        encoding='utf-8',
    )
    return root


def test_dataset_metadata_template_contains_miappe_guidance_and_defaults(tmp_path):
    root = _make_fake_export(tmp_path)
    template = build_dataset_metadata_template(user_export_root=root)
    assert template['bundle']['dataset_id']['value'] == 'hades-exp62-v1'
    assert template['investigation']['miappeVersion']['value'] == '1.2'
    assert template['study']['contactInst']['value'] == DEFAULT_HADES_STUDY_VALUES['contactInst']
    assert template['study']['growthFacilityType']['value'] == DEFAULT_HADES_STUDY_VALUES['growthFacilityType']
    assert 'definition' in template['study']['contactInst']
    assert 'example' in template['study']['contactInst']
    assert 'format' in template['study']['contactInst']
    assert template['_template_version'] == '1.1'
    assert template['persons'][0]['personRole']['value'] == ['data submitter']
    assert template['persons'][0]['personAffiliation']['value'] == []
    assert template['persons'][0]['personRole']['cardinality'] == '1+'
    assert template['investigation']['associatedPublication']['value'] == []
    assert template['investigation']['associatedPublication']['cardinality'] == '0+'
    assert template['study']['expeDesignMap']['value'] == []


def test_two_stage_metadata_build_strips_helper_fields_from_final_dataset_json(tmp_path):
    user_export = _make_fake_export(tmp_path)
    registry_root = _make_fake_registry(tmp_path)

    stage1 = build_metadata_review_bundle(user_export_root=user_export, out_dir=tmp_path / 'review_out')
    dataset_template = stage1['dataset_metadata_template']
    assert dataset_template.parent == tmp_path / 'review_out'
    assert not (tmp_path / 'review_out' / 'metadata_review').exists()
    data = json.loads(dataset_template.read_text(encoding='utf-8'))
    data['bundle']['citation']['value'] = 'Example dataset citation'
    data['investigation']['license']['value'] = 'CC BY 4.0'
    data['study']['studyDescription']['value'] = 'Arabidopsis HADES pilot study'
    data['persons'][0]['personName']['value'] = 'Jane Doe'
    data['persons'][0]['personEmail']['value'] = 'jane@example.org'
    data['persons'][0]['personAffiliation']['value'] = ['Utrecht University']
    dataset_template.write_text(json.dumps(data, indent=2), encoding='utf-8')

    filled = load_filled_dataset_metadata(dataset_template)
    assert not validate_filled_dataset_metadata(filled)

    out = tmp_path / 'build_out'
    res = build_metadata_bundle(
        user_export_root=user_export,
        registry_root=registry_root,
        dataset_metadata_json=dataset_template,
        out_dir=out,
    )
    assert res['dataset_json'] == out / 'dataset.json'
    assert not (out / 'metadata').exists()
    dataset_json = json.loads(res['dataset_json'].read_text(encoding='utf-8'))
    assert dataset_json['dataset_id'] == 'hades-exp62-v1'
    assert dataset_json['license'] == 'CC BY 4.0'
    assert dataset_json['citation'] == 'Example dataset citation'
    assert dataset_json['investigation']['investigationId'] == 'hades-exp62-v1'
    assert dataset_json['study']['contactInst'] == DEFAULT_HADES_STUDY_VALUES['contactInst']
    assert dataset_json['persons'][0]['personName'] == 'Jane Doe'
    assert dataset_json['persons'][0]['personRole'] == ['data submitter']
    assert dataset_json['persons'][0]['personAffiliation'] == ['Utrecht University']
    assert 'definition' not in dataset_json['investigation']
    assert 'example' not in dataset_json['study']
    assert 'format' not in dataset_json['study']


def test_metadata_build_can_rerun_from_canonical_metadata_directory_without_losing_inputs(tmp_path):
    user_export = _make_fake_export(tmp_path)
    registry_root = _make_fake_registry(tmp_path)

    review = build_metadata_review_bundle(user_export_root=user_export, out_dir=tmp_path / 'metadata_review')
    data = json.loads(review['dataset_metadata_template'].read_text(encoding='utf-8'))
    data['bundle']['citation']['value'] = 'Example dataset citation'
    data['investigation']['license']['value'] = 'CC BY 4.0'
    data['study']['studyDescription']['value'] = 'Arabidopsis HADES pilot study'
    data['persons'][0]['personName']['value'] = 'Jane Doe'
    data['persons'][0]['personAffiliation']['value'] = ['Utrecht University']
    review['dataset_metadata_template'].write_text(json.dumps(data, indent=2), encoding='utf-8')

    metadata_dir = tmp_path / 'metadata'
    metadata_dir.mkdir()
    for name in ('dataset_metadata_template.json', 'external_metadata_template.csv', 'trayprofiles_review.csv'):
        src = tmp_path / 'metadata_review' / name
        if src.exists():
            (metadata_dir / name).write_bytes(src.read_bytes())

    template = metadata_dir / 'dataset_metadata_template.json'
    before = template.read_bytes()
    for _ in range(2):
        res = build_metadata_bundle(
            user_export_root=user_export,
            registry_root=registry_root,
            dataset_metadata_json=template,
            out_dir=metadata_dir,
            external_metadata_csv=(metadata_dir / 'external_metadata_template.csv'),
            trayprofiles_review_csv=(metadata_dir / 'trayprofiles_review.csv'),
        )
        assert res['dataset_json'] == metadata_dir / 'dataset.json'
        assert template.exists()
        assert template.read_bytes() == before
        assert not (metadata_dir / 'metadata').exists()



def test_structured_persons_support_multiple_roles_and_missing_optional_id(tmp_path):
    user_export = _make_fake_export(tmp_path)
    template = build_dataset_metadata_template(user_export_root=user_export)
    base = template['persons'][0]

    def person(name, email, person_id, roles, affiliations):
        import copy
        p = copy.deepcopy(base)
        p['personName']['value'] = name
        p['personEmail']['value'] = email
        p['personId']['value'] = person_id
        p['personRole']['value'] = roles
        p['personAffiliation']['value'] = affiliations
        return p

    template['persons'] = [
        person('A', 'a@example.org', 'orcid.org/0000-0000-0000-0001', ['author', 'data submitter'], ['Institute A']),
        person('B', 'b@example.org', '', ['author'], ['Institute B', 'Core Facility']),
        person('C', 'c@example.org', 'orcid.org/0000-0000-0000-0003', ['corresponding author'], ['Institute C']),
    ]
    path = tmp_path / 'dataset_metadata_template.json'
    path.write_text(json.dumps(template, indent=2), encoding='utf-8')
    filled = load_filled_dataset_metadata(path)
    assert [p['personName'] for p in filled['persons']] == ['A', 'B', 'C']
    assert [p['personId'] for p in filled['persons']] == [
        'orcid.org/0000-0000-0000-0001', '', 'orcid.org/0000-0000-0000-0003'
    ]
    assert filled['persons'][0]['personRole'] == ['author', 'data submitter']
    assert filled['persons'][1]['personAffiliation'] == ['Institute B', 'Core Facility']


def test_legacy_semicolon_person_alignment_preserves_blank_optional_slots():
    legacy = [{
        'personName': 'A;B;C',
        'personEmail': 'a@example.org;b@example.org;c@example.org',
        'personId': 'id1;;id3',
        'personRole': 'role1;role2;role3',
        'personAffiliation': 'aff1;aff2;aff3',
    }]
    people = normalize_persons(legacy)
    assert [p['personName'] for p in people] == ['A', 'B', 'C']
    assert [p['personId'] for p in people] == ['id1', '', 'id3']
    assert [p['personRole'] for p in people] == [['role1'], ['role2'], ['role3']]


def test_legacy_single_person_semicolon_roles_become_multi_value_array():
    people = normalize_persons([{
        'personName': 'A',
        'personEmail': '',
        'personId': '',
        'personRole': 'author; data submitter',
        'personAffiliation': 'Institute A; Core Facility',
    }])
    assert len(people) == 1
    assert people[0]['personRole'] == ['author', 'data submitter']
    assert people[0]['personAffiliation'] == ['Institute A', 'Core Facility']



def test_other_miappe_multi_cardinality_fields_are_arrays(tmp_path):
    user_export = _make_fake_export(tmp_path)
    template = build_dataset_metadata_template(user_export_root=user_export)
    template['investigation']['associatedPublication']['value'] = 'doi:10.1/a; doi:10.1/b'
    template['study']['expeDesignMap']['value'] = ['map-a.csv', 'map-b.csv']
    path = tmp_path / 'dataset_metadata_template.json'
    path.write_text(json.dumps(template), encoding='utf-8')
    filled = load_filled_dataset_metadata(path)
    assert filled['investigation']['associatedPublication'] == ['doi:10.1/a', 'doi:10.1/b']
    assert filled['study']['expeDesignMap'] == ['map-a.csv', 'map-b.csv']


def test_stage2_partial_metadata_refresh_writes_all_buildable_artifacts(tmp_path):
    user_export = _make_fake_export(tmp_path)
    registry_root = _make_fake_registry(tmp_path)

    review = build_metadata_review_bundle(user_export_root=user_export, out_dir=tmp_path / 'metadata')
    # Leave citation/license/person fields incomplete on purpose. Stage 2 should still generate
    # observation-unit, registry and analysis-bridge artifacts; only dataset.json stays gated.
    res = build_metadata_bundle(
        user_export_root=user_export,
        registry_root=registry_root,
        dataset_metadata_json=review['dataset_metadata_template'],
        out_dir=tmp_path / 'metadata',
        external_metadata_csv=review['external_metadata_template'],
        trayprofiles_review_csv=review['trayprofiles_review'],
        allow_incomplete=True,
    )

    assert res['dataset_json'] is None
    assert res['validation_errors']
    assert (tmp_path / 'metadata' / 'metadata_validation.json').exists()
    assert (tmp_path / 'metadata' / 'observation_units.tsv').exists()
    assert (tmp_path / 'metadata' / 'observation_units_summary.json').exists()
    assert (tmp_path / 'metadata' / 'analysis_table_registry_bridge.tsv').exists()
    assert (tmp_path / 'metadata' / 'analysis_table_registry_bridge_summary.json').exists()
    assert (tmp_path / 'metadata' / 'registry').is_dir()
    assert any((tmp_path / 'metadata' / 'registry').iterdir())

    validation = json.loads((tmp_path / 'metadata' / 'metadata_validation.json').read_text(encoding='utf-8'))
    assert validation['complete'] is False
    assert validation['dataset_json_generated'] is False
    assert validation['errors'] == res['validation_errors']
