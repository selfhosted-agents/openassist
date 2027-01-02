""""Tidy memory now" plans then acts: the preview says what the tidy-up would keep."""

from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from core.memory.adapters import clock, folder
from tests.doubles import fresh_db, set_cap, use_job_model

KEEP = "CODEWORD-TIDY1 is the name of my kayak"
PASSPORT = "My passport number is X7731904"
PIN = "Replies stay short."


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    for name in ("HOME", "OPENASSIST_AUDIT_DIR", "OPENASSIST_VAULT_AUDIT_DIR", "OPENASSIST_MEMWRITE_DIR",
                 "OPENASSIST_MEMORY_SNAPSHOT_DIR"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-tidy")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    set_cap(monkeypatch, "ask_claims", 1000)
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-tidy"})
    return client


class Scripted:
    provider = "ollama-local"

    def __init__(self):
        self.calls = 0
        self.promote = [{"from": f"D{i}", "claim": c, "quote": c} for i, c in enumerate((KEEP, PASSPORT), start=1)]

    def chat(self, messages, **kwargs):
        from core.inference.model import ChatResult

        self.calls += 1
        plan = {"promote": self.promote, "supersede": []}
        return ChatResult(text=json.dumps(plan), model="scripted", provider=self.provider, tokens_in=1, tokens_out=1)


def _world(api, monkeypatch) -> Scripted:
    day = clock.memory_day(days_ago=0)
    lines = "\n".join(f"- {c} — [own] you, chat, {day}" for c in (KEEP, PASSPORT))
    assert api.put(f"/api/v1/memory/notes/memory/{day}.md", json={"text": f"# {day}\n{lines}\n"}).status_code == 200
    head = f"# Memory\n\n## Pinned\n- {PIN} — [own] pin of a1, you, {day}\n- {PIN} — [own] pin of a2, you, {day}\n\n## Facts\n"
    assert api.put("/api/v1/memory/notes/MEMORY.md", json={"text": head}).status_code == 200
    model = Scripted()
    use_job_model(monkeypatch, model)
    return model


def _tidy(api, body: dict) -> dict:
    """One tidy step as the page takes it: started, then read back until it is done."""
    started = api.post("/api/v1/memory/curate", json=body)
    assert started.status_code == 200, started.text
    said, deadline = started.json(), time.monotonic() + 30
    while said["running"]:
        assert time.monotonic() < deadline, f"the tidy step never finished: {said}"
        time.sleep(0.02)
        said = api.get(f"/api/v1/memory/curate/jobs/{said['job']}").json()
    return said


def _files() -> dict[str, str]:
    return {e["path"]: folder.read(e["path"]) for e in folder.tree()} | {
        folder.PENDING_FILE: folder.read(folder.PENDING_FILE) if (folder.claims(folder.PENDING_FILE)) else ""}


def test_the_preview_says_what_it_would_do_and_writes_nothing(api, monkeypatch):
    _world(api, monkeypatch)
    before = _files()
    body = _tidy(api, {"preview": True})
    assert body["status"] == "ok" and body["plan"], body
    assert body["day"] == clock.memory_day(days_ago=0), "it reads today's note, where the flush files what was said since 03:00, and says so"
    said = {(d["decision"], d["claim"]) for d in body["decisions"]}
    assert {("promoted", KEEP), ("pending-head", PASSPORT), ("struck", PIN)} <= said
    assert _files() == before, "the preview wrote to memory"
    assert [r for r in api.get("/api/v1/memory/changes").json() if r["by"] == "curator"] == []


def test_facts_read_from_outside_are_left_out_not_held_for_you_and_the_count_is_the_folds(api, monkeypatch):
    """Suggestions asks nothing about such a fact: it is in the closed fold "Read from outside", whether it was for the head or an area."""
    day, lake, tap = clock.memory_day(days_ago=0), "CODEWORD-LAKE2 is the name of the lake with the canoes", "The boiler tap is behind the blue panel"
    lines = "\n".join([f"- {PASSPORT} — [own] you, chat, {day}", *(f"- {c} — [tainted-derived] you, chat, {day}" for c in (lake, tap))])
    assert api.put(f"/api/v1/memory/notes/memory/{day}.md", json={"text": f"# {day}\n{lines}\n"}).status_code == 200
    assert api.put("/api/v1/memory/notes/memory/areas/home.md", json={"text": "# Home\n"}).status_code == 200
    model = Scripted()
    model.promote = [{"from": "D1", "claim": PASSPORT, "quote": PASSPORT}, {"from": "D2", "claim": lake, "quote": lake},
                     {"from": "D3", "claim": tap, "quote": tap, "area": "home"}]
    use_job_model(monkeypatch, model)
    seen = _tidy(api, {"preview": True})
    assert {d["claim"]: d.get("outside", False) for d in seen["decisions"]} == {PASSPORT: False, lake: True, tap: True}
    made = _tidy(api, {"plan": seen["plan"]})
    held = api.get("/api/v1/memory/pending").json()["held"]
    assert sorted(h["kind"] for h in held if h["lineage"] == "tainted-derived") == ["area home", "promote (tainted-derived)"]
    what = next(r["what"] for r in api.get("/api/v1/memory/changes").json() if r["run"] == made["trace_id"])
    assert what == "Held 1 for you, left out 2 facts read from outside (in Suggestions, under Read from outside)"


def test_a_private_fact_said_both_by_you_and_from_outside_is_left_out_as_suggestions_reads_it(api, monkeypatch):
    """Suggestions reads a held line by the weakest day line that says it, so the preview and the row say the same, not the first line's label."""
    day = clock.memory_day(days_ago=0)
    lines = "\n".join([f"- {PASSPORT} — [own] you, chat, {day}", f"- {PASSPORT} — [tainted-derived] you, chat, {day}"])
    assert api.put(f"/api/v1/memory/notes/memory/{day}.md", json={"text": f"# {day}\n{lines}\n"}).status_code == 200
    model = Scripted()
    model.promote = [{"from": "D1", "claim": PASSPORT, "quote": PASSPORT}]
    use_job_model(monkeypatch, model)
    seen = _tidy(api, {"preview": True})
    assert {d["claim"]: d.get("outside", False) for d in seen["decisions"]} == {PASSPORT: True}
    made = _tidy(api, {"plan": seen["plan"]})
    assert [h["lineage"] for h in api.get("/api/v1/memory/pending").json()["held"]] == ["tainted-derived"]
    what = next(r["what"] for r in api.get("/api/v1/memory/changes").json() if r["run"] == made["trace_id"])
    assert what == "Left out 1 fact read from outside (in Suggestions, under Read from outside)"


def test_a_held_strike_is_read_from_outside_as_suggestions_reads_it(tmp_path, monkeypatch):
    """The struck day line is not there to vouch for the copy, so Suggestions files it under Read from outside; the preview and the stored line say so too."""
    from core.memory.app import curate as curate_mod
    from core.memory.app import pending as pending_mod
    from core.memory.domain import lineage
    from tests.doubles import write_note

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    day = "2026-09-23"
    write_note("MEMORY.md", f"# MEMORY\n- The NAS is called wrenlow — curation, from memory/{day}.md")
    write_note(f"memory/{day}.md", f"# {day}\n- The NAS is called wrenlow — [own] you, chat, {day}\n")
    [claim] = folder.claims(f"memory/{day}.md")
    folder.supersede(conn, claim.path, claim.line_no, actor="owner:chat", trace_id="f")
    seen = curate_mod.curate(conn, trace_id="c0", day=day, asker=None, attended=False, preview=True)
    assert [d.get("outside") for d in seen.decisions] == [True]
    curate_mod.curate(conn, trace_id="c1", day=day, asker=None, attended=False)
    assert [h.lineage for h in pending_mod.held()] == [lineage.DERIVED]
    assert [c.lineage for c in folder.claims(folder.PENDING_FILE)] == [lineage.DERIVED]
    conn.close()


def test_the_row_counts_what_was_held_and_left_out_beside_a_drop_an_update_or_a_merge():
    from core.memory.domain import changes

    held = ", held 1 for you, left out 2 facts read from outside (in Suggestions, under Read from outside)"
    for edit, said in ((changes.Edit(removed=[("old", "stale")]), "Dropped a stale claim"),
                       (changes.Edit(added=[("new", "s")], removed=[("old", "why")]), "Updated a claim"),
                       (changes.Edit(added=[("new", "s")], removed=[("a", "why"), ("b", "why")]), "Merged 2 claims into one")):
        edit.held, edit.outside = 3, 2
        assert changes.sentence("curator", edit) == said + held
    assert changes.sentence("curator", changes.Edit(held=1, outside=1)) == "Left out 1 fact read from outside (in Suggestions, under Read from outside)"


def test_a_day_with_nothing_in_its_note_is_named_so_the_page_can_say_what_it_read(api, monkeypatch):
    """A fact added yesterday is the night's, so "Nothing needs tidying" has to say which notes it looked at."""
    model = Scripted()
    use_job_model(monkeypatch, model)
    body = _tidy(api, {"preview": True})
    assert body["status"] == "ok" and not [d for d in body["decisions"] if d["decision"] == "promoted"], body
    assert body["day"] == clock.memory_day(days_ago=0) and model.calls == 0


def test_changes_names_a_tidy_you_ran_yours_and_a_scheduled_run_overnight(api, monkeypatch, tmp_path):
    from contextlib import closing
    from types import SimpleNamespace

    from core.db import migrate as migrations
    from core.jobs import builtin

    _world(api, monkeypatch)
    made = _tidy(api, {"plan": _tidy(api, {"preview": True})["plan"]})
    job = SimpleNamespace(name="curate", tier="cheap", task="extract yesterday and curate")
    with closing(migrations.connect(tmp_path / "openassist.db")) as conn:
        runs = {"night": builtin.run_curate_job(conn, job, tapped=False).trace_id, "run now": builtin.run_curate_job(conn, job, tapped=True).trace_id}
        # A run that kept nothing is no change; one that did not finish has its row, which is how the feed shows who started it.
        with conn:
            conn.execute("UPDATE runs SET status = 'failed' WHERE trace_id IN (?, ?)", tuple(runs.values()))
    by = {r["run"]: r["by"] for r in api.get("/api/v1/memory/changes").json()}
    assert by[made["trace_id"]] == "you"
    assert by[runs["run now"]] == "you", "Run now is the owner's press"
    assert by[runs["night"]] == "curator", "the clock's own run is the overnight tidy-up"


def test_changes_names_the_extraction_after_a_quiet_chat_after_your_chat_not_the_overnight_run(api, monkeypatch, tmp_path):
    """The gap step's idle extraction (`builtin.flush_idle`) runs in the day, under the same job as the overnight pass; its row says what it is, and so do the rows
    it made before the run was tagged (they carry the task it was filed under)."""
    from contextlib import closing
    from types import SimpleNamespace

    from core.db import migrate as migrations
    from core.jobs import builtin
    from core.memory import ports as memory_types

    _world(api, monkeypatch)
    job = SimpleNamespace(name="curate", tier="cheap", task="extract yesterday and curate")
    with closing(migrations.connect(tmp_path / "openassist.db")) as conn:
        tagged = builtin._run_maintenance_job(conn, job, work=lambda conn, trace_id: "kept nothing", source=memory_types.IDLE_SOURCE).trace_id
        older = builtin._run_maintenance_job(conn, SimpleNamespace(name="curate", tier="cheap", task=memory_types.IDLE_TASK), work=lambda conn, trace_id: "kept nothing").trace_id
        overnight = builtin._run_maintenance_job(conn, job, work=lambda conn, trace_id: "kept nothing").trace_id
        with conn:
            conn.execute("UPDATE runs SET status = 'failed' WHERE trace_id IN (?, ?, ?)", (tagged, older, overnight))
    by = {r["run"]: r["by"] for r in api.get("/api/v1/memory/changes").json()}
    assert (by[tagged], by[older], by[overnight]) == ("idle", "idle", "curator")


def test_flush_idle_files_its_run_as_the_idle_one(monkeypatch):
    from core.jobs import builtin
    from core.memory import ports as memory_types

    seen = {}
    monkeypatch.setattr(builtin.flush_mod, "due", lambda conn: ["s1"])
    monkeypatch.setattr(builtin, "_run_maintenance_job", lambda conn, job, **kwargs: seen.update(job=job, **kwargs))
    builtin.flush_idle(object())
    assert (seen["source"], seen["job"].task) == (memory_types.IDLE_SOURCE, memory_types.IDLE_TASK) and not seen.get("by_hand")


def test_the_confirm_makes_the_plan_once_with_no_second_ask_and_one_undo_takes_it_back(api, monkeypatch):
    model = _world(api, monkeypatch)
    plan = _tidy(api, {"preview": True})["plan"]
    asked = model.calls
    made = _tidy(api, {"plan": plan})
    assert made["status"] == "ok", made
    assert model.calls - asked <= 1, "the confirm asked the model for its curation plan again"   # the search keys may ask once
    live = [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]
    assert live.count(PIN) == 1 and KEEP in live and PASSPORT not in live
    assert api.post("/api/v1/memory/curate", json={"plan": plan}).status_code == 409, "a plan was made twice"
    [row] = [r for r in api.get("/api/v1/memory/changes").json() if r["run"] == made["trace_id"]]
    assert row["revertible"]
    assert api.post(f"/api/v1/memory/changes/{row['run']}/revert").status_code == 200
    assert KEEP not in [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]


def test_memory_that_changed_since_the_preview_makes_nothing(api, monkeypatch):
    _world(api, monkeypatch)
    plan = _tidy(api, {"preview": True})["plan"]
    day = clock.memory_day(days_ago=0)
    text = folder.read(folder.daily_path(day)) + f"- I moved to Dunmore — [own] you, chat, {day}\n"
    assert api.put(f"/api/v1/memory/notes/memory/{day}.md", json={"text": text}).status_code == 200
    head = folder.read(folder.MEMORY_FILE)
    made = _tidy(api, {"plan": plan})
    assert made["status"] == "failed" and "changed since the preview" in made["what"], made
    assert folder.read(folder.MEMORY_FILE) == head


BOAT = "My kayak is moored at the north pier of the lake"
BOAT_TOO = "My kayak is moored at the north pier of the lake in summer"


class Consolidating(Scripted):
    """`Scripted`, and for a consolidation ask: merge the two kayak lines, found by their place in the listing it was sent."""

    def chat(self, messages, **kwargs):
        from core.inference.model import ChatResult

        said = str(messages[-1]["content"])
        if "MEMORY.md's claims" not in said:
            return super().chat(messages, **kwargs)
        self.calls += 1
        refs = [line.split(":", 1)[0] for line in said.splitlines() if line.endswith((f": {BOAT}", f": {BOAT_TOO}"))]
        plan = {"merge": [{"lines": refs, "claim": BOAT_TOO}], "supersede": []}
        return ChatResult(text=json.dumps(plan), model="scripted", provider=self.provider, tokens_in=1, tokens_out=1)


def test_a_confirm_on_a_full_memory_makes_the_previews_merges_after_its_own_strikes(api, monkeypatch):
    """The confirm's strikes landed before its consolidation ask."""
    _world(api, monkeypatch)
    model = Consolidating()
    use_job_model(monkeypatch, model)
    day = clock.memory_day(days_ago=0)
    held = f"# Pending\n- promote: {BOAT} again — [own] you, chat, {day}\n"
    note = folder.read(folder.daily_path(day)) + f"- ~~{BOAT} again — [own] you, chat, {day}~~ superseded {day}\n"
    head = folder.read(folder.MEMORY_FILE) + "".join(f"- {c} — [own] you, chat, {day}\n" for c in (BOAT, BOAT_TOO))
    for path, text in ((folder.PENDING_FILE, held), (folder.daily_path(day), note), (folder.MEMORY_FILE, head)):
        assert api.put(f"/api/v1/memory/notes/{path}", json={"text": text}).status_code == 200, path
    live = len("\n".join(line for line in head.splitlines() if not folder.is_struck(line)).encode())
    set_cap(monkeypatch, "memory_md_bytes", live - len(f"- {PIN} — [own] pin of a2, you, {day}\n") - 1)  # still full once the pin goes
    shown = _tidy(api, {"preview": True})
    said = {(d["decision"], d["claim"]) for d in shown["decisions"]}
    assert {("struck", PIN), ("consolidated", BOAT), ("consolidated", BOAT_TOO), ("struck", f"{BOAT} again")} <= said, said
    made = _tidy(api, {"plan": shown["plan"]})
    assert made["status"] == "ok", made
    kept = [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]
    assert kept.count(PIN) == 1 and BOAT not in kept and kept.count(BOAT_TOO) == 1, kept
    assert not [c for c in folder.claims(folder.PENDING_FILE) if not c.struck and BOAT in c.text], "the held line the owner struck stays waiting"


class Slow(Scripted):
    """`Scripted`, held at its first ask until the test lets it answer, as a local model takes minutes; it tries a write of its own
    while it is held, which a run holding SQLite's write lock across the ask would refuse."""

    def __init__(self, db):
        super().__init__()
        self.db, self.asked, self.go, self.wrote = db, threading.Event(), threading.Event(), None

    def chat(self, messages, **kwargs):
        if self.wrote is None:
            other = sqlite3.connect(self.db, timeout=0.2)
            try:
                other.execute("BEGIN IMMEDIATE")
                other.rollback()
                self.wrote = True
            except sqlite3.OperationalError as exc:
                self.wrote = f"{exc}"
            finally:
                other.close()
            self.asked.set()
            assert self.go.wait(30), "the test never let the model answer"
        return super().chat(messages, **kwargs)


def test_a_preview_that_takes_minutes_answers_at_once_and_starves_no_other_request(api, monkeypatch, tmp_path):
    """The preview was answered in the request, so a local model's minutes outlived the page's 20 s and no plan was ever shown."""
    _world(api, monkeypatch)
    model = Slow(tmp_path / "openassist.db")
    use_job_model(monkeypatch, model)
    try:
        started = api.post("/api/v1/memory/curate", json={"preview": True}).json()
        assert started["running"] and started["kind"] == "preview" and "plan" not in started, started
        assert model.asked.wait(10), "the preview never asked the model"
        assert model.wrote is True, f"the preview held the database's write lock while the model thought: {model.wrote}"
        assert api.get("/api/v1/memory/notes").status_code == 200
        assert api.put("/api/v1/memory/notes/memory/areas/boats.md", json={"text": "# Boats\n"}).status_code == 200
        again = api.post("/api/v1/memory/curate", json={"preview": True}).json()
        assert again["job"] == started["job"] and again["running"], "a second tap started a second model run"
        assert api.post("/api/v1/memory/curate", json={"plan": "nope"}).status_code == 409
        read = api.get(f"/api/v1/memory/curate/jobs/{started['job']}").json()
        assert read["running"] and read["elapsed_ms"] >= 0, read
    finally:
        model.go.set()
    deadline = time.monotonic() + 30
    while (done := api.get(f"/api/v1/memory/curate/jobs/{started['job']}").json())["running"]:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert done["status"] == "ok" and done["plan"], done
    assert api.get("/api/v1/memory/curate/jobs/unknown").status_code == 404


def test_a_confirm_sent_while_a_preview_runs_is_refused_and_still_makes_its_plan_after(api, monkeypatch, tmp_path):
    """The confirm took its plan and was handed the running preview, whose `ok` the page read as the tidy made; nothing was."""
    _world(api, monkeypatch)
    plan = _tidy(api, {"preview": True})["plan"]
    model = Slow(tmp_path / "openassist.db")
    use_job_model(monkeypatch, model)
    try:
        started = api.post("/api/v1/memory/curate", json={"preview": True}).json()
        assert model.asked.wait(10), "the second preview never asked the model"
        busy = api.post("/api/v1/memory/curate", json={"plan": plan})
        assert busy.status_code == 409 and busy.json()["error"] == "busy", busy.text
    finally:
        model.go.set()
    deadline = time.monotonic() + 30
    while api.get(f"/api/v1/memory/curate/jobs/{started['job']}").json()["running"]:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    made = _tidy(api, {"plan": plan})
    assert made.get("ran") and made["status"] == "ok", made
    assert KEEP in [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]


def test_a_confirm_of_another_plan_while_one_is_made_is_refused_and_its_plan_stays_confirmable(api, monkeypatch):
    """Two confirms of different plans both passed the door's `running()` check."""
    from core.jobs import builtin as builtin_mod
    from core.jobs import tidyplan

    _world(api, monkeypatch)
    plan_a, plan_b = (_tidy(api, {"preview": True})["plan"] for _ in range(2))
    entered, go, real = threading.Event(), threading.Event(), builtin_mod.apply_tidy

    def held(c, plan):
        entered.set()
        assert go.wait(30), "the test never let the apply finish"
        return real(c, plan)

    monkeypatch.setattr(builtin_mod, "apply_tidy", held)
    # The window: B's check ran before A's job was there, so a check outside the lock that starts the job says nothing runs.
    monkeypatch.setattr(tidyplan, "running", lambda: None)
    try:
        made_a = api.post("/api/v1/memory/curate", json={"plan": plan_a}).json()
        assert entered.wait(10), "control: plan A's apply never started"
        second = api.post("/api/v1/memory/curate", json={"plan": plan_b})
        assert second.status_code == 409 and second.json()["error"] == "busy", f"plan B's confirm was answered {second.text}, A's job is {made_a['job']}"
    finally:
        go.set()
    deadline = time.monotonic() + 30
    while api.get(f"/api/v1/memory/curate/jobs/{made_a['job']}").json()["running"]:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    again = _tidy(api, {"plan": plan_b})
    assert again.get("ran") and again["job"] != made_a["job"], f"plan B was lost: {again}"
