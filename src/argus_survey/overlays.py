"""Web views of a job's products for map clients (argus-sightline): Web Mercator PNGs and WGS 84 GeoJSON.

The survey products stay in the job CRS (MGA, PCG2020, …); a web map needs EPSG:3857
images placed by their lon/lat corners and lon/lat vectors. These are *derived views*,
cached under ``<job>/.web/`` and rebuilt when the product's SHA256 changes. Their commands are not
recorded in the sidecar (a GET must not change job.json), and they are never
deliverables and never feed a computation. One build runs per view at a time: requests that
arrive while it runs wait for it and get its result. Raster views are coloured with a fixed ramp
(heights by the product's own min/max; DoD diverging around 0) so they read at a glance.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from argus_survey import rasters
from argus_survey.jobs import Job
from argus_survey.models import SurveyError
from argus_survey.tools import run, run_json

RASTER_KINDS = (
    *("hillshade", "dtm", "dsm", "chm", "density"),
    *("dod", "dod_lod", "dod_dtm", "dod_dtm_lod", "dod_dsm", "dod_dsm_lod"),  # change: latest, and per surface
)
VECTOR_KINDS = ("contours_geojson", "boundary", "gaps")
TERRAIN = [
    (0.0, (43, 131, 186)),
    (0.25, (171, 221, 164)),
    (0.5, (255, 255, 191)),
    (0.75, (253, 174, 97)),
    (1.0, (215, 25, 28)),
]
WEB_MAX_PX = 2048
VIEW_VERSION = 2  # bump when the rendering changes, so cached views are rebuilt (2: transparent DoD zero)


def _cache(job: Job, kind: str, suffix: str) -> tuple[Path, Path]:
    product = job.sidecar.products.get(kind)
    if product is None:
        raise SurveyError(f"job {job.id!r} has no {kind!r} product")
    web = job.path(".web")
    web.mkdir(exist_ok=True)
    return web / f"{kind}.{product.sha256[:16]}.v{VIEW_VERSION}{suffix}", job.path(product.path)


def web_size(width: int, height: int, max_px: int = WEB_MAX_PX) -> list[str]:
    """``gdalwarp -ts`` arguments capping the longer side at *max_px* (none when the raster is already smaller)."""
    if max(width, height) <= max_px:
        return []
    return ["-ts", str(max_px), "0"] if width >= height else ["-ts", "0", str(max_px)]


_builds: dict[Path, tuple[threading.Lock, int]] = {}  # view → its lock and how many requests hold or await it
_builds_guard = threading.Lock()


@contextmanager
def _one_build(view: Path) -> Iterator[None]:
    """Serialise builds of one cached *view* in this process. Look in the cache again once inside."""
    with _builds_guard:
        lock, users = _builds.get(view, (threading.Lock(), 0))
        _builds[view] = (lock, users + 1)
    try:
        with lock:
            yield
    finally:
        with _builds_guard:
            lock, users = _builds.pop(view)
            if users > 1:
                _builds[view] = (lock, users - 1)


def _publish(tmp: Path, final: Path) -> None:
    """Move a finished file into the cache atomically, so a reader never sees half of it."""
    os.replace(tmp, final)


def raster_overlay(job: Job, kind: str) -> dict[str, Any]:
    """PNG path + the four lon/lat corners MapLibre's image source wants (TL, TR, BR, BL)."""
    if kind not in RASTER_KINDS:
        raise SurveyError(f"{kind!r} has no map view (one of {', '.join(RASTER_KINDS)})")
    png, src = _cache(job, kind, ".png")
    meta_path = png.with_suffix(".json")
    if png.is_file() and meta_path.is_file():
        return json.loads(meta_path.read_text())
    with _one_build(png):
        if png.is_file() and meta_path.is_file():
            return json.loads(meta_path.read_text())
        return _build_raster(kind, src, png, meta_path)


def _build_raster(kind: str, src: Path, png: Path, meta_path: Path) -> dict[str, Any]:
    # scratch unique to this call: two requests for one view must not share (or delete) each other's files,
    # whichever process they run in (_one_build only knows this one)
    work = Path(tempfile.mkdtemp(prefix=f".{kind}-", dir=png.parent))
    try:
        coloured = src
        value_range: list[float] | None = None
        ramp_name = "hillshade"
        if kind != "hillshade":
            s = rasters.stats(src, sink=None, step="web")
            lo = 0.0 if s.minimum is None else s.minimum
            hi = 1.0 if s.maximum is None else s.maximum
            if kind.startswith("dod"):
                m = max(abs(lo), abs(hi), 0.1)
                # transparent at 0 so "no change" shows the map beneath; opaque at the ends
                ramp = [(-m, (33, 102, 172, 255)), (0.0, (247, 247, 247, 0)), (m, (178, 24, 43, 255))]
                value_range, ramp_name = [-m, m], "diverging"
            else:
                ramp = [(lo + f * (hi - lo), (*c, 255)) for f, c in TERRAIN]
                value_range, ramp_name = [lo, hi], "terrain"
            table = work / "ramp.txt"
            table.write_text("".join(f"{v!r} {r} {g} {b} {a}\n" for v, (r, g, b, a) in ramp) + "nv 0 0 0 0\n")
            coloured = work / "c.tif"
            run(["gdaldem", "color-relief", "-q", "-alpha", str(src), str(table), str(coloured)], step="web", sink=None)
        width, height = rasters.info(src, sink=None, step="web")["size"]
        merc = work / "m.tif"
        run(
            [
                *("gdalwarp", "-q", "-overwrite", "-t_srs", "EPSG:3857", "-r", "bilinear", "-dstalpha"),
                *web_size(width, height),
                str(coloured),
                str(merc),
            ],
            step="web",
            sink=None,
        )
        png_tmp = work / "view.png"
        run(["gdal_translate", "-q", "-of", "PNG", str(merc), str(png_tmp)], step="web", sink=None)
        info = run_json(["gdalinfo", "-json", str(merc)], step="web", sink=None)
        corners = info["wgs84Extent"]["coordinates"][0]  # ring: TL, BL, BR, TR, TL
        tl, bl, br, tr = corners[0], corners[1], corners[2], corners[3]
        meta = {
            "kind": kind,
            "png": png.name,
            "coordinates": [tl, tr, br, bl],
            "range": value_range,  # the values at the ramp's ends (None for hillshade)
            "ramp": ramp_name,
        }
        meta_tmp = work / "view.json"
        meta_tmp.write_text(json.dumps(meta))
        _publish(png_tmp, png)
        _publish(meta_tmp, meta_path)  # last: its presence (with the PNG's) is what marks the view cached
        return meta
    finally:
        shutil.rmtree(work, ignore_errors=True)


def vector_wgs84(job: Job, kind: str) -> Path:
    """A product's GeoJSON reprojected to WGS 84 (RFC 7946) for the web map."""
    if kind not in VECTOR_KINDS:
        raise SurveyError(f"{kind!r} has no map view (one of {', '.join(VECTOR_KINDS)})")
    out, src = _cache(job, kind, ".4326.geojson")
    if out.is_file():
        return out
    with _one_build(out):
        return out if out.is_file() else _build_vector(src, out)


def _build_vector(src: Path, out: Path) -> Path:
    # ogr2ogr writes a temp sibling unique to this call; only a finished file becomes the cached view
    tmp = out.with_name(f".{out.stem}.{uuid.uuid4().hex}.geojson")
    try:
        run(
            ["ogr2ogr", "-f", "GeoJSON", "-t_srs", "EPSG:4326", "-lco", "RFC7946=YES", str(tmp), str(src)],
            step="web",
            sink=None,
        )
        _publish(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out
