# Testing on real PSI exports (HADES)

This project is designed to be tested on real PSI exports because many correctness properties are about **provenance**, **integrity**, and **lossless transforms**.

Below is a practical test plan you can run on an actual export batch.

## Prerequisites

- Python 3.10+
- Optional external tools:
  - `cjxl` / `djxl` (JPEG-XL)
  - `ffmpeg` (pixel hash validation for JXL)

## Recommended test dataset

Use a **single experiment batch** that includes:

- at least one tray/plate with 5 plants
- at least one FC sensor used
- at least one ROOT sensor used
- optional VNIR measurements in a subset of rounds

If you have an internal backup export for the same batch, include it for mapping tests.

## Test stages (what to verify)

### 1) Scan

Command:

```bash
psi-rebuild scan --user-export <USER_EXPORT> --out out/scan
```

Verify:

- `out/scan/sensor_usage.json` correctly marks unused sensors when `<SENSOR>/Measurement` is empty.
- `out/scan/scan_report.json` lists header-only tables (LiquidHandling/Seeding and Analysis tables) with the correct `meaning_of_empty_sheet`.

Optional destructive scan:

```bash
psi-rebuild scan --user-export <USER_EXPORT> --out out/scan_clean --remove-empty
```

Verify removal behavior on a copy of the export.

### 2) Index / manifest

Command:

```bash
psi-rebuild index --user-export <USER_EXPORT> --out out/index
```

Verify:

- `trayprofiles_index.json` contains all plates and Plant IDs.
- `manifest.jsonl` contains:
  - correct `sensor`/`modality` classification
  - parsed `(machine_expid, round, ts, plate_name, sensor)` for measurement filenames
  - full `table_headers` for analysis tables (VNIR can be long)

### 3) Backup ↔ user mapping (if backup exists)

Command:

```bash
psi-rebuild map --user-export <USER_EXPORT> --backup-export <BACKUP_EXPORT> --out out/map
psi-rebuild qc  --user-export <USER_EXPORT> --out out/qc_map --mapping-dir out/map
```

Verify:

- `out/qc_map/qc_mapping_integrity.json` reports high coverage.
- investigate any unmatched files; common causes are logs, timestamps, or export-specific artifacts.

### 4) Table conversion (XLSX/CSV → CSV)

Command:

```bash
psi-rebuild transform --user-export <USER_EXPORT> --out out/transform --xlsx-csv
psi-rebuild qc --user-export <USER_EXPORT> --out out/qc_tables --csv-root out/transform/tables/csv
```

Verify:

- converted CSVs exist for TrayProfiles and Analysis tables.
- `qc_table_values.json` shows expected base columns:
  - Measuring Date/Time, Experiment ID, Round Order, Tray ID, Plant ID, Position, PID

### 5) TIFF chunking (optional)

Command:

```bash
psi-rebuild transform --user-export <USER_EXPORT> --out out/transform --tif-chunk
psi-rebuild qc --user-export <USER_EXPORT> --out out/qc_tif \
  --tif-chunk-index out/transform/tif_chunk_store/index.jsonl \
  --validate-tif-sample 10
```

Verify:

- chunk store `index.jsonl` exists.
- transform QC reports pixel-hash match for sampled files.

### 6) PNG → lossless JXL (optional)

Only run this when you explicitly want to optimize a PNG-heavy subtree (common for Helios RGB raw).

Command:

```bash
psi-rebuild transform --user-export <USER_EXPORT> --out out/transform \
  --png-jxl-dir RGB1/Measurement --validate-jxl-sample 10
psi-rebuild qc --user-export <USER_EXPORT> --out out/qc_jxl \
  --png-jxl-log out/transform/png_jxl_logs/RGB1_Measurement.jsonl
```

Verify:

- conversion log contains `png_pixel_sha256` and `pixel_hash_match=true` for validated samples.

### 7) Dedup object store

Command:

```bash
psi-rebuild dedup --source-root <USER_EXPORT> --out out/dedup --keep-k 2
```

Verify:

- `restore_map.tsv` exists.
- `dedup_report.json` shows meaningful savings.
- For duplicate groups (e.g., repeated protocols/calibrations), the object store contains replica 0 and replica 1 when group size > 2.

## Suggested "smoke test" automation

A simple scripted smoke test is provided at:

- `scripts/smoke_test_hades.sh`

For Windows users:

- `scripts/windows_smoke_regen_backup.bat`

Run it on a copy of your dataset.


## Registry 1.0.0 compatibility check

For release 0.1.0 the metadata layer targets public HADES registry 1.0.0 at commit `69bcf062271b603ecc558c77ab4eb13e01cee1d7`. The published registry contains 42 authored source rows and 261 concrete variables; the default rebuilder package scope selects 58 `psi_export` variables. The packaged compatibility fixture checks the 1.0.0 metadata shape, PSI table-family anchors and all seven raw Boxeed identities. See `REGISTRY_1.0.0_COMPATIBILITY.md`.


## Stage-2 layout and rerun regression tests

Release 0.1.0 includes regression coverage for the two guided release profiles. The packaged unit/regression suite contains **67 tests** and passes in full. Verify that:

- Stage 1 writes review inputs directly under `metadata_review/` (no double `metadata_review/metadata_review/`).
- The first completed Stage 2 copies the reviewed JSON/CSV inputs into `metadata/`, writes generated metadata directly in that directory, removes `metadata_review/`, and writes `metadata/STAGE1_REVIEW_WORKSPACE.txt` with the UTC refresh time.
- A later Stage-2 run uses `metadata/dataset_metadata_template.json` and the corresponding canonical CSV files as the only metadata entry point.
- Products made with <=0.0.25 that contain `metadata/metadata/` can be migrated without deleting conflicting files.
- `README.md`, `scripts/minimal_load_fc_raw.py`, and `scripts/minimal_load_vnir_raw.py` exist after Stage 2.
- `NEXT_STEPS.txt` is removed after successful Stage 2 and `METADATA_REFRESH_GUIDE.txt` is present.
- When RO-Crate generation is enabled, `ro_crate/ro_crate_validation.json` reports `valid: true`.

Additional 0.1.0 Stage-2 regression checks verify that:

- canonical `metadata/` is established during Stage 2 and the temporary `metadata_review/` workspace is retired after the pass completes;
- buildable generated metadata (`observation_units.tsv`, registry subset, analysis-table registry bridge) are refreshed even when a required dataset/study field still blocks `dataset.json`;
- `metadata/metadata_validation.json` records the current required-field status and `metadata/STAGE1_REVIEW_WORKSPACE.txt` records the latest UTC metadata refresh time;
- root `README.md` is refreshed on every Stage-2 pass from the latest canonical review inputs;
- the README summarizes tray and observation-unit counts, distinct biological metadata values/condition combinations, sensor modalities, observed rounds, UTC refresh time, bundle version and rebuilder version;
- `NEXT_STEPS.txt` is retired and replaced by `METADATA_REFRESH_GUIDE.txt` even when the full `metadata/dataset.json` build is still pending;
- RO-Crate generation succeeds from current review inputs without requiring `metadata/dataset.json`;
- both script A (`run_generate_output_product.py`) and script D (`run_generate_datarepo_directory.py`) follow the same Stage-2 handoff behavior.


### MIAPPE person/contact cardinality regression

Release 0.1.0 tests also verify that:

- generated templates use one structured object per person;
- `personRole` and `personAffiliation` remain multi-valued arrays;
- a missing optional ID stays attached to the correct person instead of shifting later contacts;
- legacy pre-release strings such as `personName=A;B;C` plus `personId=id1;;id3` are normalized with the empty middle slot preserved;
- the metadata helper edits roles/affiliations one value per line and saves arrays; and
- RO-Crate author extraction preserves person identity when optional IDs are absent.

The implementation follows MIAPPE v1.2 cardinalities and the contact-alignment guidance in the official ISA-Tab implementation: <https://github.com/MIAPPE/ISA-Tab-for-plant-phenotyping>.

## Pre-release fixed-QC regression

The 0.1.0 fixed-QC draft adds regression coverage for logical measurement inventory after ROOT TIFF chunking, VNIR binary chunking, packaged chunk-store tar files, packaged `Measurement.tar.zst` files, and ROOT table-to-measurement referential integrity. The complete source-tree test suite passes **67 tests** in the release verification environment.


### Windows registry-cache cleanup regression

The pre-release Stage-2 regression suite verifies that legacy `metadata/_registry_cache` cleanup is best-effort: read-only files can be removed after permission repair, while a simulated Windows `PermissionError` is recorded as a warning and does not abort Stage 2. Current remote registry materialization uses the user-level rebuilder cache outside the dataset.

### TrayProfiles Stage-1 diagnostics

Pre-release tests verify three user-facing failure classes without changing the accepted PSI TrayProfiles parser: missing `TrayProfiles/`, an empty folder or header-only table, and non-standard/malformed CSV/XLSX content. A semicolon-delimited CSV is intentionally reported as wrong vendor output instead of being delimiter-sniffed. Standard comma-delimited CSV and XLSX tables continue to use the exact expected columns `Position`, `Plant ID`, `Plant Name`, `Plant Info`, `Valid From`, and `Valid To`.

