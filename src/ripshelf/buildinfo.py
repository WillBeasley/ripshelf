"""The git commit this ripshelf was built from.

The image bakes it in as RIPSHELF_GIT_COMMIT (the Dockerfile's GIT_COMMIT build
argument). Run from a git checkout without it (development, the Windows launcher), it's
read from git once. Otherwise it's unknown (None), which is never an error.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from functools import cache
from pathlib import Path

log = logging.getLogger(__name__)

REPO_URL = "https://github.com/WillBeasley/ripshelf"
_SHA = re.compile(r"[0-9a-f]{7,40}")
GIT_TIMEOUT_S = 3


@cache
def commit() -> str | None:
    """The full (or, if that's all the build was given, short) commit hash, lower case."""
    # RIPSHELF_GIT_SHA is the name debug bundles once read.
    baked = (os.environ.get("RIPSHELF_GIT_COMMIT") or os.environ.get("RIPSHELF_GIT_SHA") or "").strip().lower()
    if baked:
        return baked if _SHA.fullmatch(baked) else None
    return git_commit(Path(__file__).resolve().parent)


def git_commit(package: Path) -> str | None:
    """HEAD of the checkout ``package`` (this ripshelf's own folder) runs from, or None when
    it isn't run from one: installed in site-packages, say, even inside another checkout."""
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        out = subprocess.run(["git", "-C", str(package), "rev-parse", "--show-toplevel", "HEAD"],
                             capture_output=True, text=True, timeout=GIT_TIMEOUT_S, check=False, **flags)
    except (OSError, subprocess.SubprocessError) as e:  # no git, or it hung
        log.debug("no git commit: %s", e)
        return None
    lines = out.stdout.split()
    if out.returncode != 0 or len(lines) != 2:
        return None
    top, sha = lines
    try:
        ours = (Path(top) / "src" / "ripshelf").resolve() == package.resolve()
    except OSError:
        return None
    sha = sha.lower()
    return sha if ours and _SHA.fullmatch(sha) else None


def short(sha: str | None) -> str | None:
    return sha[:7] if sha else None
