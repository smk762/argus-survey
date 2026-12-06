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
    cited, missing = 0, []
    for row in table.splitlines():
        if not row.startswith("| ") or row.startswith("| Never"):
            continue
        module = None
        for mod, name in re.findall(r"`(test_\w+)?::(\w+|\*)`", row):
            module = mod or module
            path = ROOT / "tests" / f"{module}.py"
            cited += 1
            if not path.is_file() or (name != "*" and not re.search(rf"^def {name}\(", path.read_text(), re.M)):
                missing.append(f"{module}::{name}")
    assert cited > 20 and not missing, f"INVARIANTS.md cites tests that don't exist: {missing}"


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
