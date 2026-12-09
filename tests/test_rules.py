"""Repo-level must-nevers from INVARIANTS.md that no behaviour test can see: what is committed, locked and written."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import shutil
import subprocess
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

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


def workflow_files(root: Path) -> list[Path]:
    """Every file GitHub Actions loads as a workflow: `.yml` and `.yaml` alike."""
    return sorted(p for p in (root / ".github" / "workflows").iterdir() if p.suffix in {".yml", ".yaml"})


def top_level_permission_problems(text: str) -> list[str]:
    """Why a workflow's top-level `permissions:` isn't least privilege: missing, `*-all`, or any write scope.

    Without the block the token gets the repository default, which can be read-write; a job that needs a write
    scope (an OIDC token, packages, contents) asks for it in its own `permissions:`.
    """
    top = re.search(r"^permissions:[ \t]*([^#\n]*)", text, re.M)
    if not top:
        return ["no top-level permissions block"]
    inline = top.group(1).strip()
    if inline:
        return [] if inline in {"{}", "{ }"} else [f"top-level permissions: {inline}"]
    scopes = re.match(r"(?:[ \t]+[^\n]*\n?|[ \t]*\n)*", text[top.end() + 1 :]).group(0)
    return [f"top-level {s}: write" for s in re.findall(r"^[ \t]+([\w-]+):\s*write\b", scopes, re.M)]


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


def pypi_publish_without_skip_existing(text: str) -> int:
    """How many `pypa/gh-action-pypi-publish` steps lack `skip-existing: true` in their `with:` block."""
    bad = 0
    for step in re.finditer(
        r"^([ \t]*)- uses: pypa/gh-action-pypi-publish@[^\n]*\n((?:\1[ \t]+[^\n]*\n?)*)", text, re.M
    ):
        if not re.search(r"^\s+skip-existing:\s*true\b", step.group(2), re.M):
            bad += 1
    return bad


def test_a_rerun_release_can_get_past_pypi() -> None:
    """github-release needs publish-pypi's success; a re-run after a later job failed must not trip on PyPI's
    "file already exists", or the Release for that tag never appears."""
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert text.count("pypa/gh-action-pypi-publish@") == 2
    assert pypi_publish_without_skip_existing(text) == 0
    assert pypi_publish_without_skip_existing("      - uses: pypa/gh-action-pypi-publish@abc\n\n  next:\n") == 1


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
    return [f"{action}@{ref}" for action, ref in USES.findall(workflow) if not re.fullmatch(r"[0-9a-f]{40}", ref)]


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
    """``default-days`` inside *entry*'s ``cooldown:`` block, whichever of the block's keys comes first."""
    lines = entry.splitlines()
    for i, line in enumerate(lines):
        key = re.match(r"^([ \t-]*)cooldown:[ \t]*(?:#.*)?$", line)
        if not key:
            continue
        for child in lines[i + 1 :]:
            if not child.strip() or child.lstrip().startswith("#"):
                continue
            if len(child) - len(child.lstrip()) <= len(key.group(1)):
                break  # the block ended
            days = re.match(r"^\s*default-days:\s*(\d+)", child)
            if days:
                return int(days.group(1))
    return None


def dependabot_without_cooldown(text: str) -> list[str]:
    """The `updates:` entries without a cooldown of 7+ days, by ecosystem. An entry may start with any key."""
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


class _ExternalTags(HTMLParser):
    """Each <link href> / <script src> that loads from another origin, with its parsed attributes."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[dict[str, str | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        url = a.get("href" if tag == "link" else "src") if tag in {"link", "script"} else None
        if url and is_external(url):
            self.tags.append(a)


def is_external(url: str) -> bool:
    """Whether a browser would load *url* from somewhere other than the page's own origin.

    Browsers trim surrounding whitespace and drop tabs and newlines inside a URL before parsing it, so
    ``" https://cdn/x"`` and ``"//cdn/x"`` (protocol-relative) both load from cdn; so does any other scheme.
    """
    parts = urlsplit(re.sub(r"[\t\n\r]", "", url.strip(" \t\n\r\f")))
    return bool(parts.scheme or parts.netloc)


SRI_BYTES = {"384": 48, "512": 64}


def sri_problems(html: str) -> tuple[int, list[str]]:
    """How many external tags there are, and those whose integrity isn't a real SHA-384/512 digest or lack crossorigin."""
    parser = _ExternalTags()
    parser.feed(html)
    bad = []
    for a in parser.tags:
        m = re.fullmatch(r"sha(384|512)-([A-Za-z0-9+/]+={0,2})", a.get("integrity") or "")
        try:
            ok = bool(m) and len(base64.b64decode(m.group(2), validate=True)) == SRI_BYTES[m.group(1)]  # type: ignore[union-attr]
        except binascii.Error:
            ok = False
        if not ok or "crossorigin" not in a:
            bad.append(str(a.get("href") or a.get("src")))
    return len(parser.tags), bad


def test_viewer_cdn_tags_carry_subresource_integrity() -> None:
    """The viewer's CDN stylesheet and scripts are hash-pinned: a tampered CDN file is refused by the browser.

    This checks each pin is a well-formed SHA-384/512 digest; that it matches the file is the browser's check at load
    time (a stale hash blocks the library and the viewer visibly fails), since the unit tests don't use the network.
    """
    html = (ROOT / "src" / "argus_survey" / "server" / "static" / "viewer.html").read_text(encoding="utf-8")
    found, bad = sri_problems(html)
    assert found, "found no CDN tags in viewer.html; did the parser break?"
    assert not bad, f"CDN tags without a valid integrity digest + crossorigin: {bad}"


def test_the_sri_guard_parses_attributes() -> None:
    good = "sha384-" + base64.b64encode(hashlib.sha384(b"x").digest()).decode()
    html = f"""
    <link rel="stylesheet" href="https://cdn.example/ok.css" integrity="{good}" crossorigin="anonymous">
    <script src='https://cdn.example/single.js'></script>
    <script src=https://cdn.example/bare.js></script>
    <script src="https://cdn.example/short.js" integrity="sha384-AAAA" crossorigin="anonymous"></script>
    <script src="https://cdn.example/data.js" data-integrity="{good}" data-crossorigin="anonymous"></script>
    <script src="https://cdn.example/nocors.js" integrity="{good}"></script>
    <script src="/local.js"></script>
    <script src="//cdn.example/protocol-relative.js"></script>
    <script src="  https://cdn.example/padded.js"></script>
    <link rel="stylesheet" href="ht	tps://cdn.example/tabbed.css">
    <script src="./also-local.js"></script>
    """
    assert sri_problems(html) == (
        9,
        [
            "https://cdn.example/single.js",
            "https://cdn.example/bare.js",
            "https://cdn.example/short.js",
            "https://cdn.example/data.js",
            "https://cdn.example/nocors.js",
            "//cdn.example/protocol-relative.js",
            "  https://cdn.example/padded.js",
            "ht\ttps://cdn.example/tabbed.css",
        ],
    )


VIEWER = ROOT / "src" / "argus_survey" / "server" / "static" / "viewer.html"

# Every way a script can hand a string to the HTML parser. The viewer builds its DOM from elements and textContent,
# so any of these is a regression, whatever the string is named: a check on variable names can't tell a safe value
# from an alias of ?api= or a job id.
HTML_SINK = re.compile(
    r"\.(?:inner|outer)HTML\b|\binsertAdjacentHTML\b|\bdocument\.write(?:ln)?\b|\bcreateContextualFragment\b"
    r"|\bparseFromString\b|\bsrcdoc\b|\bsetHTMLUnsafe\b"
)


def module_script(html: str) -> str:
    """The viewer's ``<script type="module">`` body: the code, not the page's prose."""
    m = re.search(r'<script type="module">(.*?)</script>', html, re.S)
    assert m, "viewer.html has no module script"
    return m.group(1)


def test_viewer_never_parses_strings_as_html() -> None:
    """`?api=`, job ids, zone names and CRS strings are text: no HTML sink, so none can become markup (DOM XSS)."""
    html = VIEWER.read_text(encoding="utf-8")
    sinks = [m.group(0) for m in HTML_SINK.finditer(module_script(html))]
    assert not sinks, f"viewer.html parses strings as HTML: {sinks}"
    assert re.search(r"u\.protocol === \"http:\" \|\| u\.protocol === \"https:\"", html), (
        "?api= isn't limited to http(s)"
    )


@pytest.mark.parametrize(
    "line",
    [
        "el.innerHTML = `<b>${base}</b>`;",
        "el.innerHTML += x;",
        "row.outerHTML = s;",
        'box.insertAdjacentHTML("beforeend", s);',
        "document.write(s);",
        "document.writeln(s);",
        "range.createContextualFragment(s);",
        'new DOMParser().parseFromString(s, "text/html");',
        "frame.srcdoc = s;",
        "el.setHTMLUnsafe(s);",
    ],
)
def test_the_html_sink_guard_sees_every_sink(line: str) -> None:
    assert HTML_SINK.search(line)
    assert not HTML_SINK.search("el.textContent = s; el.replaceChildren(node); new Option(id, id);")


SRI = re.compile(r"sha(384|512)-([A-Za-z0-9+/]+={0,2})")


def is_digest(value: str) -> bool:
    m = SRI.fullmatch(value or "")
    try:
        return bool(m) and len(base64.b64decode(m.group(2), validate=True)) == SRI_BYTES[m.group(1)]  # type: ignore[union-attr]
    except binascii.Error:
        return False


def unpinned_modules(html: str) -> list[str]:
    """Modules the viewer imports, and binaries it fetches, from another origin without an integrity pin.

    Module scripts can't carry an ``integrity`` attribute, so the import map's ``integrity`` table pins them; the
    laz-perf wasm is fetched with ``fetch(url, {integrity})``. What the CDN modules import themselves can't be read
    offline; the import map lists those too, and must pin every URL it lists.
    """
    m = re.search(r'<script type="importmap">(.*?)</script>', html, re.S)
    if not m:
        return ["(no import map)"]
    imap = json.loads(m.group(1))
    imports, pins = imap.get("imports", {}), imap.get("integrity", {})
    code = module_script(html)
    targets = []
    for spec in re.findall(r"""^\s*import\b[^;]*?\bfrom\s+["']([^"']+)["']""", code, re.M):
        if spec in imports:
            targets.append(imports[spec])
        else:
            prefix = max((k for k in imports if k.endswith("/") and spec.startswith(k)), key=len, default=None)
            targets.append(imports[prefix] + spec[len(prefix) :] if prefix else spec)
    targets += [u for u in imports.values() if not u.endswith("/")]
    bad = [u for u in dict.fromkeys(targets) if is_external(u) and not is_digest(pins.get(u, ""))]
    bad += [u for u, v in pins.items() if not is_digest(v)]
    wasm = re.findall(r'\{\s*url:\s*"([^"]+)",\s*integrity:\s*"([^"]+)"\s*\}', code)
    bad += [u for u, v in wasm if not is_digest(v)]
    if "locateFile" in code or not re.search(r"fetch\(url,\s*\{\s*integrity\s*\}\)", code):
        bad.append("(laz-perf wasm not fetched with its integrity)")
    pinned = set(pins) | {u for u, _ in wasm}
    bad += [u for u in re.findall(r'"(https://[^"]+)"', code) if u not in pinned]
    return bad


def test_viewer_modules_and_wasm_are_hash_pinned() -> None:
    """A tampered CDN module or wasm would run as the API's origin; the browser refuses bytes that miss the pin."""
    html = VIEWER.read_text(encoding="utf-8")
    assert unpinned_modules(html) == []
    pins = json.loads(re.search(r'<script type="importmap">(.*?)</script>', html, re.S).group(1))["integrity"]  # type: ignore[union-attr]
    # what the CDN modules import in turn: three.module.js → three.core.js; copc → cross-fetch, laz-perf/+esm
    for dep in ("three@0.186.1/build/three.core.js", "cross-fetch@4.1.0/+esm", "laz-perf@0.0.7/+esm"):
        assert f"https://cdn.jsdelivr.net/npm/{dep}" in pins, dep


def test_the_module_pin_guard_reads_the_import_map() -> None:
    good = "sha384-" + base64.b64encode(hashlib.sha384(b"x").digest()).decode()
    page = """<script type="importmap">{"imports": {"a": "https://cdn.example/a.js", "b/": "https://cdn.example/b/",
      "local": "/static/l.js"}, "integrity": {"https://cdn.example/a.js": "%s", "https://cdn.example/b/x.js": "%s"}}
    </script><script type="module">
    import { A } from "a";
    import { X } from "b/x.js";
    import { Y } from "b/y.js";
    import { L } from "local";
    const W = { url: "https://cdn.example/w.wasm", integrity: "%s" };
    const r = await fetch(url, { integrity });
    const stray = "https://cdn.example/stray.js";
    </script>"""
    assert unpinned_modules(page % (good, good, good)) == ["https://cdn.example/b/y.js", "https://cdn.example/stray.js"]
    assert "https://cdn.example/w.wasm" in unpinned_modules(page % (good, good, "sha384-AAAA"))
    assert "(laz-perf wasm not fetched with its integrity)" in unpinned_modules(
        (page % (good, good, good)).replace("fetch(url, { integrity })", "fetch(url)")
    )
