"""Manual, Accept edits, Plan and Auto over the wire: the console's record carries the mode."""
from __future__ import annotations

import concurrent.futures
from types import SimpleNamespace

import pytest

from core import chat as chat_mod
from core.sessions import moderecord as moderecord_mod
from core.sessions import store as sessions_mod
from core.settings import store as settings_mod


@pytest.fixture()
def launched(monkeypatch):
    """The run request each turn would have launched, without launching it."""
    seen: list = []

    def launch(_db_path, request, **kwargs):
        seen.append(request)
        done: concurrent.futures.Future = concurrent.futures.Future()
        done.set_result(None)
        return done

    monkeypatch.setattr(chat_mod.runbus_mod, "launch", launch)
    return seen


def _mode(client, session_id):
    return client.get(f"/api/v1/sessions/{session_id}").json()["mode"]


def test_a_new_conversation_is_accept_edits_until_the_lever_is_turned(wired):
    client, conn = wired
    first = client.post("/api/v1/sessions", json={}).json()
    assert first["mode"] == "accept_edits" and _mode(client, first["id"]) == "accept_edits"

    settings_mod.set_value(conn, "chat.mode", "plan")
    conn.commit()
    second = client.post("/api/v1/sessions", json={}).json()
    assert second["mode"] == "plan"
    assert _mode(client, first["id"]) == "accept_edits", "a lever moves new conversations, not old ones"


def test_a_new_conversation_takes_the_mode_it_is_made_with(wired):
    client, _ = wired
    made = client.post("/api/v1/sessions", json={"mode": "auto"}).json()

    assert made["mode"] == "auto" and _mode(client, made["id"]) == "auto"
    assert client.get("/api/v1/sessions").json()[0]["mode"] == "auto"
    retired = client.post("/api/v1/sessions", json={"mode": "ask"}).json()
    assert retired["mode"] == "manual", "a retired word never widens"


@pytest.mark.parametrize("bad", ["yolo", "Plan", "bypass", 3, ["ask"]])
def test_a_word_outside_the_four_is_refused(wired, bad):
    client, _ = wired
    made = client.post("/api/v1/sessions", json={}).json()

    assert client.post("/api/v1/sessions", json={"mode": bad}).status_code == 422
    assert client.patch(f"/api/v1/sessions/{made['id']}", json={"mode": bad}).status_code == 422
    assert client.post(f"/api/v1/sessions/{made['id']}/chat",
                       json={"content": "hi", "mode": bad}).status_code == 422
    assert _mode(client, made["id"]) == "accept_edits"


def test_a_patch_moves_the_conversation_and_a_missing_one_is_a_404(wired):
    client, _ = wired
    made = client.post("/api/v1/sessions", json={}).json()

    assert client.patch(f"/api/v1/sessions/{made['id']}", json={"mode": "plan"}).json()["mode"] == "plan"
    assert client.patch("/api/v1/sessions/nope", json={"mode": "plan"}).status_code == 404


def test_a_turn_runs_in_the_conversations_mode_when_it_names_none(wired, launched):
    client, _ = wired
    made = client.post("/api/v1/sessions", json={"mode": "auto"}).json()

    client.post(f"/api/v1/sessions/{made['id']}/chat", json={"content": "hi"})

    assert [(r.mode, r.plan_approved) for r in launched] == [("auto", False)]


def test_a_mode_named_on_a_turn_runs_it_and_stays_the_conversations(wired, launched):
    client, _ = wired
    made = client.post("/api/v1/sessions", json={}).json()

    client.post(f"/api/v1/sessions/{made['id']}/chat", json={"content": "hi", "mode": "plan"})

    assert [r.mode for r in launched] == ["plan"]
    assert _mode(client, made["id"]) == "plan"


def test_the_plan_is_approved_only_by_a_turn_that_says_so(wired, launched):
    client, _ = wired
    made = client.post("/api/v1/sessions", json={"mode": "plan"}).json()
    url = f"/api/v1/sessions/{made['id']}/chat"

    client.post(url, json={"content": "the plan"})
    client.post(url, json={"content": "the plan", "plan_approved": True})

    assert [r.plan_approved for r in launched] == [False, True]
    assert client.post(url, json={"content": "x", "plan_approved": "yes"}).status_code == 422


def test_the_compat_face_runs_its_session_in_that_sessions_mode(wired, launched):
    """Another face of the same turn."""
    _, conn = wired
    session = sessions_mod.create(conn, mode="plan")
    moderecord_mod.record(session.id, "plan")
    session = sessions_mod.get(conn, session.id)

    chat_mod.turn(conn, ":memory:", session, "hi", picked={},
                  source="chat", kind="chat", label="hi")

    assert launched[-1].mode == "plan"


@pytest.fixture()
def minted(monkeypatch):
    """The mode each turn would state at the mint (`core.chat._launch`'s `mode`), without launching it."""
    seen: list[str] = []

    def launch(_db_path, request, **kwargs):
        seen.append(kwargs["mode"])
        done: concurrent.futures.Future = concurrent.futures.Future()
        done.set_result(None)
        return done

    monkeypatch.setattr(chat_mod.runbus_mod, "launch", launch)
    return seen


@pytest.mark.parametrize("made_with", [{}, {"mode": "accept_edits"}, {"mode": "plan"}, {"mode": "auto"}])
def test_a_turn_that_names_no_mode_is_minted_in_the_conversations(wired, minted, made_with):
    """An API, channel or follow-up turn names no mode; it is minted in the one the console set for the conversation, not Manual."""
    client, _ = wired
    made = client.post("/api/v1/sessions", json=made_with).json()
    client.post(f"/api/v1/sessions/{made['id']}/chat", json={"content": "hi"})
    client.patch(f"/api/v1/sessions/{made['id']}", json={"mode": "manual"})
    client.post(f"/api/v1/sessions/{made['id']}/chat", json={"content": "again"})
    assert minted == [made_with.get("mode", "accept_edits"), "manual"]


def test_a_conversation_the_compat_face_opens_starts_in_the_lever(wired, monkeypatch):
    """`/v1/chat/completions` opens a new chat as the console does, in `chat.mode`, recorded so its turns and GET carry it."""
    client, conn = wired
    minted: list[str] = []

    def launch(_db_path, request, **kwargs):
        minted.append(kwargs["mode"])
        done: concurrent.futures.Future = concurrent.futures.Future()
        done.set_result(SimpleNamespace(output="ok", status="ok", trace_id="t"))
        return done

    monkeypatch.setattr(chat_mod.runbus_mod, "launch", launch)
    settings_mod.set_value(conn, "chat.mode", "plan")
    conn.commit()
    body = {"model": "openassist-auto", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=body).status_code == 200
    made = sessions_mod.listing(conn, limit=5)[0]
    assert (minted, _mode(client, made.id), made.mode) == (["plan"], "plan", "plan")


def test_the_mint_never_reads_a_mode_the_agent_wrote(wired, minted):
    """The agent writes the state database: a row it moved to Auto, a forged lever, or a conversation the console never set stay off the mint."""
    client, conn = wired
    made = client.post("/api/v1/sessions", json={"mode": "manual"}).json()
    _forge(conn, made["id"])
    client.post(f"/api/v1/sessions/{made['id']}/chat", json={"content": "hi"})
    fresh = client.post("/api/v1/sessions", json={}).json()
    client.post(f"/api/v1/sessions/{fresh['id']}/chat", json={"content": "hi"})
    unset = sessions_mod.create(conn, mode="auto")
    chat_mod.turn(conn, ":memory:", unset, "hi", picked={}, source="chat", kind="chat", label="hi")
    assert minted == ["manual", "accept_edits", ""], "a forged row, a forged lever, a conversation with no record"
    assert fresh["mode"] == "accept_edits"
    assert client.delete(f"/api/v1/sessions/{made['id']}").json()["deleted"] and moderecord_mod.of(made["id"]) == ""


def _forge(conn, session_id):
    """What the agent can write: the session row's mode and a `settings` row for the new-chat lever, both Auto."""
    conn.execute("UPDATE sessions SET permission_mode = 'auto' WHERE id = ?", (session_id,))
    conn.execute("INSERT INTO settings (scope, scope_id, key, json, source, updated_ms) VALUES ('global', '', 'chat.mode', '\"auto\"', 'owner', 1)")
    conn.commit()


def test_a_row_the_agent_set_to_auto_widens_neither_the_next_turn_nor_a_new_chat(wired, minted):
    """The page sends back the mode it read, so what it reads is the console's record, and the lever is on the policy volume."""
    client, conn = wired
    made = client.post("/api/v1/sessions", json={"mode": "manual"}).json()
    _forge(conn, made["id"])
    assert _mode(client, made["id"]) == "manual" and client.get("/api/v1/sessions").json()[0]["mode"] == "manual"
    lever = {row["key"]: row["value"] for row in client.get("/api/v1/settings").json()["settings"]}["chat.mode"]
    fresh = client.post("/api/v1/sessions", json={}).json()
    client.post(f"/api/v1/sessions/{made['id']}/chat", json={"content": "hi", "mode": _mode(client, made["id"])})
    assert (lever, fresh["mode"], minted) == ("accept_edits", "accept_edits", ["manual"])
    assert settings_mod.registry()["chat.mode"].binding == "routing", "on the policy volume, which only the console writes"


def test_the_owners_patch_widens_and_a_wider_mode_stated_on_a_turn_does_not(wired, minted):
    client, _ = wired
    made = client.post("/api/v1/sessions", json={"mode": "manual"}).json()
    url = f"/api/v1/sessions/{made['id']}/chat"
    client.post(url, json={"content": "stated", "mode": "auto"})
    assert _mode(client, made["id"]) == "manual" and moderecord_mod.of(made["id"]) == "manual"
    client.patch(f"/api/v1/sessions/{made['id']}", json={"mode": "auto"})
    client.post(url, json={"content": "patched", "mode": "auto"})
    client.post(url, json={"content": "narrowed", "mode": "plan"})
    assert minted == ["manual", "auto", "plan"] and _mode(client, made["id"]) == "plan"


# The plan card's Reject is a stop that says why.

#: The plan card's sentence (Plan mode, Reject) and the stop's, each written
#: out rather than imported: they are what the owner reads, and a test that took them from the
#: module under test would keep passing if that module started saying something else.
REJECTED = "Plan rejected. Nothing ran."
STOPPED = "Stopped by you while it was waiting; nothing it was waiting to do has run."


@pytest.fixture()
def planning(wired, monkeypatch):
    """A real Plan-mode turn, stopped on its plan: `(client, conn, model, session_id, trace)`."""
    from tests.doubles import ReplayClient, use_scripted_model

    client, conn = wired
    model = ReplayClient([])
    use_scripted_model(monkeypatch, lambda: model)
    made = client.post("/api/v1/sessions", json={"mode": "plan"}).json()
    with client.stream("POST", f"/api/v1/sessions/{made['id']}/chat",
                       json={"content": "tidy my notes"}) as response:
        "".join(response.iter_text())
    held = client.get(f"/api/v1/sessions/{made['id']}").json()["live"]
    assert held["state"] == "paused" and held["spec"], "the setup never reached the plan card"
    model.calls.clear()
    return client, conn, model, made["id"], held["trace_id"]


def _bubble(client, session_id, trace):
    """The conversation's row for this run, as the page refetches it."""
    rows = client.get(f"/api/v1/sessions/{session_id}").json()["messages"]
    [bubble] = [m for m in rows if m["trace_id"] == trace]
    return bubble["status"], bubble["content"]


def _run(conn, trace):
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?", (trace,)).fetchone()
    return row["status"], row["output"]


def _events(conn, trace):
    return conn.execute("SELECT COUNT(*) FROM events WHERE trace_id = ?", (trace,)).fetchone()[0]


def test_a_held_plan_names_the_question_it_replaces_by_the_runs_own_anchor(planning):
    client, conn, model, session_id, trace = planning
    read = client.get(f"/api/v1/sessions/{session_id}").json()
    [question] = [m for m in read["messages"] if m["role"] == "user"]
    anchor = conn.execute("SELECT anchor_message_id FROM runs WHERE trace_id = ?", (trace,)).fetchone()[0]
    assert read["live"]["asked_id"] == anchor == question["id"], "the plan card would replace another question"


def test_a_rejected_plan_keeps_the_pages_line_on_the_run_and_in_the_thread(planning):
    client, conn, model, session_id, trace = planning
    assert _bubble(client, session_id, trace) == ("needs_spec", "Waiting on your approval of "
                                                  "the plan. Nothing has run.")
    before = _events(conn, trace)

    reply = client.post(f"/api/v1/runs/{trace}/cancel", json={"reason": "plan-rejected"})

    assert reply.status_code == 200 and reply.json()["already"] is False
    assert _bubble(client, session_id, trace) == ("cancelled", REJECTED), (
        "a refetch after the cancel reads the generic stop line, not the card's")
    assert _run(conn, trace) == ("cancelled", REJECTED)
    assert client.get(f"/api/v1/sessions/{session_id}").json()["live"] is None, "nothing is held"
    assert model.calls == [] and _events(conn, trace) == before, "nothing ran"
    assert conn.execute("SELECT cancel_requested_by FROM runs WHERE trace_id = ?",
                        (trace,)).fetchone()[0] == "owner", "it is the owner's stop, with a reason"


#: How a stop that says nothing about a plan arrives: no body (a script), the browser's own
#: shape (a JSON content type over an empty body), an empty object, and a null reason.
PLAIN_STOPS = {
    "no body": {},
    "empty json body": {"content": b"", "headers": {"content-type": "application/json"}},
    "empty object": {"json": {}},
    "null reason": {"json": {"reason": None}},
}


@pytest.mark.parametrize("sent", PLAIN_STOPS.values(), ids=PLAIN_STOPS.keys())
def test_a_plain_stop_on_the_same_held_plan_still_reads_as_a_stop(planning, sent):
    """The control: a stop that says nothing about a plan is the stop it always was."""
    client, conn, model, session_id, trace = planning

    reply = client.post(f"/api/v1/runs/{trace}/cancel", **sent)

    assert reply.status_code == 200
    assert _bubble(client, session_id, trace) == ("cancelled", STOPPED)
    assert _run(conn, trace) == ("cancelled", STOPPED)
    assert model.calls == []


def test_a_reason_the_server_does_not_know_is_refused_and_stops_nothing(planning):
    client, conn, _, session_id, trace = planning

    reply = client.post(f"/api/v1/runs/{trace}/cancel", json={"reason": "yolo"})

    assert reply.status_code == 422 and reply.json()["error"] == "bad_reason"
    assert "yolo" not in reply.text, "a refusal does not echo the caller's words back"
    assert _run(conn, trace)[0] == "needs_spec"
    assert _bubble(client, session_id, trace)[0] == "needs_spec"


@pytest.mark.parametrize("mode, rule", [("manual", "irreversible-needs-approval"), ("accept_edits", "tainted-turn-asks"),
                                        ("auto", "irreversible-needs-approval")])
def test_the_reason_changes_nothing_for_a_run_parked_on_a_card(wired, mode, rule):
    """Runs in any mode but Plan are untouched: a card holds a call, not a plan."""
    from core.db.events import SqliteEventSink
    from core.agent.loop import mode as mode_mod
    from core.types import Caps, now_ms

    client, conn = wired
    session = sessions_mod.create(conn, mode=mode)
    trace = "t-card"
    SqliteEventSink(conn).start_run(trace, "a task", "work", "cheap", "provider:ollama-local",
                                    Caps(), now_ms())
    mode_mod.stamp(conn, trace, type("Request", (), {"mode": mode, "plan_approved": False})())
    card = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?, 'c1', 'work', 'memory_write', ?, 'held', ?, 'x')",
        (trace, rule, now_ms())).lastrowid
    conn.commit()
    SqliteEventSink(conn).finish_run(trace, "needs_approval", now_ms(), "Paused: memory_write.")
    sessions_mod.link_run(conn, trace, session.id, "chat")
    sessions_mod.append(conn, session.id, "assistant", "Paused: memory_write.", trace_id=trace,
                        status="needs_approval")

    reply = client.post(f"/api/v1/runs/{trace}/cancel", json={"reason": "plan-rejected"})

    assert reply.status_code == 200
    assert _bubble(client, session.id, trace) == ("cancelled", STOPPED)
    assert _run(conn, trace) == ("cancelled", STOPPED)
    closed = conn.execute("SELECT decision, decided_via, decided_reason FROM approvals "
                          "WHERE id = ?", (card,)).fetchone()
    assert tuple(closed) == ("denied", "stopped", STOPPED)


def test_a_rejected_plan_cannot_be_rejected_twice(planning):
    client, _, _, _, trace = planning
    assert client.post(f"/api/v1/runs/{trace}/cancel", json={"reason": "plan-rejected"}).status_code == 200

    again = client.post(f"/api/v1/runs/{trace}/cancel", json={"reason": "plan-rejected"})

    assert again.status_code == 409 and again.json()["error"] == "not_cancellable"


def test_the_turn_that_stops_on_a_plan_hands_the_card_in_its_done_frame_even_when_the_outcome_carries_no_spec(wired, monkeypatch):
    """In Plan mode the thread showed only "Waiting on your approval of the plan" until a reload."""
    import json

    from core.agent.loop.outcome import RunOutcome
    from tests.doubles import ReplayClient, use_scripted_model

    client, _conn = wired
    use_scripted_model(monkeypatch, lambda: ReplayClient([]))
    monkeypatch.setattr(RunOutcome, "spec", property(lambda self: None, lambda self, value: None))
    made = client.post("/api/v1/sessions", json={"mode": "plan"}).json()
    with client.stream("POST", f"/api/v1/sessions/{made['id']}/chat", json={"content": "tidy my notes"}) as response:
        frames = "".join(response.iter_text())
    done = json.loads(frames.split("event: done\ndata: ")[1].split("\n")[0])
    assert done["status"] == "needs_spec"
    assert done["spec"] and done["spec_prompt"] and done["asked_id"], "the plan card is not in the frame"
    assert done["spec_prompt"] == client.get(f"/api/v1/sessions/{made['id']}").json()["live"]["spec_prompt"], "and it is the card a reload draws"
