from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class ReviewInputs:
    dataset_metadata: Path
    trayprofiles_review: Path
    external_metadata: Path | None
    source_dir: Path
    source_kind: str


REVIEW_FILENAMES = (
    'dataset_metadata_template.json',
    'trayprofiles_review.csv',
    'external_metadata_template.csv',
    'dataset_metadata_template_helper.html',
)


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def dataset_metadata_json_path(dataset_root: Path) -> Path:
    """Return the preferred generated dataset.json path, with legacy fallback."""
    dataset_root = Path(dataset_root)
    current = dataset_root / 'metadata' / 'dataset.json'
    if current.exists():
        return current
    legacy = dataset_root / 'metadata' / 'metadata' / 'dataset.json'
    return legacy if legacy.exists() else current


def metadata_available(dataset_root: Path) -> bool:
    return dataset_metadata_json_path(dataset_root).exists()


def locate_review_inputs(dataset_root: Path) -> ReviewInputs:
    """Find editable metadata inputs for Stage 2.

    Priority is intentionally:
      1. metadata/                  - canonical after Stage 2 has run once
      2. metadata_review/           - current Stage-1 review workspace
      3. metadata_review/metadata_review/ - legacy <=0.0.25 layout

    Current Stage-2 runs remove ``metadata_review/`` after its reviewed inputs have been
    promoted. The legacy fallbacks remain here so a product created by an older prerelease can
    be repaired in place once; all later refreshes then start only from ``metadata/``.
    """
    dataset_root = Path(dataset_root)
    candidates = [
        ('canonical_metadata', dataset_root / 'metadata'),
        ('stage1_review', dataset_root / 'metadata_review'),
        ('legacy_stage1_review', dataset_root / 'metadata_review' / 'metadata_review'),
    ]
    checked: list[str] = []
    for kind, directory in candidates:
        dataset_meta = directory / 'dataset_metadata_template.json'
        tray_review = directory / 'trayprofiles_review.csv'
        checked.append(str(directory))
        if dataset_meta.exists() and tray_review.exists():
            external = directory / 'external_metadata_template.csv'
            return ReviewInputs(
                dataset_metadata=dataset_meta,
                trayprofiles_review=tray_review,
                external_metadata=(external if external.exists() else None),
                source_dir=directory,
                source_kind=kind,
            )
    raise FileNotFoundError(
        'Could not find reviewed metadata inputs. Checked:\n  - ' + '\n  - '.join(checked)
    )


def promote_review_inputs_to_metadata(dataset_root: Path, review: ReviewInputs) -> ReviewInputs:
    """Copy the current reviewed inputs into root/metadata as the canonical editable copy.

    The source workspace is deliberately not deleted here. Deletion happens only in the
    Stage-2 handoff finalizer after the current pass has refreshed the generated metadata and
    report state. This makes the promotion itself non-destructive while still ensuring that a
    completed Stage-2 pass leaves only ``metadata/`` as the human-editable entry point.
    """
    dataset_root = Path(dataset_root)
    target_dir = dataset_root / 'metadata'
    target_dir.mkdir(parents=True, exist_ok=True)

    for name in REVIEW_FILENAMES:
        src = review.source_dir / name
        if not src.exists():
            continue
        dst = target_dir / name
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)

    return ReviewInputs(
        dataset_metadata=target_dir / 'dataset_metadata_template.json',
        trayprofiles_review=target_dir / 'trayprofiles_review.csv',
        external_metadata=(target_dir / 'external_metadata_template.csv' if (target_dir / 'external_metadata_template.csv').exists() else None),
        source_dir=target_dir,
        source_kind='canonical_metadata',
    )


def migrate_legacy_nested_metadata(dataset_root: Path) -> dict[str, object]:
    """Flatten legacy metadata/metadata outputs into metadata/ without discarding files.

    Existing files at the new location win. Legacy-only directories/files are moved. This is
    safe to call on every Stage-2 run and allows current releases to repair products created by
    <=0.0.25.
    """
    dataset_root = Path(dataset_root)
    metadata_root = dataset_root / 'metadata'
    legacy = metadata_root / 'metadata'
    summary: dict[str, object] = {'legacy_path': str(legacy), 'migrated': [], 'kept_existing': []}
    if not legacy.exists() or not legacy.is_dir():
        summary['present'] = False
        return summary

    metadata_root.mkdir(parents=True, exist_ok=True)
    summary['present'] = True
    for src in sorted(legacy.iterdir(), key=lambda p: p.name.lower()):
        dst = metadata_root / src.name
        if dst.exists():
            summary['kept_existing'].append(str(dst))
            continue
        shutil.move(str(src), str(dst))
        summary['migrated'].append(str(dst))

    try:
        next(legacy.iterdir())
    except StopIteration:
        legacy.rmdir()
        summary['legacy_removed'] = True
    else:
        summary['legacy_removed'] = False
    return summary


def finalize_stage2_metadata_workspace(dataset_root: Path) -> dict[str, object]:
    """Finalize the Stage-2 metadata workspace and retire ``metadata_review/``.

    Once Stage 2 has run, ``metadata/`` is the only supported human-editable metadata entry
    point. The Stage-1 review directory is removed after its reviewed inputs have already been
    promoted. A small marker remains *inside* ``metadata/`` and is refreshed on every Stage-2
    pass so a user can immediately see when the canonical metadata was last processed.
    """
    dataset_root = Path(dataset_root)
    metadata_root = dataset_root / 'metadata'
    metadata_root.mkdir(parents=True, exist_ok=True)
    refreshed_utc = _now_utc_iso()

    review_root = dataset_root / 'metadata_review'
    review_removed = False
    if review_root.exists():
        shutil.rmtree(review_root)
        review_removed = True

    marker = metadata_root / 'STAGE1_REVIEW_WORKSPACE.txt'
    marker.write_text(
        'Stage-1 metadata review has already been completed for this dataset.\n\n'
        'The former metadata_review/ workspace was promoted into this directory and is no\n'
        'longer a valid editing location. The only metadata entry point for subsequent Stage-2\n'
        'refreshes is this metadata/ directory.\n\n'
        f'Metadata refreshed by Stage 2 (UTC): {refreshed_utc}\n\n'
        'Edit these canonical reviewed inputs as needed, then rerun the same guided script in\n'
        'second-run mode:\n'
        '  - dataset_metadata_template.json\n'
        '  - trayprofiles_review.csv\n'
        '  - external_metadata_template.csv (when used)\n\n'
        'Generated files such as dataset.json, observation_units.tsv, the analysis-table registry\n'
        'bridge, and metadata/registry/ are refreshed from these canonical inputs.\n',
        encoding='utf-8',
    )
    return {
        'marker': marker,
        'metadata_refreshed_utc': refreshed_utc,
        'metadata_review_removed': review_removed,
        'metadata_review_path': str(review_root),
    }


def mark_stage1_review_complete(dataset_root: Path) -> Path:
    """Backward-compatible wrapper returning the canonical Stage-2 workspace marker."""
    return Path(finalize_stage2_metadata_workspace(dataset_root)['marker'])


def remove_next_steps(dataset_root: Path) -> bool:
    path = Path(dataset_root) / 'NEXT_STEPS.txt'
    if not path.exists():
        return False
    path.unlink()
    return True


def write_stage2_refresh_guide(
    dataset_root: Path,
    *,
    release_profile: str = 'archive_optimized',
    metadata_bundle_generated: bool | None = None,
) -> Path:
    """Retire the Stage-1 handoff and write the canonical Stage-2 refresh guide."""
    dataset_root = Path(dataset_root)
    remove_next_steps(dataset_root)
    if metadata_bundle_generated is None:
        metadata_bundle_generated = metadata_available(dataset_root)
    profile_label = (
        'repository-browsable dataset'
        if release_profile == 'repository_browsable'
        else 'archive-optimized/rebuilt dataset'
    )
    status = (
        'The machine-readable metadata/dataset.json is currently present.'
        if metadata_bundle_generated
        else 'The canonical reviewed inputs are present; metadata/dataset.json is generated once its required dataset/study fields pass validation.'
    )
    text = (
        f'This {profile_label} has been through Stage 2 at least once.\n\n'
        'The only supported metadata entry point for all later edits is:\n'
        f'  {dataset_root / "metadata"}\n\n'
        f'{status}\n\n'
        'The Stage-1 metadata_review/ workspace is removed after the first completed Stage-2\n'
        'pass to prevent stale review files from being edited accidentally. The file\n'
        'metadata/STAGE1_REVIEW_WORKSPACE.txt records the latest Stage-2 metadata refresh time.\n\n'
        'After editing metadata/dataset_metadata_template.json, metadata/trayprofiles_review.csv,\n'
        'or metadata/external_metadata_template.csv, rerun the same guided script in second-run mode.\n'
        'Every Stage-2 run refreshes generated metadata artifacts, the root README and, when\n'
        'selected, the RO-Crate wrapper.\n\n'
        'Current root README:\n'
        f'  {dataset_root / "README.md"}\n\n'
        'Generated machine-readable dataset metadata (when complete):\n'
        f'  {dataset_root / "metadata" / "dataset.json"}\n\n'
        'Optional RO-Crate metadata (when enabled):\n'
        f'  {dataset_root / "ro-crate-metadata.json"}\n'
    )
    path = dataset_root / 'METADATA_REFRESH_GUIDE.txt'
    path.write_text(text, encoding='utf-8')
    return path
