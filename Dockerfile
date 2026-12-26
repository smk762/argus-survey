# syntax=docker/dockerfile:1
#
# argus-survey: Ubuntu 26.04 + one consistent PDAL/GDAL/PROJ stack.
#
# PDAL is not packaged by Debian or Ubuntu (24.04 and 26.04 both lack it), so the
# geospatial toolchain comes from conda-forge, installed from the explicit
# lockfile env/geo-linux-64.lock (exact URLs + sha256) — PDAL links the very
# GDAL/PROJ whose CLIs the package calls. No Python GIS bindings anywhere: the
# package only shells out to `pdal`, `gdal*` and `proj*` (CLAUDE.md, rule 6).
#
# The datum grids surveyors need are fetched once at build time from the PROJ
# CDN and checked against env/proj-grids.sha256; at run time PROJ_NETWORK=OFF,
# so a transform can never silently download (or silently skip) a grid.

# ── Stage 1: the geo toolchain ────────────────────────────────────────────────
FROM ubuntu:26.04 AS geo

# micromamba is the one binary fetched before the lock can vouch for anything, so it is pinned like the
# grids: the exact conda-forge package (what the micromamba install API redirects to), sha256 from anaconda.org.
ARG MICROMAMBA_PKG=micromamba-2.3.3-0.tar.bz2
ARG MICROMAMBA_SHA256=e7274528ceb9c20d048a428d6c22d7e02e268f8ffb762c4c365422347c8b8ba2
ENV DEBIAN_FRONTEND=noninteractive MAMBA_ROOT_PREFIX=/opt/mamba

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates bzip2 curl \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL -o /tmp/micromamba.tar.bz2 "https://conda.anaconda.org/conda-forge/linux-64/${MICROMAMBA_PKG}" \
    && echo "${MICROMAMBA_SHA256}  /tmp/micromamba.tar.bz2" | sha256sum -c - \
    && tar -xjf /tmp/micromamba.tar.bz2 -C /usr/local bin/micromamba \
    && rm /tmp/micromamba.tar.bz2

COPY env/geo-linux-64.lock /tmp/geo.lock
RUN micromamba create -y -q -p /opt/geo -f /tmp/geo.lock \
    && micromamba clean -y -a -q \
    # Headers, static libs and docs are build-time only; conda-meta stays (doctor reads versions from it).
    && rm -rf /opt/geo/include /opt/geo/share/doc /opt/geo/share/man /opt/geo/man \
    && find /opt/geo/lib -name '*.a' -delete \
    # conda-forge's PDAL ships optional plugins (HDF, icebridge) whose libraries the
    # package doesn't depend on; drop any plugin that can't load so every `pdal` call
    # isn't prefixed by load errors on stderr.
    && for so in /opt/geo/lib/libpdal_plugin_*.so; do \
        if LD_LIBRARY_PATH=/opt/geo/lib ldd "$so" | grep -q 'not found'; then echo "drop $so"; rm "$so" || exit 1; fi; \
    done

COPY env/proj-grids.sha256 /tmp/proj-grids.sha256
RUN cd /opt/geo/share/proj \
    && cut -d' ' -f3 /tmp/proj-grids.sha256 \
        | xargs -I{} curl -fsSL --retry 3 -o {} "https://cdn.proj.org/{}" \
    && sha256sum -c /tmp/proj-grids.sha256 \
    && cp /tmp/proj-grids.sha256 /opt/geo/share/proj/argus-survey-grids.sha256

# ── Stage 2: runtime ──────────────────────────────────────────────────────────
FROM ubuntu:26.04

COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /uvx /bin/

# hatch-vcs derives the version from git history, so the build context includes
# .git and the image needs git. Ubuntu's ca-certificates lags: distrust emSign
# ECC Root CA - G3 and the Comodo AAA cross-sign root, as the rest of the suite does.
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 git ca-certificates \
    && sed -i \
        -e 's|^mozilla/emSign_ECC_Root_CA_-_G3|!mozilla/emSign_ECC_Root_CA_-_G3|' \
        -e 's|^mozilla/Comodo_AAA|!mozilla/Comodo_AAA|' \
        /etc/ca-certificates.conf \
    && update-ca-certificates --fresh >/dev/null \
    && rm -rf /var/lib/apt/lists/*

COPY --from=geo /opt/geo /opt/geo

# The conda env is used without activation, so name its data dirs explicitly.
ENV PROJ_DATA=/opt/geo/share/proj \
    PROJ_NETWORK=OFF \
    GDAL_DATA=/opt/geo/share/gdal \
    PATH="/opt/venv/bin:${PATH}:/opt/geo/bin"

WORKDIR /app
COPY . .

# Extras baked into the image, synced from uv.lock (--locked fails the build if
# the lock is stale). The package lives in its own venv on Ubuntu's Python.
#
# The release passes the tag (PEP 440, no `v`) as VERSION, so the image reports
# it whatever git inside the build thinks of the tree (#51); a local build leaves
# it empty and hatch-vcs decides. SETUPTOOLS_SCM_PRETEND_VERSION must reach only
# this package's build: hatch-vcs ignores the per-package
# SETUPTOOLS_SCM_PRETEND_VERSION_FOR_ARGUS_SURVEY, and the generic one would also
# version any dependency built from source. So the dependencies are synced first
# without it, and the second sync, with it, has only the project left to build.
ARG EXTRAS="server,cli"
ARG VERSION=""
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN extras="$(echo "${EXTRAS}" | tr ',' '\n' | sed 's/^/--extra /')" \
    && uv sync --locked --no-install-project --no-cache --python /usr/bin/python3 $extras \
    && if [ -n "${VERSION}" ]; then export SETUPTOOLS_SCM_PRETEND_VERSION="${VERSION}"; fi \
    && uv sync --locked --no-editable --no-cache --python /usr/bin/python3 $extras \
    && argus-survey doctor --strict

# The defaults, not ARGUS_SURVEY_DATA_DIR / _JOBS_DIR themselves: those would win over a deployment's own value
# under the old names (`docker run -e SURVEY_JOBS_DIR=…`), and jobs would be written inside the container.
ENV ARGUS_SURVEY_DEFAULT_DATA_DIR=/data/in \
    ARGUS_SURVEY_DEFAULT_JOBS_DIR=/data/jobs

# Run as uid 1000 (the suite convention), never root. compose.yaml overrides it with ${UID}:${GID} so files in
# the mounts are yours; a bare `docker run` with no mounts still finds a writable job dir.
RUN mkdir -p /data/in /data/jobs && chown 1000:1000 /data/jobs
USER 1000:1000

EXPOSE 8107
CMD ["argus-survey", "serve", "--host", "0.0.0.0", "--port", "8107"]
