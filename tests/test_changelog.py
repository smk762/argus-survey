"""CHANGELOG.md: each version files its entries under Keep a Changelog categories, each heading once, so release notes
have one place to look."""

from __future__ import annotations

import re
from pathlib import Path

CHANGELOG = Path(__file__).parent.parent / "CHANGELOG.md"
CATEGORIES = {"Added", "Changed", "Deprecated", "Removed", "Fixed", "Security"}


def category_problems(changelog: str) -> list[str]:
    """Versions with no category heading, a repeated one, or one that isn't a Keep a Changelog category.

    A version lists only the categories it has changes in, so not every category appears in every version. An empty
    `[Unreleased]` (just after a release) has nothing to file, so it needs no heading.
    """
    sections = re.split(r"^## ", changelog, flags=re.M)[1:]
    if not sections:
        return ["no version sections"]
    problems = []
    for section in sections:
        version = section.splitlines()[0]
        headings = re.findall(r"^### (.+)$", section, re.M)
        if version == "[Unreleased]" and not "".join(section.splitlines()[1:]).strip():
            continue
        if not headings:
            problems.append(f"{version}: no category headings")
        if len(headings) != len(set(headings)):
            problems.append(f"{version}: repeated headings {headings}")
        if not set(headings) <= CATEGORIES:
            problems.append(f"{version}: {sorted(set(headings) - CATEGORIES)} is not a category")
    return problems


def test_each_version_lists_its_categories_once_each() -> None:
    assert category_problems(CHANGELOG.read_text(encoding="utf-8")) == []


def test_the_category_guard_flags_an_empty_version() -> None:
    text = "## [Unreleased]\n\n### Fixed\n- x\n\n## [0.9.0] - 2026-01-01\n- an entry under no category\n"
    assert category_problems(text) == ["[0.9.0] - 2026-01-01: no category headings"]


def test_an_empty_unreleased_section_needs_no_heading() -> None:
    text = "## [Unreleased]\n\n## [0.9.0] - 2026-01-01\n\n### Fixed\n- x\n"
    assert category_problems(text) == []
    assert category_problems("## [Unreleased]\n- an entry under no category\n") == [
        "[Unreleased]: no category headings"
    ]
