# PSI Export Rebuilder (Developer Guide)

## Project structure

- `psi_export_rebuilder/adapters/`
  - system-specific parsing rules (HADES lives in `hades.py`)
- `psi_export_rebuilder/indexing/`
  - scanning, mime inference, table helpers, manifest creation
- `psi_export_rebuilder/mapping/`
  - contextual user-export ↔ facility-recovery equivalence mapping (hash-based)
- `psi_export_rebuilder/transforms/`
  - lossless transforms (tif chunk store; png→jxl; tables→csv)
- `psi_export_rebuilder/dedup/`
  - in-place dedup + restore manifest
- `psi_export_rebuilder/qc/`
  - mechanical release-level QC only: observed inventory, mapping integrity, table readability, convertReport consistency, transform hash summaries, and an aggregate technical-validation report. These modules do not validate segmentation accuracy, biological repeatability, signal quality, or cross-sensor registration.
- `psi_export_rebuilder/metadata/`
  - external metadata template generation (researcher-filled info)
  - canonical-registry subsetting (PSI-export-backed variables only)
  - observation-unit export and dataset.json helpers
- `psi_export_rebuilder/specs/`
  - sensor spec skeletons / documentation links

## Where to add support for a new PSI / PlantScreen system

1) Create a new adapter in `adapters/<system>.py`
2) Implement:
   - sensor discovery
   - measurement file enumeration
   - analysis file enumeration
   - tray/index parsing (if applicable)
   - filename parsing (if applicable)
3) Plug it into:
   - `indexing/index_manifest.py`
   - `indexing/scan.py`
   - CLI wiring (optional)

## Hashing and provenance

- For publication/audit: prefer `sha256`.
- For internal speed: `blake3` can be used, but consider generating sha256 for the final public manifest/checksum files.

## Data model direction (future)

To enable later MIAPPE/BrAPI alignment without building an API:
- keep the native raw-data keys visible: `experiment_id`, `tray_id`, sensor, round/timepoint and file path
- generate `observation_unit_id` only as a standards/plant-level metadata view derived from experiment + tray + plant position
- provide `observation_units.tsv` where plant-level metadata are useful, but do not treat it as the native HADES file-organization key
- reuse the canonical HADES registry exports (internal / MIAPPE / BrAPI) and subset them to package scope instead of maintaining a second registry in this repo

## Contribution conventions

- Keep transforms lossless by default.
- Keep adapter enumerators limited to native source-export layouts. Transformed files such as JXL belong to transform reports and all-file package manifests, not to the native HADES adapter grammar.
- Log transformation events (what converted, where, and which hashes were checked).
- Avoid hard-coded paths; accept paths via CLI.


## Index storage: JSONL artifacts vs optional SQLite

Today the tool emits human-readable artifacts:

- `manifest.jsonl` (file ledger)
- `equivalence_map.*` (backup↔user mapping)
- `dedup_map.tsv` (removed→canonical mapping)

These are intentionally easy to share and archive.

For *performance* and repeatability on large batches, it is reasonable to add an **internal SQLite cache** in the future:

- cache file hashes keyed by `(path, size, mtime)` so re-runs don’t re-hash everything
- store parsed filename metadata for fast joins
- store derived indices (by tray/round/sensor)

If added, SQLite should remain an **internal acceleration layer**, while public/publishable artifacts remain JSONL/TSV.
