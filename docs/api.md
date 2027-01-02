# HTTP API

`argus-survey serve` (or `make up`) starts the API on **:8107**. It runs the same steps as the CLI
and writes the same `job.json`. The request bodies, `HealthInfo`, the SSE payloads and `job.json` are all
defined in one JSON Schema,
[`schema/survey-wire.schema.json`](https://github.com/smk762/argus-survey/blob/dev/schema/survey-wire.schema.json)
(regenerate with `argus-survey schema`). Generate client types from it rather than from these tables.

## Read-only by default

Every `POST` is refused with `403` and
`{"detail": "processing is disabled on this host (set ARGUS_SURVEY_ALLOW_PROCESS=1 …)"}` unless `ARGUS_SURVEY_ALLOW_PROCESS`
is `1`, `true`, `yes` or `on`. `GET /health` reports the posture as `read_only` (`not ARGUS_SURVEY_ALLOW_PROCESS`), and
clients disable their write controls on it. Its `capabilities` say the same in two parts: `process` is whether steps
run, and `web_view_cache` is whether a read may write the map-view cache described next (always `true`).

**Two GET routes write a cache.** `GET /jobs/{id}/web/{kind}` and `…/image` build a [map view](#routes) the first time
it is asked for and keep it under `<job>/.web/`. That happens whatever `ARGUS_SURVEY_ALLOW_PROCESS` says, so
`read_only` means "no processing steps", not "nothing is written". No read changes `job.json` or a product.

- **The jobs directory must be writable** for a view that isn't cached yet. On a read-only mount the request fails
  with an error status; views already in the cache are still served.
- **How much a client can write:** one view per job, product and product version. The kinds are a fixed list and the
  routes take no options, so repeating a request adds nothing. A raster view is a PNG of at most 2048 px on its longer
  side, and a vector view is that product's GeoJSON in WGS 84.
- **It costs CPU:** building a view runs GDAL on the server, but only one build runs per view: requests that arrive
  while it runs wait for it and get its result. A build writes to a scratch file and renames it into `.web/` when it is
  complete, so a request never gets half a view.
- **It uses disk, with no cap:** anyone who can reach the port can make the jobs volume grow, by asking for every view
  of every job. Nothing limits the total or evicts a view, and a rebuilt product gets a new view beside the previous
  one. `.web/` is safe to delete.
- **There is no switch for it.** `ARGUS_SURVEY_ALLOW_PROCESS` doesn't turn it off; `web_view_cache` in `/health` only
  reports it. To stop it, keep clients from the port or mount the jobs directory read-only.

**The API has no authentication**, and `read_only` doesn't make a port safe to expose. With processing off, anyone who
can reach it can still read every job and product, list the input names, and make the server spend CPU and disk on map views as above.
Keep the listener on loopback or a network you trust, or behind an authenticating proxy, in either mode.

`ARGUS_SURVEY_ALLOW_PROCESS` is the only gate on the process routes: with it on,
anyone who can reach the port can start PDAL, GDAL and PROJ runs and write under the jobs directory. So turn it on
only where the listener is loopback or a network you trust. `argus-survey serve` binds `127.0.0.1` unless `--host`
says otherwise, and compose publishes the port on `${SURVEY_BIND:-127.0.0.1}`. To offer processing beyond the host,
keep that bind and put an authenticating reverse proxy in front; don't set `SURVEY_BIND` or `--host` to a routable
address with the flag on.

Clients never send filesystem paths:

- **Inputs** are names relative to `ARGUS_SURVEY_DATA_DIR` (`/data/in` in the image), resolved under that root. `GET
  /inputs` lists what is there. The same rule covers every body field that names a file: `inputs` and `crop` (`ingest`,
  `run`), `polygon` (`volume`, `cutfill`, `change`, `export`), the name in `base: "surface:<name>"` (`volume`), `design`
  (`cutfill`), `checks` (`accuracy`) and `line_file` (`profile`). A name that leads out of the root (`..`, an absolute
  path elsewhere, a symlink out) is refused with `400` ("escapes the configured root"), and one that doesn't exist with
  `404` ("not found under the data root"). Both come before the step is accepted: no stream starts, and `ingest` and
  `run` create no job.
- **Jobs** are ids matching `^[A-Za-z0-9][A-Za-z0-9._-]*$`, under `ARGUS_SURVEY_JOBS_DIR`.
- **Products** are addressed by `(job id, kind)`.

`serve --cors` allows the origins in `ARGUS_SURVEY_CORS_ORIGINS` (default `http://localhost:3000`) and exposes the
`Range` headers that COPC streaming needs.

Every request, reads and `/health` included, is a `403` `{"detail": "untrusted Host"}` unless its `Host` is an IP
address, `localhost`, `survey`, `argus-survey` or a name in `ARGUS_SURVEY_TRUSTED_HOSTS` (comma-separated, no port).
Otherwise a web page could point its own domain name at the API (DNS rebinding) and read your jobs
([ADR 0002](adr/0002-refuse-an-unlisted-host-on-every-request.md)). List every other name in use: a machine name, a
reverse proxy's public name, `host.docker.internal`, a generated container name.

**This check stops DNS rebinding and nothing else.** The list of names is what does it: a rebound page sends its own
domain name as `Host`. An IP address, public or private, is accepted without being compared to anything, because a page
loaded from an address is already on that address. So the check doesn't limit who can connect: anyone who can reach the
port can send an accepted `Host`.

With processing on, a `POST` whose `Origin` is another site's is a `403` as well, so a page you visit can't start a step.
Allowed are a request with no `Origin` (curl, a script), one from the API's own address, and an origin listed in
`ARGUS_SURVEY_CORS_ORIGINS` when `--cors` is on. `*` in that list does not allow writes.

## Routes

| Route | Returns |
|---|---|
| `GET /health` | `HealthInfo`: `{status, service, version, read_only, tools}`, inside the Argus suite's `ServiceHealth` body (argus-cortex), which adds `service_version`, `started_at`, `wire` (`survey_version`, the `job.json` schema version), `capabilities`, `checks`, `build` and `peer`. `status` is always `ok` and the route always answers `200`: no dependency check is registered, and a missing tool shows as `null` in `tools` and in full at `GET /doctor`. Not listed in `/openapi.json` |
| `GET /doctor` | the toolchain report, as `argus-survey doctor`, plus `ok` |
| `GET /inputs` | `{points, vectors, rasters, tables}`: names under `ARGUS_SURVEY_DATA_DIR`, by file type |
| `GET /jobs` | `{jobs: [JobDigest]}` |
| `GET /jobs/{id}` | the sidecar (`job.json`); see [Provenance](provenance.md). Paths under the host's data and jobs roots read `$SURVEY_DATA_DIR/…` and `$SURVEY_JOBS_DIR/…`, in `inputs`, recorded argv and pipelines alike (SSE frames too); `job.json` on disk keeps them exact. The two are fixed placeholders for `ARGUS_SURVEY_DATA_DIR` and `ARGUS_SURVEY_JOBS_DIR`, spelled without the prefix because clients read them; they are not settings to look up |
| `GET /jobs/{id}/{kind}` | a product by kind (`copc`, `dtm`, `report`, …), with HTTP Range (`206`), so COPC readers stream it. `404` if the job has no such product, `410` if it is recorded but missing on disk |
| `GET /jobs/{id}/web/{kind}` | a map view: a raster gives `RasterView` (`{kind, png, url, coordinates, range, ramp}`, lon/lat corners), a vector gives WGS 84 GeoJSON |
| `GET /jobs/{id}/web/{kind}/image` | the raster map view's EPSG:3857 PNG |
| `POST /jobs/{id}/{step}` | run a step, streamed as Server-Sent Events |
| `GET /` | redirects to `/docs`, the OpenAPI reference. Survey serves no pages; its UI is argus-sightline |

## Request bodies

`POST /jobs/{id}/{step}` takes a JSON body whose fields mirror the CLI options of that step (see the
[CLI reference](cli.md) and [Workflow steps](steps.md)). Unknown fields are rejected with `422`.

| `{step}` | Body | Notes |
|---|---|---|
| `ingest` | `IngestBody` | `inputs` (names), `t_srs`, `s_srs`, `assume_vertical`, `operation`, `crop`, `crop_srs`, `force`. Creates the job. |
| `qa` | `QaBody` | `density_res`, `min_density` |
| `ground` | `GroundBody` | `method`, `preset`, `params`, `keep_classes` |
| `surfaces` | `SurfacesBody` | `res`, `dtm`, `dsm`, `chm`, `fill_voids`, `dsm_method`, `chm_method` |
| `contours` | `ContoursBody` | `interval`, `index` (`0` or `null`: no index contours) |
| `volume` | `VolumeBody` | `polygon` (a file name) **or** `polygon_geojson` (a WGS 84 Polygon/MultiPolygon geometry drawn on the map) with an optional `name`; `base`, `surface`, `polygon_srs`, `allow_voids`, `resample`, `base_vertical` |
| `cutfill` | `CutfillBody` | `design`, plus a polygon as for `volume`; `surface`, `design_vertical`, `resample`, `allow_voids` |
| `change` | `ChangeBody` | `against` (a job id), `lod` or `lod_from_accuracy`, `surface`, `polygon`, `polygon_srs` |
| `accuracy` | `AccuracyBody` | `checks`, `crs`, `cols`, `checkpoint_rmse`, `class_cm`, `surface` |
| `profile` | `ProfileBody` | `line` (a WGS 84 LineString drawn on the map) **or** `line_file`; `line_srs`, `step` |
| `export` | `ExportBody` | `points` (`las` or `e57`), `polygon`, `polygon_srs`, `thin` |
| `report` | `EmptyBody` | `{}` |
| `run` | `RunBody` | `IngestBody` plus `res`, `interval`, `method`, `preset`, `fill_voids`. Creates the job. |

Drawn geometry is saved in the job directory under a content hash, so the recorded argv keeps pointing at
the exact geometry used. Steps other than `ingest` and `run` need the job to exist (`404`). Only one step
runs per job at a time: a second `POST` while one is running gets `409`. A `change` also holds the job it compares
`against`: a step on that job gets `409` until the change ends, and so does a change against a job that is running a
step (several changes may share one baseline). An unknown step is `404`.

## Server-Sent Events

The response to a `POST` is a `text/event-stream`. Each event's `data` is JSON:

| Event | Payload | When |
|---|---|---|
| `start` | `StartEvent` `{job, step}` | the step was accepted and is running |
| `step` | `StepEvent` `{step, state: start\|done, seconds}` | a step started or finished (`run` reports each of its steps) |
| `command` | `CommandEvent` `{index, step, tool, seconds, returncode}` | one tool call finished; `index` is its 1-based place in `job.json` → `commands` |
| `warning` | `WarningEvent` `{message}` | a warning, also appended to `job.json` → `warnings` |
| `done` | `DoneEvent` `{job, step, result, products, warnings}` | success: the step's own report, then the job's product kinds and warnings. `run` gives the job's `JobDigest` as `result`; `report` gives `{path}`, the file's name in the job directory (fetch it with `GET /jobs/{id}/report`) |
| `error` | `ErrorEvent` `{message, stderr}` | a refusal or tool failure; `stderr` is the failed tool's stderr tail |

**A `200` means the step was accepted, not that it worked.** What can be checked before the step starts has an HTTP
status and no stream: `400` (a bad job id, a name outside the data root), `403` (processing is off), `404` (no such
job, step or file), `409` (the job is busy) and `422` (a bad body). Everything after that arrives in a `200` stream, so
read it to its last event: only `done` is success.

The stream ends after `done` or `error`. A refusal the step itself makes (for example a missing vertical datum, see
[Datums](datums.md#what-is-refused)) arrives as `error` with the same sentence the CLI prints.

An `ingest` or `run` refused in the stream has already created its job, which stays with the commands run so far. If
the ingest itself didn't finish, post it again to the same id once the cause is fixed. If a later step of `run` failed,
the ingest is done: run the remaining steps, or post again with `force` to start over.
