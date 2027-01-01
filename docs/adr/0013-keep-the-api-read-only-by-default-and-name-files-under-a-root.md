---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [api, security]
---

# 0013. Keep the API read-only by default, and take names under a root, not paths

## Context and problem

The API can start PDAL, GDAL and PROJ runs and read files for a client. It has no authentication (`docs/api.md`
"Read-only by default"). Multi-user auth was out of scope for v0 (`SPEC.md` §1).

## Decision drivers

- Processing is something a host opts in to (`SPEC.md` §2, "Write posture").
- No route takes a filesystem path (`SPEC.md` §3, rule 3).

## Considered options

1. **Read-only unless a variable is set, with inputs named under one root.** Chosen (`SPEC.md` §2 and §3), following
   argus-atlas's pattern.

Other options: not recorded.

## Decision

- Every POST is refused with 403 unless `ARGUS_SURVEY_ALLOW_PROCESS` is set, through argus-cortex's `WriteGuard`.
  `/health` reports the posture as `read_only`.
- Inputs are names under `ARGUS_SURVEY_DATA_DIR`. `..`, an absolute path elsewhere and a symlink out are refused.
- Products are addressed by job id and kind. A product path in `job.json` that leaves the job directory is not served.
- `argus-survey serve` binds `127.0.0.1`, and compose publishes the port there. Compose mounts the inputs read-only.
- Checked by `test_server::test_process_routes_403_when_read_only`, `::test_path_fence` and
  `::test_a_product_named_outside_the_job_is_not_served`.

## Consequences

- Good: a server started with no settings can't be made to run a step.
- Bad: read-only is not private. Anyone who reaches the port can read every job and product (`docs/api.md`).
  A web page on a rebound DNS name can't: ADR-0002 refuses a Host nobody listed.
- Bad: map views are built and cached on a GET, so read-only does not mean that nothing is written (`docs/api.md`).
- Gap: argus-cortex ADR-0012 asks for a service token on write routes off loopback, the container's `0.0.0.0` bind
  included. Survey has none: with processing on, the variable is the only gate (`docs/api.md`).

## When to revisit

When survey adopts the service token of argus-cortex ADR-0012, or is offered to more than one user.

## Sources

- `SPEC.md` §1, §2, §3 and §7; `docs/api.md` "Read-only by default"; `INVARIANTS.md`; `compose.yaml`.
- Commit dfe9c48 (the server).
- argus-cortex ADR-0012.
