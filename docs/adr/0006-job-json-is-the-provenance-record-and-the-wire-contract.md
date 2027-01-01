---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [provenance, wire, api]
---

# 0006. Make `job.json` both the provenance record and the wire contract

## Context and problem

Each run has to be traceable: what went in, which datum was used, every command, every product (`SPEC.md` §1). Clients
of the API need the same facts. Two models of one job could disagree.

## Decision drivers

- Record, don't assume: every pipeline and argv in run order, every input pinned by SHA256 and size (`SPEC.md` §3,
  rule 2).
- UIs need types they don't write by hand (`CHANGELOG.md` 0.1.0, "Wire contract for UIs").

## Considered options

1. **One sidecar file per job, `JobSidecar`, which the API returns.** Chosen (`SPEC.md` §4: "`JobSidecar` (job.json) is
   the API contract").

Other options: not recorded.

## Decision

- Each job directory holds a `job.json`. Every step extends it, and a command is saved as soon as it has run, so a
  crashed step still leaves its log (`src/argus_survey/jobs.py`, module docstring).
- `models.py` is the contract. `SURVEY_VERSION` is its schema version and changes only on a breaking change.
- `argus-survey schema` writes `schema/survey-wire.schema.json`, and argus-sightline generates its TypeScript types from
  it (`CLAUDE.md` "Layout").
- A GET never changes `job.json`. Cached map views live in `<job>/.web/` and are not recorded.
- A record that could not be read back never replaces one that can.
- Checked by `test_wire::test_committed_schema_is_current`, `test_server::test_reads_never_change_the_sidecar` and the
  sidecar rows of `INVARIANTS.md`.

## Consequences

- Good: the CLI, the API, the report and the UI all read one record.
- Good: a deliverable can be checked by comparing SHA256 values (`docs/provenance.md` "Reading it").
- Bad: a change to what is recorded is a wire change. It needs the schema regenerated, and argus-sightline's types too.
- Bad: it is one file written by every step, so steps on one job can't overlap: a second one gets a 409
  (`INVARIANTS.md`).
- Bad: it holds the host's exact paths, which the API then has to hide (ADR-0015).

## When to revisit

Not recorded.

## Sources

- `SPEC.md` §1, §3 and §4; `CLAUDE.md` "Layout" and "Conventions", 2; `INVARIANTS.md`.
- `docs/provenance.md`; `src/argus_survey/jobs.py` and `models.py`, module docstrings.
- `CHANGELOG.md` 0.1.0; argus-survey#62 (the read-only GET check).
