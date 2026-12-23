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


# A quoted string or an escape (group 1, kept), or a comment: a `#` that starts a word, to the end of the line.
COMMENT = re.compile(r"""("(?:[^"\\]|\\.)*"|'[^']*'|\\.)|(?<![^\s;|&()])#.*$""")


def code(script: str) -> str:
    """*script* without its comments, whole lines or trailing, so a commented-out check or extract counts for nothing.

    As in a shell, `#` starts a comment only at the start of a word and outside quotes (`${url#sha}` and `"a # b"` are
    code). Quotes are read line by line: one that spans lines (`bash -c '…'`) holds a script with comments of its own."""
    return "\n".join(
        COMMENT.sub(lambda m: m.group(1) or "", line)
        for line in script.splitlines()
        if not line.lstrip().startswith("#")
    )


# What may follow `sha256sum -c` on its line: `-` (stdin), redirects, then the end of the command (a newline, a line
# continuation, or `&&` and the next command). `|| true`, `;` or another pipe would let a failed check pass.
CHECK_TAIL = re.compile(r"(?:[ \t]+-)?(?:[ \t]*\d?>&?[ \t]*[^\s;|&]+)*[ \t]*(?:&&[^\n]*|\\)?")
ERREXIT_OFF = re.compile(r"\bset\s+\+(?:e\b|o\s+errexit\b)")


def unverified_download_problems(script: str, sha: str, path: str, source: str | None = None) -> list[str]:
    """What's wrong with how *script* fetches *path*: it must be downloaded, sha256-checked, then unpacked.

    With *source*, the curl that writes *path* must be the one that fetches it: a script that downloads *source*
    somewhere else and checks another file has verified nothing about what it installs. The check has to be able
    to fail the script, so one whose status is thrown away counts as no check."""
    text = code(script)
    p = re.escape(path)
    download = re.search(rf"^[^\n]*\bcurl\b[^\n]*\s-o\s+{p}(?:[ \t][^\n]*)?$", text, re.M)
    check = re.search(rf"""\becho\s+["']{re.escape(sha)}\s+{p}["']\s*\|\s*sha256sum\s+-c\b""", text)
    # -x among the options of one tar command, wherever -C and the rest fall: `tar -C /opt -xzf <path>`
    extract = r"(?=[^\n;|&]*\s(?:-[A-Za-z]*x[A-Za-z]*|--extract)\s)"
    unpack = re.search(rf"\btar\b{extract}[^\n;|&]*\s{p}(?:\s|$)", text, re.M)
    problems = [] if download else [f"no download to {path}"]
    # the line less its `-o <path>`, so a *source* that is the tail of *path* can't be found in the destination
    if download and source is not None and source not in re.sub(rf"\s-o\s+{p}", " ", download.group(0)):
        problems.append(f"the download to {path} is not {source}")
    if not check:
        problems.append(f"no sha256sum -c of {path} against {sha}")
    else:
        rest = text[check.end() :].split("\n", 1)[0]
        if not CHECK_TAIL.fullmatch(rest):
            problems.append(f"the sha256sum -c of {path} cannot fail the script: {rest.strip()!r} follows it")
    if ERREXIT_OFF.search(text):
        problems.append("errexit is switched off, so a failed sha256sum -c is ignored")
    if not unpack:
        problems.append(f"no tar -x of {path}")
    if download and check and unpack and not download.start() < check.start() < unpack.start():
        problems.append("not download → verify → extract, in that order")
    if TAR_PIPE.search(text):
        problems.append("a download is piped straight into tar")
    return problems


def fetches(script: str, package: str) -> bool:
    """Whether a curl in *script* names exactly *package*: not `<package>.sha256` or `.sig`, which only starts with it."""
    return bool(re.search(rf"""\bcurl\b[^\n]*/{re.escape(package)}(?=[\s"')]|$)""", code(script), re.M))


def test_micromamba_is_checked_before_it_is_unpacked() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(r"^ARG MICROMAMBA_SHA256=([0-9a-f]{64})$", text, re.M), (
        "the micromamba package has a pinned sha256"
    )
    assert "https://micro.mamba.pm" not in text, "fetch the pinned conda-forge package, not a redirecting API"
    assert (
        unverified_download_problems(text, "${MICROMAMBA_SHA256}", "/tmp/micromamba.tar.bz2", "/${MICROMAMBA_PKG}")
        == []
    )


def test_the_lock_script_uses_the_same_pinned_micromamba() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    sha = re.search(r"^ARG MICROMAMBA_SHA256=([0-9a-f]{64})$", text, re.M)
    pkg = re.search(r"^ARG MICROMAMBA_PKG=(\S+)$", text, re.M)
    assert sha and pkg
    lock_sh = LOCK_SH.read_text(encoding="utf-8")
    assert fetches(lock_sh, pkg.group(1)), "lock.sh fetches another package"
    # one curl line both fetches the pinned package and writes the file that is then checked and unpacked
    assert unverified_download_problems(lock_sh, sha.group(1), "/tmp/mm.tar.bz2", f"/{pkg.group(1)}") == []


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


@pytest.mark.parametrize(
    "tail",
    [
        " || true",
        " >/dev/null || true",
        " || :",
        " || echo mismatch",
        "; true",
        " | cat",
        " >/dev/null 2>&1; tar -xjf /tmp/x.tar.bz2",
        " & wait",
    ],
)
def test_the_pin_guard_needs_a_check_that_can_fail(tail: str) -> None:
    """`sha256sum -c … || true` runs the check and installs the file whatever it says."""
    problems = unverified_download_problems(GOOD.replace(CHECK, CHECK + tail), SHA, "/tmp/x.tar.bz2")
    assert any("cannot fail the script" in p for p in problems), problems


@pytest.mark.parametrize("tail", ["", " >/dev/null", " 2>&1", " >/dev/null 2>&1", " && echo ok", " \\", " && \\"])
def test_the_pin_guard_accepts_a_check_that_ends_its_command(tail: str) -> None:
    assert unverified_download_problems(GOOD.replace(CHECK, CHECK + tail), SHA, "/tmp/x.tar.bz2") == []
    plain = CHECK.removesuffix(" -")  # `sha256sum -c` reads stdin without the dash too
    assert unverified_download_problems(GOOD.replace(CHECK, plain + tail), SHA, "/tmp/x.tar.bz2") == []


def test_the_pin_guard_sees_errexit_switched_off() -> None:
    problems = unverified_download_problems("set +e\n" + GOOD, SHA, "/tmp/x.tar.bz2")
    assert any("errexit is switched off" in p for p in problems), problems


def test_the_pin_guard_ties_the_download_to_the_file_it_checks() -> None:
    """The pinned package fetched to one path and another file checked and unpacked: nothing was verified."""
    assert unverified_download_problems(GOOD, SHA, "/tmp/x.tar.bz2", "/x.tar.bz2") == []
    elsewhere = "curl -fsSL -o /tmp/other.tar.bz2 https://example/x.tar.bz2\n" + GOOD.replace(
        "https://example/x.tar.bz2", "https://example/y.tar.bz2"
    )
    assert unverified_download_problems(elsewhere, SHA, "/tmp/x.tar.bz2") == []  # each step is there…
    assert unverified_download_problems(elsewhere, SHA, "/tmp/x.tar.bz2", "/x.tar.bz2") == [
        "the download to /tmp/x.tar.bz2 is not /x.tar.bz2"  # …but not on the package that was pinned
    ]
    url_first = GOOD.replace(DOWNLOAD, "curl -fsSL https://example/x.tar.bz2 -o /tmp/x.tar.bz2")
    assert unverified_download_problems(url_first, SHA, "/tmp/x.tar.bz2", "/x.tar.bz2") == []


LOCK = DOCKERFILE.parent / "env" / "geo-linux-64.lock"
LOCK_LINE = re.compile(
    r"https://conda\.anaconda\.org/conda-forge/(?:linux-64|noarch)/[^\s#]+\.(?:conda|tar\.bz2)#sha256:[0-9a-f]{64}"
)


def lock_problems(lock: str) -> list[str]:
    """Lines of an explicit conda lock that aren't a conda-forge package pinned by a well-formed sha256.

    micromamba checks a `#sha256:<hex>` fragment, but installs a package unchecked when the fragment is malformed
    (`#sha256:null`), and an md5 fragment is a collision-broken hash.
    """
    lines = [line for line in map(str.strip, lock.splitlines()) if line and not line.startswith("#")]
    if not lines or lines[0] != "@EXPLICIT":
        return ["the lock doesn't start with @EXPLICIT"]
    return [line for line in lines[1:] if not LOCK_LINE.fullmatch(line)]


def test_every_locked_package_is_pinned_by_sha256() -> None:
    lock = LOCK.read_text(encoding="utf-8")
    assert lock.count("\nhttps://") > 100, "the lock lists the geo stack"
    assert lock_problems(lock) == []


def test_the_lock_script_writes_sha256_pins() -> None:
    lock_sh = code(LOCK_SH.read_text(encoding="utf-8"))
    assert "--explicit --no-md5" in lock_sh and "--md5" not in lock_sh.replace("--no-md5", "")
    assert re.search(r'echo "\$url#sha256:\$sha"', lock_sh), "lock.sh doesn't pin each package by its sha256"


def test_the_lock_script_pins_no_archive_it_could_not_check() -> None:
    """Each archive's sha256 is compared with one from outside it: the channel's on a fresh resolve, the old lock's
    on --rehash. With neither, the script stops: a pin of whatever was downloaded checks nothing."""
    lock_sh = code(LOCK_SH.read_text(encoding="utf-8"))
    assert not re.search(r'\[ -z "\$want" \] \|\|', lock_sh), "a missing channel sha256 skips the cross-check"
    fresh = re.search(r'\[ -n "\$want" \] \|\| \{[^}\n]*exit 1; \}', lock_sh)
    assert fresh, "a fresh resolve goes on without the channel's sha256"
    assert re.search(r'grep -F -m 1 "\$url#" "\$SPEC"', lock_sh), "--rehash doesn't read the old lock's hash"
    old = re.search(r'\*\) echo "[^"\n]*" >&2; exit 1 ;;', lock_sh)
    assert old, "--rehash goes on when the old lock has no hash for a package"
    assert fresh.start() < lock_sh.index('echo "$url#sha256:$sha"') and old.start() < lock_sh.index(
        'echo "$url#sha256:$sha"'
    ), "the pin is written before the archive is checked"


@pytest.mark.parametrize(
    "line",
    [
        "https://conda.anaconda.org/conda-forge/linux-64/x-1-0.conda#d904c7ddd95e026254b4b80808ee9e12",  # md5
        "https://conda.anaconda.org/conda-forge/linux-64/x-1-0.conda#sha256:null",  # installs unchecked
        "https://conda.anaconda.org/conda-forge/linux-64/x-1-0.conda#sha256:" + "a" * 63,
        "https://conda.anaconda.org/conda-forge/linux-64/x-1-0.conda",  # no hash
        "https://example.org/conda-forge/linux-64/x-1-0.conda#sha256:" + "a" * 64,  # another host
        "http://conda.anaconda.org/conda-forge/linux-64/x-1-0.conda#sha256:" + "a" * 64,  # not https
    ],
)
def test_the_lock_guard_refuses_weak_pins(line: str) -> None:
    good = "https://conda.anaconda.org/conda-forge/noarch/y-2-0.tar.bz2#sha256:" + "b" * 64
    assert lock_problems(f"# header\n@EXPLICIT\n{good}\n") == []
    assert lock_problems(f"  # header\n@EXPLICIT\n\t# why\n  {good}\n") == []  # an indented comment is a comment
    assert lock_problems(f"@EXPLICIT\n{good}\n{line}\n") == [line]


@pytest.mark.parametrize(
    ("line", "kept"),
    [
        (f"true  # {CHECK}", "true  "),
        (f"true;# {CHECK}", "true;"),
        ("echo 'a # b' \"c # d\" # e", "echo 'a # b' \"c # d\" "),
        ("pkg=${url##*/} n=$# x=a#b \\# y", "pkg=${url##*/} n=$# x=a#b \\# y"),
        ("  # don't", ""),
    ],
)
def test_a_trailing_comment_is_not_code(line: str, kept: str) -> None:
    assert code(line).rstrip() == kept.rstrip()


@pytest.mark.parametrize(("step", "problem"), [(CHECK, "no sha256sum -c"), (UNPACK, "no tar -x")])
def test_the_pin_guard_ignores_a_step_behind_a_trailing_comment(step: str, problem: str) -> None:
    problems = unverified_download_problems(GOOD.replace(step, f"true # {step}"), SHA, "/tmp/x.tar.bz2")
    assert any(problem in p for p in problems), problems


@pytest.mark.parametrize(
    ("unpack", "ok"),
    [
        ("tar -C /opt -xjf /tmp/x.tar.bz2", True),
        ("tar -C /opt -x -f /tmp/x.tar.bz2 bin/x", True),
        ("tar --extract -f /tmp/x.tar.bz2", True),
        ("tar -v -xjf /tmp/x.tar.bz2 -C /opt", True),
        ("tar -C /opt -tjf /tmp/x.tar.bz2", False),  # lists the archive
        ("tar --exclude=x -tjf /tmp/x.tar.bz2", False),
        ("tar -xjf /tmp/other.tar.bz2; ls /tmp/x.tar.bz2", False),  # the path is another command's
        ("tar -C /opt -xjf /tmp/x.tar.bz2.old", False),
    ],
)
def test_the_pin_guard_finds_x_anywhere_among_tars_options(unpack: str, ok: bool) -> None:
    problems = unverified_download_problems(GOOD.replace(UNPACK, unpack), SHA, "/tmp/x.tar.bz2")
    assert problems == ([] if ok else ["no tar -x of /tmp/x.tar.bz2"])


def test_the_package_guard_wants_the_exact_file() -> None:
    """`x-1.0-0.tar.bz2.sha256` is a checksum of the package, not the package."""
    pkg = "x-1.0-0.tar.bz2"
    for line in (
        f"curl -fsSL -o /tmp/x https://e/{pkg}",
        f'curl "https://e/{pkg}" -o /tmp/x',
        f"curl 'https://e/{pkg}'",
    ):
        assert fetches(line, pkg), line
    for suffix in (".sha256", ".sig", "-old", "?x=1"):
        assert not fetches(f"curl -fsSL -o /tmp/x https://e/{pkg}{suffix}", pkg), suffix
