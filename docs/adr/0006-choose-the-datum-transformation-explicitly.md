---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [datums, proj]
---

# 0006. Choose the datum transformation explicitly, and never accept a ballpark one

## Context and problem

When a datum grid is missing, PROJ falls back to a *ballpark* transformation. For heights that means an ellipsoidal
height reported as AHD, tens of metres wrong with no error (`src/argus_survey/crs.py`, module docstring). Some pairs also
have several valid operations: for GDA94 to GDA2020, PROJ ranks the 7-parameter Helmert first, while data derived from WA
state control often warrant the conformal and distortion grid (`docs/datums.md`).

## Decision drivers

- The transformation that ran must be the one recorded (`SPEC.md` §3, rule 2, and §6.1).
- A missing grid must stop the job, not degrade it (`SPEC.md` §6.1: refuse a ballpark fallback).

## Considered options

1. **Select one operation with `projinfo`, then run that exact pipeline with `filters.projpipeline`.** Chosen
   (commit d504d62).
2. **`filters.reprojection`.** The brief named it (`SPEC.md` §6.1). Not used: it leaves the choice to PROJ at run time
   (`INVARIANTS.md`).
3. **`projinfo --grid-check discard_missing` to drop operations whose grids are absent.** Tried and rejected: it does not
   reliably drop them (`crs.py`, module docstring).

## Decision

- `crs.select_operation` asks `projinfo` for the non-ballpark candidates and takes the first whose grids are all on disk,
  or the one named with `--operation`. An optional `@grid` marker counts as required.
- When the data's extent is known, a candidate must be valid over the whole of it (`--spatial-test contains`, since
  argus-survey#68). With no extent the test is `intersects` (argus-survey#70).
- The job records the operation chosen, its stated accuracy, its grids and every other candidate.
- `PROJ_NETWORK` is forced off for every tool call, so no grid is fetched mid-job.
- A point that fails to transform fails the step, even though PDAL exits 0.
- Check points and scale factors use the same selection (`docs/datums.md`; `CHANGELOG.md` 0.1.0).

## Consequences

- Good: if a grid disappears the job fails, and the report shows which operation was applied.
- Good: an ellipsoidal to AHD round trip through AUSGeoid2020 came back within 3 mm (commit d504d62).
- Bad: a region whose grids are not in the image can't be used until they are added to it.
- Bad: PROJ's first choice may not be the right one for a given dataset. The user has to know when to pass
  `--operation`.

## When to revisit

Not recorded.

## Sources

- `SPEC.md` §3 and §6.1; `src/argus_survey/crs.py` and `tools.py`, module docstrings; `INVARIANTS.md`.
- `docs/datums.md` "Transformations are chosen, never guessed"; `CHANGELOG.md` 0.1.0.
- Commit d504d62; argus-survey#68; argus-survey#70.
