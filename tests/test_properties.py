"""Property tests (#117) for the code that reads input it does not control, or decides something that matters:
CRS definitions, input paths, path redaction, projinfo output, the snapped grid, blunder screening and the
accuracy class test, and the job.json round trip. Example tests pin the cases someone thought of; these generate the rest.

Where there is a second way to get the answer (a link-by-link walk of the tree, exact fractions, a plain string
rule), the property is agreement with it. Elsewhere it is what must hold for any input: a parse never raises,
nothing is accepted that names a file, the grid contains its bounds. None of these needs PDAL, GDAL or PROJ.
"""

from __future__ import annotations

import contextlib
import json
import math
import operator
import os
import random
import re
import tempfile
import types
import typing
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st
from pydantic import BaseModel, Field

from argus_survey import accuracy, config, crs, grid
from argus_survey.jobs import load_sidecar, save_sidecar
from argus_survey.models import AccuracyGroup, JobSidecar, SurveyError
from argus_survey.profile import nice_ticks
from argus_survey.server.app import PathRedactor

any_text = st.text(max_size=300)


# ── CRS definitions ─────────────────────────────────────────────────────────

# Pieces a definition, an option, a file name or a URL is spelled with: joined at random they reach the
# branches of the check far more often than random characters do.
CRS_PIECES = st.sampled_from(
    ["EPSG:7850", "+5711", "urn:ogc:def:crs:EPSG::7850", "+proj=utm", "+init=", "epsg:4326", "+nadgrids=", "grids"]
    + ["file", "model", "=", "@", "-", "--searchpaths", "/etc/passwd", "http://h/x.tif", "..", ",", " ", "\n", "\t"]
    + ['PROJCRS["x",', "PARAMETERFILE[", 'EXTENSION["PROJ4_GRIDS","', "]", '"', "'", "{", "}", "[", ":", "x.tif"]
    + ['"parameters"', '"value"', '"name"', "\\u002f", "\\/", "1", "null", "+type=crs"]
)
crs_soup = st.lists(st.one_of(CRS_PIECES, st.text(max_size=3)), max_size=12).map("".join)
# JSON nested past what Python's parser walks, and a number past what it reads: both must be a refusal.
crs_deep = st.builds(
    lambda opener, depth, digits: opener * depth + "1" * digits,
    st.sampled_from(['{"a":', "[", '{"parameters":[', '{"a":[{"b":']),
    st.integers(1, 20000),
    st.sampled_from([1, 5000]),
).map(lambda s: s if s.startswith("{") else "{" + s)


@given(st.one_of(any_text, crs_soup, crs_deep))
@example('{"a":' * 100_000 + "1" + "}" * 100_000)
@example('{"a":' + "9" * 5000 + "}")
@example("  EPSG:7850+5711\n")
@example("-EPSG:7850")
@example("@EPSG:7850")
def test_a_definition_is_returned_stripped_or_refused(text: str) -> None:
    try:
        got = crs.check_definition(text)
    except SurveyError:
        return
    assert got == text.strip()
    assert got and not got.startswith(("-", "@"))  # an option, or "read the definition from this file"
    if got.startswith("{"):
        # what is accepted as PROJJSON is JSON, and no parameter in it names a file by path
        for value in _parameter_strings(json.loads(got)):
            assert not _names_a_path(value)


def _parameter_strings(node: Any) -> list[str]:
    """Every string ``value`` of a PROJJSON ``parameters`` entry, at any depth."""
    found: list[str] = []
    if isinstance(node, dict):
        params = node.get("parameters")
        if isinstance(params, list):
            found += [p["value"] for p in params if isinstance(p, dict) and isinstance(p.get("value"), str)]
        for v in node.values():
            found += _parameter_strings(v)
    elif isinstance(node, list):
        for v in node:
            found += _parameter_strings(v)
    return found


def _names_a_path(value: str) -> bool:
    """A grid is a bare name PROJ looks up in its own data directory. Anything with a separator, a parent
    step or a scheme is a path or a URL."""
    return "/" in value or "\\" in value or ".." in value or ":" in value


# A value for a grid, file or init parameter: one or more names, some of them paths or URLs.
PATHS = ["/etc/passwd", "../x.tif", "a/b.tif", "./x.tif", "http://h/x.tif", "https://h/x.tif", "file:///x", "..", "x/"]
PATHS += ["C:\\x.tif", "\\\\h\\x.tif", "//h/x.tif", "@/x.tif", "@../x.tif", "a/../b"]
NAMES = ["au_ga_AUSGeoid2020_20180201.tif", "@null", "x.gsb", "egm96_15.gtx", "a-b_c.tif"]
grid_part = st.one_of(st.sampled_from(PATHS), st.sampled_from(NAMES), st.text("ab./\\:@-_~", min_size=1, max_size=8))
grid_parts = st.lists(grid_part, min_size=1, max_size=3)
GRID_KEYS = ["nadgrids", "geoidgrids", "grids", "xy_grids", "z_grids", "file", "model"]
grid_keys = st.sampled_from(GRID_KEYS + [k.upper() for k in GRID_KEYS] + ["NadGrids"])
PROJ_HEADS = [
    "+proj=pipeline +step +proj=hgridshift",
    "+proj=longlat +ellps=GRS80",
    "+init=epsg:4326",
    "+proj=vgridshift",
]


@given(
    head=st.sampled_from(PROJ_HEADS),
    key=grid_keys,
    parts=grid_parts,
    plus=st.sampled_from(["+", ""]),
    eq=st.sampled_from(["=", " = ", "= ", " ="]),
    comma=st.sampled_from([",", " , ", ", "]),
    tail=st.sampled_from(["", " +type=crs", " +step +proj=utm +zone=50"]),
)
@example(head=PROJ_HEADS[0], key="grids", parts=["x.gsb", "/etc/passwd"], plus="+", eq="=", comma=" , ", tail="")
@example(head=PROJ_HEADS[1], key="NADGRIDS", parts=["@../x.tif"], plus="", eq=" = ", comma=",", tail="")
def test_a_proj_string_never_names_a_grid_by_path(head, key, parts, plus, eq, comma, tail) -> None:
    text = f"{head} {plus}{key}{eq}{comma.join(parts)}{tail}"
    if any(_names_a_path(p) for p in parts):
        with pytest.raises(SurveyError):
            crs.check_definition(text)
    elif comma == "," and all(p in NAMES for p in parts):
        assert crs.check_definition(text) == text  # real grid names pass, optional ("@") or not
    else:
        with contextlib.suppress(SurveyError):  # an odd name may be refused (it is an allowlist), a path must be
            crs.check_definition(text)


@given(
    value=st.one_of(st.sampled_from(PATHS), st.sampled_from(["epsg:4326", "EPSG:7850", "IGNF:LAMB93"]), any_text),
    tail=st.sampled_from(["", " +type=crs", " +proj=longlat"]),
)
def test_init_only_names_an_authority_code(value: str, tail: str) -> None:
    assume(not re.search(r"\s", value))  # PROJ ends the value at white space
    text = f"+init={value}{tail}"
    try:
        crs.check_definition(text)
    except SurveyError:
        return
    assert re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*:[A-Za-z0-9_.-]+", value)  # authority:code, so not path:key


@given(
    parts=grid_parts,
    comma=st.sampled_from([",", " , "]),
    depth=st.integers(0, 4),
    ascii_only=st.booleans(),
    solidus=st.booleans(),
)
@example(parts=["/etc/passwd"], comma=",", depth=0, ascii_only=True, solidus=True)
@example(parts=["x.gsb", "a/b.tif"], comma=" , ", depth=3, ascii_only=False, solidus=False)
def test_projjson_never_names_a_grid_by_path(parts, comma, depth, ascii_only, solidus) -> None:
    value = comma.join(parts)
    node: Any = {
        "type": "Transformation",
        "name": "x",
        "method": {"name": "NTv2"},
        "parameters": [{"name": "Latitude and longitude difference file", "value": value}],
    }
    for _ in range(depth):  # a BoundCRS or a concatenated operation carries it further down
        node = {"type": "BoundCRS", "source_crs": {"type": "GeographicCRS", "name": "g"}, "transformation": node}
    text = json.dumps(node, ensure_ascii=ascii_only)
    if solidus:
        text = text.replace("/", "\\/")  # a JSON escape hides the separator from a scan of the text
    if _names_a_path(value):
        with pytest.raises(SurveyError):
            crs.check_definition(text)
    elif all(p in NAMES for p in parts):
        assert crs.check_definition(text) == text  # real grid names pass, optional ("@") or not
    else:
        with contextlib.suppress(SurveyError):  # an odd name may be refused (it is an allowlist), a path must be
            crs.check_definition(text)


@given(
    keyword=st.sampled_from(["PARAMETERFILE", "parameterfile", "GRIDFILE"]),
    parts=grid_parts,
    quote=st.sampled_from(['"', "“”"]),
)
def test_wkt_never_names_a_grid_by_path(keyword: str, parts: list[str], quote: str) -> None:
    value = ",".join(parts)
    assume('"' not in value and "]" not in value)
    q0, q1 = quote[0], quote[-1]
    text = (
        f'BOUNDCRS[SOURCECRS[GEOGCRS["g"]],ABRIDGEDTRANSFORMATION["t",{keyword}[{q0}Geoid file{q1},{q0}{value}{q1}]]]'
    )
    wkt1 = f'PROJCS["p",GEOGCS["g"],EXTENSION["PROJ4_GRIDS","{value}"]]'
    for definition in (text, wkt1):
        if _names_a_path(value):
            with pytest.raises(SurveyError):
                crs.check_definition(definition)
        elif all(p in NAMES for p in parts):
            assert crs.check_definition(definition) == definition
        else:
            with contextlib.suppress(SurveyError):
                crs.check_definition(definition)


# ── input paths ─────────────────────────────────────────────────────────────

LINK_NAMES = ["l1", "l2", "a/l3"]
LINK_TARGETS = [".", "..", "a", "a/b", "b", "../outside", "../../outside", "l1", "l2", "l3", "../l1", "loop"]
LINK_TARGETS += ["out", "missing", "a/f.laz", "<root>/a", "<outside>", "<outside>/../root/a"]
tree_links = st.dictionaries(st.sampled_from(LINK_NAMES), st.sampled_from(LINK_TARGETS), max_size=3)
PATH_SEGMENTS = ["a", "b", "f.laz", "l1", "l2", "l3", "loop", "out", "..", ".", "missing", "", "f"]
path_segments = st.lists(st.sampled_from(PATH_SEGMENTS), min_size=1, max_size=6)
MAX_LINKS = 40  # what Linux follows in one lookup


def _build_tree(base: Path, links: dict[str, str]) -> Path:
    """``base/root`` with a directory, a file, a link to itself and a link out, plus the generated links."""
    root = base / "root"
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "f.laz").write_bytes(b"x")
    (base / "outside").mkdir()
    (root / "loop").symlink_to("loop")
    (root / "out").symlink_to("../outside")
    for name, target in links.items():
        (root / name).symlink_to(target.replace("<root>", str(root)).replace("<outside>", str(base / "outside")))
    return root


def _lands(path: str) -> str | None:
    """Where an absolute *path* leads, following links one component at a time as the kernel does (a missing
    component is kept as written, as a non-strict resolve keeps it). ``None``: more links than a lookup follows."""
    todo = [p for p in reversed(path.split("/")) if p not in ("", ".")]
    here, hops = "/", 0
    while todo:
        part = todo.pop()
        if part == "..":
            here = os.path.dirname(here)
            continue
        step = os.path.join(here, part)
        if not os.path.islink(step):
            here = step
            continue
        hops += 1
        if hops > MAX_LINKS:
            return None
        target = os.readlink(step)
        if target.startswith("/"):
            here = "/"
        todo += [p for p in reversed(target.split("/")) if p not in ("", ".")]
    return here


def _under(path: str, root: str) -> bool:
    return os.path.commonpath([path, root]) == root


@given(links=tree_links, where=st.sampled_from(["relative", "<root>", "<outside>"]), segments=path_segments)
# Found by this test (#117), so every run rechecks them.
@example(links={}, where="relative", segments=["loop", "..", "out"])
@example(links={}, where="relative", segments=["loop", "..", "out", "f"])
@example(links={"l1": "loop", "l2": "../outside"}, where="<root>", segments=["l1", "..", "l2", "f"])
@example(links={}, where="relative", segments=["loop"])
def test_a_resolved_path_is_the_root_or_under_it(links: dict[str, str], where: str, segments: list[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        root = _build_tree(base, links)
        tail = "/".join(segments)
        candidate = tail if where == "relative" else f"{where}/{tail}"
        candidate = candidate.replace("<root>", str(root)).replace("<outside>", str(base / "outside"))
        assume(candidate)
        want = _lands(candidate if candidate.startswith("/") else f"{root}/{candidate}")
        try:
            got = str(config.resolve_under_root(root, candidate))
        except SurveyError:
            # a refusal is right when the path leads out of the root or cannot be resolved, and only then
            assert want is None or not _under(want, str(root))
            return
        assert _under(got, str(root))
        assert _under(os.path.realpath(got), str(root))
        if want is not None:
            assert got == want == os.path.realpath(got)
        else:  # more links than a lookup follows: whatever is returned still leads nowhere else
            again = _lands(got)
            assert again is None or _under(again, str(root))


@given(
    candidate=st.one_of(
        any_text, st.lists(st.one_of(st.sampled_from(PATH_SEGMENTS), any_text), max_size=6).map("/".join)
    )
)
@example("~no-such-user-argus-survey/x")
@example("~no-such-user-argus-survey")
@example("~/x")
@example("a\x00b")
@example("a/" + "x" * 300)
@example("/".join(["a/.."] * 2000))
def test_any_text_resolves_under_the_root_or_is_refused(candidate: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = _build_tree(Path(tmp).resolve(), {"l1": "<outside>", "a/l3": "../.."})
        try:
            got = config.resolve_under_root(root, candidate)
        except SurveyError:
            return
        assert _under(os.path.realpath(got), str(root))


# ── path redaction ──────────────────────────────────────────────────────────

ROOT_NAMES = st.sampled_from(["data", "in", "jobs", "in2", "survey", "x"])
ROOT_SEGMENTS = st.lists(ROOT_NAMES, max_size=2)


@st.composite
def root_pairs(draw: st.DrawFn) -> tuple[str, str]:
    """A data root and a jobs root: side by side, or one inside the other. The first segment is not used again,
    so within one path a root can only start at the start."""
    data = "/".join(["/srv", *draw(ROOT_SEGMENTS)])
    side_by_side = "/".join(["/var", *draw(ROOT_SEGMENTS)])
    nested = "/".join([data, *draw(st.lists(ROOT_NAMES, min_size=1, max_size=2))])
    jobs = draw(st.sampled_from([side_by_side, nested]))
    return (data, jobs) if draw(st.booleans()) else (jobs, data)


def _redactor(roots: tuple[str, str]) -> tuple[PathRedactor, dict[str, str]]:
    names = {roots[0]: "$SURVEY_DATA_DIR", roots[1]: "$SURVEY_JOBS_DIR"}
    return PathRedactor({name: Path(root) for root, name in names.items()}), names


def _starts_a_path(text: str, at: int) -> bool:
    """Whether the `/` at *at* starts a path, and is not inside a longer one (`/mnt/data/in` for the root `/data/in`)."""
    return at == 0 or not (text[at - 1].isalnum() or text[at - 1] in "_.~+-")


def _ends_a_name(text: str, at: int) -> bool:
    """Whether the path component ending just before *at* ends there: nothing follows that a name is spelled with.
    Full stops with nothing of a name after them end a sentence, not a name."""
    rest = text[at:].lstrip(".")
    return not rest or not (rest[0].isalnum() or rest[0] in "_~+@%-")


def _whole_component_roots(text: str, roots: tuple[str, ...]) -> list[tuple[int, str]]:
    found = []
    for root in roots:
        at = text.find(root)
        while at != -1:
            if _starts_a_path(text, at) and _ends_a_name(text, at + len(root)):
                found.append((at, root))
            at = text.find(root, at + 1)
    return found


TEXT_PIECES = ["/", " ", ":", "'", '"', ",", "\n", "x", "-", ".", "_", "é", "=", "in", "data", "jobs", "/site.laz"]
TEXT_PIECES += ["$SURVEY_DATA_DIR", "$SURVEY_JOBS_DIR", "readers.las", "--filename", "/srv", "/var", "2"]


@st.composite
def roots_and_texts(draw: st.DrawFn) -> tuple[tuple[str, str], list[str]]:
    roots = draw(root_pairs())
    piece = st.one_of(st.sampled_from(roots), st.sampled_from(TEXT_PIECES), st.text(max_size=4))
    return roots, draw(st.lists(st.lists(piece, max_size=8).map("".join), min_size=1, max_size=4))


def _json_of(strings: list[str], shape: int) -> Any:
    """The strings in one of the shapes a sidecar holds them in (argv lists, pipeline stages, nested records)."""
    shapes = [
        strings,
        {"argv": strings, "n": 3, "ok": True, "none": None},
        [{"filename": s, "x": 1.5} for s in strings],
    ]
    return shapes[shape % 3] if shape < 3 else {"commands": [shapes[0], shapes[1]], "inputs": shapes[2]}


def _strings(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [s for v in node.values() for s in _strings(v)]
    if isinstance(node, list):
        return [s for v in node for s in _strings(v)]
    return []


@given(roots_and_texts(), st.integers(0, 3))
@example((("/var", "/srv"), ["/var/var"]), 0)  # the second is a directory under the root, not the root
@example((("/srv/data", "/var"), ["read /srv/data. Then //srv/data/x", "/mnt/srv/data", "/srv/data+old"]), 0)
def test_no_redacted_string_names_a_root_and_redacting_twice_changes_nothing(drawn, shape: int) -> None:
    roots, texts = drawn
    redact, _ = _redactor(roots)
    once = redact(_json_of(texts, shape))
    for s in _strings(once):
        assert _whole_component_roots(s, roots) == []
    assert redact(once) == once
    assert json.dumps(once)  # still JSON, in the same shape
    assert [type(v) for v in _strings(once)] == [str] * len(texts) * (1 if shape < 3 else 3)


FILE_SEGMENTS = st.lists(st.sampled_from(["site.laz", "sub", "a-b", "job1", "dtm.tif", "f_2"]), max_size=3)


@given(
    roots=root_pairs(),
    which=st.integers(0, 1),
    # full stops alone read as the end of a sentence after the root, so they don't spell a longer name
    more=st.text("abz019_.-+~@%", max_size=4).filter(lambda s: not s or s.strip(".")),
    rest=FILE_SEGMENTS,
)
@example(roots=("/srv/data/in", "/var/jobs"), which=0, more="puts", rest=["site.laz"])
@example(roots=("/srv/data/in", "/srv/data/in/jobs"), which=1, more=".bak", rest=[])
@example(roots=("/srv/data", "/srv/data/in2"), which=0, more="", rest=["in2.laz"])
def test_a_path_is_named_under_its_root_and_a_longer_sibling_is_left_alone(roots, which, more, rest) -> None:
    redact, names = _redactor(roots)
    path = "/".join([roots[which] + more, *rest])  # under the root, or (with *more*) in a sibling named longer
    # the plain rule: the longest root that is the path, or a whole-component prefix of it, gives its name
    holders = [r for r in roots if path == r or path.startswith(r + "/")]
    want = path
    if holders:
        root = max(holders, key=len)
        want = names[root] + path[len(root) :]
    assert redact.text(path) == want
    if more:
        assert not redact.text(path).startswith(names[roots[which]] + more)
    assert redact({"path": path, "argv": ["--in", path]}) == {"path": want, "argv": ["--in", want]}


# ── projinfo output ─────────────────────────────────────────────────────────

PROJINFO_LINES = ["Operation No. 1:", "Operation No. 22:  ", " Operation No. 1:", "Operation No. x:", "PROJ string:"]
PROJINFO_LINES += [
    "  PROJ string:  ",
    "",
    "---",
    "-------------------------------------",
    "Candidate operations found: 3",
]
PROJINFO_LINES += ["unknown id, GDA94 to GDA2020 (1), 0.01 m, Australia", "EPSG:8048, a, b, unknown accuracy, World."]
PROJINFO_LINES += [
    "x, y, 99999999999999999999999999999 m, z",
    "+proj=pipeline",
    "  +step +proj=hgridshift +grids=@a.tif,b.tif",
]
PROJINFO_LINES += ["+grids=@@x.tif,,@ +grids=@", "+proj=noop", "+grids=", "x, y, 1.5 m,", "id, name, ٣ m, area"]
projinfo_text = st.lists(st.one_of(st.sampled_from(PROJINFO_LINES), st.text(max_size=30)), max_size=25).map(
    lambda lines: "\n".join(lines)
)
line_ends = st.sampled_from(["\n", "\r\n", "\r", "\x0b", "\x0c", "\x1c", "\x85", "\u2028"])


@given(st.one_of(any_text, projinfo_text), line_ends)
@example("+proj=noop", "\n")
@example("Operation No. 1:\nPROJ string:\n+grids=@", "\n")
def test_projinfo_output_parses_without_raising(text: str, line_end: str) -> None:
    text = text.replace("\n", line_end)
    ops = crs.parse_projinfo_operations(text)
    headers = sum(1 for line in text.splitlines() if re.fullmatch(r"Operation No\. \d+:\s*", line))
    assert len(ops) <= max(headers, 1)
    if not headers and "+proj=" not in text:
        assert ops == []
    for op in ops:
        # an optional grid ("@name") is recorded as a required one: never the marker itself
        assert not any(g.startswith("@") for g in op.grids)
        assert "\n" not in op.proj and op.name
        assert op.accuracy_m is None or op.accuracy_m >= 0


op_names = st.text("abcXYZ019 ()+-_", min_size=1, max_size=30).map(str.strip).filter(bool)
op_grids = st.lists(
    st.tuples(st.booleans(), st.sampled_from(["a.tif", "au_icsm_GDA94_GDA2020_conformal.tif", "g.gtx"])), max_size=3
)
operations = st.lists(
    st.tuples(op_names, st.one_of(st.none(), st.integers(0, 10**6).map(lambda mm: mm / 1000)), op_grids),
    min_size=1,
    max_size=5,
)


@given(operations, st.booleans())
def test_projinfo_operations_come_back_as_printed(ops, wrapped: bool) -> None:
    lines = [f"Candidate operations found: {len(ops)}"]
    for number, (name, acc, grids) in enumerate(ops, start=1):
        accuracy_text = "unknown accuracy" if acc is None else f"{acc!r} m"
        lines += [
            "-" * 37,
            f"Operation No. {number}:",
            "",
            f"unknown id, {name}, {accuracy_text}, Australia, onshore.",
            "",
        ]
        lines += ["PROJ string:", "+proj=pipeline"]
        steps = ["+step +proj=push +v_3"]
        if grids:
            listed = ",".join(("@" if optional else "") + g for optional, g in grids)
            steps.append(f"+step +proj=hgridshift +grids={listed}")
        lines += [("  " if wrapped else "") + s for s in steps] + [""]
    parsed = crs.parse_projinfo_operations("\n".join(lines))
    assert [(p.name, p.accuracy_m, p.grids) for p in parsed] == [(n, a, [g for _, g in gs]) for n, a, gs in ops]
    assert all(p.proj.startswith("+proj=pipeline +step") and "  " not in p.proj for p in parsed)


# ── grid and accuracy ───────────────────────────────────────────────────────

TOL = 1e-6  # ground units: what grid.aligned and grid.same_grid take as the same place
# Resolutions as people give them: 1 cm (the smallest a request may ask for) to 1 km, to the millimetre. snap
# rounds the origin to six digits past the resolution's first, so the properties below are stated for these.
resolutions = st.one_of(
    st.sampled_from([0.01, 0.02, 0.05, 0.1, 0.25, 0.3, 0.5, 1.0, 2.0, 2.5, 5.0, 10.0, 30.0, 100.0]),
    st.integers(10, 1_000_000).map(lambda mm: mm / 1000),
)
# Projected coordinates, to the size of the earth, with or without digits past the millimetre.
coordinates = st.one_of(
    st.integers(-20_000_000_000, 20_000_000_000).map(lambda mm: mm / 1000),
    st.floats(-2e7, 2e7, allow_nan=False),
)
spans = st.one_of(st.just(0.0), st.floats(0, 5000), st.integers(0, 5_000_000).map(lambda mm: mm / 1000))
extents = st.tuples(coordinates, coordinates, spans, spans).map(lambda t: (t[0], t[1], t[0] + t[2], t[1] + t[3]))


@given(bounds=extents, res=resolutions, on_a_line=st.booleans())
@example(bounds=(0.3, 0.3, 0.3, 0.3), res=0.1, on_a_line=False)
@example(bounds=(-0.0, 0.0, 0.0, 0.0), res=0.01, on_a_line=False)
def test_a_snapped_grid_holds_its_bounds_on_multiples_of_the_resolution(bounds, res: float, on_a_line: bool) -> None:
    if on_a_line:  # a minimum on a grid line, as a second epoch cut to the first one's grid has
        bounds = (round(bounds[0] / res) * res, round(bounds[1] / res) * res, bounds[2], bounds[3])
        assume(bounds[0] <= bounds[2] and bounds[1] <= bounds[3])
    g = grid.snap(bounds, res)
    minx, miny, maxx, maxy = bounds
    x0, y0, x1, y1 = g.extent
    for origin, lo, hi, top, cells in ((x0, minx, maxx, x1, g.width), (y0, miny, maxy, y1, g.height)):
        assert origin <= lo  # never above the minimum, exactly
        assert lo - origin < res + TOL  # and less than a cell below it: the smallest such grid
        assert abs(origin - round(origin / res) * res) < TOL  # a multiple of the resolution
        assert cells >= 1
        assert top >= hi - TOL  # the maximum is inside
        assert top - hi <= res + TOL  # and at most one cell is past it (a point on the max edge gets its own)


@given(first=extents, second=extents, res=resolutions)
def test_two_epochs_snapped_at_one_resolution_share_cells(first, second, res: float) -> None:
    a, b = grid.snap(first, res), grid.snap(second, res)
    assert grid.aligned(a, b) and grid.aligned(b, a)
    assert grid.same_grid(a, grid.snap(first, res))


@given(st.tuples(st.floats(), st.floats(), st.floats(), st.floats()), st.floats())
# Found by this test (#117): finite numbers whose cell count is not, and coordinates further apart than a cell.
@example((0.0, -3.4443392438717876e148, 0.0, 0.0), 1.9159773028423937e-160)
@example((-1e308, 0.0, 1e308, 0.0), 0.5)
@example((5.2068088876389754e17, 0.0, 5.2068088876389754e17, 0.0), 11.0)
def test_snap_grids_or_refuses(bounds, res: float) -> None:
    """Any numbers at all: a grid at or below the minimum with at least one cell each way, or a SurveyError.
    Never another exception."""
    try:
        g = grid.snap(bounds, res)
    except SurveyError:
        return
    assert g.width >= 1 and g.height >= 1 and g.res == res
    assert g.origin_x <= bounds[0] and g.origin_y <= bounds[1]


# Residuals as the accuracy step records them (rounded to 0.1 mm), some of them gross.
residual_values = st.one_of(
    st.integers(-2000, 2000).map(lambda v: v / 10_000),
    st.integers(-2_000_000, 2_000_000).map(lambda v: v / 10_000),
    st.just(0.0),
)
residual_lists = st.lists(residual_values, max_size=12).map(lambda es: [(f"cp{i}", e) for i, e in enumerate(es)])
EDGE = Fraction(1, 10**9)  # how close to its limit a residual may be before rounding decides the answer


def _exact_blunders(residuals: list[tuple[str, float]], target_m: float | None) -> tuple[set[str], bool]:
    """Blunders by the rule in exact fractions, and whether any residual sits within *EDGE* of its limit."""
    out, on_edge = set(), False
    es = {i: Fraction(e) for i, e in residuals}
    total = sum(e * e for e in es.values())
    for i, e in es.items():
        if target_m is not None:
            mine, limit = e * e, 9 * Fraction(target_m) ** 2  # |e| > 3 × target
        else:
            if len(es) < 3:
                continue
            mine, limit = e * e * (len(es) - 1), 9 * (total - e * e)  # |e| > 3 × RMSE of the others
        # zero against zero is not a close call: no error, so no blunder, whatever rounding does
        if max(mine, limit) > 0 and abs(mine - limit) <= EDGE * max(mine, limit):
            on_edge = True
        if mine > limit:
            out.add(i)
    return out, on_edge


def test_the_exact_rule_at_zero() -> None:
    """A perfect fit has nothing on the edge, and one error beside perfect others is beyond 3 × their RMSE of zero."""
    assert _exact_blunders([("a", 0.0), ("b", 0.0), ("c", 0.0)], None) == (set(), False)
    assert _exact_blunders([("a", 0.0), ("b", 0.0), ("c", 5.0)], None) == ({"c"}, False)


@given(
    residuals=residual_lists,
    target=st.one_of(st.none(), st.integers(1, 2000).map(lambda mm: mm / 1000)),
    scale=st.one_of(st.sampled_from([0.01, 100.0, 3.2808398950131235, 0.3048]), st.floats(1e-3, 1e3)),
    seed=st.integers(0, 2**32),
)
@example(residuals=[("a", 3.0), ("b", 1.0), ("c", 1.0)], target=None, scale=0.1, seed=0)
@example(residuals=[("a", 0.0), ("b", 0.0), ("c", 5.0)], target=None, scale=2.0, seed=1)
def test_blunders_ignore_order_and_units(residuals, target: float | None, scale: float, seed: int) -> None:
    want, on_edge = _exact_blunders(residuals, target)
    assume(not on_edge)  # at the limit itself, to within rounding, either answer is right
    got = accuracy.blunder_ids(residuals, target)
    assert set(got) == want
    assert got == [i for i, _ in residuals if i in want]  # listed in the order given, each once

    shuffled = residuals[:]
    random.Random(seed).shuffle(shuffled)
    assert set(accuracy.blunder_ids(shuffled, target)) == want

    # the same residuals in other units (feet, centimetres): the class, when there is one, is in those units too
    scaled = [(i, e * scale) for i, e in residuals]
    assert set(accuracy.blunder_ids(scaled, None if target is None else target * scale)) == want


def _group(rmse_m: float, n: int) -> AccuracyGroup:
    return AccuracyGroup(
        group="NVA",
        n=n,
        excluded=0,
        mean_m=0.0,
        std_m=rmse_m,
        rmse_data_m=rmse_m,
        rmse_m=rmse_m,
        max_abs_m=rmse_m,
        meets_minimum_count=n >= accuracy.MIN_CHECKS,
        pass_fail_applies=True,
    )


rmses = st.one_of(st.integers(0, 50_000).map(lambda v: v / 10_000), st.floats(0, 5, allow_nan=False))
classes_cm = st.integers(1, 5000).map(lambda v: v / 10)  # as --class-cm is given: to the millimetre


@given(rmse_m=rmses, class_cm=classes_cm, n=st.sampled_from([5, 30, 200]))
@example(rmse_m=0.05049, class_cm=5.0, n=30)
@example(rmse_m=0.0505, class_cm=5.0, n=30)
@example(rmse_m=0.05051, class_cm=5.0, n=30)
def test_the_class_test_agrees_with_the_figure_in_the_statement(rmse_m: float, class_cm: float, n: int) -> None:
    meets = accuracy.meets_class(rmse_m, class_cm)
    statement = accuracy.statement_for(_group(rmse_m, n), class_cm)
    printed = re.search(r"RMSEV = (\d+\.\d) \(cm\)", statement)
    assert printed is not None
    # judged on the figure as printed, so the statement never contradicts itself
    assert meets == (float(printed.group(1)) <= class_cm)
    assert ("does NOT meet" in statement) == (not meets)


@given(rmse_m=rmses, better=rmses, class_cm=classes_cm, wider=classes_cm)
def test_a_class_met_stays_met_for_a_smaller_error_or_a_wider_class(rmse_m, better, class_cm, wider) -> None:
    assume(accuracy.meets_class(rmse_m, class_cm))
    assert accuracy.meets_class(min(rmse_m, better), class_cm)
    assert accuracy.meets_class(rmse_m, max(class_cm, wider))


# ── profile axis ticks ──────────────────────────────────────────────────────

any_float = st.floats(allow_nan=True, allow_infinity=True)


@given(lo=any_float, hi=any_float, target=st.integers(1, 12))
# Found by this test (#117): bounds too far apart, or too close to zero, for a step to be worked out.
@example(lo=-1e308, hi=1e308, target=6)
@example(lo=0.0, hi=1.7e308, target=1)
@example(lo=-1.79e308, hi=-1.3e308, target=1)
@example(lo=0.0, hi=5e-324, target=6)
@example(lo=0.0, hi=3e-323, target=6)
def test_ticks_are_ordered_and_few_for_any_bounds(lo: float, hi: float, target: int) -> None:
    ticks = nice_ticks(lo, hi, target)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        assert ticks == []
        return
    assert len(ticks) <= 10 * target + 2
    assert all(math.isfinite(t) for t in ticks)
    assert ticks == sorted(ticks)


# From three ticks asked for, the step is shorter than the range, so at least one lands in it (asked for one or
# two, a range such as 1.625 to 1.75 holds no round position at all: the test above covers those).
@given(lo=st.floats(-1e7, 1e7), span=st.floats(0.1, 1e7), target=st.integers(3, 12))
@example(lo=1.625, span=0.125, target=3)
def test_ticks_cover_a_drawable_range(lo: float, span: float, target: int) -> None:
    """Heights and chainages as a profile has them: the ticks are distinct, evenly spaced, inside the range and
    reach both ends of it."""
    hi = lo + span
    ticks = nice_ticks(lo, hi, target)
    widest = 2.5 * span / target  # the round step is the first of 1, 2, 2.5, 5, 10 × 10ⁿ to reach span / target
    slack = widest * 1e-3  # ticks are rounded to a thousandth of the step
    assert 1 <= len(ticks) <= 10 * target + 2
    assert len(set(ticks)) == len(ticks) and ticks == sorted(ticks)
    assert lo - slack <= ticks[0] < lo + widest + slack
    assert hi - widest - slack < ticks[-1] <= hi + slack
    if len(ticks) > 1:
        step = (ticks[-1] - ticks[0]) / (len(ticks) - 1)
        assert span / target - slack <= step <= widest + slack
        assert all(abs((b - a) - step) <= slack for a, b in zip(ticks, ticks[1:], strict=False))


# ── job.json ────────────────────────────────────────────────────────────────


def _values(tp: Any, floats: st.SearchStrategy[float]) -> st.SearchStrategy[Any]:
    """Values of a wire type, read off the models themselves, so a field added later is covered as it is added
    (and a type this doesn't know fails the test). *floats* is what a float field may hold."""
    plain: dict[Any, st.SearchStrategy[Any]] = {
        int: st.integers(),
        float: floats,
        bool: st.booleans(),
        str: st.text(max_size=8),
        datetime: st.datetimes(timezones=st.just(UTC)),
        # what a free-form field (step parameters, product meta) can hold and JSON can say
        Any: st.recursive(
            st.none()
            | st.booleans()
            | st.integers()
            | st.floats(allow_nan=False, allow_infinity=False)
            | st.text("aé"),
            lambda inner: st.lists(inner, max_size=2) | st.dictionaries(st.text("ab"), inner, max_size=2),
            max_leaves=3,
        ),
    }
    if tp in plain:
        return plain[tp]
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is typing.Literal:
        return st.sampled_from(args)
    if origin in (typing.Union, types.UnionType):
        return st.one_of(*(st.none() if a is type(None) else _values(a, floats) for a in args))
    if origin is list:
        return st.lists(_values(args[0], floats), max_size=2)
    if origin is dict:
        return st.dictionaries(_values(args[0], floats), _values(args[1], floats), max_size=2)
    if origin is tuple:
        return st.tuples(*(_values(a, floats) for a in args))
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return st.deferred(lambda: _models(tp, floats))
    raise TypeError(f"no values for {tp!r}: teach this strategy the new wire type")


BOUNDS = {"ge": operator.ge, "gt": operator.gt, "le": operator.le, "lt": operator.lt}


def _models(model: type[BaseModel], floats: st.SearchStrategy[float]) -> st.SearchStrategy[Any]:
    fields: dict[str, st.SearchStrategy[Any]] = {}
    for name, field in model.model_fields.items():
        values = _values(field.annotation, floats)
        for bound, holds in BOUNDS.items():
            for limit in (getattr(m, bound) for m in field.metadata if hasattr(m, bound)):
                values = values.filter(lambda v, limit=limit, holds=holds: v is None or holds(v, limit))
        fields[name] = values
    return st.builds(model, **fields)


finite = st.floats(allow_nan=False, allow_infinity=False)


class _Bounded(BaseModel):
    above: float = Field(gt=0)
    below: int = Field(lt=0)
    within: int | None = Field(ge=1, le=3)


@given(_models(_Bounded, finite))
def test_generated_models_keep_every_bound(model: _Bounded) -> None:
    """The strategy drops values a bound refuses; one it missed would fail as the model is built."""
    assert model.above > 0 and model.below < 0 and (model.within is None or 1 <= model.within <= 3)


@given(_models(JobSidecar, finite))
def test_a_saved_sidecar_loads_back_the_same(sidecar: JobSidecar) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        save_sidecar(Path(tmp), sidecar)
        assert load_sidecar(Path(tmp)) == sidecar


not_finite = st.sampled_from([math.nan, math.inf, -math.inf])
KEPT = JobSidecar(job_id="kept", package_version="1")


@given(_models(JobSidecar, st.one_of(finite, not_finite)), st.sampled_from(["ok", "\udcff.laz"]))
@example(KEPT.model_copy(update={"timings": {"qa": math.nan}}), "ok")
@example(KEPT, "\udcff.laz")  # a file name that is not UTF-8, as os.fsdecode gives it
def test_a_sidecar_that_would_not_load_never_replaces_one_that_does(sidecar: JobSidecar, warning: str) -> None:
    """JSON has no NaN, infinity or lone surrogate. Whatever a step recorded, the job still opens afterwards."""
    sidecar = sidecar.model_copy(update={"warnings": [warning]})
    with tempfile.TemporaryDirectory() as tmp:
        save_sidecar(Path(tmp), KEPT)
        try:
            save_sidecar(Path(tmp), sidecar)
        except SurveyError:
            assert load_sidecar(Path(tmp)) == KEPT
            assert [p.name for p in Path(tmp).iterdir()] == ["job.json"]
        else:
            assert load_sidecar(Path(tmp)).job_id == sidecar.job_id
