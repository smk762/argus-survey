---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [rasters, volumes, change]
---

# 0009. Snap every raster to one grid, and never resample silently

## Context and problem

Comparing two epochs, or a design with a surface, means subtracting one raster from another. If their cells don't line
up, one has to be resampled first, which changes its heights before anything is measured.

## Decision drivers

- Two epochs at the same resolution should share a grid (`SPEC.md` §6.4).
- A mismatched surface should be refused "rather than resample silently" (`SPEC.md` §6.5).

## Considered options

1. **Put every grid's origin on a multiple of its resolution, and refuse a misaligned raster unless `--resample` is
   given.** Chosen (`SPEC.md` §6.4 to §6.6).
2. **Resample whenever grids differ.** Rejected in `SPEC.md` §6.5.

## Decision

- `grid.snap` gives every raster an origin that is a multiple of its resolution.
- `change` compares cell for cell over the overlap of the two grids, and never resamples. Both jobs must share a
  horizontal and a vertical CRS.
- `volume --base surface:` and `cutfill --design` refuse a raster that is off the job's grid. `--resample` warps it
  bilinearly and the report records that.
- Checked by `test_properties::test_two_epochs_snapped_at_one_resolution_share_cells` and
  `::test_a_snapped_grid_holds_its_bounds_on_multiples_of_the_resolution`.

## Consequences

- Good: two surveys of one site at one resolution can be compared without altering either.
- Bad: epochs processed at different resolutions can't be compared until one is processed again.
- Bad: a design raster made elsewhere is usually refused the first time, and the user has to choose `--resample`.

## When to revisit

Not recorded. TIN to TIN volumes (argus-survey#14) would not use this grid.

## Sources

- `SPEC.md` §6.4, §6.5 and §6.6; `INVARIANTS.md`; `docs/methods.md` "Volume bases".
- `src/argus_survey/grid.py`, `volume.py` and `change.py`, module docstrings.
- Commits b56ff4d and 84b827e; argus-survey#14.
