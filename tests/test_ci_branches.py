"""The CI ``branches`` gate: a PR into main is only this repo's own dev, never a fork's branch named dev."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CI = Path(__file__).parent.parent / ".github" / "workflows" / "ci.yml"


def _gate_script() -> str:
    """The run block of the step "main carries nothing dev lacks", dedented."""
    text = CI.read_text(encoding="utf-8")
    step = text[text.index("- name: main carries nothing dev lacks") :]
    m = re.search(r"\n(\s+)run: \|\n((?:\1  .*\n|\s*\n)+)", step)
    assert m, "the branches gate has a run block"
    indent = len(m.group(1)) + 2
    return "".join(line[indent:] + "\n" for line in m.group(2).splitlines())


def _pr(head_ref: str, head_repo: str) -> int:
    env = {
        **os.environ,
        "EVENT": "pull_request",
        "HEAD_REF": head_ref,
        "HEAD_REPO": head_repo,
        "REPO": "smk762/argus-survey",
    }
    return subprocess.run(["bash", "-c", _gate_script()], env=env, capture_output=True, check=False).returncode


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_release_pr_gate_requires_this_repos_dev() -> None:
    assert _pr("dev", "smk762/argus-survey") == 0
    assert _pr("dev", "someone/argus-survey") != 0  # a fork's own dev branch
    assert _pr("feature", "smk762/argus-survey") != 0
