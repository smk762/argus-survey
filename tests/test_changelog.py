"""CHANGELOG.md: one heading per Keep a Changelog category in each version, so release notes have one place to look."""

from __future__ import annotations

import re
from pathlib import Path

CHANGELOG = Path(__file__).parent.parent / "CHANGELOG.md"
CATEGORIES = {"Added", "Changed", "Deprecated", "Removed", "Fixed", "Security"}


def test_each_version_has_each_category_once() -> None:
    sections = re.split(r"^## ", CHANGELOG.read_text(encoding="utf-8"), flags=re.M)[1:]
    assert sections
    for section in sections:
        version = section.splitlines()[0]
        headings = re.findall(r"^### (.+)$", section, re.M)
        assert len(headings) == len(set(headings)), f"{version}: repeated headings {headings}"
        assert set(headings) <= CATEGORIES, f"{version}: {sorted(set(headings) - CATEGORIES)} is not a category"
