"""Repo-level must-nevers from INVARIANTS.md that no behaviour test can see: what is committed, locked and written."""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
needs_git = pytest.mark.skipif(
    shutil.which("git") is None or not (ROOT / ".git").exists(), reason="needs a git checkout"
)

# PDAL, GDAL and PROJ are called as CLIs from the conda-forge stack; Python bindings would bring a second GDAL/PROJ.
BANNED_PACKAGES = {"pdal", "gdal", "osgeo", "rasterio", "laspy", "pyproj", "fiona"}

# Stage types the package must never run: filters.reprojection lets PROJ pick an operation (a ballpark one when a
# geoid grid is missing), and writers.copc buffers the whole cloud (untwine builds the COPC out of core).
BANNED_STAGE = re.compile(r"""["']type["']\s*:\s*["'](filters\.reprojection|writers\.copc)["']""")


@needs_git
def test_no_binary_files_under_tests() -> None:
    """Fixtures are synthesised at test time or captured as text (tests/data): never a committed binary."""
    out = subprocess.run(["git", "ls-files", "-z", "tests"], cwd=ROOT, capture_output=True, check=True).stdout
    binary = []
    for name in filter(None, out.decode().split("\0")):
        data = (ROOT / name).read_bytes()
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            binary.append(name)
            continue
        if b"\0" in data:
            binary.append(name)
    assert not binary, f"binary files committed under tests/: {binary}"


def test_no_python_gis_bindings_in_the_lock() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    names = {p["name"].lower() for p in lock.get("package", [])}
    assert not names & BANNED_PACKAGES, f"uv.lock pulls in {sorted(names & BANNED_PACKAGES)}"


# Any spelling of a Python package install: pip, pip3, python -m pip, pipx, `uv pip install`, `uv add`, with flags
# anywhere ("pip --no-cache-dir install").
PIP_INSTALL = re.compile(r"\b(pip[0-9.]*|pipx|uv)\b.*\b(install|add)\b")


def pip_installed_gis_bindings(dockerfile: str) -> list[str]:
    """Shell commands in *dockerfile* that pip-install a banned package, read per logical instruction.

    A RUN usually continues over several lines ("RUN pip install \\" then the packages), so continuations are
    joined (comment lines inside one dropped, as Docker does) before each ``&&``/``;``-separated command is checked.
    """
    text = re.sub(r"(?m)^[ \t]*#.*\n", "", dockerfile.lower())
    text = re.sub(r"\\[ \t]*\n", " ", text)
    return [
        " ".join(command.split())
        for line in text.splitlines()
        for command in re.split(r"&&|\|\||;", line)
        if PIP_INSTALL.search(command) and any(re.search(rf"\b{p}\b", command) for p in BANNED_PACKAGES)
    ]


def test_no_pip_install_of_gis_bindings_in_the_image() -> None:
    hits = pip_installed_gis_bindings((ROOT / "Dockerfile").read_text(encoding="utf-8"))
    assert not hits, f"Dockerfile installs Python GIS bindings with pip: {hits}"


@pytest.mark.parametrize(
    "dockerfile",
    [
        "RUN pip install gdal\n",
        "RUN pip install --no-cache-dir \\\n    numpy \\\n    # bindings\n    GDAL pdal\n",  # continued, with a comment
        "RUN pip3 install pyproj\n",
        "RUN pip  install rasterio\n",
        "RUN pip --no-cache-dir install laspy\n",
        "RUN python3 -m pip install fiona\n",
        "RUN uv pip install --system pdal\n",
        "RUN apt-get update && uv add \\\n  rasterio\n",
    ],
)
def test_the_dockerfile_guard_sees_every_install_spelling(dockerfile: str) -> None:
    assert pip_installed_gis_bindings(dockerfile), dockerfile


def test_the_dockerfile_guard_ignores_other_commands() -> None:
    ok = "RUN apt-get install -y gdal-bin \\\n    && pip install \\\n    structlog\nRUN uv sync --locked\nENV GDAL_DATA=/x\n"
    assert pip_installed_gis_bindings(ok) == []


def test_no_banned_pdal_stages() -> None:
    hits = [
        f"{p.relative_to(ROOT)}: {m.group(1)}"
        for p in sorted((ROOT / "src").rglob("*.py"))
        for m in BANNED_STAGE.finditer(p.read_text(encoding="utf-8"))
    ]
    assert not hits, f"banned PDAL stages: {hits}"


def test_must_never_table_names_real_tests() -> None:
    """Every test INVARIANTS.md's table cites exists, so a rename can't leave a rule unchecked."""
    table = (ROOT / "INVARIANTS.md").read_text(encoding="utf-8")
    cited, missing, wildcards = 0, [], []
    for row in table.splitlines():
        if not row.startswith("| ") or row.startswith("| Never"):
            continue
        module = None
        # `module::*` would check only that the file exists, so every citation names its tests.
        wildcards += re.findall(r"`(?:test_\w+)?::\*`", row)
        for mod, name in re.findall(r"`(test_\w+)?::(\w+)`", row):
            module = mod or module
            path = ROOT / "tests" / f"{module}.py"
            cited += 1
            if not path.is_file() or not re.search(rf"^def {name}\(", path.read_text(), re.M):
                missing.append(f"{module}::{name}")
    assert not wildcards, f"INVARIANTS.md cites whole modules; name the tests instead: {wildcards}"
    assert cited > 20 and not missing, f"INVARIANTS.md cites tests that don't exist: {missing}"


def test_workflows_declare_least_privilege_permissions() -> None:
    """Without a top-level `permissions:` a workflow's token gets the repository default, which can be read-write."""
    bare = [
        p.name
        for p in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
        if not re.search(r"^permissions:", p.read_text(encoding="utf-8"), re.M)
    ]
    assert not bare, f"workflows without a top-level permissions block: {bare}"


def final_user(dockerfile: str) -> str | None:
    """The user of the image's last stage: its last USER instruction, or None (root) when it has none."""
    text = re.sub(r"\\[ \t]*\n", " ", dockerfile)
    user = None
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].upper() == "FROM":
            user = None  # each stage starts as root
        elif words[0].upper() == "USER" and len(words) > 1:
            user = words[1]
    return user


def is_root(user: str | None) -> bool:
    return user is None or user.split(":")[0] in {"root", "0"}


def test_the_image_does_not_run_as_root() -> None:
    user = final_user((ROOT / "Dockerfile").read_text(encoding="utf-8"))
    assert not is_root(user), f"the runtime stage's last USER is {user or 'unset (root)'}"


@pytest.mark.parametrize(
    ("dockerfile", "root"),
    [
        ("FROM a\nCMD x\n", True),
        ("FROM a\nUSER 1000\nFROM b\nCMD x\n", True),  # a USER in an earlier stage doesn't carry over
        ("FROM a\nUSER 1000:1000\nUSER root\n", True),
        ("FROM a\nUSER 0:0\n", True),
        ("FROM a\nUSER 1000:1000\nCMD x\n", False),
        ("FROM a\nUSER app\n", False),
    ],
)
def test_the_user_guard_reads_stages(dockerfile: str, root: bool) -> None:
    assert is_root(final_user(dockerfile)) is root


# A `uses:` that is a remote action or reusable workflow (not `./local`), and the ref after its `@`.
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#./][^\s#@]*)@(\S+)", re.M)


def unpinned_actions(workflow: str) -> list[str]:
    return [f"{action}@{ref}" for action, ref in USES.findall(workflow) if not re.fullmatch(r"[0-9a-f]{40}", ref)]


def test_workflow_actions_are_pinned_to_commit_shas() -> None:
    """A tag or branch can be repointed by the action's owner; a full commit SHA can't (dependabot keeps it current)."""
    unpinned = {
        p.name: bad
        for p in sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
        if (bad := unpinned_actions(p.read_text()))
    }
    assert not unpinned, f"actions not pinned to a 40-character commit SHA: {unpinned}"


def test_the_pin_guard_sees_tags_and_branches() -> None:
    sha = "11d5960a326750d5838078e36cf38b85af677262"
    wf = f"""
      - uses: actions/checkout@v4
      - uses: pypa/gh-action-pypi-publish@release/v1
        uses: org/repo/.github/workflows/x.yml@main
      - uses: actions/checkout@{sha} # v4.4.0
      - uses: ./.github/actions/local
    """
    assert unpinned_actions(wf) == [
        "actions/checkout@v4",
        "pypa/gh-action-pypi-publish@release/v1",
        "org/repo/.github/workflows/x.yml@main",
    ]


def test_dependabot_waits_a_week_for_new_releases() -> None:
    """A cooldown on every ecosystem: a freshly published (possibly hijacked) release isn't proposed straight away."""
    text = (ROOT / ".github" / "dependabot.yml").read_text()
    entries = re.split(r"^\s*-\s*package-ecosystem:", text, flags=re.M)[1:]
    assert entries, "no package-ecosystem entries in dependabot.yml"
    for entry in entries:
        days = re.search(r"^\s+cooldown:\s*\n\s+default-days:\s*(\d+)", entry, re.M)
        assert days and int(days.group(1)) >= 7, f"dependabot entry without a cooldown of 7+ days: {entry.split()[0]}"


# A <link href> or <script src> tag that loads from another origin.
EXTERNAL_TAG = re.compile(r"<(?:link|script)\b[^>]*\b(?:href|src)=\"https?://[^>]*>", re.S)


def test_viewer_cdn_tags_carry_subresource_integrity() -> None:
    """The viewer's CDN stylesheet and scripts are hash-pinned: a tampered CDN file is refused by the browser."""
    html = (ROOT / "src" / "argus_survey" / "server" / "static" / "viewer.html").read_text()
    tags = EXTERNAL_TAG.findall(html)
    assert tags, "found no CDN tags in viewer.html; did the pattern break?"
    bad = [
        t for t in tags if not re.search(r'\bintegrity="sha(?:384|512)-[A-Za-z0-9+/=]+"', t) or "crossorigin=" not in t
    ]
    assert not bad, f"CDN tags without integrity + crossorigin: {bad}"
