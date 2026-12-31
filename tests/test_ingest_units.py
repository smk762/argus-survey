"""Pure-Python parts of ingest: stats parsing/merging, source type, geoid detection."""

from __future__ import annotations

import math

import pytest

from argus_survey.ingest import detect_source_type, geoid_grids, merge_stats, parse_stats
from argus_survey.models import DimStats, SurveyError, TransformOp


def test_parse_stats_with_counts() -> None:
    meta = {
        "stages": {
            "filters.stats": {
                "statistic": [
                    {
                        "name": "Classification",
                        "count": 5,
                        "minimum": 1,
                        "maximum": 2,
                        "average": 1.4,
                        "stddev": 0.49,
                        "counts": ["1.000000/3", "2.000000/2"],
                    },
                ]
            }
        }
    }
    (s,) = parse_stats(meta)
    assert s.counts == {"1": 3, "2": 2} and s.count == 5


def test_merge_stats_pooled_exactly() -> None:
    a = [1.0, 2.0, 3.0]
    b = [10.0, 20.0]

    def stat(xs: list[float]) -> DimStats:
        m = sum(xs) / len(xs)
        sd = math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))
        return DimStats(
            name="Z", count=len(xs), minimum=min(xs), maximum=max(xs), average=m, stddev=sd, counts={"1": len(xs)}
        )

    (m,) = merge_stats([[stat(a)], [stat(b)]])
    allx = a + b
    mean = sum(allx) / len(allx)
    sd = math.sqrt(sum((x - mean) ** 2 for x in allx) / len(allx))
    assert m.count == 5 and m.minimum == 1 and m.maximum == 20
    assert m.average == pytest.approx(mean) and m.stddev == pytest.approx(sd)
    assert m.counts == {"1": 5}


def _s(name: str, mx: float) -> DimStats:
    return DimStats(name=name, count=1, minimum=0, maximum=mx, average=0, stddev=0)


def test_source_type() -> None:
    assert detect_source_type([_s("ReturnNumber", 0)], [])[0] == "photogrammetry"
    assert detect_source_type([_s("ReturnNumber", 2), _s("NumberOfReturns", 3)], [])[0] == "lidar"
    assert detect_source_type([_s("ReturnNumber", 1), _s("NumberOfReturns", 1)], ["Red", "Green", "Blue"])[0] == (
        "photogrammetry"
    )
    assert detect_source_type([_s("ReturnNumber", 1), _s("NumberOfReturns", 1)], [])[0] == "unknown"


def test_geoid_grids_only_from_vgridshift() -> None:
    op = TransformOp(
        source="a",
        target="b",
        name="x",
        accuracy_m=0.1,
        proj="+proj=pipeline +step +proj=hgridshift +grids=h.tif +step +inv +proj=vgridshift +grids=@g.tif +multiplier=1",
    )
    assert geoid_grids(op) == ["g.tif"]


def test_reset_forgets_every_step_including_ingest(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A --force re-ingest that then fails must not leave the sidecar claiming ingest is done."""
    from argus_survey.ingest import _reset
    from argus_survey.jobs import JobStore

    job = JobStore(tmp_path).open("x", create=True)
    (job.dir / "points.copc.laz").write_bytes(b"copc")
    job.add_product("copc", "points.copc.laz", step="ingest")
    job.sidecar.steps_done = ["ingest", "qa", "ground"]
    _reset(job)
    assert job.sidecar.steps_done == [] and job.sidecar.products == {}
    assert not (job.dir / "points.copc.laz").exists()


def test_reset_removes_unrecorded_rasters(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A failed surfaces re-run can leave dtm.tif with no product record; --force must still delete it."""
    from argus_survey.ingest import _reset
    from argus_survey.jobs import JobStore

    job = JobStore(tmp_path).open("x", create=True)
    (job.dir / "dtm.tif").write_bytes(b"leftover")
    (job.dir / ".drawn.geojson").write_text("{}", encoding="utf-8")
    _reset(job)
    assert not (job.dir / "dtm.tif").exists()
    assert (job.dir / ".drawn.geojson").is_file()


def test_a_forced_ingest_unlinks_a_linked_output(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """A link with an output's name is dropped, never what it points at; a link of the user's own stays."""
    from argus_survey import ingest as ingest_mod
    from argus_survey.jobs import JobStore

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("not the job's", encoding="utf-8")
    cloud = tmp_path / "in.laz"
    cloud.write_bytes(b"x")
    job = JobStore(tmp_path / "jobs").open("x", create=True)
    (job.dir / "points.copc.laz").write_bytes(b"copc")
    job.add_product("copc", "points.copc.laz", step="ingest")
    (job.dir / "dtm.tif").symlink_to(outside, target_is_directory=True)
    (job.dir / "linked").symlink_to(outside, target_is_directory=True)

    def stop(*_a, **_kw):  # type: ignore[no-untyped-def]
        raise SurveyError("past the reset")

    monkeypatch.setattr(ingest_mod, "summarize", stop)
    with pytest.raises(SurveyError, match="past the reset"):
        ingest_mod.ingest(job, [cloud], force=True)
    assert sorted(p.name for p in job.dir.iterdir()) == ["job.json", "linked"]
    assert (outside / "keep.txt").is_file()


def test_a_forced_ingest_keeps_the_users_files_in_the_job_dir(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """`ingest --out site --force site/raw.las`: the reset deleted raw.las before it was read, and all beside it."""
    from argus_survey import ingest as ingest_mod
    from argus_survey.jobs import JobStore

    job = JobStore(tmp_path).open("site", create=True)
    (job.dir / "points.copc.laz").write_bytes(b"copc")
    job.add_product("copc", "points.copc.laz", step="ingest")
    (job.dir / "design").mkdir()
    users = [job.dir / n for n in ("raw.las", "crop.geojson", "field-notes.txt", "design/pad.tif")]
    for path in users:
        path.write_bytes(b"user")

    def stop(*_a, **_kw):  # type: ignore[no-untyped-def]
        raise SurveyError("past the reset")

    monkeypatch.setattr(ingest_mod, "summarize", stop)
    with pytest.raises(SurveyError, match="past the reset"):
        ingest_mod.ingest(job, [users[0]], crop=users[1], force=True)
    assert [p.name for p in users if not p.is_file()] == []
    assert not (job.dir / "points.copc.laz").exists()


def test_a_forced_ingest_refuses_an_input_named_like_an_output(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """No product record names it, but the reset would delete it as a failed run's leftover."""
    from argus_survey.ingest import ingest
    from argus_survey.jobs import JobStore

    job = JobStore(tmp_path).open("site", create=True)
    cloud = job.dir / "points.las"
    cloud.write_bytes(b"raw")
    with pytest.raises(SurveyError, match="own output"):
        ingest(job, [cloud], force=True)
    assert cloud.read_bytes() == b"raw"


def test_reset_knows_every_file_name_the_steps_write() -> None:
    """A step's new output must join JOB_OUTPUT, or a failed run's leftover outlives --force."""
    import re
    from pathlib import Path

    from argus_survey import ingest as ingest_mod

    source = "\n".join(p.read_text(encoding="utf-8") for p in Path(ingest_mod.__file__).parent.glob("*.py"))
    written = r'(?:job\.path\(|add_product\(\s*"\w+",\s*|_store\(job, report, )"([^".][^"]*)"'
    names = set(re.findall(written, source))
    assert {"dtm.tif", "qa.json", "volume.json", "contours.gpkg"} <= names
    # names built at run time, which the search above can't see
    names |= {"points.copc.laz", "ground.copc.laz", "points.las", "points.e57", "points_las_notes.txt"}
    names |= {"coverage_0p5.tif", "dtm_voids.tif", "dtm_filled.tif", "dod_dtm.tif", "dod_dtm_lod.tif"}
    names |= {"change_dtm.json"}
    assert [n for n in sorted(names) if not ingest_mod.JOB_OUTPUT.fullmatch(n)] == []


def test_a_reset_that_cannot_delete_leaves_no_record_of_the_old_dataset(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from argus_survey import ingest as ingest_mod
    from argus_survey.jobs import JobStore

    job = JobStore(tmp_path).open("x", create=True)
    (job.dir / "points.copc.laz").write_bytes(b"copc")
    job.add_product("copc", "points.copc.laz", step="ingest")

    def fail(*_a, **_kw):  # type: ignore[no-untyped-def]
        raise OSError("device busy")

    with monkeypatch.context() as m:
        m.setattr(type(job.dir), "unlink", fail)
        with pytest.raises(OSError, match="device busy"):
            ingest_mod._reset(job)
    assert JobStore(tmp_path).open("x").sidecar.products == {}


def test_reset_keeps_no_result_of_the_previous_dataset(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Later steps read these as current: ground's density area, change's LoD, the report's sections."""
    from argus_survey.ingest import KEPT_BY_RESET, _reset
    from argus_survey.jobs import JobStore
    from argus_survey.models import CommandRecord, GridSpec, JobSidecar, SurfacesReport

    job = JobStore(tmp_path).open("x", create=True)
    grid = GridSpec(origin_x=0, origin_y=0, res=1, width=1, height=1)
    job.sidecar.surfaces = SurfacesReport(grid=grid)
    job.sidecar.timings = {"qa": 1.0}
    derived = ("qa", "ground", "contours", "change", "accuracy", "volumes", "changes", "profiles", "exports")
    for field in derived:  # stand-ins: _reset must clear the field whatever it holds
        setattr(job.sidecar, field, ["old"] if isinstance(getattr(job.sidecar, field), list) else "old")
    command = CommandRecord.model_construct(step="qa")
    job.sidecar.commands = [command]
    created, job.save = job.sidecar.created_at, lambda: None  # type: ignore[method-assign]
    _reset(job)
    blank = JobSidecar(job_id="x", package_version="t")
    left = [f for f in JobSidecar.model_fields.keys() - KEPT_BY_RESET if getattr(job.sidecar, f) != getattr(blank, f)]
    assert left == []
    assert job.id == "x" and job.sidecar.created_at == created and job.sidecar.commands == [command]


@pytest.mark.parametrize("role", ["input", "directory", "link", "crop"])
def test_a_forced_ingest_refuses_the_jobs_own_products(tmp_path, role: str) -> None:  # type: ignore[no-untyped-def]
    """--force deletes the products before it reads the inputs: the cloud being re-projected would be lost."""
    from argus_survey.ingest import ingest
    from argus_survey.jobs import JobStore
    from argus_survey.models import IngestRecord

    job = JobStore(tmp_path / "jobs").open("x", create=True)
    for kind, name in (("copc", "points.copc.laz"), ("boundary", "boundary.gpkg")):
        job.path(name).write_bytes(kind.encode())
        job.add_product(kind, name, step="t")
    job.sidecar.ingest = IngestRecord.model_construct()
    copc, other, link = job.path("points.copc.laz"), tmp_path / "raw.laz", tmp_path / "link.laz"
    other.write_bytes(b"raw")
    link.symlink_to(copc)
    inputs = {"input": [other, copc], "directory": [job.dir], "link": [link], "crop": [other]}[role]
    with pytest.raises(SurveyError, match="own output"):
        ingest(job, inputs, crop=job.path("boundary.gpkg") if role == "crop" else None, force=True)
    assert copc.read_bytes() == b"copc" and job.path("boundary.gpkg").is_file()
    assert set(job.sidecar.products) == {"copc", "boundary"} and job.sidecar.ingest is not None


def test_an_ingest_never_overwrites_an_input_named_like_its_copc(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from argus_survey.ingest import ingest
    from argus_survey.jobs import JobStore

    job = JobStore(tmp_path).open("x", create=True)  # --out DIR, where DIR already holds the cloud
    cloud = job.path("points.copc.laz")
    cloud.write_bytes(b"raw")
    with pytest.raises(SurveyError, match="own output"):
        ingest(job, [cloud])
    assert cloud.read_bytes() == b"raw"


def test_refuse_own_output_skips_nonexistent_input(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A missing input must not raise FileNotFoundError from samefile()."""
    from argus_survey.ingest import _refuse_own_output
    from argus_survey.jobs import JobStore

    job = JobStore(tmp_path).open("x", create=True)
    # Create an output so the guard runs
    copc = job.path("points.copc.laz")
    copc.write_bytes(b"copc")
    job.add_product("copc", "points.copc.laz", step="t")
    # A non-existent input must not crash
    missing = tmp_path / "does_not_exist.laz"
    _refuse_own_output(job, [missing], force=False)
    # A hard link to the output is the output, under another name
    linked = tmp_path / "linked.laz"
    linked.hardlink_to(copc)
    with pytest.raises(SurveyError, match="own output"):
        _refuse_own_output(job, [linked], force=False)
