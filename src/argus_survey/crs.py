"""CRS records and coordinate-operation selection.

Operation selection is deliberately explicit. PROJ, left to itself, falls back
to a *ballpark* transformation when a datum grid is missing — for heights that
means "ellipsoidal height reported as AHD", tens of metres wrong with no error.
So :func:`select_operation` asks ``projinfo`` for the non-ballpark candidates,
takes the first whose grids are all on disk (or the one the user named), and
returns its PROJ pipeline string. PDAL then runs exactly that string via
``filters.projpipeline``: if a grid disappears, the job fails instead of
degrading, and the sidecar records the operation that was actually applied.

The on-disk grid check is ours on purpose: ``projinfo --grid-check discard_missing`` was
tried and does not reliably drop such candidates. A ``@grid`` (optional) marker is treated
as required. Some pairs have several valid operations: for GDA94 → GDA2020 PROJ ranks the
7-parameter Helmert first, while legacy WA cadastral/control-derived data often warrants the
ICSM conformal + distortion grid. All candidates are recorded and the user can pin one
(``--operation "GDA94 to GDA2020 (2)"``).
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from argus_survey.models import (
    Bounds3D,
    CrsRecord,
    CrsRef,
    HeightReference,
    OperationCandidate,
    SurveyError,
    TransformOp,
)
from argus_survey.tools import CommandSink, find_grid, run, run_json

# Linear units we accept as "metres internally" (CLAUDE.md: never guess units).
METRE_TOLERANCE = 1e-12

_OP_HEADER = re.compile(r"^Operation No\. \d+:\s*$")
_SUMMARY = re.compile(r"^(?P<id>[^,]+), (?P<name>.+?), (?P<acc>\d+(?:\.\d+)? m|unknown accuracy), (?P<area>.*)$")
_GRIDS = re.compile(r"\+grids=(\S+)")


# The only spellings of a CRS we pass on (see check_definition): an authority code, optionally compound
# ("EPSG:7850+5711", "EPSG:7850+EPSG:5711"); an OGC URN; WKT; PROJJSON; a PROJ string.
_AUTH_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]*:[A-Za-z0-9_.-]+(\+([A-Za-z][A-Za-z0-9_]*:)?[A-Za-z0-9_.-]+)?")
_URN = re.compile(r"urn:(x-)?ogc:def:[A-Za-z]+[:,][A-Za-z0-9:,._-]+", re.IGNORECASE)
_WKT = re.compile(
    r"(PROJCRS|PROJECTEDCRS|PROJCS|GEOGCRS|GEOGRAPHICCRS|GEOGCS|GEODCRS|GEODETICCRS|GEOCCS|COMPOUNDCRS|COMPD_CS"
    r"|VERTCRS|VERTICALCRS|VERT_CS|BOUNDCRS|ENGCRS|ENGINEERINGCRS|LOCAL_CS|DERIVEDPROJCRS|COORDINATEMETADATA)\s*\[",
    re.IGNORECASE,
)
_INIT_VALUE = re.compile(r"[A-Za-z][A-Za-z0-9_]*:[A-Za-z0-9_.-]+")
# PROJ opens a file (or, with networking on, a URL) for each of these. It drops the '+' (and ';'), and reads
# "key = a , b" as "key=a,b", so the scan ignores both; it runs over every spelling, as WKT can carry a PROJ string.
_FILE_PARAM = re.compile(
    r"(?<![A-Za-z0-9_])(nadgrids|geoidgrids|xy_grids|z_grids|grids|file|model|init)\s*=\s*"
    r"([^\s\"']*(?:\s*,\s*[^\s\"',]*)*)",
    re.IGNORECASE,
)
# WKT1's EXTENSION["PROJ4_GRIDS", "a,b"] names grids too, without a key=value.
_WKT_GRIDS = re.compile(r"PROJ4_GRIDS\"\s*,\s*\"([^\"]*)\"", re.IGNORECASE)
# WKT2 names a transformation's grid in PARAMETERFILE["<name>","<file>"] (a BOUNDCRS's abridged transformation,
# say); PROJ opens it as a path. GRIDFILE is checked the same way. PROJ's WKT reader also takes curly quotes.
_WKT_PARAMETERFILE = re.compile(r"(?:PARAMETERFILE|GRIDFILE)\s*\[([^\]]*)\]", re.IGNORECASE)
_WKT_QUOTED = re.compile(r"[\"“”]((?:\"\"|[^\"“”])*)[\"“”]")
# A grid is a bare name PROJ resolves in its own data directory: no path, no URL ('@' marks it optional).
_GRID_NAME = re.compile(r"@?[A-Za-z0-9_][A-Za-z0-9_.-]*")


def _grids_ok(value: str) -> bool:
    return all(_GRID_NAME.fullmatch(v.strip()) is not None and ".." not in v for v in value.split(","))


def _file_params_ok(text: str) -> bool:
    for key, value in _FILE_PARAM.findall(text):
        names = [v.strip() for v in value.split(",")]
        if key.lower() == "init":
            if not all(_INIT_VALUE.fullmatch(v) for v in names):
                return False
        elif not _grids_ok(value):
            return False
    if not all(_grids_ok(value) for value in _WKT_GRIDS.findall(text)):
        return False
    for body in _WKT_PARAMETERFILE.findall(text):
        quoted = _WKT_QUOTED.findall(body)
        if len(quoted) < 2 or not _grids_ok(quoted[1]):
            return False
    return True


def _projjson_files_ok(node: Any) -> bool:
    """PROJJSON names a grid as a parameter with a string value; JSON escapes (``\\/``) hide it from a text scan."""
    if isinstance(node, dict):
        params = node.get("parameters")
        if isinstance(params, list):
            for p in params:
                if isinstance(p, dict) and isinstance(p.get("value"), str) and not _grids_ok(p["value"]):
                    return False
        return all(_projjson_files_ok(v) for v in node.values())
    if isinstance(node, list):
        return all(_projjson_files_ok(v) for v in node)
    if isinstance(node, str):
        return _file_params_ok(node)
    return True


def check_definition(definition: str) -> str:
    """Refuse anything that is not spelled like a CRS, so a tool can't read it as an option, a file or a URL.

    Definitions reach ``projinfo``/``gdaltransform`` argv from users (CLI and API). A leading ``-``
    would be parsed as an option (``--searchpaths``, ``-s``); ``projinfo`` reads ``@path`` as "load
    the definition from this file"; and GDAL (``OSRSetFromUserInput``) opens anything it doesn't
    recognise as a file and fetches ``http(s)://`` URLs — a local file read or an outbound request.
    So this is an allowlist: an authority code, an OGC URN, WKT, PROJJSON or a PROJ string, and
    nothing else. ``+init=`` may only name ``authority:code`` (PROJ reads ``+init=path:key`` as a file), and
    ``nadgrids``/``geoidgrids``/``grids``/``xy_grids``/``z_grids``/``file``/``model`` (and WKT's ``PROJ4_GRIDS``
    and ``PARAMETERFILE``, and a PROJJSON parameter's string value) only bare grid names (PROJ opens a path or
    fetches a URL).

    Returns the definition as checked (stripped); callers pass that, not their own copy, to the tool.
    """
    text = definition.strip()
    ok = (
        _AUTH_CODE.fullmatch(text) is not None
        or _URN.fullmatch(text) is not None
        or _WKT.match(text) is not None
        or text.startswith("{")
        or text.startswith(("+proj=", "+init="))
    )
    if not _file_params_ok(text):
        ok = False
    if ok and text.startswith("{"):
        # Fail closed: PROJ's JSON parser accepts text Python's refuses (an integer over 4300 digits, say), and a
        # JSON escape (\u002f) hides a path from the text scan, so what we can't walk we don't pass on. Deep
        # nesting raises RecursionError, in json.loads or the walk; that is a refusal too, not a 500.
        try:
            ok = _projjson_files_ok(json.loads(text))
        except (ValueError, RecursionError):
            ok = False
    if not ok:
        raise SurveyError(
            f"{definition!r} is not a CRS definition; give an EPSG code (EPSG:7850+5711), WKT, PROJJSON or a PROJ string"
        )
    return text


class ParsedOperation(OperationCandidate):
    proj: str


def parse_projinfo_operations(text: str) -> list[ParsedOperation]:
    """Parse ``projinfo -s A -t B -o PROJ`` output into its candidate operations, in PROJ's order."""
    blocks: list[list[str]] = []
    for line in text.splitlines():
        if _OP_HEADER.match(line):
            blocks.append([])
        elif blocks:
            blocks[-1].append(line)
    if not blocks and "+proj=" in text:  # a single operation printed without headers
        blocks = [text.splitlines()]

    ops: list[ParsedOperation] = []
    for block in blocks:
        summary = next((ln.strip() for ln in block if _SUMMARY.match(ln.strip())), None)
        try:
            start = next(i for i, ln in enumerate(block) if ln.strip() == "PROJ string:") + 1
        except StopIteration:
            continue
        proj_lines: list[str] = []
        for ln in block[start:]:
            if not ln.strip() or ln.startswith("---"):
                break
            proj_lines.append(ln.strip())
        proj = " ".join(proj_lines)
        name, accuracy = "unnamed operation", None
        if summary:
            m = _SUMMARY.match(summary)
            assert m is not None
            name = m.group("name")
            acc = m.group("acc")
            accuracy = None if acc == "unknown accuracy" else float(acc.removesuffix(" m"))
        grids: list[str] = []
        for value in _GRIDS.findall(proj):
            # A leading '@' marks a grid PROJ may skip when absent. We never allow that: it is a silent datum.
            grids.extend(g.lstrip("@") for g in value.split(",") if g)
        ops.append(ParsedOperation(name=name, accuracy_m=accuracy, grids=grids, proj=proj))
    return ops


def select_operation(
    source: str,
    target: str,
    *,
    bbox_lonlat: tuple[float, float, float, float] | None = None,
    prefer: str | None = None,
    sink: CommandSink | None = None,
    step: str = "crs",
) -> TransformOp:
    """Pick the coordinate operation from *source* to *target* (any PROJ CRS definition).

    *bbox_lonlat* (west, south, east, north) restricts candidates to those valid over the whole of the
    data (``--spatial-test contains``): an operation whose area of use only overlaps the extent would
    rank by its accuracy and then fail, or be wrong, for the points outside it. Without one (doctor),
    any operation that applies somewhere in the CRSs' areas of use is a candidate.
    *prefer* is a case-insensitive substring of an operation name (e.g. ``"GDA94 to GDA2020 (2)"``)
    to pin a specific candidate; otherwise PROJ's ranking is used, skipping candidates whose grids
    are absent. Ballpark operations are never candidates.
    """
    source = check_definition(source)
    target = check_definition(target)
    argv = ["projinfo", "-s", source, "-t", target, "--hide-ballpark", "-o", "PROJ"]
    if bbox_lonlat is not None:
        argv += ["--spatial-test", "contains", "--bbox", ",".join(f"{v:.6f}" for v in bbox_lonlat)]
    else:
        # No extent to test: projinfo's default is `contains` against the CRSs' own areas of use, which drops
        # every operation narrower than its CRS (NAD83(2011) → NAVD88 covers CONUS, not all of NAD83(2011)).
        argv += ["--spatial-test", "intersects"]
    parsed = parse_projinfo_operations(run(argv, step=step, sink=sink).stdout)
    if not parsed:
        raise SurveyError(
            f"PROJ has no non-ballpark operation from {source} to {target}"
            + (" over the data's extent" if bbox_lonlat else "")
            + "; refusing rather than guessing (a ballpark transform ignores datum and geoid differences)"
        )

    candidates = [
        OperationCandidate(
            name=p.name,
            accuracy_m=p.accuracy_m,
            grids=p.grids,
            missing_grids=[g for g in p.grids if find_grid(g) is None],
        )
        for p in parsed
    ]
    usable = [i for i, c in enumerate(candidates) if not c.missing_grids]
    if prefer is not None:
        key = prefer.strip().lower()
        matches = [i for i, c in enumerate(candidates) if key in c.name.lower()]
        # an operation named in full is the user's pin: never swap it for another match when its grids are absent
        exact = [i for i in matches if candidates[i].name.lower() == key]
        if exact:
            matches = exact
        if not matches:
            names = "; ".join(c.name for c in candidates)
            raise SurveyError(f"no operation from {source} to {target} matches {prefer!r} (candidates: {names})")
        # a substring can match several operations ("GDA94 to GDA2020" matches (1), (2), (3)): take the first
        # whose grids are on disk, and refuse only when none of the matches is usable
        usable_matches = [i for i in matches if not candidates[i].missing_grids]
        if not usable_matches:
            first = candidates[matches[0]]
            raise SurveyError(
                f"operation {first.name!r} needs grid(s) not on disk: "
                f"{', '.join(first.missing_grids)} — run `argus-survey doctor`"
            )
        chosen = usable_matches[0]
    elif usable:
        chosen = usable[0]
    else:
        missing = sorted({g for c in candidates for g in c.missing_grids})
        raise SurveyError(
            f"every operation from {source} to {target} needs a datum grid that is not installed "
            f"({', '.join(missing)}); refusing rather than falling back to a ballpark transform — "
            "run `argus-survey doctor`"
        )

    op = parsed[chosen]
    return TransformOp(
        source=source,
        target=target,
        name=op.name,
        accuracy_m=op.accuracy_m,
        proj=op.proj,
        grids=op.grids,
        chosen_by="user" if prefer is not None else "proj-default",
        candidates=candidates,
    )


# ── CRS records ───────────────────────────────────────────────────────────────


def _unit(axis: dict[str, Any]) -> tuple[str, float | None]:
    """(name, metres per unit). Only a length has a factor in metres: an angle or scale unit gets ``None``.

    PROJJSON's ``conversion_factor`` is to the unit's SI base, radians for an angle, so taking it as is
    would make a radian or "unity" axis (factor 1) pass :func:`require_metric` as metres. The bare-string
    shorthands are "metre", "degree" and "unity"; only the first is a length.
    """
    unit = axis.get("unit", "metre")
    if isinstance(unit, str):
        return unit, 1.0 if unit == "metre" else None
    name = str(unit.get("name", "unknown"))
    factor = unit.get("conversion_factor")
    if unit.get("type") != "LinearUnit" or factor is None:
        return name, None
    return name, float(factor)


def _epsg(obj: dict[str, Any]) -> int | None:
    ident = obj.get("id")
    if isinstance(ident, dict) and ident.get("authority") == "EPSG":
        try:
            return int(ident["code"])
        except (KeyError, TypeError, ValueError):
            return None
    return None


def _ref(obj: dict[str, Any]) -> CrsRef:
    axes = obj.get("coordinate_system", {}).get("axis", [])
    # Horizontal unit from the first axis; for a vertical CRS that is its only axis.
    name, factor = _unit(axes[0]) if axes else ("unknown", None)
    if obj.get("type") == "GeographicCRS":
        name, factor = "degree", None
    return CrsRef(
        name=str(obj.get("name", "unnamed")),
        epsg=_epsg(obj),
        kind=str(obj.get("type", "unknown")),
        units=name,
        unit_factor=factor,
        north_first=bool(axes) and axes[0].get("direction") == "north",
    )


def _ellipsoidal_axis(obj: dict[str, Any]) -> tuple[str, float | None] | None:
    for axis in obj.get("coordinate_system", {}).get("axis", []):
        if axis.get("direction") == "up":
            return _unit(axis)
    return None


def record_from_projjson(pj: dict[str, Any], *, definition: str | None = None, source: str = "file") -> CrsRecord:
    """Build a :class:`CrsRecord` from PROJJSON (as ``pdal info`` and ``projinfo -o PROJJSON`` print it)."""
    wrapper: dict[str, Any] | None = None
    epoch: float | None = None
    if pj.get("type") == "CoordinateMetadata":  # a CRS at a coordinate epoch (``EPSG:7912@2020.5``)
        wrapper = pj
        raw = pj.get("coordinateEpoch")
        if isinstance(raw, int | float) and not isinstance(raw, bool):
            epoch = float(raw)
        pj = pj["crs"]
    if pj.get("type") == "BoundCRS":  # WKT1 TOWGS84 wrapper — the CRS itself is the source
        pj = pj["source_crs"]
    kind = pj.get("type")
    vertical: CrsRef | None = None
    height: HeightReference = "none"
    if kind == "CompoundCRS":
        comps = [c["source_crs"] if c.get("type") == "BoundCRS" else c for c in pj.get("components", [])]
        horiz_obj = next((c for c in comps if c.get("type") != "VerticalCRS"), None)
        vert_obj = next((c for c in comps if c.get("type") == "VerticalCRS"), None)
        if horiz_obj is None:
            raise SurveyError(f"compound CRS {pj.get('name')!r} has no horizontal component")
        horizontal = _ref(horiz_obj)
        if vert_obj is not None:
            vertical = _ref(vert_obj)
            height = "gravity"
    elif kind in {"ProjectedCRS", "GeographicCRS"}:
        horizontal = _ref(pj)
        up = _ellipsoidal_axis(pj)
        if up is not None:
            vertical = CrsRef(name="ellipsoidal height", kind="EllipsoidalHeight", units=up[0], unit_factor=up[1])
            height = "ellipsoidal"
    elif kind == "VerticalCRS":
        raise SurveyError(f"{pj.get('name')!r} is a vertical CRS only; a point cloud needs a horizontal CRS too")
    else:
        raise SurveyError(f"unsupported CRS type {kind!r} ({pj.get('name')!r}); use a projected or geographic CRS")

    if definition is None:
        top = _epsg(pj)
        v_code = vertical.epsg if vertical else None
        if top is not None:
            definition = f"EPSG:{top}"
        elif kind == "CompoundCRS" and horizontal.epsg is not None and v_code is not None:
            definition = f"EPSG:{horizontal.epsg}+{v_code}"
        else:  # PROJ and PDAL both accept PROJJSON as a CRS definition
            definition = json.dumps(wrapper if wrapper is not None else pj, separators=(",", ":"))
        if epoch is not None and definition.startswith("EPSG:"):
            # keep the epoch in what PROJ is given, not only in the record; repr, not :g, which keeps 6 digits
            definition = f"{definition}@{epoch!r}"
    return CrsRecord(
        definition=definition,
        name=str(pj.get("name", horizontal.name)),
        horizontal=horizontal,
        vertical=vertical,
        height_reference=height,
        epoch=epoch,
        source=source,  # type: ignore[arg-type]
    )


def record_from_pdal_srs(srs: dict[str, Any]) -> CrsRecord | None:
    """The CRS record of a cloud from ``pdal info``'s ``srs`` block, or ``None`` when the file has none."""
    pj = srs.get("json") or {}
    if not pj:
        return None
    return record_from_projjson(pj)


def describe(definition: str, *, sink: CommandSink | None = None, step: str = "crs", source: str = "user") -> CrsRecord:
    """Resolve any PROJ CRS definition (``EPSG:7850+5711``, WKT, PROJJSON) to a record."""
    definition = check_definition(definition)
    try:
        pj = run_json(["projinfo", "-o", "PROJJSON", "-q", definition], step=step, sink=sink)
    except SurveyError as exc:
        raise SurveyError(f"PROJ does not recognise the CRS {definition!r}") from exc
    return record_from_projjson(
        pj, definition=definition if definition.upper().startswith("EPSG:") else None, source=source
    )


def promote_3d(definition: str, *, sink: CommandSink | None = None, step: str = "crs") -> str:
    """A 2D CRS promoted to 3D (ellipsoidal height on its own datum), as single-line WKT2."""
    definition = check_definition(definition)
    out = run(["projinfo", "--3d", "-o", "WKT2_2019", "--single-line", "-q", definition], step=step, sink=sink)
    return out.stdout.strip()


def require_metric(record: CrsRecord, what: str) -> None:
    """Refuse non-metre linear units: metres internally, conversions explicit (CLAUDE.md)."""
    for ref, label in ((record.horizontal, "horizontal"), (record.vertical, "vertical")):
        if ref is None or ref.kind == "GeographicCRS":
            continue
        factor = ref.unit_factor
        if not (ref.units == "metre" or (factor is not None and abs(factor - 1.0) < METRE_TOLERANCE)):
            size = "not a length" if factor is None else f"{factor} m"
            raise SurveyError(
                f"{what} has {label} units of {ref.units!r} ({size}); argus-survey works in metres. "
                "Pass --t-srs with a metric CRS (e.g. EPSG:7850+5711) and the conversion is applied and recorded"
            )


# Projections whose "metres" are not ground metres away from the equator (scale = 1/cos φ).
MERCATOR_EPSG = {3857, 3395, 900913, 3785, 102100}


def require_survey_projection(record: CrsRecord, what: str) -> None:
    """Refuse a geographic, geocentric or (Web) Mercator working CRS: distances, areas and volumes would be wrong.

    At 32° S a Web Mercator metre is 1.18 ground metres, so areas come out ~40 % large. Transverse
    and oblique Mercator (Hotine: Michigan, Swiss LV95, RSO) are conformal survey projections and pass.
    """
    h = record.horizontal
    if h.kind == "GeographicCRS":
        raise SurveyError(f"{what} is geographic (degrees); pass --t-srs with a projected CRS (e.g. EPSG:7850+5711)")
    if h.kind in {"GeodeticCRS", "GeocentricCRS"}:
        raise SurveyError(
            f"{what} is geocentric (earth-centred X/Y/Z), not a map plane; pass --t-srs with a projected CRS "
            "(e.g. EPSG:7850+5711)"
        )
    name = h.name.lower()
    if h.epsg in MERCATOR_EPSG or "mercator" in name and "transverse" not in name and "oblique" not in name:
        raise SurveyError(
            f"{what} is {h.name}: Mercator 'metres' are not ground metres (×1/cos latitude), so areas and volumes "
            "would be badly wrong. Pass --t-srs with a survey projection (MGA2020 zone, PCG2020, UTM, …)"
        )


def same_crs(a: CrsRecord, b: CrsRecord) -> bool:
    if a.definition == b.definition:
        return True
    va = a.vertical.epsg if a.vertical else None
    vb = b.vertical.epsg if b.vertical else None
    return (
        a.horizontal.epsg is not None
        and a.horizontal.epsg == b.horizontal.epsg
        and a.height_reference == b.height_reference
        and va == vb
        # no factor (degrees): not known to be the same, so the transformation is run and recorded
        and a.horizontal.unit_factor is not None
        and a.horizontal.unit_factor == b.horizontal.unit_factor
    )


def pdal_coord_op(op: TransformOp, source: CrsRecord, target: CrsRecord) -> str:
    """The PROJ string for ``filters.projpipeline``.

    PROJ operations follow each CRS's authority axis order (latitude first for
    EPSG:7843, northing first for some grids), but PDAL always holds X = easting/
    longitude. So an ``axisswap`` is spliced in before the first step when the
    source is north-first, and appended when the target is. Global pipeline
    parameters stay ahead of the first ``+step``.
    """
    tokens = op.proj.split()
    if not tokens or tokens[0] != "+proj=pipeline":
        tokens = ["+proj=pipeline", "+step", *tokens]
    swap = ["+step", "+proj=axisswap", "+order=2,1"]
    if source.horizontal.north_first:
        first = tokens.index("+step") if "+step" in tokens else len(tokens)
        tokens = tokens[:first] + swap + tokens[first:]
    if target.horizontal.north_first:
        tokens = tokens + swap
    return " ".join(tokens)


def lonlat_bbox(
    definition: str, bounds: Bounds3D, *, sink: CommandSink | None = None, step: str = "crs"
) -> tuple[float, float, float, float]:
    """(west, south, east, north) in degrees for *bounds* given in *definition*, from its corners and edge midpoints.

    An extent across the antimeridian comes back with west > east (the GeoJSON/STAC convention, and what
    ``projinfo --bbox`` expects), not as a near-global box.
    """
    definition = check_definition(definition)
    xs = (bounds.minx, (bounds.minx + bounds.maxx) / 2, bounds.maxx)
    ys = (bounds.miny, (bounds.miny + bounds.maxy) / 2, bounds.maxy)
    pts = "\n".join(f"{x!r} {y!r}" for x in xs for y in ys) + "\n"
    # gdaltransform uses GIS axis order (x=lon) on both sides regardless of the CRS's authority order.
    out = run(
        ["gdaltransform", "-s_srs", definition, "-t_srs", "EPSG:4326", "-output_xy"], step=step, sink=sink, stdin=pts
    ).stdout
    lons, lats = [], []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                lon, lat = float(parts[0]), float(parts[1])
            except ValueError:  # a point outside the CRS's domain: gdaltransform prints words, not numbers
                continue
            if math.isfinite(lon) and math.isfinite(lat):
                lons.append(lon)
                lats.append(lat)
    if not lons:
        raise SurveyError(f"could not place the data's extent on the globe from {definition!r}")
    west, east = lon_extent(lons)
    return west, min(lats), east, max(lats)


def lon_extent(lons: list[float]) -> tuple[float, float]:
    """(west, east) of sample longitudes; west > east when they straddle ±180° rather than span the globe."""
    west, east = min(lons), max(lons)
    if east - west <= 180:
        return west, east
    shifted = [lon + 360 if lon < 0 else lon for lon in lons]  # 179.9 and -179.9 become 179.9 and 180.1
    w, e = min(shifted), max(shifted)
    if e - w > 180:  # genuinely wider than a hemisphere either way: keep the plain extent
        return west, east
    return (w - 360 if w > 180 else w), (e - 360 if e > 180 else e)
