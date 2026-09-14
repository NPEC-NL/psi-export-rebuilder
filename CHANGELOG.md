# Changelog

## 0.1.1 - 2026-09-14

### Restoration and recovery

- Provide a unified Script C for restoring an archive-optimized product to a plain logical dataset: component ZIP extraction, inner tar/zstd extraction, recorded deduplication restoration, ROOT pixel-verified TIFF reconstruction and FC/VNIR binary chunk reconstruction.
- Reverse recorded D-profile PNG-to-JXL replacements using the existing decoder and original pixel-hash evidence; require the local decoder and reports rather than guessing missing PNGs.
- Accept component ZIP bundles with prefixed or unprefixed folder members; stream outer ZIPs from the unchanged source into the developing output.
- Support checkpointed repair/resume without repeating a completed dataset copy. Reject unrecognized manifests, unsafe paths, conflicting files and changed source/recovery inputs instead of silently claiming success.
- Integrate B directly with C's shared restoration engine. Accept packaged, repository-browsable, restored-plain and recognizable raw sensor layouts. Use trusted convert reports and mappings; included extra recovery records can supply omitted subset files.
- Read already-plain B inputs directly. For packaged inputs, restore once and move B's own disposable working files into the backup. Save an output-digest plan so interrupted materialization can resume even after earlier source-workspace files have been consumed.

### Storage lifecycle and user controls

- Default to final-output-only retention: remove B's owned temporary preparation after success; rename C's developing output into its final location instead of copying it again.
- Offer `--keep-prepared` for an additional independent plain B product and `--keep-intermediates` for C's inner archives/chunk stores outside the plain data inventory.
- Retain failed work for resume by default; offer `--discard-on-failure`. Never automatically delete a user-supplied source or an unrelated old working directory.
- Check destination free space before writes. Prefer the README's original-size reference, with a companion JSON fallback; use a 3-6 times stored-size estimate when packaged input lacks reliable size information. Include uncertainty and working headroom, and require explicit acceptance of low-space risk.
- Record selected original data-tree size before storage optimization in A/D products and show it under Dataset at a glance. Link archive-product readers to Script C immediately after the release-profile description.

### Release maintenance

- Update package metadata, runtime version, VERSION and CITATION.cff to 0.1.1. Remove the frozen prior-release commit from the new citation rather than assigning it to this release; no new DOI is fabricated.
- Replace patch/installer-based A/B edits with integrated source. Remove hotfix installers, generated test logs, smoke/debug scripts, backup/installation instructions and the output-permissions repair utility. Keep maintained regression tests and normal environment setup documentation.
- Keep README files descriptive of current usage, with version history confined to this changelog.
- Use ordinary parent-inherited staging directories instead of restrictive temporary-directory creation. Do not reset ACLs or change ownership. Some Windows configurations can still require administrator approval on first output access.

### Published-data provenance

Version 0.1.0 was used to generate scientific data products that are already published on Zenodo. Its packaging/compression workflow and the provenance of those products remain valid; this release does not reissue, rename or change those deposited data records. The limitation addressed here was the absence of a unified, easy restoration path in 0.1.0, not evidence that its compression corrupted the released data. Existing products retain the generator version and DOI associated with their original publication. Cite the restoration version separately when relevant.

The compression formats and canonical pixel-hash contract are unchanged. No data-format migration is required for the supported 0.1.0 product formats.

### Validation boundaries

Disk estimates are advisory, not guaranteed expansion bounds or reservations. Decoded-pixel equivalence does not assert TIFF-container byte identity or biological validity. Full vendor-application and native Windows permission tests require those environments. Maintained test instructions and dependency-specific integration cases are in TESTING.md.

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
