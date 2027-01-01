---
status: proposed
date: 2026-11-21
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [datums, security]
---

# 0014. Accept a CRS only as a code, URN, WKT, PROJJSON or PROJ string

## Context and problem

A CRS given by a user, over the CLI or the API, ends up on the command line of `projinfo` or `gdaltransform`. Those tools
read more than CRS definitions. `projinfo` loads `@path` from a file, and GDAL opens anything it doesn't recognise as a
file and fetches `http(s)://` URLs. So a CRS field was a local file read, or an outbound request (argus-survey#68).

## Decision drivers

- The API takes no filesystem paths (ADR-0013), and this was a way around that.
- PROJ parameters such as `+nadgrids=` and `+geoidgrids=` open files too (argus-survey#73).

## Considered options

1. **An allowlist of spellings, with file parameters limited to bare grid names.** Chosen (argus-survey#68).
2. **Refuse known bad prefixes (`-` and `@`).** This was the rule in 0.2.0 (commit 19080b7). Replaced, because paths and
   URLs still got through.

## Decision

- `crs.check_definition` accepts an authority code, an OGC URN, WKT, PROJJSON or a PROJ string, and nothing else.
- `+init=` may name only `authority:code`. Any parameter that opens a file may name only a bare grid, in PROJ strings,
  WKT and PROJJSON alike (argus-survey#73, argus-survey#84 and argus-survey#85).
- PROJJSON that Python can't walk is refused, since PROJ may still accept it (argus-survey#86).
- The function returns the text it checked, and callers pass that text to the tool (argus-survey#85).
- Checked by `test_crs_records::test_option_or_file_definitions_are_refused` and the generated cases in
  `test_properties`.

## Consequences

- Good: a definition can't make a tool open a path or fetch a URL.
- Bad: CRS names such as `GDA2020 / MGA zone 50` stopped working in 0.3.0, a breaking change (`CHANGELOG.md`).
- Bad: the list of file parameters is kept by hand. It had to be extended three times after the first version
  (argus-survey#73, argus-survey#84 and argus-survey#85), and a new PROJ parameter that opens a file would need adding.

## When to revisit

Not recorded.

## Sources

- argus-survey#68, argus-survey#73, argus-survey#84, argus-survey#85 and argus-survey#86; commit 19080b7.
- `src/argus_survey/crs.py`, `check_definition`; `INVARIANTS.md`; `CHANGELOG.md` 0.2.0 and 0.3.0.
