"""The badge numbers: `counts()`.

`counts()` is polled twice a second by the live watcher for the lifetime of an open tab, so
it stays one round trip, one small file (the owner's tasks) and whatever a contributed surface registered, which cannot be a scalar subquery.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable

from core.views.reads import contributed
from core.views.reads.schedule import own_task_count
from core.types import now_ms

from .model import FAILED_WINDOW_MS
from core.security import approvals as approvals_mod
from core.security import parks as parks_mod
from core.security import rails

__all__ = ["counts", "done_window_ms"]

logger = logging.getLogger(__name__)
#: The kind of failure each term of the frame is in now, so a read that keeps failing is said once and not twice a second (`contributed._safely` stays silent for the same reason).
_failing: dict[str, str] = {}

#: The policy key for how far back a finished job counts as news on the badge.
NEWS_WINDOW_KEY = "news_done_window_secs"


def done_window_ms() -> int:
    """How far back "done" reaches when counting news: `agent.news_done_window_secs` of
    the policy file, in ms. Required: a file without it, or with anything but a positive
    integer, raises `PolicyKeyError` naming the key. `.operations._done` lists finished
    work over its own copy of the same window; a test holds the two equal."""
    value = rails.agent_optional_positive_int(NEWS_WINDOW_KEY)
    if value is None:
        raise rails.PolicyKeyError(
            f"agent.{NEWS_WINDOW_KEY} is required in {rails.policy_path()} and the file "
            "does not carry it")
    return value * 1000


def _term(name: str, read: Callable[[], int]) -> int | None:
    """`read()`, or None when it raises: the frame goes without this term. The kind of failure is logged once while it lasts, and never its message, which can hold a path."""
    try:
        value = read()
    except Exception as exc:                                               # noqa: BLE001
        kind = type(exc).__name__
        if _failing.get(name) != kind:
            _failing[name] = kind
            logger.warning("the %s count could not be read (%s), so the frame goes without it", name, kind)
        return None
    _failing.pop(name, None)
    return value


def counts(conn: sqlite3.Connection) -> dict:
    """The badge numbers, in one round trip.

    One statement with scalar subqueries rather than five statements, because the live
    watcher asks for this twice a second for the lifetime of an open tab. Each subquery
    hits an index (`idx_runs_running`, `idx_operations_open`, `idx_job_runs_status`) so
    the cost is bounded by what is *open*, not by history.
    """
    from core.proposals.proposals import APPLIABLE_KINDS

    appliable = tuple(sorted(APPLIABLE_KINDS))
    row = conn.execute(
        """
        SELECT
          -- THE APPROVALS PAGE'S OWN PREDICATE (`approval_queue.pending_approvals`), built from the same two clauses: a card an open park is for
          -- is never moot, because the run it belongs to has finished, which is what parking a call means; a held call the run has not paused on
          -- yet (`_IN_FLIGHT`) is no card, so the badge does not blink 1 then 0 while the critic is out.
          (SELECT COUNT(*) FROM approvals a
             LEFT JOIN runs r ON r.trace_id = a.trace_id
            WHERE a.decided_at IS NULL
              AND ((NOT (%(moot)s) AND NOT (%(in_flight)s))
                   OR a.id IN (%(parked)s))) AS approvals,
          (SELECT COUNT(*) FROM proposals WHERE status = 'pending')        AS proposals,
          -- Kind-filtered from `APPLIABLE_KINDS`, not from a list typed out here. The list
          -- WAS typed out here, next to a comment saying it must stay in step with
          -- `.queue._proposals` — and then "release" was retired from the real set and this
          -- copy kept counting it. The badge read 2, the panel underneath showed 1, and the
          -- missing one was unreachable by design. A comment cannot hold an invariant that
          -- a placeholder can.
          (SELECT COUNT(*) FROM proposals
            WHERE status = 'accepted' AND applied_ms IS NULL
              AND kind IN (%(appliable)s))                                 AS unapplied,
          (SELECT COUNT(*) FROM runs WHERE status = 'running')             AS running,
          (SELECT COUNT(*) FROM operations WHERE ended_ms IS NULL)         AS operations,
          (SELECT COUNT(*) FROM operations
            WHERE status = 'failed' AND acked_ms IS NULL
              AND ended_ms > ?)                                            AS failed,
          (SELECT COUNT(*) FROM job_runs WHERE status IN ('queued','running')) AS jobs,
          -- TWO COUNTS THAT ARE NOT QUESTIONS, and they are here because a tab bar needs
          -- a size where a rail needs an alarm. The design draws a number on every tab of
          -- the Activity room; `approvals` was the only key that existed, so three of its
          -- six tabs could draw nothing. Neither of these may ever reach `needs_you`
          -- below: a number that ticks up whenever the machine is busy trains you to
          -- ignore the number that means "you are the blocker".
          (SELECT COUNT(*) FROM runs)                                      AS runs,
          (SELECT COUNT(*) FROM grants
            WHERE revoked_ms IS NULL
              AND (expires_ms IS NULL OR expires_ms > ?))                  AS permissions
        """ % {"moot": approvals_mod._MOOT, "in_flight": approvals_mod._IN_FLIGHT, "appliable": ",".join("?" * len(appliable)), "parked": ",".join(str(i) for i in sorted(parks_mod.pending_ids(conn))) or "NULL"},
        (*appliable, now_ms() - FAILED_WINDOW_MS, now_ms()),
    ).fetchone()
    out = {k: int(row[k] or 0) for k in
           ("approvals", "proposals", "unapplied", "running", "operations", "failed",
            "jobs", "runs", "permissions")}
    # A RUN LEFT PAUSED BY A DENY THAT COULD NOT CARRY IT ON is waiting on the owner's second Deny, and it is no pending row, so the SQL above cannot see it: it joins the
    # count here and is listed on the Approvals page (`GET /approvals?state=paused`). A read that fails loses this term and not the frame.
    if (paused := _term("paused approvals", lambda: len(approvals_mod.paused_after_deny_ids(conn)))) is not None:
        out["approvals"] += paused
    # THE OWNER'S OWN TASKS, never the shipped jobs: the rail draws Tasks once there is one (`frontend/src/kernel/shell/doors.ts`). No badge, and in no sum below. They are a
    # file and not a table; one that cannot be read leaves the key out, which the rail takes as "not known" and not as none.
    if (tasks := _term("tasks", own_task_count)) is not None:
        out["tasks"] = tasks
    # What the rail badge shows: everything that is blocked on a human. Work in flight is
    # not a badge — a number that ticks up whenever the machine is busy trains you to
    # ignore the number that means "you are the blocker".
    #
    # `failed` IS NOT COUNTED, BY DESIGN, and the argument is sharper
    # than the one it replaces. A notification is an unanswered QUESTION addressed to you;
    # if the only thing you can do to a row is Dismiss, it is not a question, it is an
    # acknowledgement — and this badge then means two different things at once, which is
    # how a bell with a large count came to sit above a machine with two real asks on it. The failures
    # did not go anywhere: they are news, they are still listed, they are still dismissed
    # from the same panel by the same button. They stopped being counted as a debt.
    #
    # The old comment argued "acknowledging it is an act only a human can perform", which
    # is true and beside the point. So is closing a dialog.
    out["needs_you"] = (out["approvals"] + out["proposals"] + out["unapplied"])
    out["busy"] = out["running"] + out["operations"] + out["jobs"]
    out["news"] = _unseen_news(conn)
    # AND WHATEVER A CONTRIBUTED SURFACE REGISTERED. A manifest may declare `badge: "x"`,
    # and until this line the only possible outcome was a dark dot and no error anywhere —
    # the worst shape a defect takes, because the feature looks built. Merged last and
    # never into the SQL above, so a contributed reader that throws loses its own key and
    # leaves the queue the owner is actually blocked on standing. A key that shadows one of
    # ours is refused at registration; see `core/views/reads/contributed.py`.
    out.update(contributed.extra_counts(conn))
    return out


def _unseen_news(conn: sqlite3.Connection) -> int:
    """Finished work and decided approvals the owner has not looked at yet.

    **THE BELL COULD CONFIRM NEWS AND NOT ANNOUNCE IT.** `unseenNews` was computed entirely
    inside the notifications panel, and the panel is lazily mounted — it does not exist
    until the first click. So a finished job present at page load did not move the badge
    until the owner had already opened the panel that would have shown it, which is a badge
    that tells you about things you have seen.

    Computed HERE, on the counts frame every tab already receives at connect, so the number
    is right before anything is opened. The panel still computes its own once it is mounted
    and its own is the one that wins — it knows about rows this query does not, and a badge
    that disagreed with the list under it would be worse than a badge that was late.

    Counted against the SAME watermark the panel clears (`bell.seen_ms` in `ui_prefs`), so
    the two answers differ in freshness rather than in meaning.
    """
    # `ui_prefs` holds JSON per key; the bell writes a bare number under `bell.seen_ms`
    # through `PUT /ui/layout`. Read defensively: a watermark that will not parse is a
    # watermark of zero, which counts everything as news — noisy, and the safe direction,
    # because the other one silently reports nothing to look at.
    seen = 0
    try:
        row = conn.execute("SELECT json FROM ui_prefs WHERE key = ?",
                           ("bell.seen_ms",)).fetchone()
        if row is not None:
            seen = int(float(json.loads(row["json"])))
    except (TypeError, ValueError, sqlite3.Error):
        seen = 0

    # THE NEWEST FINISHED OPERATION OF EACH KIND, IN ONE GROUPED SCAN. A correlated `MAX` per finished row is slow on a large operations table, on every poll of the
    # live feed (twice a second while anything runs), which leaves the feed stale under load and tells a tab "the server's live feed is failing".
    # The same count `.operations._done` draws, one per kind: a kind whose newest is past the mark is a kind with any row past it, so the mark bounds the scan.
    row = conn.execute(
        """
        SELECT
          (SELECT COUNT(DISTINCT kind) FROM operations WHERE status = 'ok' AND ended_ms > ?) AS done,
          (SELECT COUNT(*) FROM approvals WHERE decided_at IS NOT NULL
             AND decided_at > ?)                                                AS decided
        """,
        (max(seen, now_ms() - done_window_ms()), seen),
    ).fetchone()
    return int(row["done"] or 0) + int(row["decided"] or 0)


done_window_ms()   # a missing or bad agent.news_done_window_secs refuses the start here, naming the key
