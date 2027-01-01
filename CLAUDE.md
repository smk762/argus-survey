# CLAUDE.md — argus-survey

Guidance for AI agents working in this repo. Human-facing usage lives in [README.md](README.md). What a check
enforces is in [INVARIANTS.md](INVARIANTS.md); how a module works is in its docstring. This file keeps what no check
catches.

## What this is

A point-cloud toolkit for **land surveyors** (first audience: Western Australian civil surveyors — MGA2020 zones 49–51, PCG2020 and the other WA LSG2020 grids, AHD via AUSGeoid2020). Input is LiDAR, drone photogrammetry or terrestrial-scanner points (LAS/LAZ/COPC, E57); output is what a surveyor hands over: QA report, ground classification, DTM/DSM/CHM, contours, stockpile volumes, cut/fill, profiles, change between epochs and an accuracy statement against check points (ASPRS ed. 2, NVA + VVA). Every run is traceable: every datum, operation, pipeline and argv is recorded in `job.json`.

It is judged on **correct datums, honest accuracy numbers and reproducible outputs**, not visuals. Prefer one deliverable done properly over three done loosely. It is a standalone peer in the Argus suite (port **8107**); its rasters are plain GeoTIFFs that `argus-atlas controls --dem` can consume. No code dependency on atlas.

## Argus suite
<!-- argus-suite: keep this block; argus-ci checks for it -->
This repo is part of the Argus suite. The suite map below lists every sibling and what it owns; check it before
building something a sibling may already do. **On every release, update this repo's row and capabilities in
argus-cortex's SUITE.md** (a PR to argus-cortex in the same release).

@../argus-core/SUITE.md

Not checked out? Read https://github.com/smk762/argus-cortex/blob/dev/SUITE.md

## Toolchain (read before touching Docker/CI)

PDAL, GDAL and PROJ are CLIs from one conda-forge stack (`env/geo.yml` → `make geo-lock` → `env/geo-linux-64.lock`);
the Dockerfile header says why, and why `apt install pdal` is not an option. The package uses the unified `gdal` CLI
(≥ 3.11: `raster calc`, `raster zonal-stats`, `raster pixel-info -r bilinear`, `raster fill-nodata`) in place of the
spec's `gdal_calc.py`/`gdallocationinfo`, on purpose.

## Must never happen

Moved to [INVARIANTS.md](INVARIANTS.md), one row per rule with the check that enforces it. When something slips
through, add the missing check there and in code. Don't add a rule to remember.

## Layout

Module docstrings say what each file does. What they don't:

- **`models.py` is the wire contract.** `JobSidecar` (`job.json`) is the API contract and `SURVEY_VERSION` its schema version. A wire change means: `argus-survey schema`, commit, then `npm run wire:local ../argus-survey` (or `wire:pull` after a tag) in [argus-sightline](../argus-sightline), which generates its TypeScript types from the schema.
- **`synthetic.py`** is both the test fixtures and the demo data (`synth DIR --kit` → `kit-truth.json`).
- **`docs/`** is published: argus-sightline imports `README.md` and `docs/*.md` at `dev` HEAD and deep-links to headings (`src/lib/surveyDocs.ts`). Rename a heading only with a Sightline change. `docs/cli.md` is generated (`make docs`).
- **`docs/adr/`** records why things are the way they are. Read the matching ADR before reversing something; reversing an accepted one takes a new ADR that supersedes it, in the same PR.
- **`tests/data/`** holds captured *text* tool output for the pure-Python parser tests.

`make help` lists the targets. The dev host has no PDAL/GDAL, so `make test` skips the tool tests and `make test-docker` is the real gate. Don't `docker run` the image as root against the checkout (root-owned `__pycache__`); compose runs as `${UID}:${GID}`.

## Conventions (non-negotiable)

1. **No silent datums.** Every job records horizontal CRS, vertical CRS (or `null` + an explicit `vertical_assumed` reason), geoid model, epoch where relevant, and units. Without a vertical CRS, height-dependent steps refuse unless `--assume-vertical EPSG:xxxx` is given, and the assumption is recorded and shown in red in the report.
2. **Record, don't assume.** Every PDAL pipeline JSON and every GDAL/PROJ argv goes into the sidecar in run order, with tool versions. Every input is pinned by SHA256 and size.
3. **Paths from clients are names under a root.** The API resolves inputs under `ARGUS_SURVEY_DATA_DIR` (`resolve_under_root`); artifacts are addressed by `(job_id, kind)`.
4. **Numbers come with their uncertainty.** A volume carries the surface resolution, each surface's void %, and the method. An accuracy statement says how many check points, how many fell outside coverage, and which standard/edition.
5. **Never overwrite inputs.** Outputs go into the job dir.
6. **One subprocess runner.** All PDAL/GDAL/PROJ calls go through `tools.run` (logs, times, captures stderr, appends to the sidecar); a non-zero exit raises `ToolError` with the argv and stderr tail.

## Gotchas

- The `serve` container runs the package installed in the image: `docker compose up -d --build serve` after changing the server.
- Versioning is git-tag-derived (`hatch-vcs`); `_version.py` is generated. `structlog`, Pydantic v2, ruff line-length 120. Scaffolded from `argus-pkg-template`; CI is standalone (`.github/workflows/ci.yml`).
- Publishing (GitHub repo, PyPI, GHCR) is the owner's (smk762) job — never do it from here. Ask before adding a pip dependency beyond pydantic/structlog/typer/rich/fastapi/uvicorn/argus-cortex, or any network fetch in the server.

## Branches

`dev` is the default branch and the base of every PR; never push to `main`. A release fast-forwards `main` to a CI-passed `dev` commit and tags it, or, once `main` carries a release merge commit (it does), is a PR from `dev` into `main` whose merge commit is the one thing `main` may hold that `dev` lacks (identical tree; don't merge it back). Tags `vX.Y.ZrcN` / `vX.Y.Z`, each with a `## [X.Y.Z]` CHANGELOG section, which becomes the GitHub Release notes.
