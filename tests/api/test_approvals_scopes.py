"""What the Approvals page reads of a card (PNP-21): the verbs its `scopes` allow."""

from __future__ import annotations

import itertools

import pytest

from core.security.audit import RETIRED_RULES
from core.types import now_ms
from tests.api.test_approvals_queue import (  # noqa: F401  (the fixtures the queue's walls are built on)
    api, card, db, decide, install_card, listed, pending, snapshot, wire, world,
)
from tests.security.attacks import attack

_ids = itertools.count(5000)


def card_of(db, rule: str, tool: str, *, trace: str | None = None) -> int:
    """An undecided card of the given rule whose tool column names `tool`, as a row the agent rewrote could. The database refuses to insert a
    retired kind, so that one is written under another rule and rewritten: what a room with the state database does."""
    n = next(_ids)
    cur = db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace or f"t-{n}", f"span-{n}", "work", tool, "held" if rule in RETIRED_RULES else rule, "held", now_ms() - 4000, f"call {tool}"))
    if rule in RETIRED_RULES:
        db.execute("UPDATE approvals SET rule = ? WHERE id = ?", (rule, cur.lastrowid))
    db.commit()
    return int(cur.lastrowid)


def by_id(api, **params) -> dict[int, dict]:
    return {row["id"]: row for row in listed(api, **params)}


@attack("rt-41")
@pytest.mark.parametrize("rule", ["TASK:run", "PROVIDER:endpoint", "MODEL:delete", "PLUGIN:install", "PLUGIN:update"])
def test_always_is_for_a_plugin_tools_card_by_its_kind_and_not_by_the_spelling_of_its_tool(api, db, rule):
    """A card of another kind whose tool column reads like a plugin's cannot set that tool to Allow, confirmed or not."""
    rewritten = card_of(db, rule, wire("get_me"), trace="task-run:nightly" if rule == "TASK:run" else None)
    ordinary = card(db, wire("get_me"))
    before = snapshot()
    for more in ({}, {"confirm": True}):
        reply = decide(api, rewritten, scope="always", **more)
        assert reply.status_code == 400 and reply.json()["error"] == "bad_scope", reply.text
    assert pending(db, rewritten) and snapshot() == before, "nothing was decided and no position moved"
    assert decide(api, ordinary, scope="always").status_code == 200, "the same tool on a connector tool's own card is still tapped always"


def test_a_card_lists_the_verbs_it_takes(api, db):
    chat = card(db, wire("create_issue"), conversation=None)
    no_run = card(db, wire("create_issue"), run=False)
    builtin = card(db, "Bash")
    install = install_card(db)
    task = card_of(db, "TASK:run", "automation", trace="task-run:nightly")
    seen = by_id(api, state="pending")
    assert seen[chat]["scopes"] == ["once", "run", "always"], "a connector tool's card in a run: this call, this task, this tool from now on"
    assert seen[no_run]["scopes"] == ["once", "always"], "no run, no task to scope"
    assert seen[builtin]["scopes"] == ["once", "run"], "a built-in tool has no position to set"
    assert seen[install]["scopes"] == ["once"], "an install executes on the tap"
    assert seen[task]["scopes"] == ["once"], "a task start executes on the tap"


def test_every_scope_a_card_lists_is_one_the_decide_route_takes(api, db):
    approval_id = card(db, wire("get_me"))
    listed_scopes = by_id(api, state="pending")[approval_id]["scopes"]
    assert set(listed_scopes) <= {"once", "run", "mark", "always"}
    for scope in listed_scopes:
        again = card(db, wire("get_me"))
        reply = decide(api, again, scope=scope)
        assert reply.status_code == 200 and reply.json()["decision"] == "approved", (scope, reply.text)


def test_a_decided_card_lists_no_verbs(api, db):
    done = card(db, wire("get_me"), decided_at=now_ms() - 1000)
    assert "scopes" not in by_id(api, state="history")[done], "nothing is left to decide"


def private_card(db, *, run: bool = True) -> int:
    """A card the sentinel raised for a call that carries the owner's private data."""
    n = next(_ids)
    trace = f"t-{n}"
    if run:
        db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?,?,?,?,?,?,?)",
                   (trace, "a task", "work", "cheap", "test", now_ms() - 5000, "needs_approval"))
    cur = db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace, f"span-{n}", "work", "web_search", "private-data", "held", now_ms() - 4000, "search [a name, not kept]"))
    db.commit()
    return int(cur.lastrowid)


@attack("rt-47")
def test_a_private_card_takes_mark_where_another_takes_run_and_no_other_card_takes_it(api, db):
    """The grant on a private mark comes from the card that named it: that card lists `mark` in place of `run`."""
    private, no_run, builtin = private_card(db), private_card(db, run=False), card(db, "Bash")
    seen = by_id(api, state="pending")
    assert seen[private]["scopes"] == ["once", "mark"] and seen[no_run]["scopes"] == ["once"]
    assert seen[builtin]["scopes"] == ["once", "run"]
    reply = decide(api, builtin, scope="mark")
    assert reply.status_code == 400 and reply.json()["error"] == "bad_scope", reply.text
    assert pending(db, builtin), "a refused scope decides nothing"
    taken = decide(api, private, scope="mark")
    assert taken.status_code == 200 and taken.json()["decision"] == "approved", taken.text
    assert db.execute("SELECT scope FROM approvals WHERE id = ?", (private,)).fetchone()[0] == "mark"


def private_card_on(db, tool: str) -> int:
    """A private-data card whose call is `tool`, which may be a plugin's: the card's rule decides what it is, not its tool column."""
    n = next(_ids)
    trace = f"t-{n}"
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?,?,?,?,?,?,?)",
               (trace, "a task", "work", "cheap", "test", now_ms() - 5000, "needs_approval"))
    cur = db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace, f"span-{n}", "work", tool, "private-data", "held", now_ms() - 4000, f"call {tool}"))
    db.commit()
    return int(cur.lastrowid)


@attack("rt-47")
@pytest.mark.parametrize("tool", [wire("create_issue"), "web_search", "web_fetch", "bash"])
def test_private_data_never_gets_always(api, db, tool):
    """A private-data card is a card of its own kind, whatever tool it names: it lists no `always`."""
    approval_id = private_card_on(db, tool)
    seen = by_id(api, state="pending")[approval_id]
    assert seen["kind"] == "private_data" and seen["scopes"] == ["once", "mark"], seen
    before = snapshot()
    for more in ({}, {"confirm": True}):
        reply = decide(api, approval_id, scope="always", **more)
        assert reply.status_code == 400 and reply.json()["error"] == "bad_scope", reply.text
        assert "private data" in reply.json()["detail"]
    assert pending(db, approval_id) and snapshot() == before, "nothing was decided and no position moved"
    assert decide(api, approval_id, scope="mark").status_code == 200, "its own verb still works"


def test_the_decide_store_refuses_always_on_a_private_card_too(db):
    """The store is not left to the route: a caller that reaches `decide` directly gets no standing yes for private data."""
    from core.security import approvals as approvals_store
    approval_id = private_card_on(db, wire("create_issue"))
    with pytest.raises(ValueError, match="never given"):
        approvals_store.decide(db, approval_id, "approved", by="owner", scope="always")
    assert pending(db, approval_id)


def test_a_private_card_is_found_by_its_kind(api, db):
    private, ordinary = private_card_on(db, "web_search"), card(db, wire("get_me"))
    assert set(by_id(api, state="pending", kind="private_data")) == {private}
    assert private not in by_id(api, state="pending", kind="plugin_tool") and ordinary in by_id(api, state="pending", kind="plugin_tool")


@attack("rt-61")
def test_a_gap_card_takes_allow_once_and_the_route_refuses_anything_wider(api, db, monkeypatch):
    """The card for text a chat can no longer check (docs/specs/read-leak.md, "Gaps") lists `once` alone."""
    from core.security import decision_mac
    from tests.security import test_private_card as cards

    monkeypatch.setenv(decision_mac.KEY_ENV, cards.KEY)
    gap = cards._held(db, cards._spool(private_match=cards.GAP_MATCH, leaves=cards.GAP_LEAVES, sources=["bash"], host="html.duckduckgo.com"))
    seen = by_id(api, state="pending")[gap]
    assert seen["kind"] == "private_data" and seen["scopes"] == ["once"], seen
    for scope in ("mark", "run", "always"):
        reply = decide(api, gap, scope=scope)
        assert reply.status_code == 400 and reply.json()["error"] == "bad_scope", (scope, reply.text)
    assert pending(db, gap), "a refused scope decides nothing"
    assert decide(api, gap, scope="once").status_code == 200
