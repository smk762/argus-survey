"""Every file the image build downloads is pinned by hash: micromamba here, the grids by env/proj-grids.sha256."""

from __future__ import annotations

import re
from pathlib import Path

DOCKERFILE = Path(__file__).parent.parent / "Dockerfile"


def test_micromamba_is_checked_before_it_is_unpacked() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    sha = re.search(r"^ARG MICROMAMBA_SHA256=([0-9a-f]{64})$", text, re.M)
    assert sha, "the micromamba package has a pinned sha256"
    assert "https://micro.mamba.pm" not in text, "fetch the pinned conda-forge package, not a redirecting API"
    check = text.index('"${MICROMAMBA_SHA256}  /tmp/micromamba.tar.bz2" | sha256sum -c -')
    assert check < text.index("tar -xjf /tmp/micromamba.tar.bz2"), "verify, then extract"
    assert "| tar" not in text, "never pipe a download straight into tar"


def test_the_lock_script_uses_the_same_pinned_micromamba() -> None:
    lock_sh = (DOCKERFILE.parent / "env" / "lock.sh").read_text(encoding="utf-8")
    sha = re.search(r"^ARG MICROMAMBA_SHA256=([0-9a-f]{64})$", DOCKERFILE.read_text(encoding="utf-8"), re.M)
    pkg = re.search(r"^ARG MICROMAMBA_PKG=(\S+)$", DOCKERFILE.read_text(encoding="utf-8"), re.M)
    assert sha and pkg
    assert sha.group(1) in lock_sh and pkg.group(1) in lock_sh and "| tar" not in lock_sh
