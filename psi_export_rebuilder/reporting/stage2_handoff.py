from __future__ import annotations

from pathlib import Path
from typing import Any

from psi_export_rebuilder.packaging.dataset_state import (
    finalize_stage2_metadata_workspace,
    metadata_available,
    write_stage2_refresh_guide,
)
from psi_export_rebuilder.reporting.dataset_readme import write_dataset_readme
from psi_export_rebuilder.rocrate.wrapper import write_rocrate_wrapper


def refresh_stage2_handoff(
    dataset_root: Path,
    *,
    build_rocrate: bool,
    release_profile: str,
    rebuilder_repo_url: str,
    registry_repo_url: str,
    faketotron_repo_url: str,
) -> dict[str, Any]:
    """Refresh Stage-2 dataset-root artifacts after every metadata pass.

    The canonical metadata workspace is finalized first: the Stage-1 ``metadata_review/``
    directory is retired, ``metadata/`` becomes the only editable entry point, and its marker
    records the current UTC refresh time. README/RO-Crate generation therefore never exposes a
    stale parallel review workspace.
    """
    dataset_root = Path(dataset_root)
    result: dict[str, Any] = {}

    workspace = finalize_stage2_metadata_workspace(dataset_root)
    result['stage1_review_marker'] = workspace['marker']
    result['metadata_review_removed'] = bool(workspace.get('metadata_review_removed'))
    result['metadata_refreshed_utc'] = str(workspace.get('metadata_refreshed_utc') or '')

    # Retire NEXT_STEPS and refresh the persistent Stage-2 instructions before the README/crate
    # so all visible handoff files describe the same canonical metadata state.
    result['metadata_refresh_guide'] = write_stage2_refresh_guide(
        dataset_root,
        release_profile=release_profile,
        metadata_bundle_generated=metadata_available(dataset_root),
    )

    crate_exists = (dataset_root / 'ro-crate-metadata.json').exists()
    if build_rocrate and not crate_exists:
        # Seed README so the first crate can reference it.
        write_dataset_readme(
            dataset_root,
            rebuilder_repo_url=rebuilder_repo_url,
            faketotron_repo_url=faketotron_repo_url,
        )
        write_rocrate_wrapper(
            dataset_root,
            rebuilder_repo_url=rebuilder_repo_url,
            registry_repo_url=registry_repo_url,
            faketotron_repo_url=faketotron_repo_url,
        )

    # Final human-facing README: by this point a requested crate exists and is mentioned.
    result['dataset_readme'] = write_dataset_readme(
        dataset_root,
        rebuilder_repo_url=rebuilder_repo_url,
        faketotron_repo_url=faketotron_repo_url,
    )

    if build_rocrate:
        # Final crate pass records the size/metadata of the final README.
        result['ro_crate'] = write_rocrate_wrapper(
            dataset_root,
            rebuilder_repo_url=rebuilder_repo_url,
            registry_repo_url=registry_repo_url,
            faketotron_repo_url=faketotron_repo_url,
        )

    return result
