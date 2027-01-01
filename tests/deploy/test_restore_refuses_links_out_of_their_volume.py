"""`deploy/restore.sh` refuses an archive with a member that leaves its own volume (a link out, a pipe, a device) before it stops the stack.

The rule is `member_ok` (`core/db/backup/archive.py`), applied by `deploy/archive_members.py`. Archives are built with `tarfile` and this build's `Sealer`; the script runs with real `openssl` and
`python3` and a fake `docker` that logs every call (a `compose` call means it decided to go on).
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from core.db.backup.folder import MountedFolder
from core.db.backup.volumes import DiskVolumes
from core.db.backup import backup as backing
from core.db.backup.seal import Sealer

REPO = Path(__file__).resolve().parents[2]
PASS = "a long enough passphrase"
NAME = "p-20261101T000000Z.tar.enc"
needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None, reason="`deploy/restore.sh` needs openssl")

FAKE = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$1 $2" in
  "context show") echo default ;;
  "context inspect") echo unix:///var/run/docker.sock ;;
esac
exit 0
"""

REG, HARD, SYM, DIR, FIFO, CHR, BLK = tarfile.REGTYPE, tarfile.LNKTYPE, tarfile.SYMTYPE, tarfile.DIRTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE


def _seal(members: list[tuple[str, bytes, str, bytes | None]]) -> bytes:
    """`(name, type, linkname, content)` as a sealed tar."""
    plain = io.BytesIO()
    with tarfile.open(fileobj=plain, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name, kind, link, content in members:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, link
            info.size = len(content or b"") if kind == REG else 0
            tar.addfile(info, io.BytesIO(content) if kind == REG else None)
    s = Sealer(PASS)
    return s.header() + s.update(plain.getvalue()) + s.finish()


def _restore(tmp_path: Path, sealed: bytes, python3: str = "") -> tuple[subprocess.CompletedProcess, list[str]]:
    """`python3` is the body of a shell script to run in place of the machine's."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if python3:
        (bindir / "python3").write_text(f"#!/bin/sh\n{python3}\n")
        (bindir / "python3").chmod(0o755)
    (bindir / "docker").write_text(FAKE)
    (bindir / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    log.write_text("")
    archive = tmp_path / NAME
    archive.write_bytes(sealed)
    base = {k: v for k, v in os.environ.items() if k not in ("DOCKER_CONTEXT", "DOCKER_HOST")}
    env = {**base, "OPENASSIST_PROJECT": "p", "FAKE_LOG": str(log), "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(["bash", str(REPO / "deploy" / "restore.sh"), str(archive)], env=env, input=PASS + "\n", capture_output=True, text=True, timeout=60)
    return done, log.read_text().splitlines()


def _went_on(calls: list[str]) -> bool:
    """The script stopped the stack, or started to extract: it had decided the archive was fine."""
    return any(c.startswith("compose") or c.startswith("run") for c in calls)


KEY = ("secrets/.vault-key", REG, "", b"VAULT-KEY")

# Each is something a backup this build wrote never holds; every name starts with a volume.
OUT = {
    "a hard link in the notes to the vault key": [KEY, ("memory/x.md", HARD, "secrets/.vault-key", None)],
    "a hard link spelled from above the root": [KEY, ("memory/x.md", HARD, "../secrets/.vault-key", None)],
    "a hard link through its own volume to another": [KEY, ("memory/x.md", HARD, "memory/../secrets/.vault-key", None)],
    "a hard link the other way, from the vault into the notes": [("memory/n.md", REG, "", b"n"), ("secrets/k", HARD, "memory/n.md", None)],
    "a symbolic link out of its volume": [KEY, ("memory/y", SYM, "../secrets/.vault-key", None)],
    "a symbolic link that is absolute": [("memory/z", SYM, "/etc/passwd", None)],
    "a symbolic link above the volumes": [("memory/z", SYM, "../../etc/passwd", None)],
    "a member named from above its volume": [("memory/../../etc/cron.d/x", REG, "", b"x")],
    # each link of this chain stays inside `memory` by name, and `tar` follows the first when it writes the second
    "a chain of two symbolic links that each look inside the volume": [KEY, ("memory/deep/er/s", SYM, "../..", None), ("memory/deep/er/s/l", SYM, "../secrets/.vault-key", None)],
    "a symbolic link that climbs and comes back down inside its volume": [("memory/sub/b.md", REG, "", b"b"), ("memory/a.md", SYM, "sub/../sub/b.md", None)],
    "a member name with .. in the middle that stays inside by name": [("memory/a/../b.md", REG, "", b"b")],
    # a pipe at the vault's key blocks its start-up read for ever
    "a pipe where the vault's key goes": [("secrets/.vault-key", FIFO, "", None)],
    "a character device in the notes": [("memory/tty", CHR, "", None)],
    "a block device in the policy volume": [("policy/disk", BLK, "", None)],
}

IN = {
    "a symbolic link to a note beside it": [("memory", DIR, "", None), ("memory/b.md", REG, "", b"b"), ("memory/a.md", SYM, "b.md", None)],
    "a symbolic link down into a folder of its volume": [("memory/sub/b.md", REG, "", b"b"), ("memory/a.md", SYM, "sub/b.md", None)],
    "a hard link to a note in the same volume, named from the root as tar names it": [("memory/b.md", REG, "", b"b"), ("memory/people/c.md", HARD, "memory/b.md", None)],
    "all four volumes and nothing else": [KEY, ("memory/m", REG, "", b"m"), ("memwrite/w", REG, "", b"w"), ("policy/p", REG, "", b"p")],
}


@needs_openssl
@pytest.mark.parametrize("why", OUT)
def test_an_archive_with_a_member_that_leaves_its_volume_is_refused_before_the_stack_is_touched(why, tmp_path):
    done, calls = _restore(tmp_path, _seal(OUT[why]))
    assert done.returncode == 3, done.stderr
    assert "leaves its own volume" in done.stderr and "Nothing was changed" in done.stderr
    assert not _went_on(calls), f"{why}: the script went on to stop the stack and extract as root: {calls}"


@needs_openssl
@pytest.mark.parametrize("what", IN)
def test_an_archive_whose_links_stay_inside_their_volumes_goes_on(what, tmp_path):
    done, calls = _restore(tmp_path, _seal(IN[what]))
    assert "leaves its own volume" not in done.stderr, done.stderr
    assert any(c.startswith("compose -p p down") for c in calls), f"{what}: refused, or never reached the stack: {done.stderr} {calls}"


@needs_openssl
def test_a_backup_the_console_made_with_two_names_for_one_note_is_not_refused(tmp_path):
    """The console's own backup holds a hard link when a note has two names, and the rule that refuses the vault's key lets it by."""
    memory, memwrite, policy, folder = (tmp_path / n for n in ("memory", "memwrite", "policy", "folder"))
    for d in (memory / "people", memwrite, policy, folder):
        d.mkdir(parents=True)
    (memory / "a.md").write_text("one note, two names\n")
    os.link(memory / "a.md", memory / "people" / "b.md")
    (memwrite / "w").write_text("w")
    (policy / "p").write_text("p")
    made = backing.make(MountedFolder(str(folder)), DiskVolumes({"memory": memory, "memwrite": memwrite, "policy": policy}), PASS, "p", 1_793_000_000.0)
    with tarfile.open(fileobj=io.BytesIO(_open(folder / made.name))) as tar:
        assert any(m.islnk() for m in tar), "the fixture must hold a hard link or this proves nothing"
    run = tmp_path / "run"
    run.mkdir()
    done, calls = _restore(run, (folder / made.name).read_bytes())
    assert "leaves its own volume" not in done.stderr, done.stderr
    assert any(c.startswith("compose -p p down") for c in calls)


def _open(path: Path) -> bytes:
    from core.db.backup.seal import Opener

    o = Opener(PASS)
    return o.update(path.read_bytes()) + o.finish()


@needs_openssl
def test_an_archive_that_is_no_tar_is_refused_by_the_first_check_as_before(tmp_path):
    s = Sealer(PASS)
    done, calls = _restore(tmp_path, s.header() + s.update(b"not a tar at all " * 100) + s.finish())
    assert done.returncode == 3 and not _went_on(calls)


@needs_openssl
@pytest.mark.parametrize("python3", [
    "echo \"ImportError: cannot import name 'X' from 'datetime'\" >&2; exit 1", "echo 'python3: command not found' >&2; exit 127"],
    ids=["a python that raises", "no python"])
def test_a_check_that_could_not_run_is_refused_without_blaming_the_archive(python3, tmp_path):
    done, calls = _restore(tmp_path, _seal(IN["all four volumes and nothing else"]), python3)
    assert done.returncode == 3 and not _went_on(calls), "a check that did not run is never a pass"
    assert "could not run" in done.stderr and "Nothing was changed" in done.stderr
    assert "leaves its own volume" not in done.stderr
