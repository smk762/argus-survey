"""The one subprocess runner, and what it finds out about the toolchain (:mod:`argus_survey.doctor` judges it).

Every PDAL, GDAL and PROJ call in the package goes through :func:`run`. It logs
(structlog), times, captures stderr, hands a :class:`CommandRecord` to the
caller's sink (the job sidecar, in run order) and raises :class:`ToolError` with
the argv and the stderr tail on a non-zero exit. Failed commands are recorded
too: the sidecar shows what was attempted, not only what worked.

The tools are system binaries (conda-forge in the image, see ``env/geo.yml``),
never Python bindings. ``PROJ_NETWORK=OFF`` is forced on every child process,
so PROJ can never fetch a grid mid-job; grids are provisioned up front and
:mod:`argus_survey.crs` refuses an operation whose grid is absent.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import structlog
from argus_cortex import utc_now
from argus_cortex.fs import PathRefused, safe_name

from argus_survey.models import CommandRecord, SurveyError, ToolVersions

log = structlog.get_logger(__name__)

CommandSink = Callable[[CommandRecord], None]

STDERR_TAIL = 4000

# Executables the package calls. `gdal` is the unified GDAL CLI (>= 3.11): calc,
# zonal-stats, pixel-info and fill-nodata come from it, so no Python bindings are needed.
REQUIRED_EXECUTABLES: tuple[str, ...] = (
    "pdal",
    "gdal",
    "gdalinfo",
    "gdal_translate",
    "gdalwarp",
    "gdaldem",
    "gdal_contour",
    "gdaltransform",
    "ogr2ogr",
    "projinfo",
    "cs2cs",
)

REQUIRED_PDAL_DRIVERS: tuple[str, ...] = (
    "readers.las",
    "readers.copc",
    "readers.text",
    "writers.las",
    "writers.copc",
    "writers.gdal",
    "filters.projpipeline",
    "filters.reprojection",
    "filters.crop",
    "filters.range",
    "filters.expression",
    "filters.assign",
    "filters.outlier",
    "filters.smrf",
    "filters.csf",
    "filters.hag_nn",
    "filters.hexbin",
    "filters.stats",
    "filters.splitter",
    "filters.merge",
)

REQUIRED_GDAL_DRIVERS: tuple[str, ...] = ("GTiff", "COG", "PNG", "GPKG", "GeoJSON", "CSV")

# `gdal raster <alg>` subcommands the package relies on.
REQUIRED_GDAL_ALGORITHMS: tuple[str, ...] = ("calc", "zonal-stats", "pixel-info", "fill-nodata", "polygonize", "edit")

# Datum grids the image provisions (env/proj-grids.sha256). Required ones gate `doctor --strict`.
GRID_MANIFEST = "argus-survey-grids.sha256"
REQUIRED_GRIDS: tuple[str, ...] = (
    "au_ga_AUSGeoid2020_20180201.tif",  # GDA2020 ellipsoidal <-> AHD
    "au_ga_AUSGeoid09_V1.01.tif",  # GDA94 ellipsoidal <-> AHD (legacy WA data)
    "au_icsm_GDA94_GDA2020_conformal_and_distortion.tif",  # GDA94 -> GDA2020 (ICSM grid)
)
OPTIONAL_GRIDS: tuple[str, ...] = (
    "au_ga_AGQG_20201120.tif",  # GDA2020 <-> AVWS
    "us_noaa_g2018u0.tif",  # NAD83(2011) <-> NAVD88 (GEOID18)
)


# Exit statuses recorded for commands that never produced a real one (or whose zero exit was refused), so the
# sidecar's command log shows them as failures. Shell conventions: 124 = timed out (GNU timeout), 127 = not found.
RC_TIMEOUT = 124
RC_REFUSED = 125  # exited 0, but stderr carried a *fatal_stderr* pattern
RC_NOT_RUN = 126  # found but could not be started (not executable, no working directory, …)
RC_MISSING = 127


class ToolError(SurveyError):
    """An external tool exited non-zero."""

    def __init__(self, argv: Sequence[str], returncode: int, stderr: str) -> None:
        self.argv = list(argv)
        self.returncode = returncode
        self.stderr_tail = stderr[-STDERR_TAIL:].strip()
        tail = self.stderr_tail.splitlines()[-1] if self.stderr_tail else "(no stderr)"
        super().__init__(f"{self.argv[0]} exited {returncode}: {tail}")


class ToolMissing(SurveyError):
    """An external tool is not on PATH."""


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["PROJ_NETWORK"] = "OFF"
    if extra:
        env.update(extra)
    return env


def run(
    argv: Sequence[str],
    *,
    step: str,
    sink: CommandSink | None = None,
    stdin: str | None = None,
    pipeline: list[dict[str, Any]] | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
    cwd: Path | None = None,
    fatal_stderr: Sequence[str] = (),
) -> subprocess.CompletedProcess[str]:
    """Run one external command. Records it to *sink* (even when it fails), raises on non-zero exit.

    *fatal_stderr*: substrings that make a zero exit a failure. PDAL, for one, logs per-point
    reprojection errors and still exits 0 — a silent datum failure we refuse to accept. Such a
    refusal is recorded with ``returncode`` :data:`RC_REFUSED`; a timeout with :data:`RC_TIMEOUT`,
    a missing executable with :data:`RC_MISSING` and any other failure to start with :data:`RC_NOT_RUN`.
    """
    argv = [str(a) for a in argv]
    started_at = utc_now()
    t0 = time.perf_counter()

    def record(returncode: int) -> CommandRecord:
        seconds = round(time.perf_counter() - t0, 3)
        rec = CommandRecord(
            step=step,
            tool=Path(argv[0]).name,
            argv=argv,
            pipeline=pipeline,
            started_at=started_at,
            seconds=seconds,
            returncode=returncode,
        )
        if sink is not None:
            sink(rec)
        log.info("tool.run", step=step, tool=rec.tool, seconds=seconds, returncode=returncode)
        return rec

    child = child_env(env)  # outside the try: its errors are ours, not a command that couldn't start
    try:
        # errors="replace": a tool that ran and printed bytes that aren't UTF-8 (a latin-1 path in metadata)
        # still ran; strict decoding would raise UnicodeDecodeError, a ValueError, and misrecord it as RC_NOT_RUN
        proc = subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            errors="replace",
            env=child,
            timeout=timeout,
            cwd=cwd,
            check=False,
        )
    except OSError as exc:
        # FileNotFoundError is also what a missing *cwd* raises: don't send the operator to the toolchain for that
        if isinstance(exc, FileNotFoundError) and (cwd is None or Path(cwd).is_dir()):
            record(RC_MISSING)
            raise ToolMissing(f"{argv[0]} is not on PATH — run `argus-survey doctor`") from exc
        record(RC_NOT_RUN)
        if cwd is not None and not Path(cwd).is_dir():
            reason = f"the working directory {cwd} does not exist or is not a directory"
        else:
            reason = f"could not be started: {exc.strerror or exc}"
        log.warning("tool.not_run", step=step, argv=argv, reason=reason)
        raise ToolError(argv, RC_NOT_RUN, reason) from exc
    except ValueError as exc:  # an argument the OS can't take (an embedded NUL): still a command on the record
        record(RC_NOT_RUN)
        reason = f"could not be started: {exc}"
        log.warning("tool.not_run", step=step, argv=argv, reason=reason)
        raise ToolError(argv, RC_NOT_RUN, reason) from exc
    except subprocess.TimeoutExpired as exc:
        record(RC_TIMEOUT)
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        log.warning("tool.timeout", step=step, argv=argv, timeout=timeout, stderr=stderr[-STDERR_TAIL:])
        raise ToolError(argv, RC_TIMEOUT, f"{stderr}\ntimed out after {timeout}s") from exc
    hits = [pat for pat in fatal_stderr if pat in proc.stderr] if proc.returncode == 0 else []
    record(RC_REFUSED if hits else proc.returncode)
    if proc.returncode != 0:
        log.warning("tool.failed", step=step, argv=argv, stderr=proc.stderr[-STDERR_TAIL:])
        raise ToolError(argv, proc.returncode, proc.stderr)
    if hits:
        log.warning("tool.fatal_stderr", step=step, argv=argv, patterns=hits)
        raise ToolError(argv, RC_REFUSED, f"{proc.stderr}\nrefused: stderr reported {hits[0]!r}")
    return proc


def run_json(argv: Sequence[str], *, step: str, sink: CommandSink | None = None, **kw: Any) -> Any:
    """Run a command whose stdout is JSON and parse it."""
    proc = run(argv, step=step, sink=sink, **kw)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ToolError(argv, 0, f"output was not JSON: {proc.stdout[:200]!r}") from exc


def pdal_pipeline(
    stages: list[dict[str, Any]],
    *,
    step: str,
    sink: CommandSink | None = None,
    timeout: float | None = None,
    stream: bool = False,
    fatal_stderr: Sequence[str] = (),
) -> dict[str, Any]:
    """Run a PDAL pipeline (JSON on stdin) and return its output metadata.

    *stream*: run in PDAL's streaming mode (bounded memory; every stage must be streamable).
    """
    with tempfile.TemporaryDirectory(prefix="argus-survey-") as tmp:
        meta = Path(tmp) / "metadata.json"
        argv = ["pdal", "pipeline", "--stdin", "--metadata", str(meta)]
        if stream:
            argv.append("--stream")
        run(
            argv,
            step=step,
            sink=sink,
            stdin=json.dumps({"pipeline": stages}),
            pipeline=stages,
            timeout=timeout,
            fatal_stderr=fatal_stderr,
        )
        if not meta.is_file():
            return {}
        return json.loads(meta.read_text(encoding="utf-8"))


# ── Versions ──────────────────────────────────────────────────────────────────

_PDAL_RE = re.compile(r"pdal (\S+)")
_GDAL_RE = re.compile(r"GDAL (\d[^\s,]*)")
_PROJ_RE = re.compile(r"Rel\. (\d[^\s,]*)")


def parse_version(pattern: re.Pattern[str], text: str) -> str | None:
    m = pattern.search(text)
    return m.group(1) if m else None


def _version_output(argv: list[str], *, stdout_only: bool = False) -> str:
    if shutil.which(argv[0]) is None:
        return ""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, env=child_env(), timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout if stdout_only else proc.stdout + proc.stderr


@functools.cache
def versions() -> ToolVersions:
    """PDAL, GDAL and PROJ versions (cached per process; ``None`` for a tool that is absent)."""
    return ToolVersions(
        pdal=parse_version(_PDAL_RE, _version_output(["pdal", "--version"])),
        gdal=parse_version(_GDAL_RE, _version_output(["gdalinfo", "--version"])),
        # projinfo has no --version; with no arguments it prints "Rel. X.Y.Z, <date>" in its usage.
        proj=parse_version(_PROJ_RE, _version_output(["proj"])),
    )


def tools_available() -> bool:
    return all(shutil.which(t) for t in ("pdal", "gdal", "projinfo"))


# ── PROJ search paths and grids ──────────────────────────────────────────────


@functools.cache
def proj_search_paths() -> tuple[Path, ...]:
    out = _version_output(["projinfo", "--searchpaths"], stdout_only=True)
    return tuple(Path(line.strip()) for line in out.splitlines() if line.strip().startswith("/"))


def find_grid(name: str) -> Path | None:
    """The file PROJ would open for grid *name*, or ``None`` if it is in no search path.

    A grid is a bare file name (PROJ's database lists no other kind); anything else is in no search path, so a
    name with a separator or ``..`` can't make a file outside them count as an installed grid."""
    try:
        safe_name(name, label="grid name")
    except PathRefused:
        return None
    for root in proj_search_paths():
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


# `<hash>  <name>` (text mode) or `<hash> *<name>` (binary); a leading `\\` marks an escaped name (GNU coreutils).
_MANIFEST_LINE = re.compile(r"^(\\?)([0-9a-fA-F]{64}) [ *](.+)$")


def _unescape_manifest_name(name: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "r": "\r", "\\": "\\"}.get(m.group(1), m.group(0)), name)


def read_grid_manifest(path: Path) -> dict[str, str]:
    """``sha256sum``-format lines -> ``{filename: sha256}``. A line that is not that format is logged and skipped."""
    rows: dict[str, str] = {}
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        m = _MANIFEST_LINE.match(line)
        if m is None:
            log.warning("grid_manifest.bad_line", path=str(path), line=n)
            continue
        escaped, digest, name = m.groups()
        rows[_unescape_manifest_name(name) if escaped else name] = digest.lower()
    return rows


# ── what the installed tools offer ───────────────────────────────────────────


def pdal_drivers() -> set[str]:
    out = _version_output(["pdal", "--drivers", "--showjson"], stdout_only=True)
    try:
        return {d["name"] for d in json.loads(out)}
    except (json.JSONDecodeError, KeyError, TypeError):
        return set()


def gdal_drivers() -> set[str]:
    out = _version_output(["gdal", "--drivers"], stdout_only=True)
    try:
        return {d["short_name"] for d in json.loads(out)}
    except (json.JSONDecodeError, KeyError, TypeError):
        return set()


def gdal_algorithm_ok(name: str) -> bool:
    if shutil.which("gdal") is None:
        return False
    try:
        proc = subprocess.run(
            ["gdal", "raster", name, "--help"], capture_output=True, text=True, env=child_env(), timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0
