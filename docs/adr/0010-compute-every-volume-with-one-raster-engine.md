---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [volumes, accuracy]
---

# 0010. Compute every volume with one raster engine, and refuse hidden voids

## Context and problem

Stockpiles, cut and fill, and change between epochs are all the volume between two surfaces. The brief suggested summing
with `gdalinfo -stats` (`SPEC.md` §6.5), but that gives one mean over all valid cells, so it can't separate what is above
the base from what is below it (`SPEC.md` "Historical" note).

## Decision drivers

- Above and below must be summed separately (`SPEC.md` §6.5).
- Counting a cell only when its centre is inside the polygon miscounts the edge. On a coarse grid that is tens of percent
  (`src/argus_survey/volume.py`, module docstring).
- A number carries its uncertainty: cell size, void % and method (`SPEC.md` §3, rule 4).

## Considered options

1. **One `gdal raster calc` for the difference bands, then `gdal raster zonal-stats --pixels fractional`.** Chosen
   (commit 84b827e).
2. **`gdalinfo -stats`.** Rejected, as above.
3. **TIN (prism) volumes, as 12d and Civil 3D compute them.** Not built; argus-survey#14 asks for them beside the grid
   volumes.

## Decision

- `volume.difference_volumes` serves `volume`, `cutfill` and `change`. Edge cells count by the fraction inside the
  polygon.
- More than 5 % voids under a polygon is refused unless `--allow-voids`, which counts them as zero.
- Every report states its base, method, cell size, void % and sign convention. For a stockpile, *above* is surface above
  base; for cut and fill, *fill* is design above the existing surface.
- A plane base also reports its fit RMS times the area as an uncertainty, with a warning above 10 % of the net volume
  (argus-survey#166).
- Checked by `test_volumes_analytic`, against shapes whose volume is known.

## Consequences

- Good: one engine to test, and both of its argv are in `job.json`.
- Bad: the plane base's uncertainty covers the base alone, not the top surface. The other bases, and cut and fill, report
  none (argus-survey#166).
- Bad: figures will differ from a TIN package's until argus-survey#14 reports both. A comparison with another package is
  still open in argus-survey#2.

## When to revisit

When argus-survey#14 (TIN volumes) is taken up.

## Sources

- `SPEC.md` "Historical" note, §3 and §6.5; `docs/methods.md` "Volume bases"; `INVARIANTS.md`.
- `src/argus_survey/volume.py`, module docstring; commit 84b827e.
- argus-survey#2, argus-survey#14 and argus-survey#166.
