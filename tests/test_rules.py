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


ALLOWED_RUNTIME = {"argus-cortex", "pydantic", "structlog", "typer", "rich", "fastapi", "uvicorn"}
# Matched against a whole file: a call may be wrapped over several lines, and its argument may hold a call of its own.
JOB_PATH_WRITE = re.compile(r"job\.path\((?:[^()]|\([^()]*\))*\)\s*\.\s*(?:write_text|write_bytes)\s*\(")


def _requirement_name(req: str) -> str:
    return re.split(r"[<>=!~(\[;\s]", req, maxsplit=1)[0].strip().lower()


@pytest.mark.parametrize("requirement", ["foo!=1.0", "foo~=1.0", "foo(>=1.0)", "foo; python_version < '3.13'"])
def test_requirement_name_stops_at_every_specifier_start(requirement: str) -> None:
    assert _requirement_name(requirement) == "foo"


def test_pip_dependencies_stay_on_the_allowed_list() -> None:
    """CLAUDE.md: ask before adding a pip dependency beyond this list (or a network fetch in the server)."""
    proj = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    names = {_requirement_name(r) for r in proj["project"]["dependencies"]}
    for extra, reqs in proj["project"].get("optional-dependencies", {}).items():
        if extra == "dev":
            continue
        names.update(_requirement_name(r) for r in reqs)
    extra = names - ALLOWED_RUNTIME
    assert not extra, f"undeclared pip dependencies: {sorted(extra)}"


def in_place_writes(source: str) -> list[int]:
    """The line each product-path (``job.path(...)``) write starts on.

    This check intentionally does not flag writes to unrelated objects: the invariant
    is specifically about job products, which must use ``write_atomic``.
    """
    return [source.count("\n", 0, m.start()) + 1 for m in JOB_PATH_WRITE.finditer(source)]


@pytest.mark.parametrize(
    "call",
    [
        'job.path("report.html").write_text(html)',
        'job.path(\n    "report.html"\n).write_text(html)',
        'job.path("report.html").write_bytes(\n    data\n)',
        '(\n    job.path("report.html")\n    .write_text(html)\n)',
        "job.path(name_of(kind)).write_text(html)",
    ],
)
def test_an_in_place_write_is_found_however_it_is_wrapped(call: str) -> None:
    line = 2 + call[: call.index("job.path")].count("\n")
    assert in_place_writes(f"x = 1\n{call}\n") == [line]


def test_reads_and_atomic_writes_are_not_in_place_writes() -> None:
    assert in_place_writes('write_atomic(job.path("a.json"), text)\njob.path("a.json").read_text()') == []


def test_writes_to_unrelated_objects_are_outside_product_rule() -> None:
    """Only writes to ``job.path(...)`` products are in this rule's scope."""
    assert in_place_writes('log.write_text("")') == []


def test_job_products_are_not_written_in_place() -> None:
    """A crash or full disk must not leave a half-written report at the product path (cortex write_atomic)."""
    hits = [
        f"{p.relative_to(ROOT)}:{line}"
        for p in sorted((ROOT / "src").rglob("*.py"))
        for line in in_place_writes(p.read_text(encoding="utf-8"))
    ]
    assert not hits, f"job.path(...).write_text/bytes (use write_atomic): {hits}"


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


def workflow_files(root: Path) -> list[Path]:
    """Every file GitHub Actions loads as a workflow: `.yml` and `.yaml` alike."""
    return sorted(p for p in (root / ".github" / "workflows").iterdir() if p.suffix in {".yml", ".yaml"})


def bare(workflow: str) -> str:
    """*workflow* with quotes taken off single-word keys and values, and blanks off a key's end: to YAML `"write"`,
    `'write'` and `write` are one, and so are `contents : write` and `contents: write`."""
    text = re.sub(r"""(["'])([\w-]+)\1(?=[ \t]*(?:[:,}\]#]|$))""", r"\2", workflow, flags=re.M)
    return re.sub(r"^([ \t]*(?:- +)?[\w-]+)[ \t]+:(?=\s|$)", r"\1:", text, flags=re.M)


def top_level_permission_problems(text: str) -> list[str]:
    """Why a workflow's top-level `permissions:` isn't least privilege: missing, `*-all`, or any write scope.

    Without the block the token gets the repository default, which can be read-write; a job that needs a write
    scope (an OIDC token, packages, contents) asks for it in its own `permissions:`.
    """
    # a comment may sit at any column, column 0 included, without ending the block it is in
    text = re.sub(r"^[ \t]*#[^\n]*(?:\n|\Z)", "", bare(text), flags=re.M)
    # the value: the rest of the line, and the indented or blank lines after it
    top = re.search(r"^permissions:([^\n]*\n?(?:[ \t]+[^\n]*\n?|[ \t]*\n)*)", text, re.M)
    if not top:
        return ["no top-level permissions block"]
    value, end = top.group(1), top.end(1)
    if "{" in value and "}" not in value:
        extra: list[str] = []
        for line in text[end:].splitlines(True):
            extra.append(line)
            if "}" in line:
                break
        value += "".join(extra)
    value = re.sub(r"(?:^|(?<=\s))#[^\n]*", "", value, flags=re.M).strip()
    scopes = re.findall(
        r"""["']?([\w-]+)["']?\s*:\s*(?:!!\w+\s+)?["']?([\w-]+)""", value
    )  # a block map, a `{...}` flow map, `!!str write`
    if not scopes and value and not re.fullmatch(r"\{\s*\}?", value):
        return [f"top-level permissions: {value}"]  # `write-all`, `read-all`, or nothing this can read
    problems = [f"top-level {scope}: write" for scope, access in scopes if access == "write"]
    if not problems and re.search(r"\bwrite\b", value):
        return [f"top-level permissions: {value}"]
    return problems


def test_workflows_declare_least_privilege_permissions() -> None:
    """Every workflow is read-only at the top level; write scopes are granted per job."""
    files = workflow_files(ROOT)
    assert files, "found no workflows; did the glob break?"
    bad = {p.name: probs for p in files if (probs := top_level_permission_problems(p.read_text(encoding="utf-8")))}
    assert not bad, f"workflows whose top-level token isn't least privilege: {bad}"


def test_the_permissions_guard_reads_every_workflow_and_its_scopes(tmp_path: Path) -> None:
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    for name in ("a.yml", "b.yaml", "notes.md"):
        (tmp_path / ".github" / "workflows" / name).write_text("on: push\n", encoding="utf-8")
    assert [p.name for p in workflow_files(tmp_path)] == ["a.yml", "b.yaml"]
    job_scoped = "permissions:\n  contents: read\n\njobs:\n  x:\n    permissions:\n      id-token: write\n"
    assert top_level_permission_problems(job_scoped) == []
    assert top_level_permission_problems("permissions: {}\njobs: {}\n") == []
    assert top_level_permission_problems("on: push\njobs: {}\n") == ["no top-level permissions block"]
    assert top_level_permission_problems("permissions: write-all\n") == ["top-level permissions: write-all"]
    assert top_level_permission_problems("permissions: read-all  # all of it\n") == ["top-level permissions: read-all"]
    two = "permissions:\n  contents: read\n  # OIDC\n  id-token: write\n  packages: write\njobs: {}\n"
    assert top_level_permission_problems(two) == ["top-level id-token: write", "top-level packages: write"]


def test_the_permissions_guard_catches_quoted_write_scopes() -> None:
    assert top_level_permission_problems('permissions: { "id-token": write, contents: read }\njobs: {}\n') == [
        "top-level id-token: write"
    ]
    assert top_level_permission_problems("permissions:\n  contents: read\n  'id-token': 'write'\njobs: {}\n") == [
        "top-level id-token: write"
    ]


def step_inputs(step: str) -> str:
    """The body of *step*'s `with:` mapping: the lines indented past its `with:` key, or a `with: {…}` flow map.

    A key of the same name under `env:` or any other sibling is not an input: the action never sees it."""
    lines = step.splitlines()
    for i, line in enumerate(lines):
        flow = re.match(r"^[ \t]*(?:- )?with:[ \t]*\{([^}]*)\}", line)
        if flow:
            return "\n".join(f" {pair.strip()}" for pair in flow.group(1).split(","))
        key = re.match(r"^([ \t]*(?:- )?)with:[ \t]*(?:#.*)?$", line)
        if not key:
            continue
        body = []
        for child in lines[i + 1 :]:
            if not child.strip() or child.lstrip().startswith("#"):
                continue
            if len(child) - len(child.lstrip()) <= len(key.group(1)):
                break  # the mapping ended
            body.append(child)
        return "\n".join(body)
    return ""


def pypi_publish_without_skip_existing(text: str) -> int:
    """How many `pypa/gh-action-pypi-publish` steps lack `skip-existing: true` in their `with:` block.

    A step is a whole list item, `- ` plus its more-indented (or blank) continuation lines, so `uses:` counts
    wherever it falls among the step's keys, not only as the first."""
    bad = 0
    text = bare(text)
    for step in re.finditer(r"^([ \t]*)- [^\n]*(?:\n(?:\1[ \t]+[^\n]*|[ \t]*(?=\n)))*", text, re.M):
        block = step.group(0)
        if not re.search(r"^[ \t]*(?:- )?uses:\s*['\"]?pypa/gh-action-pypi-publish@", block, re.M):
            continue
        if not re.search(r"^\s+skip-existing:\s*true\b", step_inputs(block), re.M):
            bad += 1
    return bad


def test_a_rerun_release_can_get_past_pypi() -> None:
    """github-release needs publish-pypi's success; a re-run after a later job failed must not trip on PyPI's
    "file already exists", or the Release for that tag never appears."""
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert text.count("pypa/gh-action-pypi-publish@") == 2
    assert pypi_publish_without_skip_existing(text) == 0
    assert pypi_publish_without_skip_existing("      - uses: pypa/gh-action-pypi-publish@abc\n\n  next:\n") == 1
    named_first = "      - name: Publish to PyPI\n        uses: pypa/gh-action-pypi-publish@abc\n\n  next:\n"
    assert pypi_publish_without_skip_existing(named_first) == 1
    named_ok = (
        "      - name: Publish to PyPI\n        uses: pypa/gh-action-pypi-publish@abc\n"
        "        with:\n          skip-existing: true\n      - run: echo\n"
    )
    assert pypi_publish_without_skip_existing(named_ok) == 0
    split = (
        "      - name: Publish\n        uses: pypa/gh-action-pypi-publish@abc\n"
        "      - name: Other\n        with:\n          skip-existing: true\n"
    )
    assert pypi_publish_without_skip_existing(split) == 1


def test_skip_existing_counts_only_as_an_input_of_the_step() -> None:
    """`skip-existing: true` anywhere else in the step (under `env:`, say) is ignored by the action."""
    publish = "      - name: Publish\n        uses: pypa/gh-action-pypi-publish@abc\n"
    under_env = publish + "        env:\n          skip-existing: true\n      - run: echo\n"
    assert pypi_publish_without_skip_existing(under_env) == 1
    env_then_with = publish + "        env:\n          skip-existing: true\n        with:\n          verbose: true\n"
    assert pypi_publish_without_skip_existing(env_then_with) == 1
    after_with = publish + "        with:\n          verbose: true\n        skip-existing: true\n"
    assert pypi_publish_without_skip_existing(after_with) == 1  # a sibling of `with:`, not inside it
    with_first = "      - with:\n          skip-existing: true\n        uses: pypa/gh-action-pypi-publish@abc\n"
    assert pypi_publish_without_skip_existing(with_first) == 0
    commented = publish + "        with:\n          # why\n          skip-existing: true  # a re-run\n"
    assert pypi_publish_without_skip_existing(commented) == 0
    assert pypi_publish_without_skip_existing(publish + "        with: {verbose: true, skip-existing: true}\n") == 0
    assert pypi_publish_without_skip_existing(publish + "        with: {verbose: true}\n") == 1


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


# A `uses:` that is a remote action or reusable workflow (not `./local`), and the ref after its `@`; quotes optional.
USES = re.compile(r"""^\s*(?:-\s*)?uses:\s*["']?([^\s#./"'][^\s#@"']*)@([^\s#"']+)""", re.M)


def unpinned_actions(workflow: str) -> list[str]:
    return [f"{action}@{ref}" for action, ref in USES.findall(bare(workflow)) if not re.fullmatch(r"[0-9a-f]{40}", ref)]


def action_files() -> list[Path]:
    """Every file GitHub reads `uses:` from: workflows and composite actions."""
    gh = ROOT / ".github"
    return sorted([*(gh / "workflows").glob("*.y*ml"), *(gh / "actions").glob("**/action.y*ml")])


def test_workflow_actions_are_pinned_to_commit_shas() -> None:
    """A tag or branch can be repointed by the action's owner; a full commit SHA can't (dependabot keeps it current)."""
    files = action_files()
    assert files, "no workflow files under .github/; did they move?"
    texts = {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in files}
    assert sum(len(USES.findall(t)) for t in texts.values()) > 0, "no `uses:` found; did the pattern break?"
    unpinned = {name: bad for name, t in texts.items() if (bad := unpinned_actions(t))}
    assert not unpinned, f"actions not pinned to a 40-character commit SHA: {unpinned}"


def test_the_pin_guard_sees_tags_and_branches() -> None:
    sha = "11d5960a326750d5838078e36cf38b85af677262"
    wf = f"""
      - uses: actions/checkout@v4
      - uses: pypa/gh-action-pypi-publish@release/v1
        uses: org/repo/.github/workflows/x.yml@main
      - uses: actions/checkout@{sha} # v4.4.0
      - uses: ./.github/actions/local
      - uses: "actions/setup-python@v5"
      - uses: 'actions/cache@{sha}'
    """
    assert unpinned_actions(wf) == [
        "actions/checkout@v4",
        "pypa/gh-action-pypi-publish@release/v1",
        "org/repo/.github/workflows/x.yml@main",
        "actions/setup-python@v5",
    ]


def cooldown_days(entry: str) -> int | None:
    """``default-days`` inside *entry*'s ``cooldown:`` block, whichever of the block's keys comes first.

    The block may be a flow mapping on the key's own line (``cooldown: {default-days: 7}``)."""
    lines = entry.splitlines()
    for i, line in enumerate(lines):
        flow = re.match(r"^[ \t-]*cooldown:[ \t]*\{([^}]*)\}", line)
        if flow:
            days = re.search(r"""(?:^|,)\s*["']?default-days["']?\s*:\s*(\d+)\s*(?:,|$)""", flow.group(1))
            return int(days.group(1)) if days else None
        key = re.match(r"^([ \t-]*)cooldown:[ \t]*(?:#.*)?$", line)
        if not key:
            continue
        own = None  # the column of the block's own keys: a `default-days` deeper than that belongs to another key
        for child in lines[i + 1 :]:
            if not child.strip() or child.lstrip().startswith("#"):
                continue
            column = len(child) - len(child.lstrip())
            if column <= len(key.group(1)):
                break  # the block ended
            own = column if own is None else own
            # the whole value: `7.5` or `30d` is not a number of days, and Dependabot refuses the file
            days = re.match(r"^\s*default-days:\s*(\d+)\s*(?:#.*)?$", child)
            if days and column == own:
                return int(days.group(1))
    return None


def dependabot_without_cooldown(text: str) -> list[str]:
    """The `updates:` entries without a cooldown of 7+ days, by ecosystem. An entry may start with any key."""
    text = text.replace("\r\n", "\n")  # `$` and `^` anchor on \n only: a CRLF file would show no `updates:` at all
    top = re.search(r"^updates:[ \t]*(?:#.*)?$", text, re.M)
    body = text[top.end() :] if top else ""
    first = re.search(r"^([ \t]*)-\s", body, re.M)
    if not first:
        return ["(no updates entries)"]
    bad = []
    for entry in re.split(rf"^(?={re.escape(first.group(1))}-\s)", body[first.start() :], flags=re.M):
        if not entry.strip():
            continue
        eco = re.search(r"^[ \t-]*package-ecosystem:\s*(\S+)", entry, re.M)
        days = cooldown_days(entry)
        if not (eco and days is not None and days >= 7):
            bad.append(eco.group(1) if eco else entry.strip().splitlines()[0])
    return bad


def test_dependabot_waits_a_week_for_new_releases() -> None:
    """A cooldown on every ecosystem: a freshly published (possibly hijacked) release isn't proposed straight away."""
    bad = dependabot_without_cooldown((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    assert not bad, f"dependabot entries without a cooldown of 7+ days: {bad}"


def test_the_cooldown_guard_reads_each_entry_on_its_own() -> None:
    text = """version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    cooldown:
      default-days: 7
  - directory: /
    package-ecosystem: pip
    ignore:
      - dependency-name: x
  - package-ecosystem: docker
    cooldown:
      default-days: 3
"""
    # pip has no cooldown at all; docker has one, but 3 days is under the 7-day floor
    assert dependabot_without_cooldown(text) == ["pip", "docker"]


def test_the_cooldown_guard_finds_default_days_among_other_keys() -> None:
    """Dependabot doesn't order a cooldown's keys: `default-days` after a comment or another key still counts."""
    text = """updates:
  - package-ecosystem: pip
    cooldown:
      # a week for anything new
      semver-major-days: 30
      include: ["*"]
      default-days: 7
    directory: /
  - package-ecosystem: docker
    cooldown:
      semver-major-days: 30
    default-days: 7
"""
    assert dependabot_without_cooldown(text) == ["docker"]  # docker's default-days is outside its cooldown block


def test_the_cooldown_guard_takes_only_the_blocks_own_whole_number() -> None:
    entry = "  - package-ecosystem: pip\n    cooldown:\n"
    assert cooldown_days(f"{entry}      default-days: 7  # a week\n") == 7
    for value in ("7.5", "30d", "7 days", "7-9"):
        assert cooldown_days(f"{entry}      default-days: {value}\n") is None, value
    nested = "      overrides:\n        default-days: 1\n"
    assert cooldown_days(entry + nested) is None  # another key's default-days, not the cooldown's
    assert cooldown_days(f"{entry}{nested}      default-days: 7\n") == 7


def test_the_cooldown_guard_reads_a_cooldown_that_starts_its_entry() -> None:
    """`- cooldown:` as an entry's first key: its block is indented past the dash, not past the key's own column."""
    text = """updates:
  - cooldown:
      default-days: 7
    package-ecosystem: pip
  - cooldown:
      default-days: 2
    package-ecosystem: docker
  - cooldown:
    default-days: 7
    package-ecosystem: npm
"""
    assert dependabot_without_cooldown(text) == ["docker", "npm"]  # npm's default-days is a sibling, not inside


def test_the_cooldown_guard_reads_a_file_with_crlf_line_endings() -> None:
    text = "version: 2\nupdates:\n  - package-ecosystem: pip\n    cooldown:\n      default-days: 7\n"
    text += "  - package-ecosystem: docker\n    cooldown:\n      default-days: 3\n"
    assert dependabot_without_cooldown(text) == ["docker"]
    assert dependabot_without_cooldown(text.replace("\n", "\r\n")) == ["docker"]


def test_the_cooldown_guard_reads_a_flow_style_cooldown() -> None:
    """`cooldown: {default-days: 7}` is the same block written on one line: not a missing cooldown."""
    text = """updates:
  - package-ecosystem: pip
    cooldown: {default-days: 7}
  - package-ecosystem: docker
    cooldown: { semver-major-days: 30, "default-days": 14 }  # quoted key, other keys first
  - package-ecosystem: npm
    cooldown: {default-days: 3}
  - package-ecosystem: cargo
    cooldown: {semver-major-days: 30}
  - package-ecosystem: gomod
    cooldown: {not-default-days: 7}
"""
    assert dependabot_without_cooldown(text) == ["npm", "cargo", "gomod"]


# Survey is a service: its UI is argus-sightline (docs/adr/0001-retire-the-built-in-viewer.md). The API answers with
# JSON, SSE and product files; the only HTML it returns is a product (report.html, served sandboxed) or FastAPI's /docs.
PAGE = re.compile(r"\bHTMLResponse\b|\bStaticFiles\b|\bJinja2Templates\b")


def served_pages(src: Path) -> list[str]:
    """HTML pages the package would serve: a page file in the package, or a route that answers with one."""
    pages = [str(p.relative_to(src)) for p in src.rglob("*") if p.suffix.lower() in {".html", ".htm"}]
    for py in src.rglob("*.py"):
        pages += [f"{py.relative_to(src)}: {m.group(0)}" for m in PAGE.finditer(py.read_text(encoding="utf-8"))]
    return pages


def test_the_service_serves_no_pages() -> None:
    assert served_pages(ROOT / "src") == []


def test_the_page_guard_sees_files_and_routes(tmp_path: Path) -> None:
    (tmp_path / "pkg" / "static").mkdir(parents=True)
    (tmp_path / "pkg" / "static" / "viewer.html").write_text("<!doctype html>", encoding="utf-8")
    (tmp_path / "pkg" / "app.py").write_text("return HTMLResponse(page)\napp.mount('/s', StaticFiles(directory=d))\n")
    (tmp_path / "pkg" / "report.py").write_text('out = "<!doctype html>"  # a product, written to a file\n')
    assert served_pages(tmp_path) == ["pkg/static/viewer.html", "pkg/app.py: HTMLResponse", "pkg/app.py: StaticFiles"]


@pytest.mark.parametrize(
    "scopes",
    [
        '  contents: "write"\n',
        "  contents: 'write'  # why\n",
        '  "contents": write\n',
        "# needed for release\n  contents: write\n",
        "  packages: read\n# needed for release\n\n  contents: write\n",
    ],
)
def test_the_permissions_guard_reads_quotes_and_comments_as_yaml_does(scopes: str) -> None:
    """A quoted `write` grants the same scope, and a comment at column 0 doesn't end the mapping it sits in."""
    assert top_level_permission_problems(f"permissions:\n{scopes}jobs: {{}}\n") == ["top-level contents: write"]
    assert top_level_permission_problems(f"permissions:\n{scopes.replace('write', 'read')}jobs: {{}}\n") == []


@pytest.mark.parametrize("value", ["true", '"true"', "'true'", '"true"  # a re-run'])
def test_a_quoted_skip_existing_is_still_set(value: str) -> None:
    """An action's inputs are strings: `skip-existing: "true"` is the same input as a bare `true`."""
    step = "      - uses: pypa/gh-action-pypi-publish@abc\n        with:\n          skip-existing: "
    assert pypi_publish_without_skip_existing(f"{step}{value}\n") == 0
    assert pypi_publish_without_skip_existing(f"{step}{value.replace('true', 'false')}\n") == 1


@pytest.mark.parametrize(
    "value",
    [
        "{contents: read}",
        "{ contents: read }  # why",
        '{contents: "read", packages: none}',
        "{\n  contents: read,\n}",
        "{  }",
        "\n  {contents: read}",
    ],
)
def test_a_flow_map_that_only_reads_is_least_privilege(value: str) -> None:
    assert top_level_permission_problems(f"permissions: {value}\njobs: {{}}\n") == []


@pytest.mark.parametrize(
    "value",
    [
        "{contents: write}",
        "{ packages: read, 'contents': \"write\" }  # why",
        "{contents : write}",
        "{\n  packages: read,\n  contents: write\n}",
        "\n  {contents: write}",
        "\n  contents : write",
        "\n  contents : 'write'",
        '\n  "contents" : "write"  # why',
        "{\ncontents: write\n}",
        "{\ncontents: !!str write\n}",
        "\n  contents: !!str write",
    ],
)
def test_a_write_scope_is_seen_however_the_map_is_written(value: str) -> None:
    text = f"permissions: {value}\njobs: {{}}\n"
    assert top_level_permission_problems(text) == ["top-level contents: write"]
    assert top_level_permission_problems(text.replace("permissions:", "permissions :")) == ["top-level contents: write"]


def test_the_action_guards_read_a_blank_before_the_colon() -> None:
    """`uses : x` is `uses: x` to YAML, so a step written that way is still checked."""
    assert unpinned_actions("      - uses : actions/checkout@v4\n") == ["actions/checkout@v4"]
    assert pypi_publish_without_skip_existing("      - uses : pypa/gh-action-pypi-publish@abc\n") == 1
