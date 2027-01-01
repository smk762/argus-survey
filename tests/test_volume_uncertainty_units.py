"""The uncertainty a plane base gives a stockpile volume: recorded, warned about and shown (raster tools stubbed)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from argus_survey import report as report_mod
from argus_survey import volume as volume_mod
from argus_survey.jobs import Job, JobStore
from argus_survey.models import CrsRecord, CrsRef, GridSpec, SurfacesReport

ZONE = "POLYGON((0 0,20 0,20 30,0 30,0 0))"  # 600 m²


@pytest.fixture
def measure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """``measure(bump, base=…)``: a 669 m³ pile whose boundary heights alternate ±*bump* about a level plane."""
    grid = GridSpec(origin_x=0, origin_y=0, res=1.0, width=40, height=40)
    job = JobStore(tmp_path).open("j", create=True)
    job.sidecar.crs = CrsRecord(
        definition="EPSG:7850+5711",
        name="t",
        horizontal=CrsRef(name="MGA", kind="ProjectedCRS"),
        vertical=CrsRef(name="AHD", kind="VerticalCRS"),
        height_reference="gravity",
    )
    job.sidecar.surfaces = SurfacesReport(grid=grid)
    job.path("dtm.tif").write_text("dtm")
    job.add_product("dtm", "dtm.tif", step="t")
    monkeypatch.setattr(volume_mod, "surface_grid", lambda *_a: grid)
    monkeypatch.setattr(volume_mod, "surface_void_percent", lambda *_a: {"dtm": 0.0})
    monkeypatch.setattr(volume_mod, "raster_srs", lambda _job: "EPSG:7850+5711")
    monkeypatch.setattr(volume_mod, "read_polygons", lambda *_a, **_kw: [("pile", ZONE)])
    monkeypatch.setattr(volume_mod, "write_zones", lambda _z, path, *_a, **_kw: path)
    monkeypatch.setattr(volume_mod.rasters, "cut_window", lambda *_a, **_kw: grid)
    monkeypatch.setattr(volume_mod.rasters, "write_raster", lambda *_a, **_kw: None)
    sums = {"above_m3": 670.1234, "below_m3": 0.8524, "area_above_m2": 590.0, "area_below_m2": 10.0}
    monkeypatch.setattr(
        volume_mod, "difference_volumes", lambda *_a, **_kw: {"pile": {**sums, "void_m2": 20.0, "area_m2": 600.0}}
    )

    def go(bump: float, base: str = "plane") -> Job:
        def sample(_raster, points, **_kw):  # type: ignore[no-untyped-def]
            return {key: 10.0 + (bump if int(key) % 2 else -bump) for key, _x, _y in points}

        monkeypatch.setattr(volume_mod.rasters, "sample", sample)
        volume_mod.volume(job, tmp_path / "pile.geojson", base=base)
        return job

    return go


def test_a_poor_plane_base_is_recorded_warned_about_and_shown(measure) -> None:  # type: ignore[no-untyped-def]
    job = measure(0.69)
    zone = json.loads(job.path("volume.json").read_text())["zones"][0]
    # RMS × the area with values (600 m² less 20 m² of voids)
    assert zone["base_fit_rms_m"] == pytest.approx(0.69, abs=0.01)
    assert zone["base_uncertainty_m3"] == pytest.approx(zone["base_fit_rms_m"] * 580, abs=1e-3)
    assert zone["net_m3"] == 669.271  # the record keeps what was computed
    (warning,) = [w for w in job.sidecar.warnings if "low-confidence" in w]
    assert warning.startswith("pile: ") and "60% of the net volume" in warning
    html = report_mod._volume_table(job.sidecar.volumes[-1])
    assert "volume uncertainty from the base ±" in html
    assert ">669<" in html and "669.27" not in html  # no decimals the base can't support


def test_a_plane_that_fits_keeps_its_decimals_and_gets_no_warning(measure) -> None:  # type: ignore[no-untyped-def]
    job = measure(0.0001)
    assert job.sidecar.volumes[-1].zones[0].base_uncertainty_m3 == pytest.approx(0.058, abs=1e-3)
    assert not [w for w in job.sidecar.warnings if "low-confidence" in w]
    assert "669.27" in report_mod._volume_table(job.sidecar.volumes[-1])


def test_a_base_with_no_fit_says_its_uncertainty_is_not_estimated(measure) -> None:  # type: ignore[no-untyped-def]
    job = measure(0.69, base="lowest-perimeter")
    zone = json.loads(job.path("volume.json").read_text())["zones"][0]
    assert zone["base_uncertainty_m3"] is None
