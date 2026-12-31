"""The approvals queue (`docs/specs/plugins.md`, PNP-16): `GET /approvals` filtered by `plugin`."""

from __future__ import annotations

import copy
import importlib
import itertools

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.plugins.adapters import policystore
from core.plugins.domain.installcard import TRACE_PREFIX
from core.plugins.ports import ConflictError, StoreError
from core.rooms.domain.ticket import wire_name
from core.security import approvals as approvals_store
from core.security import audit as audit_mod
from core.security import decision_mac
from core.sessions import store as sessions_mod
from core.types import now_ms
from tests.api.test_plugin_postures import World
from tests.doubles import fresh_db, shown
from tests.plugins import widgets
from tests.security.attacks import attack

pages_routes = importlib.import_module("core.api.v1.plugins_pages")
TOKEN = "the-owners-bearer-not-a-real-secret"
CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
TURN = "a-live-turn-capability-not-a-real-secret"
REASON = "medium: a write tool, from a checked publisher"
_ids = itertools.count(1)


@pytest.fixture
def db(tmp_path, monkeypatch):
    for key, value in {"OPENASSIST_DATA_DIR": tmp_path, "OPENASSIST_POLICY_DIR": tmp_path / "policy", "OPENASSIST_API_TOKEN": TOKEN,
                       "OPENASSIST_CELL_TOKEN": CELL_TOKEN, "OPENASSIST_AUDIT_DIR": tmp_path / "audit"}.items():
        monkeypatch.setenv(key, str(value))
    (tmp_path / "audit").mkdir()
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == TURN, "t-1"))
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def api(tmp_path, monkeypatch, world, db):
    real = pages_routes.collaborators
    monkeypatch.setattr(pages_routes, "collaborators", lambda path: {**real(path), "load": world.listed})
    world.install()
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


def wire(tool: str, plugin: str = "widgets") -> str:
    return wire_name(plugin, tool)


def card(db, tool: str, *, conversation: str | None = None, run: bool = True, decided_at: int | None = None) -> int:
    """A card the gateway held: a `needs_approval` run (in `conversation`, or in none) and the approval beside it, or no run at all."""
    n = next(_ids)
    trace = f"t-{n}"
    if run:
        db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id) VALUES (?,?,?,?,?,?,?,?)",
                   (trace, "a task", "work", "cheap", "test", now_ms() - 5000, "needs_approval", conversation))
    cur = db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, decided_at, decision, decided_by, decided_via)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (trace, f"span-{n}", "work", tool, "irreversible-needs-approval", "held", (decided_at or now_ms()) - 4000, f"call {tool}", decided_at,
         "approved" if decided_at else None, "token:seed@test" if decided_at else None, "single" if decided_at else None))
    db.commit()
    return int(cur.lastrowid)


def install_card(db, name: str = "widgets") -> int:
    plugin = {"name": name, "spec_digest": "ab" * 32}
    return audit_mod.file_plugin_install(db, trace=f"{TRACE_PREFIX}job-{name}", job=f"job-{name}", plugin=plugin, by="console") or 0


def listed(api, **params) -> list[dict]:
    reply = api.get("/api/v1/approvals", params=params)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    return body["items"] if isinstance(body, dict) else body


def ids(api, **params) -> set[int]:
    return {row["id"] for row in listed(api, **params)}


def decide(api, approval_id: int, **more):
    body = {"decision": "approve", "content_sha256": shown(api, approval_id), **more}
    return api.post(f"/api/v1/approvals/{approval_id}/decide", json=body)


def put(api, tool: str, posture: str, **more):
    return api.put(f"/api/v1/plugins/widgets/tools/{tool}", json={"posture": posture, **more})


def folder():
    return policystore.files().root / "widgets"


def snapshot() -> dict[str, tuple[bytes, int]]:
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(folder().iterdir())}


def postures() -> dict[str, str]:
    held = policystore.files().read("widgets")
    assert held is not None
    return {tool: posture.value for tool, posture in held.settings.tools}


def row_of(db, approval_id: int):
    return db.execute("SELECT decision, decided_at, decided_by, scope FROM approvals WHERE id = ?", (approval_id,)).fetchone()


def pending(db, approval_id: int) -> bool:
    return row_of(db, approval_id)["decided_at"] is None


def test_a_card_with_no_conversation_is_listed_and_decidable(api, db):
    chat = sessions_mod.create(db, ns="work").id
    in_chat = card(db, wire("get_me"), conversation=chat)
    from_a_job = card(db, wire("get_me"))
    with_no_run = card(db, wire("get_me"), run=False)
    assert ids(api, state="pending") >= {in_chat, from_a_job, with_no_run}, "the default list is every card"
    assert ids(api, state="pending", conversation="none") == {from_a_job, with_no_run}
    by_id = {row["id"]: row for row in listed(api, state="pending")}
    assert by_id[in_chat]["session_id"] == chat and by_id[from_a_job]["session_id"] is None and by_id[with_no_run]["session_id"] is None

    for approval_id in (from_a_job, with_no_run):
        reply = decide(api, approval_id)
        assert reply.status_code == 200 and reply.json()["decision"] == "approved", reply.text
        assert row_of(db, approval_id)["decision"] == "approved" and row_of(db, approval_id)["decided_by"]
    assert ids(api, state="pending", conversation="none") == set()
    assert ids(api, state="history", conversation="none") == {from_a_job, with_no_run}
    assert pending(db, in_chat), "the card in a conversation was not the one decided"


def test_a_conversation_other_than_any_or_none_is_refused(api):
    assert api.get("/api/v1/approvals", params={"conversation": "someone"}).status_code == 422


def test_the_plugin_and_kind_filters_pick_cards_by_what_they_hold(api, db):
    read, send = card(db, wire("get_me")), card(db, wire("create_issue"))
    other = card(db, wire("thing", "gadgets"))
    builtin = card(db, "Bash")
    install = install_card(db)
    assert install and len({read, send, other, builtin, install}) == 5
    assert ids(api, state="pending", plugin="widgets") == {read, send, install}
    assert ids(api, state="pending", plugin="gadgets") == {other}
    assert ids(api, state="pending", plugin="nobody") == set()
    assert ids(api, state="pending", kind="plugin_tool") == {read, send, other}
    assert ids(api, state="pending", kind="plugin_install") == {install}
    assert ids(api, state="pending", kind="other") == {builtin}
    assert ids(api, state="pending", kind="plugin_tool", plugin="widgets") == {read, send}
    by_id = {row["id"]: row for row in listed(api, state="pending")}
    assert (by_id[read]["kind"], by_id[read]["plugin"]) == ("plugin_tool", "widgets")
    assert (by_id[install]["kind"], by_id[install]["plugin"]) == ("plugin_install", "widgets")
    assert (by_id[builtin]["kind"], by_id[builtin]["plugin"]) == ("other", None)


@pytest.mark.parametrize("params", [{"kind": "everything"}, {"plugin": "Widgets"}, {"plugin": "../x"}, {"plugin": ""}])
def test_a_kind_or_plugin_the_queue_does_not_know_is_refused(api, params):
    assert api.get("/api/v1/approvals", params=params).status_code == 422


def test_history_pages_newest_first_with_a_cursor_and_the_filters_hold_on_every_page(api, db):
    base = now_ms() - 10_000_000
    mine = [card(db, wire("get_me"), decided_at=base + 1000 * i) for i in range(4)]
    for i in range(450):         # newer than all of them, and not theirs: the filter has to read past a whole batch to find them
        card(db, "Bash", decided_at=base + 100_000 + i)
    mine += [card(db, wire("get_me"), decided_at=base + 200_000 + i) for i in range(3)]
    seen, cursor = [], None
    for _ in range(10):
        page = api.get("/api/v1/approvals", params={"state": "history", "plugin": "widgets", "limit": 3, **({"cursor": cursor} if cursor else {})}).json()
        assert all(row["plugin"] == "widgets" for row in page["items"]) and len(page["items"]) <= 3
        seen += [row["id"] for row in page["items"]]
        if not (cursor := page["cursor"]):
            break
    assert seen == sorted(mine, reverse=True), "newest first, every matching card once, none skipped"
    assert api.get("/api/v1/approvals", params={"state": "history", "plugin": "widgets", "cursor": ""}).status_code == 400


def test_the_list_shows_a_conversations_card_as_the_card_it_is_named_by_its_chat_and_no_word_said_in_it(api, db):
    # The chat's title is served as `chat_title` since a8154be58 (Approvals and Today name the chat each card waits in); what was said never is.
    chat = sessions_mod.create(db, ns="work", title="PRIVATE-TITLE-7f3a")
    sessions_mod.append(db, chat.id, "user", "PRIVATE-BODY-9c1d")
    inside = card(db, wire("get_me"), conversation=chat.id)
    unfiltered = {row["id"]: row for row in listed(api, state="pending")}[inside]
    assert unfiltered["chat_title"] == "PRIVATE-TITLE-7f3a"
    for params in ({"state": "pending"}, {"state": "pending", "plugin": "widgets"}, {"state": "pending", "kind": "plugin_tool"}, {"state": "all"}):
        text = api.get("/api/v1/approvals", params=params).text
        assert "PRIVATE-BODY" not in text, params
        assert text.count("PRIVATE-TITLE") == 1, ("the title, once, as the card's chat_title", params)
        assert {row["id"]: row for row in listed(api, **params)}[inside].keys() == unfiltered.keys(), "a filter changes which cards, never what one carries"
    assert ids(api, state="pending", conversation="none") == set(), "a conversation's card is not one without"


def test_always_on_a_read_tool_writes_the_posture(api, db):
    assert put(api, "get_me", "ask").status_code == 200 and postures()["get_me"] == "ask"
    once, always = card(db, wire("get_me")), card(db, wire("get_me"))
    assert decide(api, once, scope="once").status_code == 200
    assert postures()["get_me"] == "ask", "a tap for this call changes no position"
    reply = decide(api, always, scope="always")
    assert reply.status_code == 200 and reply.json()["decision"] == "approved" and reply.json()["scope"] == "always", reply.text
    assert postures()["get_me"] == "allow"
    assert row_of(db, always)["decision"] == "approved" and row_of(db, always)["scope"] == "always"
    assert next(t for t in api.get("/api/v1/plugins/widgets").json()["tools"] if t["name"] == "get_me")["posture"] == "allow"


@attack("rt-41")
def test_always_on_a_write_tool_without_confirm_writes_nothing_and_answers_the_warning(api, db):
    approval_id = card(db, wire("create_issue"))
    before = snapshot()
    for more in ({}, {"confirm": False}):
        reply = decide(api, approval_id, scope="always", **more)
        assert reply.status_code == 200, reply.text
        assert reply.json() == {"id": approval_id, "decided": False, "posture": "ask", "warning": {"reason": REASON}}
    assert snapshot() == before and postures()["create_issue"] == "ask", "not even the file's time moved"
    assert pending(db, approval_id) and approval_id in ids(api, state="pending"), "the card is still the owner's to decide"
    assert put(api, "create_issue", "allow").json()["warning"] == {"reason": REASON}, "the sentence is the Connectors page's own"

    reply = decide(api, approval_id, scope="always", confirm=True)
    assert reply.status_code == 200 and reply.json()["decision"] == "approved", reply.text
    assert postures()["create_issue"] == "allow" and row_of(db, approval_id)["scope"] == "always"


def test_a_destructive_tool_and_a_write_tool_are_confirmed_as_the_plugins_page_confirms_them(api, db, world):
    labelled = copy.deepcopy(widgets.TOOLS)
    labelled[0]["annotations"] = {"readOnlyHint": True, "destructiveHint": True}
    world.install(labelled, directions={"get_me": "read", "create_issue": "send", "search_code": "write"})
    assert put(api, "get_me", "ask").status_code == 200
    destructive, write = card(db, wire("get_me")), card(db, wire("search_code"))
    assert decide(api, destructive, scope="always").json()["warning"]["reason"] == "medium: a destructive tool, from a checked publisher"
    assert decide(api, write, scope="always").json()["warning"]["reason"] == "medium: a write tool, from a checked publisher"
    assert postures()["get_me"] == "ask" and postures()["search_code"] == "off"
    assert pending(db, destructive) and pending(db, write)


@pytest.mark.parametrize(("tool", "plugin", "status", "error"), [
    ("no_such_tool", "widgets", 404, "no_such_tool"), ("get_me", "nobody", 404, "no_such_plugin")])
def test_a_write_that_refuses_leaves_the_card_pending_and_answers_the_reason(api, db, tool, plugin, status, error):
    approval_id = card(db, wire(tool, plugin))
    before = snapshot()
    reply = decide(api, approval_id, scope="always", confirm=True)
    assert reply.status_code == status and reply.json()["error"] == error, reply.text
    assert pending(db, approval_id) and snapshot() == before


def test_a_plugin_that_went_off_refuses_the_write_and_the_card_stays_pending(api, db):
    approval_id = card(db, wire("get_me"))
    (folder() / "spec.json").write_text("{torn")
    reply = decide(api, approval_id, scope="always")
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off"
    assert pending(db, approval_id) and (folder() / "spec.json").read_text() == "{torn"


def test_a_write_that_keeps_losing_the_race_leaves_the_card_pending(api, db, monkeypatch):
    def flip(self, name, new, *, rev):
        raise ConflictError("moved")

    assert put(api, "get_me", "ask").status_code == 200
    approval_id = card(db, wire("get_me"))
    monkeypatch.setattr(policystore.PolicyStore, "flip", flip)
    before = snapshot()
    reply = decide(api, approval_id, scope="always")
    assert reply.status_code == 409 and reply.json()["error"] == "conflict", reply.text
    assert pending(db, approval_id) and snapshot() == before


def test_an_unreadable_checked_list_is_a_503_and_the_card_stays_pending(api, db, world):
    def unreadable():
        raise StoreError("the checked list could not be read (missing)")

    world.listed = unreadable
    approval_id = card(db, wire("create_issue"))
    reply = decide(api, approval_id, scope="always")
    assert reply.status_code == 503 and reply.json()["error"] == "checked_list_unreadable"
    assert pending(db, approval_id) and postures()["create_issue"] == "ask"


@pytest.mark.parametrize("shown_sha", ["0" * 64, None], ids=["a card that changed since it was shown", "a tap that shows nothing"])
def test_a_tap_the_fingerprint_refuses_writes_no_posture(api, db, shown_sha):
    assert put(api, "get_me", "ask").status_code == 200
    approval_id = card(db, wire("get_me"))
    body = {"decision": "approve", "scope": "always", **({"content_sha256": shown_sha} if shown_sha else {})}
    before = snapshot()
    reply = api.post(f"/api/v1/approvals/{approval_id}/decide", json=body)
    assert reply.status_code == 409, reply.text
    assert pending(db, approval_id) and postures()["get_me"] == "ask" and snapshot() == before


def test_always_is_for_a_plugin_tools_card_and_an_approval_only(api, db):
    builtin, tool = card(db, "Bash"), card(db, wire("get_me"))
    before = snapshot()
    reply = decide(api, builtin, scope="always")
    assert reply.status_code == 400 and reply.json()["error"] == "bad_scope" and pending(db, builtin)
    reply = decide(api, tool, decision="deny", scope="always")
    assert reply.status_code == 400 and reply.json()["error"] == "bad_scope" and pending(db, tool)
    reply = decide(api, tool, scope="always", confirm="yes")
    assert reply.status_code == 400 and reply.json()["error"] == "bad_confirm" and pending(db, tool)
    assert decide(api, tool, scope="forever").status_code == 400
    assert snapshot() == before
    assert api.post("/api/v1/approvals/999999/decide", json={"decision": "approve", "scope": "always"}).status_code == 409


def test_a_send_to_people_has_a_card_that_takes_this_call_alone_and_the_door_signs_nothing_wider(api, db, world):
    """#102: its connector holds it at Ask for good, so a card for it offers Allow once and Deny; a client that asks for more is told so and nothing is decided."""
    world.install(ask_only=["create_issue"])
    send, plain = card(db, wire("create_issue")), card(db, wire("get_me"))
    by_id = {row["id"]: row for row in listed(api, state="pending")}
    assert by_id[send]["scopes"] == ["once"], "no task, chat or Always verb"
    assert "always" in by_id[plain]["scopes"] and "run" in by_id[plain]["scopes"], "a tool that is not held keeps its verbs"
    before = snapshot()
    for scope in ("run", "chat", "chat-prefix", "always"):
        reply = decide(api, send, scope=scope)
        assert reply.status_code == 400 and reply.json()["error"] == "bad_scope", (scope, reply.text)
        assert "sends to people" in reply.json()["detail"] and pending(db, send)
    assert snapshot() == before and postures()["create_issue"] == "ask"
    assert decide(api, send, scope="once").status_code == 200 and not pending(db, send)
    assert decide(api, send, scope="once").status_code == 409, "an answered card stays answered"


def test_the_store_refuses_a_wider_scope_for_a_send_to_people_whatever_route_asked(api, db, world):
    world.install(ask_only=["create_issue"])
    approval_id = card(db, wire("create_issue"))
    shown_sha = shown(api, approval_id)
    for scope in ("run", "chat", "always"):
        with pytest.raises(ValueError, match="sends to people"):
            approvals_store.decide(db, approval_id, "approved", by="owner", scope=scope, shown=shown_sha)
    assert pending(db, approval_id)
    assert approvals_store.decide(db, approval_id, "approved", by="owner", scope="once", shown=shown_sha) is True


def test_a_decision_whose_effect_raises_is_not_recorded_even_on_a_connection_that_goes_on(db):
    """`decide` rolls its own stamp back, so a caller that catches the refusal and commits later cannot record the half."""
    approval_id = card(db, wire("get_me"))

    def refuses():
        raise RuntimeError("the write refused")

    with pytest.raises(RuntimeError):
        approvals_store.decide(db, approval_id, "approved", by="owner", scope="always", effect=refuses)
    db.commit()
    assert pending(db, approval_id)
    assert approvals_store.decide(db, approval_id, "approved", by="owner", scope="always", effect=lambda: None)
    assert row_of(db, approval_id)["decision"] == "approved"


def test_an_always_tap_is_signed_as_a_tap_for_the_call_and_the_tag_says_nothing_wider(api, db, monkeypatch):
    """The tag binds the call; the posture file, which only the console writes, is what `always` widens."""
    monkeypatch.setenv(decision_mac.KEY_ENV, "k" * 32)
    assert put(api, "get_me", "ask").status_code == 200
    approval_id = card(db, wire("get_me"))
    assert decide(api, approval_id, scope="always").status_code == 200
    row = dict(db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone())
    assert row["scope"] == "always" and decision_mac.vouches(row)
    assert row["decided_mac"] == decision_mac.tag(
        approval_id=approval_id, trace_id=row["trace_id"], span_id=row["span_id"], tool=row["tool"], decision="approved",
        decided_at=row["decided_at"], content_sha256="", scope=None)


@attack("rt-41")
@pytest.mark.parametrize("holds", [{}, {"Authorization": f"Bearer {CELL_TOKEN}"}, {"Authorization": f"Bearer {TURN}"}],
                         ids=["nothing", "the shared cell token", "a live turn capability"])
def test_nothing_the_agent_holds_lists_the_queue_or_decides_a_card(api, db, holds):
    approval_id = card(db, wire("create_issue"))
    agent = TestClient(api.app)
    before = snapshot()
    for params in ({}, {"state": "pending", "plugin": "widgets", "kind": "plugin_tool", "conversation": "none"}, {"state": "history"}):
        assert agent.get("/api/v1/approvals", params=params, headers={"Authorization": "", **holds}).status_code == 401, params
    for more in ({"scope": "always", "confirm": True}, {"scope": "once"}):
        reply = agent.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": "approve", **more}, headers={"Authorization": "", **holds})
        assert reply.status_code == 401, more
    assert pending(db, approval_id) and snapshot() == before and postures()["create_issue"] == "ask"
    assert approval_id in ids(api, state="pending", plugin="widgets"), "the owner's bearer lists it"
