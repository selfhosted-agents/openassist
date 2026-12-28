"""What is this process actually running? — instance identity.

The build once opened with a bug that was not a bug: the browser showed a schedule of
`undefined at undefined undefined`, and the code that rendered it had been fixed and
committed six hours earlier. The running process predated the fix. Python modules load
once, so a `openassist serve` started before a UI change serves the old UI forever, and
nothing on the page says which one you are looking at.

the build notes had already named this trap — *"a stale process is the new stale
image"* — and naming it did not stop it happening twice more. So it stops being a lesson
and becomes a number: `build_hash()` fingerprints the UI files on disk, `/api/v1/health`
reports the one the *process* loaded, and anything that can compare two strings can tell
you they disagree. the UI audit makes that comparison an exit code.
"""

from __future__ import annotations

import hashlib
import os
import subprocess

from importlib import metadata

from core.util import git
from functools import lru_cache
from pathlib import Path
from core import datadir

REPO = datadir.checkout_root()
UI_STATIC = REPO / "core" / "ui" / "static"


@lru_cache(maxsize=1)
def version() -> str:
    """The release this checkout is at — a tag when pinned, a sha when not.

    Resolved once, at first ask. `--dirty` matters here: a deployed instance is a
    checkout pinned to a tag, so a dirty marker on it means someone edited the deployment
    in place, which is exactly the thing the two-instance split exists to prevent.
    """
    if forced := os.environ.get("OPENASSIST_VERSION"):
        return forced
    # THE PACKAGE'S OWN METADATA, FIRST, and only when this is an installed build. An
    # installed instance has no git and no tags — `git describe` there returns nothing and
    # this function used to answer "unknown", which is what a health endpoint would then
    # report to the poller deciding whether to upgrade. A release image sets OPENASSIST_VERSION
    # from its tag, read above; this metadata is the record for a wheel installed with a real
    # version, and it cannot disagree with what was installed.
    #
    # A checkout deliberately does NOT take this branch: an editable install reports
    # pyproject's static `0.1.0`, which is true of the project and false of the tree.
    if datadir.packaged():
        packaged = _installed_version()
        if packaged:
            return packaged
    try:
        # THROUGH `core/util/git.py`, not a private subprocess. This ran its own
        # `subprocess.run` with its own timeout and its own answer to "what happens when git
        # fails" — which is exactly the divergence that module's docstring was written about,
        # and it went uncounted for months because the duplication census was looking for a
        # function NAMED `_git` rather than for the act of launching one.
        #
        # `check=False` because a checkout with no tags, or no git at all, is a legitimate
        # state here and "unknown" is the honest answer to it. That is a different rule from
        # the release path, which must refuse.
        described = git.run("describe", "--tags", "--always", "--dirty",
                            cwd=REPO, check=False, timeout=5)
        if described:
            return described
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


#: The distribution name in `pyproject.toml`. One spelling, because a typo here reads as
#: "not installed" rather than as an error.
DISTRIBUTION = "openassist"


def _installed_version() -> str:
    """`vX.Y.Z` from the installed package's metadata, or "".

    The `v` goes back on. PEP 440 has no room for it — a wheel is `openassist-0.343.0` —
    while every tag, every eligibility comparison and `upgrade.semver` in this project
    spells a release `v0.343.0`. Converting at this one boundary keeps the rest of the
    program speaking one dialect.
    """
    try:
        raw = metadata.version(DISTRIBUTION).strip()
    except Exception:  # pragma: no cover - not installed, or metadata unreadable
        return ""
    if not raw or raw == "0.1.0":
        # The static placeholder in `pyproject.toml`. An editable install of the checkout
        # reports it, and answering `v0.1.0` for a tree at v0.343.0 would be worse than
        # falling through to `git describe`, which at least knows.
        return ""
    return raw if raw.startswith("v") else f"v{raw}"


def _hash_tree(root: Path) -> str:
    """Content hash over a directory, path-sensitive and order-independent.

    Paths go into the digest as well as bytes: renaming a view without changing its
    contents is a different UI, and a hash that missed that would be worse than none.
    """
    digest = hashlib.sha256()
    if not root.is_dir():
        return digest.hexdigest()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


@lru_cache(maxsize=1)
def build_hash() -> str:
    """Fingerprint of the UI as it exists on disk, cached for the process lifetime.

    Cached deliberately, and this is the whole mechanism: a long-lived server answers
    with the hash it computed at startup, while a fresh CLI process reads the current
    files. Equal means the server is serving what is on disk. Different means stale.
    """
    return _hash_tree(UI_STATIC)


def identity() -> dict[str, str]:
    """WHICH BUILD this process is, for `/api/v1/health` and `openassist env`.

    It used to lead with `env` — the profile's name, so a tab could tell the development
    instance from the daily driver. There is one instance now and it has no name, so what
    is left is the half that answers the question this endpoint was really added for: is
    the server I am talking to the one whose bundle I loaded.
    """
    return {
        "version": version(),
        "build_hash": build_hash(),
    }
