from pathlib import Path
import json
import re

from psi_export_rebuilder.reporting.stage2_handoff import refresh_stage2_handoff


def test_stage2_handoff_retires_review_workspace_and_refreshes_readme_and_rocrate(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    (meta_dir / 'dataset_metadata_template.json').write_text(json.dumps({
        'bundle': {
            'dataset_id': {'value': 'demo-v1'},
            'title': {'value': 'Demo dataset'},
            'version': {'value': '1.0.0'},
            'citation': {'value': ''},
        },
        'investigation': {'license': {'value': ''}},
        'study': {'studyTitle': {'value': 'Demo study'}},
        'persons': [],
    }), encoding='utf-8')
    (meta_dir / 'external_metadata_template.csv').write_text(
        'study_id,tray_id,observation_unit_id,species,genotype,treatment,microbe_strain,inoculum,media\n'
        'Demo,t1,ou1,Arabidopsis thaliana,Col-0,control,none,none,medium\n',
        encoding='utf-8',
    )
    review = tmp_path / 'metadata_review'
    review.mkdir()
    (review / 'old-review-only.txt').write_text('stale', encoding='utf-8')
    (tmp_path / 'NEXT_STEPS.txt').write_text('old stage 1 handoff', encoding='utf-8')

    out = refresh_stage2_handoff(
        tmp_path,
        build_rocrate=True,
        release_profile='archive_optimized',
        rebuilder_repo_url='https://example.org/rebuilder',
        registry_repo_url='https://example.org/registry',
        faketotron_repo_url='https://example.org/faketotron',
    )
    assert (tmp_path / 'README.md').exists()
    assert (tmp_path / 'ro-crate-metadata.json').exists()
    assert (tmp_path / 'ro_crate' / 'ro-crate-preview.html').exists()
    assert not (tmp_path / 'NEXT_STEPS.txt').exists()
    assert (tmp_path / 'METADATA_REFRESH_GUIDE.txt').exists()
    assert not review.exists()
    marker = meta_dir / 'STAGE1_REVIEW_WORKSPACE.txt'
    assert marker.exists()
    marker_text = marker.read_text(encoding='utf-8')
    assert 'only metadata entry point' in marker_text
    assert re.search(r'Metadata refreshed by Stage 2 \(UTC\): \d{4}-\d{2}-\d{2}T', marker_text)
    assert out['dataset_readme'] == tmp_path / 'README.md'
    assert out['stage1_review_marker'] == marker
    assert out['metadata_review_removed'] is True
    crate = json.loads((tmp_path / 'ro-crate-metadata.json').read_text(encoding='utf-8'))
    readme_ent = next(e for e in crate['@graph'] if e.get('@id') == 'README.md')
    assert int(readme_ent['contentSize']) == (tmp_path / 'README.md').stat().st_size
    mentioned = {r.get('@id') for e in crate['@graph'] if e.get('@id') == './' for r in e.get('mentions', [])}
    assert 'metadata/STAGE1_REVIEW_WORKSPACE.txt' in mentioned


def test_stage2_handoff_updates_marker_time_on_repeated_run(tmp_path: Path):
    meta_dir = tmp_path / 'metadata'
    meta_dir.mkdir(parents=True)
    (meta_dir / 'dataset_metadata_template.json').write_text('{"bundle":{}}', encoding='utf-8')
    (meta_dir / 'trayprofiles_review.csv').write_text('Source File,Row,Position,Plant ID,Plant Name,Plant Info,Valid From,Valid To\n', encoding='utf-8')

    first = refresh_stage2_handoff(
        tmp_path,
        build_rocrate=False,
        release_profile='repository_browsable',
        rebuilder_repo_url='https://example.org/rebuilder',
        registry_repo_url='https://example.org/registry',
        faketotron_repo_url='https://example.org/faketotron',
    )
    marker = meta_dir / 'STAGE1_REVIEW_WORKSPACE.txt'
    first_text = marker.read_text(encoding='utf-8')
    # A second call must still use metadata/ and refresh the marker; exact second-level time may
    # coincide in a fast test, so compare the returned field to the marker rather than require a
    # different timestamp string.
    second = refresh_stage2_handoff(
        tmp_path,
        build_rocrate=False,
        release_profile='repository_browsable',
        rebuilder_repo_url='https://example.org/rebuilder',
        registry_repo_url='https://example.org/registry',
        faketotron_repo_url='https://example.org/faketotron',
    )
    second_text = marker.read_text(encoding='utf-8')
    assert 'Metadata refreshed by Stage 2 (UTC): ' + second['metadata_refreshed_utc'] in second_text
    assert first['stage1_review_marker'] == second['stage1_review_marker'] == marker
    assert first_text
