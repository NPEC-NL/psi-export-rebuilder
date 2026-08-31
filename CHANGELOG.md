# Changelog

## 0.1.0 — first public release
- Fixed TrayProfiles diagnostics so valid vendor CSV/XLSX headers with trailing empty columns are accepted consistently with the parser.

### Pre-release fixes

- TrayProfiles diagnostics now distinguish a missing `TrayProfiles/` folder, empty/header-only tables, and non-standard/malformed vendor table output. Parsing remains strict: the rebuilder does not sniff alternate CSV delimiters or broaden the accepted PSI table realization.
- Windows-safe registry cache handling: Stage 2 no longer clones the pinned HADES registry inside `metadata/_registry_cache`. Remote registry clones use the rebuilder user cache outside the dataset. Legacy dataset-local caches are removed best-effort; read-only git files are made writable before retry, and a still-locked legacy cache is reported without aborting Stage 2.

- Pre-release Stage-2 metadata correction: both guided scripts now always rebuild all metadata artifacts that are possible from the canonical reviewed inputs; `dataset.json` alone remains required-field gated.
- After the first completed Stage-2 pass, `metadata_review/` is removed. `metadata/` is the only later metadata entry point, and `metadata/STAGE1_REVIEW_WORKSPACE.txt` records the latest UTC metadata refresh time.
- Pre-release QC correction: observed coverage and table-to-measurement integrity now inventory logical ROOT/VNIR acquisition paths from live files, chunk-store indexes, and final `Measurement.tar[.zst]` packages. Archive chunk/object filenames are never counted as measurements.
- Script A repair mode can refresh QC directly on an archive-optimized product without decompressing it first.
- First public release of `psi_export_rebuilder` under the BSD 3-Clause license.
- Sets the permanent repository URL to <https://github.com/NPEC-NL/psi-export-rebuilder>.
- Pins the default HADES variable registry to public registry 1.0.0, commit `69bcf062271b603ecc558c77ab4eb13e01cee1d7`.
- Supports repository-browsable and archive-optimized dataset products through the two guided release scripts.
- Uses canonical Stage-2 metadata under `metadata/`, refreshes the dataset-root README on every Stage-2 run, retires Stage-1 handoff instructions, copies standalone FC/VNIR loaders and supports an optional RO-Crate wrapper.
- Includes PSI/Boxeed registry subsetting and table bridges, release-level validation, file/pixel identity mapping, reversible transforms and controlled facility-recovery reconstruction helpers.
- Links HADES method and downstream analysis resources through <https://npec-nl.github.io/hades-research-resources/>.
- Represents MIAPPE person/contact metadata structurally: one object per person, scalar optional ID/email fields, and multi-valued role/affiliation arrays; pre-release semicolon-packed contact templates are normalized with empty aligned slots preserved.
