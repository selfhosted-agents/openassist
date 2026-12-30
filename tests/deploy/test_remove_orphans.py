"""Every path that brings the stack up passes `--remove-orphans` (a dropped service's container must not keep restarting), and none removes a volume or an image."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: A shell statement that runs `docker compose ... up`, and a Python argv that does (`compose("up", ...)`, `[..., "up", "-d", ...]`).
_SHELL_UP = re.compile(r"^\s*(?:env\s+\S+\s+)*docker compose\b(?:(?!#).)*\sup(?:\s|$)")
_PYTHON_UP = re.compile(r"compose.*[\"']up[\"']\s*,")
#: The doctor's fixes name a single service to start (`docker compose up -d rooms`): words to a person, not a path that runs.
_ADVICE_ONLY = {"deploy/doctor.py"}


def _files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "install.sh", "Makefile", "deploy", "tools"], cwd=REPO, capture_output=True, text=True,
                            check=True).stdout.split()
    return [f for f in listed if f.endswith((".sh", ".py")) or f in ("install.sh", "Makefile")]


def _ups() -> list[tuple[str, int, str]]:
    found = []
    for name in _files():
        if name in _ADVICE_ONLY:
            continue
        rule = _PYTHON_UP if name.endswith(".py") else _SHELL_UP
        for n, line in enumerate((REPO / name).read_text(errors="replace").splitlines(), 1):
            if rule.search(line) and not line.lstrip().startswith("#"):
                found.append((name, n, line))
    return found


def test_every_path_that_brings_the_stack_up_removes_the_orphans_of_its_own_project():
    ups = _ups()
    where = {name for name, _, _ in ups}
    assert {"install.sh", "deploy/reset.sh", "deploy/restore.sh", "deploy/journey.py",
            "deploy/ui_journeys.py"} <= where, f"the scan lost a path that brings the stack up: {sorted(where)}"
    missing = [f"{name}:{n}: {line.strip()}" for name, n, line in ups if "--remove-orphans" not in line]
    assert not missing, "a `compose up` that leaves a dropped service's container running:\n" + "\n".join(missing)


def test_no_up_removes_a_volume_or_an_image():
    bad = [f"{name}:{n}: {line.strip()}" for name, n, line in _ups() if re.search(r"(?:\s|[\"'])(?:-v|--volumes|--rmi)\b", line)]
    assert not bad, "an up that removes a volume or an image:\n" + "\n".join(bad)


def test_the_scan_would_catch_an_up_without_the_flag():
    assert _SHELL_UP.search('  docker compose -p "$PROJECT" up -d --wait')
    assert _SHELL_UP.search("  docker compose up -d --wait --wait-timeout 600 \\")
    assert not _SHELL_UP.search('    || die "the stack did not come up healthy" "docker compose ps"')
    assert _PYTHON_UP.search('compose("up", "--wait", "--build", timeout=1800, capture=False)')
    assert _PYTHON_UP.search('*compose_args(project, pinned=True), "up", "-d", "--no-build", "--wait",')


# ----------------------------------------------------------------------------------- the logs a redeploy would drop

#: The paths that recreate or remove a project's containers, which take Docker's json-file logs with them (`deploy/keep-logs.sh`).
_REDEPLOYS = ("install.sh", "deploy/reset.sh", "deploy/restore.sh")


def test_every_redeploy_keeps_the_container_logs_before_it_recreates_or_removes_a_container():
    for name in _REDEPLOYS:
        text = (REPO / name).read_text()
        kept = text.find("keep-logs.sh")
        first = min(m.start() for m in re.finditer(r"^\s*docker compose\b.*\s(?:up|down)\b", text, re.M))
        assert -1 < kept < first, f"{name} recreates containers before it keeps their logs"


def test_keep_logs_holds_two_redeploys_and_never_fails_one(tmp_path):
    import gzip
    import os
    import stat

    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\n[ "$1" = ps ] && { echo oa-console-1; echo oa-agent-1; exit 0; }\n'
                    '[ "$1" = logs ] && { echo "said by $3 in round $(cat "$ROUND")"; exit 0; }\nexit 1\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    rounds = tmp_path / "round"
    env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "OPENASSIST_LOG_DIR": str(tmp_path / "logs"), "ROUND": str(rounds)}
    for n in (1, 2, 3):
        rounds.write_text(str(n))
        subprocess.run(["bash", str(REPO / "deploy/keep-logs.sh"), "oa"], env=env, check=True, capture_output=True)
    kept = tmp_path / "logs" / "oa"
    assert sorted(p.name for p in kept.iterdir()) == ["before", "last"]
    assert gzip.decompress((kept / "last" / "oa-agent-1.log.gz").read_bytes()) == b"said by oa-agent-1 in round 3\n"
    assert gzip.decompress((kept / "before" / "oa-console-1.log.gz").read_bytes()) == b"said by oa-console-1 in round 2\n"
    assert stat.S_IMODE((tmp_path / "logs").stat().st_mode) == 0o700, "the logs carry the owner's data: no other user reads them"
    assert stat.S_IMODE((kept / "last" / "oa-agent-1.log.gz").stat().st_mode) == 0o600

    fake.write_text("#!/bin/sh\nexit 1\n")
    done = subprocess.run(["bash", str(REPO / "deploy/keep-logs.sh"), "oa"], env=env, capture_output=True)
    assert done.returncode == 0 and (kept / "last").is_dir(), "an engine that will not answer leaves the kept logs and the redeploy alone"


def test_keep_logs_follow_the_installs_home_unless_a_folder_is_named(tmp_path):
    """The logs go to `<OPENASSIST_HOME>/logs/<project>`: the environment's home, else the checkout's `.env`'s (`install.sh` does not export it), else
    `~/.openassist`; `OPENASSIST_LOG_DIR` still wins."""
    import os
    import shutil

    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\n[ "$1" = ps ] && { echo oa-console-1; exit 0; }\n[ "$1" = logs ] && { echo said; exit 0; }\nexit 1\n')
    fake.chmod(0o755)
    (tmp_path / "checkout" / "deploy").mkdir(parents=True)
    script = tmp_path / "checkout" / "deploy" / "keep-logs.sh"
    shutil.copy(REPO / "deploy/keep-logs.sh", script)

    def kept(**env: str) -> None:
        base = {"PATH": f"{fake.parent}:{os.environ['PATH']}", "HOME": str(tmp_path / "home")}
        subprocess.run(["bash", str(script), "oa"], env={**base, **env}, check=True, capture_output=True)

    kept()
    assert (tmp_path / "home" / ".openassist" / "logs" / "oa" / "last" / "oa-console-1.log.gz").is_file()
    (tmp_path / "checkout" / ".env").write_text(f"OPENASSIST_HOME={tmp_path}/kept\n", encoding="utf-8")
    kept()
    assert (tmp_path / "kept" / "logs" / "oa" / "last" / "oa-console-1.log.gz").is_file()
    kept(OPENASSIST_HOME=str(tmp_path / "given"))
    assert (tmp_path / "given" / "logs" / "oa" / "last" / "oa-console-1.log.gz").is_file()
    kept(OPENASSIST_HOME=str(tmp_path / "given"), OPENASSIST_LOG_DIR=str(tmp_path / "out"))
    assert (tmp_path / "out" / "oa" / "last" / "oa-console-1.log.gz").is_file()
