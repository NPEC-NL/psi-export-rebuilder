from pathlib import Path

from psi_export_rebuilder.packaging.dataset_state import (
    finalize_stage2_metadata_workspace,
    locate_review_inputs,
    promote_review_inputs_to_metadata,
    migrate_legacy_nested_metadata,
    metadata_available,
    dataset_metadata_json_path,
    remove_next_steps,
)


def _write_review_set(root: Path, marker: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / 'dataset_metadata_template.json').write_text('{"marker":"' + marker + '"}', encoding='utf-8')
    (root / 'trayprofiles_review.csv').write_text('a,b\n1,2\n', encoding='utf-8')
    (root / 'external_metadata_template.csv').write_text('species\nArabidopsis\n', encoding='utf-8')


def test_locate_review_inputs_prefers_canonical_metadata_after_stage2(tmp_path: Path):
    _write_review_set(tmp_path / 'metadata_review', 'stage1')
    _write_review_set(tmp_path / 'metadata', 'canonical')
    found = locate_review_inputs(tmp_path)
    assert found.source_kind == 'canonical_metadata'
    assert found.dataset_metadata == tmp_path / 'metadata' / 'dataset_metadata_template.json'


def test_locate_review_inputs_supports_legacy_double_nested_review(tmp_path: Path):
    _write_review_set(tmp_path / 'metadata_review' / 'metadata_review', 'legacy')
    found = locate_review_inputs(tmp_path)
    assert found.source_kind == 'legacy_stage1_review'


def test_promote_then_finalize_makes_metadata_the_only_entry_point(tmp_path: Path):
    _write_review_set(tmp_path / 'metadata_review', 'stage1')
    source = locate_review_inputs(tmp_path)
    promoted = promote_review_inputs_to_metadata(tmp_path, source)
    assert promoted.source_kind == 'canonical_metadata'
    assert promoted.dataset_metadata.exists()
    assert (tmp_path / 'metadata' / 'trayprofiles_review.csv').exists()
    assert (tmp_path / 'metadata' / 'external_metadata_template.csv').exists()
    assert (tmp_path / 'metadata_review').exists()

    summary = finalize_stage2_metadata_workspace(tmp_path)
    assert summary['metadata_review_removed'] is True
    assert not (tmp_path / 'metadata_review').exists()
    marker = tmp_path / 'metadata' / 'STAGE1_REVIEW_WORKSPACE.txt'
    assert marker.exists()
    assert summary['marker'] == marker

    found = locate_review_inputs(tmp_path)
    assert found.source_kind == 'canonical_metadata'
    assert found.source_dir == tmp_path / 'metadata'


def test_migrate_legacy_generated_metadata_without_deleting_conflicts(tmp_path: Path):
    legacy = tmp_path / 'metadata' / 'metadata'
    legacy.mkdir(parents=True)
    (legacy / 'dataset.json').write_text('{"old":true}', encoding='utf-8')
    (legacy / 'observation_units.tsv').write_text('id\n1\n', encoding='utf-8')
    summary = migrate_legacy_nested_metadata(tmp_path)
    assert summary['present'] is True
    assert (tmp_path / 'metadata' / 'dataset.json').exists()
    assert (tmp_path / 'metadata' / 'observation_units.tsv').exists()
    assert not legacy.exists()
    assert metadata_available(tmp_path)
    assert dataset_metadata_json_path(tmp_path) == tmp_path / 'metadata' / 'dataset.json'


def test_remove_next_steps_only_removes_stage1_handoff(tmp_path: Path):
    p = tmp_path / 'NEXT_STEPS.txt'
    p.write_text('stage1', encoding='utf-8')
    assert remove_next_steps(tmp_path) is True
    assert not p.exists()
    assert remove_next_steps(tmp_path) is False
