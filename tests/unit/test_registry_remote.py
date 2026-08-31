from pathlib import Path
import csv
import json
import subprocess

from psi_export_rebuilder.metadata.canonical_registry import materialize_registry_source, resolve_registry_root


def _write_csv(path: Path, rows: list[dict]):
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def _make_git_registry(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / 'registry_repo'
    (repo / 'exports').mkdir(parents=True)
    rows = [{'variable_id': 'seed.length.mm', 'component': 'psi_export', 'in_bundle': 'yes', 'label': 'Seed length (mm)'}]
    _write_csv(repo / 'variable_registry.concrete.csv', rows)
    (repo / 'exports' / 'internal_registry.json').write_text(json.dumps({'metadata': {'registry_version': '1.2.1'}, 'variables': rows}), encoding='utf-8')
    (repo / 'exports' / 'miappe_variables.json').write_text(json.dumps({'variables': []}), encoding='utf-8')
    (repo / 'exports' / 'brapi_observation_variables.json').write_text(json.dumps({'result': {'data': []}}), encoding='utf-8')
    subprocess.run(['git', 'init'], cwd=repo, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    subprocess.run(['git', 'config', 'user.email', 'test@example.org'], cwd=repo, check=True)
    subprocess.run(['git', 'config', 'user.name', 'Test User'], cwd=repo, check=True)
    subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
    subprocess.run(['git', 'commit', '-m', 'init'], cwd=repo, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()
    return repo, sha


def test_materialize_registry_source_supports_git_url(tmp_path: Path):
    repo, sha = _make_git_registry(tmp_path)
    url = repo.resolve().as_uri()
    local = materialize_registry_source(url, ref=sha, cache_dir=tmp_path / 'cache')
    resolved = resolve_registry_root(local)
    assert (resolved / 'variable_registry.concrete.csv').exists()
