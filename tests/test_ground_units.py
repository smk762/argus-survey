"""Ground step bookkeeping without PDAL: tiling and the stats pipeline are stubbed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from argus_survey import ground as ground_mod
from argus_survey.jobs import Job, JobStore
from argus_survey.models import CrsRecord, CrsRef, IngestRecord, SurveyError


def _ingested_job(tmp_path: Path) -> Job:
    job = JobStore(tmp_path).open("site", create=True)
    crs = CrsRecord(definition="EPSG:7850", name="MGA", horizontal=CrsRef(name="MGA", kind="ProjectedCRS"))
    job.sidecar.crs = crs
    job.sidecar.ingest = IngestRecord(inputs_count=10, output_count=10, scale=0.001, source_crs=crs)
    (job.dir / "cloud.copc.laz").write_bytes(b"source")
    bounds = {"minx": 0.0, "miny": 0.0, "minz": 0.0, "maxx": 10.0, "maxy": 10.0, "maxz": 1.0}
    job.add_product("copc", "cloud.copc.laz", step="ingest", bounds=bounds)
    return job


def _stub_classification(monkeypatch: pytest.MonkeyPatch, payload: bytes, counts: list[str]) -> None:
    def run_tiles(*_a: Any, out: Path, **_k: Any) -> list[dict[str, Any]]:
        out.write_bytes(payload)
        return []

    stats = {"stages": {"filters.stats": {"statistic": [{"name": "Classification", "count": 10, "counts": counts}]}}}
    monkeypatch.setattr(ground_mod.tiling, "run_tiles", run_tiles)
    monkeypatch.setattr(ground_mod, "pdal_pipeline", lambda *a, **k: stats)


def test_a_failed_rerun_keeps_the_earlier_cloud_and_its_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = _ingested_job(tmp_path)
    _stub_classification(monkeypatch, b"good classification", ["1/6", "2/4"])
    ground_mod.ground(job)
    classified = job.dir / ground_mod.CLASSIFIED_NAME
    report, product = job.sidecar.ground, job.sidecar.products["classified"]
    assert report is not None and report.ground_points == 4

    _stub_classification(monkeypatch, b"all non-ground", ["1/10"])
    with pytest.raises(SurveyError, match="no ground points"):
        ground_mod.ground(job, params={"slope": 9.0})

    assert classified.read_bytes() == b"good classification"
    reopened = JobStore(tmp_path).open("site")
    assert reopened.sidecar.ground == report
    assert reopened.sidecar.products["classified"] == product
    assert reopened.sidecar.products["classified"].size == classified.stat().st_size
    assert sorted(p.name for p in job.dir.iterdir()) == ["cloud.copc.laz", ground_mod.CLASSIFIED_NAME, "job.json"]
