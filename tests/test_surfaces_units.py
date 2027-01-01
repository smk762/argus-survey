"""Which grid a surface is on after a partial or failed re-run, with the raster tools stubbed."""

from __future__ import annotations

from pathlib import Path

import pytest

from argus_survey import change as change_mod
from argus_survey import contours as contours_mod
from argus_survey import report as report_mod
from argus_survey import surfaces as surfaces_mod
from argus_survey import volume as volume_mod
from argus_survey.jobs import Job, JobStore
from argus_survey.models import CrsRecord, CrsRef, GroundReport, IngestRecord, RasterStats, SurveyError
from argus_survey.surfaces import surface_grid, surfaces

ZONE = "POLYGON((1 1,3 1,3 3,1 3,1 1))"


class Reached(Exception):
    """The step got as far as cutting rasters."""


@pytest.fixture
def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    def fake_pipeline(stages, **_kw):  # type: ignore[no-untyped-def]
        Path(stages[-1]["filename"]).write_text(f"raster at {stages[-1]['resolution']}")

    def fake_mask(_job: Job, _surface: Path, _coverage: Path, out: Path) -> float:
        out.write_text("mask")
        return 0.02

    monkeypatch.setattr(surfaces_mod, "pdal_pipeline", fake_pipeline)
    monkeypatch.setattr(surfaces_mod, "_coverage_on", lambda job, _grid: job.path("coverage.tif"))
    monkeypatch.setattr(surfaces_mod, "_void_mask", fake_mask)
    monkeypatch.setattr(surfaces_mod, "run", lambda argv, **_kw: Path(argv[-1]).write_text("hillshade"))
    stats = RasterStats(valid_cells=100, total_cells=100, minimum=0.0, maximum=1.0, mean=0.5, stddev=0.1)
    monkeypatch.setattr(surfaces_mod.rasters, "stats", lambda *_a, **_kw: stats)

    def job(name: str) -> Job:
        j = JobStore(tmp_path).open(name, create=True)
        crs = CrsRecord(
            definition="EPSG:7850+5711",
            name="t",
            horizontal=CrsRef(name="MGA", kind="ProjectedCRS"),
            vertical=CrsRef(name="AHD", kind="VerticalCRS"),
            height_reference="gravity",
        )
        j.sidecar.crs = crs
        j.sidecar.ingest = IngestRecord(
            inputs_count=1, output_count=10, scale=0.001, source_crs=crs, source_type="lidar"
        )
        monkeypatch.setattr(j, "require_crs", lambda *_a, **_kw: None)
        bounds = {"minx": 0, "miny": 0, "minz": 0, "maxx": 10, "maxy": 10, "maxz": 1}
        for kind in ("copc", "classified"):
            j.path(f"{kind}.laz").write_text(kind)
            j.add_product(kind, f"{kind}.laz", step="t", bounds=bounds)
        return j

    return job


def test_volume_and_cutfill_use_the_grid_their_raster_was_built_on(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    job = make("a")
    surfaces(job, res=0.5, chm=False)
    surfaces(job, res=1.0, dtm=False, chm=False)
    assert surface_grid(job, "dtm").res == 0.5 and surface_grid(job, "dsm").res == 1.0
    assert surfaces_mod.surface_void_percent(job, "dtm") == {"dtm": 2.0}

    used = []

    def cut(_src: Path, _out: Path, grid, *_a, **_kw):  # type: ignore[no-untyped-def]
        used.append(grid.res)
        raise Reached

    monkeypatch.setattr(volume_mod.rasters, "cut_window", cut)
    monkeypatch.setattr(volume_mod, "align_raster", lambda _job, _other, grid, out, **_kw: cut(out, out, grid))
    monkeypatch.setattr(volume_mod, "check_raster_crs", lambda *_a, **_kw: None)
    monkeypatch.setattr(volume_mod, "read_polygons", lambda *_a, **_kw: [("pile", ZONE)])
    monkeypatch.setattr(volume_mod, "raster_srs", lambda _job: "EPSG:7850+5711")
    for surface in ("dtm", "dsm"):
        with pytest.raises(Reached):
            volume_mod.volume(job, Path("pile.geojson"), surface=surface)
        with pytest.raises(Reached):
            volume_mod.cutfill(job, Path("design.tif"), surface=surface)
    assert used == [0.5, 0.5, 1.0, 1.0]


def test_change_compares_the_grids_of_the_rasters_it_reads(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    later, earlier = make("later"), make("earlier")
    surfaces(later, res=0.5, chm=False)
    surfaces(earlier, res=0.5, chm=False)
    surfaces(later, res=1.0, dtm=False, chm=False)
    monkeypatch.setattr(change_mod.crs_mod, "same_crs", lambda *_a: True)
    monkeypatch.setattr(change_mod, "raster_srs", lambda _job: "EPSG:7850+5711")

    def cut(argv, **_kw):  # type: ignore[no-untyped-def]
        assert argv[argv.index("-tr") + 1] == "0.5"
        raise Reached

    monkeypatch.setattr(change_mod, "run", cut)
    with pytest.raises(Reached):
        change_mod.change(later, earlier, surface="dtm")
    with pytest.raises(SurveyError, match="don't align"):
        change_mod.change(later, earlier, surface="dsm")


def test_a_failed_re_run_leaves_no_record_of_the_raster_it_overwrote(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    job = make("a")
    surfaces(job, res=0.5, chm=False)

    def fail(*_a, **_kw):  # type: ignore[no-untyped-def]
        raise SurveyError("disk full")

    monkeypatch.setattr(surfaces_mod, "_void_mask", fail)  # after dtm.tif was written at the new --res
    with pytest.raises(SurveyError, match="disk full"):
        surfaces(job, res=1.0, dsm=False, chm=False)
    again = JobStore(job.dir.parent).open("a")
    assert set(again.sidecar.products) == {"copc", "classified", "dsm", "dsm_voids"}
    assert again.sidecar.surfaces is not None and "dtm" not in again.sidecar.surfaces.surfaces
    with pytest.raises(SurveyError, match="no 'dtm' product"):
        volume_mod.volume(again, Path("pile.geojson"))
    assert surface_grid(again, "dsm").res == 0.5


def test_a_failed_re_run_keeps_rasters_it_had_not_reached(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    job = make("a")
    surfaces(job, res=0.5, chm=False)
    before = {kind: job.path(f"{kind}.tif").read_bytes() for kind in ("dtm", "dsm")}
    reached: list[str] = []

    def fail(stages, **_kw):  # type: ignore[no-untyped-def]
        reached.append(Path(stages[-1]["filename"]).stem)  # the first raster of the run, whichever kind that is
        raise SurveyError("disk full")

    monkeypatch.setattr(surfaces_mod, "pdal_pipeline", fail)
    with pytest.raises(SurveyError, match="disk full"):
        surfaces(job, res=1.0, chm=False)
    assert len(reached) == 1 and reached[0] in before
    assert reached[0] not in job.sidecar.products  # its record goes just before it is rewritten
    (kept,) = before.keys() - set(reached)
    assert kept in job.sidecar.products and job.path(f"{kept}.tif").read_bytes() == before[kept]


def test_a_dsm_on_its_own_excludes_noise_when_the_job_is_classified(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    job = make("a")
    ran: list[list[dict]] = []
    written = surfaces_mod.pdal_pipeline

    def record(stages, **kw):  # type: ignore[no-untyped-def]
        ran.append(stages)
        written(stages, **kw)

    monkeypatch.setattr(surfaces_mod, "pdal_pipeline", record)
    report = surfaces(job, res=0.5, dtm=False, chm=False)
    assert ran[-1][0]["filename"] == str(job.path("classified.laz"))
    assert {"type": "filters.range", "limits": "Classification![7:7]"} in ran[-1]
    assert "noise excluded" in report.surfaces["dsm"].method
    assert not job.sidecar.warnings

    job.drop_products("classified")
    surfaces(job, res=0.5, dtm=False, chm=False)
    assert ran[-1][0]["filename"] == str(job.path("copc.laz"))
    assert any("noise not excluded" in w for w in job.sidecar.warnings)


def test_a_partial_re_run_keeps_the_records_of_the_surfaces_it_leaves(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    job = make("a")
    job.sidecar.ground = GroundReport(
        method="smrf",
        params={},
        outlier_params={},
        points=10,
        ground_points=5,
        ground_percent=50.0,
        noise_points=0,
        ground_density=1.0,
        ground_spacing=1.0,
        reset_classes=False,
        normalised_returns=False,
        tiles=1,
        tile_size=50.0,
        tile_buffer=5.0,
    )
    surfaces(job, res=0.5, chm=False)
    first = job.sidecar.surfaces
    assert first is not None and first.resolution_warning

    report = surfaces(job, res=2.0, dtm=False, chm=False)
    assert list(report.surfaces) == ["dsm"]  # what this run built
    kept = job.sidecar.surfaces
    assert kept is not None and list(kept.surfaces) == ["dtm", "dsm"]
    assert kept.surfaces["dtm"] == first.surfaces["dtm"] and kept.surfaces["dsm"] == report.surfaces["dsm"]
    assert kept.resolution_warning == first.resolution_warning

    monkeypatch.setattr(report_mod, "thumbnail", lambda *_a, **_kw: None)
    section = report_mod.section_surfaces(job)
    assert "DTM grid" in section and "cells of 0.5 m" in section
    assert "DSM grid" in section and "cells of 2.0 m" in section


def test_failed_change_keeps_previous_dod_rasters(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    later, earlier = make("later"), make("earlier")
    surfaces(later, res=0.5, dsm=False, chm=False)
    surfaces(earlier, res=0.5, dsm=False, chm=False)
    dod_path, lod_path = later.path("dod_dtm.tif"), later.path("dod_dtm_lod.tif")
    dod_path.write_bytes(b"old-dod")
    lod_path.write_bytes(b"old-lod")

    monkeypatch.setattr(change_mod.crs_mod, "same_crs", lambda *_a: True)
    monkeypatch.setattr(change_mod, "raster_srs", lambda _job: "EPSG:7850+5711")
    monkeypatch.setattr(change_mod, "run", lambda *_a, **_kw: None)
    monkeypatch.setattr(change_mod, "write_zones", lambda _z, path, *_a, **_kw: path)
    monkeypatch.setattr(
        change_mod,
        "difference_volumes",
        lambda *_a, **_kw: {
            "compared area": {
                "area_m2": 100.0,
                "void_m2": 0.0,
                "above_m3": 1.0,
                "below_m3": 0.0,
                "area_above_m2": 10.0,
                "area_below_m2": 0.0,
            }
        },
    )
    monkeypatch.setattr(change_mod.rasters, "set_crs", lambda *_a, **_kw: None)

    calls = 0

    def fake_calc(out, *_a, **_kw):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 1:
            out.write_bytes(b"new-dod")
            return out
        raise SurveyError("calc failed")

    monkeypatch.setattr(change_mod.rasters, "calc", fake_calc)
    with pytest.raises(SurveyError, match="calc failed"):
        change_mod.change(later, earlier, surface="dtm")
    assert dod_path.read_bytes() == b"old-dod"
    assert lod_path.read_bytes() == b"old-lod"


def test_two_changes_on_one_job_do_not_share_scratch(make, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """A DSM comparison that starts while a DTM one runs must leave the DTM one's rasters alone."""
    later, earlier = make("later"), make("earlier")
    for job in (later, earlier):
        surfaces(job, res=0.5, dtm=True, dsm=True, chm=False)
    monkeypatch.setattr(change_mod.crs_mod, "same_crs", lambda *_a: True)
    monkeypatch.setattr(change_mod, "raster_srs", lambda _job: "EPSG:7850+5711")
    scratch: list[Path] = []

    def warp(argv, **_kw):  # type: ignore[no-untyped-def]
        out = Path(argv[-1])
        out.write_text(argv[-2])
        if out.name != "earlier.tif":
            return
        scratch.append(out.parent)
        if len(scratch) == 1:  # the DTM run has both rasters: a DSM run starts, and ends, now
            with pytest.raises(Reached):
                change_mod.change(later, earlier, surface="dsm")
            assert (out.parent / "later.tif").read_text().endswith("dtm.tif")
            assert out.read_text().endswith("dtm.tif")
        raise Reached

    monkeypatch.setattr(change_mod, "run", warp)
    with pytest.raises(Reached):
        change_mod.change(later, earlier, surface="dtm")
    assert len(set(scratch)) == 2
    assert not [p for p in later.dir.iterdir() if p.name.startswith(".change-work")]  # both cleaned up


@pytest.mark.parametrize("fails_at", ["gdal_contour", "GeoJSON"])
def test_a_failed_contours_re_run_leaves_no_record_of_the_files_it_replaced(  # type: ignore[no-untyped-def]
    make, monkeypatch: pytest.MonkeyPatch, fails_at: str
) -> None:
    job = make("a")
    surfaces(job, res=0.5, dsm=False, chm=False)
    broken = False

    def tool(argv, **_kw):  # type: ignore[no-untyped-def]
        if broken and fails_at in argv:
            raise SurveyError("disk full")
        Path(argv[3] if argv[0] == "ogr2ogr" else argv[-1]).write_text(" ".join(argv))

    monkeypatch.setattr(contours_mod, "run", tool)
    summary = {"layers": [{"features": [{"properties": {"n": 3, "lo": 1.0, "hi": 2.0}}]}]}
    monkeypatch.setattr(contours_mod, "run_json", lambda *_a, **_kw: summary)
    contours_mod.contours(job, interval=0.5)
    assert {"contours", "contours_geojson"} <= set(job.sidecar.products)

    broken = True
    with pytest.raises(SurveyError, match="disk full"):
        contours_mod.contours(job, interval=1.0)
    saved = JobStore(job.dir.parent).open("a").sidecar  # what the API and the report read
    assert not {"contours", "contours_geojson"} & set(saved.products)
    assert saved.contours is None
    assert "dtm" in saved.products  # the source is untouched

    broken = False
    contours_mod.contours(job, interval=1.0)
    assert job.sidecar.contours is not None and job.sidecar.contours.interval == 1.0
