from pathlib import Path
import json
import csv
from psi_export_rebuilder.metadata.canonical_registry import (
    resolve_registry_root,
    load_concrete_rows,
    select_package_scope_rows,
    write_package_scope_registry,
)


def _write_csv(path: Path, rows: list[dict]):
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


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
        {
            'variable_id': 'root.primary_length.px',
            'component': 'external_pipeline',
            'in_bundle': 'no',
            'label': 'Primary root length (px)',
        },
    ]
    _write_csv(root / 'variable_registry.concrete.csv', rows)
    (root / 'exports' / 'internal_registry.json').write_text(
        json.dumps({'metadata': {'registry_version': '1.2.1', 'export_schema_version': '1.1.0', 'release_status': 'draft', 'artifact': 'internal_registry.json'}, 'variables': rows}),
        encoding='utf-8',
    )
    (root / 'exports' / 'miappe_variables.json').write_text(
        json.dumps({'metadata': {'registry_version': '1.2.1'}, 'variables': [{'observation_variable_id': 'seed.length.mm'}, {'observation_variable_id': 'root.primary_length.px'}]}),
        encoding='utf-8',
    )
    (root / 'exports' / 'brapi_observation_variables.json').write_text(
        json.dumps({'metadata': {'registry_version': '1.2.1'}, 'result': {'data': [{'observationVariableDbId': 'seed.length.mm'}, {'observationVariableDbId': 'root.primary_length.px'}]}}),
        encoding='utf-8',
    )
    return root


def test_registry_scope_selects_only_psi_export(tmp_path):
    root = _make_fake_registry(tmp_path)
    resolved = resolve_registry_root(root)
    rows = load_concrete_rows(resolved)
    selected = select_package_scope_rows(rows)
    assert selected
    assert all(r['component'] == 'psi_export' for r in selected)
    assert any(r['variable_id'] == 'seed.length.mm' for r in selected)
    assert all(r['variable_id'] != 'root.primary_length.px' for r in selected)


def test_write_package_scope_registry_filters_bridge_exports(tmp_path):
    root = _make_fake_registry(tmp_path)
    out = tmp_path / 'out'
    paths = write_package_scope_registry(registry_root=root, out_dir=out)
    internal = json.loads(paths['internal_json'].read_text(encoding='utf-8'))
    miappe = json.loads(paths['miappe_json'].read_text(encoding='utf-8'))
    brapi = json.loads(paths['brapi_json'].read_text(encoding='utf-8'))
    assert [v['variable_id'] for v in internal['variables']] == ['seed.length.mm']
    assert [v['observation_variable_id'] for v in miappe['variables']] == ['seed.length.mm']
    assert [v['observationVariableDbId'] for v in brapi['result']['data']] == ['seed.length.mm']
