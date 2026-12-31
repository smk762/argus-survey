"""FastAPI server for argus-survey (peer of atlas on :8105; this is :8107).

Routes::

    GET  /health                         argus-cortex's ServiceHealth: {status, service, version, read_only, tools}
                                         plus service_version, started_at, wire, capabilities, checks, build, peer
    GET  /doctor                         the toolchain report
    GET  /inputs                         point clouds, vectors, rasters and CSVs under ARGUS_SURVEY_DATA_DIR (names only)
    GET  /jobs                           {jobs: [JobDigest]}
    GET  /jobs/{id}                      the sidecar (job.json), host roots as $SURVEY_DATA_DIR / $SURVEY_JOBS_DIR
    GET  /jobs/{id}/web/{kind}           map view: raster → {png url, lon/lat corners}; vector → WGS 84 GeoJSON
    GET  /jobs/{id}/web/{kind}/image     the map view PNG
    GET  /jobs/{id}/{kind}               a product by kind (copc, dtm, report, …), with HTTP Range (COPC streams)
    POST /jobs/{id}/{step}               run a step; Server-Sent Events: step / command / warning / done | error
    GET  /                               redirects to /docs (the OpenAPI reference)

Read-only by default: every POST is refused (403) by the shared
:class:`argus_cortex.server.WriteGuard` unless ``ARGUS_SURVEY_ALLOW_PROCESS`` is truthy, and
``/health.read_only == not allow_process``. Clients name inputs relative to
``ARGUS_SURVEY_DATA_DIR`` (resolved by :func:`~argus_survey.config.resolve_under_root`, so
``../`` and symlinks out are refused) and products by ``(job_id, kind)``; no route takes a
filesystem path. A drawn profile line or volume polygon arrives as GeoJSON, not as a file.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import threading
from collections import Counter
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

try:
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
except ImportError as exc:  # pragma: no cover
    raise ImportError("Server requires: pip install argus-survey[server]") from exc

from argus_cortex.fs import write_atomic
from argus_cortex.server import WriteGuard
from argus_cortex.service import install_health
from pydantic import BaseModel

from argus_survey import __version__, config
from argus_survey.jobs import Job, JobStore, is_safe_id
from argus_survey.models import (
    SURVEY_VERSION,
    AccuracyBody,
    ChangeBody,
    ContoursBody,
    CutfillBody,
    DoneEvent,
    EmptyBody,
    ErrorEvent,
    ExportBody,
    GroundBody,
    HealthInfo,
    IngestBody,
    ProfileBody,
    QaBody,
    RasterView,
    RunBody,
    StartEvent,
    SurfacesBody,
    SurveyError,
    VolumeBody,
)
from argus_survey.tools import ToolError, versions

PROCESS_REFUSAL = (
    "processing is disabled on this host (set ARGUS_SURVEY_ALLOW_PROCESS=1 to enable POST /jobs/{id}/{step})"
)
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
INPUT_KINDS = {
    "points": (".las", ".laz", ".e57"),
    "vectors": (".geojson", ".json", ".gpkg", ".shp", ".fgb"),
    "rasters": (".tif", ".tiff", ".vrt"),
    "tables": (".csv", ".txt"),
}
MEDIA = {
    ".laz": "application/vnd.laszip",
    ".las": "application/octet-stream",
    ".tif": "image/tiff",
    ".geojson": "application/geo+json",
    ".gpkg": "application/geopackage+sqlite3",
    ".json": "application/json",
    ".html": "text/html; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


# Products are shown inline from the API's origin (the report, the profile SVG). Their generators escape every name a
# client sent, and the sandbox keeps a slip from becoming script that runs as this origin: no scripts, an opaque
# origin, nothing fetched. The report needs only its inline CSS and data: images.
PRODUCT_HEADERS = {
    "Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'",
    "X-Content-Type-Options": "nosniff",
}


class PathRedactor:
    """Rewrites the host's data and jobs roots to ``$SURVEY_DATA_DIR`` / ``$SURVEY_JOBS_DIR`` in what clients read.

    ``job.json`` on disk keeps every path exact (it is the provenance record: inputs, argv, PDAL pipelines). Over the
    API the same record names them under the two roots instead, so a client learns names, not the host's layout. A
    root matches only as a whole path: not the start of a longer name (``/data/in`` in ``/data/inputs`` or
    ``/data/in+old``), nor the tail of another path (``/mnt/data/in``). What isn't part of a name ends one (a quote,
    ``=``, ``:``, a space, a full stop that ends a sentence), and ``//`` starts one (``/vsizip//data/in/a.zip``):
    where a string can be read both ways it is rewritten, since a root left in is the host's layout sent out.
    """

    # What may not touch a root: characters that make it part of a longer name, before it and after it.
    _BEFORE = r"(?<![\w.~+-])"
    _AFTER = r"(?!\.*[\w~+@%-])"

    def __init__(self, roots: dict[str, Path]) -> None:
        forms: dict[str, str] = {}
        for name, root in roots.items():
            for form in {str(root), str(root.resolve())}:
                if form.strip("/"):
                    forms.setdefault(form.rstrip("/"), name)
        self._names = forms
        longest_first = sorted(forms, key=len, reverse=True)
        roots_re = "|".join(re.escape(f) + self._AFTER for f in longest_first)
        self._pattern = re.compile(f"{self._BEFORE}(?:{roots_re})") if forms else None

    def text(self, s: str) -> str:
        return self._pattern.sub(lambda m: self._names[m.group(0)], s) if self._pattern else s

    def __call__(self, value: Any) -> Any:
        """*value* (JSON-shaped: dicts, lists, strings, numbers) with both roots rewritten in every string, keys too."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self(k): self(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self(v) for v in value]
        return value


def _parse_host(raw: str) -> tuple[str, int | None] | None:
    """Parse an HTTP Host authority into ``(lowercased_host, port)``, or ``None`` if malformed."""
    if not raw or any(ord(ch) <= 0x20 or ord(ch) == 0x7F or ch in "/\\@?#" for ch in raw):
        return None
    if raw.startswith("["):
        end = raw.find("]")
        if end == -1:
            return None
        host = raw[1:end].lower()
        rest = raw[end + 1 :]
        if not host or not all(ch in "0123456789abcdef:." for ch in host):
            return None
        if not rest:
            return host, None
        if not rest.startswith(":"):
            return None
        port_str = rest[1:]
    elif ":" in raw:
        host, _, port_str = raw.partition(":")
        host = host.lower()
        if not host or ":" in port_str:
            return None
    else:
        return raw.lower(), None
    if not port_str.isascii() or not port_str.isdigit():
        return None
    port = int(port_str)
    if not 1 <= port <= 65535:
        return None
    return host, port


def _parse_origin(raw: str, *, allow_path: bool = False) -> tuple[str, str, int | None] | None:
    """Parse an ``http(s)://host[:port]`` origin into ``(scheme, host, port)``, or ``None``."""
    scheme, sep, rest = raw.partition("://")
    scheme = scheme.lower()
    if not sep or scheme not in {"http", "https"}:
        return None
    authority = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0] if allow_path else rest
    parsed = _parse_host(authority)
    if parsed is None:
        return None
    host, port = parsed
    return scheme, host, port


def _normalize_origin(scheme: str, host: str, port: int | None) -> str:
    default_port = 80 if scheme == "http" else 443
    rendered_host = f"[{host}]" if ":" in host else host
    if port is None or port == default_port:
        return f"{scheme}://{rendered_host}"
    return f"{scheme}://{rendered_host}:{port}"


def _allowed_hosts(origins: list[str]) -> frozenset[str]:
    hosts = set(LOOPBACK_HOSTS)
    for origin in origins:
        if (parsed := _parse_origin(origin, allow_path=True)) is not None:
            hosts.add(parsed[1])
    return frozenset(hosts)


class _HostGuard:
    """Reject untrusted ``Host`` headers (DNS rebinding) and cross-origin writes."""

    def __init__(
        self,
        app: Any,
        *,
        allowed_hosts: frozenset[str],
        allowed_origins: frozenset[str],
    ) -> None:
        self.app = app
        self.allowed_hosts = allowed_hosts
        self.allowed_origins = allowed_origins

    async def _reject(self, scope: dict[str, Any], send: Any, status: int, detail: str) -> None:
        body = b"" if scope.get("method", "").upper() == "HEAD" else json.dumps({"detail": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw_hosts = [v.decode("latin-1") for k, v in scope.get("headers", ()) if k.lower() == b"host"]
        parsed_host = _parse_host(raw_hosts[0]) if len(raw_hosts) == 1 else None
        if parsed_host is None or parsed_host[0] not in self.allowed_hosts:
            await self._reject(scope, send, 400, "invalid host header")
            return
        if scope.get("method", "").upper() not in _SAFE_METHODS:
            raw_origins = [v.decode("latin-1") for k, v in scope.get("headers", ()) if k.lower() == b"origin"]
            if raw_origins:
                parsed_origin = _parse_origin(raw_origins[0]) if len(raw_origins) == 1 else None
                if parsed_origin is None:
                    await self._reject(scope, send, 403, "cross-origin request refused")
                    return
                scheme, o_host, o_port = parsed_origin
                default_port = 80 if scheme == "http" else 443
                same_origin = o_host == parsed_host[0] and (o_port or default_port) == (parsed_host[1] or default_port)
                if not same_origin and _normalize_origin(scheme, o_host, o_port) not in self.allowed_origins:
                    await self._reject(scope, send, 403, "cross-origin request refused")
                    return
        await self.app(scope, receive, send)


def _refuse(allow_process: bool):  # noqa: ANN202 - argus_cortex Refuse
    def refuse(scope, headers) -> str | None:  # noqa: ANN001 - starlette Scope / Headers
        return None if allow_process else PROCESS_REFUSAL

    return refuse


def create_app(
    *,
    cors: bool = False,
    cors_origins: list[str] | None = None,
    data_dir: str | Path | None = None,
    jobs_dir: str | Path | None = None,
    allow_process: bool | None = None,
) -> FastAPI:
    """Build the app. Omitted arguments fall back to the ``ARGUS_SURVEY_*`` environment."""
    allow = config.process_allowed(allow_process)
    data_root = config.data_dir(data_dir)
    store = JobStore(config.jobs_dir(jobs_dir))
    public = PathRedactor({"$SURVEY_DATA_DIR": data_root, "$SURVEY_JOBS_DIR": store.root})

    def http(status: int, detail: str) -> HTTPException:
        """An error the client may read: host roots become ``$SURVEY_DATA_DIR`` / ``$SURVEY_JOBS_DIR``."""
        return HTTPException(status, public.text(detail))

    busy: set[str] = set()  # jobs a step is writing
    compared: Counter[str] = Counter()  # jobs a change is reading as its other epoch
    busy_lock = threading.Lock()

    app = FastAPI(
        title="Argus Survey",
        description="Point-cloud deliverables for land surveyors, with every datum and command recorded.",
        version=__version__,
    )
    configured_origins = config.cors_origins(cors_origins)
    allowed_hosts = _allowed_hosts(configured_origins)
    allowed_origins = (
        frozenset(
            _normalize_origin(*p) for o in configured_origins if (p := _parse_origin(o, allow_path=True)) is not None
        )
        if cors
        else frozenset()
    )
    if not allow:
        app.add_middleware(WriteGuard, refuse=_refuse(allow))
    if cors:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=configured_origins,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
        )
    # Outermost so DNS-rebinding Host headers are refused before CORS handles preflight or adds headers.
    app.add_middleware(_HostGuard, allowed_hosts=allowed_hosts, allowed_origins=allowed_origins)

    # ── helpers ──
    def job_or_404(job_id: str) -> Job:
        if not is_safe_id(job_id):
            raise http(400, f"invalid job id {job_id!r}")
        try:
            return store.open(job_id)
        except SurveyError as exc:
            raise http(404, str(exc)) from exc

    def data_path(name: str, label: str) -> Path:
        try:
            path = config.resolve_under_root(data_root, name, label)
        except SurveyError as exc:
            raise http(400, str(exc)) from exc
        if not path.exists():
            raise http(404, f"{label} {name!r} not found under the data root")
        return path

    def opt_path(name: str | None, label: str) -> Path | None:
        return data_path(name, label) if name else None

    def check_names(body: BaseModel) -> None:
        """Refuse a body naming a file outside the data root (400) or not in it (404), before its step is accepted.

        The runners resolve the same names again when they use them; this is what makes a bad one an HTTP status
        rather than the stream's ``error`` event, and keeps ``ingest``/``run`` from creating a job for it.
        """
        for name in getattr(body, "inputs", []):
            data_path(name, "input")
        for field in ("design", "checks", "line_file"):
            if (name := getattr(body, field, None)) is not None:
                data_path(name, field)
        for field in ("crop", "polygon"):
            opt_path(getattr(body, field, None), field)
        kind, _, name = getattr(body, "base", "").partition(":")
        if kind == "surface":
            data_path(name, "base surface")

    # ── reads ──
    # The suite's one health shape (argus_cortex.service.ServiceHealth). HealthInfo's five fields keep their names
    # and values: status, service, version and read_only are the contract's own, and `tools` rides along as an
    # extra. No dependency check is registered, so `status` stays "ok" (HealthInfo's only value) and the route
    # answers 200 as before; a missing tool still shows as a null version in `tools`, and in full at /doctor.
    async def health_extra() -> dict[str, Any]:
        # versions() shells out on its first call (cached after): keep that off the event loop.
        tools = await asyncio.to_thread(versions)
        return HealthInfo(version=__version__, read_only=not allow, tools=tools).model_dump(
            mode="json", include={"tools"}
        )

    install_health(
        app,
        service="argus-survey",
        version=__version__,
        wire={"survey_version": str(SURVEY_VERSION)},
        read_only=not allow,
        extra=health_extra,
    )

    @app.get("/doctor")
    def doctor() -> dict[str, Any]:
        from argus_survey.doctor import doctor as run_doctor

        report = run_doctor(verify_grid_digests=False)
        return {"ok": report.ok, **report.model_dump()}

    @app.get("/inputs")
    def inputs() -> dict[str, list[str]]:
        out: dict[str, list[str]] = {k: [] for k in INPUT_KINDS}
        if data_root.is_dir():
            root = data_root.resolve()
            # Listing the data root *is* this route: it is the input picker, and the root is the operator's
            # mounted input folder, so a cached index would only hide the file they just dropped in. Hidden
            # dirs are pruned rather than walked; the handler is sync, so it runs off the event loop.
            for dirpath, dirnames, filenames in os.walk(root):  # nosemgrep: handler-scans-all
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for name in filenames:
                    if name.startswith("."):
                        continue
                    rel = (Path(dirpath) / name).relative_to(root)
                    for kind, suffixes in INPUT_KINDS.items():
                        if Path(name).suffix.lower() in suffixes and (Path(dirpath) / name).is_file():
                            out[kind].append(str(rel))
        for paths in out.values():
            paths.sort(key=lambda p: Path(p).parts)
        return out

    @app.get("/jobs")
    def jobs() -> dict[str, Any]:
        return {"jobs": [d.model_dump(mode="json") for d in store.list()]}

    @app.get("/jobs/{job_id}")
    def job(job_id: str) -> dict[str, Any]:
        return public(job_or_404(job_id).sidecar.model_dump(mode="json"))

    @app.get("/jobs/{job_id}/web/{kind}", response_model=None)
    def web(job_id: str, kind: str) -> dict[str, Any] | FileResponse:
        from argus_survey import overlays

        j = job_or_404(job_id)
        try:
            if kind in overlays.VECTOR_KINDS:
                return FileResponse(overlays.vector_wgs84(j, kind), media_type="application/geo+json")
            meta = overlays.raster_overlay(j, kind)
        except SurveyError as exc:
            raise http(404, str(exc)) from exc
        return RasterView.model_validate({**meta, "url": f"/jobs/{job_id}/web/{kind}/image"}).model_dump(mode="json")

    @app.get("/jobs/{job_id}/web/{kind}/image")
    def web_image(job_id: str, kind: str) -> FileResponse:
        from argus_survey import overlays

        j = job_or_404(job_id)
        try:
            meta = overlays.raster_overlay(j, kind)
        except SurveyError as exc:
            raise http(404, str(exc)) from exc
        return FileResponse(j.path(".web") / meta["png"], media_type="image/png")

    @app.get("/jobs/{job_id}/{kind}")
    def product(job_id: str, kind: str) -> FileResponse:
        """A product by kind. Starlette's FileResponse honours ``Range`` (206), so COPC readers stream it."""
        j = job_or_404(job_id)
        p = j.sidecar.products.get(kind)
        if p is None:
            raise http(404, f"job {job_id!r} has no {kind!r} (has: {', '.join(sorted(j.sidecar.products))})")
        try:
            path = j.path(p.path)
        except SurveyError as exc:  # job.json names a file outside the job dir
            raise http(404, str(exc)) from exc
        if not path.is_file():
            raise http(410, f"{p.path} is recorded but missing on disk")
        media = MEDIA.get(path.suffix.lower(), "application/octet-stream")
        disposition = (
            "inline" if path.suffix.lower() in {".html", ".svg", ".json", ".geojson", ".csv"} else "attachment"
        )
        return FileResponse(
            path,
            media_type=media,
            filename=path.name,
            content_disposition_type=disposition,
            headers=PRODUCT_HEADERS,
        )

    # ── processing (SSE) ──
    def steps() -> dict[str, tuple[type[BaseModel], Callable[[Job, Any], Any], bool]]:
        """step → (body model, runner, creates the job)."""
        from argus_survey.accuracy import accuracy
        from argus_survey.change import change
        from argus_survey.contours import contours
        from argus_survey.export import export_points
        from argus_survey.ground import ground
        from argus_survey.ingest import ingest
        from argus_survey.pipeline import run_all
        from argus_survey.profile import profile
        from argus_survey.qa import qa
        from argus_survey.report import report
        from argus_survey.surfaces import surfaces
        from argus_survey.volume import cutfill, volume

        def base_arg(b: VolumeBody) -> str:
            kind, _, name = b.base.partition(":")
            return f"surface:{data_path(name, 'base surface')}" if kind == "surface" else b.base

        def drawn_file(j: Job, stem: str, name: str, geom: dict[str, Any]) -> Path:
            """A drawn WGS 84 geometry as a GeoJSON file in the job dir, named by its content so the argv recorded
            in ``job.json`` keeps pointing at the exact geometry used (a later drawing never overwrites it)."""
            text = json.dumps(
                {
                    "type": "FeatureCollection",
                    "features": [{"type": "Feature", "properties": {"name": name}, "geometry": geom}],
                },
                sort_keys=True,
            )
            path = j.path(f".{stem}-{hashlib.sha256(text.encode()).hexdigest()[:16]}.geojson")
            write_atomic(path, text)
            return path

        def zone(j: Job, b: VolumeBody | CutfillBody, *, required: bool) -> tuple[Path | None, str | None]:
            """The polygon file and its CRS: a named file under the data root, or a drawn WGS 84 geometry."""
            if b.polygon is not None and b.polygon_geojson is not None:
                raise SurveyError("give polygon (a file) or polygon_geojson (a drawn geometry), not both")
            if b.polygon_geojson is None:
                if required and b.polygon is None:
                    raise SurveyError("give polygon (a file under the data root) or polygon_geojson (drawn, WGS 84)")
                if b.name is not None:
                    raise SurveyError(
                        "name applies to a drawn polygon (polygon_geojson); a file's zones keep their names"
                    )
                return opt_path(b.polygon, "polygon"), b.polygon_srs
            if b.polygon_srs is not None:
                raise SurveyError("polygon_geojson is always WGS 84 (EPSG:4326); polygon_srs applies to a polygon file")
            geom = b.polygon_geojson
            if geom.get("type") not in {"Polygon", "MultiPolygon"} or not geom.get("coordinates"):
                raise SurveyError("polygon_geojson must be a GeoJSON Polygon or MultiPolygon geometry")
            return drawn_file(j, "drawn-polygon", b.name or "drawn polygon", geom), "EPSG:4326"

        def volume_run(j: Job, b: VolumeBody) -> Any:
            poly, srs = zone(j, b, required=True)
            return volume(
                j,
                poly,  # type: ignore[arg-type]
                base=base_arg(b),
                surface=b.surface,
                polygon_srs=srs,
                allow_voids=b.allow_voids,
                resample=b.resample,
                base_vertical=b.base_vertical,
            )

        def cutfill_run(j: Job, b: CutfillBody) -> Any:
            poly, srs = zone(j, b, required=False)
            return cutfill(
                j,
                data_path(b.design, "design"),
                polygon=poly,
                polygon_srs=srs,
                surface=b.surface,
                design_vertical=b.design_vertical,
                resample=b.resample,
                allow_voids=b.allow_voids,
            )

        def profile_run(j: Job, b: ProfileBody) -> Any:
            if (b.line is None) == (b.line_file is None):
                raise SurveyError("give exactly one of line (GeoJSON geometry, WGS 84) or line_file")
            if b.line is not None:
                try:  # a double-click lands twice on one spot: [p, p] is two positions but no line
                    distinct = {tuple(float(v) for v in pos) for pos in b.line.get("coordinates") or []}
                except (TypeError, ValueError):
                    distinct = set()
                if b.line.get("type") != "LineString" or len(distinct) < 2:
                    raise SurveyError("line must be a GeoJSON LineString with at least two distinct positions")
                path = drawn_file(j, "drawn-line", "drawn line", b.line)
                return profile(j, path, step=b.step, line_srs="EPSG:4326")
            return profile(j, data_path(b.line_file, "line_file"), step=b.step, line_srs=b.line_srs)  # type: ignore[arg-type]

        return {
            "ingest": (
                IngestBody,
                lambda j, b: ingest(
                    j,
                    [data_path(n, "input") for n in b.inputs],
                    t_srs=b.t_srs,
                    s_srs=b.s_srs,
                    assume_vertical=b.assume_vertical,
                    operation=b.operation,
                    crop=opt_path(b.crop, "crop"),
                    crop_srs=b.crop_srs,
                    force=b.force,
                ),
                True,
            ),
            "qa": (QaBody, lambda j, b: qa(j, density_res=b.density_res, min_density=b.min_density), False),
            "ground": (
                GroundBody,
                lambda j, b: ground(j, method=b.method, params=b.params, preset=b.preset, keep_classes=b.keep_classes),
                False,
            ),
            "surfaces": (
                SurfacesBody,
                lambda j, b: surfaces(
                    j,
                    res=b.res,
                    dtm=b.dtm,
                    dsm=b.dsm,
                    chm=b.chm,
                    fill_voids=b.fill_voids,
                    dsm_method=b.dsm_method,
                    chm_method=b.chm_method,
                ),
                False,
            ),
            "contours": (ContoursBody, lambda j, b: contours(j, interval=b.interval, index=b.index or None), False),
            "volume": (VolumeBody, volume_run, False),
            "cutfill": (CutfillBody, cutfill_run, False),
            "change": (
                ChangeBody,
                lambda j, b: change(
                    j,
                    job_or_404(b.against),
                    surface=b.surface,
                    lod=b.lod,
                    lod_from_accuracy=b.lod_from_accuracy,
                    polygon=opt_path(b.polygon, "polygon"),
                    polygon_srs=b.polygon_srs,
                ),
                False,
            ),
            "accuracy": (
                AccuracyBody,
                lambda j, b: accuracy(
                    j,
                    data_path(b.checks, "checks"),
                    checks_crs=b.crs,
                    cols=tuple(b.cols),
                    checkpoint_rmse=b.checkpoint_rmse,
                    surface=b.surface,
                    target_class_cm=b.class_cm,
                ),
                False,
            ),
            "profile": (ProfileBody, profile_run, False),
            "export": (
                ExportBody,
                lambda j, b: export_points(
                    j, b.points, polygon=opt_path(b.polygon, "polygon"), polygon_srs=b.polygon_srs, thin=b.thin
                ),
                False,
            ),
            "report": (EmptyBody, lambda j, _b: report(j), False),
            "run": (
                RunBody,
                lambda j, b: run_all(
                    j,
                    [data_path(n, "input") for n in b.inputs],
                    res=b.res,
                    interval=b.interval,
                    t_srs=b.t_srs,
                    s_srs=b.s_srs,
                    assume_vertical=b.assume_vertical,
                    operation=b.operation,
                    crop=opt_path(b.crop, "crop"),
                    crop_srs=b.crop_srs,
                    method=b.method,
                    preset=b.preset,
                    fill_voids=b.fill_voids,
                    force=b.force,
                    echo=lambda _m: None,
                ),
                True,
            ),
        }

    @app.post("/jobs/{job_id}/{step}")
    async def process(job_id: str, step: str, body: dict[str, Any] | None = None) -> StreamingResponse:
        table = steps()
        if step not in table:
            raise http(404, f"unknown step {step!r} (one of {', '.join(table)})")
        model, runner, creates = table[step]
        try:
            parsed = model.model_validate(body or {})
        except ValueError as exc:
            raise http(422, str(exc)) from exc
        if not is_safe_id(job_id):
            raise http(400, f"invalid job id {job_id!r}")
        check_names(parsed)
        # A change also reads the other epoch's sidecar and rasters, so no step may rewrite that job meanwhile.
        # Several changes may read one baseline at once.
        other = parsed.against if isinstance(parsed, ChangeBody) else None

        def free() -> None:
            with busy_lock:
                busy.discard(job_id)
                if other is not None:
                    compared[other] -= 1

        # Take the job before reading it: a sidecar read while another step runs is stale once that step ends,
        # and the first save() from it would drop that step's products, steps and commands.
        with busy_lock:
            if job_id in busy:
                raise http(409, f"job {job_id!r} is already processing")
            if compared[job_id]:
                raise http(409, f"job {job_id!r} is being compared by another job's change")
            if other in busy and other != job_id:
                raise http(409, f"job {other!r} is already processing; compare against it once it is done")
            busy.add(job_id)
            if other is not None:
                compared[other] += 1
        try:
            j = store.open(job_id, create=creates)
        except BaseException as exc:  # nothing runs, so nothing else would free the job
            free()
            if isinstance(exc, SurveyError):
                raise http(404, str(exc)) from exc
            raise

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

        def put(event: str, data: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, (event, public(data)))

        def work() -> None:
            j.listeners.append(put)
            try:
                put("start", StartEvent(job=job_id, step=step).model_dump())
                result = runner(j, parsed)
                payload = result.model_dump(mode="json") if isinstance(result, BaseModel) else {"result": str(result)}
                done = DoneEvent(
                    job=job_id,
                    step=step,
                    result=payload,
                    products=sorted(j.sidecar.products),
                    warnings=j.sidecar.warnings,
                )
                put("done", done.model_dump(mode="json"))
            except ToolError as exc:
                put("error", ErrorEvent(message=str(exc), stderr=exc.stderr_tail[-2000:]).model_dump())
            except (SurveyError, HTTPException) as exc:
                msg = exc.detail if isinstance(exc, HTTPException) else str(exc)
                put("error", ErrorEvent(message=msg).model_dump(exclude_none=True))
            except Exception as exc:  # noqa: BLE001 - surfaced to the client, logged by structlog upstream
                msg = f"internal error: {exc.__class__.__name__}: {exc}"
                put("error", ErrorEvent(message=msg).model_dump(exclude_none=True))
            finally:
                j.listeners.remove(put)
                free()
                loop.call_soon_threadsafe(queue.put_nowait, None)

        try:
            threading.Thread(target=work, name=f"survey-{job_id}-{step}", daemon=True).start()
        except BaseException:  # no thread, so work()'s finally never runs: free the job here or it is busy for good
            free()
            raise

        async def stream() -> AsyncIterator[str]:
            while (item := await queue.get()) is not None:
                event, data = item
                yield f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )

    # The service serves no pages: argus-sightline is survey's UI (docs/adr/0001-retire-the-built-in-viewer.md).
    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse("/docs")

    return app
