# PSI Export Rebuilder

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.22213177.svg)](https://doi.org/10.5281/zenodo.22213177)

`psi_export_rebuilder` converts contextual PSI PlantScreen exports into traceable research datasets, with reviewed metadata, reversible storage transforms, and controlled facility-side recovery.

PSI-system-specific export rules are isolated in adapters. The scanning, metadata, registry, packaging, validation and reconstruction components are reusable. The included HADES adapter supports the Netherlands Plant Eco-phenotyping Centre (NPEC) workflow at Utrecht University.

Repository: <https://github.com/NPEC-NL/psi-export-rebuilder>  
License: BSD 3-Clause (`LICENSE`).

## Workflows

| Goal | Guided command | Result |
|---|---|---|
| A: Archive-optimized release | `python scripts/run_generate_output_product.py` | A research product with optional chunk stores, deduplication and tar/zstd packaging. |
| D: Repository-browsable release | `python scripts/run_generate_datarepo_directory.py` | Individually accessible data files with the same metadata/review model. |
| C: Plain logical dataset | `python scripts/run_restore_plain_dataset.py` | A separate verified plain dataset, accepting loose products or component ZIP bundles. |
| B: Internal-backup regeneration | `python scripts/run_regenerate_internal_backup.py` | `BackupedFiles/` reconstructed using trusted recovery material. |

A and D have two stages. Stage 1 builds the product and review workspace. Stage 2 promotes reviewed inputs into `metadata/`, refreshes manifests, registry artifacts, derived tables, the dataset README and the optional RO-Crate wrapper. Later Stage-2 runs use the canonical metadata rather than repeating heavy storage operations.

C reverses supported packaging, recorded file deduplication and ROOT/FC/VNIR chunk storage. ROOT checks use canonical decoded-pixel hashes, not TIFF-container byte identity. Native FC acquisition tar files remain native records. A restored logical product cannot recover records that were deliberately omitted or removed before packaging.

B accepts archive products, repository directories, C outputs and recognizable raw sensor exports. Plain sources are read directly. Packaged inputs are restored once with the same engine used by C; B moves its own disposable prepared files into the backup rather than making another full dataset copy. `--keep-prepared` explicitly retains an additional plain product. The supplied source is never consumed or deleted.

B and C check free space on the destination volume before writing. They use a recorded original dataset size when available, otherwise a conservative 3-6 times expansion estimate for packaged inputs. Estimates are advisory, not storage reservations. Failed work can be retained for resume or removed with `--discard-on-failure`.

See [README_USER.md](README_USER.md) for complete commands, retention controls, restoration limits and trusted-input requirements.

## Installation

Python 3.10 or newer is required. From the extracted source-release directory:

```bash
python -m venv .venv
# Activate the environment for your shell, then:
python -m pip install .
```

For an editable development checkout, use `python -m pip install -e .` instead. No patch installer or migration script is required.

Core dependencies are declared in `pyproject.toml`. ROOT TIFF workflows require compatible GDAL Python bindings; image-related extras are listed under `[image]`. Install GDAL using the method appropriate to your operating system and Python environment. JPEG XL conversions additionally require `cjxl`/`djxl`. A script copied alone from `scripts/` is not a standalone installation of the rebuilder.

On some Windows systems, inherited directory permissions can require administrator approval on first access to an output. The workflow uses ordinary parent-inherited staging creation and does not reset ACLs or change ownership. Choose an output parent directory accessible to the account running the script.

## Data and metadata

The package inventories measurement and analysis records, converts supported tables to CSV, creates logical and deposited-file manifests, links readable export objects to facility-recovery records, and maintains reviewed experiment metadata. It copies minimal FC and VNIR raw-data loaders into generated datasets and can add a lightweight RO-Crate wrapper.

Generated dataset READMEs describe the release profile and include the selected original data-tree size measured before cleanup and storage optimization. This is a disk-planning reference, not a claim that a reconstructed TIFF has the same encoded byte length. When an old product has no reliable size record, its original size is not invented.

The software does not replace PlantScreen Data Analyzer or the scientific ROOT, fluorescence and hyperspectral analysis pipelines. Mechanical inventory, hash and file-count checks are distinct from biological validation and a facility-side vendor-application round trip.

## HADES variable registry

The default HADES metadata build uses the public registry 1.x contract:

- Repository: <https://github.com/NPEC-NL/hades-registry>
- Registry version and export schema: **1.0.0**
- Pinned commit: `69bcf062271b603ecc558c77ab4eb13e01cee1d7`

The package selects the `component=psi_export` subset. Custom downstream HADES pipeline variables remain in the complete registry. Compatibility checks protect schema and HADES table-family anchors; dataset metadata records the exact registry reference used in each build. Registry checkouts are cached outside generated datasets.

See [REGISTRY_1.0.0_COMPATIBILITY.md](REGISTRY_1.0.0_COMPATIBILITY.md) for the integration contract.

## Method and analysis resources

The maintained entry point for the HADES method paper, experiment records and downstream analysis repositories is the [HADES research-resources hub](https://npec-nl.github.io/hades-research-resources/). Use the hub to locate the appropriate method, data-record and analysis-code citations.

## Repository layout

| Path | Purpose |
|---|---|
| `psi_export_rebuilder/` | Reusable package, including shared restoration and storage-aware backup workflows. |
| `scripts/` | Guided workflows, minimal raw-data loaders and compression benchmarking. |
| `tests/` | Maintained unit and integration regression tests, not generated test logs. |
| `README_USER.md` | User workflow and command reference. |
| `README_DEV.md` | Adapter and developer guidance. |
| `TESTING.md` | Test dependencies and validation boundaries. |
| `CHANGELOG.md` | Release notes and version history. |
| `CITATION.cff` | Machine-readable citation metadata. |

A new PSI installation generally needs an adapter, an audited local variable registry or crosswalk, and fixtures for its export/reconstruction conventions. See `psi_export_rebuilder/adapters/template.py` and [README_DEV.md](README_DEV.md).

## Tests

```bash
python -m pip install -e ".[test]"
python -m pytest -q
```

GDAL- and codec-dependent tests require those dependencies. A skipped integration test is not a successful test of that backend. See [TESTING.md](TESTING.md).

## Citation

Use [CITATION.cff](CITATION.cff) and cite the software version actually used. For an archived release, use the DOI of its matching Zenodo record. Dataset-generation provenance remains associated with the generator version recorded in the dataset; using another version for restoration does not change that provenance. Do not attach a previous release's version-specific DOI or commit to a new software release.
