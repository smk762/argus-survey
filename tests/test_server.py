"""The HTTP API: posture, path fence, SSE processing, range-served products, web views."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from argus_survey import config, synthetic
from argus_survey.server import create_app


@pytest.fixture()
def roots(tmp_path: Path) -> tuple[Path, Path]:
    data, jobs = tmp_path / "in", tmp_path / "jobs"
    data.mkdir()
    jobs.mkdir()
    (data / "site").mkdir()
    (data / "site" / "a.laz").write_bytes(b"x")
    (data / ".hidden.laz").write_bytes(b"x")
    (data / "pile.geojson").write_text("{}")
    (tmp_path / "secret.laz").write_bytes(b"x")
    return data, jobs


def client(roots: tuple[Path, Path], allow: bool, **kwargs: Any) -> TestClient:
    data, jobs = roots
    return TestClient(create_app(data_dir=data, jobs_dir=jobs, allow_process=allow, **kwargs))


def sse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_health_reflects_posture(roots) -> None:  # type: ignore[no-untyped-def]
    assert client(roots, False).get("/health").json()["read_only"] is True
    assert client(roots, True).get("/health").json()["read_only"] is False


def test_process_routes_403_when_read_only(roots) -> None:  # type: ignore[no-untyped-def]
    r = client(roots, False).post("/jobs/site1/ingest", json={"inputs": ["site/a.laz"]})
    assert r.status_code == 403 and "SURVEY_ALLOW_PROCESS" in r.json()["detail"]


def test_inputs_lists_names_not_paths(roots) -> None:  # type: ignore[no-untyped-def]
    data, _ = roots
    (data / ".cache" / "deep").mkdir(parents=True)  # hidden dirs are pruned, not listed
    (data / ".cache" / "deep" / "b.laz").write_bytes(b"x")
    (data / "site" / "0.laz").write_bytes(b"x")
    body = client(roots, False).get("/inputs").json()
    assert body["points"] == ["site/0.laz", "site/a.laz"] and body["vectors"] == ["pile.geojson"]


@pytest.mark.parametrize("bad", ["../secret.laz", "/etc/passwd", "site/../../secret.laz"])
def test_path_fence(roots, bad: str) -> None:  # type: ignore[no-untyped-def]
    r = client(roots, True).post("/jobs/x/ingest", json={"inputs": [bad]})
    assert r.status_code == 400 and "escapes" in r.json()["detail"]
    assert not (roots[1] / "x").exists()  # refused before the job is created


@pytest.mark.parametrize(
    ("step", "body"),
    [
        ("ingest", {"inputs": ["NAME"]}),
        ("ingest", {"inputs": ["site/a.laz"], "crop": "NAME"}),
        ("run", {"inputs": ["NAME"]}),
        ("run", {"inputs": ["site/a.laz"], "crop": "NAME"}),
        ("volume", {"polygon": "NAME"}),
        ("volume", {"polygon": "pile.geojson", "base": "surface:NAME"}),
        ("cutfill", {"design": "NAME"}),
        ("cutfill", {"design": "site/a.laz", "polygon": "NAME"}),
        ("change", {"against": "j2", "polygon": "NAME"}),
        ("accuracy", {"checks": "NAME", "crs": "EPSG:7850+5711"}),
        ("profile", {"line_file": "NAME"}),
        ("export", {"points": "las", "polygon": "NAME"}),
    ],
)
def test_every_file_name_in_a_body_is_fenced(roots, step: str, body: dict) -> None:  # type: ignore[no-untyped-def]
    """docs/api.md: each field that names a file resolves under the data root, refused with a status."""
    from argus_survey.jobs import JobStore

    for job in ("j1", "j2"):
        JobStore(roots[1]).open(job, create=True)
    c = client(roots, True)
    for name, (status, why) in {
        "../secret.laz": (400, "escapes the configured root"),
        "/etc/passwd": (400, "escapes the configured root"),
        "nope.laz": (404, "not found under the data root"),
    }.items():
        r = c.post(f"/jobs/j1/{step}", json=json.loads(json.dumps(body).replace("NAME", name)))
        assert r.status_code == status and why in r.json()["detail"], (name, r.text)
        assert str(roots[0]) not in r.text


def test_ids_and_steps_validated(roots) -> None:  # type: ignore[no-untyped-def]
    c = client(roots, True)
    assert c.get("/jobs/..%2Fx").status_code in {400, 404}
    assert c.post("/jobs/.x/qa", json={}).status_code == 400
    assert c.post("/jobs/x/bogus", json={}).status_code == 404
    assert c.post("/jobs/x/qa", json={"nope": 1}).status_code == 422
    assert c.get("/jobs/missing").status_code == 404


def test_health_matches_its_model(roots) -> None:  # type: ignore[no-untyped-def]
    from argus_survey import __version__
    from argus_survey.models import HealthInfo

    body = client(roots, False).get("/health").json()
    # The whole body, as a client checks it against the published schema: every field clients were given
    # (argus-sightline's generated HealthInfo) is there, and the suite's own ones are allowed.
    info = HealthInfo.model_validate(body)
    assert HealthInfo.model_fields.keys() <= body.keys()
    assert info.capabilities.model_dump() == {"process": False, "web_view_cache": True}
    assert info.service == "argus-survey" and info.status == "ok" and info.read_only is True
    assert info.version == __version__
    assert set(body["tools"]) == {"pdal", "gdal", "proj"}


def test_health_is_the_suite_service_health(roots, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from argus_cortex.service import ServiceHealth

    from argus_survey.models import SURVEY_VERSION

    monkeypatch.setenv("ARGUS_PEER", "survey")
    monkeypatch.delenv("ARGUS_BUILD", raising=False)
    for allow in (False, True):
        c = client(roots, allow)
        r = c.get("/health")
        assert r.status_code == 200
        health = ServiceHealth.model_validate(r.json())
        assert (health.service, health.status, health.peer) == ("argus-survey", "ok", "survey")
        assert health.read_only is (not allow)
        assert health.wire == {"survey_version": str(SURVEY_VERSION)}
        assert health.checks == {} and health.build is None
        # No dependency checks, so the cheap form container healthchecks use is the same body.
        shallow = c.get("/health?checks=0")
        assert shallow.status_code == 200 and shallow.json() == r.json()


def test_volume_refuses_a_file_and_a_drawn_polygon_together(roots) -> None:  # type: ignore[no-untyped-def]
    from argus_survey.jobs import JobStore

    JobStore(roots[1]).open("j1", create=True)
    ring = [[115.9, -31.9], [115.901, -31.9], [115.901, -31.901], [115.9, -31.9]]
    body = {"polygon": "pile.geojson", "polygon_geojson": {"type": "Polygon", "coordinates": [ring]}}
    events = sse(client(roots, True).post("/jobs/j1/volume", json=body).text)
    assert events[-1][0] == "error" and "not both" in events[-1][1]["message"]
    events = sse(client(roots, True).post("/jobs/j1/volume", json={}).text)
    assert events[-1][0] == "error" and "polygon_geojson" in events[-1][1]["message"]
    drawn = {"type": "Polygon", "coordinates": [ring]}
    events = sse(
        client(roots, True).post("/jobs/j1/volume", json={"polygon_geojson": drawn, "polygon_srs": "EPSG:7850"}).text
    )
    assert events[-1][0] == "error" and "always WGS 84" in events[-1][1]["message"]
    events = sse(client(roots, True).post("/jobs/j1/volume", json={"polygon": "pile.geojson", "name": "A"}).text)
    assert events[-1][0] == "error" and "drawn polygon" in events[-1][1]["message"]


def test_profile_refuses_a_line_of_one_repeated_position(roots) -> None:  # type: ignore[no-untyped-def]
    """A double-click on the map sends [p, p]: two positions, no line."""
    from argus_survey.jobs import JobStore

    JobStore(roots[1]).open("j1", create=True)
    for coords in ([[115.9, -31.9], [115.9, -31.9]], [[115.9, -31.9]], [["a", "b"], [1, 2]]):
        body = {"line": {"type": "LineString", "coordinates": coords}}
        events = sse(client(roots, True).post("/jobs/j1/profile", json=body).text)
        assert events[-1][0] == "error" and "two distinct positions" in events[-1][1]["message"], coords


def test_the_viewer_is_retired_for_sightline(roots) -> None:  # type: ignore[no-untyped-def]
    """No page of survey's own (argus-sightline is its UI): / points at the API reference, /viewer is gone."""
    c = client(roots, False)
    assert c.get("/viewer").status_code == 404
    root = c.get("/", follow_redirects=False)
    assert root.status_code in {302, 307} and root.headers["location"] == "/docs"


@pytest.mark.parametrize(
    ("kind", "name", "body"),
    [
        ("report", "report.html", "<!doctype html><p>pile <img src=x onerror=\"fetch('/jobs')\"></p>"),
        ("profile_svg", "profile.svg", '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'),
    ],
)
def test_inline_products_are_sandboxed(roots, kind: str, name: str, body: str) -> None:  # type: ignore[no-untyped-def]
    """HTML and SVG products open inline from the API's origin: a script in one must not run as that origin."""
    from argus_survey.jobs import JobStore

    job = JobStore(roots[1]).open("j1", create=True)
    job.path(name).write_text(body, encoding="utf-8")
    job.add_product(kind, name, step="report")
    r = client(roots, True).get(f"/jobs/j1/{kind}")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")
    csp = [d.strip() for d in r.headers["content-security-policy"].split(";")]
    assert "sandbox" in csp and "default-src 'none'" in csp  # no allow-scripts, no allow-same-origin
    assert not any("script-src" in d or "allow-" in d for d in csp)
    # the whole header, as CHANGELOG 0.4.0 documents it: the report's inline CSS and data: thumbnails still show
    assert r.headers["content-security-policy"] == (
        "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    )
    assert r.headers["x-content-type-options"] == "nosniff"


def test_a_missing_job_404_does_not_name_the_hosts_jobs_dir(roots) -> None:  # type: ignore[no-untyped-def]
    """INVARIANTS.md: API responses name files under $SURVEY_JOBS_DIR, never the host path."""
    _, jobs = roots
    r = client(roots, False).get("/jobs/nope")
    assert r.status_code == 404
    detail = r.json()["detail"]
    assert str(jobs) not in detail and "$SURVEY_JOBS_DIR" in detail and "nope" in detail


def test_the_api_names_files_under_the_roots_not_the_hosts_layout(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """job.json keeps exact paths (provenance); GET /jobs/{id} and SSE frames show $SURVEY_DATA_DIR / $SURVEY_JOBS_DIR."""
    from datetime import UTC, datetime

    from argus_survey import qa as qa_mod
    from argus_survey.jobs import JobStore
    from argus_survey.models import CommandRecord, InputRecord
    from argus_survey.tools import ToolError

    data, jobs = roots
    job = JobStore(jobs).open("j1", create=True)
    las, out = data / "site" / "a.laz", jobs / "j1" / "points.copc.laz"
    job.sidecar.inputs.append(InputRecord(path=str(las), sha256="0" * 64, size=1))
    job.sink(
        CommandRecord(
            step="ingest",
            tool="pdal",
            argv=["pdal", "pipeline", f"--readers.las.filename={las}", f"{data}x/other.laz"],
            pipeline=[{"type": "writers.las", "filename": str(out)}],
            started_at=datetime.now(UTC),
            seconds=0,
            returncode=0,
        )
    )
    on_disk = job.path("job.json").read_text(encoding="utf-8")
    c = client(roots, True)
    text = c.get("/jobs/j1").text
    assert str(data) not in text.replace(f"{data}x/", "") and str(jobs) not in text
    body = json.loads(text)
    assert body["inputs"][0]["path"] == "$SURVEY_DATA_DIR/site/a.laz"
    assert body["commands"][0]["argv"][2:] == [
        "--readers.las.filename=$SURVEY_DATA_DIR/site/a.laz",
        f"{data}x/other.laz",  # a sibling that only starts with the root's name is not under it
    ]
    assert body["commands"][0]["pipeline"][0]["filename"] == "$SURVEY_JOBS_DIR/j1/points.copc.laz"
    assert job.path("job.json").read_text(encoding="utf-8") == on_disk and str(las) in on_disk

    def failing_qa(j, **_kw):  # type: ignore[no-untyped-def]
        raise ToolError(["pdal", "info", str(las)], 1, f"{las}: no such file; wrote {j.path('points.copc.laz')}")

    monkeypatch.setattr(qa_mod, "qa", failing_qa)
    error = sse(c.post("/jobs/j1/qa", json={}).text)[-1]
    assert error[0] == "error"
    for field in ("message", "stderr"):  # a tool's stderr names the files it read and wrote
        assert "$SURVEY_DATA_DIR/site/a.laz: no such file" in error[1][field]
        assert "$SURVEY_JOBS_DIR/j1/points.copc.laz" in error[1][field]
    assert str(data) not in json.dumps(error[1]) and str(jobs) not in json.dumps(error[1])


def test_a_root_is_rewritten_only_where_it_is_the_whole_path(roots) -> None:  # type: ignore[no-untyped-def]
    """`/data/in` inside `/mnt/data/in/…` or `/data/in+old/…` is another directory: rewriting it corrupts the record."""
    from datetime import UTC, datetime

    from argus_survey.jobs import JobStore
    from argus_survey.models import CommandRecord

    data, jobs = roots
    others = [f"/mnt{data}/x.laz", f"/backup{jobs}/j1/x.laz", f"/mnt/v1.2{data}/x.laz"]
    others += [f"{data}{c}old/x.laz" for c in "+@~%-."]
    under = {
        str(data): "$SURVEY_DATA_DIR",
        f"U={data}/a.tif": "U=$SURVEY_DATA_DIR/a.tif",
        f"/vsizip/{data}/a.zip": "/vsizip/$SURVEY_DATA_DIR/a.zip",  # GDAL: the absolute path starts at the second /
        f"@{data}/args.txt": "@$SURVEY_DATA_DIR/args.txt",
        f"cannot open '{data}/a.laz': no": "cannot open '$SURVEY_DATA_DIR/a.laz': no",
        f"({data}) and {jobs}, not under {data}.": "($SURVEY_DATA_DIR) and $SURVEY_JOBS_DIR, not under $SURVEY_DATA_DIR.",
    }
    job = JobStore(jobs).open("j1", create=True)
    job.sink(
        CommandRecord(
            step="ingest",
            tool="pdal",
            argv=[*others, *under],
            started_at=datetime.now(UTC),
            seconds=0,
            returncode=0,
        )
    )
    assert client(roots, False).get("/jobs/j1").json()["commands"][0]["argv"] == [*others, *under.values()]


def test_reads_never_change_the_sidecar(roots) -> None:  # type: ignore[no-untyped-def]
    """A GET serves or caches (map views go to .web/), but job.json is a record: reading it must not rewrite it."""
    from argus_survey.jobs import JobStore

    job = JobStore(roots[1]).open("j1", create=True)
    job.path("qa.json").write_text("{}", encoding="utf-8")
    job.add_product("qa", "qa.json", step="qa")
    sidecar = job.path("job.json")
    before, mtime = sidecar.read_bytes(), sidecar.stat().st_mtime_ns
    c = client(roots, True)
    for url in [
        "/health",
        "/inputs",
        "/jobs",
        "/jobs/j1",
        "/jobs/j1/qa",
        "/jobs/j1/missing",
        "/jobs/j1/web/qa",
        "/jobs/j1/web/qa/image",
        "/jobs/j1/web/dtm",
    ]:
        assert c.get(url).status_code < 500, url
    assert c.get("/jobs/j1/qa", headers={"Range": "bytes=0-0"}).status_code == 206
    assert sidecar.read_bytes() == before and sidecar.stat().st_mtime_ns == mtime


def test_a_job_is_freed_when_its_worker_thread_cannot_start(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """Thread exhaustion on one POST must not leave the job answering 409 until a restart."""
    import threading
    from types import SimpleNamespace

    from argus_survey import qa as qa_mod
    from argus_survey.jobs import JobStore
    from argus_survey.server import app as app_mod

    JobStore(roots[1]).open("j1", create=True)
    monkeypatch.setattr(qa_mod, "qa", lambda job, **_kw: {"ok": True})
    c = client(roots, True)

    class NoThread:
        def __init__(self, **_kw) -> None:  # type: ignore[no-untyped-def]
            pass

        def start(self) -> None:
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(app_mod, "threading", SimpleNamespace(Thread=NoThread))
    with pytest.raises(RuntimeError, match="can't start new thread"):
        c.post("/jobs/j1/qa", json={})
    monkeypatch.setattr(app_mod, "threading", threading)
    again = c.post("/jobs/j1/qa", json={})
    assert again.status_code == 200 and sse(again.text)[-1][0] == "done"


def test_one_step_per_job_at_a_time(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    import threading

    from argus_survey import qa as qa_mod
    from argus_survey.jobs import JobStore

    JobStore(roots[1]).open("j1", create=True)
    started, release = threading.Event(), threading.Event()

    def slow_qa(job, **_kw):  # type: ignore[no-untyped-def]
        started.set()
        assert release.wait(10)
        return {"ok": True}

    monkeypatch.setattr(qa_mod, "qa", slow_qa)
    c = client(roots, True)
    first: list[str] = []
    t = threading.Thread(target=lambda: first.append(c.post("/jobs/j1/qa", json={}).text))
    t.start()
    try:
        assert started.wait(10)
        busy = c.post("/jobs/j1/qa", json={})
        assert busy.status_code == 409 and "already processing" in busy.json()["detail"]
        assert c.post("/jobs/j2/ingest", json={"inputs": ["site/a.laz"]}).status_code == 200  # other jobs still run
    finally:
        release.set()
        t.join(10)
    assert sse(first[0])[-1][0] == "done"
    assert c.post("/jobs/j1/qa", json={}).status_code == 200  # free again once the step ends


def test_a_request_takes_the_job_before_it_reads_the_sidecar(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """A request that read job.json before it held the job would run on a copy another step has since replaced,
    and its first save would drop that step's results."""
    import threading

    from argus_survey import qa as qa_mod
    from argus_survey.jobs import Job, JobStore

    JobStore(roots[1]).open("j1", create=True)
    real_open = JobStore.open
    opened, release = threading.Event(), threading.Event()

    def open_and_wait(self: JobStore, job_id: str, *, create: bool = False) -> Job:
        job = real_open(self, job_id, create=create)
        if not opened.is_set():  # only the first request waits, holding the sidecar it has just read
            opened.set()
            assert release.wait(10)
        return job

    def fake_qa(job: Job, **_kw):  # type: ignore[no-untyped-def]
        job.warn(f"qa ran for {threading.current_thread().name}")
        return {"ok": True}

    monkeypatch.setattr(JobStore, "open", open_and_wait)
    monkeypatch.setattr(qa_mod, "qa", fake_qa)
    c = client(roots, True)
    first: list[int] = []

    t = threading.Thread(target=lambda: first.append(c.post("/jobs/j1/qa", json={}).status_code))
    t.start()
    try:
        assert opened.wait(10)
        second = c.post("/jobs/j1/qa", json={})  # arrives while the first has read the sidecar but not yet run
    finally:
        release.set()
        t.join(10)
    assert first == [200]
    assert second.status_code == 409 and "already processing" in second.json()["detail"]
    monkeypatch.setattr(JobStore, "open", real_open)
    assert len(JobStore(roots[1]).open("j1").sidecar.warnings) == 1  # the one step that ran, nothing overwritten


def test_a_job_is_freed_when_it_cannot_be_opened(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """The job is taken before it is read, so a failed read has to give it back."""
    from argus_survey import qa as qa_mod
    from argus_survey.jobs import JobStore

    monkeypatch.setattr(qa_mod, "qa", lambda job, **_kw: {"ok": True})
    c = client(roots, True)
    assert c.post("/jobs/j1/qa", json={}).status_code == 404  # no such job yet
    JobStore(roots[1]).open("j1", create=True)
    assert c.post("/jobs/j1/qa", json={}).status_code == 200


@pytest.mark.parametrize("step", ["ground", "run"])
def test_an_unknown_ground_method_is_refused_as_a_request(roots, step: str) -> None:  # type: ignore[no-untyped-def]
    """`GroundReport.method` is smrf|csf, so a request may not ask for anything a job.json could not record."""
    from argus_survey.jobs import JobStore

    JobStore(roots[1]).open("j1", create=True)
    body = {"method": "pmf", "inputs": ["site/a.laz"]} if step == "run" else {"method": "pmf"}
    r = client(roots, True).post(f"/jobs/j1/{step}", json=body)
    assert r.status_code == 422 and "smrf" in r.json()["detail"]


def test_a_product_named_outside_the_job_is_not_served(roots) -> None:  # type: ignore[no-untyped-def]
    from argus_survey.jobs import JobStore

    job = JobStore(roots[1]).open("j1", create=True)
    (job.dir / "a.txt").write_text("a product")
    job.add_product("thing", "a.txt", step="t")
    (roots[1].parent / "secret.txt").write_text("not a product")
    c = client(roots, False)
    assert c.get("/jobs/j1/thing").text == "a product"
    sidecar = job.dir / "job.json"
    sidecar.write_text(sidecar.read_text().replace('"a.txt"', '"../../secret.txt"'))
    r = c.get("/jobs/j1/thing")
    assert r.status_code == 404 and "not a product" not in r.text


@pytest.mark.tools
def test_run_over_sse_then_read_products(tmp_path: Path) -> None:
    data, jobs = tmp_path / "in", tmp_path / "jobs"
    data.mkdir()
    synthetic.write_scene(synthetic.Scene(), data / "site.laz")
    site = data / "site.laz"
    pinned = (site.read_bytes(), site.stat().st_mtime_ns)
    c = TestClient(create_app(data_dir=data, jobs_dir=jobs, allow_process=True))
    events = sse(c.post("/jobs/demo/run", json={"inputs": ["site.laz"], "res": 1.0, "interval": 1.0}).text)
    kinds = [e for e, _ in events]
    assert kinds[0] == "start" and kinds[-1] == "done", events[-1]
    assert "command" in kinds and ("step", {"step": "ingest", "state": "start"}) in events
    done = events[-1][1]
    assert "copc" in done["products"] and "report" in done["products"]

    assert c.get("/jobs").json()["jobs"][0]["job_id"] == "demo"
    assert c.get("/jobs/demo").json()["crs"]["definition"] == "EPSG:7850+5711"
    full = c.get("/jobs/demo/copc")
    part = c.get("/jobs/demo/copc", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and part.content == full.content[:100]
    assert part.headers["content-range"].startswith("bytes 0-99/")
    assert c.get("/jobs/demo/report").headers["content-type"].startswith("text/html")
    assert c.get("/jobs/demo/nope").status_code == 404

    n_commands = len(c.get("/jobs/demo").json()["commands"])
    view = c.get("/jobs/demo/web/hillshade").json()
    assert len(view["coordinates"]) == 4 and 115 < view["coordinates"][0][0] < 116
    assert c.get(view["url"]).headers["content-type"] == "image/png"
    contours = c.get("/jobs/demo/web/contours_geojson").json()
    lon, lat = contours["features"][0]["geometry"]["coordinates"][0]
    assert 115 < lon < 116 and -33 < lat < -31
    assert len(c.get("/jobs/demo").json()["commands"]) == n_commands  # web views never touch the provenance log

    line = {"type": "LineString", "coordinates": [[lon, lat], [lon + 0.0003, lat + 0.0002]]}
    prof = sse(c.post("/jobs/demo/profile", json={"line": line, "step": 1.0}).text)
    assert prof[-1][0] == "done", prof[-1]
    assert c.get("/jobs/demo/profile_svg").status_code == 200
    # … and the profile step does
    assert len(c.get("/jobs/demo").json()["commands"]) > n_commands
    # inputs are never written to: the whole run and every read left the input as it was
    assert (site.read_bytes(), site.stat().st_mtime_ns) == pinned
    assert sorted(p.name for p in data.iterdir()) == ["site.laz"]


@pytest.mark.tools
def test_demo_kit_known_answers_over_the_api(tmp_path: Path) -> None:
    """The UI's demo path: the kit's stockpile (file and drawn) and pad cut/fill come back at their known answers."""
    from argus_survey.tools import run

    data, jobs = tmp_path / "in", tmp_path / "jobs"
    truth = synthetic.write_kit(data)
    c = TestClient(create_app(data_dir=data, jobs_dir=jobs, allow_process=True))
    events = sse(c.post("/jobs/kit/run", json={"inputs": ["site-e1.laz"], "res": 0.5, "interval": 0.5}).text)
    assert events[-1][0] == "done", events[-1]

    vol = sse(c.post("/jobs/kit/volume", json={"polygon": "stockpile.geojson", "surface": "dsm"}).text)
    assert vol[-1][0] == "done", vol[-1]
    pile = vol[-1][1]["result"]["zones"][0]
    assert pile["name"] == "stockpile"
    assert pile["above_m3"] == pytest.approx(truth["stockpile_volume_m3"], rel=0.03)

    lonlat = tmp_path / "stockpile-4326.geojson"
    run(["ogr2ogr", "-f", "GeoJSON", "-t_srs", "EPSG:4326", str(lonlat), str(data / "stockpile.geojson")], step="t")
    geom = json.loads(lonlat.read_text())["features"][0]["geometry"]
    drawn = sse(c.post("/jobs/kit/volume", json={"polygon_geojson": geom, "name": "drawn pile", "surface": "dsm"}).text)
    assert drawn[-1][0] == "done", drawn[-1]
    zone = drawn[-1][1]["result"]["zones"][0]
    assert zone["name"] == "drawn pile" and zone["above_m3"] == pytest.approx(pile["above_m3"], rel=0.01)

    cf = sse(c.post("/jobs/kit/cutfill", json={"design": "design.tif", "polygon": "pad.geojson"}).text)
    assert cf[-1][0] == "done", cf[-1]
    pad = cf[-1][1]["result"]["zones"][0]
    assert pad["below_m3"] - pad["above_m3"] == pytest.approx(truth["pad_net_cut_m3"], rel=0.03)


def test_run_passes_force_to_ingest(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """`force` on POST /run reaches ingest: RunBody inherits it from IngestBody, and it was once dropped."""
    from argus_survey import pipeline
    from argus_survey.models import SurveyError

    seen: list[bool] = []

    def fake_ingest(job, inputs, **kw):  # type: ignore[no-untyped-def]
        seen.append(kw["force"])
        raise SurveyError("stop after ingest")

    monkeypatch.setattr(pipeline, "ingest", fake_ingest)
    c = client(roots, True)
    for force in (True, False):
        r = c.post("/jobs/j1/run", json={"inputs": ["site/a.laz"], "force": force})
        assert r.status_code == 200 and "stop after ingest" in r.text
    assert seen == [True, False]


def test_a_change_holds_the_job_it_compares_against(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """A step on the other epoch would rewrite its rasters while the change reads them."""
    import threading

    from argus_survey import change as change_mod
    from argus_survey import qa as qa_mod
    from argus_survey.jobs import JobStore

    for name in ("base", "later", "latest"):
        JobStore(roots[1]).open(name, create=True)
    started, release = threading.Event(), threading.Event()

    def slow(job, *_a, **_kw):  # type: ignore[no-untyped-def]
        if not started.is_set():
            started.set()
            assert release.wait(10)
        return {"ok": True}

    monkeypatch.setattr(change_mod, "change", slow)
    monkeypatch.setattr(qa_mod, "qa", slow)
    c = client(roots, True)

    def while_running(step: str, job: str, body: dict, check) -> None:  # type: ignore[no-untyped-def]
        started.clear()
        release.clear()
        t = threading.Thread(target=lambda: c.post(f"/jobs/{job}/{step}", json=body))
        t.start()
        try:
            assert started.wait(10)
            check()
        finally:
            release.set()
            t.join(10)

    def during_change() -> None:
        refused = c.post("/jobs/base/qa", json={})
        assert refused.status_code == 409 and "being compared" in refused.json()["detail"]
        assert c.post("/jobs/latest/change", json={"against": "base"}).status_code == 200  # a shared baseline
        assert c.post("/jobs/base/qa", json={}).status_code == 409  # the first change still holds it

    def during_qa() -> None:
        refused = c.post("/jobs/later/change", json={"against": "base"})
        assert refused.status_code == 409 and "'base' is already processing" in refused.json()["detail"]

    while_running("change", "later", {"against": "base"}, during_change)
    while_running("qa", "base", {}, during_qa)
    for name in ("base", "later", "latest"):  # every job is free again
        assert c.post(f"/jobs/{name}/qa", json={}).status_code == 200


def test_a_root_used_as_a_key_is_redacted_too(roots) -> None:  # type: ignore[no-untyped-def]
    from argus_survey.jobs import JobStore

    data, jobs = roots
    job = JobStore(jobs).open("j1", create=True)
    (job.dir / "a.txt").write_text("a product")
    job.add_product("thing", "a.txt", step="t", sources={str(data / "site" / "a.laz"): {"points": 1}})
    r = client(roots, False).get("/jobs/j1")
    assert str(data) not in r.text
    assert r.json()["products"]["thing"]["meta"]["sources"] == {"$SURVEY_DATA_DIR/site/a.laz": {"points": 1}}


def test_a_non_mapping_step_result_is_refused_not_coerced(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """``dict()`` turns a list of pairs into a mapping, so a step's bad return would leave as a valid ``done`` result.

    Only a real mapping has a wire form; anything else is an error the client can see, not its repr.
    """
    from argus_survey import qa as qa_mod
    from argus_survey.jobs import JobStore

    JobStore(roots[1]).open("j1", create=True)
    c = client(roots, True)

    def posted(value: object) -> tuple[str, dict]:  # type: ignore[type-arg]
        monkeypatch.setattr(qa_mod, "qa", lambda job, **_kw: value)  # type: ignore[no-untyped-def]
        return sse(c.post("/jobs/j1/qa", json={}).text)[-1]

    event, done = posted({"density": 1})
    assert event == "done" and done["result"] == {"density": 1}

    for bad in ([("a", 1), ("b", 2)], ["ab", "cd"], [], None, 1, "nope"):
        event, body = posted(bad)
        assert event == "error", bad
        assert body["message"] == f"internal error: TypeError: step result has no wire form: {type(bad).__name__}"
        assert "result" not in body


@pytest.mark.parametrize(
    ("value", "why"),
    [
        (Path("/data/in/a.laz"), "PosixPath is not JSON serializable"),
        (datetime(2027, 1, 2, tzinfo=UTC), "datetime is not JSON serializable"),
        (b"ab", "bytes is not JSON serializable"),
        (float("nan"), "not JSON compliant"),
    ],
)
def test_a_mapping_with_a_non_json_value_is_refused(roots, monkeypatch, value: object, why: str) -> None:  # type: ignore[no-untyped-def]
    """A mapping is a wire result only if everything in it is JSON, at any depth."""
    from argus_survey import qa as qa_mod
    from argus_survey.jobs import JobStore

    JobStore(roots[1]).open("j1", create=True)
    monkeypatch.setattr(qa_mod, "qa", lambda job, **_kw: {"nested": [{"v": value}]})
    event, body = sse(client(roots, True).post("/jobs/j1/qa", json={}).text)[-1]
    assert event == "error"
    assert body["message"].startswith("internal error: TypeError: step 'qa' result has no wire form: ")
    assert why in body["message"]


def test_done_carries_a_wire_result_for_run_and_report(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """`run` returns a Job and `report` a Path; neither may reach a client as a repr or a host path."""
    from argus_survey import pipeline
    from argus_survey import report as report_mod
    from argus_survey.models import JobDigest

    def fake_run(job, _inputs, **_kw):  # type: ignore[no-untyped-def]
        with job.step("report"):
            job.path("report.html").write_text("<p>ok</p>", encoding="utf-8")
            job.add_product("report", "report.html", step="report")
        return job

    monkeypatch.setattr(pipeline, "run_all", fake_run)
    monkeypatch.setattr(report_mod, "report", lambda job: job.path("report.html"))
    c = client(roots, True)
    event, done = sse(c.post("/jobs/j1/run", json={"inputs": ["site/a.laz"]}).text)[-1]
    assert event == "done"
    row = JobDigest.model_validate(done["result"])
    assert (row.job_id, row.steps_done, row.products) == ("j1", ["report"], ["report"])

    event, done = sse(c.post("/jobs/j1/report", json={}).text)[-1]
    assert event == "done" and done["result"] == {"path": "report.html"}


def test_a_step_result_outside_the_job_dir_is_refused_by_name(roots, tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A file a client can't fetch from the job is an error that names the step, whether the path or a link leads out."""
    from argus_survey import report as report_mod
    from argus_survey.jobs import JobStore

    job = JobStore(roots[1]).open("j1", create=True)
    job.path("report.html").write_text("<p>ok</p>", encoding="utf-8")
    (job.dir / "linked.laz").symlink_to(tmp_path / "secret.laz")
    alias = tmp_path / "alias"
    alias.symlink_to(job.dir, target_is_directory=True)
    c = client(roots, True)

    def posted(path: Path) -> tuple[str, dict]:  # type: ignore[type-arg]
        monkeypatch.setattr(report_mod, "report", lambda _job: path)
        return sse(c.post("/jobs/j1/report", json={}).text)[-1]

    for bad in (tmp_path / "secret.laz", job.dir / ".." / ".." / "secret.laz", job.dir / "linked.laz"):
        event, body = posted(bad)
        assert event == "error", bad
        assert body["message"] == f"step 'report' returned a file outside its job directory: {bad.name!r}"

    event, done = posted(alias / "report.html")  # the same file by another route is still the job's
    assert event == "done" and done["result"] == {"path": "report.html"}


def test_health_tells_the_view_cache_from_processing(roots, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    """`read_only` says no steps run; a map view is still built and cached, and health must say so."""
    from argus_survey import overlays
    from argus_survey.jobs import JobStore

    job = JobStore(roots[1]).open("j1", create=True)
    job.path("contours.geojson").write_text("{}", encoding="utf-8")
    job.add_product("contours_geojson", "contours.geojson", step="contours")
    monkeypatch.setattr(overlays, "run", lambda argv, **_kw: Path(argv[-2]).write_text("{}"))
    for allow in (False, True):
        health = client(roots, allow).get("/health").json()
        assert health["capabilities"] == {"process": allow, "web_view_cache": True}
        assert health["read_only"] is (not allow)
    c = client(roots, False)
    assert c.post("/jobs/j1/qa", json={}).status_code == 403
    assert c.get("/jobs/j1/web/contours_geojson").status_code == 200
    assert list(job.path(".web").iterdir())  # what web_view_cache: true announces


_READS = ("/", "/health", "/doctor", "/inputs", "/jobs", "/jobs/x", "/jobs/x/report", "/openapi.json")


def test_a_rebound_host_reads_nothing(roots: tuple[Path, Path]) -> None:
    """A page on a DNS name rebound to survey carries that name as Host: every read is refused, not only writes."""
    data, jobs = roots
    app = create_app(data_dir=data, jobs_dir=jobs, cors=True, trusted_hosts=["listed.example"])
    client = TestClient(app)
    for host in ("evil.example:8107", "survey.evil.example", ""):
        for path in _READS:
            resp = client.get(path, headers={"Host": host, "Origin": "http://localhost:3000"})
            assert (resp.status_code, resp.json()) == (403, {"detail": "untrusted Host"}), (host, path)
            # CORS stays outermost, so a UI can read why it was refused.
            assert resp.headers["access-control-allow-origin"] == "http://localhost:3000"
    for host in ("127.0.0.1:1", "[::1]:1", "localhost", "survey", "argus-survey:1", "listed.example"):
        assert client.get("/health", headers={"Host": host}).status_code == 200, host


def test_a_rebound_host_starts_no_processing(roots: tuple[Path, Path]) -> None:
    refused = client(roots, allow=True).post("/jobs/x/ingest", json={}, headers={"Host": "evil.example"})
    assert (refused.status_code, refused.json()) == (403, {"detail": "untrusted Host"})
    assert not (roots[1] / "x").exists()  # refused before the job is created


def test_trusted_hosts_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARGUS_SURVEY_TRUSTED_HOSTS", "survey.lan, ")
    assert config.trusted_hosts() == ["survey.lan"] and config.trusted_hosts([" a "]) == ["a"]


def test_another_sites_page_starts_no_processing(roots: tuple[Path, Path]) -> None:
    """A POST with no body needs no CORS preflight, so a page the operator visits could start a step on loopback."""
    ui = "http://ui.example:3107"

    def post(c: TestClient, **headers: str) -> int:
        # 404 (unknown step) means the request got past the guards to the route.
        return c.post("/jobs/j1/bogus", headers=headers).status_code

    c = client(roots, True, cors=True, cors_origins=[ui])
    assert post(c) == 404  # curl and the CLI send no Origin
    assert post(c, Origin=ui) == 404
    for host in ("127.0.0.1:8107", "localhost:8107", "survey:8107"):
        assert post(c, Host=host, Origin=f"http://{host}") == 404, host
    for origin in ("https://evil.example", "null", "http://127.0.0.1:9999"):
        assert post(c, Host="127.0.0.1:8107", Origin=origin) == 403, origin

    # A listed origin counts only with CORS on, and "*" opens reads, never writes.
    assert post(client(roots, True, cors_origins=[ui]), Origin=ui) == 403
    assert post(client(roots, True, cors=True, cors_origins=["*"]), Origin="https://evil.example") == 403
