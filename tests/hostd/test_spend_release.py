"""A sent call keeps its estimate, and no clock says a stream is dead.

hostd reserves a call's estimate before it is sent, and the room settles it afterwards with the usage the SDK saw. The room is untrusted: if a billed call could
vanish from the ledger because the room never posted its settle, the room could spend the day's ceiling again and again. And the bytes a call delivers
are not a floor on its bill, because a model's thinking is billed as output and never streamed. So:

* a restart releases only the reservations whose call never reached a provider; a call that was sent in any form keeps the estimate it was reserved at;
* a stream that breaks, whose caller leaves or that is never settled keeps it too, and the room's real settle overwrites it whenever it comes;
* no age says a stream is dead: a reasoning stream that runs for an hour holds its reservation, and a clock that jumps forward releases nothing (the one age a restart reads is the forward record's retention);
* a second hostd on the same ledger stops before it touches a row;
* the ledger keeps thirteen months.
"""

from __future__ import annotations

import logging
import sqlite3
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from core.cost.metering import estimate_cost
from hostd import forwards
from hostd import restart
from hostd import spend as spend_mod
from hostd.routes import forward
from hostd.server import create_app
from tests.hostd.test_forward_record import BODY, CAPABILITY, anthropic, client, provider, reservations  # noqa: F401  (the fixtures and the call)

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

MODEL = "claude-sonnet-5-5"
DAY_MS = 86_400_000
#: What the reservations here are for: a call that may write 80,000 tokens, which under the $1 ceiling below leaves no room for another of the same.
HELD_OUT, SENT_IN = 80_000, 1_000


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "1.0")
    monkeypatch.setattr(spend_mod, "_last_prune", 0.0)
    conn = spend_mod.connect()
    yield conn
    conn.close()


def _now() -> int:
    return int(time.time() * 1000)


def _hold(conn, *, out: int = HELD_OUT, ts_ms: int | None = None):
    return spend_mod.reserve(conn, slug="anthropic", model=MODEL, tokens_in=SENT_IN, tokens_out=out,
                             estimated_cost_usd=estimate_cost(MODEL, SENT_IN, out), ts_ms=ts_ms, holder="h")[0]


def _small(conn) -> int:
    """A reservation that leaves room under the ceiling for others: the same call, estimated at $0.30."""
    return spend_mod.reserve(conn, slug="anthropic", model=MODEL, tokens_in=SENT_IN, tokens_out=HELD_OUT, holder="h", estimated_cost_usd=0.3)[0]


def _sent(reservation: int, *, status: int | None = 200, gate: int | None = None, unreached: bool = False) -> None:
    """The record of a forward for `reservation`: begun, then answered with `status`, or, with `unreached`, left with no HTTP answer; `status=None` is a
    forward killed before the provider's head."""
    row = forwards.begin(trace="t", span="", slug="anthropic", path="v1/messages", reservation=reservation)
    if unreached:
        forwards.unreached(row, gate=gate)
    elif status is not None:
        forwards.answered(row, gate=gate, status=status)


def _row(conn, row_id: int):
    return conn.execute("SELECT * FROM spend WHERE id = ?", (row_id,)).fetchone()


def _start() -> None:
    with TestClient(create_app(token="t")):
        pass


# ------------------------------------------------------------------------- a restart


def test_a_restart_releases_the_unsent_and_keeps_the_sent_at_its_estimate(ledger):
    unsent, sent = _small(ledger), _small(ledger)
    _sent(sent)
    before = dict(_row(ledger, sent))

    _start()

    assert _row(ledger, unsent) is None, "a call that never reached a provider still holds the ceiling"
    assert dict(_row(ledger, sent)) == before, "a call that was sent no longer holds what it was reserved at"
    assert _small(ledger) is not None and _small(ledger) is not None, "the $0.30 of the call that never went out is free again"
    assert _small(ledger) is None, "and the sent call's $0.30 is still held"


@pytest.mark.parametrize("form", ["answered", "killed-before-the-head", "no-answer-after-the-connect", "no-answer-unknown-gate"])
def test_a_call_sent_in_any_form_keeps_its_estimate_through_a_restart(ledger, form):
    """The provider may have produced, and billed, the whole output: a call whose answer never started is exactly that."""
    row_id = _hold(ledger)
    {"answered": lambda: _sent(row_id),
     "killed-before-the-head": lambda: _sent(row_id, status=None),
     "no-answer-after-the-connect": lambda: _sent(row_id, unreached=True, gate=200),
     "no-answer-unknown-gate": lambda: _sent(row_id, unreached=True)}[form]()
    before = dict(_row(ledger, row_id))

    _start()

    assert dict(_row(ledger, row_id)) == before
    assert _hold(ledger) is None, "the ceiling no longer counts a call that was sent"


@pytest.mark.parametrize("how", ["provider-refused", "proxy-refused-the-connect"])
def test_a_call_that_never_reached_a_provider_is_released_at_a_restart(ledger, how):
    refused = _hold(ledger)
    if how == "provider-refused":
        _sent(refused, status=429)
    else:
        _sent(refused, unreached=True, gate=403)
    _start()
    assert _row(ledger, refused) is None


def test_a_sent_call_whose_forward_row_aged_out_keeps_its_estimate_through_a_restart(ledger):
    """The forward record keeps 90 days and the ledger 13 months: past 90 days "no forward row" no longer means "never sent"."""
    old = _hold(ledger, ts_ms=_now() - (forwards.RETENTION_DAYS + 1) * DAY_MS)
    recent = _small(ledger)
    before = dict(_row(ledger, old))

    _start()

    assert dict(_row(ledger, old)) == before, "a restart deleted a billed call because its forward row had aged out"
    assert _row(ledger, recent) is None, "a young reservation with no forward row is still released"


@pytest.mark.parametrize("column", ["ts", "cost_usd"])
def test_a_row_the_ledger_cannot_read_does_not_stop_hostd_or_the_rest_of_the_sweep(ledger, column):
    """SQLite keeps text in a numeric column. An unreadable cost counts as nothing; an unreadable age keeps the estimate, since only a known-young row is released."""
    values = {"ts": _now(), "cost_usd": 0.1, column: "garbage"}
    ledger.execute("INSERT INTO spend (ts, slug, model, tokens_in, tokens_out, cached_in, cost_usd, estimated) VALUES (?, 'anthropic', 'm', 1, 1, 0, ?, 1)",
                   (values["ts"], values["cost_usd"]))
    ledger.commit()
    unreadable = ledger.execute("SELECT MAX(id) FROM spend").fetchone()[0]
    unsent = _small(ledger)

    _start()

    assert _row(ledger, unsent) is None, f"an unreadable {column} stopped the sweep before it released the rest"
    assert (_row(ledger, unreadable) is None) == (column == "cost_usd"), "an unreadable age must keep its estimate, an unreadable cost must not matter"


def test_the_real_settle_still_overwrites_a_row_a_restart_kept(ledger):
    row_id = _hold(ledger)
    _sent(row_id)
    _start()
    spend_mod.settle(ledger, row_id, model=MODEL, tokens_in=500, tokens_out=100, estimated=False)
    settled = _row(ledger, row_id)
    assert settled["estimated"] == 0 and (settled["tokens_in"], settled["tokens_out"]) == (500, 100)


def test_a_second_start_changes_nothing_and_reports_nothing(ledger, caplog):
    kept = _hold(ledger)
    _sent(kept)
    _start()
    first = dict(_row(ledger, kept))
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="hostd.restart"):
        _start()
    assert dict(_row(ledger, kept)) == first and caplog.text == ""


def test_a_start_says_what_it_released(ledger, caplog):
    _small(ledger)
    with caplog.at_level(logging.WARNING, logger="hostd.restart"):
        _start()
    assert "released 1 reservation(s)" in caplog.text and "$0.30" in caplog.text


def test_a_start_leaves_settled_spend_alone(ledger):
    row_id = _hold(ledger)
    spend_mod.settle(ledger, row_id, model=MODEL, tokens_in=1_000_000, tokens_out=0, estimated=False)
    before = dict(_row(ledger, row_id))
    _start()
    assert dict(_row(ledger, row_id)) == before


def test_a_start_that_cannot_reach_the_ledger_does_not_stop_hostd(monkeypatch, caplog):
    def locked(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(spend_mod, "connect", locked)
    with caplog.at_level(logging.ERROR, logger="hostd.restart"):
        restart.settle_leftovers()
    assert "database is locked" in caplog.text


# ------------------------------------------------------- no age releases a stream


@pytest.mark.parametrize("age_ms", [45 * 60_000, 3 * 3_600_000, 2 * DAY_MS, -3 * 3_600_000], ids=["45min", "3h", "2d", "clock-ahead"])
def test_a_long_stream_keeps_its_reservation_and_its_real_usage_lands(ledger, age_ms):
    """A reasoning model at 40 tokens a second takes 40 minutes to write 100,000. Nothing releases its row while it runs, and the settle that follows lands."""
    streaming = _hold(ledger, ts_ms=_now() - age_ms)
    _sent(streaming)

    _hold(ledger)                                       # every reserve is a chance for something to release it
    assert _row(ledger, streaming) is not None, "a reserve released a call that was still streaming"

    spend_mod.settle(ledger, streaming, model=MODEL, tokens_in=SENT_IN, tokens_out=60_000, estimated=False)
    assert _row(ledger, streaming)["estimated"] == 0


def test_a_room_that_never_settles_cannot_make_a_billed_call_disappear(ledger):
    """The attack: stream a call, never post the settle, wait. The row holds its whole estimate through any number of later calls and any number of restarts."""
    billed = _hold(ledger, ts_ms=_now() - 3 * 3_600_000)
    _sent(billed)
    before = dict(_row(ledger, billed))
    for _ in range(5):
        spend_mod.reserve(ledger, slug="anthropic", model=MODEL, tokens_in=1, tokens_out=1, estimated_cost_usd=0.001, holder="h")
    _start()
    _start()
    assert dict(_row(ledger, billed)) == before


# ------------------------------------------------------------ a stream that breaks


class _Breaks(httpx.AsyncByteStream):
    """A provider stream that sends `chunks` of 4000 bytes and then drops the connection."""

    def __init__(self, chunks: int, *, whole: bool = False):
        self.chunks, self.whole = chunks, whole

    async def __aiter__(self):
        for _ in range(self.chunks):
            yield b"x" * 4000
        if not self.whole:
            raise httpx.ReadError("the provider dropped the connection")

    async def aclose(self):
        return None


def test_a_stream_that_breaks_keeps_its_estimate_and_the_rooms_settle_lands(client, provider):
    """The bytes delivered are not what a provider bills: a model that thinks without streaming it is billed for it. So a cut stream is not priced by them."""
    provider.reply = lambda request: httpx.Response(200, stream=_Breaks(3))
    with pytest.raises(httpx.ReadError):                # the break reaches the test client: the stand-in's stream really broke
        anthropic(client, body={**BODY, "max_tokens": 5_000})

    (row,) = reservations()
    assert row["estimated"] == 1 and row["tokens_out"] == 5_000
    assert row["cost_usd"] == pytest.approx(estimate_cost(MODEL, row["tokens_in"], 5_000))

    settled = client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"},
                          json={"reservation": row["id"], "input_tokens": 10, "output_tokens": 20})
    assert settled.status_code == 200, settled.text
    (row,) = reservations()
    assert row["estimated"] == 0 and row["tokens_out"] == 20


def test_a_stream_that_ends_whole_keeps_its_estimate_until_the_rooms_settle_lands(client, provider):
    provider.reply = lambda request: httpx.Response(200, stream=_Breaks(3, whole=True))
    reservation = int(anthropic(client, body={**BODY, "max_tokens": 5_000}).headers[forward.RESERVATION_HEADER])

    (row,) = reservations()
    assert row["estimated"] == 1 and row["tokens_out"] == 5_000

    settled = client.post("/v1/spend/settle", headers={"Authorization": f"Bearer {CAPABILITY}"},
                          json={"reservation": reservation, "input_tokens": 10, "output_tokens": 20})
    assert settled.status_code == 200, settled.text
    (row,) = reservations()
    assert row["estimated"] == 0 and row["tokens_out"] == 20


# ------------------------------------------------------------------ a second hostd


def test_a_second_hostd_stops_before_it_touches_a_row(ledger):
    with TestClient(create_app(token="t")):
        live = _hold(ledger)                 # the first hostd's call, in flight
        with pytest.raises(restart.AlreadyRunning, match="another hostd"):
            with TestClient(create_app(token="t")):
                pass
        assert _row(ledger, live) is not None, "the second hostd settled the first one's live reservation before it stopped"
        assert _hold(ledger) is None, "and it freed its ceiling"

    _start()                                 # the first has stopped: its lock is gone, and the next start settles what it left
    assert _row(ledger, live) is None


# ---------------------------------------------------------------------------- retention


def _aged(conn, days: float) -> int:
    cur = conn.execute("INSERT INTO spend (ts, slug, model, tokens_in, tokens_out, cached_in, cost_usd, estimated) "
                       "VALUES (?, 'anthropic', 'm', 1, 1, 0, 0.1, 0)", (_now() - int(days * DAY_MS),))
    conn.commit()
    return cur.lastrowid


def _ids(conn) -> list[int]:
    return [row["id"] for row in conn.execute("SELECT id FROM spend ORDER BY id")]


def test_rows_past_thirteen_months_go_and_younger_ones_stay(ledger, caplog):
    old, young = _aged(ledger, spend_mod.RETENTION_DAYS + 1), _aged(ledger, spend_mod.RETENTION_DAYS - 1)
    with caplog.at_level(logging.INFO, logger="hostd.spend"):
        assert spend_mod.prune(ledger) == 1
    assert _ids(ledger) == [young] and old not in _ids(ledger)
    assert "removed 1 row(s) older than" in caplog.text, "what was removed is logged"


def test_a_reserve_prunes_and_does_so_once_a_day(ledger):
    old = _aged(ledger, spend_mod.RETENTION_DAYS + 1)
    assert _hold(ledger, out=1) is not None
    assert old not in _ids(ledger)
    again = _aged(ledger, spend_mod.RETENTION_DAYS + 1)
    assert _hold(ledger, out=1) is not None
    assert again in _ids(ledger), "the prune ran twice inside the day"


def test_a_prune_that_fails_never_refuses_the_call_and_is_not_tried_again_the_day(ledger, monkeypatch, caplog):
    tries: list = []

    def locked(_conn, **_k):
        tries.append(1)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(spend_mod, "prune", locked)
    with caplog.at_level(logging.ERROR, logger="hostd.spend"):
        assert _hold(ledger, out=1) is not None and _hold(ledger, out=1) is not None
    assert len(tries) == 1 and "pruning failed" in caplog.text
