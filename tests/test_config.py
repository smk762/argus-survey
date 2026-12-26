from __future__ import annotations

import re
from pathlib import Path

import pytest

from argus_survey import config, declared
from argus_survey.models import SurveyError


def test_resolve_under_root_joins_relative(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    assert config.resolve_under_root(tmp_path, "a/site.laz") == (tmp_path / "a" / "site.laz").resolve()


@pytest.mark.parametrize("bad", ["../etc/passwd", "a/../../x", "/etc/passwd", "", "a\x00b"])
def test_resolve_under_root_refuses_escape(tmp_path: Path, bad: str) -> None:
    with pytest.raises(SurveyError):
        config.resolve_under_root(tmp_path, bad)


def test_resolve_under_root_refuses_symlink_out(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(tmp_path)
    with pytest.raises(SurveyError):
        config.resolve_under_root(root, "link/secret")


def test_resolve_under_root_accepts_absolute_inside(tmp_path: Path) -> None:
    inside = tmp_path / "x.laz"
    assert config.resolve_under_root(tmp_path, str(inside)) == inside.resolve()


@pytest.mark.parametrize(("value", "expected"), [("1", True), ("yes", True), ("ON", True), ("0", False), ("", False)])
def test_process_allowed(monkeypatch: pytest.MonkeyPatch, value: str, expected: bool) -> None:
    monkeypatch.setenv(config.ENV_ALLOW_PROCESS, value)
    assert config.process_allowed() is expected


def test_process_allowed_unset_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(config.ENV_ALLOW_PROCESS, raising=False)
    assert config.process_allowed() is False


DOCKERFILE = Path(__file__).parent.parent / "Dockerfile"


def image_env() -> dict[str, str]:
    """The ``ARGUS_SURVEY_*`` / ``SURVEY_*`` variables the image sets."""
    text = DOCKERFILE.read_text(encoding="utf-8").replace("\\\n", " ")
    env = " ".join(re.findall(r"^ENV (.+)$", text, re.MULTILINE))
    return dict(re.findall(r"\b((?:ARGUS_)?SURVEY_\w+)=(\S+)", env))


@pytest.fixture()
def in_image(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for s in (declared.DATA_DIR, declared.JOBS_DIR):
        for name in (s.name, *s.aliases):
            monkeypatch.delenv(name, raising=False)
    for name, value in image_env().items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def test_the_image_defaults_to_the_mount_points(in_image: pytest.MonkeyPatch) -> None:
    assert (config.data_dir(), config.jobs_dir()) == (Path("/data/in"), Path("/data/jobs"))


@pytest.mark.parametrize("prefix", ["ARGUS_SURVEY", "SURVEY"])
def test_a_directory_given_under_either_name_wins_over_the_images_default(
    in_image: pytest.MonkeyPatch, prefix: str
) -> None:
    """`docker run -e SURVEY_JOBS_DIR=…` from before the rename must not fall back to a directory in the container."""
    in_image.setenv(f"{prefix}_DATA_DIR", "/mnt/in")
    in_image.setenv(f"{prefix}_JOBS_DIR", "/mnt/jobs")
    assert (config.data_dir(), config.jobs_dir()) == (Path("/mnt/in"), Path("/mnt/jobs"))
