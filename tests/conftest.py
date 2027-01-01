"""Shared fixtures.

Tests marked ``tools`` shell out to PDAL/GDAL/PROJ. They SKIP when the tools are
absent, unless ``SURVEY_TEST_REQUIRE_TOOLS=1`` (CI and the compose ``test``
profile set it), which turns a missing toolchain into a hard error so a runner
without PDAL can never pass silently.
"""

from __future__ import annotations

import os
from typing import Any

import fastapi.testclient as _fastapi_testclient
import pytest

from argus_survey.tools import tools_available

# Never read a developer's suite settings file (argus_cortex.settings) from a test.
os.environ["ARGUS_ENV_FILE"] = "off"

REQUIRE_TOOLS = os.environ.get("SURVEY_TEST_REQUIRE_TOOLS", "").strip() == "1"

# The server refuses a DNS Host (ADR 0002). Starlette's default Host, "testserver", is one; a test that needs a name
# passes base_url or a Host header itself.
_TestClient = _fastapi_testclient.TestClient


class _LoopbackTestClient(_TestClient):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("base_url", "http://127.0.0.1")
        super().__init__(*args, **kwargs)


_fastapi_testclient.TestClient = _LoopbackTestClient  # type: ignore[misc]

# Property tests (hypothesis): CI and the image run a fixed set of examples, so a red run is the same run on a
# re-try and a green one doesn't hide a flake behind luck; a local run explores new ones.
# HYPOTHESIS_PROFILE=deep hunts (thousands of examples per test) when a parser or a path check changes.
from hypothesis import settings as _hyp  # noqa: E402

_hyp.register_profile("ci", derandomize=True, deadline=None, print_blob=True, database=None)
_hyp.register_profile("dev", deadline=None)
_hyp.register_profile("deep", deadline=None, max_examples=3000)
_hyp.load_profile(os.environ.get("HYPOTHESIS_PROFILE") or ("ci" if os.environ.get("CI") or REQUIRE_TOOLS else "dev"))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "tools: needs pdal/gdal/projinfo on PATH")
    if REQUIRE_TOOLS and not tools_available():
        raise pytest.UsageError("SURVEY_TEST_REQUIRE_TOOLS=1 but pdal/gdal/projinfo are not on PATH")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if tools_available():
        return
    skip = pytest.mark.skip(reason="pdal/gdal/projinfo not on PATH (set SURVEY_TEST_REQUIRE_TOOLS=1 to fail instead)")
    for item in items:
        if "tools" in item.keywords:
            item.add_marker(skip)


# ── synthetic point clouds (generated with PDAL from text; never binary fixtures) ──

from pathlib import Path  # noqa: E402

from argus_survey import synthetic  # noqa: E402
from argus_survey.tools import pdal_pipeline  # noqa: E402


@pytest.fixture(scope="session")
def scene() -> synthetic.Scene:
    return synthetic.Scene()


@pytest.fixture(scope="session")
def synth_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("synth")


@pytest.fixture(scope="session")
def las_mga_ahd(scene: synthetic.Scene, synth_dir: Path) -> Path:
    """The scene in GDA2020 / MGA zone 50 + AHD (EPSG:7850+5711)."""
    return synthetic.write_scene(scene, synth_dir / "mga_ahd.laz", srs="EPSG:7850+5711")


@pytest.fixture(scope="session")
def las_mga_only(scene: synthetic.Scene, synth_dir: Path) -> Path:
    """Horizontal CRS only — heights carry no datum."""
    return synthetic.write_scene(scene, synth_dir / "mga_only.laz", srs="EPSG:7850")


@pytest.fixture(scope="session")
def las_no_srs(scene: synthetic.Scene, synth_dir: Path) -> Path:
    return synthetic.write_scene(scene, synth_dir / "no_srs.laz", srs=None)


@pytest.fixture(scope="session")
def las_ellipsoidal(las_mga_ahd: Path, synth_dir: Path) -> Path:
    """The same points as GDA2020 lon/lat + ellipsoidal heights (EPSG:7843), made by PDAL's own reprojection
    (PROJ's choice, AUSGeoid2020 grid present) — independent of argus-survey's operation selection."""
    out = synth_dir / "gda2020_ellipsoidal.laz"
    stages = [
        {"type": "readers.las", "filename": str(las_mga_ahd)},
        {"type": "filters.reprojection", "in_srs": "EPSG:7850+5711", "out_srs": "EPSG:7843"},
        {
            "type": "writers.las",
            "filename": str(out),
            "a_srs": "EPSG:7843",
            "scale_x": 1e-9,
            "scale_y": 1e-9,
            "scale_z": 0.001,
            "offset_x": 115,
            "offset_y": -32,
            "offset_z": 0,
            "minor_version": 4,
            "dataformat_id": 6,
        },
    ]
    pdal_pipeline(stages, step="fixture")
    return out


@pytest.fixture(scope="session")
def las_photogrammetry(synth_dir: Path) -> Path:
    return synthetic.write_scene(synthetic.Scene(photogrammetry=True), synth_dir / "photo.laz")


@pytest.fixture()
def jobs_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "jobs"
    monkeypatch.setenv("SURVEY_JOBS_DIR", str(root))
    return root


@pytest.fixture(scope="session")
def ingested(las_mga_ahd: Path, tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """A job with the reference scene ingested (shared, read-only for tests that don't mutate it)."""
    from argus_survey.ingest import ingest
    from argus_survey.jobs import JobStore

    root = tmp_path_factory.mktemp("jobs-shared")
    job = JobStore(root).open("ref", create=True)
    ingest(job, [las_mga_ahd])
    return job


def class_counts_by_truth(copc: Path, truth: int, *, min_height: float | None = None) -> dict[str, int]:
    """Classification histogram of the points whose synthetic truth label (UserData) is *truth*.

    *min_height*: only points more than this far above the scene's ground plane.
    """
    from argus_survey.ingest import parse_stats

    stages: list[dict] = [
        {"type": "readers.copc", "filename": str(copc)},
        {"type": "filters.range", "limits": f"UserData[{truth}:{truth}]"},
    ]
    if min_height is not None:
        s = synthetic.Scene()
        e0, n0 = s.origin
        plane = f"{s.base_z} + {s.slope_x} * (X - {e0}) + {s.slope_y} * (Y - {n0})"
        stages.append({"type": "filters.expression", "expression": f"Z > {plane} + {min_height}"})
    stages.append({"type": "filters.stats", "dimensions": "Classification", "count": "Classification"})
    meta = pdal_pipeline(stages, step="test")
    stats = [s for s in parse_stats(meta) if s.name == "Classification"]
    return stats[0].counts if stats else {}
