# Architecture decision records

argus-survey's own decisions, one per file, in the MADR format that argus-cortex
[ADR-0001](https://github.com/smk762/argus-cortex/blob/dev/docs/adr/0001-record-architecture-decisions.md) sets out.
Suite-wide decisions are in [argus-cortex's `docs/adr/`](https://github.com/smk762/argus-cortex/tree/dev/docs/adr).

Start a new record from [`0000-template.md`](0000-template.md) with the next free number, and add it to this table. An
agent may draft one; a person accepts it, so a draft starts as `proposed`. An accepted ADR is never edited: a change of
mind is a new ADR that supersedes it, and only the old one's `status` and `superseded-by` change.

| ADR | Title | Status | Date |
|---|---|---|---|
| [0001](0001-retire-the-built-in-viewer.md) | Retire the built-in viewer: argus-sightline is survey's UI | accepted | 2026-12-09 |
| [0002](0002-refuse-an-unlisted-host-on-every-request.md) | Refuse an unlisted Host on every request, and trust survey's own service names | proposed | 2027-01-01 |
| [0003](0003-call-pdal-gdal-and-proj-as-command-line-tools.md) | Call PDAL, GDAL and PROJ as command-line tools, never as Python bindings | proposed | 2026-10-31 |
| [0004](0004-install-the-geo-toolchain-from-a-hashed-conda-forge-lock.md) | Install the geo toolchain from a hashed conda-forge lock on Ubuntu | proposed | 2026-10-31 |
| [0005](0005-refuse-height-work-without-a-vertical-datum.md) | Refuse height-dependent steps when the vertical datum is unknown | proposed | 2026-10-31 |
| [0006](0006-choose-the-datum-transformation-explicitly.md) | Choose the datum transformation explicitly, and never accept a ballpark one | proposed | 2026-10-31 |
| [0007](0007-job-json-is-the-provenance-record-and-the-wire-contract.md) | Make `job.json` both the provenance record and the wire contract | proposed | 2026-10-31 |
| [0008](0008-tile-drone-scale-clouds-and-build-copc-with-untwine.md) | Tile drone-scale clouds, and build COPC with untwine | proposed | 2026-10-31 |
| [0009](0009-snap-every-raster-to-one-grid-and-never-resample-silently.md) | Snap every raster to one grid, and never resample silently | proposed | 2026-10-31 |
| [0010](0010-default-the-dsm-to-idw-not-the-highest-point.md) | Default the DSM to IDW, not the highest point in each cell | proposed | 2026-10-31 |
| [0011](0011-compute-every-volume-with-one-raster-engine.md) | Compute every volume with one raster engine, and refuse hidden voids | proposed | 2026-10-31 |
| [0012](0012-report-vertical-accuracy-as-rmse-only.md) | Report vertical accuracy as RMSE only, following ASPRS Edition 2 | proposed | 2026-10-31 |
| [0013](0013-keep-the-api-read-only-by-default-and-name-files-under-a-root.md) | Keep the API read-only by default, and take names under a root, not paths | proposed | 2026-10-31 |
| [0014](0014-accept-only-spelled-out-crs-definitions.md) | Accept a CRS only as a code, URN, WKT, PROJJSON or PROJ string | proposed | 2026-11-21 |
| [0015](0015-do-not-mount-the-suite-settings-file.md) | Don't mount the suite settings file in survey's containers | proposed | 2026-12-08 |
| [0016](0016-hide-host-paths-in-the-api-and-keep-job-json-exact.md) | Hide the host's paths in API responses, and keep `job.json` exact | proposed | 2026-12-09 |

`0000-template.md` is the template, not a decision.
