"""Folding the append-only gateway log into SQLite, plus the cloud-ask filing verbs.

The Go gateway appends JSONL (append-only, crash-safe); `core` owns the single SQLite write. The
join needs no correlation table: the runner uses the CLI's `tool_use_id` as the tool span's
`span_id` and the PreToolUse hook sends the same value, so `events.span_id = audit.span_id`.

It sets `events.allowed` on tool spans that got a decision (NULL means nobody authorised it), marks
denied and pending spans in `status`, and queues `need_approval` decisions into `approvals`.
`ingest` also folds the memory write trail (`memwrite-*.jsonl`, via
`core.memory.adapters.writes.ingest_memory_writes`) so every caller reconciles both logs.
Incremental via `audit_cursor`: cheap and idempotent.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
from pathlib import Path

from core import datadir
from core import outcome as outcome_mod
from core.workload.canonical import canonical
from core.security import cardwake
from core.security import ledger_anchor
from core.security import vault_anchor
from core.security import supersede as supersede_mod
from core.security import previews
from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["audit_dir", "memwrite_dir", "vault_audit_dir", "ingest", "verify_chain",
           "CHAIN_GENESIS"]

_log = logging.getLogger(__name__)


def audit_dir() -> Path:
    """The gateway's ledger: `gateway-*.jsonl`, `holds`, `spent-approvals`, `executions` and `held/`.

    Every approval binding rests on these files. The cell must not mount it: a room that could
    write here could refund a spent tap, forge a card or rewrite history, all reading as the owner's yes.
    """
    return datadir.derived("OPENASSIST_AUDIT_DIR", "audit")


def memwrite_dir() -> Path:
    """A note's own write trail: `memwrite-*.jsonl`, `memwrite/` and `locks/`.

    Separate from the gateway's ledger because the cell writes notes (needs read-write) and must
    never hold the ledger. Defaults to `audit_dir()` so a host's files never move: relocating a
    live ledger or write trail is data loss.
    """
    named = os.environ.get("OPENASSIST_MEMWRITE_DIR")
    if named:
        return Path(named)
    return audit_dir()


def vault_audit_dir() -> Path:
    """Where `vault.jsonl`, the credential custody trail written by `core/security/vault.py`, lives.

    Its own variable: giving it the gateway's directory would make the credentials container mount
    the approval ledger read-write. Defaults to `audit_dir()`, so nothing moves on a host.
    """
    named = os.environ.get("OPENASSIST_VAULT_AUDIT_DIR")
    if named:
        return Path(named)
    return audit_dir()


#: The `prev` of the first line the gateway's chain ever wrote: Go's `audit.ChainGenesis`, pinned
#: equal by the verifier walking real gateway output in the suite.
CHAIN_GENESIS = "genesis"


#: SHA-256 hex of one audit line's raw bytes, newline excluded (Go's `lineHash`): never re-serialised JSON, since a
#: parser round-trip is a second opinion about key order.
_line_hash = sha256_hex


def audit_lines(text: str) -> list[str]:
    """One gateway audit file's lines: only `\\n` ends a line.

    Never `str.splitlines()`, which also cuts at U+0085 and U+2028/9 that the Go writer emits raw,
    splitting a row into two halves and breaking the chain. The cursor counts lines read."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def _check_link(record: dict, prev_hash: str) -> bool:
    """One link, checked. A line with no `prev` predates the chain and verifies
    nothing; a line carrying one must name its parent exactly."""
    prev = record.get("prev")
    return prev is None or prev == prev_hash


#: One fold at a time in a process: the cursor counts lines read, so two racing folds consume
#: each other's lines. Reentrant, so a caller (the courier door's 429) can try it first and call
#: `ingest` inside its own acquisition. `ingest` must not grow a filter parameter
#: (`tests/security/test_audit_ingest.py`): a line-counting cursor cannot honour one.
INGEST_LOCK = threading.RLock()


def ingest(conn: sqlite3.Connection) -> dict:
    """Read new audit lines and reconcile them onto the event log.

    Every new line is applied, never a filtered subset: the cursor counts lines read, so a skipped
    line would be lost forever (`tests/security/test_audit_ingest.py`).
    """
    with INGEST_LOCK:
        directory = audit_dir()
        summary = {"files": 0, "lines": 0, "allowed": 0, "denied": 0, "approvals": 0,
                   "executed": 0, "unmatched": 0, "chain_breaks": 0}
        if not directory.is_dir():
            summary["withdrawn"] = _withdraw_what_the_runs_moved_past(conn, summary)
            return summary

        anchors, anchor_was_recovered = ledger_anchor.load_or_recover(directory)
        if anchor_was_recovered:
            ledger_anchor.mark_replaced_in_cursor(conn)  # durable now (553.2)
        prev_hash = CHAIN_GENESIS
        for path in sorted(directory.glob("gateway-*.jsonl")):
            summary["files"] += 1
            row = conn.execute(
                "SELECT lines_read, head_hash, broken_at, broken_kind FROM audit_cursor "
                "WHERE file = ?", (str(path),)).fetchone() or (0, None, None, None)
            already, anchored, cursor_break_at, cursor_break_kind = row
            try:
                lines = audit_lines(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            already, anchored, doubt = ledger_anchor.start_from(
                anchors.get(str(path)), int(already), anchored, lines)
            seen, (break_at, break_kind) = 0, doubt
            summary["chain_breaks"] += bool(break_kind)
            for index, line in enumerate(lines):
                seen = index + 1
                if not line.strip():
                    continue
                # THE CHAIN, walked on every line including the already-ingested prefix:
                # hashing costs less than parsing, and `prev` is checked where present.
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    prev_hash = _line_hash(line)
                    continue  # a torn final line on a crash is not a reason to stop
                if not _check_link(record, prev_hash):
                    summary["chain_breaks"] += 1
                    break_at, break_kind = break_at or seen, break_kind or "prev-mismatch"
                prev_hash = _line_hash(line)
                if index >= already:
                    _apply(conn, record, summary)
                # The anchor check, at the line the last ingest stamped: a forward rewrite
                # is internally consistent and still disagrees HERE.
                if seen == already and anchored and prev_hash != anchored:
                    summary["chain_breaks"] += 1
                    break_at, break_kind = break_at or seen, break_kind or "anchor-disagreement"

            summary["lines"] += max(seen - already, 0)
            _advance(conn, path, seen, head_hash=prev_hash if seen else None,
                    broken_at=break_at, broken_kind=break_kind)
            if seen:  # never reachable by the agent
                ledger_anchor.stamp(anchors, path, seen, prev_hash, break_at=break_at,
                                    break_kind=break_kind, cursor_break_at=cursor_break_at,
                                    cursor_break_kind=cursor_break_kind)
        vault_anchor.fold(anchors)  # the vault trail's head, beside the ledger's (hostd silent: untouched)
        ledger_anchor.write_anchors(directory, anchors)
        # Folded here so every caller that reconciles the gateway's audit reconciles brain writes too.
        from core.memory.factory import service as memory_service  # lazy: safe_write imports us
        summary["memory_writes"] = memory_service(conn).ingest_memory_writes()
        summary["held_swept"] = previews.sweep_held()
        conn.commit()
        summary["withdrawn"] = _withdraw_what_the_runs_moved_past(conn, summary)
        summary["parks_filed"] = _the_parks_have_their_cards(conn)
        if summary.get("new_approvals") or summary["parks_filed"]:
            cardwake.filed()
        return summary


def _the_parks_have_their_cards(conn: sqlite3.Connection) -> list[int]:
    """Every open park has a pending card (`parks.sync`), asked on every fold. NEVER RAISES, for the reason the withdraw above does not: the fold
    is the guard, and a card that cannot be filed this pass is filed on the next."""
    from core.security import parks as parks_mod            # lazy: parks reaches `decision_mac`, which imports this module

    try:
        return parks_mod.sync(conn)
    except Exception as exc:                                              # noqa: BLE001
        _log.warning("parked cards skipped: %s: %s", type(exc).__name__, exc)
        return []


def _withdraw_what_the_runs_moved_past(conn: sqlite3.Connection, summary: dict) -> list[int]:
    """One live card per pause (`core/security/supersede.py`), asked on every fold.

    Every trace holding more than one undecided card is asked, not only this fold's: the courier
    may fold a leg's cards before its run parks. Never raises: the ledger lines are already
    committed, and an escaped error would fail a turn whose card is filed; the next fold asks again.
    """
    try:
        new = summary.get("new_approvals") or []
        traces = {r[0] for r in conn.execute(
            "SELECT trace_id FROM approvals WHERE decided_at IS NULL AND trace_id IS NOT NULL "
            "GROUP BY trace_id HAVING COUNT(*) > 1")}
        if new:
            marks = ",".join("?" * len(new))
            traces.update(r[0] for r in conn.execute(
                f"SELECT DISTINCT trace_id FROM approvals WHERE id IN ({marks}) "
                f"AND trace_id IS NOT NULL", new))
    except sqlite3.Error as exc:
        _log.warning("withdraw skipped: the undecided cards could not be listed: %s", exc)
        return []
    closed: list[int] = []
    for trace in sorted(traces):
        try:
            closed.extend(supersede_mod.withdraw_superseded(conn, trace))
        except Exception as exc:                                          # noqa: BLE001
            _log.warning("withdraw skipped for trace %s: %s: %s",
                         trace, type(exc).__name__, exc)
    return closed


def _advance(conn: sqlite3.Connection, path: Path, seen: int, *,
             head_hash: str | None = None,
             broken_at: int | None = None, broken_kind: str | None = None) -> None:
    """Remember how far into this file we have read, keyed on the full path so two logs share the table.
    Shared with `core.memory.adapters.writes.ingest_memory_writes` (one seam for `audit_cursor`).
    `broken_at`/`broken_kind` are the SQLite twin of `ledger_anchor`'s `broken` note; COALESCE so a
    clean fold cannot clear one."""
    conn.execute(
        "INSERT INTO audit_cursor (file, lines_read, updated_at, head_hash, "
        "broken_at, broken_kind) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(file) DO UPDATE SET lines_read = excluded.lines_read, "
        "updated_at = excluded.updated_at, "
        # COALESCE so the memwrite sidecar's advance (which passes no hash) cannot
        # blank an anchor the gateway-log walk just stamped.
        "head_hash = COALESCE(excluded.head_hash, audit_cursor.head_hash), "
        "broken_at = COALESCE(audit_cursor.broken_at, excluded.broken_at), "
        "broken_kind = COALESCE(audit_cursor.broken_kind, excluded.broken_kind)",
        (str(path), seen, now_ms(), head_hash, broken_at, broken_kind),
    )


def verify_chain(conn: sqlite3.Connection) -> list[str]:
    """Walk the whole decision log and name every break. Empty means intact.

    Six checks: every `prev` names its parent's hash, across file boundaries; the first
    chained line descends from genesis; the recomputed head matches `ledger_anchor`'s FILE
    entry over the SQLite row when both exist, the agent having no mount on the former; the
    two disagreeing is itself a break; a file an earlier fold marked `broken` names that on
    every call, walk or no walk; and a present-but-unreadable anchor is its own finding
    rather than a silent fall back to the agent-writable cursor."""
    directory = audit_dir()
    findings: list[str] = []
    if not directory.is_dir():
        return findings

    cursor_anchors, cursor_broken = ledger_anchor.read_cursor(conn)  # 553: EITHER COPY
    try:
        file_anchors = ledger_anchor.read_anchors(directory)
    except ledger_anchor.AnchorUnreadable as exc:
        findings.append(f"{ledger_anchor.ANCHOR_BASENAME}: present but unreadable ({exc}) — "
                        f"verification fell back to the SQLite cursor, which the agent can reach")
        file_anchors = {}
    findings += ledger_anchor.disagreements(file_anchors, cursor_anchors, cursor_broken)
    findings += ledger_anchor.carried_findings(file_anchors, cursor_broken)
    prev_hash = CHAIN_GENESIS
    for path in sorted(directory.glob("gateway-*.jsonl")):
        try:
            lines = audit_lines(path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            findings.append(f"{path.name}: unreadable ({exc})")
            continue
        anchor_at, anchor_hash = ledger_anchor.anchor_for(file_anchors, cursor_anchors, str(path))
        seen = 0
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            seen = index + 1
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                prev_hash = _line_hash(line)
                continue
            if not _check_link(record, prev_hash):
                findings.append(
                    f"{path.name}:{seen}: prev does not name the previous line — the "
                    f"chain is broken here")
            prev_hash = _line_hash(line)
            if seen == anchor_at and anchor_hash and prev_hash != anchor_hash:
                findings.append(
                    f"{path.name}:{seen}: the recomputed head disagrees with the "
                    f"anchored one — the file was rewritten after it was ingested")
    return findings


def _restate_outcomes(conn: sqlite3.Connection, span_id: str, trace: str | None) -> None:
    """A decision moved `allowed` and `status` on the span's rows; their `outcome` follows (`core.outcome.of`), so no reader sees the two disagree. The failure reason the loop filed
    on the row's `tool_outputs` is read with them: it is what says a call never ran, and a fold that left it out would turn that call into a failed one."""
    where = "WHERE span_id = ? AND kind = 'tool_call'" + (" AND trace_id = ?" if trace else "")
    rows = conn.execute(f"SELECT id, allowed, status, outcome, {outcome_mod.REASON_SQL} AS reason FROM events {where}", (span_id, *((trace,) if trace else ()))).fetchall()
    for row_id, allowed, status, outcome, reason in rows:
        if (now := outcome_mod.of(allowed, status, reason)) != outcome:
            conn.execute("UPDATE events SET outcome = ? WHERE id = ?", (now.value, row_id))


def _apply(conn: sqlite3.Connection, record: dict, summary: dict) -> None:
    decision = record.get("decision")
    span_id = record.get("span_id") or record.get("tool_use_id")
    trace = record.get("trace_id")
    if not span_id:
        summary["unmatched"] += 1
        return

    # An outcome is not a verdict: the gateway writes a second row when it runs an allowed call.
    # Folded as a decision it would hit the deny fallback and set `allowed` to 0 on the call it reports.
    if decision == "executed":
        summary["executed"] += 1
        return
    # THE OTHER OUTCOME, and the same argument: `not_run` reports that an allowed call was
    # not performed (a fetch whose dial the broker refused). It is not a refusal of the call.
    if decision == "not_run":
        return

    allowed = 1 if decision == "allow" else 0
    status = {"allow": "ok", "deny": "denied", "need_approval": "needs_approval"}.get(decision, "ok")
    # A PAUSE THE SENTINEL PARKED stays what the agent recorded it as: the run did not stop for it, and `needs_approval` on its event would read as
    # a run waiting. The flag is the sentinel's line; the card itself is the park file's (`core.security.parks`), not this word.
    if decision == "need_approval" and record.get("parked") is True:
        status = "parked"

    # Scoped to the trace where the record names one: a model's call id is not unique across runs.
    # `challenged` is kept: the critic sent the call back before any card, and
    # `supersede.withdraw_superseded` reads that word.
    #
    # One line is about one attempt, and the loop writes one row per attempt (a held call that was
    # approved is a pause row, then the resumed row, under one span). So each verdict leaves alone
    # the rows that cannot be its attempt:
    #   * `allow` never touches a `needs_approval` row and never turns a loop-recorded `error`
    #     into `ok` (`allowed` still flips on the error, which did run).
    #   * `need_approval` never demotes a row the loop recorded as run (`allowed = 1`, `ok`/`error`),
    #     so a replayed log cannot sink the resumed call back to a pause.
    #   * `need_approval` never turns a loop-recorded `denied` into a pause: the loop refused that
    #     attempt itself and told the model so.
    #   * `deny` folds as is.
    # CASE rather than WHERE, so a line whose only row is left alone still counts as matched.
    if decision == "allow":
        cursor = conn.execute(
            "UPDATE events SET "
            "allowed = CASE WHEN status = 'needs_approval' THEN allowed ELSE 1 END, "
            "status = CASE WHEN status IN ('challenged', 'needs_approval', 'error') "
            "THEN status ELSE 'ok' END "
            "WHERE span_id = ? AND kind = 'tool_call'"
            + (" AND trace_id = ?" if trace else ""),
            (span_id, *((trace,) if trace else ())),
        )
    else:
        ran = ("allowed = 1 AND status IN ('ok', 'error')" if decision == "need_approval"
               else "0")
        refused_here = "status = 'denied'" if decision == "need_approval" else "0"
        cursor = conn.execute(
            f"UPDATE events SET allowed = CASE WHEN {ran} THEN allowed ELSE ? END, "
            f"status = CASE WHEN status = 'challenged' OR ({ran}) OR ({refused_here}) THEN status ELSE ? END "
            "WHERE span_id = ? AND kind = 'tool_call'"
            + (" AND trace_id = ?" if trace else ""),
            (allowed, status, span_id, *((trace,) if trace else ())),
        )
    _restate_outcomes(conn, span_id, trace)
    if cursor.rowcount == 0:
        # A decision with no matching span is not noise — it means the gateway saw a
        # call the event log did not. Counted so it is visible rather than swallowed.
        summary["unmatched"] += 1

    if decision != "allow" and trace:
        # Set here as well: the audit is often folded after the run ended, when `finish_run` cannot see it.
        conn.execute(
            "UPDATE runs SET constrained = 1 WHERE trace_id = ? AND status = 'ok'", (trace,)
        )

    if decision == "allow":
        summary["allowed"] += 1
    elif decision == "deny":
        summary["denied"] += 1
    elif decision == "need_approval":
        summary["approvals"] += 1
        # One statement, not a read then a write: two processes fold this ledger, and check-then-insert
        # files two cards for one held call. No unique index: a live database may already hold duplicates.
        cursor = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, "
            "requested_at, input_digest, input_sha256, cwd) "
            "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ? WHERE NOT EXISTS "
            "(SELECT 1 FROM approvals WHERE trace_id IS ? AND span_id = ?)",
            (
                trace,
                span_id,
                record.get("ns"),
                record.get("tool"),
                record.get("rule"),
                record.get("reason"),
                int(record.get("ts_ms") or now_ms()),
                # What the human is actually being asked to allow. The gateway
                # writes it only for need_approval decisions (see digest.go).
                record.get("input_digest"),
                # The arguments' fingerprint, which the gateway recomputes on resume: the digest is the
                # rendering, this is the thing approved. NULL on old lines means "compare the digest".
                record.get("input_sha256"),
                # Where it would run, which the fingerprint covers. Empty is legitimate (nothing relative).
                record.get("cwd"),
                trace,
                span_id,
            ),
        )
        if cursor.rowcount:
            summary.setdefault("new_approvals", []).append(int(cursor.lastrowid))
        # Whether or not the row was new: a replayed line still has a spool file to collect and remove.
        previews.fold_held_call(conn, span_id, trace, summary)


# The span the route-level pause writes: a cloud-ask gate pauses the route before any span exists,
# and replay.plan_resume looks the decision up under this name. One per trace (the idempotency key).
ROUTE_GATE_SPAN = "route:cloud-ask"


#: The rule a cloud-ask pause files under when the question is about a flagged note rather than
#: the tier: same mechanism, and the rule id tells the queue, audit and risk chip which question it was.
SENSITIVE_ASK_RULE = "sensitive-note-leaving-the-box"


def file_cloud_ask(conn: sqlite3.Connection, *, trace_id: str, ns: str,
                   principal: str, digest: str,
                   rule: str = "cloud-ask-needs-grant", reason: str = "") -> int:
    """The interactive cloud-ask pause row. Written by core, not the gateway: the router enforces the
    model tier, and `approvals` is the product's one queue. Idempotent on (trace_id, ROUTE_GATE_SPAN),
    so a retried turn never stacks a second question; the flagged-note stop (`SENSITIVE_ASK_RULE`)
    uses the same door, and the run stops at the first question."""
    exists = conn.execute(
        "SELECT id FROM approvals WHERE trace_id = ? AND span_id = ?",
        (trace_id, ROUTE_GATE_SPAN)).fetchone()
    if exists:
        return int(exists[0])
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
        " input_digest, principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (trace_id, ROUTE_GATE_SPAN, ns, "cloud",
         rule,
         reason or f"namespace {ns!r} asks before using the cloud; your allow grants it standing",
         now_ms(), digest, principal))
    conn.commit()
    cardwake.filed()
    return int(cur.lastrowid or 0)


def file_asked_again(conn: sqlite3.Connection, *, prior_id: int) -> int:
    """The same question again, as a new pending row: the guard would not verify the tap that
    answered `prior_id` for this exact call (`core/agent/gate.AskedAgain`).

    Written by core: the ingest keeps one row per (trace, span), which also stops a swapped call
    filing a card that shows one action and binds another. A copy of the question the owner was
    shown (tool, rule, reason, digest, fingerprint, place). Idempotent on an undecided row for the span.
    """
    prior = conn.execute(
        "SELECT trace_id, span_id FROM approvals WHERE id = ?", (prior_id,)).fetchone()
    if prior is None:
        return 0
    waiting = conn.execute(
        "SELECT id FROM approvals WHERE trace_id = ? AND span_id = ? AND decided_at IS NULL",
        (prior["trace_id"], prior["span_id"])).fetchone()
    if waiting:
        return int(waiting[0])
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
        " input_digest, input_sha256, cwd, principal) "
        "SELECT trace_id, span_id, ns, tool, rule, reason, ?, input_digest, input_sha256,"
        " cwd, principal FROM approvals WHERE id = ?", (now_ms(), prior_id))
    conn.commit()
    cardwake.filed()
    return int(cur.lastrowid or 0)


def file_cloud_offer(conn: sqlite3.Connection, *, ns: str, principal: str,
                     job: str) -> int | None:
    """The unattended ask posture: the night job ran local, and this row is the standing offer in the
    morning badge. Deduped on a pending row for the same principal+ns; the sentinel trace keeps NOT NULL
    honest while joining to no run."""
    exists = conn.execute(
        "SELECT id FROM approvals WHERE decided_at IS NULL AND principal = ?"
        " AND ns = ? AND rule = ?",
        (principal, ns, "cloud-ask-standing-offer")).fetchone()
    if exists:
        return None
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
        " input_digest, principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (f"offer:{principal}:{ns}", ROUTE_GATE_SPAN, ns, "cloud",
         "cloud-ask-standing-offer",
         f"the {job} job would use the cloud tier in {ns!r} if you grant it",
         now_ms(),
         f"The {job} job ran in {ns!r} on the local model tonight. Grant {principal} "
         f"standing use of the cloud tier for {ns!r}? Its future runs would send {ns} prompts "
         "and retrieved notes to a model provider off this machine. It will keep running "
         "locally until you do — and you can revoke the grant any time from Data.",
         principal))
    conn.commit()
    cardwake.filed()
    return int(cur.lastrowid or 0)


#: The `PROVIDER:endpoint` digest template and its parser, together so they cannot drift
#: (`tests/security/test_provider_endpoints.py` round-trips them). The grant arm takes the URL from
#: the digest, never from the approving request, so an approval for one host cannot install another.
_ENDPOINT_DIGEST = (
    "send questions to {base_url} — every question you ask this model, and the notes it "
    "needs to answer, go to {host}. Approving adds this one host and nothing else: no tool "
    "gains reach from it, and removing it is `openassist providers forget {slug}`, which asks "
    "nobody.{free}")
_ENDPOINT_DIGEST_RE = re.compile(r"^send questions to (\S+) — ")

#: The card's second half when the endpoint was enrolled with `--free`. On the card, not the
#: approving request, for the URL's reason: a decide-time flag could zero an endpoint's cost after
#: its price was shown. Free means the budget is not consulted and the pricebook not required.
_FREE_CLAUSE = (
    " You are declaring this endpoint free of charge: calls to it are not counted against "
    "the monthly budget, and a model it serves is called even when this install has no price "
    "for it. If that turns out to be wrong, the bill is real and this ledger will read zero. "
    "{mark}")

#: The literal the arm matches on, at the end: a marker rather than a regex over the prose above,
#: which may be reworded.
_FREE_MARK = "[declared free of charge]"


def endpoint_from_digest(digest: str | None) -> str | None:
    """The URL a `PROVIDER:endpoint` card was showing, or None when the row is not one."""
    match = _ENDPOINT_DIGEST_RE.match(digest or "")
    return match.group(1) if match else None


def declared_free_in_digest(digest: str | None) -> bool:
    """Whether the tapped card was the free-of-charge one. No marker means metered: the safe direction."""
    return (digest or "").rstrip().endswith(_FREE_MARK)


def declared_free_on_the_pending_card(conn: sqlite3.Connection, slug: str) -> bool | None:
    """Does the card already waiting for this provider say the endpoint costs nothing? `None` when no card waits.

    Read off the pending card, since `file_provider_endpoint` dedups and returns nothing about it.
    """
    row = conn.execute(
        "SELECT input_digest FROM approvals WHERE decided_at IS NULL AND rule = ? "
        "AND trace_id = ?", ("PROVIDER:endpoint", f"provider-endpoint:{slug}")).fetchone()
    return None if row is None else declared_free_in_digest(row["input_digest"])


def endpoint_cards_denied(conn: sqlite3.Connection) -> set[str]:
    """The providers whose latest decided `PROVIDER:endpoint` card was a no: the Models row says the address was not allowed, not that it has none."""
    rows = conn.execute(
        "SELECT trace_id, decision FROM approvals WHERE id IN (SELECT MAX(id) FROM approvals WHERE rule = ? AND decided_at IS NOT NULL GROUP BY trace_id)",
        ("PROVIDER:endpoint",)).fetchall()
    return {str(trace).removeprefix("provider-endpoint:") for trace, decision in rows if decision == "denied"}


def file_provider_endpoint(conn: sqlite3.Connection, *, slug: str, base_url: str,
                           host: str, by: str, free: bool = False) -> int | None:
    """Pointing this machine at a new model endpoint files a question; nothing is granted here.

    `file_cloud_offer`'s shape: sentinel trace, dedup on a pending row per provider, and
    `input_digest` carrying the full URL, because the host is the decision. A key goes into the
    vault and widens nothing; an endpoint is the one runtime widening of where content may go,
    which `core/security/rails.OVERLAY_KEYS` refuses everywhere else (ADR-034 §3). The card makes
    it a person's act; `core/security/hoststore.grant` has exactly one caller. The sentence names
    the destination, not the configuration.
    """
    exists = conn.execute(
        "SELECT id FROM approvals WHERE decided_at IS NULL AND rule = ? "
        "AND trace_id = ?", ("PROVIDER:endpoint", f"provider-endpoint:{slug}")).fetchone()
    if exists:
        return None
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
        " input_digest, principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (f"provider-endpoint:{slug}", ROUTE_GATE_SPAN, "maintenance", "providers",
         "PROVIDER:endpoint",
         f"let {slug} answer at {host}",
         now_ms(),
         _ENDPOINT_DIGEST.format(
             base_url=base_url, host=host, slug=slug,
             free=_FREE_CLAUSE.format(mark=_FREE_MARK) if free else ""),
         by))
    conn.commit()
    cardwake.filed()
    return int(cur.lastrowid or 0)


#: The approval kinds that no longer exist. Nothing files them, but a room can write a row: one is irreversible (`approvals`), never one tap
#: (`presence`) and deny-only (`approval_card`), and is withdrawn at start (`withdraw_retired_cards`). The database refuses to insert any of them
#: (`119_retired_approval_kinds.sql`, widened by `169_retired_model_delete_card.sql`).
RETIRED_RULES = ("MCP:install", "PLUGIN:spec", "MODEL:delete")


def plugin_install_from(card: str | None) -> tuple[str, dict] | None:
    """`(job, plugin)` out of the digest of a `PLUGIN:install` card, or None when it is not that card's shape (`file_plugin_install`)."""
    try:
        body = json.loads(card or "")
        job, plugin = body["job"], body["plugin"]
    except (ValueError, KeyError, TypeError):
        return None
    return (job, plugin) if isinstance(job, str) and isinstance(plugin, dict) and set(body) == {"job", "plugin"} else None


#: The two cards an install job files: the plugin's install, and the update of an installed plugin to a pin that grew its reach. Both are the
#: console's own record of a job (`core.plugins.app.installs`) and both are forgotten with it.
PLUGIN_CARDS = ("PLUGIN:install", "PLUGIN:update")


def _pending_installs(conn: sqlite3.Connection, plugin: str | None = None) -> list[int]:
    """The ids of the undecided `PLUGIN:install` and `PLUGIN:update` cards, those of `plugin` only when it is named."""
    return [row["id"] for row in conn.execute("SELECT id, input_digest FROM approvals WHERE decided_at IS NULL AND rule IN (?, ?)", PLUGIN_CARDS)
            if plugin is None or (plugin_install_from(row["input_digest"]) or ("", {}))[1].get("name") == plugin]


def file_plugin_install(conn: sqlite3.Connection, *, trace: str, job: str, plugin: dict, by: str, rule: str = "PLUGIN:install") -> int | None:
    """An install's structured card files a question; nothing is written to the plugin store until it is accepted. An update's is the same
    card for the new pin, filed as `rule="PLUGIN:update"`.

    `input_digest` is the card itself (`core.plugins.domain.installcard.build`), so what the owner reads, what the tap echoes and
    what accepting acts on are one value. One pending card per install trace (None when one exists); an earlier install's pending
    cards for the plugin are withdrawn in the same transaction; a decided card is never touched.
    """
    if rule not in PLUGIN_CARDS:
        raise ValueError(f"{rule} is not a connector install card")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                       # the write lock before the read: two installs of one plugin cannot both see none
    try:
        if conn.execute("SELECT id FROM approvals WHERE decided_at IS NULL AND rule = ? AND trace_id = ?", (rule, trace)).fetchone():
            conn.rollback()
            return None
        earlier = _pending_installs(conn, plugin["name"])
        cur = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
            " input_digest, principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (trace, ROUTE_GATE_SPAN, "maintenance", "plugin", rule,
             f"let {plugin['name']} be {'updated' if rule == 'PLUGIN:update' else 'installed'}, as the card below says", now_ms(), canonical({"job": job, "plugin": plugin}), by))
        supersede_mod.withdraw_in(conn, earlier, supersede_mod.REINSTALLED)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    cardwake.filed()
    return int(cur.lastrowid or 0)


def withdraw_retired_cards(conn: sqlite3.Connection) -> list[int]:
    """At the console's start: every card of a retired kind still waiting is withdrawn; there is nothing left that would act on a tap
    on it. Their ids."""
    marks = ",".join("?" * len(RETIRED_RULES))
    with conn:
        return supersede_mod.withdraw_in(conn, [row["id"] for row in conn.execute(
            f"SELECT id FROM approvals WHERE decided_at IS NULL AND rule IN ({marks})", RETIRED_RULES)], supersede_mod.RETIRED)


def withdraw_forgotten_installs(conn: sqlite3.Connection) -> list[int]:
    """At the console's start: every install card still waiting is withdrawn, since the installs they belong to lived in the memory of a
    console that is gone (P1a keeps none on disk). Their ids."""
    with conn:
        return supersede_mod.withdraw_in(conn, _pending_installs(conn), supersede_mod.FORGOTTEN)


def file_task_run(conn: sqlite3.Connection, *, job) -> int | None:
    """A manual-approve task's scheduled occurrence files a question; nothing runs here.

    `file_cloud_offer`'s shape: sentinel trace (approving creates the run), dedup on a pending row
    per task, and `input_digest` carrying the task's instructions verbatim: for an agent task the
    instructions are the action.
    """
    exists = conn.execute(
        "SELECT id FROM approvals WHERE decided_at IS NULL AND rule = ? "
        "AND trace_id = ?", ("TASK:run", f"task-run:{job.name}")).fetchone()
    if exists:
        return None
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at,"
        " input_digest, principal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (f"task-run:{job.name}", ROUTE_GATE_SPAN, job.ns or "maintenance", "task",
         "TASK:run",
         f"the {job.name} task asks for your tap before each scheduled run",
         now_ms(),
         f"Run the standing task {job.name!r} now? Its instructions, verbatim: "
         f"{job.task}",
         f"job:{job.name}"))
    conn.commit()
    cardwake.filed()
    return int(cur.lastrowid or 0)

