"""Web views (pure Python): size capping and the cache's all-or-nothing writes."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from argus_survey import overlays
from argus_survey.jobs import JobStore


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((500, 300), []),  # small rasters are not upscaled
        ((2048, 2048), []),
        ((4000, 1000), ["-ts", "2048", "0"]),
        ((1000, 9000), ["-ts", "0", "2048"]),  # a tall corridor is capped on its height
    ],
)
def test_web_size_caps_the_longer_side(size: tuple[int, int], expected: list[str]) -> None:
    assert overlays.web_size(*size) == expected


def _job_with_contours(tmp_path: Path):  # type: ignore[no-untyped-def]
    job = JobStore(tmp_path).open("x", create=True)
    (job.dir / "contours.geojson").write_text('{"type": "FeatureCollection", "features": []}')
    job.add_product("contours_geojson", "contours.geojson", step="contours")
    return job


def test_failed_vector_view_is_not_cached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job_with_contours(tmp_path)

    def half_written(argv, **_kw):  # type: ignore[no-untyped-def]
        Path(argv[-2]).write_text('{"type": "Feature')
        raise overlays.SurveyError("ogr2ogr exited 1")

    monkeypatch.setattr(overlays, "run", half_written)
    with pytest.raises(overlays.SurveyError):
        overlays.vector_wgs84(job, "contours_geojson")
    assert list((job.dir / ".web").iterdir()) == []  # nothing a later request would serve

    def ok(argv, **_kw):  # type: ignore[no-untyped-def]
        assert Path(argv[-2]).name.startswith(".")  # never the cache path itself
        Path(argv[-2]).write_text('{"type": "FeatureCollection", "features": []}')

    monkeypatch.setattr(overlays, "run", ok)
    out = overlays.vector_wgs84(job, "contours_geojson")
    assert out.is_file() and [p.name for p in (job.dir / ".web").iterdir()] == [out.name]


def _together(n: int, call, timeout: float = 10) -> list:  # type: ignore[no-untyped-def,type-arg]
    pool = ThreadPoolExecutor(n)
    futures = [pool.submit(call) for _ in range(n)]
    try:
        return [f.result(timeout=timeout) for f in futures]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def test_together_timeout_does_not_wait_for_a_running_call() -> None:
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        _together(1, lambda: time.sleep(0.2), timeout=0.01)
    assert time.monotonic() - started < 0.1


@pytest.mark.parametrize("kind", ["contours_geojson", "hillshade"])
def test_requests_for_one_uncached_view_share_one_build(  # type: ignore[no-untyped-def]
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from fastapi.testclient import TestClient

    from argus_survey.server import create_app

    job = _job_with_contours(tmp_path)
    (job.dir / "hillshade.tif").write_text("hillshade")
    job.add_product("hillshade", "hillshade.tif", step="surfaces")
    builds: list[str] = []

    def slow(argv, **_kw):  # type: ignore[no-untyped-def]
        if argv[0] in ("ogr2ogr", "gdalwarp"):
            builds.append(argv[0])
            time.sleep(0.3)  # long enough for the other requests to arrive
        Path(argv[-2] if argv[0] == "ogr2ogr" else argv[-1]).write_text("{}")

    monkeypatch.setattr(overlays, "run", slow)
    monkeypatch.setattr(overlays.rasters, "info", lambda *_a, **_kw: {"size": [10, 10]})
    ring = [[115, -31], [115, -32], [116, -32], [116, -31], [115, -31]]
    monkeypatch.setattr(overlays, "run_json", lambda *_a, **_kw: {"wgs84Extent": {"coordinates": [ring]}})
    # processing off: the reads anyone who reaches the port can make
    c = TestClient(create_app(data_dir=tmp_path, jobs_dir=tmp_path, allow_process=False))
    replies = _together(6, lambda: c.get(f"/jobs/x/web/{kind}"))
    assert [r.status_code for r in replies] == [200] * 6
    assert len({r.text for r in replies}) == 1
    assert len(builds) == 1
    assert overlays._builds == {}  # no lock outlives its requests


def test_a_failed_build_does_not_block_the_next_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job_with_contours(tmp_path)

    def broken(_argv, **_kw):  # type: ignore[no-untyped-def]
        raise overlays.SurveyError("ogr2ogr exited 1")

    monkeypatch.setattr(overlays, "run", broken)
    for _ in range(2):
        with pytest.raises(overlays.SurveyError):
            overlays.vector_wgs84(job, "contours_geojson")
    assert overlays._builds == {}
    monkeypatch.setattr(overlays, "run", lambda argv, **_kw: Path(argv[-2]).write_text("{}"))
    assert overlays.vector_wgs84(job, "contours_geojson").is_file()
