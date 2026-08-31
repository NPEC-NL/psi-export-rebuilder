# PSI Export Rebuilder

`psi_export_rebuilder` converts contextual exports from PSI PlantScreen™ systems into traceable, repository-ready research datasets while preserving the provenance needed for controlled facility-side recovery and reanalysis.

Version **0.1.0** is the first public release of the software. It packages the workflow used for the HADES data release at the Netherlands Plant Eco-phenotyping Centre (NPEC), Utrecht University, and is designed so that PSI-system-specific export rules can be isolated in adapters while the scanning, metadata, registry, packaging, validation and reconstruction logic remains reusable.

Repository: <https://github.com/NPEC-NL/psi-export-rebuilder>

License: **BSD 3-Clause** (`LICENSE`)

## What the software does

The rebuilder starts from the readable PlantScreen Data Analyzer plain export. It can:

- inventory `Measurement` and `Analysis` records across the exported sensor tree;
- convert supported spreadsheet tables to open CSV representations while retaining source provenance;
- build logical and deposited-file manifests with content hashes;
- map readable export objects to facility recovery records when trusted recovery material is available;
- generate and refresh reviewed experiment metadata through a two-stage workflow, including structured MIAPPE person/contact cardinality without delimiter-based alignment;
- select a package-scoped subset of the governed HADES variable registry;
- create repository-browsable or archive-optimized physical representations of the same logical research product;
- validate reversible transforms and controlled recovery mappings;
- copy minimal standalone loaders for HADES fluorescence and VNIR raw formats into generated datasets;
- generate a dataset README and an optional lightweight RO-Crate wrapper during Stage 2.

The package does not replace PlantScreen Data Analyzer or the scientific ROOT, fluorescence and hyperspectral analysis pipelines. PlantScreen remains the supported acquisition/reanalysis environment; the rebuilder prepares the public research-data representation and the provenance bridge around it.

## Release profiles

Two guided entry points share the same metadata and validation model:

| Profile | Script | Intended use |
|---|---|---|
| Repository-browsable directory | `python scripts/run_generate_datarepo_directory.py` | Repositories that expose folders/files individually or through APIs. Keeps native files visible and skips deduplication, chunk stores and final folder bundling. |
| Archive-optimized product | `python scripts/run_generate_output_product.py` | Long-term retention, transfer, cold storage, or repositories where file count/storage volume are limiting. May use reversible chunking, deduplication and tar/zstd packaging. |

Both scripts use two stages. Stage 1 builds the working data product and temporary review workspace. Stage 2 promotes the reviewed inputs into the canonical `metadata/` directory, refreshes all buildable metadata artifacts, removes the old `metadata_review/` workspace after the first completed Stage-2 pass, refreshes the dataset-root `README.md` on every run, copies minimal loaders, refreshes the handoff state, and can generate the RO-Crate wrapper.

See [`README_USER.md`](README_USER.md) for the guided workflow, command-line examples and restoration procedures.

## HADES variable registry

The public 0.1.0 rebuilder release is aligned to the first public HADES registry release:


Pinned remote registry checkouts are cached outside generated datasets. A legacy `metadata/_registry_cache` from an earlier pre-release build is cleanup-only state and is not part of the dataset metadata; Windows file locks on that legacy cache do not abort Stage 2.
- registry repository: <https://github.com/NPEC-NL/hades-registry>
- registry version: **1.0.0**
- export schema: **1.0.0**
- pinned registry commit: `69bcf062271b603ecc558c77ab4eb13e01cee1d7` (`69bcf06`)

Registry 1.0.0 establishes stable public `variableId` values and a public 1.x export contract. The rebuilder consumes the `component=psi_export` subset that corresponds directly to PlantScreen/Boxeed export records; custom downstream HADES pipeline variables remain in the full registry and are not copied into acquisition-level packages by default.

The runtime compatibility guard checks the public 1.x schema contract and the stable table-family anchors for any HADES FC/VNIR families present in the selected registry. The 0.1.0 release validation fixture additionally verifies all seven raw Boxeed measurement identities against the public HADES 1.0.0 baseline. This keeps the generic registry interface usable for package-scoped or other PlantScreen-system registries while protecting the HADES mappings used by this release. Dataset metadata records the exact registry reference used for a build.

See [`REGISTRY_1.0.0_COMPATIBILITY.md`](REGISTRY_1.0.0_COMPATIBILITY.md) for the integration contract.

## HADES method and analysis resources

The stable entry point for the HADES method paper, experiment records, analysis code and related resources is:

- **HADES research resources:** <https://npec-nl.github.io/hades-research-resources/>

The HADES method manuscript is under review; its final DOI will be added to that landing page without changing this software release.

Downstream repositories currently linked from the resource hub are:

- **ROOT / root architecture (frozen method-paper branch):** <https://github.com/NPEC-NL/pyphenotyper/tree/hades-paper-frozen>
- **Fluorescence analysis (HADES_FC):** <https://github.com/valerian-meline/HADES_FC>
- **VNIR hyperspectral analysis (HADES_HSI):** <https://github.com/valerian-meline/HADES_HSI>

The HADES resource hub is the stable project-level reference and will carry the final method-paper DOI when available.

## Package layout

- `psi_export_rebuilder/` — reusable Python package
- `scripts/` — guided release generators, restoration helpers, minimal raw-data loaders and benchmark helpers
- `tests/` — unit/regression tests
- `README_USER.md` — user workflow and commands
- `README_DEV.md` — adapter/developer notes
- `TESTING.md` — validation scope and release checks
- `REGISTRY_1.0.0_COMPATIBILITY.md` — public registry integration contract
- `CHANGELOG.md` — public release history
- `LICENSE` — BSD 3-Clause license

## Installation

Python 3.10 or newer is required.

```bash
python -m venv .venv
# activate the environment for your shell
pip install -e .
```

Core dependencies are installed from `pyproject.toml`. Image-oriented workflows may additionally require Pillow, GDAL, `blake3` and the external JPEG XL command-line tools when the optional PNG-to-JXL transform is selected.

## Adapting the rebuilder to another PSI system

The public release includes the HADES adapter and a commented template at `psi_export_rebuilder/adapters/template.py`. A new PSI/PlantScreen installation normally needs:

1. a system adapter describing exported sensor names, file families and filename/table conventions;
2. a system-specific audited variable registry or crosswalk for the variables that installation emits;
3. fixtures covering the local export layout and any system-specific reconstruction behavior.

The generic release operations do not need to be copied into a second project when their input contracts remain unchanged.

## Validation scope

The included QC modules validate release integrity: observed file inventory, table readability, manifest coverage, registry integration, mapping integrity, reversible-transform restoration and raw-format opening. They do not claim to validate biological repeatability, downstream segmentation accuracy, fluorescence signal quality or cross-sensor registration; those belong to the corresponding scientific methods and analysis pipelines.

Run the packaged tests with:

```bash
python -m pytest -q
```

See [`TESTING.md`](TESTING.md) for the current regression coverage.

## Citation

A software DOI will be added after the public release record is frozen. Until then, cite the repository URL and version `0.1.0`:

> PSI Export Rebuilder, version 0.1.0. NPEC-NL. <https://github.com/NPEC-NL/psi-export-rebuilder>

For HADES datasets, also use the HADES research-resources landing page to locate the current method-paper and data-record citations.
