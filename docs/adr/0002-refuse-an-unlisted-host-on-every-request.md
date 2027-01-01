---
status: proposed
date: 2027-01-01
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [security, server, dns-rebinding]
---

# 0002. Refuse an unlisted Host on every request, and trust survey's own service names

## Context and problem

Survey's write guard checks the unsafe methods only, and only while processing is off, and its reads need no token. A
page loaded from a DNS name rebound to survey's address is same-origin with it, so it could read every job, its
products and the input file names.

argus-cortex has `HostGuard` for this (its ADR-0016). On its own it accepts an IP address, `localhost` and listed
names. The suite reaches survey as `survey`, its `argus.peer` name, and survey had no setting that lists a name.

## Decision drivers

- Reads need the same protection as writes (argus-cortex ADR-0016).
- The suite's compose deployments must keep working when they raise survey's image.

## Considered options

1. **`HostGuard`, trusting `ARGUS_SURVEY_TRUSTED_HOSTS` plus `survey` and `argus-survey`.** Chosen; argus-puppet does
   the same (its ADR-0014).
2. **`HostGuard` with the listed names only.** Rejected: a container that calls `survey:8107`, the suite's documented
   address, would get `403` until survey was configured.

## Decision

`create_app` adds `HostGuard` with the configured trusted hosts and `OWN_HOSTS`. Survey gains the
`ARGUS_SURVEY_TRUSTED_HOSTS` setting, and `compose.yaml` passes it.

## Consequences

- Good: a rebound public name reads nothing. A single-label name has no public DNS record to rebind.
- Bad: a caller that uses another name (a machine name, a proxy's name, `host.docker.internal`, a generated container
  name) gets `403` until it is listed. The release note says so.
- Bad: a local resolver can answer for `survey` or `argus-survey`, and both are trusted outside a container network
  too.

## When to revisit

When cortex's `HostGuard` learns a service's own peer name by itself.

## Sources

- argus-cortex#447; argus-cortex ADR-0016; argus-puppet ADR-0014.
- argus-sightline `compose.yaml`, whose browser calls `http://localhost:8107`.
