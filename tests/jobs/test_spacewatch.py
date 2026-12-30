"""The scheduler's step that reads the spaces' watch rules (`core/jobs/spacewatch.py`, P3-19)."""

from __future__ import annotations

from core.db import migrate as migrations
from core.jobs import spacewatch
from core.plugins.ports import Read, Standing
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.domain.manifest import parse
from tests.spaces.test_manifest import HOMELAB

NODES = {"nodes": [{"node": "node1", "status": "online"}]}


class Reads:
    def __init__(self, on: bool = True) -> None:
        self.on, self.asked = on, []

    def standing(self, plugin, tool):
        return Standing(self.on, "" if self.on else "off")

    def read(self, plugin, tool, args, *, on_behalf):
        self.asked.append((plugin, tool, on_behalf))
        return Read(NODES)


def test_the_step_reads_a_due_rule_on_the_daemons_database_and_leaves_the_daemons_connection_open(db):
    path = db.execute("PRAGMA database_list").fetchone()[2]
    SqliteSpaces(lambda: migrations.connect(path)).save(parse(HOMELAB), "checked:homelab")
    reads = Reads()
    ran = spacewatch.run_step(spacewatch.file_of(db), reads)
    assert [(r.space, r.rule, r.says) for r in ran] == [("homelab", "hosts", "")]
    assert reads.asked == [("proxmox", "list_nodes", "homelab:hosts")]
    assert SqliteResults(lambda: migrations.connect(path)).of("homelab")["hosts"].data == NODES
    assert db.execute("SELECT 1").fetchone()[0] == 1, "the daemon's own connection was not closed by the step"


def test_the_step_reads_nothing_while_the_tool_does_not_stand(db):
    path = db.execute("PRAGMA database_list").fetchone()[2]
    SqliteSpaces(lambda: migrations.connect(path)).save(parse(HOMELAB), "checked:homelab")
    reads = Reads(on=False)
    assert spacewatch.run_step(spacewatch.file_of(db), reads) == [] and reads.asked == []


def test_a_watch_paused_on_a_rejected_key_marks_the_plugin_and_tells_the_owner_once(db):
    from core.plugins.adapters.keys import KeyRefusals

    path = db.execute("PRAGMA database_list").fetchone()[2]
    SqliteSpaces(lambda: migrations.connect(path)).save(parse(HOMELAB), "checked:homelab")

    class Refused(Reads):
        def read(self, plugin, tool, args, *, on_behalf):
            super().read(plugin, tool, args, on_behalf=on_behalf)
            return Read(None, "list_nodes reported a failure: 401 Bad credentials")

    for _ in range(4):
        spacewatch.run_step(spacewatch.file_of(db), Refused())
        db.execute("UPDATE space_watch_results SET at = 0")           # every pass finds the rule due by its clock
        db.commit()

    told = db.execute("SELECT label, detail FROM operations WHERE kind = 'notice'").fetchall()
    assert len(told) == 1 and "proxmox" in told[0]["label"], [dict(r) for r in told]
    assert "/vault?replace=proxmox" in told[0]["detail"] and "paused" in told[0]["detail"]
    assert "proxmox" in KeyRefusals(lambda: migrations.connect(path)).all(), "the Connectors page says its key was rejected"


def test_a_paused_watch_of_a_plugin_that_signs_in_links_the_bell_to_its_sign_in_not_the_vault(db, monkeypatch):
    path = db.execute("PRAGMA database_list").fetchone()[2]
    SqliteSpaces(lambda: migrations.connect(path)).save(parse(HOMELAB), "checked:homelab")
    monkeypatch.setattr(spacewatch, "_signs_in", lambda plugin: True)

    class Refused(Reads):
        def read(self, plugin, tool, args, *, on_behalf):
            return Read(None, "list_nodes reported a failure: 401 Bad credentials")

    for _ in range(2):
        spacewatch.run_step(spacewatch.file_of(db), Refused())
        db.execute("UPDATE space_watch_results SET at = 0")
        db.commit()
    (told,) = db.execute("SELECT detail FROM operations WHERE kind = 'notice'").fetchall()
    assert "/plugins/proxmox#plugin-sign-in" in told["detail"] and "/vault" not in told["detail"] and "Sign in" in told["detail"]
