"""What the owner changed on a plugin, kept for its activity (`adapters/changes.py`, migration 120)."""

from __future__ import annotations

import itertools

from core.db import migrate as migrations
from core.plugins.adapters import changes as changes_mod
from tests.doubles import fresh_db


def kept(tmp_path, monkeypatch):
    """The log over a fresh database, stamping each line one second after the one before."""
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    clock = itertools.count(1_000, 1_000)
    monkeypatch.setattr(changes_mod, "now_ms", lambda: next(clock))
    return changes_mod.PluginChanges(lambda: migrations.connect(db))


def test_a_change_is_recorded_with_its_time_and_read_back_newest_first(tmp_path, monkeypatch):
    log = kept(tmp_path, monkeypatch)
    log.record("widgets", "You lowered the tier from high to medium.")
    log.record("widgets", "You set the runtime to runsc.")
    assert [(row.at_ms, row.says) for row in log.recent("widgets", 20)] == [
        (2_000, "You set the runtime to runsc."), (1_000, "You lowered the tier from high to medium.")]


def test_a_plugins_rows_are_its_own_and_a_limit_cuts_the_oldest(tmp_path, monkeypatch):
    log = kept(tmp_path, monkeypatch)
    for n in range(5):
        log.record("widgets", f"line {n}")
    log.record("gadgets", "another connector's")
    assert [row.says for row in log.recent("widgets", 2)] == ["line 4", "line 3"]
    assert [row.says for row in log.recent("gadgets", 20)] == ["another connector's"] and log.recent("nobody", 20) == ()


def test_only_the_newest_rows_of_a_plugin_are_kept_and_another_plugins_are_not_touched(tmp_path, monkeypatch):
    monkeypatch.setattr(changes_mod, "KEEP", 3)
    log = kept(tmp_path, monkeypatch)
    log.record("gadgets", "kept")
    for n in range(1, 7):
        log.record("widgets", f"line {n}")
    assert [row.says for row in log.recent("widgets", 20)] == ["line 6", "line 5", "line 4"]
    assert [row.says for row in log.recent("gadgets", 20)] == ["kept"]
