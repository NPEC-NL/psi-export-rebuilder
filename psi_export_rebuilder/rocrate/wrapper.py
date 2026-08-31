from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from psi_export_rebuilder.packaging.dataset_state import dataset_metadata_json_path
from psi_export_rebuilder.metadata.review import normalize_persons
from psi_export_rebuilder.reporting.dataset_summary import collect_dataset_summary

DEFAULT_REBUILDER_REPO = 'https://github.com/NPEC-NL/psi-export-rebuilder'
DEFAULT_REGISTRY_REPO = 'https://github.com/NPEC-NL/hades-registry'
DEFAULT_FAKETOTRON_REPO = 'https://github.com/NPEC-NL/Faketotron'
# Use one stable RO-Crate release consistently for both context and conformsTo.
ROCRATE_CONTEXT = 'https://w3id.org/ro/crate/1.1/context'
ROCRATE_SPEC = 'https://w3id.org/ro/crate/1.1'


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding='utf-8'))


def _safe_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _normalize_orcid(value: str) -> str:
    value = (value or '').strip()
    if not value:
        return ''
    if value.startswith('http://') or value.startswith('https://'):
        return value
    if value.lower().startswith('orcid.org/'):
        return 'https://' + value
    return value


def _extract_people(meta: dict[str, Any]) -> list[dict[str, Any]]:
    sections: list[Any] = []
    if isinstance(meta.get('persons'), list):
        sections.extend(meta['persons'])
    for key in ('investigation', 'study'):
        sec = meta.get(key) or {}
        if isinstance(sec, dict) and isinstance(sec.get('persons'), list):
            sections.extend(sec['persons'])

    people: list[dict[str, Any]] = []
    for item in normalize_persons(sections):
        name = str(item.get('personName') or '').strip()
        email = str(item.get('personEmail') or '').strip()
        orcid = _normalize_orcid(str(item.get('personId') or ''))
        roles = [str(v).strip() for v in item.get('personRole', []) if str(v).strip()]
        affiliations = [str(v).strip() for v in item.get('personAffiliation', []) if str(v).strip()]
        if name or email or orcid or roles or affiliations:
            people.append({
                'name': name,
                'email': email,
                'orcid': orcid,
                'roles': roles,
                'affiliations': affiliations,
            })

    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, Any]] = []
    for person in people:
        key = (person.get('name', ''), person.get('email', ''), person.get('orcid', ''))
        if key not in seen:
            seen.add(key)
            out.append(person)
    return out

def _meaningful_env_files(env_dir: Path) -> list[Path]:
    if not env_dir.exists():
        return []
    ignore = {'_ADD_ENV_PROTOCOL_FILES_HERE.txt', '.DS_Store'}
    return [p for p in sorted(env_dir.rglob('*')) if p.is_file() and p.name not in ignore]


def _encoding_format(path: Path) -> str:
    suffix = path.suffix.lower()
    return {
        '.md': 'text/markdown', '.txt': 'text/plain', '.json': 'application/json',
        '.jsonl': 'application/x-ndjson', '.csv': 'text/csv', '.tsv': 'text/tab-separated-values',
        '.html': 'text/html', '.xml': 'application/xml', '.png': 'image/png', '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg', '.tif': 'image/tiff', '.tiff': 'image/tiff', '.zip': 'application/zip',
    }.get(suffix, 'application/octet-stream')


def _describe_data_entity(path: Path, dataset_root: Path) -> dict[str, Any]:
    rel = path.relative_to(dataset_root).as_posix()
    if path.is_dir():
        return {'@id': rel + '/', '@type': 'Dataset', 'name': path.name}
    ent: dict[str, Any] = {
        '@id': rel,
        '@type': 'File',
        'name': path.name,
        'encodingFormat': _encoding_format(path),
    }
    try:
        ent['contentSize'] = str(path.stat().st_size)
    except OSError:
        pass
    return ent


def build_rocrate_wrapper(dataset_root: Path, *, rebuilder_repo_url: str = DEFAULT_REBUILDER_REPO, registry_repo_url: str = DEFAULT_REGISTRY_REPO, faketotron_repo_url: str = DEFAULT_FAKETOTRON_REPO) -> dict[str, Any]:
    dataset_root = Path(dataset_root).resolve()
    meta_path = dataset_metadata_json_path(dataset_root)
    meta = _load_json(meta_path) if meta_path.exists() else {}
    summary = collect_dataset_summary(dataset_root)
    # Keep RO-Crate refresh useful while the full metadata bundle is still being reviewed.
    # The current canonical template is authoritative for human-edited values, including on
    # reruns where an older dataset.json is still present. Generated metadata contribute
    # richer fields that are not represented in the editable template.
    for key, summary_key in (
        ('title', 'title'),
        ('dataset_id', 'dataset_id'),
        ('version', 'bundle_version'),
        ('citation', 'citation'),
        ('license', 'license'),
    ):
        value = summary.get(summary_key)
        if value not in (None, '', 'unknown', 'unknown-dataset', 'Citation to be added.', 'License to be added.'):
            meta[key] = value
    if summary.get('study'):
        meta['study'] = summary.get('study') or {}
    if summary.get('investigation'):
        meta['investigation'] = summary.get('investigation') or {}
    if summary.get('persons'):
        meta['persons'] = summary.get('persons') or []
    env_dir = dataset_root / 'env_protocol'
    env_files = _meaningful_env_files(env_dir)

    graph: list[dict[str, Any]] = [{
        '@id': 'ro-crate-metadata.json',
        '@type': 'CreativeWork',
        'conformsTo': {'@id': ROCRATE_SPEC},
        'about': {'@id': './'},
        'name': 'RO-Crate Metadata Document',
    }]

    title = meta.get('title') or dataset_root.name
    description = meta.get('description') or (meta.get('study') or {}).get('studyDescription') or 'PlantScreen research dataset release'
    dataset_ent: dict[str, Any] = {
        '@id': './',
        '@type': 'Dataset',
        'name': title,
        'description': _safe_text(description),
        'version': _safe_text(meta.get('version') or ''),
        'identifier': _safe_text(meta.get('dataset_id') or ''),
        'hasPart': [],
        'mentions': [],
    }
    if meta.get('created_utc'):
        dataset_ent['datePublished'] = _safe_text(meta.get('created_utc'))
    dataset_ent['dateModified'] = _safe_text(summary.get('summary_generated_utc') or '')
    dataset_ent['additionalProperty'] = [
        {'@type': 'PropertyValue', 'name': 'tray_count', 'value': _safe_text(summary.get('tray_count'))},
        {'@type': 'PropertyValue', 'name': 'observation_unit_count', 'value': _safe_text(summary.get('observation_unit_count'))},
        {'@type': 'PropertyValue', 'name': 'sensor_families', 'value': ', '.join(summary.get('sensors') or [])},
        {'@type': 'PropertyValue', 'name': 'modalities', 'value': ', '.join(summary.get('modalities') or [])},
    ]
    lic = meta.get('license')
    if lic:
        lic_txt = _safe_text(lic)
        if lic_txt.startswith(('http://', 'https://')):
            dataset_ent['license'] = {'@id': lic_txt}
            graph.append({'@id': lic_txt, '@type': 'CreativeWork', 'name': lic_txt})
        else:
            dataset_ent['license'] = lic_txt
    if meta.get('citation'):
        dataset_ent['citation'] = _safe_text(meta.get('citation'))

    key_paths = [
        dataset_root / 'README.md',
        dataset_root / 'metadata',
        dataset_root / 'index',
        dataset_root / 'qc',
        dataset_root / 'reports',
        dataset_root / 'scripts',
        dataset_root / 'data',
    ]
    if (dataset_root / 'mapping').exists():
        key_paths.append(dataset_root / 'mapping')
    if (dataset_root / 'transform').exists():
        key_paths.append(dataset_root / 'transform')

    for path in key_paths:
        if path.exists():
            ent = _describe_data_entity(path, dataset_root)
            graph.append(ent)
            dataset_ent['hasPart'].append({'@id': ent['@id']})

    for rel in [
        'metadata/dataset.json',
        'metadata/dataset_metadata_template.json',
        'metadata/STAGE1_REVIEW_WORKSPACE.txt',
        'metadata/metadata_validation.json',
        'metadata/observation_units.tsv',
        'metadata/analysis_table_registry_bridge.tsv',
        'index/manifest.jsonl',
        'qc/qc_technical_validation.md',
        'reports/run_generate_output_product.md',
        'reports/run_generate_datarepo_directory.md',
    ]:
        p = dataset_root / rel
        if p.exists():
            ent = _describe_data_entity(p, dataset_root)
            graph.append(ent)
            dataset_ent['mentions'].append({'@id': ent['@id']})

    authors: list[dict[str, str]] = []
    for i, person in enumerate(_extract_people(meta), start=1):
        pid = person.get('orcid') or f'#person-{i}'
        ent: dict[str, Any] = {'@id': pid, '@type': 'Person', 'name': person.get('name') or f'Person {i}'}
        if person.get('email'):
            ent['email'] = person['email']
        if person.get('roles'):
            ent['roleName'] = person['roles'] if len(person['roles']) > 1 else person['roles'][0]
        if person.get('affiliations'):
            ent['affiliation'] = person['affiliations'] if len(person['affiliations']) > 1 else person['affiliations'][0]
        graph.append(ent)
        authors.append({'@id': pid})
    if authors:
        dataset_ent['author'] = authors

    uu_id = 'https://ror.org/04pp8hn57'
    graph.append({'@id': uu_id, '@type': 'Organization', 'name': 'Utrecht University'})
    dataset_ent['publisher'] = {'@id': uu_id}

    software = [
        (rebuilder_repo_url, 'psi_export_rebuilder'),
        (registry_repo_url, 'hades-registry'),
    ]
    if env_files:
        software.append((faketotron_repo_url, 'Faketotron'))
    for sid, sname in software:
        graph.append({'@id': sid, '@type': 'SoftwareSourceCode', 'name': sname})
        dataset_ent['mentions'].append({'@id': sid})

    graph.append({'@id': ROCRATE_SPEC, '@type': 'CreativeWork', 'name': 'RO-Crate 1.1'})

    if env_files:
        env_ent: dict[str, Any] = {'@id': 'env_protocol/', '@type': 'Dataset', 'name': 'Environmental protocol artifacts', 'hasPart': []}
        for p in env_files:
            fent = _describe_data_entity(p, dataset_root)
            graph.append(fent)
            env_ent['hasPart'].append({'@id': fent['@id']})
        graph.append(env_ent)
        dataset_ent['hasPart'].append({'@id': 'env_protocol/'})
        dataset_ent['mentions'].append({'@id': 'env_protocol/'})

    graph.insert(1, dataset_ent)
    return {'@context': ROCRATE_CONTEXT, '@graph': graph}


def validate_rocrate_wrapper(crate: dict[str, Any]) -> dict[str, Any]:
    """Perform a lightweight internal validity check before writing the wrapper."""
    errors: list[str] = []
    warnings: list[str] = []
    if crate.get('@context') != ROCRATE_CONTEXT:
        errors.append(f'Unexpected @context: {crate.get("@context")!r}')
    graph = crate.get('@graph')
    if not isinstance(graph, list):
        return {'valid': False, 'errors': ['@graph must be a list'], 'warnings': warnings}

    ids = {str(e.get('@id')) for e in graph if isinstance(e, dict) and e.get('@id')}
    meta = next((e for e in graph if isinstance(e, dict) and e.get('@id') == 'ro-crate-metadata.json'), None)
    root = next((e for e in graph if isinstance(e, dict) and e.get('@id') == './'), None)
    if not meta:
        errors.append('Missing ro-crate-metadata.json entity')
    else:
        if (meta.get('about') or {}).get('@id') != './':
            errors.append('Metadata descriptor must point about to ./')
        if (meta.get('conformsTo') or {}).get('@id') != ROCRATE_SPEC:
            errors.append('Metadata descriptor has inconsistent RO-Crate conformsTo')
    if not root:
        errors.append('Missing root Dataset entity ./')
    else:
        if root.get('@type') != 'Dataset' and 'Dataset' not in (root.get('@type') or []):
            errors.append('Root entity ./ is not a Dataset')
        for field in ('hasPart', 'mentions', 'author'):
            for ref in root.get(field, []) or []:
                rid = ref.get('@id') if isinstance(ref, dict) else None
                if rid and rid not in ids and not str(rid).startswith(('http://', 'https://', '#')):
                    errors.append(f'Unresolved {field} reference: {rid}')
        pub = root.get('publisher')
        if isinstance(pub, dict):
            rid = pub.get('@id')
            if rid and rid not in ids and not str(rid).startswith(('http://', 'https://')):
                errors.append(f'Unresolved publisher reference: {rid}')
    if len(ids) != len([e for e in graph if isinstance(e, dict) and e.get('@id')]):
        warnings.append('Duplicate @id values are present in @graph')
    return {'valid': not errors, 'errors': errors, 'warnings': warnings, 'entity_count': len(graph)}


def _build_preview_html(crate: dict[str, Any], *, title: str) -> str:
    dataset = next((e for e in crate.get('@graph', []) if e.get('@id') == './'), {})
    parts = dataset.get('hasPart', []) or []
    mentions = dataset.get('mentions', []) or []
    parts_html = ''.join(f'<li><code>{html.escape(str(p.get("@id", "")))}</code></li>' for p in parts)
    mentions_html = ''.join(f'<li><code>{html.escape(str(p.get("@id", "")))}</code></li>' for p in mentions)
    return f'''<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)} - RO-Crate preview</title>\n<style>body{{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;line-height:1.5}}code{{background:#f4f4f4;padding:0.1rem 0.25rem}}</style></head>\n<body>\n<h1>{html.escape(title)}</h1>\n<p>This preview summarizes the lightweight RO-Crate wrapper generated by <code>psi_export_rebuilder</code>. The machine-readable document is <code>../ro-crate-metadata.json</code>.</p>\n<h2>Root dataset</h2>\n<ul>\n<li><strong>Name:</strong> {html.escape(str(dataset.get('name','')))}</li>\n<li><strong>Identifier:</strong> {html.escape(str(dataset.get('identifier','')))}</li>\n<li><strong>Version:</strong> {html.escape(str(dataset.get('version','')))}</li>\n</ul>\n<h2>Key parts</h2><ul>{parts_html}</ul>\n<h2>Mentions / related resources</h2><ul>{mentions_html}</ul>\n</body></html>'''


def write_rocrate_wrapper(dataset_root: Path, *, out_dir: Path | None = None, rebuilder_repo_url: str = DEFAULT_REBUILDER_REPO, registry_repo_url: str = DEFAULT_REGISTRY_REPO, faketotron_repo_url: str = DEFAULT_FAKETOTRON_REPO) -> dict[str, Path]:
    dataset_root = Path(dataset_root).resolve()
    out_dir = Path(out_dir).resolve() if out_dir else dataset_root / 'ro_crate'
    out_dir.mkdir(parents=True, exist_ok=True)

    crate = build_rocrate_wrapper(dataset_root, rebuilder_repo_url=rebuilder_repo_url, registry_repo_url=registry_repo_url, faketotron_repo_url=faketotron_repo_url)
    validation = validate_rocrate_wrapper(crate)
    validation_path = out_dir / 'ro_crate_validation.json'
    validation_path.write_text(json.dumps(validation, indent=2, ensure_ascii=False), encoding='utf-8')
    if not validation['valid']:
        raise ValueError('RO-Crate wrapper validation failed: ' + '; '.join(validation['errors']))

    metadata_path = dataset_root / 'ro-crate-metadata.json'
    metadata_path.write_text(json.dumps(crate, indent=2, ensure_ascii=False), encoding='utf-8')
    preview_path = out_dir / 'ro-crate-preview.html'
    dataset = next((e for e in crate.get('@graph', []) if e.get('@id') == './'), {})
    preview_path.write_text(_build_preview_html(crate, title=str(dataset.get('name') or dataset_root.name)), encoding='utf-8')
    readme_path = out_dir / 'README_RO_CRATE.md'
    readme_path.write_text(
        'This folder contains a lightweight RO-Crate wrapper generated by psi_export_rebuilder.\n\n'
        '- `../ro-crate-metadata.json` is the machine-readable RO-Crate 1.1 metadata document.\n'
        '- `ro-crate-preview.html` is a human-readable preview.\n'
        '- `ro_crate_validation.json` records the internal structural validation performed before writing the crate.\n\n'
        'The wrapper describes the frozen dataset release and key linked resources; it is not intended to capture complete workflow-run provenance.\n',
        encoding='utf-8',
    )
    report_path = out_dir / 'ro_crate_generation_report.json'
    report_path.write_text(json.dumps({
        'dataset_root': str(dataset_root),
        'metadata_path': str(metadata_path),
        'preview_path': str(preview_path),
        'readme_path': str(readme_path),
        'validation_path': str(validation_path),
        'rocrate_spec': ROCRATE_SPEC,
    }, indent=2), encoding='utf-8')
    return {
        'metadata_json': metadata_path,
        'preview_html': preview_path,
        'readme': readme_path,
        'validation': validation_path,
        'report': report_path,
    }
