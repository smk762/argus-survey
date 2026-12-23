"""What the workflows gate, which no behaviour test sees: main's history, the dist artifact and the pushed image."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "check-main-on-dev.sh"
CI = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE = ROOT / ".github" / "workflows" / "release.yml"

needs_git = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")


class Repo:
    """A throwaway repository with a `dev` branch, built commit by commit."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }
        self.git("init", "-q", "-b", "dev")
        self.commit("first", "a.txt", "one\n")

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", *args], cwd=self.path, env=self.env, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def commit(self, message: str, name: str, text: str) -> str:
        (self.path / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def check(self, main: str = "main") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(CHECK), main, "dev"], cwd=self.path, env=self.env, capture_output=True, text=True, check=False
        )


@needs_git
def test_main_may_fast_forward_to_dev_or_hold_a_release_merge(tmp_path: Path) -> None:
    repo = Repo(tmp_path)
    repo.git("branch", "main")
    assert repo.check().returncode == 0  # main is a dev commit
    repo.commit("second", "a.txt", "two\n")
    assert repo.check().returncode == 0  # main is behind dev
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Release", "dev")  # the release PR's merge commit: dev's tree
    done = repo.check()
    assert done.returncode == 0 and "1 commit(s) of its own" in done.stdout


@needs_git
def test_a_commit_dev_lacks_under_a_tip_that_matches_dev_is_refused(tmp_path: Path) -> None:
    """One push to main with an off-dev commit, then a commit that puts dev's tree back: the tip alone looks fine."""
    repo = Repo(tmp_path)
    repo.git("checkout", "-q", "-b", "main")
    stray = repo.commit("not from dev", "a.txt", "something dev never had\n")
    repo.commit("back to dev's content", "a.txt", "one\n")
    assert repo.git("rev-parse", "main^{tree}") == repo.git("rev-parse", "dev^{tree}")  # the tip's tree is on dev
    done = repo.check()
    assert done.returncode == 1
    assert f"::error::main has content dev lacks in {stray[:7]}" in done.stdout
    assert repo.check("main~1").returncode == 1  # and the stray commit as the tip, as before


def job(workflow: str, name: str) -> str:
    """The text of job *name*: its key line and every deeper-indented (or blank) line after it."""
    found = re.search(rf"^  {re.escape(name)}:\n(?:(?:    [^\n]*|[ \t]*)\n)*", workflow, re.M)
    assert found, f"no job {name!r}"
    return found.group(0)


def test_the_branches_job_checks_every_commit_main_has() -> None:
    branches = job(CI.read_text(encoding="utf-8"), "branches")
    assert "scripts/check-main-on-dev.sh HEAD origin/dev" in branches
    assert "HEAD^{tree}" not in branches, "the tip's tree alone is compared again"
    assert re.search(r"fetch-depth:\s*0\b", branches), "the check needs main's and dev's whole history"
    assert os.access(CHECK, os.X_OK), "the workflow runs the script directly"


def test_no_dist_artifact_from_a_main_commit_that_fails_the_branches_check() -> None:
    """`build` waits for `branches`; that job is skipped off main, so a skip must not skip the build."""
    build = job(CI.read_text(encoding="utf-8"), "build")
    needs = re.search(r"^    needs:\s*\[([^\]]*)\]", build, re.M)
    assert needs and {n.strip() for n in needs.group(1).split(",")} >= {"lint", "unit", "image-test", "branches"}
    condition = re.search(r"^    if:(.*?)^    steps:", build, re.M | re.S)
    assert condition, "a skipped `branches` (every push to dev) would skip the build"
    text = " ".join(condition.group(1).split())
    assert "needs.branches.result == 'success' || needs.branches.result == 'skipped'" in text
    for needed in ("lint", "unit", "image-test"):
        assert f"needs.{needed}.result == 'success'" in text, f"the build no longer waits for {needed} to pass"
    assert "always()" not in text and "!cancelled()" in text


def pushes_before_the_health_check(workflow: str) -> list[str]:
    """Steps of the publish-image job that can push before the image has answered /health, by name or action."""
    steps = re.split(r"^(?=      - )", job(workflow, "publish-image"), flags=re.M)[1:]
    checked = next((i for i, s in enumerate(steps) if "/health" in s and re.search(r"^\s+run:", s, re.M)), None)
    if checked is None:
        return ["(no /health check)"]
    early = []
    for step in steps[:checked]:
        lines = [line for line in step.splitlines() if not line.lstrip().startswith("#")]
        body = "\n".join(lines)
        if re.search(r"^\s+push:\s*(?!false\b)\S", body, re.M) or re.search(r"\bdocker\s+(?:image\s+)?push\b", body):
            label = re.search(r"^\s+(?:- )?(?:name|uses):\s*(.+)$", body, re.M)
            early.append(label.group(1).strip() if label else body.strip().splitlines()[0])
    return early


def test_the_image_is_pushed_only_after_it_reports_its_version() -> None:
    """A release image whose /health names the wrong version must not already be on GHCR, least of all as :latest."""
    text = RELEASE.read_text(encoding="utf-8")
    assert pushes_before_the_health_check(text) == []
    publish = job(text, "publish-image")
    assert len(re.findall(r"^\s+push:\s*true\b", publish, re.M)) == 1, "one step pushes, after the check"
    assert re.search(r"^\s+load:\s*true\b", publish, re.M), "the checked image is built into the runner's docker"
    assert "IMAGE: ghcr.io/" not in publish, "the check runs an image pulled from the registry"


def test_the_push_guard_reads_the_order_of_steps() -> None:
    late = """jobs:
  publish-image:
    steps:
      - name: Build
        uses: docker/build-push-action@abc
        with:
          load: true
          push: false
      - name: Check
        run: curl -fsS http://127.0.0.1:8107/health
      - name: Push
        uses: docker/build-push-action@abc
        with:
          push: true
"""
    assert pushes_before_the_health_check(late) == []
    early = late.replace("          push: false\n", "          push: true\n")
    assert pushes_before_the_health_check(early) == ["Build"]
    templated = late.replace("push: false", "push: ${{ github.event_name == 'push' }}")
    assert pushes_before_the_health_check(templated) == ["Build"]
    shell = late.replace("      - name: Check\n", "      - run: docker push ghcr.io/x/y:1\n      - name: Check\n")
    assert pushes_before_the_health_check(shell) == ["- run: docker push ghcr.io/x/y:1"]
    commented = late.replace("          push: false\n", "          # push: true\n")
    assert pushes_before_the_health_check(commented) == []
    assert pushes_before_the_health_check(late.replace("/health", "/ready")) == ["(no /health check)"]
