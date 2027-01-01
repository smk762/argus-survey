---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [accuracy, standards]
---

# 0011. Report vertical accuracy as RMSE only, following ASPRS Edition 2

## Context and problem

The brief asked for NVA at 95 % confidence (1.96 x RMSEz) and a flag below 20 check points, and said to verify both
against the standard (`SPEC.md` §6.7). The ASPRS Positional Accuracy Standards, Edition 2, have no 95 % figure, and ask
for at least 30 check points (`SPEC.md` §6.7 "Superseded" note).

## Decision drivers

- The statement names a standard and an edition, so it has to follow that edition's text (`SPEC.md` §3, rule 4).
- argus-survey#3 asked for the details to be checked in the standard itself, because summaries left some open.

## Considered options

1. **Edition 2, Version 2 (2024): RMSE only.** Chosen (argus-survey#24).
2. **The 95 % figure.** Rejected for ASPRS: it belongs to Edition 1 (`docs/methods.md`).
3. **A 95 % figure beside it, as Australian ICSM specifications state.** Not added. argus-survey#24 left it for the owner
   to decide.

## Decision

- NVA is tested against the class the user gives with `--class-cm`. VVA is reported as found, with no pass or fail.
- Product RMSE combines the residuals' RMSE with the check points' own RMSE, as the root of the sum of squares (§7.12.4).
- Below 30 check points in a group, the statement uses the standard's reduced-checkpoint wording (§7.16.1).
- Blunders are listed and stay in the statistics. Points outside the surface or in a void are excluded and listed.
- `test_report::test_report_covers_every_step_and_product` fails on any 95 % figure.

## Consequences

- Good: the statement's wording and statistics can be checked against the sections it cites.
- Bad: a client working to ICSM's 95 % figure has to derive it.
- Bad: horizontal accuracy is not tested, though §7.6 asks for it on photogrammetry. Such a job gets a note
  (argus-survey#24).
- Bad: surfaces are sampled bilinearly, while §C.11 recommends the containing pixel. The report states the method
  (`src/argus_survey/accuracy.py`, module docstring).
- `change --lod-from-accuracy` does use 1.96, as the usual error-propagation rule for a level of detection. It is not an
  accuracy claim (`src/argus_survey/change.py`, module docstring).

## When to revisit

When the owner decides whether to report the ICSM figure (argus-survey#24), or when ASPRS publishes a new edition.

## Sources

- `SPEC.md` §3 and §6.7; `docs/methods.md` "Vertical accuracy (NVA and VVA)"; `INVARIANTS.md`.
- `src/argus_survey/accuracy.py` and `change.py`, module docstrings.
- Commits 84b827e and 26a0689; argus-survey#3; argus-survey#24.
