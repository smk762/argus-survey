# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) (tags are the source of truth via hatch-vcs).

## [Unreleased]

### Security

- **Breaking:** every request, `GET` and `/health` included, is refused with `403` `untrusted Host` unless its `Host`
  is an IP address, `localhost`, `survey`, `argus-survey` or a name in `ARGUS_SURVEY_TRUSTED_HOSTS`, a new setting. A
  web page that pointed its own domain name at survey (DNS rebinding) could read your jobs and their products.
  **Migration:** if a browser, proxy, probe or another service reaches survey by any other name (a machine name,
  `host.docker.internal`, a generated container name), add that name to `ARGUS_SURVEY_TRUSTED_HOSTS`.
- **With processing on, another site's page can't start a step.** A `POST` with no body needs no CORS preflight, so a
  page open in the operator's browser could run steps on a loopback API. A `POST` whose `Origin` is neither the API's
  own address nor listed in `ARGUS_SURVEY_CORS_ORIGINS` (with `--cors`) is now a `403`. `*` in that list doesn't allow
  writes: list the UI's origin.

### Added

- **A stockpile volume on a plane base carries its uncertainty.** `base_uncertainty_m3` is the base's fit RMS times the
  zone's area. Above 10 % of the net volume the job gets a low-confidence warning, and the report and CLI no longer
  print decimals it doesn't support. The wire schema gains the optional field, so argus-sightline should regenerate
  its types.
- **`qa.json` says what its gap percentage divides by.** The wire schema and the docs state that
  `gaps.percent_of_coverage` is over `density.covered_cells`, not `coverage_area_m2`. No figure changes.

### Fixed

- **`ingest --force` no longer deletes your own files in the job dir.** With `--out` at the survey's folder it removed
  every visible file and folder there, the input cloud included, before reading it. It now deletes only the recorded
  products and files with a step's output name, and refuses an input that has such a name.
- **The `done` event of `run` and `report` carries a usable `result`.** `run` sent a Python object's repr and `report` a
  path under the `$SURVEY_JOBS_DIR` placeholder. `run` now sends the job's `JobDigest`, and `report` sends
  `{"path": "report.html"}`, relative to the job directory.
- **A step that returns a file outside its job directory ends in a clear `error` event.** It names the step and the
  file, where it used to say `internal error: ValueError` with both paths. A symlink that leads out of the job directory
  is refused too, and a job directory reached through a symlink works.
- **Requests for a map view that isn't cached yet share one build.** Each used to start its own GDAL run, so a client
  could multiply the CPU cost by repeating the request, with processing off too.
- **`GET /health` tells the map-view cache from processing.** `read_only` only ever meant "no steps", while a map-view
  request writes its cache either way. `capabilities` is now `{"process": …, "web_view_cache": true}` (it was empty).
- **Wire:** `HealthInfo` in the schema accepts what `GET /health` sends. It described `capabilities` but had no such
  property, and refused it and the suite's other health fields as unknown. It now defines `capabilities`
  (`HealthCapabilities`: `process`, `web_view_cache`) and allows other fields. The response itself is unchanged.
  argus-sightline should regenerate its types.
- **Two `change` runs on one job no longer delete each other's working rasters.** Each run now has its own scratch
  directory; they shared `.change-work`, which every run wiped as it started and ended.
- **A failed `contours` re-run no longer leaves `job.json` naming contours that are gone.** The previous run's
  products and `sidecar.contours` are dropped before its files are deleted, as `surfaces` does.
- **API 404s no longer name the host's jobs directory.** `GET /jobs/<unknown>` (and other `HTTPException` details
  built from a `SurveyError`) now go through the same redactor as `GET /jobs/{id}` and SSE frames (`#142`).
- **Compose passes `ARGUS_SURVEY_WORKERS` into the container**, and `SURVEY_VERSION` into the image build as
  `VERSION` (`#143`, `#144`).
- **A failed `surfaces` re-run no longer deletes rasters it had not reached**, and it drops those kinds from
  `sidecar.surfaces` when their products go, so the report cannot keep the old grid and void %. `--force` ingest
  also removes leftover unrecorded files in the job dir (`#145`).
- **Product reports are written atomically** (`argus_cortex.fs.write_atomic`), so a crash cannot leave a truncated
  `qa.json` / `report.html` that later requests serve as good. Drawn geometries too (`#146`).
- **`ingest --force` no longer stops at a linked directory in the job dir.** It removes the link (not what it points
  at), and clears `job.json` before deleting files, so a delete that fails can't leave the old dataset's record behind.
- **A DSM built on its own now excludes noise.** `surfaces --no-dtm --no-chm` read the unclassified cloud even when
  the job had a classified one, so class 7 points reached the DSM. It now uses the classified cloud whenever there is
  one, and warns when there is none.
- **A partial `surfaces` re-run keeps the records of the surfaces it leaves.** Rebuilding only the CHM, say, erased the
  method, void % and statistics of the DTM and DSM still in the job, so the report dropped them. `job.json` now keeps
  them, and the report gives each surface's grid when they differ. `surfaces.grid` is still the last run's; each
  product's own grid is in `products[kind].meta.grid`.
- **A broken progress listener no longer breaks the step it watches.** Logging the listener's failure itself raised a
  `TypeError`, which aborted the step or replaced its own error.

### Changed

- **A bad file name in a request body is an HTTP error.** `POST /jobs/{id}/{step}` answers `400` for a name that leads
  out of the data root and `404` for one that isn't there, before the step is accepted. It used to answer `200` and
  report the refusal in the stream, after `ingest` and `run` had created the job.
- Input paths go through cortex `safe_join` (backslashes refused, `~` not expanded). Job ids use `is_safe_name`.
  `compose.yaml` no longer claims survey ignores the suite settings file. INVARIANTS.md names `ARGUS_SURVEY_*`
  (`#144`, `#146`).
- The release-image guard treats `docker compose build` and `docker image build` as a rebuild, and INVARIANTS.md
  says the pushed image must be the one that was checked (`#134`).

## [0.5.0] - 2026-12-26

### Changed

- **Breaking (wire):** a request to the ground or run step whose `method` is anything but `smrf` or `csf`
  (`GroundBody.method`, `RunBody.method`) is now refused with a 422; it used to be accepted and fail in the step.
  Both use the enum `GroundReport.method` records. `schema/survey-wire.schema.json` is regenerated (the two request
  `method` fields gain the enum; `job.json` is unchanged), so argus-sightline must regenerate its types
  (`npm run wire:local`, or `wire:pull` after the tag).
- **The release image is checked before it is pushed.** `release.yml` built and pushed the image (the version tag,
  and `:latest` on a final) and only then asked it for `/health`; a failed check left the bad image published. It
  now builds into the runner, checks `/health` there, and then tags and pushes that same loaded image, so nothing is
  built twice. The pushed image no longer carries BuildKit's default provenance attestation.
- **CI's `branches` job checks every commit `main` has and `dev` lacks**, not only the pushed tip
  (`scripts/check-main-on-dev.sh`), and `build` waits for it, so a `main` commit that fails it gets no `dist`
  artifact.
- **Settings are declared and named `ARGUS_SURVEY_*`** ([argus-cortex#409](https://github.com/smk762/argus-cortex/issues/409)).
  Every survey variable is declared in `argus_survey.declared` and read through `Setting.get()`, so the suite file
  works for all of them, and `.env.example` is generated from the declarations (CI checks it). `SURVEY_DATA_DIR`,
  `SURVEY_JOBS_DIR`, `SURVEY_ALLOW_PROCESS`, `SURVEY_CORS_ORIGINS` and `SURVEY_WORKERS` are now `ARGUS_SURVEY_*`.
  **The old names still work** and log a deprecation once; compose falls back to them on the host too. The image sets
  its own directories as `ARGUS_SURVEY_DEFAULT_DATA_DIR` and `ARGUS_SURVEY_DEFAULT_JOBS_DIR`, so a value you give
  under either name wins over them. Compose's
  own `SURVEY_IN_HOST`, `SURVEY_JOBS_HOST`, `SURVEY_BIND`, `SURVEY_PORT`, `SURVEY_IMAGE` and `SURVEY_VERSION` keep
  their names, and so do the `$SURVEY_DATA_DIR` / `$SURVEY_JOBS_DIR` placeholders the API writes into paths
  (clients read them).
- **Wire:** `ZoneVolume`'s areas and above/below volumes (`area_m2`, `above_m3`, `below_m3`, `area_above_m2`,
  `area_below_m2` and their `ground_*` counterparts) carry `minimum: 0`, as its description already said; the net
  volumes stay signed. `schema/survey-wire.schema.json` is regenerated. No value `job.json` records changes.
- **API paths:** a root is rewritten to `$SURVEY_DATA_DIR` / `$SURVEY_JOBS_DIR` only where it is the whole path. With
  a data root of `/data`, `/mnt/data/x.laz` came back as `/mnt$SURVEY_DATA_DIR/x.laz`, and `/data+old/x.laz` as if it
  were under the root. A root that ends a sentence in a message (`… under /data.`) is now rewritten too.
- **argus-cortex 0.22 → 0.23** (`>=0.23.0,<0.24`; base dependency and the `server` extra) and **argus-ci v1.3.0 → v1.4.0**. argus-cortex 0.23 needs Python 3.12, so **`requires-python` is now `>=3.12`** (3.11 dropped from CI and the classifiers). `tools.sha256_file` is replaced by `argus_cortex.hashing.sha256_file` (same digest and errors). The new suite-rules hits are baselined.

### Added
- **Property-based tests** (`tests/test_properties.py`, Hypothesis, a dev dependency): CRS definitions, input paths,
  path redaction, projinfo output, the snapped grid, blunder screening, the accuracy class test, profile ticks
  and the `job.json` round trip are checked on generated input, with the cases they found pinned. CI and the image run a fixed set of examples;
  `HYPOTHESIS_PROFILE=deep` runs thousands (#117).
- **Release:** `release.yml` refuses a `v*` tag whose commit is on neither `dev` nor `main` before it builds or
  publishes anything, and its `/health` check removes its container however it ends.
- **CI:** `branch-rules.yml` runs argus-ci's shared branch rules (a PR into `main` only from this repo's `dev`, `main`
  never ahead of `dev`, no `main`-only commit on a branch), and runs them again when a PR is retargeted.

### Fixed
- **Volumes, cut/fill and change use the grid their raster was built on.** After `surfaces` was re-run for only some
  surfaces at another `--res`, they read the older raster with the new run's grid, which could give a volume of the
  wrong area with no error. **Volumes, cut/fills and changes worked out after such a re-run should be run again.** A
  new change replaces the old one, but a new volume or cut/fill is added beside it: the wrong figures stay in
  `job.json` and are still listed, first, in `report.html`. For a report without them, redo the job from
  `ingest --force` or in a new job. A surfaces run that fails part-way now leaves no product for the rasters it was
  rebuilding, instead of a new raster under the old record.
- **`ingest --force` forgets every result of the previous dataset.** QA, ground, surfaces, contours, volumes, changes,
  accuracy, profiles and timings stayed in `job.json` and were read as current (ground's density area, the LoD from
  accuracy, the report). The command log is kept.
- **`ingest` refuses an input or crop file that it would delete or overwrite** (the job's own products on `--force`,
  or a file at the job's `points.copc.laz`); re-projecting a job from its own COPC used to lose the cloud.
- **API:** a `change` holds the job it compares `against`, so a step there gets a `409` instead of rewriting the rasters
  being read; a change against a job that is running a step gets one too. Host roots are also redacted where a
  path is a JSON key.
- **A job ingested from a lon/lat cloud opens again.** The source CRS's `unit_factor` (metres per unit) was NaN for
  degrees, which `job.json` stores as `null` and the next command refused as invalid. It is now `null` in the model
  too, so jobs already written that way open as well.
- **`job.json` is never replaced by one that can't be read back** (a NaN or infinite figure, a file name that is not
  UTF-8): the step fails with the fields named and the last good record stays.
- **A check point that misses beside others that fit exactly is listed as a blunder.** With no accuracy class to
  judge by, a residual is compared with 3 × the RMSE of the other residuals; when that was exactly 0 nothing was
  flagged. The reported statistics are unchanged.
- **Ground** refuses a cloud that covers no area, which has no ground density or spacing, instead of recording NaN.
- **Wire:** `CrsRef.unit_factor` is `number | null`. `schema/survey-wire.schema.json` is regenerated, so
  argus-sightline should regenerate its types (`npm run wire:local`, or `wire:pull` after the tag).
- **An input path is resolved until it stops changing** before it is checked against `SURVEY_DATA_DIR`
  (`config.resolve_under_root`), so the check is made on the place the path really names on every supported Python.
  A path that cannot be resolved (`~user` for a user that does not exist, say) is now refused like any other bad
  path (HTTP 400) instead of failing with an internal error.
- `grid.snap` refuses, with a `SurveyError`, bounds whose coordinates are too large for the resolution (it raised
  `OverflowError`, or returned a grid with no cells); `profile.nice_ticks` returns no ticks for bounds past ±1e300
  or within 1e-300 of each other and of zero (it raised `OverflowError` or `ValueError`). Neither changes any real
  survey's output.
- **A request takes the job before it reads `job.json`.** `POST /jobs/{id}/{step}` loaded the sidecar and only then
  checked that no step was running. A request that arrived while a step was finishing could read the old sidecar,
  pass the check once that step ended, and save its stale copy over the finished step's products, steps and
  commands. The job is now taken first (409 if a step is running) and read afterwards; a job that can't be opened
  is given back.

### Security
- **A product's file is one of the job's own.** `Job.path()` refuses a name that leaves the job dir (`..`, an
  absolute path, a symlink out), so a `job.json` edited to name another file can't have it served by
  `GET /jobs/{id}/{kind}` (now a 404), hashed as a product, or unlinked by a re-ingest or re-export.
  `tools.find_grid()` takes a bare grid name only: one with a separator or `..` is in no PROJ search path.
- **`env/lock.sh` pins no archive it could not check.** A package whose channel record had no sha256 (or no record
  at all) was pinned by the hash of whatever was downloaded. A fresh resolve now stops there; `--rehash` compares
  each archive with the old lock's own hash (sha256, or md5 for an old lock) and stops when there is none.
- The repo guards read more closely: the micromamba download must be the curl that writes the file that is checked,
  and a `sha256sum -c` whose failure is thrown away (`|| true`, `;`, `set +e`) counts as no check; `skip-existing`
  counts only inside the publish step's `with:`; the dependabot cooldown guard reads CRLF files and flow-style
  `cooldown: {default-days: 7}`.

## [0.4.0] - 2026-12-18

### Removed
- **The built-in viewer** (`/viewer`, `server/static/viewer.html`). argus-sightline is survey's UI: it has the map
  views, the COPC point view and the steps (ADR-0001, `docs/adr/0001-retire-the-built-in-viewer.md`). `/` now
  redirects to `/docs`; the map-view routes (`/jobs/{id}/web/{kind}`) stay, as sightline uses them. The viewer's
  INVARIANTS rows (CDN integrity, module pins, HTML sinks) are replaced by one: the service serves no HTML page
  (`test_rules::test_the_service_serves_no_pages`). The README screenshot of the viewer is removed.
  The viewer entries under Security and Fixed below (hash-pinned modules, no `innerHTML`, `?api=`, point-cloud
  loading) are the record of work done on it before it was removed: none of that code, nor its checks, is in 0.4.0.

### Changed
- **argus-cortex 0.19 → 0.22**, pinned (`>=0.22.0,<0.23`; base dependency and the `server` extra).
- **compose no longer mounts the suite settings file.** `survey` and `serve` drop the `/etc/argus` mount and `group_add: ["8120"]` added in 0.3.0. Survey reads its settings from its own environment only (no peer URL, GPU broker or store), and `suite.env` holds other services' credentials, which a container that runs steps without authentication shouldn't be able to read. Nothing changes for a host that sets survey's variables in `.env`. A host that put `SURVEY_*` values only in `suite.env` was never read, since survey doesn't call `settings.apply()`.
- CI calls argus-ci at its `v1.0.0` release, pinned by commit SHA, instead of the moving `@v1` tag; Dependabot proposes each later argus-ci release as a PR.
- **argus-cortex 0.18 → 0.19**, pinned `>=0.19,<0.20` (base dependency and the `server` extra). The local
  `models.utcnow()` is gone: jobs, tools, the report and `JobSidecar`'s timestamps use argus-cortex's `utc_now()`,
  the same aware-UTC `datetime`, so `job.json` and the wire schema are unchanged (#87).
- **Wire:** the SSE `step` event's `state` can be `failed`: a (sub-)step whose body raised now sends a terminal frame
  after its `start` (the stream's `error` event still follows). `job.json` is unchanged; the committed
  `schema/survey-wire.schema.json` is regenerated, its `step` event's `state` enum now `start|done|failed`
  (`test_wire::test_committed_schema_is_current` holds it to the models), so argus-sightline should regenerate its
  types from it (`npm run wire:local`, or `wire:pull` after the tag).

### Security
- **The API names files under its roots, not the host's layout.** `GET /jobs/{id}` and every SSE frame rewrite the
  data root to `$SURVEY_DATA_DIR` and the jobs root to `$SURVEY_JOBS_DIR`, in `inputs[].path`, recorded argv, PDAL
  pipelines and error messages alike. `job.json` on disk keeps every path exact: it is the provenance record.
  **Wire:** `inputs[].path` is `$SURVEY_DATA_DIR/…` over the API when the file is under the data root (described
  in the regenerated schema; no field changes). argus-sightline shows only the file name, so nothing changes there.
  `report.html` is a product and keeps its command log exact.
- **The conda lock pins every package by sha256.** `env/geo-linux-64.lock` carried md5 fragments only (collision-broken).
  `env/lock.sh` now writes `#sha256:` for each package, hashed from the archive micromamba downloaded and checked, and
  cross-checked against the channel's sha256 when it publishes one; `env/lock.sh --rehash` re-pins the current lock
  without re-resolving. The lock is regenerated that way: the same 199 packages in the same order, 198 of them
  matching anaconda.org's published sha256 (it publishes none for libcrc32c 1.1.2, which matches the old md5).
  micromamba installs a malformed fragment (`#sha256:null`) unchecked, so `test_dockerfile_pins` checks each line's form.
- **Products open sandboxed.** HTML and SVG products (the report, the profile SVG) open inline from the API's origin;
  every product response now carries
  `Content-Security-Policy: sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'` (the last two are
  what let the report keep its inline CSS and embedded `data:` thumbnails) and `nosniff`, so markup that slipped
  past the generators' escaping can't run script as that origin.
- **Viewer modules are hash-pinned.** three, OrbitControls, copc and laz-perf, and what they import (three.core.js,
  cross-fetch), are pinned in the import map's `integrity` table; the laz-perf wasm is fetched with its SHA-384 and
  handed to laz-perf, which fetches nothing itself. A browser that supports import-map integrity (Chrome 127+) refuses
  a CDN file that changed. `test_rules` checks every module, prefix import and CDN URL in the module script is pinned.
- **Viewer builds its DOM from elements.** No `innerHTML` is left: the info panel, layer toggles and job list use
  `textContent` and `new Option`, and `test_rules` refuses any HTML sink (`innerHTML`, `outerHTML`,
  `insertAdjacentHTML`, `document.write`, `srcdoc`, …) rather than looking for particular variable names.
  `test_rules` treats protocol-relative (`//cdn/x`) and whitespace-padded URLs as external when checking SRI.

### Fixed
- **Server:** a step whose worker thread can't start (thread exhaustion) frees its job, which answered 409 "already
  processing" until a restart. Parallel tiles' SSE `command` frames are sent in `index` order.
- **Volume:** `difference_bands.tif` is removed when `gdal raster calc` itself fails part-way, too.
- **Lock:** `env/lock.sh` runs with `pipefail` and writes a temp file it moves into place, so a failed
  `micromamba env export` fails the script instead of leaving a truncated `geo-linux-64.lock`.
- **Tests:** the micromamba pin guard reads commands, not text (a commented-out check, a hash only mentioned, or a pipe
  into any tar no longer passes); the dependabot guard finds `updates:` on the first line and `default-days` among a
  cooldown's other keys, including a `- cooldown:` that starts its entry; the changelog guard flags a version with
  no category heading.
- **Wire docs:** `ZoneVolume` no longer says all its values are positive: `net_m3` and `ground_net_m3` are signed.
- **Release:** a re-run after `publish-image` or `github-release` failed gets past PyPI (`skip-existing: true` on both
  publish steps), so the GitHub Release for that tag is still created; before, PyPI's "file already exists" failed
  `publish-pypi` and skipped it. `release.yml` is read-only at the top level: `id-token: write` moves to the two
  publish jobs. `test_rules` checks `.yaml` workflows as well as `.yml`, and refuses `write-all`, `read-all` or any
  write scope in a workflow's top-level `permissions:`.
- **Viewer:** colouring a cloud whose 2–98 % height or intensity range is flat no longer divides by zero (`ramp(NaN)`
  threw, and the cloud never rendered behind a misleading "Could not stream points").
- **Viewer:** `?api=` is accepted only as an http(s) URL (anything else falls back to the page's origin), and the
  profile image and CSV link are built as elements: a crafted `?api=` could break out of the `innerHTML` attribute
  it was pasted into (DOM XSS).
- **Tests:** the repo guards read what they claim to: quoted `uses:` refs and composite actions are pin-checked, and
  an empty scan fails; each dependabot entry is read on its own whatever key it starts with; CDN tags are parsed
  (single-quoted and bare attributes too) and an integrity value must decode to a full SHA-384/512 digest.
- **Profile:** a drawn line of one repeated position (a double-click sends the same spot twice) is refused with
  "at least two distinct positions" instead of running a profile of nothing; the viewer no longer adds a vertex where
  the last one is, so a double-click ends the line without duplicating it.
- **Volume:** the intermediate `difference_bands.tif` (six Float64 bands of the grid) is removed when zonal-stats
  fails, not only when it succeeds.
- **Build:** a failed removal of an unloadable PDAL plugin fails the image build instead of being ignored.
- **CI:** `ci.yml` and `suite.yml` declare `permissions: contents: read`, so their token no longer inherits the
  repository default; `test_rules` checks every workflow has a top-level block. INVARIANTS.md citations name their
  tests (`module::*` only proved the file existed).
- **Runner:** a tool that ran and printed bytes that aren't UTF-8 (a latin-1 path in metadata, say) is a command
  that ran, with its real exit code and output (undecodable bytes become U+FFFD). It was recorded as not run (exit 126).
- **Units:** a CRS axis in an angle or scale unit has no metre factor, in PROJJSON's object form as in its shorthand,
  so a radian or "unity" axis (factor 1 to its own base) can no longer pass the metres check.
- **Viewer:** switching jobs while one is still loading no longer mixes the two jobs' layers ("source already
  exists"); a profile's result goes to the job it was drawn on. Each point-cloud Load releases the last one's WebGL
  context, geometry and resize observer, and overlapping Loads keep only the newest. Big COPC files are read past the
  root hierarchy page, coarse levels first up to the point budget, and the log says when a cloud is partial.
- **Build:** micromamba is fetched as the pinned conda-forge package and checked against its sha256 before it is
  unpacked (Dockerfile and `env/lock.sh`).
- **CI:** the release-PR gate also requires the PR's head to be this repository, so a fork's own `dev` branch can't
  pass it.

## [0.3.0] - 2026-12-02

### Changed
- **Breaking:** a CRS given as a *name* (`"GDA2020 / MGA zone 50"`) is refused; give an authority code (`EPSG:7850+5711`), OGC URN, WKT, PROJJSON or PROJ string (see Fixed: CRS definitions are an allowlist).
- **compose.yaml's `survey` (one-shot CLI) and `test` services are marked as not suite peers** (`# nosemgrep: service-peer-label <reason>`), so argus-ci's new `service-peer-label` rule passes. `serve` keeps its labels; nothing else changes.
- **argus-cortex 0.8 → 0.18**, pinned `>=0.18,<0.19` (base dependency and the `server` extra). Nothing survey uses changed between them: `fs.safe_name`, `server.WriteGuard` and `wire.render_schema` behave as before, and the committed wire schema is byte-identical.
- **`doctor` lives in `argus_survey.doctor`** (was `argus_survey.tools.doctor`, which is not re-exported); this breaks an import cycle between `tools` and `crs`. The CLI and `/health` are unchanged.
- Project URLs: Homepage (dragonhound.dev), Documentation (docs.dragonhound.dev, was the GitHub docs tree) and Demo (sightline.dragonhound.dev); README badges for each.
- **`GET /health` is the Argus suite's `ServiceHealth`** (argus-cortex's `install_health`; argus-cortex#212). `status`, `service`, `version`, `read_only` and `tools` keep their names, values and meaning, so `HealthInfo`, the wire schema and `job.json` are unchanged. The body gains `service_version`, `started_at`, `wire` (`{"survey_version": "1"}`, the `job.json` schema version), `capabilities` (empty), `checks` (empty), `build` and `peer`. No dependency check is registered, so `status` is still always `ok` and the route always answers `200`. Two things a client could notice: the response carries `Cache-Control: no-store`, and `/health` is no longer listed in `/openapi.json`.

### Added
- **compose mounts the suite settings file** (argus-cortex ADR-0009): `survey` and `serve` mount `/etc/argus` read-only (the directory, so a host without it still starts) and join group 8120 (`argus`), so the root-owned, mode-640 `/etc/argus/suite.env` is readable as `${UID}`. Survey reads no shared value from the environment, so nothing calls `settings.apply()`.
- The compose `serve` container carries the suite's discovery labels (`argus.peer: survey`, `argus.service: argus-survey`, `argus.health: /health`, `argus.port: "8107"`), which argus-iris's agents read, and `ARGUS_PEER=survey`, so `/health` reports `peer`. Its healthcheck asks `/health?checks=0`.

### Fixed
- **Safety:** the CRS allowlist checks every PROJ parameter that opens a file, not just `+init=`. `+nadgrids=`, `+geoidgrids=`, `+grids=` and `+file=` (in a PROJ string, or one embedded in WKT), and WKT's `PROJ4_GRIDS`, may only name bare grids (`@null`, `au_ga_AUSGeoid2020_20180201.tif`). A path or URL there was a local file open, or an outbound request with PROJ networking on.
- **Safety:** the same rule covers the deformation method's `xy_grids`/`z_grids`, defmodel's `model`, WKT2's `PARAMETERFILE` (as in a `BOUNDCRS`'s abridged transformation) and every string parameter value in PROJJSON, which is parsed so JSON escapes (`\/`) can't hide a path.
- A command argument the OS can't take (an embedded NUL, say in a CRS definition) is recorded in `job.json` as not run and raised as a `ToolError`, instead of escaping `tools.run` as a bare `ValueError`.
- A CRS definition reaches `projinfo`/`gdaltransform` exactly as it was checked (stripped), not the caller's unstripped copy; WKT `GRIDFILE[...]` is held to `PARAMETERFILE`'s bare-grid rule.
- The report's DoD-beyond-LoD figure falls back to the generic `dod_lod` only when the job has that product, instead of naming a raster that was never written.
- **A failed ground re-run keeps the earlier classified cloud** (#79). Ground classified straight into `ground.copc.laz`, so a re-run that found no ground replaced the file while `job.json` still described the earlier one (its sha256 and size). It now classifies into a hidden sibling and moves it into place only after the checks pass.
- **`run` honours `force`:** `POST /jobs/{id}/run` accepted `"force": true` but dropped it, so re-running an ingested job was refused ("already ingested") and Sightline's redo from the capture panel never worked. `argus-survey run` gains `--force` to match `ingest`.
- **`doctor` NAD83(2011) → NAVD88 check** (#69): with no extent, `select_operation` passed no spatial test, and projinfo's default (`contains`, against the CRSs' own areas of use) dropped the CONUS-only GEOID18 operation. It passes `intersects` again when there is no bbox; `contains` still applies to the data's extent.

From the ai-code-auditor review (20 findings):

- **Safety:** a CRS definition must be spelled like one: an authority code (`EPSG:7850+5711`), an OGC URN, WKT, PROJJSON or a PROJ string. GDAL opens anything else as a file and fetches `http(s)://` URLs, so a path or URL given as a CRS was a local file read or an outbound request; `+init=` may only name `authority:code`. CRS *names* (`"GDA2020 / MGA zone 50"`) are no longer accepted.
- **Datums:** with the data's extent known, operation candidates must be valid over the whole of it (`projinfo --spatial-test contains`, was `intersects`). `--operation` ignores surrounding whitespace. A point `gdaltransform` can't place no longer aborts the extent lookup. The 2D CRS taken from a compound PROJJSON keeps a `BoundCRS`'s datum shift. Scale factors refuse when `proj -V` answers for fewer points than it was given.
- **Accuracy:** check points transformed into a geographic job CRS keep 10 decimals (6 was ~0.1 m of latitude).
- **QA gaps:** when at least half the covered cells are empty the median density is 0 and no gaps were reported; the empty cells are now the gaps, and the rule says so.
- **Profile:** a sample with a void on both sides is drawn as a marker instead of vanishing; ticks stay distinct for very small ranges.
- **Report:** a change's DoD figure is never another surface's raster (the generic `dod_lod` stands in only for the latest comparison).
- **Runner:** a command that could not be started (not executable, missing working directory) is recorded with exit 126 and no longer reported as a tool missing from PATH. A failed tile cancels the tiles not yet started.
- Synthetic vegetated check points obey the same exclusions as open ones. The Dockerfile guard reads continued `RUN` lines and every pip spelling; the shell-quoting test goes through a real shell; the web-view test checks the command log is untouched.

## [0.2.0] - 2026-11-19

### Fixed

From the ai-code-auditor sweep (73 findings fixed, 12 closed as not applicable):

- **QA density and gaps:** a covered cell with no points became `-9999 / cell_area` (a large negative "density" at 0.5 m, silently dropped at 1 m), because `gdal raster calc` does not propagate nodata. Empty covered cells now count as zero-density gaps, so gap % can read higher than before, correctly.
- **Accuracy:** blunder screening without a class target (every VVA, and an NVA without `--class-cm`) tests each residual against 3 × the RMSE of the group's *other* residuals (leave-one-out); with the group's own RMSE a blunder could never be flagged in a group of 9 or fewer. Groups under 3 points are not screened, and the report says so. NVA pass/fail is judged at the printed 0.1 cm, so 7.0 cm meets a 7 cm class. Check-point CSV errors name the row; short rows, non-finite coordinates and cct's per-point error lines raise a clear error.
- **Datums:** vertical datums without EPSG codes are compared by name in volume/cut-fill (two code-less datums used to pass unchecked); `--design-vertical`/`--base-vertical` accept `ellipsoidal`. Coordinate epochs (`EPSG:x@epoch`, PROJJSON `CoordinateMetadata`) are recorded instead of refused. Oblique Mercator (Hotine) working CRSs are accepted. `--operation` falls through to a matching candidate whose grids are on disk. Scale factors read ellipsoid axes in their own units (Clarke's feet) and handle spheres.
- **Safety:** CRS definitions starting with `-` or `@` are refused (projinfo read `@file`). Report values are HTML-escaped by default; the command log uses POSIX shell quoting. CLI output no longer parses zone names, CRS fields or doctor details as Rich markup (the height reference was being swallowed).
- **Robustness:** a failed untwine merge or overlay render keeps the previous output, and none of them (export included) leaves a partial file or scratch directory; sidecar writes use a per-call temp file and the job's own sidecar updates (products, warnings, steps) hold the job lock; a failed `--force` re-ingest no longer leaves ingest marked done. Refused, timed-out and missing-tool commands are recorded in the command log (exit 125, 124, 127; a refusal read "exit 0"). Large polygon WKT no longer overflows the CSV reader; vector files with more than one layer are refused, naming the layers.
- Smaller fixes: DoD figure saturation scales with the LoD; web overlays are capped on the longer side and small rasters are not upscaled; `grid.snap` never puts the origin above the minimum; north-up checks refuse flipped rasters; NaN/Inf nodata is read; ENVI byte order is taken from the header; `profile` keeps one sidecar entry matching its files; profile ticks always terminate.

### Changed
- **Breaking (wire):** requests 0.1.x accepted are refused (422 from the API, an error from the CLI): `res`, `interval` or `density_res` above 0 but below 0.01 m, or infinite/NaN; a `dsm_method` other than `idw|max` or a `chm_method` other than `max|radius` (any string passed before); a negative contour `index`. argus-sightline must regenerate its types.
- **Job ids are checked by argus-cortex's `fs.safe_name`** (argus-cortex 0.8, ai-code-auditor#56): the same rule as before (start alphanumeric, then letters, digits, `.`, `_` or `-`), now matched against the whole string and capped at 128 characters. argus-cortex (pydantic-only without extras) is now a base dependency, pinned `>=0.8,<0.9`, as is the `server` extra's.

## [0.1.2] - 2026-11-14

Reference docs, and release fixes: the image reports its tag.

### Added
- Reference docs, so argus-sightline can import them at `dev` HEAD (#42): `docs/datums.md` (Rule 1: what is refused, what counts as assumed, why red), `docs/steps.md` (each step's parameters, outputs and refusals), `docs/methods.md` (NVA/VVA accuracy and the three volume bases), `docs/provenance.md` (`job.json`), `docs/api.md` (routes, bodies, SSE, read-only posture) and a generated `docs/cli.md` (`make docs`, checked by a test). `docs/data-sources.md` covers the `--kit` truths. A test keeps every heading other repos link to.
- GitHub Releases, as in the rest of the suite: after PyPI publishes and the image passes its `/health` check, the release workflow creates a Release titled with the tag, whose notes are that version's CHANGELOG section, with the wheel and sdist attached (`rc`/`a`/`b`/`dev` tags are marked pre-release). A tag without a CHANGELOG section now fails in `build`, before anything publishes.

### Fixed
- The image reports the release's version (#51). The release passes the tag to the build as `VERSION`, which sets `SETUPTOOLS_SCM_PRETEND_VERSION` for building this package only (dependencies are synced before it is set), and the release fails unless the pushed image's `/health` version equals the tag as a PEP 440 version. `.dockerignore` is anchored so git reads it the way Docker does: `git ls-files -ci --exclude-from=.dockerignore` prints nothing.
- `POST /jobs/{id}/contours` accepts `index: 0` for no index contours, as the CLI's `--index 0` does (it was refused).

### Changed
- Release image tags follow PEP 440: `:latest` and `:X.Y` move only on a final release, never on a release candidate. The install check also runs `argus-survey --version`, which would have caught 0.1.0's broken bare install.

## [0.1.1] - 2026-11-13

Packaging fixes for 0.1.0.

### Fixed
- `pip install argus-survey` now gives a working CLI: `typer` and `rich` are base dependencies. In 0.1.0 they were only in the `cli` extra, so the installed `argus-survey` command failed with `No module named 'typer'`. `argus-survey[cli]` still works.
- CLI errors, tool stderr and warnings are printed literally. They went through Rich markup, so bracketed text such as `[server]` in an install hint, or PDAL's `[readers.las]`, was dropped or could raise a markup error.
- The image reports its real version. `.dockerignore` dropped tracked files (`.github/`, `data/in/.gitkeep`), so git in the build saw a dirty tree and the v0.1.0 image called itself `0.1.1.dev0+g087758b45.d20261113`, in `--version`, `/health` and every `job.json`'s `package_version`. A test now fails if `.dockerignore` excludes anything tracked.

### Added
- README: installing from PyPI, and the toolchain it needs.

## [0.1.0] - 2026-11-13

First release, published to PyPI and GHCR.

### Changed
- Accuracy follows the text of ASPRS Positional Accuracy Standards, Edition 2, Version 2 (2024): §7.16.1 statement wording (with the reduced-checkpoint statement below 30 points), min/max/median (§7.16), bias flagged above 25 % of the target RMSE and blunders beyond 3 × it (§7.2), a horizontal-accuracy note for photogrammetry (§7.6) (#3).

### Added
- `export --points las|e57 [--polygon P] [--thin S]` (and `POST /jobs/{id}/export`): the classified cloud as uncompressed LAS 1.4 (CRS in the header) or double-precision E57 for ReCap / Civil 3D, with a notes file stating the CRS, vertical datum, grid-to-ground factor and ASPRS class counts; streaming, count-reconciled; recorded in `job.json` `exports` (#8).
- Grid-to-ground: ingest records `scale_factors` (point scale k and convergence from `proj -V`, k's range over the extent, height factor R/(R+h) from the ellipsoidal height via the explicit geoid operation, combined factor); volume and cut/fill reports add ground-scaled areas and volumes (#12).
- E57 ingest (terrestrial scanners) via `readers.e57`; `--s-srs` required (E57 has no CRS); new source type `terrestrial` (#20).
- `ground --preset stockpile` (SMRF slope 1.0) keeps piles at the angle of repose as ground (#18).
- `surfaces --chm-method radius`: highest point within res·√2, for sparse canopy at fine resolution (#19).
- Wire contract for UIs: `argus-survey schema [--check]` writes `schema/survey-wire.schema.json` (job.json, digests, health, every request body and SSE event) with `argus_cortex.wire`; the API's request bodies moved to `models.py`, and `/health` and the SSE payloads are built from the models. [argus-sightline](https://github.com/smk762/argus-sightline) generates its types from it.
- `volume` and `cutfill` over the API take a polygon drawn on the map (`polygon_geojson`, a WGS 84 GeoJSON geometry, plus an optional zone `name`) instead of a file, the way `profile` takes a drawn line.
- `argus-survey synth DIR --kit` (`make demo-kit`): every demo input with known answers: two epochs, check points, stockpile and pad polygons and a design surface, plus `kit-truth.json`.
- Viewer (`/viewer`): MapLibre map of surfaces, density, change, contours and coverage; the classified cloud streamed from the COPC (copc.js + laz-perf + three.js) coloured by elevation/class/intensity; job CRS and warnings; profile drawing when processing is allowed.
- Docs: README walkthrough on public USGS 3DEP data (`make sample`), WA datum table, runbook, data sources, argus-atlas showcase. `make demo`/`up`/`down`.
- Ingest refuses geographic and Web Mercator working CRSs (Mercator metres are not ground metres).
- API on :8107 (`argus-survey serve`, compose `serve`): health, doctor, inputs, jobs, products by kind with HTTP Range (COPC streams), web map views (Web Mercator PNG + corners, WGS 84 GeoJSON), and `POST /jobs/{id}/{step}` for every step streaming Server-Sent Events. Read-only unless `SURVEY_ALLOW_PROCESS`; inputs are names under `SURVEY_DATA_DIR`. The API has no authentication: with the flag set, anyone who can reach the port can run steps, so set it only on a loopback or otherwise trusted listener (`docs/api.md`, "Read-only by default").
- Docs: README API route table, step names and body models (pointing at the wire schema); how check points are split into NVA/VVA; the 0.10 m default LoD; `synth DIR --kit` syntax; which commands take `--job`/`--out`. SPEC.md marked as the historical v0 brief, with where it diverges.

## [0.1.0rc1] - 2026-10-31

First release candidate: a usable CLI (milestones 1–5 of the build plan).

### Added
- `report`: one self-contained, printable `report.html` per job (no JavaScript, embedded thumbnails), with a red banner when the vertical datum was assumed, every product's SHA256, figures linked to the commands that produced them, and the full command log. `run` now ends with it.
- Scaffold from argus-pkg-template; Docker image on Ubuntu 26.04 with PDAL 2.10 / GDAL 3.13 / PROJ 9.9 from a pinned conda-forge lockfile, and datum grids (AUSGeoid2020, AUSGeoid09, GDA94→GDA2020 conformal+distortion, AGQG, GEOID18) verified by SHA256.
- `argus-survey doctor`: tool versions, PDAL/GDAL drivers and algorithms, datum grids, and the surveyor transformations (GDA2020/GDA94 → MGA + AHD, NAD83(2011) → NAVD88) resolved without ballpark fallbacks.
- One subprocess runner that records every command, and explicit coordinate-operation selection that refuses rather than falling back to a ballpark transform.
- `info` and `ingest`: CRS records (compound, ellipsoidal, user-supplied, assumed), `--t-srs` through an explicit PROJ operation with axis-order compensation, crop polygons with CRS sanity checks, streaming ingest + untwine COPC for drone-scale clouds, point-count reconciliation, LiDAR/photogrammetry detection.
- `qa`: density (mean/p5/p50/p95), class and return histograms (ASPRS names), outlier count, coverage boundary, density gaps.
- `ground`: SMRF (default) or CSF after statistical outlier flagging, per buffered tile with an exact partition check; every point kept.
- `surfaces`: DTM/DSM/CHM on a snapped grid, void masks and void % of the covered area, optional void fill, hillshade, resolution warning from ground density.
- `contours`: GPKG + GeoJSON with index contours. `run`: the whole chain.
- `volume` (stockpiles: plane / lowest-perimeter / surface base), `cutfill` (design vs surface), `change` (DoD with LoD, optional polygon), `accuracy` (ASPRS ed. 2: NVA/VVA RMSE, check-point accuracy, ≥30 rule, transformed check points), `profile` (CSV + SVG). One volume engine with fractional boundary cells; analytic tests (cone on a tilted plane at three resolutions, wedge, cut/fill signs, voids).
- `synth`: synthetic survey scenes with analytically known answers (used by the tests and for demos).
