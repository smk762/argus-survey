---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [rasters, volumes, accuracy]
---

# 0009. Default the DSM to IDW, not the highest point in each cell

## Context and problem

The brief had the DSM take the highest first return in each cell (`SPEC.md` §6.4). On a slope the highest point in a cell
sits above the cell's centre, by about slope x resolution / 2. On a 1:2 stockpile at 0.25 m that overstated the volume
by about 6 % (`src/argus_survey/surfaces.py`, module docstring; commit 84b827e).

## Decision drivers

- Stockpiles are measured on the DSM, because ground filtering removes a pile from the DTM (`docs/methods.md` "Volume
  bases"). A bias in the DSM is a bias in the volume.
- The package is judged on honest numbers, not on visuals (`SPEC.md` §1).

## Considered options

1. **IDW by default, with the maximum as an option.** Chosen (commit 84b827e).
2. **The maximum by default.** The brief's choice. Rejected after the analytic stockpile tests showed the bias.

## Decision

- `surfaces` builds the DSM with IDW over first returns, or over all points for photogrammetry.
- `--dsm-method max` remains for roof edges and canopy. It is never the default.
- The method used is recorded with the surface.

## Consequences

- Good: a cone on a tilted plane comes out within 0.4 to 1.2 % of its true volume at 0.25 to 1 m (commit 84b827e).
- Bad: roof edges and canopy tops are smoothed unless the user asks for `max`.
- The CHM still takes the highest point, since canopy height is what it reports (`surfaces.py`, module docstring).

## When to revisit

Not recorded.

## Sources

- `SPEC.md` §1 and §6.4; `docs/methods.md` "Volume bases"; `README.md` "How the numbers are made".
- `src/argus_survey/surfaces.py`, module docstring.
- Commit 84b827e.
