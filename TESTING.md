# Testing and validation scope

## Running the maintained suite

From a source checkout with Python 3.10 or newer:

```bash
python -m pip install -e ".[test]"
python -m pytest -q
```

Core dependencies include NumPy, openpyxl and zstandard. Tests additionally use pytest and tifffile. Actual ROOT backend integration requires GDAL Python bindings compatible with the environment. Some fixtures use the `zstd` executable to construct independent test payloads; those cases are skipped when it is absent. A skip means that backend was not exercised, not that it passed.

## Coverage

The unit and integration tests cover metadata/registry contracts, the A/D Stage-2 handoff, table conversion, mapping and QC, archive layouts, deduplication, ROOT canonical pixel hashes, binary chunk filters, ZIP CRC/path safety, interrupted restoration, storage estimates, optional retained formats and trusted backup regeneration.

Storage-lifecycle tests verify that plain B inputs are read directly, packaged inputs use one shared restoration, consumable working files move into the backup, independent duplicate backup names remain independent, and managed preparation disappears after success. They exercise interruption between moves, no-copy resume, explicit retention, missing recovery material, low-space refusal and unchanged source fingerprints.

The small-array restoration fixtures use real files and compressed bytes, with independent TIFF-writing/hash helpers. `tests/test_restore_plain_upstream_integration.py` separately exercises the actual upstream GDAL writer and hasher. Do not conflate fixture coverage with that backend integration.

## Real-product checks

Use an unchanged source package and new destination paths. Exercise component-ZIP and loose forms, including a product with both deduplication and ROOT/FC/VNIR chunk stores. Verify restoration reports and independent file/pixel checks. Test B with archive, repository, restored-plain and raw inputs using trusted recovery material. Reopen the generated backup in the facility's supported vendor application where that round trip is required.

Test default cleanup as well as `--keep-prepared` / `--keep-intermediates`. Interrupt and resume a disposable run, and confirm that an unrelated source or old working directory is never deleted. Check peak disk use on representative data rather than treating the planning estimate as a guaranteed bound. Native Windows ACL behavior requires a Windows test environment.

Mechanical data-integrity tests do not establish biological validity, segmentation accuracy, fluorescence quality, cross-sensor registration, or a successful vendor-application round trip.

Generated pytest output, hotfix installation helpers, backups, bytecode caches and local datasets are not part of a source release.
