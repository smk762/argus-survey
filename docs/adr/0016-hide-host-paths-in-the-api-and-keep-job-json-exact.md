---
status: proposed
date: 2026-12-09
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [api, provenance, security]
---

# 0016. Hide the host's paths in API responses, and keep `job.json` exact

## Context and problem

`job.json` records exact paths, because it is the provenance record (ADR-0007), and the API returned it as it stood. So a
client learned the host's directory layout from input paths, recorded commands and error messages (argus-survey#111).

## Decision drivers

- Clients deal in names under a root, not in paths (ADR-0013).
- The record on disk has to stay exact to be worth anything as provenance (argus-survey#111).

## Considered options

1. **Rewrite the two roots in what the API sends, and leave the file alone.** Chosen by the owner (argus-survey#111).

Other options: not recorded.

## Decision

- `PathRedactor` in `server/app.py` rewrites the data root to `$SURVEY_DATA_DIR` and the jobs root to
  `$SURVEY_JOBS_DIR`, in every string of `GET /jobs/{id}`, in every SSE frame and in the details of error responses
  (argus-survey#152 added the last).
- These two placeholders are data that clients read, not settings. They kept their names when the variables became
  `ARGUS_SURVEY_*` (argus-survey#125).
- `job.json` on disk is untouched.
- Checked by `test_server::test_the_api_names_files_under_the_roots_not_the_hosts_layout` and the redaction tests in
  `test_properties`.

## Consequences

- Good: a client sees which file was used without learning where it is.
- Bad: what the API returns is no longer byte for byte the file on disk, so its SHA256 can't be compared with it.
- Gap: `report.html` is a product and keeps its command log exact, so a client that opens it still sees host paths
  (argus-survey#111).
- Gap: an input outside the data root, which only a job made with the CLI can have, still shows its full path
  (argus-survey#111).

## When to revisit

Not recorded.

## Sources

- argus-survey#111 (the decision and its limits), argus-survey#125 and argus-survey#152.
- `src/argus_survey/server/app.py`, `PathRedactor`; `INVARIANTS.md`; `CHANGELOG.md` 0.4.0.
