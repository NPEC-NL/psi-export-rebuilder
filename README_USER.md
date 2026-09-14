# PSI Export Rebuilder (User Guide)

## What this tool does

Given a PSI **user export** (and optionally an **internal backup export**), this tool can:

1) **Scan** the export and report which sensors/tables are used vs unused.
2) Review and, if needed, **correct TrayProfiles metadata** (`Plant Name` / `Plant Info`) before index generation.
3) **Index** the export into a lightweight `manifest.jsonl` (file-level records) and `trayprofiles_index.json`.
4) **Map** user-export ↔ internal-backup using hashes (integrity/provenance).
5) Apply **lossless transforms** when appropriate:
   - optional PNG → **lossless JXL** as a transform-layer choice in a repository-browsable tree when selected
   - TIFF `*_Original.tif` → **chunk store** for archive-optimized retention products
   - XLSX/CSV tables → canonical **CSV** (stringified values)
6) Run **mechanical QC** and helper technical-validation summaries.
7) Optionally build an **in-place file-level deduplication** from the logical `/data` tree before final compression when using the archive-optimized profile.
8) Prepare **two-stage metadata review/build** aligned to MIAPPE Investigation / Study / observed-variable metadata needs.
9) Produce either a **repository-browsable data directory** or an **archive-optimized product**.
10) Write **human-friendly and machine-readable run reports** (`.md` + `.json`).


## Publication context

This package is part of a linked publication workflow:

- HADES method paper and project resources: [HADES research resources](https://npec-nl.github.io/hades-research-resources/) — maintained links to the method paper, experiment records and downstream analysis code
- HADES variable registry: [NPEC-NL/hades-registry](https://github.com/NPEC-NL/hades-registry) — public registry 1.0.0 is the baseline for this package
- ROOT/root-architecture analysis: [pyphenotyper — `hades-paper-frozen`](https://github.com/NPEC-NL/pyphenotyper/tree/hades-paper-frozen)
- fluorescence analysis: [HADES_FC](https://github.com/valerian-meline/HADES_FC)
- VNIR hyperspectral analysis: [HADES_HSI](https://github.com/valerian-meline/HADES_HSI)

The current repository focuses on PSI export rebuilding, release packaging, metadata harmonization, and release-level technical validation.

## Installation

Typical usage is:

- unzip / clone this repository
- install dependencies into a virtualenv
- run via `python -m psi_export_rebuilder.cli ...` or install as editable package.

> The archive-optimized packaging workflow requires `zstandard`.
> The default ROOT TIFF chunking workflow also requires GDAL (`osgeo.gdal`).


## Two release profiles

The package supports two complementary usage modes. Choose the one that matches the storage/repository target.

| Profile | Guided script | Best for | Data-tree behavior |
|---|---|---|---|
| **Repository-browsable directory** | `scripts/run_generate_datarepo_directory.py` | Live data repositories, online content pages, API/file-level fetching, bioimage/phenotyping repositories | Preserves one file per source record under `data/`; skips deduplication, chunk stores, and final folder-level tar.zst bundling; optionally converts selected PNGs to pixel-exact JXL as a documented transform, not as a native adapter format |
| **Archive-optimized product** | `scripts/run_generate_output_product.py` | Long-term retention, transfer, cold storage, and repositories where fewer files or lower storage use are required | May use cleanup, chunking, deduplication and final compression with restoration reports |

Both profiles use the same review and metadata architecture. Both can build export/backup mappings for full releases. For selected subsets, `ExtraForReconstruct/` is available, but should be used sparingly in public data repositories because it may add files that are present only to maintain a facility-side reconstruction route.

## Common CLI commands

### 1) Scan a user export

```bash
psi-rebuild scan --user-export /path/to/USER_EXPORT --out out/scan --remove-empty
```

### 2) Build a lightweight manifest

```bash
psi-rebuild index --user-export /path/to/USER_EXPORT --out out/index
```

### 3) Map user export ↔ internal backup

```bash
psi-rebuild map --user-export /path/to/USER_EXPORT --backup-export /path/to/BACKUP_EXPORT --out out/map
```

### 4) Lossless transforms

Convert tables to CSV:

```bash
psi-rebuild transform --user-export /path/to/USER_EXPORT --out out/transform --xlsx-csv
```

Chunk TIFF originals:

```bash
psi-rebuild transform --user-export /path/to/USER_EXPORT --out out/transform --tif-chunk
```

PNG → lossless JXL (only for directories you specify):

```bash
psi-rebuild transform \
  --user-export /path/to/USER_EXPORT \
  --out out/transform \
  --png-jxl-dir RGB1/Measurement \
  --jxl-encode cjxl --jxl-decode djxl \
  --validate-jxl-sample 10
```

### 5) Mechanical QC

```bash
psi-rebuild qc --user-export /path/to/USER_EXPORT --out out/qc --round-check
```

If you also have mapping or transform logs:

```bash
psi-rebuild qc \
  --user-export /path/to/USER_EXPORT \
  --out out/qc \
  --mapping-dir out/map \
  --tif-chunk-index out/transform/tif_chunk_store/index.jsonl \
  --png-jxl-log out/transform/png_jxl_logs/RGB1_Measurement.jsonl
```

### 6) Optional in-place file-level deduplication

```bash
psi-rebuild dedup --source-root /path/to/USER_EXPORT --out out/reports/dedup --keep-k 2
```

Dedup operates in-place on the logical `/data` tree. It removes redundant identical files beyond `keep_k` and writes a restore manifest under `reports/dedup`. The `/data` tree remains the operable dataset.

### 6b) Restore a full tree from a deduplicated dataset

```bash
psi-rebuild dedup-restore \
  --dedup-root out \
  --restore-root out/restored_dataset \
  --mode auto
```

### 7) Stage 1: generate metadata review templates

```bash
psi-rebuild metadata-init \
  --user-export /path/to/USER_EXPORT \
  --out out/metadata_review \
  --dataset-id hades-exp62-v1 \
  --title "HADES experiment exp62 rebuilt bundle"
```

This writes directly under `out/metadata_review/`:
- `dataset_metadata_template.json`
- `external_metadata_template.csv`
- `trayprofiles_review.csv`

Review `trayprofiles_review.csv` first. If `Plant Name` or `Plant Info` are corrected there, later steps can generate `_ProfileCorrected.csv` tables without altering original PSI hashes.

#### Person/contact metadata and MIAPPE cardinality

The metadata template represents MIAPPE multi-cardinality fields structurally. It stores **one JSON object per person**. `personName`, `personEmail`, and `personId` are scalar fields attached to that person; `personRole` and `personAffiliation` are JSON arrays because MIAPPE v1.2 defines both with cardinality `1+`. The implemented `associatedPublication` and `expeDesignMap` fields are likewise arrays for their `0+` cardinality. In the browser helper, enter one value per line for these multi-valued fields. Do not encode several people as parallel semicolon-separated strings.

This follows the MIAPPE data model and the alignment principle used by the official MIAPPE ISA-Tab implementation: contacts are distinct entities and missing optional attributes must keep their place rather than shifting later people. See <https://www.miappe.org/support/> and <https://github.com/MIAPPE/ISA-Tab-for-plant-phenotyping>.

Pre-public-release templates that used the old packed form are still accepted by Stage 2. For example, `personName=A;B;C` together with `personId=id1;;id3` is normalized to three person records and preserves B's empty ID. A single person's legacy `personRole=author;data submitter` is normalized to a two-value role array. New templates should use the structured form directly.

### 8) Stage 2: build final metadata artifacts

Using a local registry checkout:

```bash
psi-rebuild metadata-build \
  --user-export /path/to/USER_EXPORT \
  --registry-root /path/to/hades-registry \
  --dataset-metadata out/metadata_review/dataset_metadata_template.json \
  --external-metadata out/metadata_review/external_metadata_template.csv \
  --manifest out/index/manifest.jsonl \
  --out out/metadata
```

Using the remote registry repo directly. For reproducible HADES releases, the default is public registry 1.0.0 commit `69bcf062271b603ecc558c77ab4eb13e01cee1d7`; keep an explicit ref in scripted production builds. The generated dataset metadata also records the registry version, upstream source marker, release-status flag, and supplied git ref.

HADES registry 1.0.0 is the first public identifier/schema baseline. Public `variableId` values are stable from this release; later 1.x releases may add or deprecate variables while preserving the public contract. Pinning an exact commit is still recommended so each dataset records the exact definitions and references used.

```bash
psi-rebuild metadata-build \
  --user-export /path/to/USER_EXPORT \
  --registry-root https://github.com/NPEC-NL/hades-registry.git \
  --registry-ref 69bcf062271b603ecc558c77ab4eb13e01cee1d7 \
  --dataset-metadata out/metadata_review/dataset_metadata_template.json \
  --out out/metadata
```

For a guided product, the first completed Stage 2 promotes these reviewed files into `out/metadata/`, removes the temporary `out/metadata_review/` workspace, and writes `out/metadata/STAGE1_REVIEW_WORKSPACE.txt` with the latest Stage-2 metadata refresh time. Later refreshes use only `out/metadata/dataset_metadata_template.json`, `out/metadata/trayprofiles_review.csv`, and the optional `out/metadata/external_metadata_template.csv`; the guided scripts select that canonical location automatically.

### 9) Cleanup + compress a HADES tree

This is the package-level cleanup/compression step:

```bash
psi-rebuild finalize-tree --user-export /path/to/WORKING_COPY --tif-chunk --zstd-level 18
```

Rules used by the default HADES finalizer:
- per sensor, `Measurement/` is archived as `Measurement.tar.zst`
- if ROOT TIFF chunking is applied, the local `_chunkstores/` are archived as `Measurement.tar` (plain tar; chunks are already zstd-compressed)
- direct subfolders under `Analysis/` are archived individually, leaving tables in `Analysis/` unpacked
- root-level `*.txt` are bundled into `ActionProtocols.tar.zst`
- root-level seed images are bundled into `SeedImages.tar.zst`

### 10) Restore an archive-optimized product to plain data

Use the latest Script C from the installed rebuilder checkout:

```bash
python scripts/run_restore_plain_dataset.py
```

It accepts a complete product root containing `data/`, or the deposited component ZIPs (`data.zip`, `reports.zip`, and so on). It extracts packaging, restores recorded deduplication and supported ROOT/FC/VNIR chunk stores, verifies restored content and removes intermediate storage representations from the output by default. The source is unchanged. See section C below for command-line and storage controls.

The low-level command below only decompresses packaging in a selected tree; it is **not** the complete guided plain-dataset restoration workflow:

```bash
psi-rebuild decompress-tree --user-export /path/to/PACKAGED_TREE
```

### 11) Regenerate an internal backup

From a dedup store:

```bash
psi-rebuild regen-backup \
  --original-backup /path/to/ORIGINAL_BACKUP_ROOT \
  --dedup-root out \
  --mapping-json out/map/mapping.json \
  --out-backup out/regen_backup
```

From a decompressed dataset tree:

```bash
psi-rebuild regen-backup-tree \
  --original-backup /path/to/ORIGINAL_BACKUP_ROOT \
  --source-tree /path/to/DECOMPRESSED_DATASET_TREE \
  --mapping-json out/map/mapping.json \
  --out-backup out/regen_backup
```

## Guided one-key scripts

These scripts prompt interactively so non-technical users do not need to remember CLI flags.

### A) Generate an archive-optimized data product

```bash
python scripts/run_generate_output_product.py
```

This guided script creates the archive-optimized profile and has **three modes**:
- **first**: create the working tree, run the heavy release-building steps, and prepare the metadata review files
- **second**: rerun only the **metadata-facing refresh** using the settings stored from the first run
- **repair**: continue from a chosen heavy stage-1 step when a first-run step failed or needs to be rerun

What the first run does:
- asks whether this is a **full batch** or a **selected subset**
- for subset releases, reads a tray-selection file and copies only the selected trays into the working tree
- optionally creates `ExtraForReconstruct/` from the internal backup when `make-full-backup` is enabled
- asks whether optional **in-place file-level deduplication** should be applied
- builds backup mapping for full-batch releases (or subset releases with `make-full-backup=true`)
- runs cleanup plus optional chunking/compression-oriented transforms on the copied tree
- writes stage-1 review files and a small browser helper for the dataset metadata template:
  - `trayprofiles_review.csv`
  - `dataset_metadata_template.json`
  - `dataset_metadata_template_helper.html`
  - `external_metadata_template.csv`
- creates `env_protocol/` at the dataset root so you can optionally add chamber/environment protocol artifacts such as PSI `.fyt` files and open derived JSON/CSV summaries before stage 2
- converts tables to CSV
- runs default inventory, mapping, table and release-validation reports
- optionally applies in-place dedup
- performs final compression / packaging of the dataset tree
- use script D instead if the target is a repository-browsable file tree
- writes a run report in both Markdown and JSON under `reports/`
- writes `NEXT_STEPS.txt` as the Stage-1 handoff explaining how to run the metadata-facing second stage

What the second run does:
- reuses the stage-1 settings from the previous run report
- refreshes the manifest/index using the reviewed TrayProfiles values
- regenerates `_ProfileCorrected.csv` copies in the transformed CSV tree
- shows the pinned default registry repository and commit, asks you to confirm it, and falls back to a local registry directory if needed
- always refreshes all metadata artifacts that can be derived from the canonical reviewed inputs; `observation_units.tsv`, the package-scoped registry and the analysis-table registry bridge are rebuilt even if one required dataset/study field is still incomplete
- regenerates `metadata/dataset.json` when the required dataset/study fields pass validation and writes `metadata/metadata_validation.json` on every Stage-2 pass
- removes `env_protocol/` if it only contains the stage-1 placeholder, or keeps it when real protocol files are present
- removes the temporary metadata registry cache after build
- promotes the reviewed Stage-1 inputs into `metadata/`, which becomes the only canonical location for later metadata edits
- removes the temporary `metadata_review/` workspace after the first completed Stage-2 pass and writes/refreshes `metadata/STAGE1_REVIEW_WORKSPACE.txt` with the UTC metadata refresh time
- writes generated metadata directly under `metadata/` (for example `metadata/dataset.json`, not `metadata/metadata/dataset.json`)
- copies the minimal FC/VNIR opening scripts into `scripts/` even when a metadata build is deferred
- writes `README.md` at the dataset root and mentions `env_protocol/` plus Faketotron when protocol files are present
- offers generation/update of a lightweight RO-Crate 1.1 wrapper by default (`ro-crate-metadata.json` plus `ro_crate/` preview and validation files); you can answer no at the prompt
- removes the Stage-1 `NEXT_STEPS.txt` after a successful Stage 2 and writes `METADATA_REFRESH_GUIDE.txt` for later refreshes

This split is intentional: Stage 2 can be rerun multiple times when metadata, TrayProfiles review, optional environment-protocol files, or the chosen registry content changes, without repeating the heavy cleanup, QC, dedup, or compression work. On the first completed Stage 2, the reviewed files are promoted from `metadata_review/` to `metadata/` and the temporary review directory is removed. All later Stage-2 runs use only the canonical copies in `metadata/`; `metadata/STAGE1_REVIEW_WORKSPACE.txt` records when those metadata were last refreshed.

Subset release notes:
- `is_full_batch=true`: normal export↔backup mapping and reconstructability assumptions
- `is_full_batch=false` + `make_full_backup=false`: subset release; mapping is skipped by design
- `is_full_batch=false` + `make_full_backup=true`: subset release plus `ExtraForReconstruct/` copied from the internal backup
Repair mode notes:
- Use **repair** when a heavy stage-1 step failed and you want to continue from a chosen point without re-entering all settings.
- Fine-grained choices such as `cleanup_vnir_chunking` are routed through the idempotent cleanup step; already-completed subparts are skipped naturally when their source folders are gone.
- Repairing heavy stage-1 steps expects a live, uncompressed working tree. If the dataset has already been packaged into `.tar` / `.tar.zst` archives, decompress it first.


### D) Generate a repository-browsable data directory

```bash
python scripts/run_generate_datarepo_directory.py
```

Use this when the target repository exposes individual files and folders, or when users are expected to fetch files through a web UI or API. The script has **first**, **second**, and **repair** modes like script A.

What the first run does:
- asks whether this is a **full experiment/export** or a **selected subset**
- for subset releases, reads a tray-selection file and copies only selected trays into `data/`
- optionally creates `ExtraForReconstruct/` from the internal backup, but warns that this is not recommended unless the subset needs a facility-side reanalysis route
- builds backup mapping for full releases or subset releases with `ExtraForReconstruct`
- optionally converts selected PNG files to pixel-exact JXL in place and writes `transform/jxl/png_to_jxl_datarepo_report.json`; JXL files are captured by the final all-file manifest rather than by the native HADES source-export adapter
- preserves native FC acquisition tar archives as source records; it does not expand `.dumm` members by default
- creates metadata review templates and the dataset metadata helper
- converts readable tables to CSV
- runs default inventory, mapping, table and release-validation reports
- intentionally skips deduplication, chunking and final folder-level `.tar.zst` bundling

What the second run does:
- refreshes the manifest/index over all files in the repository-browsable `data/` tree
- regenerates profile-corrected CSVs
- always refreshes the buildable metadata outputs and package-scoped registry; `metadata/dataset.json` is regenerated when required dataset/study fields are complete
- copies minimal FC/VNIR opening scripts into `scripts/`
- promotes/uses reviewed metadata in canonical `metadata/`, removes `metadata_review/` after the first completed Stage-2 pass, refreshes `metadata/STAGE1_REVIEW_WORKSPACE.txt`, copies minimal loaders, refreshes the root `README.md` on every Stage-2 run, removes `NEXT_STEPS.txt`, writes `METADATA_REFRESH_GUIDE.txt`, and can generate/refresh a validated RO-Crate wrapper even before `metadata/dataset.json` is complete

This is the recommended mode for public data repositories where file-level browsing is valuable.

### B) Regenerate an internal backup

```bash
python scripts/run_regenerate_internal_backup.py
```

Provide one product or recognizable raw sensor export, a trusted `convertReport.xml`, a trusted `mapping.json`, and a new output directory. A packaged A product, a repository-browsable D product, a completed C output, or an existing prepared plain product can be used. For a raw export, select the directory containing the sensor folders.

The dataset's mapping, when present (including inside `mapping.zip` or C's `source_package/`), must agree with the trusted mapping. Original recovery IDs are not inferred or invented. A subset product needs the recovery records required by the trusted convert report; included `ExtraForReconstruct/BackupedFiles` records are used when needed. Missing mappings or sources prevent successful publication.

An explicit command is:

```bash
python scripts/run_regenerate_internal_backup.py \
  --product-root /path/to/PRODUCT \
  --convert-report /path/to/trusted/convertReport.xml \
  --mapping /path/to/trusted/mapping.json \
  --output-root /path/to/REGENERATED_BACKUP
```

**Default: keep only the final backup.** Already-plain input is read directly, without an intermediate full copy. Packaged input is restored once by the shared C engine in B's private output staging tree. B moves its own prepared files into `BackupedFiles/`, then removes its remaining temporary preparation. When several backup names reference one file, necessary duplicate outputs are copied; the last reference is moved. No hardlinks or symlinks are created by this guided workflow.

**Optional additional format:** pass `--keep-prepared` to retain an independent plain product as well as the backup. Its default location is `<OUTPUT>_plain`; `--prepared-output /path/to/PLAIN_PRODUCT` selects another new location on the same destination volume. Retaining both outputs requires additional disk space and is reflected in the estimate. The guided prompts offer the same choice.

A user-supplied source named `*_for_regeneration` is not automatically deleted. Only the exact private workspace owned by the current run is disposable. Old working folders from earlier runs should be removed manually only after confirming they are no longer needed.

B records the source identity and file plan in the working output. Resume an interrupted run without another complete restoration:

```bash
python scripts/run_regenerate_internal_backup.py --resume-staging /path/to/.BACKUP.ID.partial
```

The saved inputs/settings are inferred. Already-materialized backup files are checked against their recorded SHA-256 digests; partially consumed preparation continues from the saved plan. Do not edit the source, trusted recovery files, or saved plan between attempts.

`regen_report.json`, `regeneration_plan.json` and `qc_convert_report_consistency.json` describe the result. A reconstructed backup is mechanically checked against its recovery plan; reopening it in the facility's vendor application is a separate validation step.

### C) Restore a plain logical dataset

```bash
python scripts/run_restore_plain_dataset.py
```

The latest Script C is the guided way to revert/uncompress an archive-optimized data product. It performs component-ZIP extraction, inner tar/zstd extraction, deduplication restoration, ROOT/FC/VNIR chunk reconstruction and verification in the correct order. Native FC acquisition tar files are preserved, not mistaken for transport wrappers.

```bash
python scripts/run_restore_plain_dataset.py \
  --product-root /path/to/PRODUCT \
  --output-root /path/to/PRODUCT_plain
```

Give it the **complete product root**, not `data/` alone. Both `data/` plus `reports/` and `data.zip` plus `reports.zip` layouts are supported. Component ZIPs created by the usual 7-Zip folder-bundling command can contain either their folder prefix or its contents. ZIP64 and stored/DEFLATE ZIPs are supported. No 7-Zip executable is needed to read these ZIPs. Split ZIP volumes and a single ZIP enclosing an extra experiment directory are not the component-bundle input convention; extract that outer transport layer separately first.

D products that replaced PNGs with lossless JXL require their `transform/jxl/` event and summary reports, original pixel-hash evidence, Pillow and the external `djxl` decoder. C and B reuse the existing decoder and verify the reconstructed PNG pixels. Unknown JXL files or missing scientific records are not guessed from filenames.

**Default: one developing output, then one final plain product.** The `.partial` staging tree is renamed into the requested output on success; it is not copied again at finalization. Outer transport ZIPs are read directly from the source, and extracted inner wrappers and verified chunk stores are removed from staging. The original source package is never deleted or modified.

**Optional retained representations:** `--keep-intermediates` keeps inner archives and verified chunk stores under `storage_intermediates/`, outside the plain `data/` inventory. It does not copy the original transport ZIPs. This is diagnostic or archival retention, not another independently packaged release; it increases storage use. Omit the flag, or use `--no-keep-intermediates`, for a plain-only output.

C's final layout is:

```text
PRODUCT_plain/
  data/                    Restored logical released data
  source_package/          Original metadata, mappings, reports and documentation
  reports/restore/         Output inventory and restoration evidence
  README.md                Current layout and validation scope
  storage_intermediates/   Only when explicitly requested
```

Original package metadata is retained as provenance: its archived paths are not silently rewritten to claim they inventory the current plain layout. `reports/restore/plain_manifest.jsonl` records the current data-file sizes and SHA-256 digests.

ROOT validation uses the canonical decoded-pixel hash, including image dimensions, bands and dtype. It does **not** require a byte-identical TIFF container or identical ancillary tags. FC/VNIR binary reconstruction is checked against the decoded chunk byte stream and recorded object evidence. These checks do not establish biological repeatability or pipeline accuracy. Deliberately omitted/deleted data and original spreadsheet workbooks cannot be reconstructed merely by undoing storage compression.

Resume the same failed output rather than making another full copy:

```bash
python scripts/run_restore_plain_dataset.py --resume-staging /path/to/.PRODUCT_plain.ID.partial
```

The source and destination are inferred from the checkpoint. Existing planned files are rechecked; invalid ones can be repaired from remaining stores. `--no-repair-existing` instead stops on an invalid existing file. A completed source copy is not repeated. A removed store cannot repair later corruption in a previously verified output; preserve the unchanged original package for recovery.

`--extra-archive DATA_RELATIVE_PATH` identifies an additional known `.tar`/`.tar.zst` packaging wrapper. Do not use it for native FC acquisition archives. `run_dedup_restore.py` is a forwarding entry point to C; the low-level `psi-rebuild dedup-restore` command remains a narrower deduplication operation.

### Storage checks and failure retention (B and C)

Before substantial writes, the scripts show the destination volume's available space, the expected data-size range and estimated peak **additional** space with working headroom. A and D record the selected original data-tree size before cleanup, conversion and storage optimization in `reports/dataset_size.json`; the generated README displays it under **Dataset at a glance**. The scope excludes product metadata and `ExtraForReconstruct`.

Restoration first reads the README size reference, then the companion JSON record if needed (including `reports.zip`). For a packaged product with no reliable size record, it falls back to **3-6 times the stored product size**. Already-plain data can be measured directly. Metadata/context, coexisting stored representations, temporary files and any requested retained plain copy are considered in the estimate. Re-encoded TIFFs can differ in byte size, so even a measured original size needs headroom.

These numbers are **estimates, not a guaranteed bound or disk reservation**. Quotas, other applications writing concurrently, exceptional compression ratios and large individual files can invalidate them. A low-space warning requires explicit confirmation; unattended runs stop unless `--allow-low-space` is supplied.

For a read-only plan, add `--dry-run` to either command. No directories are created and no payloads are reconstructed. The guided mode asks whether to keep unfinished work on failure. The default retains the exact managed `.partial` output for resume; `--discard-on-failure` removes that run's partial output, including its checkpoints, if an error or handled interruption occurs. It never deletes the source or unrelated old partial directories. A hard process termination or power loss can still leave a partial directory. It can also leave a sibling `.restore.lock` or `.backup.lock` file. Confirm that no run is active before removing only that stale lock, then resume the matching partial directory; never remove an active run's lock.

**Windows access:** some filesystem/account configurations may require administrator approval on first access to an output. After permission is granted, normal use is possible under that account's access policy. The scripts use ordinary parent-inherited directory creation, do not reset ACLs or ownership, and provide no permissions-repair command. Choose an accessible output parent; moving data between accounts or protected volumes can require assistance from an administrator.

## Minimal raw-data loaders (FAIR / reopenability)

The package ships small, dependency-light loaders extracted from the facility analysis scripts:

- FC raw: `psi_export_rebuilder.loaders.fc_raw`
  - `load_dumm_image()`
  - `load_first_dumm_from_tar()`
  - `read_fimg()`
- VNIR raw: `psi_export_rebuilder.loaders.vnir_raw`
  - `parse_custom_hdr()`
  - `load_bil_with_hdr()`

Example CLI helpers:

```bash
python scripts/minimal_load_fc_raw.py /path/to/FC1_FcTar.tar
python scripts/minimal_load_vnir_raw.py /path/to/VNIR2_Data.bil --hdr /path/to/VNIR2_Data.hdr
```

Standalone CLI command:

```bash
psi-rebuild technical-validation-report --out-root /path/to/dataset_root --out-json qc/qc_technical_validation.json --out-md qc/qc_technical_validation.md
psi-rebuild ro-crate-wrap --dataset-root /path/to/dataset_root
```

## Release-level technical validation

The standalone command:

```bash
psi-rebuild technical-validation-report \
  --out-root /path/to/dataset_root \
  --out-json qc/qc_technical_validation.json \
  --out-md qc/qc_technical_validation.md
```

summarizes validation outputs already generated by the rebuilder. Its scope is
limited to observed inventory, table-to-measurement references, mapping integrity,
table structure/value parsing, and transform-hash checks.

It deliberately does **not** claim:

- biological or instrument repeatability,
- root-segmentation accuracy,
- fluorescence signal quality,
- ROOT-to-FC or ROOT-to-VNIR alignment accuracy.

The inventory report does not infer an acquisition schedule. Plate/round combinations
that were not observed are listed only as a coverage view and are not labelled as
missing unless an external expected-acquisition plan is supplied.

## Notes / current assumptions for HADES

- Sensor folders: FC1, FC2, ROOT1, ROOT2, VNIR, VNIR2
- `TrayProfiles/` contains plate tables (XLSX or CSV). Script A may bundle it in the archive-optimized product to reduce file-count pressure; script D preserves the browsable folder/file layout.
- `env_protocol/` is a stage-1 placeholder for optional chamber/environment protocol artifacts such as PSI `.fyt` files; if it stays empty, stage 2 removes it automatically.
- `metadata-build` consumes the canonical HADES variable registry repo instead of building a local variable registry from `variable_table.xlsx`
- Measurement filenames encode `(machine_expid, round, timestamp, plate_name, sensor)`
- Analysis tables contain a fixed prefix of columns plus sensor-specific columns


## Compression safety note

The default final compression level is **zstd level 18**. Higher levels, especially 20-22, can consume a lot of RAM and may freeze desktop machines. The guided scripts warn about this and let you set:
- zstd level
- number of compression threads
- a soft memory budget in MB
- verbose level

For most biology workstations, use:
- level 18
- 1 thread
- optionally a soft budget such as 1024-2048 MB


## Optional FC/VNIR chunk-store mode

The guided generate script can optionally build chunk-stores for:
- `FC1/FC2/Analysis/ParameterImages` `.fimg` files
- `VNIR/VNIR2/Measurement` `.bil` / `.hdr` files

Recommended practice:
- Start with plain final archive compression (`zstd` level 18).
- FC/VNIR chunk-stores are enabled by default in the guided first-stage workflow because these numeric binary raws often benefit from chunk-aware storage reduction.
- Try `shuffle` before `delta`.
- Use `delta` only when neighboring numeric values are expected to change smoothly.
- If condensate drops or unstable textures dominate the plate images, gains from shuffle/delta may be limited.

## Run reports

The guided scripts write one report per run in both formats:
- `run_*.md` for humans
- `run_*.json` for later aggregation across many datasets

Each report includes:
- inputs and settings
- step durations
- notes and warnings
- important output paths
- lightweight path statistics (existence, file count, total size)
- lightweight resource snapshot where available



## Release-level validation report

The guided generate script writes `qc/qc_technical_validation.json` and `qc/qc_technical_validation.md`. These summarize package-level inventory, mapping, record-linkage, table and transform checks. Downstream ROOT/FC/VNIR scientific validation is outside the rebuilder report.

## Extending to other PSI systems

The public package ships with a HADES adapter and a commented template adapter at `psi_export_rebuilder/adapters/template.py`.
Use that template when adapting the rebuild logic to other PSI systems such as Helios. In particular:

- keep original sensor-folder names visible in the public release,
- document system-specific name mapping in the adapter and README,
- prefer `*_Original.tif` for ROOT-like image streams, but fall back to `*_FishEyeCorrected.tif` when that is the only available image form,
- override `root_fec_used()` in the adapter if the system genuinely relies on vendor fish-eye-corrected outputs.



Path handling note:

- The Python package and guided `.py` scripts are cross-platform; image codecs and inherited filesystem permissions still depend on the local environment.
- Guided scripts accept both plain paths and paths wrapped in single or double quotes.
- Internal paths are handled with Python pathlib / os path joins so the package works on both Windows and Linux/macOS style paths.
- The public build uses shortened chunk-store object paths to reduce Windows path-length risk.
- Stage 2 can generate or refresh a lightweight RO-Crate wrapper (`ro-crate-metadata.json` plus `ro_crate/` auxiliary files) from the current canonical review inputs. A completed `metadata/dataset.json` is not required for this wrapper.


## Registry compatibility constraints

> **Registry cache location.** When Stage 2 uses the pinned remote HADES registry, the git checkout is cached outside the dataset in the rebuilder user cache. `metadata/_registry_cache` is a legacy pre-release location only. If an old Windows dataset contains that folder, Stage 2 attempts to remove it but will not fail the metadata refresh if Windows temporarily locks a git pack/index file.


The public rebuilder release targets the HADES registry 1.x export contract and pins registry 1.0.0 commit `69bcf062271b603ecc558c77ab4eb13e01cee1d7` by default. Later public 1.x releases are accepted when the public schema contract remains compatible; HADES FC/VNIR table-family anchors are checked when those families are present. The release fixture separately verifies the complete HADES 1.0.0 Boxeed baseline.

The current rebuilder expects the registry to preserve, at minimum, the logical fields needed for PSI export handling:
- a stable variable identifier (`variable_id` or compatible alias such as `variableId`)
- `component` values that still identify in-scope PSI/Boxeed rows
- `in_bundle`
- `source_table_hint`
- PSI anchor IDs such as `psi.fc.kinetic.series` and `psi.vnir.avg_spectrum.vector`

Additive changes are usually safe. Major schema changes are **not** assumed to be safe. If the rebuilder detects an incompatible registry release, it now fails fast with an explicit compatibility message instead of silently degrading the metadata mapping.

## How to upgrade the rebuilder after a registry change

If a new registry release changes the public 1.x interface or a data-family mapping used by an adapter, the rebuilder may need an upgrade.
The safest order is:
1. keep using the last known-good pinned registry release for production builds
2. inspect the new registry export layout and column names
3. update the rebuilder's registry guard and field alias handling
4. check that PSI table-family anchors and source-table hints still map correctly
5. rerun metadata-scope and analysis-bridge tests before changing the pinned default

If the registry change affects only external-pipeline variables while PSI/Boxeed-facing fields stay stable, the rebuilder should continue to work once the compatibility guard passes.
### QC after archive optimization

Script A may replace ROOT and VNIR `Measurement/` files with chunk stores before final folder packaging. QC reports logical acquisition records, not the physical chunk/object files. The QC inventory therefore reads the original logical filenames from chunk-store indexes and can also inspect final sensor-level `Measurement.tar` or `Measurement.tar.zst` packages without restoring the scientific payload. This keeps tray/round coverage consistent with the repository-browsable workflow.

Choose **repair → `run_qc`** in script A to refresh the QC reports. The QC repair step can run on the archive-optimized tree directly.

