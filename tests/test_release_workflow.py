"""release.yml's own steps, run in a shell against throwaway repos and a stub docker, and the branch-rules triggers."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
RELEASE = WORKFLOWS / "release.yml"

needs_git = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")
needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def run_block(marker: str) -> str:
    """The dedented `run: |` script of the one release.yml step that contains *marker*."""
    steps = re.split(r"^(?=      - )", RELEASE.read_text(encoding="utf-8"), flags=re.M)
    found = [s for s in steps if marker in s]
    assert len(found) == 1, f"{len(found)} steps contain {marker!r}"
    block = re.search(r"^        run: \|\n((?:          [^\n]*\n|[ \t]*\n)+)", found[0], re.M)
    assert block, f"the step with {marker!r} has no run block"
    return re.sub(r"^ {10}", "", block.group(1), flags=re.M)


def bash(script: str, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """*script* as GitHub runs a `run:` step (`bash -e`)."""
    return subprocess.run(["bash", "-e", "-c", script], cwd=cwd, env=env, capture_output=True, text=True, check=False)


@needs_git
def test_only_a_commit_on_dev_or_main_is_released(tmp_path: Path) -> None:
    # no GIT_* of the caller's: run from a git hook, GIT_DIR would point these commands at the real repository
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GITHUB_REF_NAME": "v9.9.9"}
    for who in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{who}_NAME": "t", f"GIT_{who}_EMAIL": "t@example.invalid"}
    forge, runner = tmp_path / "forge", tmp_path / "runner"
    forge.mkdir()

    def git(cwd: Path, *args: str) -> None:
        subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, check=True)

    git(forge, "init", "-q", "-b", "dev")
    git(forge, "commit", "-q", "--allow-empty", "-m", "first")
    git(forge, "tag", "on-both")
    git(forge, "branch", "main")
    git(forge, "commit", "-q", "--allow-empty", "-m", "second")
    git(forge, "tag", "released")  # on dev, and on main through the release merge below
    git(forge, "checkout", "-q", "-b", "feature")
    git(forge, "commit", "-q", "--allow-empty", "-m", "not reviewed")
    git(forge, "tag", "on-feature")
    git(forge, "checkout", "-q", "main")
    git(forge, "merge", "-q", "--no-ff", "-m", "Release", "dev")
    git(forge, "tag", "-a", "-m", "annotated", "release-merge")  # main's own merge commit, which dev lacks
    git(forge, "checkout", "-q", "dev")
    git(forge, "commit", "-q", "--allow-empty", "-m", "third")
    git(forge, "tag", "only-on-dev")  # a release candidate, before the release PR
    git(tmp_path, "clone", "-q", str(forge), str(runner))
    script = run_block("merge-base --is-ancestor")
    allowed = dict.fromkeys(("on-both", "released", "release-merge", "only-on-dev"), True)
    for tag, ok in {**allowed, "on-feature": False}.items():
        git(runner, "checkout", "-q", tag)
        done = bash(script, runner, env)
        assert (done.returncode == 0) is ok, (tag, done.stdout, done.stderr)
    assert "::error::v9.9.9 is on neither dev nor main" in done.stdout


def workflow_jobs(text: str) -> dict[str, str]:
    """Each job of a workflow and its body. Fails on a line where a job should start that it can't read, so no job
    is ever folded into the one before it and left unchecked."""
    found = re.search(r"^jobs[ \t]*:[ \t]*(?:#[^\n]*)?\n((?:[ \t]+[^\n]*\n?|[ \t]*\n|#[^\n]*\n?)*)", text, re.M)
    assert found, "no `jobs:` block"
    first = re.search(r"^( +)[^\s#]", found.group(1), re.M)
    assert first, "`jobs:` has no jobs"
    jobs: dict[str, str] = {}
    name = ""
    for line in found.group(1).splitlines(keepends=True):
        if re.match(rf"{first.group(1)}[^\s#]", line):
            header = re.fullmatch(r"""\s+(["']?)([\w-]+)\1[ \t]*:[ \t]*(?:#.*)?\n?""", line)
            assert header, f"can't read the job header {line!r}"
            name = header.group(2)
            assert name not in jobs, f"job {name!r} appears twice"
            jobs[name] = ""
        elif name:
            jobs[name] += line
    return jobs


def job_needs(body: str) -> set[str]:
    """The jobs named by a job's own `needs:`: one name, a `[...]` list or a block list."""
    key = min((len(m) for m in re.findall(r"^( +)[^\s#]", body, re.M)), default=0)  # the job's own keys' indent
    found = re.search(
        rf"^ {{{key}}}needs[ \t]*:((?:[^\n]*\n?)(?:(?: {{{key + 1},}}| {{{key}}}-)[^\n]*\n?|\s*\n)*)", body, re.M
    )
    if not found:
        return set()
    return set(re.findall(r"[\w-]*\w[\w-]*", re.sub(r"(?:^|(?<=\s))#[^\n]*", "", found.group(1), flags=re.M)))


@pytest.mark.parametrize("header", ["publish:", "publish:  # to PyPI", '"publish":', "'publish' :"])
@pytest.mark.parametrize(
    ("needs", "names"),
    [
        ("", set()),
        ("    needs: build\n", {"build"}),
        ('    needs: "build"  # first\n', {"build"}),
        ("    needs: [build, test-install]  # both\n", {"build", "test-install"}),
        ("    needs:\n      - build\n      # and\n      - 'test-install'\n", {"build", "test-install"}),
        ("    needs:\n    - build\n", {"build"}),
        ("    steps:\n      - run: |\n          needs: build\n", set()),
    ],
)
def test_no_release_job_is_lost_to_its_spelling(header: str, needs: str, names: set[str]) -> None:
    text = f"on: push\njobs:\n  build:\n    needs: other\n# why\n  {header}\n    runs-on: x\n{needs}    if: always()\n"
    jobs = workflow_jobs(text)
    assert list(jobs) == ["build", "publish"]
    assert job_needs(jobs["build"]) == {"other"} and job_needs(jobs["publish"]) == names


def test_a_job_header_the_guard_cannot_read_fails_it() -> None:
    with pytest.raises(AssertionError, match="can't read the job header"):
        workflow_jobs("jobs:\n  build:\n    needs: x\n  publish: {runs-on: x}\n")


def test_every_release_job_waits_for_the_build() -> None:
    """The tag check is in `build`, first: a job that didn't need it could publish from an unreviewed commit."""
    bodies = workflow_jobs(RELEASE.read_text(encoding="utf-8"))
    needs = {name: job_needs(body) for name, body in bodies.items()}
    waits = {"build"}
    while more := {n for n, on in needs.items() if on & waits} - waits:
        waits |= more
    assert waits == set(bodies), f"release jobs that don't wait for build: {set(bodies) - waits}"
    build = bodies["build"]
    assert re.search(r"fetch-depth:\s*0\b", build), "the check needs the branches' history"
    assert build.index("merge-base --is-ancestor") < build.index("uv build")


@needs_bash
@pytest.mark.parametrize(("healthy", "logs"), [(True, True), (False, True), (True, False)])
def test_the_health_check_leaves_no_container(tmp_path: Path, healthy: bool, logs: bool) -> None:
    """The step run twice on one runner, as a retry on a kept machine does: `--name survey` must be free again."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    box = tmp_path / "container"
    tools = {
        "docker": f"""case "$1" in
  run) [ ! -e "{box}" ] || {{ echo "name survey is in use" >&2; exit 125; }}; touch "{box}" ;;
  rm) rm -f "{box}" ;;
  logs) exit {0 if logs else 1} ;;
esac""",
        "curl": "echo '{}'" if healthy else "exit 7",
        "jq": "echo 1.0",
        "sleep": ":",
        "uv": "exit 0" if healthy else "exit 1",
    }
    for name, body in tools.items():
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (stubs / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}", "IMAGE": "x", "WANT": "1.0"}
    script = run_block("docker run -d --name survey")
    for _ in range(2):
        done = bash(script, tmp_path, env)
        assert "in use" not in done.stderr
        assert (done.returncode == 0) is (healthy and logs), done.stderr
        assert not box.exists(), "the container outlives the step"


def test_the_branch_rules_run_again_when_a_pr_is_retargeted() -> None:
    """GitHub sends `edited`, not `synchronize`, when an open PR's base is changed to main."""
    text = (WORKFLOWS / "branch-rules.yml").read_text(encoding="utf-8")
    types = re.search(r"^  pull_request:\n    types: \[([^\]]*)\]", text, re.M)
    assert types and {t.strip() for t in types.group(1).split(",")} >= {"opened", "synchronize", "reopened", "edited"}
    assert re.search(r"^  push:\n    branches: \[main, dev\]", text, re.M)
    assert re.search(r"^    uses: smk762/argus-ci/\.github/workflows/branch-rules\.yml@[0-9a-f]{40}\b", text, re.M)
