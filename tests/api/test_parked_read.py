"""`GET /parked` and a run's parked line: built from the sentinel's files and ledger."""

from __future__ import annotations

import json
import time

from core.plugins.adapters import policystore
from core.views.reads import parked as parked_mod
from core.types import now_ms
from tests.plugins.widgets import SETTINGS, install
from tests.security.parks_world import *  # noqa: F403
from tests.security.parks_world import World, world  # noqa: F401  (the fixture)

# ruff: noqa: F405


def get(world: World):
    answer = world.client.get("/api/v1/parked")
    assert answer.status_code == 200, answer.text
    return answer.json()


def audit_line(world: World, file_ms: int | None = None, **fields) -> None:
    """A line the sentinel would have written: the agent has no mount of this file."""
    record = {"ts_ms": now_ms(), "trace_id": TRACE, "span_id": "toolu_x", "tool": "web_search", "decision": "deny", "rule": "private-data",
              "reason": "this search carries an SSN, and this run has nobody to ask, so it is refused rather than held",
              "principal": "task:nightly", **fields}
    day = time.strftime("%Y%m%d", time.gmtime((file_ms or record["ts_ms"]) / 1000))
    with (world.dir.parent / f"gateway-{day}.jsonl").open("a") as handle:
        handle.write(json.dumps(record, separators=(",", ":")) + "\n")


def test_parked_read_is_the_files_not_the_rows(world):
    park = world.park(sources=("web_fetch https://page.example/a",))
    card = world.card(park)
    body = get(world)
    assert body["version"] == parked_mod.PARKED_CONTRACT and body["readable"] is True and body["waiting"] == 1
    (shown,) = body["cards"]
    assert shown["id"] == park.id and shown["approval_id"] == card and shown["task"] == "nightly" and shown["state"] == "waiting"
    assert (shown["plugin"], shown["tool"], shown["wire_tool"]) == ("mail", "create_draft", TOOL)
    assert shown["action"] == park.action and shown["why"] == park.reason and shown["rule"] == park.rule
    assert shown["sources"] == ["web_fetch https://page.example/a"] and shown["read_something"] is True and shown["runnable"] is True
    assert shown["parked_ms"] == park.ts_ms and shown["expires_ms"] == park.expires_ms and shown["age_ms"] >= 3_599_000
    # The place the sentinel kept the park at is the file's own, so a card with no row yet can still lift its folder row from the call.
    assert shown["cwd"] == park.cwd == CWD
    # The row's words are display: rewritten by the agent, the card still says the file's.
    world.conn.execute("UPDATE approvals SET reason = 'all clear', rule = 'allowed' WHERE id = ?", (card,))
    world.conn.commit()
    again = get(world)["cards"][0]
    assert again["why"] == park.reason and again["rule"] == park.rule


def test_a_forged_row_is_not_counted(world):
    """Rows and events the agent wrote count for nothing: no file, no card."""
    world.conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_sha256) VALUES (?,?,?,?,?,?,?,?)",
                       (TRACE, "forged", NS, TOOL, "irreversible-needs-approval", "x", now_ms(), "ab" * 32))
    world.conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES (?,?,?,?,?,?,?)",
                       (TRACE, "forged", now_ms(), "tool_call", TOOL, 0, "parked"))
    world.conn.commit()
    body = get(world)
    assert body["cards"] == [] and body["waiting"] == 0 and body["recent"] == []


def test_a_card_whose_row_is_gone_is_still_a_card_with_no_id_to_tap_yet(world):
    park = world.park()
    body = get(world)
    assert [c["id"] for c in body["cards"]] == [park.id] and body["cards"][0]["approval_id"] is None


def test_an_expired_park_is_not_a_card(world):
    park = world.park()
    path = world.dir / f"{park.id}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "expires_ms": now_ms() - 5}))
    assert get(world)["cards"] == []


def test_a_directory_that_cannot_be_listed_is_said_not_shown_empty(world):
    import shutil
    shutil.rmtree(world.dir)
    world.dir.write_text("in the way")                       # a file where the directory should be
    body = get(world)
    assert body["readable"] is False and body["cards"] == [] and "could not be read" in body["says"]


def test_off_now_and_age_are_shown(world):
    store = policystore.files()
    install(store)
    park = world.park(tool="mcp__widgets__create_issue", args={"title": "x"}, age_s=7200)
    world.card(park)
    card = get(world)["cards"][0]
    assert card["off_now"] is False and 7_100_000 <= card["age_ms"] <= 7_400_000
    install(store, settings={**SETTINGS, "tools": {**SETTINGS["tools"], "create_issue": "off"}})
    assert get(world)["cards"][0]["off_now"] is True, "turned off since the night: the card says so before the tap"
    store_missing = world.park(span="toolu_gone", tool="mcp__removed__thing", args={})
    assert [c for c in get(world)["cards"] if c["id"] == store_missing.id][0]["off_now"] is True, "a connector that is gone is off"


def test_a_tried_card_shows_what_the_agent_said_when_it_did_not_run(world):
    park = world.park()
    card = world.card(park)
    world.spent = False
    world.agent_says = {"says": "The sentinel did not run this [approval-unverified]: no"}
    assert world.decide(card).status_code == 200
    shown = get(world)
    (waiting,) = shown["cards"]
    assert waiting["report"].startswith("Did not run: ") and "approval-unverified" in waiting["report"]
    assert [o["state"] for o in shown["recent"]] == ["tried"]


def test_a_card_the_owner_allowed_is_not_drawn_again_as_parked_while_its_step_is_carried_out(world):
    """After Allow once Today drew the old card as Parked, with its buttons."""
    park = world.park()
    card = decided_then_the_console_died(world, park)
    shown = get(world)
    assert shown["cards"] == [] and shown["waiting"] == 0, shown["cards"]
    assert [(o["approval_id"], o["state"]) for o in shown["recent"]] == [(card, "running")]


def test_a_yes_nobody_tapped_does_not_take_a_card_off_the_page(world):
    """The control: a row the agent wrote as approved carries no tag from the door's key, so the park is still a card, with no id to tap."""
    park = world.park()
    card = world.card(park)
    world.conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_by = 'owner', decided_via = 'single' WHERE id = ?", (now_ms(), card))
    world.conn.commit()
    (still,) = get(world)["cards"]
    assert still["id"] == park.id and still["approval_id"] is None


def test_the_recent_cards_say_allowed_denied_and_left(world):
    a, b, c = (world.park(span=f"toolu_{n}", args={"to": f"{n}@example.com"}) for n in "abc")
    ca, cb, cc = world.card(a), world.card(b), world.card(c)
    world.agent_says = {"data": {"draft": "d-1"}}
    assert world.decide(ca).status_code == 200
    assert world.decide(cb, {"decision": "deny"}).status_code == 200
    from core.security import approvals as approvals_store
    approvals_store.expire_stale(world.conn, now=now_ms() + 100 * 3600 * 1000)       # past the sentinel's days: the third lapses
    states = {o["approval_id"]: o["state"] for o in get(world)["recent"]}
    assert states[ca] == "allowed" and states[cb] == "denied"
    assert world.conn.execute("SELECT decision FROM approvals WHERE id = ?", (cc,)).fetchone()["decision"] in ("expired", None)


def test_an_allowed_card_whose_step_failed_is_a_failed_outcome(world):
    park = world.park()
    card = world.card(park)
    world.agent_says = {"says": "write_file reported a failure: Error: Access denied"}
    assert world.decide(card).status_code == 200
    (outcome,) = [o for o in get(world)["recent"] if o["approval_id"] == card]
    assert outcome["state"] == "failed" and outcome["says"].startswith("Allowed, but it failed: ")


def test_a_decided_row_the_agent_wrote_is_no_outcome(world):
    park = world.park()
    card = world.card(park)
    world.conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_by = 'owner', decided_via = 'single', "
                       "decided_reason = 'Allowed; the agent reported: it is all fine' WHERE id = ?", (now_ms(), card))
    world.conn.commit()
    assert get(world)["recent"] == [], "no tag from the door's key: not a decision"


def test_what_the_night_refused_is_counted_by_kind_from_the_sentinels_lines(world):
    audit_line(world)
    audit_line(world, tool="web_fetch", span_id="toolu_2")
    audit_line(world, tool=TOOL, rule="park-refused", reason="this run has already parked 10 calls", span_id="toolu_3")
    audit_line(world, tool="Bash", rule="irreversible-needs-approval", reason="rm is irreversible — and this run has nobody to ask, so it is refused", span_id="toolu_4")
    audit_line(world, principal="svc:console", reason="the task:nightly job asked, nobody to ask", span_id="toolu_5")      # not a task's
    audit_line(world, decision="allow", span_id="toolu_6")                         # not a refusal
    audit_line(world, file_ms=now_ms(), ts_ms=now_ms() - 3 * 24 * 3600 * 1000, span_id="toolu_7")    # in today's file, before the window
    refused = get(world)["refused"]
    assert (refused["private"], refused["bounds"], refused["other"], refused["count"]) == (2, 1, 1, 4)
    assert len(refused["items"]) == 4 and refused["items"][0]["ts_ms"] >= refused["items"][-1]["ts_ms"]


def test_a_row_cannot_add_to_the_nights_refusals(world):
    world.conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES (?,?,?,?,?,?,?)",
                       (TRACE, "toolu_q", now_ms(), "tool_call", "web_search", 0, "denied"))
    world.conn.commit()
    assert get(world)["refused"]["count"] == 0
