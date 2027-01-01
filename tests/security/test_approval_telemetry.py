"""Sec-2: the fatigue telemetry (backlog/security.md:58-63): per-class approve rate, tap latency,
streak and trend. It names no verdict on the owner's habit: there is no "trending toward auto-
approve" flag, on the telemetry or on the queue's cards (docs/specs/3-gateway.md, "Ask
levers").
"""

from __future__ import annotations

import sqlite3

# Imported from its own module, not through `core.security.approvals`'s compatibility re-export: this
# file is the module's test, and the orphan-module measure counts what tests import.
from core.security.approval_telemetry import telemetry_classes
from core.types import now_ms


def _telemetry(conn) -> dict:
    """What the route used to answer, off the function it wrapped."""
    classes = telemetry_classes(conn)
    return {"items": classes, "total": len(classes)}
RULE = "irreversible-needs-approval"
TOOL = "Bash"
NS = "work"


def _seed_class(conn: sqlite3.Connection, *, rule=RULE, tool=TOOL, ns=NS,
                decisions: list[str], tap_ms: list[int], via: list[str] | None = None,
                label: str = "x") -> None:
    """One class's decided history, in order. `decisions[i]` paired with `tap_ms[i]` (`decided_at - requested_at`); `via[i]` defaults to 'single'."""
    assert len(decisions) == len(tap_ms)
    via = via or ["single"] * len(decisions)
    base = now_ms() - 100_000_000
    # The stride (1,000,000 ms) dwarfs any tap, so `decided_at` stays monotonic in `i`.
    for i, (decision, tap, how) in enumerate(zip(decisions, tap_ms, via)):
        trace = f"trace-tel-{label}-{i}"
        requested = base + i * 1_000_000
        decided = requested + tap
        conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, "
            "requested_at, decided_at, decision, decided_by, decided_via) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (trace, f"span-tel-{label}-{i}", ns, tool, rule, "irreversible",
             requested, decided, decision, "token:seed@test", how))
    conn.commit()


def test_a_class_with_a_run_of_faster_taps_reports_its_streak_and_trend_and_no_verdict(wired):
    """Ten approvals, the first five slow and the last five fast: the numbers say so, and nothing on the row calls it a trigger."""
    client, conn = wired
    # First 5 taps slow (~60s), last 5 fast (~5s) — well under half, and all ten approved.
    _seed_class(conn, decisions=["approved"] * 10,
               tap_ms=[60_000, 62_000, 58_000, 61_000, 59_000,
                       4_000, 5_000, 3_000, 6_000, 5_000],
               label="trend")

    body = _telemetry(conn)
    assert set(body) == {"items", "total"}
    classes = {(c["class"]["rule"], c["class"]["tool"], c["class"]["ns"]): c
              for c in body["items"]}
    key = (RULE, TOOL, NS)
    assert key in classes
    row = classes[key]
    assert row["n"] == 10
    assert row["approve_rate"] == 1.0
    assert row["streak"] == 10
    assert row["trend"] == "falling"
    assert "firing" not in row, "no class is ever called 'trending toward auto-approve'"
    # The median over ALL TEN taps (not just the fast-window five): sorted, the two
    # middle values are 6,000 and 58,000 — the boundary between the slow and fast half.
    assert row["median_tap_ms"] == 32_000.0

    # And the same fact, computed the same way, straight from the library function.
    lib_row = next(c for c in telemetry_classes(conn)
                   if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"]) == key)
    assert lib_row["trend"] == "falling" and lib_row["streak"] == 10


def test_a_mixed_class_has_no_streak_through_its_denial(wired):
    """A denial at the tail ends the streak whatever the taps did."""
    client, conn = wired
    decisions = ["approved"] * 9 + ["denied"]
    taps = [60_000] * 5 + [4_000] * 5
    _seed_class(conn, decisions=decisions, tap_ms=taps, label="mixed")

    body = _telemetry(conn)
    row = next(c for c in body["items"]
              if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"])
              == (RULE, TOOL, NS))
    assert row["streak"] == 0
    assert row["approve_rate"] == 0.9


def test_a_short_class_has_a_streak_and_no_trend(wired):
    """Fewer than 10 tap-eligible decisions: a streak, and not enough taps to compare a first window against a last."""
    client, conn = wired
    _seed_class(conn, decisions=["approved"] * 5, tap_ms=[1_000] * 5, label="short")

    body = _telemetry(conn)
    row = next(c for c in body["items"]
              if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"])
              == (RULE, TOOL, NS))
    assert row["n"] == 5
    assert row["streak"] == 5
    assert row["trend"] is None, "not enough tap-eligible history to call a trend either"


def test_bulk_rows_count_in_rate_but_not_in_the_tap_median(wired):
    """Ten rows sharing one bulk decide's clock tick must not fake a collapsing tap time."""
    client, conn = wired
    decisions = ["approved"] * 10
    taps = [60_000] * 5 + [10] * 5
    via = ["single"] * 5 + ["bulk"] * 5
    _seed_class(conn, decisions=decisions, tap_ms=taps, via=via, label="bulk")

    body = _telemetry(conn)
    row = next(c for c in body["items"]
              if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"])
              == (RULE, TOOL, NS))
    assert row["n"] == 10, "approve rate counts every decided row, bulk included"
    assert row["approve_rate"] == 1.0
    assert row["trend"] is None, "only 5 tap-eligible (single) rows exist"
    assert row["median_tap_ms"] == 60_000, "the median must be computed over the 5 SINGLE taps only"


def test_no_queue_card_and_no_card_view_carries_a_trigger(wired):
    """A class that was approved ten times at a collapsing tap time used to mark its pending cards `firing: true`."""
    client, conn = wired
    _seed_class(conn, decisions=["approved"] * 10,
               tap_ms=[60_000] * 5 + [4_000] * 5, label="annotate")

    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-pending-fire", "a task", NS, "cheap", "claude_code", now_ms(),
         "needs_approval"))
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-pending-fire", "span-pending-fire", NS, TOOL, RULE, "irreversible",
         now_ms()))
    conn.commit()

    resp = client.get("/api/v1/approvals")
    assert resp.status_code == 200
    pending = next(r for r in resp.json() if r["trace_id"] == "trace-pending-fire")
    assert "firing" not in pending
    from core.security.approval_card import card_view
    from core.views.surfaces.activity.queue import _approvals

    assert "firing" not in (card_view(conn, pending["id"]) or {})
    assert all("firing" not in item.to_dict() for item in _approvals(conn))
    from core.security import approvals

    assert not hasattr(approvals, "firing_classes")


# ------------------------------------------------ fix-pass item 2: trigger integrity ----

def test_class_key_merges_the_prefixed_and_bare_spellings_of_one_rule(wired):
    client, conn = wired
    _seed_class(conn, rule="p5:irreversible-needs-approval",
               decisions=["approved"] * 6, tap_ms=[60_000] * 3 + [2_000] * 3, label="pre")
    _seed_class(conn, rule="irreversible-needs-approval",
               decisions=["approved"] * 6, tap_ms=[60_000] * 3 + [2_000] * 3, label="post")

    body = _telemetry(conn)
    rows = [c for c in body["items"] if c["class"]["ns"] == NS]
    assert len(rows) == 1, f"the two spellings must merge into ONE class, got {rows}"
    merged = rows[0]
    assert merged["n"] == 12
    assert merged["streak"] == 12

    # And the raw rule id never leaks back out as the class key — the merged class reads
    # by the resolved name, since a queue card only ever carries one spelling of it live.
    assert merged["class"]["rule"] == "irreversible-needs-approval"


def test_model_delete_class_key_is_not_collapsed_by_rule_name(wired):
    """`MODEL:delete` is a core-minted synthetic id, not the gateway's `prefix:name` shorthand."""
    from core.security.approval_telemetry import _class_key

    row = {"rule": "MODEL:delete", "tool": "ollama", "ns": "maintenance"}
    assert _class_key(row) == ("MODEL:delete", "ollama", "maintenance")


def test_streak_and_last_ten_gate_read_the_tap_eligible_subset_only(wired):
    client, conn = wired
    decisions = ["approved"] * 9 + ["denied"] + ["approved"] * 10
    taps = [60_000] * 5 + [2_000] * 5 + [1] * 10
    via = ["single"] * 10 + ["bulk"] * 10
    _seed_class(conn, decisions=decisions, tap_ms=taps, via=via, label="realend")

    body = _telemetry(conn)
    row = next(c for c in body["items"]
              if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"])
              == (RULE, TOOL, NS))
    assert row["n"] == 20, "approve rate still counts every row, bulk included"
    assert row["streak"] == 0, "the streak must read the real (non-bulk) history only"
    # The median stays anchored to the ten real taps, unaffected by the bulk rows.
    real_taps = sorted(taps[:10])
    expected_median = (real_taps[4] + real_taps[5]) / 2.0
    assert row["median_tap_ms"] == expected_median


def test_a_class_that_was_always_instant_has_a_zero_median_and_no_trend(wired):
    """A trend is a ratio of the last window's median to the first's, undefined at zero."""
    client, conn = wired
    _seed_class(conn, decisions=["approved"] * 10, tap_ms=[0] * 10, label="allzero")

    body = _telemetry(conn)
    row = next(c for c in body["items"]
              if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"])
              == (RULE, TOOL, NS))
    assert row["median_tap_ms"] == 0.0
    assert row["trend"] is None

    # A class that RISES away from zero (median_last > 0 while median_first == 0) has no direction to call either.
    conn.execute("DELETE FROM approvals")
    conn.commit()
    _seed_class(conn, decisions=["approved"] * 10,
               tap_ms=[0, 0, 0, 0, 0, 500, 600, 700, 800, 900], label="rising")
    body2 = _telemetry(conn)
    row2 = next(c for c in body2["items"]
               if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"])
               == (RULE, TOOL, NS))
    assert row2["trend"] is None


def test_an_unrecognised_decided_via_is_not_tap_eligible(wired):
    """The allowlist, pinned by the one case that actually reaches it."""
    client, conn = wired
    # One real tap at 60s, and one machine-written row with a `decided_via` no current
    # producer emits and a near-zero gap — the shape that fakes a collapsing tap time.
    _seed_class(conn, decisions=["approved", "approved"], tap_ms=[60_000, 1],
                via=["single", "auto"], label="unknownvia")

    body = _telemetry(conn)
    row = next(c for c in body["items"]
               if (c["class"]["rule"], c["class"]["tool"], c["class"]["ns"])
               == (RULE, TOOL, NS))

    assert row["n"] == 2, "both rows are decided, so both still count toward the rate"
    assert row["median_tap_ms"] == 60_000, "an unknown `decided_via` must not be counted as a tap"
    assert row["streak"] == 1, (
        "the streak reads the same tap-eligible subset — one real approval, not two")
