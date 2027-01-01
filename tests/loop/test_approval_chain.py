"""A paused turn, the message sent while it waits, and the tap that resumes it."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.agent.loop import replay as replay_mod
from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunOutcome
from core.util.fingerprint import input_sha256
from core.sessions import store as sessions_mod
from core.types import now_ms
from tests.doubles import fresh_db, shown, wait_for_the_leg
from core.agent.loop.bootstrap import SCHEDULER_LOOP

TOKEN = "chain-test-token"
NS = "work"
CWD = "/data/scratch/chain"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


def _card(conn, trace: str, span: str) -> int:
    """One held `web_search`, spooled the way the guard spools it so a tap can bind it."""
    from core.security import decision_mac
    from core.security import previews

    args = {"query": span}
    digest = f"web_search {span}"
    sha = input_sha256("web_search", args, NS, CWD)
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (trace, span, NS, "web_search", "irreversible-needs-approval", "leaves the box",
         now_ms(), digest, sha, CWD))
    conn.commit()
    previews.record_preview(conn, span_id=span, trace_id=trace, preview={
        "kind": "tool_call", "ns": NS, "tool": "web_search", "action": digest,
        "arguments": json.dumps(args),
        "preview_mac": decision_mac.preview_tag(trace_id=trace, span_id=span, tool="web_search",
                                                action=digest, content_sha256=sha)})
    return int(cur.lastrowid)


def _held(conn, session_id: str, *, trace: str = "t-weather",
          spans: tuple[str, ...] = ("toolu_search",),
          question: str = "what is the weather today"):
    """The question, its run parked on the newest of `spans`' cards, and the pause bubble."""
    asked = sessions_mod.append(conn, session_id, "user", question)
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "conversation_id, source) VALUES (?,?,?,?,?,?,?,?,?)",
        (trace, question, NS, "cheap", "ollama", now_ms(), "running", session_id, "chat"))
    replay_mod.checkpoint(conn, trace, "messages", [{"role": "user", "content": question}])
    cards = [_card(conn, trace, span) for span in spans]
    status, said = run_mod.park_if_paused(conn, trace, "ok", "")
    assert status == "needs_approval"
    conn.execute("UPDATE runs SET status = ?, output = ? WHERE trace_id = ?",
                 (status, said, trace))
    conn.commit()
    bubble = sessions_mod.append(conn, session_id, "assistant", said, trace_id=trace,
                                 status=status)
    return asked, bubble, cards


def _leg_answers(monkeypatch, answer: str = "64°F now, 42°F tonight.") -> None:
    async def executed(task, route, ctx, sink, **kwargs):
        return "ok", answer, 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", executed)


def _frames(monkeypatch) -> list[tuple[str, str, dict]]:
    from core.agent.loop import runbus

    seen: list[tuple[str, str, dict]] = []
    real = runbus.publish

    def publish(trace_id, name, payload=None, *a, **k):
        seen.append((trace_id, name, payload or {}))
        return real(trace_id, name, payload, *a, **k)

    monkeypatch.setattr(runbus, "publish", publish)
    return seen


def _approve(client, approval_id: int):
    return client.post(f"/api/v1/approvals/{approval_id}/decide",
                       json={"content_sha256": shown(client, approval_id),
                             "decision": "approve"})


def test_a_message_sent_while_the_card_waits_does_not_take_the_answer(wired, monkeypatch):
    """The owner's repro."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="weather").id
    asked, bubble, (card,) = _held(conn, session_id)
    second = sessions_mod.append(conn, session_id, "user", "?")
    replied = sessions_mod.append(conn, session_id, "assistant", "Still waiting on the card.",
                                  trace_id="t-second", status="ok")
    _leg_answers(monkeypatch)
    frames = _frames(monkeypatch)

    decided = _approve(client, card)
    assert decided.status_code == 200 and decided.json()["resumed"] is True, decided.text
    wait_for_the_leg("t-weather")

    rows = conn.execute("SELECT id, parent_id, content, status FROM messages "
                        "WHERE trace_id = 't-weather'").fetchall()
    assert [r["id"] for r in rows] == [bubble.id], 'the answer did not land in the pause bubble'
    assert rows[0]["parent_id"] == asked.id, "the answer moved away from its question"
    assert rows[0]["status"] == "ok" and "64°F" in rows[0]["content"]
    assert sessions_mod.get(conn, session_id).head_id == replied.id, "recording the answer moved the owner's view"
    on_screen = [r["id"] for r in sessions_mod.head_path(conn, session_id)]
    assert on_screen == [asked.id, bubble.id, second.id, replied.id]
    done = [p for t, n, p in frames if t == "t-weather" and n == "done"]
    assert done and done[-1].get("message_id") == bubble.id, (
        f"the resume's done frame does not name the bubble it answers: {done}")


def test_a_leg_that_pauses_again_rewrites_the_same_bubble(wired):
    """A turn that does two irreversible things asks twice."""
    _, conn = wired
    session_id = sessions_mod.create(conn, title="twice").id
    asked, bubble, _ = _held(conn, session_id)
    later = sessions_mod.append(conn, session_id, "user", "and tomorrow?")

    sessions_mod.record_outcome(conn, "t-weather", RunOutcome(
        "t-weather", "needs_approval", "Paused: web_fetch needs your approval."))

    rows = conn.execute("SELECT id, content, status FROM messages "
                        "WHERE trace_id = 't-weather'").fetchall()
    assert [(r["id"], r["status"]) for r in rows] == [(bubble.id, "needs_approval")]
    assert "web_fetch" in rows[0]["content"]
    assert sessions_mod.get(conn, session_id).head_id == later.id
    assert sessions_mod.pause_bubble(conn, "t-weather") == bubble.id, (
        "the rewritten pause is not the one the next resume will answer into")


def test_the_search_index_follows_the_rewrite(wired):
    """`append` indexes a new row through `messages_ai`; an UPDATE is indexed by `messages_au`."""
    _, conn = wired
    session_id = sessions_mod.create(conn, title="indexed").id
    _, bubble, _ = _held(conn, session_id)
    sessions_mod.record_outcome(conn, "t-weather", RunOutcome(
        "t-weather", "ok", "Umbrellas recommended after noon."))

    def found(word: str) -> list[int]:
        return [r[0] for r in conn.execute(
            "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?", (word,))]

    assert found("umbrellas") == [bubble.id]
    assert bubble.id not in found("paused")


def test_a_run_with_no_parked_bubble_still_gets_its_answer(wired):
    """The fallback: a run that ended in error and is resumed from a terminal has no pause to write into."""
    _, conn = wired
    session_id = sessions_mod.create(conn, title="crashed").id
    sessions_mod.append(conn, session_id, "user", "summarise it")
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "conversation_id, source) VALUES (?,?,?,?,?,?,?,?,?)",
        ("t-crashed", "summarise it", NS, "cheap", "ollama", now_ms(), "error",
         session_id, "chat"))
    conn.commit()
    failed = sessions_mod.append(conn, session_id, "assistant", "It stopped.",
                                 trace_id="t-crashed", status="error")

    sessions_mod.record_outcome(conn, "t-crashed", RunOutcome("t-crashed", "ok", "Done now."))

    rows = conn.execute("SELECT id, content, status FROM messages WHERE trace_id = "
                        "'t-crashed' ORDER BY id").fetchall()
    assert [(r["id"], r["status"]) for r in rows][0] == (failed.id, "error")
    assert [r["content"] for r in rows][1:] == ["Done now."]


def _challenged(conn, trace: str, span: str) -> None:
    """The loop's record of a call its critic sent back: a `tool_call` span, `challenged`."""
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tool, allowed, status, outcome) "
        "VALUES (?,?,?,?,?,?,?,?)", (trace, span, "tool_call", now_ms(), "web_search", 0,
                                     "challenged", "sent_back"))
    conn.commit()


def _undecided(conn, trace: str) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT id FROM approvals WHERE trace_id = ? AND decided_at IS NULL ORDER BY id",
        (trace,))]


def test_a_challenged_then_reissued_call_leaves_one_live_card(wired):
    """The morning's shape: the critic challenged `web_search`, the model issued the call it now pauses on."""
    from core.security import audit as audit_mod
    from core.security import supersede

    _, conn = wired
    session_id = sessions_mod.create(conn, title="weather").id
    _, _, (first, live) = _held(conn, session_id, spans=("toolu_first", "toolu_live"))
    _challenged(conn, "t-weather", "toolu_first")

    summary = audit_mod.ingest(conn)

    assert summary["withdrawn"] == [first]
    assert _undecided(conn, "t-weather") == [live]
    row = conn.execute("SELECT decision, decided_by, decided_via, decided_reason, decided_mac "
                       "FROM approvals WHERE id = ?", (first,)).fetchone()
    assert (row["decision"], row["decided_by"], row["decided_via"]) == (
        "expired", "system", supersede.VIA)
    assert row["decided_reason"] == supersede.CHALLENGED
    assert row["decided_mac"] is None, "a withdrawal authorises nothing, so it signs nothing"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-weather'"
                        ).fetchone()["status"] == "needs_approval", "the run was closed"


def test_a_card_the_run_moved_past_without_a_challenge_says_so(wired):
    from core.security import supersede

    _, conn = wired
    session_id = sessions_mod.create(conn, title="two calls").id
    _, _, (first, live) = _held(conn, session_id, spans=("toolu_first", "toolu_live"))
    assert supersede.withdraw_superseded(conn, "t-weather") == [first]
    assert conn.execute("SELECT decided_reason FROM approvals WHERE id = ?",
                        (first,)).fetchone()[0] == supersede.SUPERSEDED


def test_the_guards_line_folding_in_late_keeps_the_challenge_on_the_span(wired):
    """The loop writes the challenged span during the leg."""
    from core.security import audit as audit_mod

    _, conn = wired
    _challenged(conn, "t-late", "toolu_late")
    summary = {"unmatched": 0, "approvals": 0}
    audit_mod._apply(conn, {"decision": "need_approval", "span_id": "toolu_late",
                            "trace_id": "t-late", "tool": "web_search"}, summary)
    assert conn.execute("SELECT status, allowed FROM events WHERE span_id = 'toolu_late'"
                        ).fetchone()[:] == ("challenged", 0)


def test_a_fold_in_mid_leg_withdraws_nothing(wired):
    """The room folds a leg's cards in before the run parks."""
    from core.security import audit as audit_mod

    _, conn = wired
    session_id = sessions_mod.create(conn, title="mid leg").id
    _held(conn, session_id, spans=("toolu_first", "toolu_live"))
    conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = 't-weather'")
    conn.commit()
    assert audit_mod.ingest(conn)["withdrawn"] == []
    assert len(_undecided(conn, "t-weather")) == 2


def _run(conn, trace: str, status: str, **extra) -> None:
    cols = {"trace_id": trace, "task": "t", "ns": NS, "tier": "cheap", "adapter": "ollama",
            "started_ts": now_ms(), "status": status, **extra}
    conn.execute(f"INSERT INTO runs ({', '.join(cols)}) VALUES "
                 f"({', '.join('?' * len(cols))})", tuple(cols.values()))


def _raw_card(conn, trace: str, span: str, rule: str, tool: str = "cloud") -> int:
    return int(conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?,?,?,?,?,?,?)", (trace, span, NS, tool, rule, "asked", now_ms())
    ).lastrowid)


def test_cards_that_are_not_held_calls_are_never_withdrawn(wired):
    """Every other shape of card writes no `pending_approval` checkpoint."""
    from core.security import audit as audit_mod
    from core.security.audit import ROUTE_GATE_SPAN

    _, conn = wired
    _run(conn, "t-route", "needs_approval")
    _run(conn, "t-spec", "needs_spec")
    shapes = {
        "t-route": [_raw_card(conn, "t-route", ROUTE_GATE_SPAN, "cloud-ask-needs-grant"),
                    _raw_card(conn, "t-route", "toolu_other", "irreversible-needs-approval")],
        "task-run:research": [_raw_card(conn, "task-run:research", ROUTE_GATE_SPAN,
                                        "TASK:run", "task") for _ in range(2)],
        f"offer:owner:{NS}": [_raw_card(conn, f"offer:owner:{NS}", ROUTE_GATE_SPAN,
                                        "cloud-offer") for _ in range(2)],
        "model-delete:qwen": [_raw_card(conn, "model-delete:qwen", f"s{i}", "MODEL:delete",
                                        "ollama") for i in range(2)],
        "t-spec": [_raw_card(conn, "t-spec", f"s{i}", "irreversible-needs-approval")
                   for i in range(2)],
    }
    conn.commit()
    session_id = sessions_mod.create(conn, title="parent").id
    _held(conn, session_id, spans=("toolu_stale", "toolu_live"))
    _run(conn, "t-child", "needs_approval", parent_trace_id="t-weather", depth=1)
    child = _card(conn, "t-child", "toolu_child")
    replay_mod.checkpoint(conn, "t-child", "pending_approval", {"span_id": "toolu_child"})

    audit_mod.ingest(conn)

    for trace, cards in shapes.items():
        assert _undecided(conn, trace) == cards, f"{trace}'s cards were withdrawn"
    assert _undecided(conn, "t-child") == [child], "the parent's sweep reached its task's card"
    assert len(_undecided(conn, "t-weather")) == 1, "the parent's own stale card stayed"


def test_a_tap_on_a_stale_card_is_withdrawn_and_the_run_stays_parked(wired, monkeypatch):
    """A tap on a card for a call the run moved past used to decide it."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="stale").id
    _, _, (stale, live) = _held(conn, session_id, spans=("toolu_first", "toolu_live"))
    _challenged(conn, "t-weather", "toolu_first")
    _leg_answers(monkeypatch)

    tapped = client.post(f"/api/v1/approvals/{stale}/decide",
                         json={"decision": "deny", "reason": "not this"})

    assert tapped.status_code == 200, tapped.text
    body = tapped.json()
    assert (body["status"], body["resumed"]) == ("withdrawn", False)
    assert "reviewer challenged the call" in body["note"]
    assert _undecided(conn, "t-weather") == [live]
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-weather'"
                        ).fetchone()["status"] == "needs_approval"

    again = client.post(f"/api/v1/approvals/{stale}/decide", json={"decision": "deny"})
    assert again.status_code == 409, again.text
    assert (again.json()["error"], again.json()["detail"]) == (
        "expired", "withdrawn: the reviewer challenged this call")

    resumed = _approve(client, live)
    assert resumed.status_code == 200 and resumed.json()["resumed"] is True, resumed.text


def test_a_deny_that_closes_the_run_answers_with_when_and_how_far_it_reached(wired):
    """`close_denied_run` publishes no frame at all."""
    from core.types import now_ms

    client, conn = wired
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('t-close-deny', 'q', 'work', 'hard', 'claude', ?, 'needs_approval')",
        (now_ms(),))
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES ('t-close-deny', 'route:cloud-ask', 'work', 'cloud', "
        "'cloud-ask-needs-grant', 'because', ?)", (now_ms(),))
    conn.commit()
    card = conn.execute("SELECT id FROM approvals WHERE trace_id = 't-close-deny'"
                       ).fetchone()["id"]

    denied = client.post(f"/api/v1/approvals/{card}/decide", json={"decision": "deny"})
    assert denied.status_code == 200, denied.text
    body = denied.json()
    assert body["resumed"] is False and body["status"] == "refused"
    row = conn.execute("SELECT span_id, decided_at, decided_via, scope FROM approvals "
                       "WHERE id = ?", (card,)).fetchone()
    assert row["decided_at"] is not None, "the row was never decided — this test proves nothing"
    assert body["span_id"] == row["span_id"]
    assert body["decided_at"] == row["decided_at"]
    assert body["decided_via"] == row["decided_via"] == "single"
    assert body["scope"] == row["scope"]

    # THE CONTROL: a card the run has already moved past decides nothing, and the withdrawn
    # shape (`test_a_tap_on_a_stale_card_is_withdrawn_and_the_run_stays_parked`'s own setup)
    # carries none of the four fields.
    session_id_2 = sessions_mod.create(conn, title="withdrawn-fields").id
    _, _, (stale, _live) = _held(conn, session_id_2, trace="t-weather-2",
                                 spans=("toolu_first_2", "toolu_live_2"))
    _challenged(conn, "t-weather-2", "toolu_first_2")
    tapped = client.post(f"/api/v1/approvals/{stale}/decide",
                         json={"decision": "deny", "reason": "not this"})
    assert tapped.status_code == 200
    withdrawn_body = tapped.json()
    assert withdrawn_body["status"] == "withdrawn"
    assert not ({"span_id", "decided_at", "decided_via", "scope"} & set(withdrawn_body)), (
        f"a withdrawn tap decided nothing and must carry none of the four fields: "
        f"{withdrawn_body}")


def test_the_done_frame_names_only_the_card_the_run_waits_on(wired, monkeypatch):
    """The chat's `done` frame lists the live card and nothing the run moved past."""
    from types import SimpleNamespace

    from core import chat as chat_mod
    from core.security import supersede

    client, conn = wired
    session_id = sessions_mod.create(conn, title="frame").id
    asked, bubble, (_, live) = _held(conn, session_id, spans=("toolu_first", "toolu_live"))
    captured: dict = {}

    def turn(conn_, db_path, found, text, **kwargs):
        captured["extras"] = kwargs["extras"]
        return SimpleNamespace(trace_id="t-frame", asked=asked)

    monkeypatch.setattr(chat_mod, "turn", turn)
    monkeypatch.setattr(supersede, "withdraw_superseded", lambda *a, **k: [])
    client.post(f"/api/v1/sessions/{session_id}/chat", json={"content": "go on"})

    frame = captured["extras"](conn, RunOutcome("t-weather", "needs_approval", "Paused."),
                               SimpleNamespace(asked=asked, answered=bubble))
    assert [card["id"] for card in frame["approvals"]] == [live]
    assert frame["message_id"] == bubble.id


def test_the_done_frames_card_asks_for_the_password_exactly_when_the_list_and_the_decide_would(wired, monkeypatch):
    """Over a link only this machine reaches, `auto` is one tap; the frame's card was read as if over any link, so it drew a lock that the
    list (after a reload) and the decide did not."""
    from types import SimpleNamespace

    from core import chat as chat_mod
    import importlib

    from core.security import supersede

    from core.security import approval_queue

    approvals_route, chat_route = importlib.import_module("core.api.v1.approvals"), importlib.import_module("core.api.v1.chat")
    for reads in (approval_queue, approvals_route, chat_route):
        monkeypatch.setattr(reads, "_reauth", lambda conn: "auto")
    client, conn = wired
    session_id = sessions_mod.create(conn, title="frame").id
    asked, bubble, (live,) = _held(conn, session_id)
    captured: dict = {}

    def turn(conn_, db_path, found, text, **kwargs):
        captured["extras"] = kwargs["extras"]
        return SimpleNamespace(trace_id="t-frame", asked=asked)

    monkeypatch.setattr(chat_mod, "turn", turn)
    monkeypatch.setattr(supersede, "withdraw_superseded", lambda *a, **k: [])
    for private in (True, False):
        monkeypatch.setattr(chat_route, "private_link", lambda request, private=private: private)
        monkeypatch.setattr(approvals_route, "private_link", lambda request, private=private: private)
        client.post(f"/api/v1/sessions/{session_id}/chat", json={"content": "go on"})
        frame = captured["extras"](conn, RunOutcome("t-weather", "needs_approval", "Paused."), SimpleNamespace(asked=asked, answered=bubble))
        (listed,) = [row for row in client.get("/api/v1/approvals").json() if row["id"] == live]
        assert [card["password_for"] for card in frame["approvals"]] == [listed["password_for"]], private
        assert ("once" in listed["password_for"]) is not private


def test_a_tap_while_the_run_is_already_going_starts_nothing(wired, monkeypatch):
    """A card can be listed before its run parks (`executors.ingest_quietly` files it ahead of `finish_run`, and
    a fold can land during the critic's wall), so a tap can land while the run is still `queued`/`running`."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="going").id
    _, _, (card,) = _held(conn, session_id)
    conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = 't-weather'")
    conn.commit()
    ran: list = []

    async def executed(*a, **k):
        ran.append(a)
        return "ok", "a second leg", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", executed)

    tapped = _approve(client, card)

    assert tapped.status_code == 409, tapped.text
    body = tapped.json()
    assert body["error"] == "not_paused"
    assert "tap again in a moment" in body["detail"]
    assert ran == []
    assert conn.execute("SELECT COALESCE(resumed_count, 0) FROM runs WHERE trace_id = "
                        "'t-weather'").fetchone()[0] == 0
    # THE CARD IS STILL UNDECIDED. A refusal that stamps the card is the bug this guards:
    # the run parks later and there is no live card left to tap.
    assert _undecided(conn, "t-weather") == [card]


def test_a_deny_while_the_run_is_already_going_decides_nothing(wired, monkeypatch):
    """The same gap on the deny arm: it used to answer `resumed:true, skipped:true,
    status:error` over a card it had already stamped `denied`."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="going").id
    _, _, (card,) = _held(conn, session_id)
    conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = 't-weather'")
    conn.commit()
    ran: list = []

    async def executed(*a, **k):
        ran.append(a)
        return "ok", "a second leg", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", executed)

    tapped = client.post(f"/api/v1/approvals/{card}/decide", json={"decision": "deny"})

    assert tapped.status_code == 409, tapped.text
    body = tapped.json()
    assert body["error"] == "not_paused"
    assert "tap again in a moment" in body["detail"]
    assert ran == []
    assert _undecided(conn, "t-weather") == [card]


def test_answering_here_while_the_run_is_already_going_decides_nothing(wired):
    """The `answer_here` arm never checked the run's own status at all."""
    client, conn = wired

    _run(conn, "t-cloud-ask", "running")
    card = _raw_card(conn, "t-cloud-ask", "route:cloud-ask", "cloud-ask-needs-grant")
    conn.commit()

    tapped = client.post(f"/api/v1/approvals/{card}/decide", json={"decision": "here"})

    assert tapped.status_code == 409, tapped.text
    body = tapped.json()
    assert body["error"] == "not_paused"
    assert "tap again in a moment" in body["detail"]
    assert _undecided(conn, "t-cloud-ask") == [card]


def test_two_taps_at_once_on_the_live_card_resume_the_run_once(wired, monkeypatch, tmp_path):
    """Two threads, two connections, one card: exactly one `resumed` marker and one leg."""
    import threading
    import time

    client, conn = wired
    session_id = sessions_mod.create(conn, title="twice").id
    _, _, (card,) = _held(conn, session_id)
    sha = shown(client, card)
    legs: list = []

    async def executed(*a, **k):
        legs.append(a)
        time.sleep(0.2)
        return "ok", "answered once", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", executed)
    other = TestClient(create_app(tmp_path / "openassist.db"))
    other.headers.update({"Authorization": f"Bearer {TOKEN}"})
    said: list = []
    start = threading.Barrier(2)

    def tap(who):
        start.wait()
        said.append(who.post(f"/api/v1/approvals/{card}/decide",
                             json={"content_sha256": sha, "decision": "approve"}))

    threads = [threading.Thread(target=tap, args=(c,)) for c in (client, other)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    wait_for_the_leg("t-weather")

    assert sorted(r.status_code for r in said) == [200, 409], [r.text for r in said]
    assert len(legs) == 1
    assert conn.execute("SELECT COUNT(*) FROM events WHERE trace_id = 't-weather' "
                        "AND status = 'resumed'").fetchone()[0] == 1
    assert conn.execute("SELECT resumed_count FROM runs WHERE trace_id = 't-weather'"
                        ).fetchone()[0] == 1


def test_two_resumes_at_once_of_one_decided_pause_run_one_leg(wired, monkeypatch, tmp_path):
    """Below the card: two resumes racing on their own connections — the tap and a terminal, say."""
    import asyncio
    import threading
    import time

    from core.agent.loop import resume as resume_mod

    _, conn = wired
    session_id = sessions_mod.create(conn, title="race").id
    _, _, (card,) = _held(conn, session_id)
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', "
                 "decided_by = 'owner' WHERE id = ?", (now_ms(), card))
    conn.commit()
    legs: list = []

    async def executed(*a, **k):
        legs.append(a)
        time.sleep(0.2)
        return "ok", "one leg", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", executed)
    outcomes: list = []
    start = threading.Barrier(2)

    def resume():
        own = migrations.connect(tmp_path / "openassist.db")
        start.wait()
        try:
            outcomes.append(asyncio.run(resume_mod.resume_run(own, "t-weather")))
        finally:
            own.close()

    threads = [threading.Thread(target=resume) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)

    # THE INVARIANT THAT MATTERS: exactly one leg ran (`legs`, above, from the stubbed provider call) and the
    # other's outcome is an error that executed nothing — never two "ok"s and never a second provider call.
    assert len(legs) == 1
    assert sorted(o.status for o in outcomes) == ["error", "ok"]
    assert conn.execute("SELECT resumed_count FROM runs WHERE trace_id = 't-weather'"
                        ).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM events WHERE trace_id = 't-weather' "
                        "AND status = 'resumed'").fetchone()[0] == 1


def test_the_schedulers_crash_recovery_still_resumes_a_running_run(wired, monkeypatch):
    """The one resume that may claim a `running` run: its process was the daemon that died."""
    import asyncio

    from core.agent.loop import resume as resume_mod
    from core.jobs.scheduler import daemon as daemon_mod
    from core.jobs.scheduler import queue as queue_mod

    _, conn = wired
    _run(conn, "t-job", "running")
    replay_mod.checkpoint(conn, "t-job", "messages", [{"role": "user", "content": "t"}])
    conn.commit()
    legs: list = []

    async def executed(*a, **k):
        legs.append(a)
        return "ok", "picked up", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", executed)

    refused = asyncio.run(resume_mod.resume_run(conn, "t-job"))
    # NOT A LOST RACE: `claim_resume`'s own `plan.status in UNSETTLED` guard refuses before it ever attempts
    # the swap, so nobody else claimed this run out from under it — `superseded_underneath` stays False, and
    # the message says the true thing (still running) rather than naming a race that never happened.
    assert legs == [] and not refused.superseded_underneath
    assert "still marked running" in refused.output

    job_run = queue_mod.claim(conn, "nightly", 1)
    queue_mod.finish(conn, job_run, "running", trace_id="t-job")
    conn.execute("UPDATE job_runs SET status = 'running' WHERE id = ?", (job_run,))
    conn.commit()
    results = asyncio.run(daemon_mod.recover(conn, loop=SCHEDULER_LOOP))

    assert [r.status for r in results] == ["ok"] and len(legs) == 1
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-job'"
                        ).fetchone()["status"] == "ok"


def _resumable(conn, trace: str, *, adapter: str, route: dict | None) -> None:
    _run(conn, trace, "needs_approval", adapter=adapter, model="qwen3.8",
         route=json.dumps(route) if route is not None else None)
    replay_mod.checkpoint(conn, trace, "messages", [{"role": "user", "content": "t"}])
    conn.commit()


def test_a_chain_run_last_answered_on_this_machine_resumes_on_its_own_route(wired):
    """A run: `runs.adapter` said `ollama-local` because a local member (then, the critic) answered last."""
    from core.agent.loop import resume as resume_mod
    from core.inference import router as router_mod

    _, conn = wired
    local = router_mod.provider_adapter("ollama-local")
    _resumable(conn, "t-chain", adapter=local,
               route={"adapter": router_mod.provider_adapter("custom"), "local_only": False,
                      "chain": ["custom/big-model", "ollama-local/qwen3.8"]})
    plan = replay_mod.plan_resume(conn, "t-chain")
    assert plan.resumable and plan.local_only is False
    assert resume_mod._route_for_resume(plan, router_mod, conn=conn).local_only is False


def test_a_route_that_was_local_only_stays_local_only(wired):
    from core.agent.loop import resume as resume_mod
    from core.inference import router as router_mod

    _, conn = wired
    _resumable(conn, "t-pinned", adapter=router_mod.provider_adapter("custom"),
               route={"adapter": router_mod.provider_adapter("ollama-local"),
                      "local_only": True, "chain": []})
    plan = replay_mod.plan_resume(conn, "t-pinned")
    assert resume_mod._route_for_resume(plan, router_mod, conn=conn).local_only is True


@pytest.mark.parametrize("route", [None, "not json", "[1, 2]", '{"chain": []}'])
def test_a_row_with_no_readable_route_falls_back_to_its_adapter(wired, route):
    """Legacy rows carry no route (or no `local_only` in it): the adapter is all there is."""
    from core.agent.loop import resume as resume_mod
    from core.inference import router as router_mod

    _, conn = wired
    _run(conn, "t-legacy", "needs_approval", adapter=router_mod.provider_adapter("ollama-local"),
         route=route)
    replay_mod.checkpoint(conn, "t-legacy", "messages", [{"role": "user", "content": "t"}])
    conn.commit()
    plan = replay_mod.plan_resume(conn, "t-legacy")
    assert plan.local_only is None
    assert resume_mod._route_for_resume(plan, router_mod, conn=conn).local_only is True


def test_denying_a_held_call_marks_the_checkpoint_skipped_and_resumes_the_run(
        wired, monkeypatch):
    """The decide route's deny arm."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="denied").id
    _, _, (card,) = _held(conn, session_id)
    before = replay_mod.last_checkpoint(conn, "t-weather", "pending_approval")
    assert before["span_id"] == "toolu_search" and not before.get("skipped"), before
    _leg_answers(monkeypatch)

    decided = client.post(f"/api/v1/approvals/{card}/decide", json={"decision": "deny"})

    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert body["resumed"] is True and body["skipped"] is True, body
    marker = replay_mod.last_checkpoint(conn, "t-weather", "pending_approval")
    assert marker["skipped"] is True, marker
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?", (card,)).fetchone()[0] == "denied"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-weather'").fetchone()[0] != "refused"


def test_two_denies_at_once_on_one_card_start_one_leg_and_the_second_is_a_409(wired, monkeypatch, tmp_path):
    """The second Deny of a card whose first Deny is still starting its leg is `_deny_again`'s retry path."""
    import threading

    client, conn = wired
    session_id = sessions_mod.create(conn, title="denied twice").id
    _, _, (card,) = _held(conn, session_id)
    _leg_answers(monkeypatch)
    from core.agent.loop import relay as relay_mod

    gate, real_mint, minted = threading.Event(), relay_mod._mint_for_a_resume, []

    def held_mint(work_conn, trace_id):
        minted.append(trace_id)
        gate.wait(10)
        return real_mint(work_conn, trace_id)

    monkeypatch.setattr(relay_mod, "_mint_for_a_resume", held_mint)
    other = TestClient(create_app(tmp_path / "openassist.db"))
    other.headers.update({"Authorization": f"Bearer {TOKEN}"})
    said: list = []

    def deny(who):
        said.append(who.post(f"/api/v1/approvals/{card}/decide", json={"decision": "deny"}))

    first = threading.Thread(target=deny, args=(client,))
    first.start()
    deadline = time.monotonic() + 10
    while not minted and time.monotonic() < deadline:
        time.sleep(0.01)
    assert minted, "the first Deny never reached its leg"
    second = threading.Thread(target=deny, args=(other,))
    second.start()
    second.join(2.0)                                # the loser answers at once; a second leg would sit in the held mint
    gate.set()
    first.join(30)
    second.join(30)
    wait_for_the_leg("t-weather")

    assert sorted(r.status_code for r in said) == [200, 409], [r.text for r in said]
    assert len(minted) == 1, f"a second leg minted a capability over the first's: {minted}"
    [won] = [r for r in said if r.status_code == 200]
    assert won.json()["resumed"] is True
    assert conn.execute("SELECT resumed_count FROM runs WHERE trace_id = 't-weather'").fetchone()[0] == 1
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-weather'").fetchone()[0] == "ok"
