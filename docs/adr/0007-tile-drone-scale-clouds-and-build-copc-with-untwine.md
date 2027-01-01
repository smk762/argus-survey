---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [performance, pdal]
---

# 0007. Tile drone-scale clouds, and build COPC with untwine

## Context and problem

A drone survey can hold hundreds of millions of points. `writers.copc`, which the brief named (`SPEC.md` §4), buffers the
whole cloud in memory (`INVARIANTS.md`; `env/geo.yml`). The outlier, ground and height-above-ground filters can't stream
either (commit b56ff4d).

## Decision drivers

- A 500-million-point flight must not have to fit in RAM (`src/argus_survey/ingest.py`, module docstring).
- No point may be lost or counted twice at a tile edge (`src/argus_survey/tiling.py`, module docstring).

## Considered options

1. **Stream where PDAL can, tile where it can't, and merge with untwine.** Chosen (commits d504d62 and b56ff4d).
2. **`writers.copc`.** Rejected: it holds every point in RAM (`env/geo.yml`).

## Decision

- Ingest streams each input to LAZ, then untwine builds `points.copc.laz` out of core.
- Filters that can't stream run on tiles of about 8 million points. Each tile is read with a buffer, then trimmed to a
  core with a half-open test, so the cores partition the plane.
- The parts must add up to the source's point count before they are merged; otherwise the step is refused.
- The default number of workers is min(4, CPUs, (RAM - 2 GiB) / 4 GiB) (commit bc4c61f).
- Checked by `test_rules::test_no_banned_pdal_stages`,
  `test_tiling_units::test_parts_that_miss_points_are_refused_before_the_merge` and
  `::test_cores_partition_the_padded_extent`.

## Consequences

- Good: on a 102-million-point cloud the heaviest ground tile peaked at 3.5 GiB and the untwine merge at 1.2 GiB. Four
  workers ran ground 3.1 times faster than one (`docs/runbook.md` "Large surveys").
- Good: the count check works. On real drone data it caught 3 missing points of 11,860,662, a rounding fault at the
  first tile's edge (commit eb1dde9).
- Bad: below 10 GiB of RAM there is only one worker (`docs/runbook.md`).
- Bad: untwine is one more tool in the image, and buffers mean some points are processed more than once.

## When to revisit

Not recorded.

## Sources

- `SPEC.md` §4; `env/geo.yml`; `INVARIANTS.md`; `docs/runbook.md` "Large surveys".
- `src/argus_survey/ingest.py` and `tiling.py`, module docstrings.
- Commits d504d62, b56ff4d, bc4c61f and eb1dde9; argus-survey#2 (the timings on real data).
