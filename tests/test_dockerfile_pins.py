"""Every file the image build downloads is pinned by hash: micromamba here, the grids by env/proj-grids.sha256."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOCKERFILE = Path(__file__).parent.parent / "Dockerfile"
LOCK_SH = DOCKERFILE.parent / "env" / "lock.sh"
SHA = "e" * 64

# A download piped into any tar (`| tar`, `|tar`, `| /usr/bin/tar`, `| bsdtar`, `| command tar`): never checked.
TAR_PIPE = re.compile(r"\|\s*(?:command\s+)?\S*tar\b")


def code(script: str) -> str:
    """*script* without its comment lines, so a commented-out check or extract counts for nothing."""
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


def unverified_download_problems(script: str, sha: str, path: str) -> list[str]:
    """What's wrong with how *script* fetches *path*: it must be downloaded, sha256-checked, then unpacked."""
    text = code(script)
    p = re.escape(path)
    download = re.search(rf"\bcurl\b[^\n]*\s-o\s+{p}(?:\s|$)", text, re.M)
    check = re.search(rf"""\becho\s+["']{re.escape(sha)}\s+{p}["']\s*\|\s*sha256sum\s+-c\b""", text)
    unpack = re.search(rf"\btar\s+-x\S*\s+{p}(?:\s|$)", text, re.M)
    problems = [] if download else [f"no download to {path}"]
    if not check:
        problems.append(f"no sha256sum -c of {path} against {sha}")
    if not unpack:
        problems.append(f"no tar -x of {path}")
    if download and check and unpack and not download.start() < check.start() < unpack.start():
        problems.append("not download → verify → extract, in that order")
    if TAR_PIPE.search(text):
        problems.append("a download is piped straight into tar")
    return problems


def test_micromamba_is_checked_before_it_is_unpacked() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(r"^ARG MICROMAMBA_SHA256=([0-9a-f]{64})$", text, re.M), (
        "the micromamba package has a pinned sha256"
    )
    assert "https://micro.mamba.pm" not in text, "fetch the pinned conda-forge package, not a redirecting API"
    assert unverified_download_problems(text, "${MICROMAMBA_SHA256}", "/tmp/micromamba.tar.bz2") == []


def test_the_lock_script_uses_the_same_pinned_micromamba() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    sha = re.search(r"^ARG MICROMAMBA_SHA256=([0-9a-f]{64})$", text, re.M)
    pkg = re.search(r"^ARG MICROMAMBA_PKG=(\S+)$", text, re.M)
    assert sha and pkg
    lock_sh = LOCK_SH.read_text(encoding="utf-8")
    assert re.search(rf"\bcurl\b[^\n]*/{re.escape(pkg.group(1))}\b", code(lock_sh)), "lock.sh fetches another package"
    assert unverified_download_problems(lock_sh, sha.group(1), "/tmp/mm.tar.bz2") == []


def test_the_lock_export_fails_instead_of_writing_a_partial_lock() -> None:
    """`micromamba env export | grep` reports grep's status unless pipefail is on; write a temp file, then move it."""
    lock_sh = code(LOCK_SH.read_text(encoding="utf-8"))
    assert re.search(r"\bbash\s+-eo\s+pipefail\s+-c\b", lock_sh), "the container script runs without pipefail"
    assert re.search(r">\s*geo-linux-64\.lock\.tmp\b", lock_sh), "the export is written straight over the lock"
    assert "mv geo-linux-64.lock.tmp geo-linux-64.lock" in lock_sh


GOOD = f"""curl -fsSL -o /tmp/x.tar.bz2 https://example/x.tar.bz2
echo "{SHA}  /tmp/x.tar.bz2" | sha256sum -c -
tar -xjf /tmp/x.tar.bz2 -C /usr/local bin/x
"""
DOWNLOAD, CHECK, UNPACK = GOOD.splitlines()


@pytest.mark.parametrize(
    ("script", "problem"),
    [
        (GOOD.replace('echo "', '# echo "'), "no sha256sum -c"),  # the check commented out
        (GOOD.replace(SHA, "f" * 64), "no sha256sum -c"),  # checked against another hash
        (f'{DOWNLOAD}\nSHA="{SHA}  /tmp/x.tar.bz2"\n{UNPACK}\n', "no sha256sum -c"),  # hash only mentioned
        (f"{DOWNLOAD}\n{UNPACK}\n{CHECK}\n", "in that order"),
        (GOOD + "curl -fsSL https://example/y |tar -xj\n", "piped straight into tar"),
        (GOOD + "curl -fsSL https://example/y | /usr/bin/tar -xj\n", "piped straight into tar"),
        (GOOD + "curl -fsSL https://example/y | bsdtar -xf -\n", "piped straight into tar"),
        (GOOD.replace("tar -xjf", "# tar -xjf"), "no tar -x"),
    ],
)
def test_the_pin_guard_reads_commands_not_text(script: str, problem: str) -> None:
    assert unverified_download_problems(GOOD, SHA, "/tmp/x.tar.bz2") == []
    assert any(problem in p for p in unverified_download_problems(script, SHA, "/tmp/x.tar.bz2"))
