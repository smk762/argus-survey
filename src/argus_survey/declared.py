"""Every variable survey reads, declared once (cortex ADR-0010). ``.env.example`` is generated from :data:`SETTINGS`,
and CI fails when the two differ::

    python -m argus_cortex.settings --env-example argus_survey.declared:SETTINGS

Survey's own variables are ``ARGUS_SURVEY_<NAME>``; the ``SURVEY_*`` names they had before are still read, with a
deprecation warning. Each value comes from the process environment, else the Argus suite file. What compose reads,
not survey, keeps its name: ``UID``, ``GID``, ``SURVEY_IN_HOST``, ``SURVEY_JOBS_HOST``, ``SURVEY_BIND``,
``SURVEY_PORT``, ``SURVEY_IMAGE`` and ``SURVEY_VERSION``.
"""

from __future__ import annotations

from argus_cortex.settings import Setting, service_env

_COMPOSE = "Compose host"
_SERVER = "Server"
_SAFETY = "Safety posture"
_STORAGE = "Storage (container paths; the image sets their defaults, compose mounts onto them)"
_TUNING = "Tuning"


def _survey(name: str, help: str, *aliases: str, **kw) -> Setting:  # noqa: A002, ANN003 - Setting's own field names
    return Setting(service_env("survey", name), help, aliases=aliases, **kw)


# ── Compose host: read by compose.yaml, not by survey ────────────────
UID = Setting(
    "UID",
    "Docker: your uid (`id -u`), so job files on the mounts are yours, not root's. Read by compose.yaml, not by\n"
    "survey. Outside compose, do not source the whole file: UID is read-only in bash.",
    default="1000",
    section=_COMPOSE,
)
GID = Setting(
    "GID", "Docker: your gid (`id -g`). Read by compose.yaml, not by survey.", default="1000", section=_COMPOSE
)
IN_HOST = Setting(
    "SURVEY_IN_HOST",
    "Docker: the host directory compose mounts read-only at /data/in (point clouds, polygons, check points, design\n"
    "surfaces). Read by compose.yaml, not by survey.",
    default="./data/in",
    example="/srv/survey/incoming",
    section=_COMPOSE,
)
JOBS_HOST = Setting(
    "SURVEY_JOBS_HOST",
    "Docker: the host directory compose mounts at /data/jobs (job output). Read by compose.yaml, not by survey.",
    default="./data/jobs",
    example="/srv/survey/jobs",
    section=_COMPOSE,
)
BIND = Setting(
    "SURVEY_BIND",
    "Docker: the host address the API binds to (127.0.0.1 keeps it off the network). Read by compose.yaml, not by\n"
    "survey.",
    default="127.0.0.1",
    section=_COMPOSE,
)
IMAGE = Setting(
    "SURVEY_IMAGE",
    "Docker: the tag compose gives the image it builds from this checkout. Read by compose.yaml, not by survey.",
    default="argus-survey:local",
    section=_COMPOSE,
)
VERSION = Setting(
    "SURVEY_VERSION",
    "Docker: the version stamped into the image, read by the Dockerfile and compose.yaml, not by survey. Leave it\n"
    "unset for local builds; release images get the tag from CI.",
    section=_COMPOSE,
)

# ── Server ───────────────────────────────────────────────────────────
PORT = Setting(
    "SURVEY_PORT",
    "Docker: the host port, read by compose.yaml, not by survey (suite: lens 8100, curator 8101, quarry 8102,\n"
    "forge 8103, proof 8104, atlas 8105, safelight/darkroom 8106).",
    default="8107",
    section=_SERVER,
)
CORS_ORIGINS = _survey(
    "CORS_ORIGINS",
    "Browser origins allowed by `argus-survey serve --cors` (comma-separated). Unset: http://localhost:3000.",
    "SURVEY_CORS_ORIGINS",
    example="http://localhost:3000",
    section=_SERVER,
)
TRUSTED_HOSTS = _survey(
    "TRUSTED_HOSTS",
    "Host names (no port) this server is reached by, comma-separated. A request under any other name is a 403, reads\n"
    "included (DNS-rebinding guard). An IP, localhost, survey and argus-survey need no entry.",
    example="survey.example.org",
    section=_SERVER,
)

# ── Safety posture ───────────────────────────────────────────────────
ALLOW_PROCESS = _survey(
    "ALLOW_PROCESS",
    "The API is read-only unless this is 1/true/yes/on: POST /jobs/{id}/{step} returns 403 and GET /health\n"
    "reports read_only=true. The CLI needs no flag.",
    "SURVEY_ALLOW_PROCESS",
    example="1",
    section=_SAFETY,
)

# ── Storage ──────────────────────────────────────────────────────────
DATA_DIR = _survey(
    "DATA_DIR",
    "The only root under which the API may name an input (point cloud, polygon, check points, design). Unset:\n"
    "./data/in.",
    "SURVEY_DATA_DIR",
    example="/data/in",
    section=_STORAGE,
)
JOBS_DIR = _survey(
    "JOBS_DIR",
    "Where <job_id>/job.json and every product live. Unset: ./data/jobs.",
    "SURVEY_JOBS_DIR",
    example="/data/jobs",
    section=_STORAGE,
)
DEFAULT_DATA_DIR = _survey(
    "DEFAULT_DATA_DIR",
    "The image's own default for ARGUS_SURVEY_DATA_DIR, set in its Dockerfile so that a value you give under either\n"
    "name wins over it. Set ARGUS_SURVEY_DATA_DIR, not this.",
    section=_STORAGE,
)
DEFAULT_JOBS_DIR = _survey(
    "DEFAULT_JOBS_DIR",
    "The image's own default for ARGUS_SURVEY_JOBS_DIR, likewise. Set ARGUS_SURVEY_JOBS_DIR, not this.",
    section=_STORAGE,
)

# ── Tuning ───────────────────────────────────────────────────────────
WORKERS = _survey(
    "WORKERS",
    "How many tiles to process at once. Unset: up to 4, as many as the CPUs and memory allow.",
    "SURVEY_WORKERS",
    section=_TUNING,
)

SETTINGS: tuple[Setting, ...] = (
    UID,
    GID,
    IN_HOST,
    JOBS_HOST,
    BIND,
    IMAGE,
    VERSION,
    PORT,
    CORS_ORIGINS,
    TRUSTED_HOSTS,
    ALLOW_PROCESS,
    DATA_DIR,
    JOBS_DIR,
    DEFAULT_DATA_DIR,
    DEFAULT_JOBS_DIR,
    WORKERS,
)
