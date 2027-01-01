---
status: proposed
date: 2026-12-08
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [docker, settings, security]
---

# 0015. Don't mount the suite settings file in survey's containers

## Context and problem

Version 0.3.0 mounted `/etc/argus` in the `survey` and `serve` containers and joined the `argus` group, so they could
read the suite file (argus-survey#80, following argus-cortex ADR-0009). Survey needs nothing from that file: no peer
URL, GPU broker or store. The file holds other services' credentials, and `serve` runs steps with no authentication
(argus-survey#106).

## Decision drivers

- The mount only widened what someone who compromised survey could read (argus-survey#106).

## Considered options

1. **No mount; compose passes survey's own variables.** Chosen (argus-survey#106).
2. **Keep the mount, as the rest of the suite does.** This was 0.3.0. Reversed, for the reason above.

## Decision

- `compose.yaml` mounts no `/etc/argus` and adds no group. It passes the `ARGUS_SURVEY_*` variables it needs.
- Since argus-survey#125 the settings are declared as argus-cortex ADR-0010 asks, so the process would read the suite
  file if it were present. Leaving the mount out is what keeps it from the container. A comment in `compose.yaml` says
  so.

## Consequences

- Good: a compromised survey container can't read other services' credentials from that file.
- Bad: a survey value set only in the suite file has no effect in the container. It has to go in `.env`.
- Bad: survey differs from the suite's usual compose setup, and no test checks for the mount, so a suite-wide change
  could put it back.

## When to revisit

When survey needs a value that only the suite file carries, such as a peer's URL (argus-survey#106).

## Sources

- argus-survey#78 and argus-survey#80 (the mount); argus-survey#106 (its removal); argus-survey#125.
- `compose.yaml`; `CHANGELOG.md` 0.3.0 and 0.4.0.
- argus-cortex ADR-0009 and ADR-0010.
