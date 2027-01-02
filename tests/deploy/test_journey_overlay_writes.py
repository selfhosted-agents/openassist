"""The idle-flush hold leaves the routing overlay at the table's mode, and the volume wall still names a drift."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
WALL = "a second run of the volume initializer changes no owner or mode"
PATH = "/v/policy/routing.json"


def test_a_file_the_hold_creates_is_born_at_the_rails_mode_under_the_service_umask(journey, tmp_path, monkeypatch):
    policy = tmp_path / "policy"
    policy.mkdir()
    policy.chmod(0o750)                                  # the table's `policy` row: not group-writable
    env = {**os.environ, "OPENASSIST_POLICY_DIR": str(policy), "OPENASSIST_IN_CONTAINER": "1",
           "OPENASSIST_DATA_DIR": str(tmp_path / "state"), "PYTHONPATH": str(REPO)}
    env.pop("OPENASSIST_ROUTING_OVERLAY", None)

    def in_console(python: str, timeout: int = 60, stdin: str | None = None) -> str:
        done = subprocess.run([sys.executable, "-c", journey._AS_THE_SERVICE + python],
                              env=env, cwd=REPO, capture_output=True, text=True, check=False)
        return done.stdout + done.stderr

    monkeypatch.setattr(journey, "in_console", in_console)
    target = policy / "routing.json"

    held = journey._hold_the_idle_flush()
    assert held.get("held"), held
    assert target.stat().st_mode & 0o7777 == 0o640
    assert not [p for p in policy.iterdir() if p != target], "a temp file was left behind"


def _wall(journey, monkeypatch, before, after):
    said: list[tuple[str, bool, str]] = []
    snaps = iter([before, after])
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.append((label, ok, detail)))
    monkeypatch.setattr(journey, "_volume_snapshot", lambda: next(snaps))
    monkeypatch.setattr(journey, "compose", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    journey.assert_every_volume_belongs_to_the_table_and_a_second_init_changes_nothing()
    return {label: (ok, detail) for label, ok, detail in said}[WALL]


def test_the_volume_wall_still_names_a_mode_or_owner_that_changed_between_the_snapshots(journey, monkeypatch):
    table = journey.read_uid_table()
    base = {f"/v/{n}": (table["services"][o], table["group"], int(d, 8)) for n, (o, d, _f) in table["volumes"].items()}
    console, gid = table["services"]["console"], table["group"]
    before = {**base, PATH: (console, gid, 0o660)}

    ok, _ = _wall(journey, monkeypatch, before, dict(before))
    assert ok, "the control: nothing changed, the wall holds"

    ok, detail = _wall(journey, monkeypatch, before, {**before, PATH: (console, gid, 0o640)})
    assert not ok and PATH in detail and "0660" in detail and "0640" in detail

    ok, detail = _wall(journey, monkeypatch, before, {**before, PATH: (console + 1, gid, 0o660)})
    assert not ok and PATH in detail
