from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from argus_survey.jobs import JobStore, is_safe_id, open_job
from argus_survey.models import CommandRecord, CrsRecord, CrsRef, JobSidecar, SurveyError


@pytest.mark.parametrize("good", ["site1", "a.b_c-d", "2026-10-31"])
def test_safe_ids(good: str) -> None:
    assert is_safe_id(good)


@pytest.mark.parametrize("bad", ["", ".", "..", "../x", "a/b", "-x", ".hidden", "a b", "a\x00", "site1\n", "x" * 129])
def test_unsafe_ids(bad: str) -> None:
    assert not is_safe_id(bad)


def test_store_create_open_list(tmp_path: Path) -> None:
    store = JobStore(tmp_path)
    with pytest.raises(SurveyError):
        store.open("site1")
    store.open("site1", create=True)
    assert (tmp_path / "site1" / "job.json").is_file()
    assert store.open("site1").id == "site1"
    assert [d.job_id for d in store.list()] == ["site1"]


def test_sidecar_roundtrip(tmp_path: Path) -> None:
    job = JobStore(tmp_path).open("x", create=True)
    job.sidecar.crs = CrsRecord(definition="EPSG:7850", name="MGA", horizontal=CrsRef(name="MGA", kind="ProjectedCRS"))
    job.save()
    again = JobSidecar.model_validate_json((tmp_path / "x" / "job.json").read_text())
    assert again.crs == job.sidecar.crs and again.schema_version == 1


def test_newer_sidecar_says_so(tmp_path: Path) -> None:
    """A job.json from a newer argus-survey names the unknown fields instead of dumping pydantic output."""
    JobStore(tmp_path).open("x", create=True)
    path = tmp_path / "x" / "job.json"
    data = json.loads(path.read_text())
    data.update(package_version="9.9.9", from_a_later_release=[])
    data["ground"] = None
    path.write_text(json.dumps(data))
    with pytest.raises(SurveyError, match=r"newer argus-survey \(9\.9\.9; .*\(from_a_later_release\)"):
        JobStore(tmp_path).open("x")
    data["created_at"] = "not a date"  # a genuinely broken file still says invalid
    path.write_text(json.dumps(data))
    with pytest.raises(SurveyError, match="invalid"):
        JobStore(tmp_path).open("x")


def test_product_hashing_and_missing(tmp_path: Path) -> None:
    job = JobStore(tmp_path).open("x", create=True)
    (job.dir / "a.txt").write_text("hello")
    p = job.add_product("thing", "a.txt", step="t")
    assert p.sha256 == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824" and p.size == 5
    assert job.product_path("thing") == job.dir / "a.txt"
    with pytest.raises(SurveyError, match="no 'other'"):
        job.product_path("other")
    with pytest.raises(SurveyError):
        job.add_product("x", "missing.tif", step="t")


@pytest.mark.parametrize("name", ["../secret.txt", "a/../../secret.txt", "/etc/hostname", "link/secret.txt", ""])
def test_a_job_names_only_files_under_its_own_dir(tmp_path: Path, name: str) -> None:
    (tmp_path / "secret.txt").write_text("not a product")
    job = JobStore(tmp_path / "jobs").open("x", create=True)
    (job.dir / "link").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(SurveyError, match="not a file of this job"):
        job.path(name)
    assert job.path("tiles/a.tif") == job.dir / "tiles" / "a.tif"  # as written: not resolved, need not exist


def test_a_product_path_from_the_sidecar_cannot_leave_the_job(tmp_path: Path) -> None:
    """`job.json` names each product's file; an edited one must not get another file hashed, served or unlinked."""
    (tmp_path / "secret.txt").write_text("not a product")
    store = JobStore(tmp_path / "jobs")
    job = store.open("x", create=True)
    (job.dir / "a.txt").write_text("hello")
    job.add_product("thing", "a.txt", step="t")
    sidecar = job.dir / "job.json"
    sidecar.write_text(sidecar.read_text().replace('"a.txt"', '"../../secret.txt"'))
    with pytest.raises(SurveyError, match="not a file of this job"):
        store.open("x").product_path("thing")
    with pytest.raises(SurveyError, match="not a file of this job"):
        job.add_product("other", "../../secret.txt", step="t")


def test_height_steps_refuse_without_vertical(tmp_path: Path) -> None:
    job = JobStore(tmp_path).open("x", create=True)
    with pytest.raises(SurveyError, match="ingest"):
        job.require_crs("volume", height=True)
    job.sidecar.crs = CrsRecord(definition="EPSG:7850", name="MGA", horizontal=CrsRef(name="MGA", kind="ProjectedCRS"))
    job.require_crs("qa", height=False)
    with pytest.raises(SurveyError, match="assume-vertical"):
        job.require_crs("volume", height=True)


def test_step_records_timing(tmp_path: Path) -> None:
    job = JobStore(tmp_path).open("x", create=True)
    with job.step("qa"):
        pass
    assert "qa" in job.sidecar.timings and job.sidecar.steps_done == ["qa"]


def test_a_failed_step_emits_a_terminal_event_and_is_not_done(tmp_path: Path) -> None:
    """Every step "start" gets a terminal frame: "failed" when the body raises, which still propagates."""
    job = JobStore(tmp_path).open("x", create=True)
    events: list[tuple[str, dict]] = []
    job.listeners.append(lambda e, d: events.append((e, d)))
    with pytest.raises(SurveyError, match="boom"), job.step("qa"):
        raise SurveyError("boom")
    assert [d["state"] for e, d in events if e == "step"] == ["start", "failed"]
    assert "qa" not in job.sidecar.steps_done and "qa" not in job.sidecar.timings


def test_a_broken_listener_never_breaks_a_step(tmp_path: Path) -> None:
    """The handler that logs a listener's failure must not raise itself: the step, and its own error, carry on."""
    job = JobStore(tmp_path).open("x", create=True)

    def broken(_event: str, _data: dict) -> None:
        raise RuntimeError("the stream went away")

    job.listeners.append(broken)
    with job.step("qa"):
        job.warn("sparse")
    assert job.sidecar.steps_done == ["qa"]
    with pytest.raises(SurveyError, match="boom"), job.step("ground"):
        raise SurveyError("boom")


def test_command_events_arrive_in_index_order_across_threads(tmp_path: Path) -> None:
    """Parallel tiles record through one sink: a later command's frame never overtakes an earlier one's."""
    job = JobStore(tmp_path).open("x", create=True)
    seen: list[int] = []
    other: list[threading.Thread] = []

    def record(n: int) -> CommandRecord:
        return CommandRecord(
            step="t", tool="pdal", argv=[str(n)], started_at=datetime.now(UTC), seconds=0, returncode=0
        )

    def listener(event: str, data: dict) -> None:
        if data["index"] == 1:  # while command 1's frame is being sent, another tile records command 2
            other.append(threading.Thread(target=job.sink, args=(record(2),)))
            other[0].start()
            other[0].join(timeout=0.5)
        seen.append(data["index"])

    job.listeners.append(listener)
    job.sink(record(1))
    other[0].join(timeout=5)
    assert seen == [1, 2]
    assert [c.argv for c in job.sidecar.commands] == [["1"], ["2"]]


def test_open_job_job_or_out(tmp_path: Path) -> None:
    with pytest.raises(SurveyError, match="exactly one"):
        open_job(None, None, jobs_root=tmp_path)
    j = open_job(None, tmp_path / "out1", jobs_root=tmp_path / "unused", create=True)
    assert j.id == "out1" and j.dir == (tmp_path / "out1").resolve()


def test_non_utf8_sidecar_is_a_survey_error(tmp_path: Path) -> None:
    JobStore(tmp_path).open("x", create=True)
    (tmp_path / "x" / "job.json").write_bytes(b'{"job_id": "\xff\xfe"}')
    with pytest.raises(SurveyError, match="not UTF-8"):
        JobStore(tmp_path).open("x")
    assert JobStore(tmp_path).list() == []  # skipped, not a crash


def test_concurrent_saves_and_warnings(tmp_path: Path) -> None:
    """Threads saving one job never share a temp file, never lose the sidecar, never duplicate a warning."""
    import threading

    job = JobStore(tmp_path).open("x", create=True)
    (job.dir / "a.txt").write_text("hello")
    errors: list[BaseException] = []

    def work(i: int) -> None:
        try:
            for n in range(20):
                job.warn("same warning")
                job.warn(f"w{i}-{n}")
                job.add_product(f"p{i}-{n}", "a.txt", step="t")
                job.save()
        except BaseException as exc:  # pragma: no cover - the assertion reports it
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    again = JobStore(tmp_path).open("x")
    assert again.sidecar.warnings.count("same warning") == 1
    assert len(again.sidecar.warnings) == 1 + 6 * 20 and len(again.sidecar.products) == 6 * 20
    assert not list(job.dir.glob("*.tmp"))
