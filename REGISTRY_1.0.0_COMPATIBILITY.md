# HADES registry 1.0.0 compatibility

`psi_export_rebuilder` 0.1.0 uses the first public HADES variable-registry contract.

- Registry: <https://github.com/NPEC-NL/hades-registry>
- Registry version: `1.0.0`
- Export schema: `1.0.0`
- Pinned commit: `69bcf062271b603ecc558c77ab4eb13e01cee1d7` (`69bcf06`)
- Release status: `public`
- Public release ready: `true`

The public registry contains 42 authored source rows and 261 concrete variables. The rebuilder's default package scope selects the 58 concrete variables with `component=psi_export`: five FluorCam/FC vendor-analysis variables, one VNIR average-spectrum vector, 40 wavelength/statistic VNIR band variables, five VNIR size-statistic variables, and seven Boxeed raw measurement variables. The remaining variables describe HADES custom analysis pipelines and stay in the full registry.

## Public interface consumed by the rebuilder

The rebuilder relies on a small subset of the registry schema:

- stable canonical identifier (`variableId`, normalized internally to `variable_id`)
- `component`
- `in_bundle`
- `source_table_hint`
- source label/name and unit/value-type fields used in generated metadata
- registry/export version metadata from `exports/internal_registry.json`

Registry 1.0.0 establishes stable public `variableId` values. Future public 1.x releases may add new variables or deprecate/supersede existing ones while retaining the 1.x export contract. Runtime validation is family-aware so a package-scoped registry or another PlantScreen-system registry does not have to contain every HADES variable.

## HADES table-family anchors and 1.0.0 baseline

When HADES FC or VNIR rows are present, the compatibility guard verifies the corresponding table-family anchors used by the PlantScreen analysis bridge:

- `psi.fc.kinetic.series` -> `FC*/Analysis/Kinetic.(xlsx|csv)`
- FluorCam scalar rows -> `FC*/Analysis/Fc_Plant.(xlsx|csv)`
- `psi.vnir.avg_spectrum.vector` -> `VNIR*/Analysis/Hc_avgSpectrum.(xlsx|csv)`
- VNIR band/size summaries -> `VNIR*/Analysis/Hc_Plant.(xlsx|csv)`

The public HADES 1.0.0 release baseline also contains the seven raw Boxeed identities validated by the packaged release fixture:

- `seed.side`
- `seed.length.mm`
- `seed.ellipse_fit_sse`
- `seed.axes_angle.deg`
- `seed.width.mm`
- `seed.surface.mm2`
- `seed.pixel_count.px`

These correspond to the raw `Seeding.xlsx/csv` columns `Seed Side`, `Length`, `SSE`, `AxesAngle`, `Width`, `Surface`, and `PixelCount`.

## Package-scoped registry output

A dataset release receives only the registry rows that have a direct entity in the PSI/Boxeed export tree. The package-scoped concrete CSV keeps the upstream column order and field names. MIAPPE-oriented and BrAPI-shaped package exports are derived from the same selected variables.

The full HADES registry remains the authoritative source for custom ROOT, fluorescence and VNIR pipeline variables that are outside the acquisition/vendor-export scope of `psi_export_rebuilder`.

## Exact release provenance

The default guided workflow pins commit `69bcf062271b603ecc558c77ab4eb13e01cee1d7`. A dataset may explicitly use another compatible public 1.x registry ref, but the exact ref is recorded with the generated metadata so the semantic snapshot can be reproduced.

## HADES implementation references

The stable resource hub for the method paper and HADES data/code links is:

- <https://npec-nl.github.io/hades-research-resources/>

Direct analysis repositories currently published there include:

- HADES ROOT/root-architecture analysis: <https://github.com/NPEC-NL/pyphenotyper/tree/hades-paper-frozen>
- HADES fluorescence analysis: <https://github.com/valerian-meline/HADES_FC>
- HADES VNIR hyperspectral analysis: <https://github.com/valerian-meline/HADES_HSI>
