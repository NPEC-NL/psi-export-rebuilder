from __future__ import annotations

from pathlib import Path
from typing import Any

from psi_export_rebuilder.reporting.dataset_summary import BIOLOGICAL_FIELDS, collect_dataset_summary
from psi_export_rebuilder.packaging.storage import original_size_readme

DEFAULT_REBUILDER_REPO = 'https://github.com/NPEC-NL/psi-export-rebuilder'
DEFAULT_FAKETOTRON_REPO = 'https://github.com/NPEC-NL/Faketotron'
DEFAULT_HADES_RESOURCES = 'https://npec-nl.github.io/hades-research-resources/'
DEFAULT_HADES_ROOT_REPO = 'https://github.com/NPEC-NL/pyphenotyper/tree/hades-paper-frozen'
DEFAULT_HADES_FC_REPO = 'https://github.com/valerian-meline/HADES_FC'
DEFAULT_HADES_HSI_REPO = 'https://github.com/valerian-meline/HADES_HSI'


def _fmt_list(items: list[str]) -> str:
    return ', '.join(str(item) for item in items) if items else 'n/a'


def _preview_values(values: list[str], *, limit: int = 12) -> str:
    if not values:
        return 'n/a'
    if len(values) <= limit:
        return '; '.join(values)
    return '; '.join(values[:limit]) + f'; ... (+{len(values) - limit} more)'


def _rounds_text(rounds: list[int]) -> str:
    if not rounds:
        return 'round count not recoverable from current inventory'
    rounds = sorted(set(int(v) for v in rounds))
    if len(rounds) <= 15:
        return f'{len(rounds)} distinct rounds ({", ".join(str(v) for v in rounds)})'
    return f'{len(rounds)} distinct rounds (range {rounds[0]}-{rounds[-1]}; see qc/qc_completeness.json for full list)'


def _meaningful_env_files(env_dir: Path) -> list[Path]:
    if not env_dir.exists():
        return []
    ignore = {'_ADD_ENV_PROTOCOL_FILES_HERE.txt', '.DS_Store'}
    return [p for p in sorted(env_dir.rglob('*')) if p.is_file() and p.name not in ignore]


def _biological_summary_table(summary: dict[str, Any]) -> str:
    external = summary.get('external_metadata') or {}
    if not external.get('available'):
        return (
            'No filled `external_metadata_template.csv` was found in the canonical metadata '
            'location at the time this README was refreshed.\n'
        )
    distinct = external.get('distinct') or {}
    labels = {
        'species': 'Species',
        'genotype': 'Genotype',
        'treatment': 'Treatment',
        'microbe_strain': 'Microbe strain',
        'inoculum': 'Inoculum',
        'media': 'Growth medium / media',
    }
    lines = ['| Field | Distinct values | Values |', '|---|---:|---|']
    for field in BIOLOGICAL_FIELDS:
        values = list(distinct.get(field) or [])
        lines.append(f'| {labels[field]} | {len(values)} | {_preview_values(values)} |')
    lines.append('')
    combo_count = external.get('condition_combination_count')
    if combo_count is not None:
        lines.append(
            f'**Distinct biological condition combinations:** {combo_count} '
            '(unique species × genotype × treatment × microbe strain × inoculum × media tuples).'
        )
    return '\n'.join(lines) + '\n'


def _acquisition_summary(summary: dict[str, Any]) -> str:
    sensors = list(summary.get('sensors') or [])
    modalities = list(summary.get('modalities') or [])
    rounds_by_sensor = dict(summary.get('rounds_by_sensor') or {})
    lines = [
        f'- **Sensor families used/present:** {_fmt_list(sensors)}',
        f'- **Acquisition modalities:** {_fmt_list(modalities)}',
    ]
    if sensors:
        lines.append('- **Observed acquisition rounds by sensor:**')
        for sensor in sensors:
            lines.append(f'  - `{sensor}`: {_rounds_text(list(rounds_by_sensor.get(sensor) or []))}')
    else:
        lines.append('- **Observed acquisition rounds by sensor:** n/a')
    return '\n'.join(lines)


def build_dataset_readme_text(
    dataset_root: Path,
    *,
    rebuilder_repo_url: str = DEFAULT_REBUILDER_REPO,
    faketotron_repo_url: str = DEFAULT_FAKETOTRON_REPO,
) -> str:
    dataset_root = Path(dataset_root)
    summary = collect_dataset_summary(dataset_root)
    title = str(summary.get('title') or dataset_root.name)
    dataset_id = str(summary.get('dataset_id') or 'unknown-dataset')
    bundle_version = str(summary.get('bundle_version') or 'unknown')
    citation = str(summary.get('citation') or 'Citation to be added.')
    license_text = str(summary.get('license') or 'License to be added.')
    refreshed = str(summary.get('summary_generated_utc') or 'unknown')
    created = str(summary.get('dataset_created_utc') or '')
    rebuilder_version = str(summary.get('rebuilder_version') or 'unknown')
    study = summary.get('study') or {}
    investigation = summary.get('investigation') or {}
    sensors = list(summary.get('sensors') or [])
    trays = summary.get('tray_count')
    ous = summary.get('observation_unit_count')
    study_ids = list(summary.get('study_ids') or [])
    if summary.get('metadata_bundle_current'):
        metadata_bundle_status = 'generated and current with the canonical reviewed inputs'
    elif summary.get('metadata_bundle_generated'):
        metadata_bundle_status = 'generated, but one or more canonical reviewed inputs are newer; regenerate `metadata/dataset.json` after review is complete'
    else:
        metadata_bundle_status = 'review inputs present; full `metadata/dataset.json` has not yet been generated'

    env_files = _meaningful_env_files(dataset_root / 'env_protocol')
    has_rocrate = (dataset_root / 'ro-crate-metadata.json').exists()
    archive_report = dataset_root / 'reports' / 'run_generate_output_product.json'
    datarepo_report = dataset_root / 'reports' / 'run_generate_datarepo_directory.json'
    release_profile = 'repository-browsable directory' if datarepo_report.exists() else ('archive-optimized product' if archive_report.exists() else 'rebuilt product')
    if datarepo_report.exists():
        profile_note = 'Individual files are preserved under `data/`; deduplication, chunk stores and final folder-level tar.zst bundling are not applied. Optional per-file lossless conversions remain transform-layer outputs.'
    elif archive_report.exists():
        profile_note = 'Selected logical folders may be represented by compressed archives, chunk stores, deduplicated objects or other reversible transforms documented under `transform/`, `reports/` and `qc/`.'
    else:
        profile_note = 'Check the run reports under `reports/` for the exact release profile and transforms.'

    size_block = original_size_readme(dataset_root)
    restore_note = ''
    if archive_report.exists() and not datarepo_report.exists():
        restore_note = (
            f'\n\nTo restore this archive-optimized product to a plain dataset, use '
            f'[Script C]({rebuilder_repo_url}/blob/main/scripts/run_restore_plain_dataset.py) '
            'from an installed PSI Export Rebuilder checkout. Run '
            '`python scripts/run_restore_plain_dataset.py` and select this product root '
            '(containing `data/` or deposited `data.zip`, plus the accompanying components). '
            'It extracts ZIP and tar/zstd packaging, restores recorded deduplication and supported '
            'ROOT/FC/VNIR chunk stores, and checks disk space before writing a separate plain output. '
            'The source product is not modified. The entry script requires the repository modules; '
            'it is not a standalone file.')

    env_block = ''
    if env_files:
        env_block = f'\n- **env_protocol/** — optional environmental protocol/configuration artifacts. PSI `.fyt` files can be inspected or transformed with Faketotron: {faketotron_repo_url}'
    rocrate_block = ''
    if has_rocrate:
        rocrate_block = '\n- **ro-crate-metadata.json** and **ro_crate/** — optional RO-Crate metadata, preview and validation report'

    env_notes = ''
    if env_files:
        env_names = ', '.join(p.name for p in env_files[:10])
        if len(env_files) > 10:
            env_names += ', ...'
        env_notes = f'''\n## Environmental protocol files\n\nIncluded files: {env_names}.\n\nFor visualization or editing of `.fyt` files, see {faketotron_repo_url}.\n'''

    rocrate_notes = ''
    if has_rocrate:
        rocrate_notes = '''\n## RO-Crate wrapper\n\nThis dataset includes a lightweight RO-Crate wrapper:\n\n- `ro-crate-metadata.json`\n- `ro_crate/ro-crate-preview.html`\n- `ro_crate/ro_crate_validation.json`\n\nThe wrapper is supplementary to this README and the machine-readable files under `metadata/`.\n'''

    source_exports = summary.get('source_exports') or {}
    registry_version = source_exports.get('registry_version') or ''
    registry_line = f'- **HADES registry version:** {registry_version}\n' if registry_version else ''
    dataset_created_line = f'- **Generated dataset metadata timestamp (UTC):** {created}\n' if created else ''

    return f'''# {title}\n\nThis is a rebuilt HADES/PlantScreen research dataset generated with `psi_export_rebuilder`. The release combines the acquisition/export records with reviewed biological metadata, machine-variable definitions, manifests and validation artifacts needed for public reuse.\n\n**Release profile:** {release_profile}. {profile_note}{restore_note}\n\n## Dataset at a glance\n\n{size_block}- **Dataset ID:** {dataset_id}\n- **Bundle version:** {bundle_version}\n- **README refreshed (UTC):** {refreshed}\n- **psi_export_rebuilder version:** {rebuilder_version}\n{dataset_created_line}{registry_line}- **Metadata bundle status:** {metadata_bundle_status}\n- **Study title:** {study.get('studyTitle', '') or study.get('study_title', '') or 'to be completed'}\n- **Investigation title:** {investigation.get('investigationTitle', '') or investigation.get('investigation_title', '') or 'to be completed'}\n- **Study IDs:** {_fmt_list(study_ids)}\n- **Physical trays/plates represented:** {trays if trays is not None else 'unknown'}\n- **Observation units represented:** {ous if ous is not None else 'unknown'}\n\n### Acquisition summary\n\n{_acquisition_summary(summary)}\n\n### Reviewed biological metadata summary\n\n{_biological_summary_table(summary)}\n## How to cite\n\nUse the dataset citation recorded in the reviewed/generated metadata once finalized:\n\n> {citation}\n\nLicense:\n\n> {license_text}\n\n## Folder guide\n\n- **data/** — rebuilt PSI export records.\n- **metadata/** — the only canonical Stage-2 metadata workspace: reviewed inputs, generated dataset metadata, observation-unit tables, registry bridge, package-scoped registry artifacts, and the Stage-1 handoff marker. Future metadata refreshes start here.\n- **index/** — manifests and index files.\n- **mapping/** — user-export/internal-recovery equivalence mappings, when available.\n- **transform/** — converted tables and optional reversible transform reports.\n- **qc/** — inventory, mapping, table, transform and release-validation summaries.\n- **reports/** — guided-run and transform reports.\n- **scripts/** — standalone minimal FC and VNIR opening scripts copied with the dataset.{env_block}{rocrate_block}\n\n## Key files\n\n- `metadata/dataset_metadata_template.json` — canonical human-reviewed dataset/study metadata input\n- `metadata/external_metadata_template.csv` — canonical reviewed experiment/tray/observation-unit biological metadata, when used\n- `metadata/trayprofiles_review.csv` — canonical reviewed TrayProfile corrections\n- `metadata/STAGE1_REVIEW_WORKSPACE.txt` — confirms Stage 1 has been consumed and records the latest Stage-2 metadata refresh time\n- `metadata/dataset.json` — generated machine-readable dataset description when the required metadata are complete\n- `metadata/metadata_validation.json` — latest required-field validation status for the dataset metadata template\n- `metadata/observation_units.tsv` — normalized observation-unit table when generated\n- `metadata/analysis_table_registry_bridge.tsv` — bridge from PSI analysis tables to canonical variables when generated\n- `metadata/registry/` — package-scoped HADES variable-registry artifacts when generated\n- `index/manifest.jsonl` — dataset manifest\n- `qc/qc_completeness.json` — observed sensor/plate/round inventory used by this README for acquisition-round summaries\n- `reports/run_generate_output_product.md` or `reports/run_generate_datarepo_directory.md` — human-readable run history\n\n## Minimal raw-data loaders\n\nThe `scripts/` directory contains standalone examples copied from the rebuilder release:\n\n- `scripts/minimal_load_fc_raw.py` — inspect native FC/FluorCam acquisition archives and `.dumm` image members\n- `scripts/minimal_load_vnir_raw.py` — inspect VNIR BIL/HDR records\n\nThese loaders demonstrate independent access to deposited raw formats; they are not the HADES scientific analysis pipelines.\n\n## Updating reviewed metadata after Stage 2\n\nEvery Stage-2 run refreshes this README from the latest files under `metadata/` and the current QC/index records. After the first completed Stage-2 pass, the temporary `metadata_review/` workspace is removed; all later edits start only from `metadata/`. `metadata/STAGE1_REVIEW_WORKSPACE.txt` records the latest metadata refresh time. `NEXT_STEPS.txt` is reserved for Stage 1 and is retired when Stage 2 is entered; use `METADATA_REFRESH_GUIDE.txt` after that point.\n\nStage 2 always rebuilds the observation-unit table, registry snapshot and analysis-table registry bridge. `metadata/dataset.json` is regenerated when the required dataset/study fields pass validation; `metadata/metadata_validation.json` records any fields that still block that final file. The README and optional RO-Crate wrapper are refreshed on every Stage-2 pass.\n\n## Scripts and source code\n\nThis dataset was generated with PSI Export Rebuilder:\n\n- {rebuilder_repo_url}\n\nThe package-scoped registry is derived from the public HADES variable registry. HADES method-paper and resource links are maintained at:

- {DEFAULT_HADES_RESOURCES}

Published downstream analysis repositories currently linked from that resource hub include:

- ROOT/root-architecture analysis: {DEFAULT_HADES_ROOT_REPO}
- fluorescence analysis: {DEFAULT_HADES_FC_REPO}
- VNIR hyperspectral analysis: {DEFAULT_HADES_HSI_REPO}\n{env_notes}{rocrate_notes}\n## Notes\n\n- The biological summary above is calculated from the current canonical `external_metadata_template.csv`; values are not inferred when the file is absent.\n- Round counts are taken from the Stage-1 observed-inventory QC report when available, because archive-mode packaging may no longer expose every acquisition filename directly.\n- Spreadsheet-style exports are standardized to CSV where practical while source provenance is retained.\n- Repository-browsable products intentionally preserve one file per logical source record where practical, including native FC acquisition tar archives.\n'''


def write_dataset_readme(
    dataset_root: Path,
    *,
    rebuilder_repo_url: str = DEFAULT_REBUILDER_REPO,
    faketotron_repo_url: str = DEFAULT_FAKETOTRON_REPO,
) -> Path:
    dataset_root = Path(dataset_root)
    out = dataset_root / 'README.md'
    out.write_text(
        build_dataset_readme_text(
            dataset_root,
            rebuilder_repo_url=rebuilder_repo_url,
            faketotron_repo_url=faketotron_repo_url,
        ),
        encoding='utf-8',
    )
    legacy = dataset_root / 'README_DATASET.md'
    if legacy.exists():
        legacy.unlink()
    return out
