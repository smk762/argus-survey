---
status: proposed
date: 2026-10-31
deciders: [smk762]
supersedes: []
superseded-by: []
tags: [toolchain, docker, supply-chain]
---

# 0003. Install the geo toolchain from a hashed conda-forge lock on Ubuntu

## Context and problem

The brief asked for an Ubuntu 24.04 image with PDAL, GDAL and PROJ from apt (`SPEC.md` §2). Neither Ubuntu 24.04 nor
26.04 packages PDAL (`Dockerfile` header; `SPEC.md` "Historical" note), so that image can't be built.

## Decision drivers

- PDAL has to link the same GDAL and PROJ that the package calls (`Dockerfile` header; `env/geo.yml`).
- The same toolchain must come back on every build, since the tool versions are part of each job's record (`SPEC.md` §3).
- A datum grid that is missing or wrong gives wrong heights, so the grids have to be known too (`docs/datums.md`).

## Considered options

1. **conda-forge packages from an explicit lock, on `ubuntu:26.04`.** Chosen (commit 6bff364).
2. **apt PDAL.** Not available on either release (`Dockerfile` header).
3. **apt PDAL on top of `ghcr.io/osgeo/gdal`.** Rejected in `SPEC.md` §2: it puts two GDALs in one image.

## Decision

- `env/geo.yml` is the file people edit. `make geo-lock` resolves it into `env/geo-linux-64.lock`, which the image
  installs with micromamba.
- Every package in the lock is pinned by sha256. It was md5 until argus-survey#107. `env/lock.sh` stops when it has no
  hash from outside the archive to compare with (`CHANGELOG.md` 0.5.0 "Security").
- micromamba itself and the PROJ datum grids are downloaded at build time and checked against pinned sha256 values.
- The build runs `doctor --strict`, so an image without a working toolchain can't be built (`docs/runbook.md`).
- Checked by `test_dockerfile_pins` and by `sha256sum -c env/proj-grids.sha256` in the build (`INVARIANTS.md`).

## Consequences

- Good: PDAL, GDAL and PROJ are one consistent stack, and a changed package or grid fails the build.
- Bad: the lock is for linux-64 only, and it carries an x86-64-v3 marker, so very old CPUs can't run the image
  (`env/geo.yml`).
- Bad: conda-forge's PDAL ships plugins whose libraries are absent; the build removes the ones that can't load
  (commit 400ec9c; `Dockerfile`).
- Bad: micromamba 2.3.3 installs a malformed hash fragment unchecked, so a test has to check each line's form
  (argus-survey#107).

## When to revisit

Not recorded.

## Sources

- `SPEC.md` "Historical" note, §2 and §3; `Dockerfile` header; `env/geo.yml`; `env/lock.sh`.
- Commits 6bff364 and 400ec9c; argus-survey#107; `CHANGELOG.md` 0.5.0.
- `docs/datums.md`; `docs/runbook.md` "Check the toolchain"; `INVARIANTS.md`.
