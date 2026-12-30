"""`expire_stale` — closing the approval rows nobody will ever decide."""

from __future__ import annotations

import pytest

from core.db.events import SqliteEventSink
from core.security import approvals as approvals_mod
from core.security.approval_decide import CARDLESS_RUN_SAYS
from core.security.approval_queue import card_ttl_ms, close_cardless_runs
from core.types import Caps, now_ms
from tests.doubles import fresh_db


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "t.db")
    return c


def _run(conn, trace, status, *, ended_ts=None):
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "a task", "work", "cheap", "claude_code", Caps(), now_ms())
    sink.finish_run(trace, status, ended_ts if ended_ts is not None else now_ms(), "an answer")
    return trace


def _approval(conn, trace, *, requested_at=None):
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?, ?, 'work', 'Bash', 'irreversible-needs-approval', "
        "'irreversible', ?, ?)",
        (trace, f"span-{trace}", requested_at if requested_at is not None else now_ms(),
         "rm -rf ~/notes"))
    conn.commit()
    return cur.lastrowid


DAY = 24 * 3600 * 1000


def test_a_moot_approval_well_past_the_window_expires(conn):
    old = now_ms() - 3 * DAY
    _run(conn, "finished", "ok", ended_ts=old)
    approval_id = _approval(conn, "finished", requested_at=old)

    closed = approvals_mod.expire_stale(conn)

    assert closed == [approval_id]
    row = conn.execute(
        "SELECT decided_at, decision, decided_by, decided_via, decided_reason "
        "FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    assert row["decided_at"] is not None
    assert row["decision"] == "expired"
    assert row["decided_by"] == "system", "an expiry must never claim a human decided"
    assert row["decided_via"] == "expired"
    assert row["decided_reason"], "a row nobody remembers deciding must say why it closed"
    # And it has genuinely left both queues — it is neither waiting on the user nor sitting
    # as undecided history any more.
    assert approvals_mod.pending_approvals(conn) == []
    assert approvals_mod.stale_approvals(conn) == []


def test_a_moot_approval_inside_the_window_is_left_alone(conn):
    """`stale_approvals` exists so a moot pause is visible as history for a while after its run ends."""
    recent = now_ms() - 3600_000  # one hour ago, well inside the 24h grace
    _run(conn, "finished", "ok", ended_ts=recent)
    approval_id = _approval(conn, "finished", requested_at=recent)

    closed = approvals_mod.expire_stale(conn)

    assert closed == []
    row = conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_at"] is None
    assert [a["id"] for a in approvals_mod.stale_approvals(conn)] == [approval_id], (
        "a fresh moot row must still read as history, not vanish and not queue")


def test_a_waiting_card_expires_after_a_day_and_not_before(conn):
    """Design rule: a card nobody decided within a day is closed rather than left to be tapped later."""
    _run(conn, "parked-old", "needs_approval", ended_ts=now_ms() - 2 * DAY)
    old = _approval(conn, "parked-old", requested_at=now_ms() - 2 * DAY)
    _run(conn, "parked-new", "needs_approval")
    new = _approval(conn, "parked-new", requested_at=now_ms() - 3600_000)

    assert approvals_mod.expire_stale(conn) == [old]
    row = conn.execute("SELECT decision, decided_by FROM approvals WHERE id = ?",
                       (old,)).fetchone()
    assert row["decision"] == "expired" and row["decided_by"] == "system"
    assert [a["id"] for a in approvals_mod.pending_approvals(conn)] == [new]

    # AND THE RUN IT HELD ENDS, on the deny's own path, saying so in one human line; the
    # hour-old card's run is untouched.
    ended = conn.execute("SELECT status, output FROM runs WHERE trace_id = 'parked-old'"
                         ).fetchone()
    assert ended["status"] == "error" and ended["output"] == approvals_mod.EXPIRED_RUN_SAYS
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'parked-new'"
                        ).fetchone()["status"] == "needs_approval"


def test_a_card_whose_run_is_gone_expires_after_a_short_grace(conn):
    """A card naming a run this database no longer has cannot be resumed by any tap."""
    orphan = _approval(conn, "no-such-run", requested_at=now_ms() - 3600_000)
    just_filed = _approval(conn, "not-written-yet", requested_at=now_ms())

    assert approvals_mod.expire_stale(conn) == [orphan]
    assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                        (just_filed,)).fetchone()["decided_at"] is None


def test_a_card_that_belongs_to_no_run_by_construction_is_not_an_orphan(conn):
    """A task's run card, a standing offer and a plugin's install or update card name a sentinel trace no `runs` row ever has: the run is what
    approving creates, or there is none. An install card the owner comes back to after ten minutes still installs."""
    eleven_min = now_ms() - 11 * 60 * 1000
    task = _approval(conn, "task-run:research", requested_at=eleven_min)
    offer = _approval(conn, "offer:job:nightly:work", requested_at=eleven_min)
    install = _approval(conn, "plugin-install:" + "a" * 32, requested_at=eleven_min)
    _run(conn, "deleted", "needs_approval")
    orphan = _approval(conn, "deleted", requested_at=eleven_min)
    conn.execute("DELETE FROM runs WHERE trace_id = 'deleted'")
    conn.commit()

    assert approvals_mod.expire_stale(conn) == [orphan]
    for card in (task, offer, install):
        assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                            (card,)).fetchone()["decided_at"] is None
    assert sorted(approvals_mod.expire_stale(conn, now=now_ms() + DAY)) == [task, offer, install]


def test_an_expired_card_cannot_be_spent_by_a_tap(conn, tmp_path, monkeypatch):
    """Expired is terminal: `decide()` will not touch it, the decide route refuses it by name, and no decision tag is minted."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    orphan = _approval(conn, "no-such-run", requested_at=now_ms() - 3600_000)
    approvals_mod.expire_stale(conn)
    assert approvals_mod.decide(conn, orphan, "approved", by="owner") is False

    db = conn.execute("PRAGMA database_list").fetchone()["file"]
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "expiry-token")
    client = TestClient(create_app(db))
    client.headers["Authorization"] = "Bearer expiry-token"
    tapped = client.post(f"/api/v1/approvals/{orphan}/decide", json={"decision": "approve"})
    assert tapped.status_code == 409, tapped.text
    assert tapped.json()["error"] == "expired"
    row = conn.execute("SELECT decision, decided_mac FROM approvals WHERE id = ?",
                       (orphan,)).fetchone()
    assert row["decision"] == "expired" and row["decided_mac"] is None


def test_expire_stale_closes_a_mixed_batch_correctly(conn):
    """The realistic shape: a card waiting two days, a moot card from an hour ago, and two moot cards two days old."""
    old = now_ms() - 2 * DAY
    recent = now_ms() - 3600_000

    _run(conn, "parked", "needs_approval")
    waiting = _approval(conn, "parked", requested_at=old)

    _run(conn, "fresh-moot", "ok", ended_ts=recent)
    fresh_moot = _approval(conn, "fresh-moot", requested_at=recent)

    _run(conn, "old-moot-1", "ok", ended_ts=old)
    old_moot_1 = _approval(conn, "old-moot-1", requested_at=old)
    _run(conn, "old-moot-2", "error", ended_ts=old)
    old_moot_2 = _approval(conn, "old-moot-2", requested_at=old)

    closed = approvals_mod.expire_stale(conn)

    assert sorted(closed) == sorted([waiting, old_moot_1, old_moot_2])
    remaining_pending = {a["id"] for a in approvals_mod.pending_approvals(conn)}
    remaining_stale = {a["id"] for a in approvals_mod.stale_approvals(conn)}
    assert remaining_pending == set()
    assert remaining_stale == {fresh_moot}


def test_expiring_uses_decide_neither_via_nor_by(conn):
    """`decide()` is the function that means "a human just tapped" — `by` is required and non-blank, `via` is restricted to `{'single', 'bulk'}`."""
    from core.security import approval_telemetry as telem_mod

    # One approval a human actually decided — same (rule, tool, ns) as the moot ones
    # below, `_approval`'s fixed shape, so a leak puts them in the SAME telemetry class.
    old = now_ms() - 3 * DAY
    _run(conn, "decided-by-human", "ok", ended_ts=old)
    human_id = _approval(conn, "decided-by-human", requested_at=old)
    assert approvals_mod.decide(conn, human_id, "approved", by="owner", via="single")

    # Three moot rows ten days back: the gap to the live rows is what makes the
    # `approval_median_min` assertion below a guard rather than a coin flip.
    ancient = now_ms() - 10 * DAY
    for i in range(3):
        trace = f"moot-{i}"
        _run(conn, trace, "ok", ended_ts=ancient)
        _approval(conn, trace, requested_at=ancient)

    before_telem = telem_mod.telemetry_classes(conn)

    closed = approvals_mod.expire_stale(conn)
    assert len(closed) == 3, "the three moot rows, and only those, close"

    row = conn.execute("SELECT decided_via FROM approvals WHERE id = ?",
                       (closed[0],)).fetchone()
    assert row["decided_via"] not in ("single", "bulk")
    assert row["decided_via"] == "expired"

    after_telem = telem_mod.telemetry_classes(conn)

    assert after_telem == before_telem, "expire_stale must be invisible to the fatigue telemetry end to end"


def test_the_door_sweeps_at_boot(conn, monkeypatch):
    """The sweep is the door's, on its own clock: a door that has just started has already closed the cards nobody will decide, before anyone reads the badge."""
    import time

    from fastapi.testclient import TestClient

    from core.api import create_app

    orphan = _approval(conn, "no-such-run", requested_at=now_ms() - 3600_000)
    db = conn.execute("PRAGMA database_list").fetchone()["file"]
    # A deadline, not a fixed retry count: boot + migrations on a loaded parallel runner
    # can take longer than a hardcoded 2.5s, and a slow sweep is not a product failure.
    deadline = time.monotonic() + 20.0
    with TestClient(create_app(db)):
        row = None
        while time.monotonic() < deadline:
            row = conn.execute("SELECT decision FROM approvals WHERE id = ?",
                               (orphan,)).fetchone()
            if row["decision"] == "expired":
                break
            time.sleep(0.05)
    assert row["decision"] == "expired", "the door came up and left the card pending"


def test_a_tap_that_lands_between_the_sweeps_read_and_write_wins(conn, monkeypatch):
    _run(conn, "tapped", "needs_approval", ended_ts=now_ms() - 2 * DAY)
    tapped = _approval(conn, "tapped", requested_at=now_ms() - 2 * DAY)
    _run(conn, "left", "needs_approval", ended_ts=now_ms() - 2 * DAY)
    left = _approval(conn, "left", requested_at=now_ms() - 2 * DAY)

    real_execute = conn.execute
    state = {"tapped": False}

    class _Between:
        """The connection, with one tap slipped in the moment the sweep's read returns."""
        def __getattr__(self, name):
            return getattr(conn, name)

        def __enter__(self):
            return conn.__enter__()

        def __exit__(self, *exc):
            return conn.__exit__(*exc)

        def execute(self, sql, *args):
            out = real_execute(sql, *args)
            if not state["tapped"] and "WHERE a.decided_at IS NULL" in sql:
                rows = out.fetchall()
                assert approvals_mod.decide(conn, tapped, "approved", by="owner")
                state["tapped"] = True

                class _Rows:
                    def fetchall(self):
                        return rows
                return _Rows()
            return out

    assert approvals_mod.expire_stale(_Between()) == [left]
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?",
                        (tapped,)).fetchone()["decision"] == "approved"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'tapped'"
                        ).fetchone()["status"] == "needs_approval"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'left'"
                        ).fetchone()["status"] == "error"


# -------------------------------------------------- a parked run with no card left to answer it ----

def _withdraw(conn, card):
    """The card leaves the queue the way a withdrawal does: closed, decided by nobody."""
    from core.security import supersede as supersede_mod

    with conn:
        assert supersede_mod.withdraw_in(conn, [card], supersede_mod.SUPERSEDED) == [card]


def test_a_parked_run_whose_last_card_left_the_queue_is_closed_not_held(conn):
    """The tray and the queue stopped offering the run a card, and the run row went on saying `needs_approval`, so Activity read "held · waiting on you" for a question nobody could answer."""
    from core.sessions import store as sessions_mod

    old = now_ms() - 2 * 3600_000
    _run(conn, "stale", "needs_approval", ended_ts=old)
    session = sessions_mod.create(conn, title="c")
    sessions_mod.link_run(conn, "stale", session.id, "chat")
    sessions_mod.append(conn, session.id, "assistant", "Paused: approve it.", trace_id="stale",
                        status="needs_approval")
    _withdraw(conn, _approval(conn, "stale", requested_at=old))

    assert approvals_mod.expire_stale(conn) == []                  # no card was left to expire
    ended = conn.execute("SELECT status, output FROM runs WHERE trace_id = 'stale'").fetchone()
    assert ended["status"] == "error" and ended["output"] == CARDLESS_RUN_SAYS
    bubble = conn.execute("SELECT content, status FROM messages WHERE trace_id = 'stale'").fetchone()
    assert (bubble["status"], bubble["content"]) == ("error", CARDLESS_RUN_SAYS)


def test_a_run_parked_for_a_day_with_no_card_at_all_is_closed(conn):
    """A long-held turn that `GET /approvals` answered `[]` for."""
    _run(conn, "ghost", "needs_approval", ended_ts=now_ms() - 27 * DAY)
    approvals_mod.expire_stale(conn)
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'ghost'").fetchone()["status"] == "error"


@pytest.mark.parametrize("how", ["waiting", "approved", "denied", "just parked"])
def test_a_parked_run_somebody_can_still_act_on_is_left_alone(conn, how):
    """A pending card, a tap that was recorded while the run could not be carried on (the decide route says "tap again", or it is tried again by itself: `core.agent.loop.resume_retry`), and a run that parked this minute and whose card is still being filed are all held, truly."""
    old = now_ms() - 2 * 3600_000
    _run(conn, "held", "needs_approval", ended_ts=now_ms() if how == "just parked" else old)
    if how != "just parked":
        card = _approval(conn, "held", requested_at=old)
        if how in ("approved", "denied"):
            assert approvals_mod.decide(conn, card, "approved" if how == "approved" else "denied", by="owner")
    approvals_mod.expire_stale(conn)
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'held'").fetchone()["status"] == "needs_approval"


def test_the_newest_card_decides_it_not_an_earlier_tap(conn):
    """A run tapped once and parked again on a second card that then left the queue is held on nothing, though the first card was approved."""
    old = now_ms() - 3 * 3600_000
    _run(conn, "twice", "needs_approval", ended_ts=old)
    first = _approval(conn, "twice", requested_at=old - 1000)
    assert approvals_mod.decide(conn, first, "approved", by="owner")
    _withdraw(conn, _approval(conn, "twice", requested_at=old))
    approvals_mod.expire_stale(conn)
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'twice'").fetchone()["status"] == "error"


# ------------------------------ the cardless pass folds the guard's ledger first ----

def _filed_by_the_guard_but_not_folded(conn, tmp_path, monkeypatch, trace="unfolded"):
    """A run parked two hours ago on a call the guard held."""
    import json

    from core.types import Event

    directory = tmp_path / "audit"
    directory.mkdir()
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(directory))
    old = now_ms() - 2 * 3600_000
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "a task", "work", "cheap", "claude_code", Caps(), old)
    sink.emit(Event(trace_id=trace, span_id="toolu_w", parent_id="turn-1", kind="tool_call", tool="Write", ns="work",
                    allowed=None))
    sink.finish_run(trace, "needs_approval", old, "paused")
    (directory / "gateway-20260806.jsonl").write_text(json.dumps({
        "ts_ms": old, "trace_id": trace, "span_id": "toolu_w", "ns": "work", "tool": "Write", "tool_use_id": "toolu_w",
        "decision": "need_approval", "rule": "irreversible-needs-approval", "reason": "irreversible"}) + "\n")
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE trace_id = ?", (trace,)).fetchone()[0] == 0
    return trace


def test_a_run_parked_on_a_card_the_guard_filed_but_nobody_folded_is_not_closed(conn, tmp_path, monkeypatch):
    """The sweep folds the ledger before it decides a run has no card."""
    trace = _filed_by_the_guard_but_not_folded(conn, tmp_path, monkeypatch)
    approvals_mod.expire_stale(conn)
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace,)).fetchone()["status"] == "needs_approval"
    assert [a["trace_id"] for a in approvals_mod.pending_approvals(conn)] == [trace], "the folded card is the one to tap"


def test_a_fold_that_fails_skips_the_cardless_pass(conn, tmp_path, monkeypatch):
    """Without the ledger read there is no telling a missing card from an unfolded one."""
    from core.security import audit as audit_mod

    trace = _filed_by_the_guard_but_not_folded(conn, tmp_path, monkeypatch)
    real = audit_mod.ingest

    def broken(_conn):
        raise OSError("the ledger could not be read")

    monkeypatch.setattr(audit_mod, "ingest", broken)
    approvals_mod.expire_stale(conn)
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace,)).fetchone()["status"] == "needs_approval"
    monkeypatch.setattr(audit_mod, "ingest", real)
    (tmp_path / "audit" / "gateway-20260806.jsonl").write_text("")        # the guard filed nothing after all
    conn.execute("UPDATE audit_cursor SET lines_read = 0")
    approvals_mod.expire_stale(conn)
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace,)).fetchone()["status"] == "error"


def test_a_fold_already_running_skips_the_cardless_pass(conn, tmp_path, monkeypatch):
    """A fold in progress (the door's own, for a turn) has lines the log does not hold yet: the pass waits for the next sweep."""
    import threading

    from core.security import audit as audit_mod

    trace = _filed_by_the_guard_but_not_folded(conn, tmp_path, monkeypatch)
    (tmp_path / "audit" / "gateway-20260806.jsonl").write_text("")
    held, release = threading.Event(), threading.Event()

    def folding():
        with audit_mod.INGEST_LOCK:
            held.set()
            release.wait(10)

    thread = threading.Thread(target=folding)
    thread.start()
    try:
        assert held.wait(5)
        assert close_cardless_runs(conn) == []
        assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace,)).fetchone()["status"] == "needs_approval"
    finally:
        release.set()
        thread.join()
    assert close_cardless_runs(conn) == [trace]


def test_a_card_says_when_it_closes_and_closes_then_whenever_the_sweep_last_ran(conn):
    """No card said when it would close, and one past its day stayed tappable until the hourly sweep came round."""
    _run(conn, "held-old", "needs_approval", ended_ts=now_ms() - DAY - 60_000)
    old = _approval(conn, "held-old", requested_at=now_ms() - DAY - 60_000)
    _run(conn, "held-new", "needs_approval")
    new_at = now_ms() - 3600_000
    new = _approval(conn, "held-new", requested_at=new_at)

    listed = {card["id"]: card["expires_at"] for card in approvals_mod.pending_approvals(conn)}
    assert listed[new] == new_at + card_ttl_ms()

    assert approvals_mod.expire_due(conn, new) is None
    assert "nothing ran" in (approvals_mod.expire_due(conn, old) or "")
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?", (old,)).fetchone()["decision"] == "expired"
    assert conn.execute("SELECT output FROM runs WHERE trace_id = 'held-old'").fetchone()["output"] == approvals_mod.EXPIRED_RUN_SAYS
    assert approvals_mod.next_expiry(conn) == new_at + card_ttl_ms()


def test_a_list_read_between_two_sweeps_never_shows_a_card_past_its_day(conn):
    """The queue and the badge counted what the sweep had not reached yet."""
    _run(conn, "held-late", "needs_approval", ended_ts=now_ms() - DAY - 60_000)
    late = _approval(conn, "held-late", requested_at=now_ms() - DAY - 60_000)
    _run(conn, "held-live", "needs_approval")
    live = _approval(conn, "held-live", requested_at=now_ms() - 5 * 3600_000)

    assert [card["id"] for card in approvals_mod.pending_approvals(conn)] == [live]
    # Nothing was written by the read: the sweep (or a tap's `expire_due`) still closes it, with its sentence.
    assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?", (late,)).fetchone()["decided_at"] is None
    assert approvals_mod.expire_stale(conn) == [late]


def test_a_waiting_card_closes_at_the_policys_card_ttl(conn, tmp_path, monkeypatch):
    """The owner's clock (`agent.approval_card_ttl_secs`), not a fixed day: past it a card nobody answered closes, and its run settles saying so."""
    import json
    from pathlib import Path

    shipped = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
    shipped["agent"]["approval_card_ttl_secs"] = 2 * 3600
    planted = tmp_path / "policy.json"
    planted.write_text(json.dumps(shipped))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(planted))
    _run(conn, "held-3h", "needs_approval")
    old = _approval(conn, "held-3h", requested_at=now_ms() - 3 * 3600_000)
    _run(conn, "held-1h", "needs_approval")
    _approval(conn, "held-1h", requested_at=now_ms() - 3600_000)

    assert approvals_mod.expire_stale(conn) == [old]
    ended = conn.execute("SELECT status, output FROM runs WHERE trace_id = 'held-3h'").fetchone()
    assert ended["status"] == "error" and ended["output"] == approvals_mod.EXPIRED_RUN_SAYS
    assert "day" not in approvals_mod.EXPIRED_RUN_SAYS


def test_a_card_for_a_room_kept_for_its_chat_closes_when_the_room_would(conn, monkeypatch):
    """A browser card said "expires in 6 h", but the room it runs in, kept for the chat, closes 10 minutes after its last call."""
    from types import SimpleNamespace

    from core.plugins.adapters import policystore
    from core.workload.spec import IDLE_S

    stored = {name: SimpleNamespace(spec=SimpleNamespace(kept=kept, origin=None, directions=()), tools=[]) for name, kept in (("browser", True), ("notes", False))}
    monkeypatch.setattr(policystore, "files", lambda: SimpleNamespace(read=stored.get))
    from core.sessions import store as sessions_mod

    at, idle, chat = now_ms() - 60_000, int(IDLE_S * 1000), sessions_mod.create(conn, title="kept").id
    cards = {}
    for trace, tool, chat in (("kept", "mcp__browser__browser_click", chat), ("unkept", "mcp__notes__write", chat), ("chatless", "mcp__browser__browser_click", None)):
        _run(conn, trace, "needs_approval")
        conn.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?", (chat, trace))
        cards[trace] = conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest) "
                                    "VALUES (?, ?, 'work', ?, 'irreversible-needs-approval', 'r', ?, 'x')", (trace, f"s-{trace}", tool, at)).lastrowid
    conn.commit()

    listed = {card["id"]: card["expires_at"] for card in approvals_mod.pending_approvals(conn)}
    assert listed == {cards["kept"]: at + idle, cards["unkept"]: at + card_ttl_ms(), cards["chatless"]: at + card_ttl_ms()}
    assert approvals_mod.next_expiry(conn) == at + idle
    assert approvals_mod.expire_stale(conn, now=at + idle + 1) == [cards["kept"]]
    said = conn.execute("SELECT decided_reason FROM approvals WHERE id = ?", (cards["kept"],)).fetchone()[0]
    assert said == "expired — the browser session this step was for closed after 10 minutes idle, so nothing ran"



def _filed_at(conn, at, *, slug="custom"):
    """An install card and a model-address card, the two with no run by construction, as the console files them, both filed at `at`."""
    from core.plugins.domain.installcard import TRACE_PREFIX
    from core.security import audit as audit_mod

    install = audit_mod.file_plugin_install(conn, trace=f"{TRACE_PREFIX}job-1", job="job-1", plugin={"name": "widgets", "spec_digest": "ab" * 32}, by="console")
    endpoint = audit_mod.file_provider_endpoint(conn, slug=slug, base_url="https://stub.example/v1", host="stub.example", by="console")
    conn.execute("UPDATE approvals SET requested_at = ?", (at,))
    conn.commit()
    return install, endpoint


def test_an_install_card_and_a_model_address_card_live_as_long_as_the_card_ttl_and_close_naming_no_run(conn, tmp_path, monkeypatch):
    """Both belong to no run, so the ten minutes an orphan gets were theirs too, closing them with "the run this card paused no longer exists"."""
    assert card_ttl_ms() == 6 * 3600_000, "the shipped ttl"
    at = now_ms() - 11 * 60_000
    install, endpoint = _filed_at(conn, at)

    assert approvals_mod.expire_stale(conn) == [], "eleven minutes in, past an orphan's grace"
    assert {card["id"]: card["expires_at"] for card in approvals_mod.pending_approvals(conn)} == {install: at + card_ttl_ms(), endpoint: at + card_ttl_ms()}
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "expiry-token")
    client = TestClient(create_app(conn.execute("PRAGMA database_list").fetchone()["file"]), headers={"Authorization": "Bearer expiry-token"})
    assert client.get(f"/api/v1/approvals/{install}").json()["expires_at"] == at + card_ttl_ms(), "the install's own page asks for one card, not the list"
    assert approvals_mod.next_expiry(conn, endpoint) == at + card_ttl_ms()

    assert approvals_mod.expire_stale(conn, now=at + card_ttl_ms() - 1) == []
    assert sorted(approvals_mod.expire_stale(conn, now=at + card_ttl_ms())) == sorted([install, endpoint])
    for card in (install, endpoint):
        said = conn.execute("SELECT decided_reason FROM approvals WHERE id = ?", (card,)).fetchone()[0]
        assert said == "expired — nobody answered this card in time, so it is closed and nothing was approved"
        assert "run" not in said
    assert client.get(f"/api/v1/approvals/{install}").json()["expires_at"] is None, "decided: no clock"

    # An orphan, a run's card whose run is gone, still says so.
    orphan = _approval(conn, "no-such-run", requested_at=now_ms() - 3600_000)
    approvals_mod.expire_stale(conn)
    assert "the run this card paused no longer exists" in conn.execute("SELECT decided_reason FROM approvals WHERE id = ?", (orphan,)).fetchone()[0]


def test_filing_a_card_tells_the_listeners_once_it_is_filed_and_not_when_it_was_already_waiting(conn):
    from core.security import cardwake

    told = []
    cardwake.subscribe(lambda: told.append(1))
    cardwake.subscribe(boom := lambda: 1 / 0)                       # a listener that fails costs the others nothing, and the filing nothing
    try:
        install, _endpoint = _filed_at(conn, now_ms())
        assert install and told == [1, 1]
        _filed_at(conn, now_ms())
        assert told == [1, 1], "the same two cards were already waiting"
    finally:
        cardwake.unsubscribe(boom)
        cardwake._listeners.clear()


def test_a_card_filed_while_the_door_sweep_sleeps_wakes_it_and_closes_at_its_deadline(conn, tmp_path, monkeypatch):
    """The sweep slept an hour with nothing to wait for; a card filed then, due in less, stayed open (and Plugins said "Waiting for your OK") until it woke."""
    import threading

    from fastapi.testclient import TestClient

    from core.api import create_app, door
    from core.security import approval_queue

    (tmp_path / "audit").mkdir()
    for key, value in {"OPENASSIST_DATA_DIR": tmp_path, "OPENASSIST_AUDIT_DIR": tmp_path / "audit", "OPENASSIST_API_TOKEN": "sweep-token"}.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.setattr(approval_queue, "card_ttl_ms", lambda: 200)
    monkeypatch.setattr(door, "APPROVAL_SWEEP_MIN_S", 0.05)
    asleep, real = threading.Event(), door.sweep_wait

    def noted(due, now):
        asleep.set() if due is None else None
        return real(due, now)

    monkeypatch.setattr(door, "sweep_wait", noted)
    db = conn.execute("PRAGMA database_list").fetchone()["file"]
    with TestClient(create_app(db)):
        assert asleep.wait(10), "the first sweep found no card and went to sleep for the hour"
        install, endpoint = _filed_at(conn, now_ms())
        for _ in range(100):
            if all(conn.execute("SELECT decided_at FROM approvals WHERE id = ?", (card,)).fetchone()[0] for card in (install, endpoint)):
                break
            threading.Event().wait(0.1)
    rows = conn.execute("SELECT decision, decided_by, decided_reason FROM approvals WHERE id IN (?, ?)", (install, endpoint)).fetchall()
    assert [tuple(row)[:2] for row in rows] == [("expired", "system")] * 2
    assert all("nobody answered this card in time" in row["decided_reason"] for row in rows)
