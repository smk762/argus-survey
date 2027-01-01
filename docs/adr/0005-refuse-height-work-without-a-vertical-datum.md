---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [datums, accuracy]
---

# 0005. Refuse height-dependent steps when the vertical datum is unknown

## Context and problem

Point clouds often arrive with a horizontal CRS and nothing about what their heights mean, or with no CRS at all: three
of the four Floreat drone files collected for argus-survey#2 declare none. Around Perth, ellipsoidal heights and AHD
differ by about 30 m (`docs/datums.md`). A tool that guesses produces surfaces and volumes that look right and are wrong
by that much.

## Decision drivers

- Surveyors will judge the package on correct datums first (`SPEC.md` §1).
- A missing datum must be "refused or loudly recorded as assumed, never silent" (`SPEC.md` §11).

## Considered options

1. **Refuse until the user states the datum, then record that it was assumed.** Chosen (`SPEC.md` §3, rule 1).
2. **Fill in a default datum.** Ruled out by the same rule: "a datum is never filled in by default" (`docs/datums.md`).

## Decision

- Every job records its horizontal CRS, vertical CRS (or none), geoid, epoch where relevant, and units.
- `surfaces`, `contours`, `volume`, `cutfill`, `change`, `accuracy` and `profile` refuse a job with no vertical datum.
  `qa`, `ground` and `export` still run, because they don't depend on what the heights mean (`docs/datums.md`).
- `--assume-vertical` states the datum. The sentence saying so goes in `crs.vertical_assumed`, stays through later
  transformations, and puts a red banner on the report.
- `--assume-vertical` is refused on data that already declare a vertical datum; `--s-srs` overrides a wrong file CRS.
- Checked by `test_jobs::test_height_steps_refuse_without_vertical` and
  `test_report::test_assumed_vertical_gets_a_red_banner` (`INVARIANTS.md`).

## Consequences

- Good: a reader of the report can tell a declared datum from an assumed one.
- Bad: a common delivery, with a horizontal CRS only, stops until the user finds out what its heights are.
- Bad: an assumption about a base or design raster is a job warning in the amber box, not in the red banner
  (`docs/datums.md` "What counts as assumed").
- Gap: a base or design raster on another vertical datum is refused, not transformed (argus-survey#15).

## When to revisit

Not recorded.

## Sources

- `SPEC.md` §1, §3 (rule 1) and §11; `CLAUDE.md` "Conventions", 1; `INVARIANTS.md`.
- `docs/datums.md` "No silent datums (Rule 1)".
- argus-survey#2 (what real files declare) and argus-survey#15.
