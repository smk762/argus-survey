---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [toolchain, dependencies, provenance]
---

# 0002. Call PDAL, GDAL and PROJ as command-line tools, never as Python bindings

## Context and problem

Every deliverable comes out of PDAL, GDAL or PROJ. They can be called as Python libraries (`pdal`, `rasterio`, `laspy`,
`pyproj`) or as command-line tools. The package is judged on traceable, reproducible output, so each run has to record
exactly what was executed (`SPEC.md` §1 and §3, rule 2).

## Decision drivers

- Every pipeline and argv goes into `job.json` in run order, with the tool versions (`SPEC.md` §3, rule 2).
- PDAL must use the same GDAL and PROJ as the other steps; `SPEC.md` §2 warns against an image with two GDALs.

## Considered options

1. **The CLIs, run as subprocesses, with PDAL pipelines as JSON.** Chosen (`SPEC.md` §2).
2. **Python bindings (`pdal`, `laspy`, `rasterio`).** Ruled out in `SPEC.md` §2; `numpy` is allowed only where the CLIs
   can't express a step. The brief gives no separate reason for ruling them out.

## Decision

- PDAL, GDAL and PROJ are system binaries. None of `pdal`, `gdal`, `rasterio`, `laspy`, `pyproj` or `fiona` is a Python
  dependency, in the lock or in the image.
- Every call goes through `tools.run`, which logs, times, captures stderr and records the command, failed ones included.
  A non-zero exit raises `ToolError` with the argv and the stderr tail (`CLAUDE.md` "Conventions", 6).
- Raster work uses the unified `gdal` CLI (3.11 or later: `raster calc`, `raster zonal-stats`, `raster pixel-info`,
  `raster fill-nodata`) in place of the brief's `gdal_calc.py` and `gdallocationinfo` (`CLAUDE.md` "Toolchain").
- Checked by `test_rules::test_no_python_gis_bindings_in_the_lock`, `::test_no_pip_install_of_gis_bindings_in_the_image`
  and ruff `TID251`, which bans subprocess calls outside `tools.py` (argus-survey#62).

## Consequences

- Good: the command log in `job.json` holds the verbatim argv and pipelines, so a product can be traced to the commands
  that made it (`docs/provenance.md`).
- Bad: `pip install argus-survey` is not enough to run a job; the toolchain comes separately (`CHANGELOG.md` 0.1.1).
- Bad: a host without the tools skips the tool tests, so `make test-docker` is the real gate (`CLAUDE.md` "Layout").
- Bad: tool output has to be parsed as text, and an exit code of 0 can't always be trusted. PDAL exits 0 when points
  fail to reproject, so `tools.run` can treat given stderr text as fatal (`INVARIANTS.md`).

## When to revisit

Not recorded. `SPEC.md` §12 says to ask the owner before changing the point engine or adding Python GIS bindings.

## Sources

- `SPEC.md` §1, §2, §3 and §12; `CLAUDE.md` "Toolchain", "Layout" and "Conventions"; `INVARIANTS.md`.
- `docs/provenance.md`; `CHANGELOG.md` 0.1.1.
- argus-survey#62 (the checks) and commit 6bff364 (the runner).
