"""A restore returns no park and no spent press: `deploy/restore.sh` runs for real (openssl, tar) against a fake `docker` that keeps volumes as directories and logs the stack's state.

The restore empties `/audit/parked/` (only that directory) with the stack down, and never writes `job-ledger.json` (`core.db.backup.archive.NEVER`).
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PASSPHRASE = "a-test-passphrase"

# Volumes are directories under $FAKE_ROOT/v; `run` executes its entrypoint on the host with /v mapped there and logs `run <entrypoint> while=<state>`.
# Extraction uses Python's tarfile: a Mac's bsdtar has neither `--overwrite` nor `--anchored`.
# `FAKE_TAR_FAILS`, `FAKE_UP_RC`, `FAKE_EXEC_RC` and `FAKE_PS` make the extraction, the start, the reindex and `ps` fail or answer, and `FAKE_FAIL_ENTRY`
# (`python` or `sh`) the step after the extraction that runs it (test_restore_tells_the_truth.py).
FAKE = r'''#!/usr/bin/env python3
import os, subprocess, sys

args = sys.argv[1:]
root = os.environ["FAKE_ROOT"]
state_file = os.path.join(root, "state")


def log(line):
    with open(os.path.join(root, "log"), "a") as f:
        f.write(line + "\n")


def state():
    return open(state_file).read() if os.path.exists(state_file) else "up"


def extract(cmd):
    """The image's GNU `tar -xf - --overwrite --anchored --exclude=... -C <dir>`, via tarfile."""
    import fnmatch, tarfile
    excludes, into, rest = [], None, list(cmd)
    assert rest[:2] == ["-xf", "-"], rest
    rest = rest[2:]
    while rest:
        flag = rest.pop(0)
        if flag.startswith("--exclude="):
            excludes.append(flag.removeprefix("--exclude="))
        elif flag == "-C":
            into = rest.pop(0)
        elif flag not in ("--overwrite", "--anchored"):
            sys.exit(f"fake docker: tar flag {flag!r} is not one the fake knows")
    if os.environ.get("FAKE_TAR_FAILS"):
        sys.exit("tar: the volume is full")
    try:
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            for member in archive:
                if not any(fnmatch.fnmatchcase(member.name.removeprefix("./"), pattern) for pattern in excludes):
                    archive.extract(member, into, filter="tar")
    except (tarfile.TarError, OSError) as exc:
        sys.exit(f"tar: {exc}")
    sys.exit(0)


if args[:1] == ["context"]:
    print("default" if args[1] == "show" else "unix:///var/run/docker.sock")
    sys.exit(0)
if args[:1] == ["compose"]:
    rest = args[3:]
    log("compose " + " ".join(rest))
    if rest[:1] == ["down"]:
        open(state_file, "w").write("down")
    if rest[:1] == ["up"]:
        open(state_file, "w").write("up")
        sys.exit(int(os.environ.get("FAKE_UP_RC", "0")))
    if rest[:1] == ["ps"]:
        print(os.environ.get("FAKE_PS", ""), end="")
    if rest[:1] == ["exec"]:
        sys.exit(int(os.environ.get("FAKE_EXEC_RC", "0")))
    sys.exit(0)
if args[:1] == ["run"]:
    entry, mounts, i = None, [], 1
    while i < len(args) and args[i].startswith("-"):
        if args[i] in ("--user", "-v", "--entrypoint", "--network"):
            if args[i] == "-v":
                mounts.append(args[i + 1])
            if args[i] == "--entrypoint":
                entry = args[i + 1]
            i += 2
        else:
            i += 1
    cmd = args[i + 1:]  # args[i] is the image
    base = os.path.join(root, "v")
    for m in mounts:
        os.makedirs(os.path.join(base, m.split(":")[1].removeprefix("/v/")), exist_ok=True)
    cmd = [a.replace("/v/", base + "/").replace("-C /v", "-C " + base) if a != "/v" else base for a in cmd]
    log(f"run {entry} while={state()}")
    if entry == os.environ.get("FAKE_FAIL_ENTRY"):
        sys.exit(1)
    if entry == "tar":
        extract(cmd)
    if entry == "python":                       # the image's interpreter: this checkout's, where `core` imports
        entry = os.environ["FAKE_PYTHON"]
    os.execvp(entry, [entry] + cmd)
sys.exit(0)
'''


def _archive(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def _seal(plain: bytes, path: Path, passphrase: str = PASSPHRASE) -> None:
    sealed = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-pass", f"pass:{passphrase}"], input=plain, capture_output=True, check=True).stdout
    path.write_bytes(sealed)


def _restore(tmp_path: Path, members: dict[str, bytes], *, passphrase: str = PASSPHRASE, fake_env: dict[str, str] | None = None):
    """Run restore.sh over `tmp_path/v` and answer (completed process, log lines)."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "docker").write_text(FAKE)
    (bindir / "docker").chmod(0o755)
    (tmp_path / "log").write_text("")
    archive = tmp_path / "backup.tar.enc"
    _seal(_archive(members), archive)
    env = {k: v for k, v in os.environ.items() if k not in ("DOCKER_CONTEXT", "DOCKER_HOST")}
    env |= {"OPENASSIST_PROJECT": "p", "FAKE_ROOT": str(tmp_path), "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_PYTHON": sys.executable} | (fake_env or {})
    done = subprocess.run(["bash", str(REPO / "deploy" / "restore.sh"), str(archive)], env=env, input=passphrase + "\n", capture_output=True, text=True, timeout=60)
    return done, (tmp_path / "log").read_text().splitlines()


def _volume(tmp_path: Path, name: str) -> Path:
    path = tmp_path / "v" / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _park_the_night(tmp_path: Path) -> Path:
    """The audit volume as a night leaves it: two parks (one spent), and the ledger beside them that the restore must not touch."""
    audit = _volume(tmp_path, "audit")
    parked = audit / "parked"
    parked.mkdir()
    (parked / "park-0123456789abcdef0123.json").write_text('{"id": "park-0123456789abcdef0123", "tool": "mcp__gmail__create_draft"}')
    (parked / "park-0123456789abcdef0123.spent").write_text("")
    (parked / "park-fedcba9876543210fedc.json").write_text('{"id": "park-fedcba9876543210fedc"}')
    (audit / "spent-approvals").write_text("41\n")
    (audit / "held").mkdir()
    (audit / "held" / "toolu_1.json").write_text("{}")
    return parked


def test_a_restore_leaves_no_park(tmp_path):
    parked = _park_the_night(tmp_path)
    _volume(tmp_path, "memory")
    done, log = _restore(tmp_path, {"memory/notes/a.md": b"restored"})
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "v" / "memory" / "notes" / "a.md").read_bytes() == b"restored", "the restore still put the notes back"
    assert parked.is_dir() and list(parked.iterdir()) == [], "the parked calls, and their spent markers, are gone with the directory kept"
    audit = tmp_path / "v" / "audit"
    assert (audit / "spent-approvals").read_text() == "41\n" and (audit / "held" / "toolu_1.json").exists(), "only parked/ is emptied, never the sentinel's ledger beside it"
    clearing = [ln for ln in log if ln.startswith("run sh")]
    assert clearing == ["run sh while=down"], f"the parks were emptied with the stack up or not at all: {log}"
    assert log.index("compose down --remove-orphans") < log.index("run sh while=down") < log.index("compose up -d --remove-orphans --wait")


def test_a_restore_that_holds_only_the_policy_volume_still_leaves_no_park(tmp_path):
    parked = _park_the_night(tmp_path)
    _volume(tmp_path, "policy")
    done, _ = _restore(tmp_path, {"policy/policy-overlay.json": b"{}"})
    assert done.returncode == 0, done.stderr
    assert list(parked.iterdir()) == []


def test_a_restore_with_no_parked_directory_is_not_an_error(tmp_path):
    _volume(tmp_path, "audit")
    _volume(tmp_path, "memory")
    done, _ = _restore(tmp_path, {"memory/notes/a.md": b"x"})
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / "v" / "audit" / "parked").exists(), "a restore does not create the directory it empties"


def test_a_refused_restore_changes_no_park(tmp_path):
    parked = _park_the_night(tmp_path)
    done, log = _restore(tmp_path, {"memory/notes/a.md": b"x"}, passphrase="the-wrong-one")
    assert done.returncode == 3, done.stderr
    assert len(list(parked.iterdir())) == 3, "a restore that was refused before the stack came down touched nothing"
    assert not any(ln.startswith("run") for ln in log)


def test_a_restore_returns_no_spent_press(tmp_path):
    """The clock took the brief's 9 o'clock and the owner's Run now press was spent since the backup. The archive holds a ledger older than both: the press, unspent, and no claim."""
    policy = _volume(tmp_path, "policy")
    now = {"presses": {}, "claims": {json.dumps(["brief", 9]): 9}}
    (policy / "job-ledger.json").write_text(json.dumps(now))
    older = {"presses": {json.dumps(["brief", 9]): {"tapped": True, "at": 1}}, "claims": {}}
    done, _ = _restore(tmp_path, {"policy/job-ledger.json": json.dumps(older).encode(), "policy/policy-overlay.json": b'{"allow": ["x"]}'})
    assert done.returncode == 0, done.stderr
    kept = json.loads((policy / "job-ledger.json").read_text())
    assert kept["presses"] == {}, "a press already spent came back"
    assert kept["claims"] == now["claims"], "the clock's claim was rolled back, so the tick would take that run again"
    assert (policy / "policy-overlay.json").read_text() == '{"allow": ["x"]}', "everything else the file holds is still put back"


def test_the_restore_names_the_parks_in_what_it_tells_the_owner(tmp_path):
    _park_the_night(tmp_path)
    done, _ = _restore(tmp_path, {"memory/a.md": b"x"})
    assert "parked" in done.stdout and "parks again at its next run" in done.stdout
