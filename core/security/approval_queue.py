"""The approvals a human can act on, listed: the pending queue, the stale-but-undecided
rows, the expiry sweep, and the decided history.

`core.security.approvals` is every caller's import home and re-exports every name here.
"""

from __future__ import annotations

import hmac
import json
import logging
import sqlite3
from collections.abc import Callable, Collection, Mapping

from core.runs import replay_rows
from core.plugins.adapters import policystore
from core.plugins.domain.effects import label as tool_label
from core.jobs.scheduler import authored as authored_mod
from core.security import decision_mac
from core.security.approval_card import card_view, executor_inputs, shown_private, unreadable_call
from core.security.approval_decide import CARDLESS_RUN_SAYS, EXPIRED_RUN_SAYS, PLAN_EXPIRED_SAYS, close_paused_run
from core.db.run_stop import HELD_PLAN
from core.security.approvals import (
    APPROVAL_COLUMNS, _APPROVAL_SELECT, _IN_FLIGHT, _MOOT, _model_delete_preview, _risk_for,
    _safe_action_sentence, said_rule,
)
from core.security import audit as audit_mod
from core.security import admission
from core.security import parks as parks_mod
from core.security import modeverdict
from core.security import presence
from core.security import presenceacts
from core.security import rails
from core.security import previews
from core.security import taskcard
from core.security.approval_kind import ONCE_ONLY_RULES, describe, held_at_ask, judged_kind, kept_room, scopes_of
from core.sessions import clean as clean_mod
from core.security.audit import ROUTE_GATE_SPAN
from core.security.rulewords import plain_rule, rule_name
from core.settings.store import get as settings_get
from core.types import now_ms
from core.util.redact import own_bearers, redact, scrubber, walked
from core.security import supersede as supersede_mod
from core.security import cardlines
from core.plugins.domain import installcard, origin as origin_mod
from core.sessions import rail as rail_mod
from core.spaces.adapters import reach as reach_mod
from core.workload import spec as workload_spec
from core.types import plugin_title

_log = logging.getLogger(__name__)

__all__ = ["facts_of", "pending_approvals", "stale_approvals", "expire_stale", "expire_due", "next_expiry", "close_stale_plans", "decided_approvals", "count_decided", "paused_after_deny_ids", "paused_after_deny", "approved_unresumed", "waiting_cards"]


def _rows(conn: sqlite3.Connection, where: str, keep: Callable[[dict], bool] | None = None, *, private_link: bool = False) -> list[dict]:
    """`keep` is `approval_kind.wanted_by`'s test: a card it refuses costs nothing beyond its own columns. `private_link` is the reader's
    (`account.private_link`), for `approvals.reauth: auto`; without one it is not private, so the card asks."""
    rows = conn.execute(f"{_APPROVAL_SELECT} AND {where} ORDER BY a.requested_at").fetchall()
    made_in = _task_chats(rows)
    described = [(row, describe(row["rule"], row["tool"], row["input_digest"], row["session_id"] or made_in.get(row["trace_id"] or "")))
                 for row in rows]
    kept = [(row, seen) for row, seen in described if keep is None or keep(seen)]
    if not kept:
        return []
    open_now = parks_mod.open_parks()
    parked = {int(row["id"]): park for row, _seen in kept if (park := parks_mod.for_row(row, open_now)) is not None}
    # A card that holds a call is read by the sentinel's word, never its rule column alone: a morning card's park file, else the verdict
    # asked the first time the card is served (`modeverdict.ask_if_missing`), before the card is drawn (`previews.show_held`).
    verdicts = {int(row["id"]): None if int(row["id"]) in parked else modeverdict.ask_if_missing(conn, row) for row, _seen in kept}
    out, ttl = [], card_ttl_ms()
    for row, seen in kept:
        item = {c: row[c] for c in (*APPROVAL_COLUMNS, "run_status")} | seen
        # The lead sentence, composed here so every surface says the same thing. `plain` is the
        # per-rule sentence; `sentence` is the per-action one.
        item["plain"] = plain_rule(said_rule(row["rule"], verdicts.get(int(row["id"]))), tool=row["tool"], ns=row["ns"])
        # On the list rows, not only the drill-down: the buttons are here, so the action must be too.
        # The card as the door will stand behind it: its text, the fingerprint a tap binds, and whether they match (`card_view`).
        view = card_view(conn, row["id"]) or {}
        item["preview"] = view.get("preview")
        item["scopes"] = scopes_of(seen["kind"], has_run=row["run_status"] is not None,
                                   gap=previews.is_gap(item["preview"]) or row["rule"] in ONCE_ONLY_RULES, held=held_at_ask(row["tool"]))
        # "ALLOW FOR THIS CHAT", where the sentinel said what it would write (`modeverdict.chat_offer`) on a card a mode controls, in a chat.
        item["reviewer"] = _reviewer_line(row)
        # THE CARD'S THIRD LINE: the Guard's recommendation and where it came from (`modeverdict.recommendation`); a morning card's is the park's.
        # A kept verdict that does not verify is no answer (`trusted`) but still draws "verdict did not verify" here, which checks its own tag.
        item["recommendation"] = (modeverdict.recommendation(dict(row) | {"sentinel_verdict": verdicts.get(int(row["id"])) or row["sentinel_verdict"]})
                                  if int(row["id"]) not in parked else {"text": "filed by the Guard", "source": "guard"})
        offer = modeverdict.chat_offer(row, verdicts.get(int(row["id"])))
        if offer and "run" in item["scopes"] and seen.get("session_id") and rule_name(row["rule"] or "") in presence.CHAT_GRANT_RULES:
            item["chat_offer"] = offer
            item["scopes"] = [*item["scopes"], "chat", *(["chat-prefix"] if offer["prefixes"] else [])]
        # `MODEL:delete` has no `approval_previews` row, so a preview is synthesized in memory for
        # `action_sentence`; `item["preview"]` is left alone for the digest fallback.
        sentence_preview = item["preview"]
        if sentence_preview is None and row["rule"] == "MODEL:delete":
            sentence_preview = _model_delete_preview(
                row["trace_id"], row["tool"], row["input_digest"])
        item["sentence"], item["sentence_source"] = _safe_action_sentence(
            row["rule"], tool=row["tool"], ns=row["ns"], preview=sentence_preview, verdict=verdicts.get(int(row["id"])))
        item["risk"] = _risk_for(row["rule"])
        # WHEN IT CLOSES UNANSWERED, on the clock `expire_stale` closes it by: the card says so, and a tap past it is refused (`expire_due`).
        # A card whose run is over is history, which no clock is shown for (it closes a day after its run ended).
        item["expires_at"] = None if row["run_status"] not in (None, "needs_approval", "running") else _deadline(row, False, row["run_status"], ttl)[0]
        item["content_sha256"] = view.get("echo")
        # A CALL NOBODY CAN READ IS DENY ONLY FROM ITS FIRST DRAW (`unreadable_call`, the decide route's 409 `unreadable`): the card's words.
        item["unreadable"] = unreadable_call(conn, row)
        item["preview_verified"] = bool(view.get("verified", True))
        # A TASK:run approval belongs to no run: approving creates it. The column keeps the sentinel
        # `task-run:<name>` for `decide`; the wire gets the automation's name under its own key, never as
        # a `trace_id` a surface would link to.
        if (row["rule"] or "") in ("TASK:run", "TASK:create"):
            item["task"] = (row["trace_id"] or "").split(":", 1)[-1] or None
            item["trace_id"] = None
        else:
            item["task"] = None
        item["actionable"] = not (
            row["run_status"] and row["run_status"] not in ("needs_approval", "running")
        )
        # A MORNING CARD: the words it shows come from the sentinel's file, not the row, and it offers no standing yes ("What the card says").
        item["parked"] = None
        if (park := parked.get(row["id"])) is not None:
            item.update(parks_mod.shown_of(park))
            item["actionable"], item["scopes"], item["expires_at"] = True, ["once"], park.expires_ms
        if not item["actionable"]:
            item["moot"] = (
                f"This run ended {row['run_status']} without the tool. The call was blocked "
                "and never happened; approving now cannot make it happen."
            )
        out.append(item)
    _name_the_background_tasks(conn, out)
    _name_the_chats(conn, out)
    _seal_effects(out)
    ordinary = {int(row["id"]): _ordinary(dict(row) | {"sentinel_verdict": verdicts[int(row["id"])]}, parked.get(int(row["id"])))
                for row, _seen in kept}
    holds = {int(row["id"]): modeverdict.holds_call(row) for row, _seen in kept}
    reauth = presence.resolve_reauth(_reauth(conn), private_link=private_link)
    for item in out:
        # A CARD SAYS THE RISK ITS RULE SAYS AND ANY MORE ITS VERDICT SAYS (`_risk_for`): a mode's card reads "Can't be undone" on `rm -rf` as
        # the same card in Act does, and a rule column the room rewrote cannot take that line off an Act card.
        item["risk"] = _risk_for(item["rule"], verdicts.get(int(item["id"])))
        # THE FACE'S FOUR LINES (`cardlines`), and the chat-wide read on another space's plugin, now its sealed effect is known.
        _space_read_scopes(item)
        if item.get("rule") == cardlines.SPACE_RULE and not item.get("plain"):
            item["plain"] = cardlines.SPACE_SAYS
        item["lines"] = _card_lines(conn, item, verdicts.get(int(item["id"])), ordinary=ordinary.get(int(item["id"]), False),
                                    holds=holds.get(int(item["id"]), True))
        # WHICH VERBS ASK FOR THE PASSWORD (rt-31), from the one reading the decide route enforces: the page draws it and works out none.
        judged = item if judged_kind(item.get("rule"), item.get("tool")) == item.get("kind") else facts_of(
            item.get("rule"), item.get("tool"), item.get("input_digest"))
        item["password_for"] = presence.password_for(item.get("rule"), item.get("scopes"), kind=judged.get("kind"),
                                                     effect=judged.get("effect"), destructive=bool(judged.get("destructive")),
                                                     tool=item.get("tool"), ordinary=ordinary.get(int(item["id"]), False),
                                                     holds_call=holds.get(int(item["id"]), True), reauth=reauth)
        # AND WHAT EACH SUCH ALLOW IS, in the sentence the decide route's refusal names (`presenceacts.of_card`), drawn over the card's password field.
        item["password_acts"] = {scope: presenceacts.of_card(item.get("preview"), item.get("tool"), scope, item.get("input_digest"))
                                 for scope in item["password_for"]}
    return out


def _space_read_scopes(item: dict) -> None:
    """ANOTHER SPACE'S PLUGIN, READ: "Allow {Plugin} reads in this chat" on a card whose sealed effect is `read`, in a chat, that is no morning
    card and no gap card; a change or a send stays Allow once and Deny. `core.agent.spacehold._granted` honours the tap for the chat's later reads."""
    if (item.get("rule") == cardlines.SPACE_RULE and item.get("effect") == "read" and item.get("session_id") and not item.get("parked")
            and item.get("actionable") and not previews.is_gap(item.get("preview")) and item.get("scopes") == ["once"]):
        item["scopes"] = scopes_of(item.get("kind") or "", has_run=True, space_read=True, held=held_at_ask(item.get("tool")))


def _arguments(preview: dict | None) -> dict:
    try:
        parsed = json.loads((preview or {}).get("arguments") or "")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _spaces_of(conn: sqlite3.Connection, plugin: str, trace_id: str | None) -> tuple[tuple[str, ...], str]:
    """(the titles of the spaces `plugin` is in, the title of the run's chat's space), from the console's own records (`core.spaces.adapters.reach`), never
    the row's `reason`; ((), "") when they cannot be read."""
    try:
        held = policystore.files().read(plugin)
        source = origin_mod.recorded(held.spec.origin if held is not None else None, plugin).text
        reach = reach_mod.read(conn, rail_mod.space_of_run(conn, trace_id))
        return reach.away(source), reach.title_of(reach.space)
    except Exception:                                                   # noqa: BLE001 -- unknown spaces are said as "another"
        return (), ""


def _known_host(conn: sqlite3.Connection, item: dict) -> str:
    """For a model address card: `another` when another provider already points at this host (an approved address, or the catalog's own for a provider it ships one for),
    `this` when only this provider does, else "" (also when the card, the catalog or the store cannot be read)."""
    inputs = executor_inputs(conn, item)
    slugs = admission.providers_at_host(inputs["url"]) if inputs else []
    return "" if not slugs else "this" if set(slugs) == {inputs["slug"]} else "another"


def _card_lines(conn: sqlite3.Connection, item: dict, verdict: str | None, *, ordinary: bool, holds: bool) -> dict | None:
    """`Approval.lines`: the card's four lines (`cardlines`), filled from the console's own facts, never from `reason`."""
    raw = str(item.get("rule") or "")
    plugin = str(item.get("plugin") or "")
    spaces, here = _spaces_of(conn, plugin, item.get("trace_id")) if raw == cardlines.SPACE_RULE and plugin else ((), "")
    said = (item.get("recommendation") or {}).get("source")
    facts = cardlines.Facts(rule=said_rule(raw, verdict) or raw, raw_rule=raw, tool=str(item.get("tool") or ""),
                            plugin=plugin_title(plugin) if plugin and item.get("kind") == "plugin_tool" else "", effect=item.get("effect"),
                            risk=item.get("risk"), checked=said != "unverified", ordinary=ordinary, holds_call=holds,
                            host=cardlines.host_of(_arguments(item.get("preview"))), spaces=spaces, here=here,
                            said=str(item.get("sentence") or "") if item.get("sentence_source") == "action" else "",
                            known_host=_known_host(conn, item) if raw == "PROVIDER:endpoint" else "")
    found = cardlines.lines_for(facts)
    return found.wire() if found is not None else None


def _reviewer_line(row) -> dict | None:
    """The card's "AI opinion · <model>" line: `{model, says}` when the reviewer objected, on a card whose call leaves the sandbox, else None.
    It changes no button and cannot approve (`critic`), and its row is the room's to write, so it is drawn as text. The loop's `bash` on a
    card a mode controls stays in the runner, so the reviewer says nothing there."""
    keys = row.keys() if hasattr(row, "keys") else ()
    if "critic_verdict" not in keys or row["critic_verdict"] != "challenge" or not row["critic_reason"]:
        return None
    if row["tool"] == presence.RUNNER_SHELL and rule_name(row["rule"] or "") in presence.MODE_CONTROLLED_RULES:
        return None
    return {"model": str(row["critic_model"] or ""), "says": str(row["critic_reason"])}


def _reauth(conn) -> str:
    """The owner's `approvals.reauth` (`presence.card_asks`), read as the decide route reads it; `risky` when it cannot be read."""
    try:
        return str(settings_get(conn, presence.REAUTH_KEY))
    except Exception:                                                   # noqa: BLE001
        return "risky"


def facts_of(rule: str | None, tool: str | None, digest: str | None, row=None, park=None) -> dict:
    """`{kind, effect, destructive, tool, ordinary, holds_call}` of a row, as the queue draws them (`describe`, `_seal_effects`, `modeverdict`):
    the decide route's reading of the same facts, so the card and the gate never disagree. `park` is the open park the row is a card for."""
    item = describe(rule, tool, digest, None) | {"tool": tool}
    item["kind"] = judged_kind(rule, tool)
    _seal_effects([item])
    return {"kind": item["kind"], "effect": item["effect"], "destructive": bool(item["destructive"]), "tool": tool,
            "ordinary": _ordinary(row, park), "holds_call": row is None or modeverdict.holds_call(row)}


def _ordinary(row, park) -> bool:
    """The sentinel's own word that the card's call is ordinary: the park file for a morning card, else its verified verdict on the row."""
    if park is not None:
        return modeverdict.parked_ordinary(park)
    return row is not None and modeverdict.ordinary(row)


def _task_chats(rows: list) -> dict[str, str]:
    """`{trace column: chat id}` for the `TASK:create` cards among `rows` whose task was made in a chat. Such a card belongs
    to no run, so the chat
    is the one stamped on the task (`made_in_session`, a display link). Read from the authored store only when there is such a card."""
    wanted = {str(row["trace_id"] or "") for row in rows if (row["rule"] or "") == taskcard.RULE and not row["session_id"]}
    if not wanted:
        return {}
    out: dict[str, str] = {}
    for entry in authored_mod.entries():
        trace, chat = f"{taskcard.TRACE_PREFIX}{entry.get('name') or ''}", str(entry.get("made_in_session") or "")
        if trace in wanted and chat and authored_mod.SESSION_ID.match(chat):
            out[trace] = chat
    return out


def _seal_effects(items: list[dict]) -> None:
    """`effect` and `destructive` on every card: for a plugin tool, the direction its accepted spec seals (`read`, `write` or `send`)
    and whether it is destructive; None and False otherwise. Destructive is the server's label, or, off the checked list, no
    `destructiveHint` on a tool not labelled read-only: MCP's own default. The card's verb comes only from these, never from argument
    names. The store is the console's own (hash-sealed by the accepted install); neither agent nor tool result can set it, and an
    unreadable store seals nothing."""
    specs: dict[str, tuple[dict[str, str], set[str]]] = {}
    for item in items:
        item["effect"], item["destructive"] = None, False
        plugin, tool = item.get("plugin"), str(item.get("tool") or "")
        prefix = f"mcp__{plugin}__"
        if item.get("kind") != "plugin_tool" or not plugin or not tool.startswith(prefix):
            continue
        if plugin not in specs:
            try:
                held = policystore.files().read(plugin)
            except Exception:                                             # noqa: BLE001 -- an unreadable store seals nothing
                held = None
            checked = held is not None and origin_mod.recorded(held.spec.origin, plugin).checked
            specs[plugin] = (({name: how.value for name, how in (held.spec.directions or ())},
                              {str(t["name"]) for t in held.tools if tool_label(t) == "destructive" or (
                                  not checked and tool_label(t) == "unlabelled" and "destructiveHint" not in _hints(t))})
                             if held is not None else ({}, set()))
        sealed, destructive = specs[plugin]
        bare = tool[len(prefix):]
        item["effect"] = sealed.get(bare)
        item["destructive"] = item["effect"] is not None and bare in destructive


def _hints(tool: Mapping) -> Mapping:
    """A tool's MCP annotations; none for anything but a mapping, as `effects.label` reads them."""
    hints = tool.get("annotations")
    return hints if isinstance(hints, Mapping) else {}


def _name_the_background_tasks(conn: sqlite3.Connection, items: list[dict]) -> None:
    """`run_title` and `parent_trace_id` on every card: the task's title and the turn that
    started it when the card's run is a background task, None on both otherwise.

    So the card says who is asking. The title is the model's: render it as text, never markup.
    One read for the batch; none without the parent link (migration 092).
    """
    from core.runs.subagent_rows import schema_ready

    for item in items:
        item["run_title"] = None
        item["parent_trace_id"] = None
    traces = sorted({item["trace_id"] for item in items if item.get("trace_id")})
    if not traces or not schema_ready(conn):
        return
    found = {row["trace_id"]: row for row in conn.execute(
        f"SELECT trace_id, title, parent_trace_id FROM runs WHERE trace_id IN "
        f"({','.join('?' * len(traces))}) AND parent_trace_id IS NOT NULL", traces)}
    for item in items:
        row = found.get(item.get("trace_id") or "")
        if row is not None:
            item["run_title"] = row["title"] or None
            item["parent_trace_id"] = row["parent_trace_id"]


def _name_the_chats(conn: sqlite3.Connection, items: list[dict]) -> None:
    """`chat_title` on every card: the name of the conversation its run belongs to, None for a card in none or a chat with no name yet.
    The title is the console's (`core.sessions.titles`): render it as text."""
    for item in items:
        item["chat_title"] = None
    chats = sorted({str(item["session_id"]) for item in items if item.get("session_id")})
    if not chats:
        return
    titles = {row["id"]: row["title"] for row in conn.execute(
        f"SELECT id, title FROM sessions WHERE id IN ({','.join('?' * len(chats))})", chats)}
    for item in items:
        title = " ".join(str(titles.get(item.get("session_id") or "") or "").split())
        item["chat_title"] = title or None


def _parked(conn: sqlite3.Connection) -> str:
    """The SQL for "an undecided row an open park is for", from the sentinel's FILES (`parks.pending_ids`): such a card is never moot, because the
    run it belongs to has finished, which is what parking a call means. The ids are the row's own, so a column the agent wrote names no park."""
    ids = sorted(parks_mod.pending_ids(conn))
    return f"a.id IN ({','.join(str(i) for i in ids)})" if ids else "0"


def pending_approvals(conn: sqlite3.Connection, keep: Callable[[dict], bool] | None = None, *, private_link: bool = False) -> list[dict]:
    """The approvals a human can actually act on. See `_APPROVAL_SELECT` for why that is
    narrower than "undecided", and `_IN_FLIGHT` for a held call the run has not paused on yet.
    Never one past its deadline, even before the sweep closes it: the card's own clock decides."""
    at = now_ms()
    return [item for item in _rows(conn, f"((NOT ({_MOOT}) AND NOT ({_IN_FLIGHT})) OR {_parked(conn)})", keep, private_link=private_link)
            if item.get("expires_at") is None or item["expires_at"] > at]


def stale_approvals(conn: sqlite3.Connection, keep: Callable[[dict], bool] | None = None) -> list[dict]:
    """Undecided rows whose run is already over. Shown as history, never as a question.

    Never deleted or auto-decided: closing them would make the log claim a decision nobody took.
    A card an open park is for is not one of them.
    """
    return _rows(conn, f"(({_MOOT}) AND NOT {_parked(conn)})", keep)


#: How long a pending approval waits before `expire_stale` closes it: a moot card from its run's
#: end, any other from when it was filed. Expiry is a refusal (the held act never runs), so the
#: clock can only stop an action, never let one through. One day keeps a moot pause visible as
#: history for a while (`stale_approvals`).
#:
#: An expired row has `decision = 'expired'` (and a withdrawn one, `core/security/supersede.py`,
#: `decided_via = 'withdrawn'`). Readers that aggregate decisions must exclude it: the round-trip
#: median excludes `decided_via = 'expired'`, and `approval_telemetry.telemetry_classes` excludes
#: `decision = 'expired'`. The card (`ApprovalCard.tsx`) only renders it.
EXPIRE_AFTER_MS = 24 * 3600 * 1000


def card_ttl_ms() -> int:
    """How long a card that holds a waiting run stays open: the owner's `agent.approval_card_ttl_secs`, else `EXPIRE_AFTER_MS`. Read at each
    sweep, so an edit to the policy file takes effect without a restart; a value the file cannot give keeps the day."""
    try:
        secs = rails.agent_optional_positive_int("approval_card_ttl_secs")
    except rails.PolicyKeyError:
        _log.warning("agent.approval_card_ttl_secs cannot be read; cards close after a day", exc_info=True)
        secs = None
    return secs * 1000 if secs else EXPIRE_AFTER_MS

#: How long a card with no run row waits before it counts as orphaned: a card filed while its run
#: is being written must not be expired by a sweep in between.
ORPHAN_GRACE_MS = 10 * 60 * 1000
#: Sentinel traces of cards that belong to no run BY CONSTRUCTION (a task's run, a standing offer, a plugin's install or update, a model's address):
#: never orphans, so only the card's own clock (`card_ttl_ms`) closes them.
NO_RUN_TRACES = ("task-run:", "task-create:", "offer:", installcard.TRACE_PREFIX, "provider-endpoint:")


def expire_stale(conn: sqlite3.Connection, *, now: int | None = None) -> list[int]:
    """Close pending approvals nobody will decide, and the plans held a day (`close_stale_plans`). Returns the card ids this call closed.

    Three populations: a card whose run is gone, a card older than `EXPIRE_AFTER_MS`, and a moot
    card whose run ended that long ago (`_deadline`), which also covers a card folded in after a
    stop settled its run. `expired` is terminal and reads as a refusal: `decide()` will not touch
    it, the decide route answers 409, and no decision tag is minted. Written by the door's sweep
    (`core/api/door.py`) and by the decide route for a card tapped past its deadline (`expire_due`),
    never by a tool.

    Written as `decided_by='system'`, `decided_via='expired'`, outside `decide()`: an expiry is not
    a decision, and the audit must never claim a human acted. `decided_reason` says why in a sentence.
    """
    at = now if now is not None else now_ms()
    # A CARD AN OPEN PARK IS FOR IS NOT THE DAY'S TO CLOSE: it waits for the owner for as long as the sentinel keeps the park (72 hours), and the
    # park's own end makes it an ordinary card that this sweep then expires ("Lifetime and bounds").
    spared, ttl = parks_mod.pending_ids(conn), card_ttl_ms()
    closing = [(row["id"], said) for row in _undecided(conn) if row["id"] not in spared
               for due, said in [_deadline(row, bool(row["moot"]), row["run"], ttl)] if due is not None and due <= at]
    expired = [approval_id for approval_id, reason in closing if _close(conn, approval_id, reason)]
    close_cardless_runs(conn, now=now)
    close_stale_plans(conn, now=now)
    return expired


def _undecided(conn: sqlite3.Connection, approval_id: int | None = None) -> list[sqlite3.Row]:
    """The pending rows the clock reads: each with its run (None when the trace has no `runs` row), whether that run is over, and since when; the
    span and fingerprint find the park a morning card is for (`parks.for_row`)."""
    return conn.execute(
        f"SELECT a.id, a.trace_id, a.span_id, a.input_sha256, a.tool, r.conversation_id AS session_id, r.trace_id AS run, ({_MOOT}) AS moot, "
        f"COALESCE(r.ended_ts, a.requested_at) AS since, a.requested_at "
        f"FROM approvals a LEFT JOIN runs r ON r.trace_id = a.trace_id "
        f"WHERE a.decided_at IS NULL AND (? IS NULL OR a.id = ?)", (approval_id, approval_id)).fetchall()


def _deadline(row, moot: bool, run: object, ttl_ms: int) -> tuple[int | None, str]:
    """When a pending card closes unanswered, and the sentence it closes with. `run` is its run's trace, None when no run row is there: the joined
    read's `run`, or a listed card's `run_status` standing in for it. A card belonging to no run by construction (`NO_RUN_TRACES`) has only its ttl, and a sentence that names no run.
    `ttl_ms` is `card_ttl_ms()`, read once by the caller for all its rows: it reads the policy file."""
    requested = int(row["requested_at"] or 0)
    if run is None and not str(row["trace_id"] or "").startswith(NO_RUN_TRACES):
        return requested + ORPHAN_GRACE_MS, ("expired — the run this card paused no longer exists, "
                                             "so there is nothing a tap could resume")
    if moot:
        since = int(row["since"] if "since" in row.keys() else requested)
        return since + EXPIRE_AFTER_MS, ("expired — the run this pause held ended without the "
                                         "call running; approving or denying now cannot "
                                         "change what happened")
    due, kept = requested + ttl_ms, requested + int(workload_spec.IDLE_S * 1000)
    if run is None:                                                  # a card of no run by construction: the orphans went above
        return due, "expired — nobody answered this card in time, so it is closed and nothing was approved"
    # A STEP IN A ROOM KEPT FOR THE CHAT runs there or not at all, and that room's last call came before the card: the card closes when the room would.
    if kept < due and row["session_id"] and (plugin := kept_room(row["tool"])):
        return kept, f"expired — the {plugin} session this step was for closed after {round(workload_spec.IDLE_S / 60)} minutes idle, so nothing ran"
    return due, "expired — nobody answered this card in time, so it is closed and nothing ran"


def _close(conn: sqlite3.Connection, approval_id: int, reason: str) -> bool:
    """Stamp one card expired and end the run it held. ROW BY ROW, and only what this write actually changed: a tap that landed between the read
    and this UPDATE owns the row, so its run is not closed and the card is not reported as expired."""
    with conn:
        applied = conn.execute(
            "UPDATE approvals SET decided_at = ?, decision = 'expired', "
            "decided_by = 'system', decided_via = 'expired', decided_reason = ? "
            "WHERE id = ? AND decided_at IS NULL",
            (now_ms(), reason, approval_id)).rowcount == 1
    if not applied:
        return False
    # A CARD THAT EXPIRED WHILE ITS RUN WAITED ENDS THAT RUN, on the deny's own path, so the thread says so instead of holding a pause nobody can answer.
    trace = conn.execute("SELECT trace_id FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if trace is not None and trace["trace_id"]:
        close_paused_run(conn, trace["trace_id"], EXPIRED_RUN_SAYS, "error")
    return True


def expire_due(conn: sqlite3.Connection, approval_id: int, *, now: int | None = None) -> str | None:
    """Close one card whose deadline has passed, as the sweep would, and return its sentence; None when it is not due (or
    not pending, or a morning
    card, which the sentinel's park keeps). The decide route asks this first: the card's own clock is the deadline, never
    the sweep's hour."""
    if approval_id in parks_mod.pending_ids(conn):
        return None
    for row in _undecided(conn, approval_id):
        due, said = _deadline(row, bool(row["moot"]), row["run"], card_ttl_ms())
        if due is not None and due <= (now if now is not None else now_ms()) and _close(conn, approval_id, said):
            return said
    return None


def next_expiry(conn: sqlite3.Connection, approval_id: int | None = None) -> int | None:
    """The soonest moment a pending card closes unanswered (one card's, when `approval_id` names it): a morning card's park's end, else `_deadline`. The
    door's sweep sleeps until then (an hour at most, woken by a card filed meanwhile: `cardwake`), so a card closes when it says it will and the thread says so then."""
    open_now, ttl = parks_mod.open_parks(), card_ttl_ms()
    dues = [park.expires_ms if (park := parks_mod.for_row(row, open_now)) is not None else _deadline(row, bool(row["moot"]), row["run"], ttl)[0]
            for row in _undecided(conn, approval_id)]
    return min((due for due in dues if due is not None), default=None)


def close_stale_plans(conn: sqlite3.Connection, *, now: int | None = None) -> list[str]:
    """Close each run held at its plan for longer than `EXPIRE_AFTER_MS`, on a card's clock: a plan files no card, so nothing else ends
    it. The deny's closer writes the thread line. Only the owner's own runs (`core.views.reads.waiting.held_plans`). Returns the closed traces."""
    cutoff = (now if now is not None else now_ms()) - EXPIRE_AFTER_MS
    traces = [row["trace_id"] for row in conn.execute(
        "SELECT trace_id FROM runs WHERE status = ? AND parent_trace_id IS NULL AND COALESCE(ended_ts, started_ts) < ?",
        (HELD_PLAN, cutoff)).fetchall()]
    return [trace for trace in traces if close_paused_run(conn, trace, PLAN_EXPIRED_SAYS, "error", parked=(HELD_PLAN,))]


def close_cardless_runs(conn: sqlite3.Connection, *, now: int | None = None) -> list[str]:
    """Close each run parked on an approval with no card left to answer it. The traces this call closed.

    A card can leave the queue without closing its run (a crash between two transactions, a
    withdrawn card), leaving a run waiting on a question nobody can answer. Closed on the deny's
    path (`close_paused_run`).

    Left alone: a run with a pending card, one whose newest card the owner decided (still
    resumable), and one parked within `ORPHAN_GRACE_MS`. The guard's ledger is folded first,
    under the fold's lock, since a held card reaches `approvals` only when folded; a fold that is
    already running or fails skips this pass.
    """
    cutoff = (now if now is not None else now_ms()) - ORPHAN_GRACE_MS
    if not audit_mod.INGEST_LOCK.acquire(blocking=False):
        return []
    try:
        try:
            audit_mod.ingest(conn)
        except Exception as exc:                                          # noqa: BLE001
            _log.warning("runs without a card left open: the guard's ledger was not folded: %s: %s",
                         type(exc).__name__, exc)
            return []
        traces = [row["trace_id"] for row in conn.execute(
            "SELECT r.trace_id FROM runs r WHERE r.status = 'needs_approval' "
            "AND COALESCE(r.ended_ts, r.started_ts) < ? "
            "AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.trace_id = r.trace_id AND a.decided_at IS NULL) "
            "AND COALESCE((SELECT a.decision FROM approvals a WHERE a.trace_id = r.trace_id "
            "              ORDER BY a.id DESC LIMIT 1), 'expired') = 'expired'", (cutoff,)).fetchall()]
    finally:
        audit_mod.INGEST_LOCK.release()
    return [trace for trace in traces if close_paused_run(conn, trace, CARDLESS_RUN_SAYS, "error")]


def count_decided(conn: sqlite3.Connection, keep: Callable[[dict], bool] | None = None) -> int:
    """How many decisions the record holds that pass `keep` (all of them with none): the `total` of a page."""
    if keep is None:
        return conn.execute("SELECT COUNT(*) FROM approvals WHERE decided_at IS NOT NULL AND rule != ?", (clean_mod.RULE,)).fetchone()[0]
    return sum(1 for row in conn.execute(
        "SELECT a.rule, a.tool, a.input_digest, r.conversation_id AS session_id FROM approvals a "
        "LEFT JOIN runs r ON r.trace_id = a.trace_id WHERE a.decided_at IS NOT NULL AND a.rule != ?", (clean_mod.RULE,))
        if keep(describe(row["rule"], row["tool"], row["input_digest"], row["session_id"])))


#: How many decided rows a filtered page reads at a time while it looks for `limit` that pass the filter.
_SCAN = 200


#: The columns `decided_approvals` reads to check a decision against its card and then drops: a
#: signature and a fingerprint are evidence, not something a surface is shown.
_BINDING_COLUMNS = ("input_sha256", "cwd", "decided_mac", "amended_json", "amended_sha256")


def _decision_bound(row: dict) -> bool:
    """Whether `row`'s decision is the door's own, over the content `row` carries.

    A tap is checked with the key (`decision_mac.matches`: the amended call when it was edited,
    else the arguments in `row["arguments"]`). A closure nobody tapped carries no tag and stands
    on its shape (`vouches`). Where no key is held, a host install stands and a keyless process
    in a split deployment, which is the room itself, does not.
    """
    if row.get("decided_via") in decision_mac.UNTAPPED:
        return decision_mac.vouches(row)
    if decision_mac.key():
        return decision_mac.matches(row)
    return not decision_mac.required_here()


def _decided_card(item: dict, stored: dict | None) -> dict:
    """What a decided row shows of its card: `preview` and `content_sha256` (`card_view`'s fields),
    `preview_verified`, and `amended`, the call the owner edited it into.

    The preview is the one the decision bound, or none: only this run's stored preview, returned
    when its arguments still fingerprint to the filed `input_sha256`, the guard's tag holds, and the
    decision's own tag verifies (`_decision_bound`). Any other stored preview is `preview: None`,
    `preview_verified: False`; no stored preview is `preview_verified: None`.

    An edited row shows no preview (the edit's tag covers the amended call alone); `amended`
    carries the edit, returned only when its tag and `amended_sha256` verify.

    Only what the tags bind is returned (`kind`, `tool`, `ns`, `action`, `arguments`), all through
    `redact.walked`, which is best-effort (`core/util/redact.py`). A closure nobody tapped is only
    guard-tagged. A row that cannot be checked degrades to no preview; one hostile row never fails
    the page (`tests/security/test_decided_card.py`).
    """
    try:
        return _checked_card(item, stored)
    except (TypeError, ValueError, RecursionError):
        return {"preview": None, "content_sha256": None, "preview_verified": False, "amended": None}


def _checked_card(item: dict, stored: dict | None) -> dict:
    out = {"preview": None, "content_sha256": None, "preview_verified": None, "amended": None}
    if item["span_id"] == ROUTE_GATE_SPAN:
        return out                                # a gate's content is its route, and it shows no call
    edited = bool(item["amended_json"])
    if stored is None and not edited:
        return out
    row = {**item, "arguments": (stored or {}).get("arguments")}
    bound = _decision_bound(row)
    scrub = scrubber(own_bearers())             # one per row: its memo is the row's, so a string said again costs nothing
    if edited:
        out["preview_verified"] = False
        if item["decision"] == "approved" and bound:
            call = json.loads(item["amended_json"])
            fingerprint = decision_mac.content_sha256(row)      # "" for an edit that cannot be fingerprinted
            if isinstance(call, dict) and call and fingerprint and fingerprint == (item["amended_sha256"] or ""):
                out["amended"], out["preview_verified"] = walked(call, scrub, secret_keys=True), None
        return out
    out["preview_verified"] = False
    shown = decision_mac.content_sha256(row)
    if not (bound and stored.get("kind") == "tool_call" and shown and shown == (item["input_sha256"] or "")):
        return out
    private = previews.private_of(stored)
    want = decision_mac.preview_tag(trace_id=item["trace_id"], span_id=item["span_id"], tool=item["tool"],
                                    action=stored.get("action"), content_sha256=shown, private=private)
    if want is None:
        if decision_mac.required_here():
            return out                            # no key in a split deployment: untagged text is the room's
    elif not hmac.compare_digest(want.encode(), str(stored.get("preview_mac") or "").encode()):
        return out
    action = stored.get("action")
    return out | {"content_sha256": shown, "preview_verified": True, "preview": {
        "kind": "tool_call", "ns": item["ns"], "tool": item["tool"],
        "action": scrub(action) if isinstance(action, str) else None,
        "private": shown_private(private),
        "arguments": json.dumps(walked(json.loads(stored["arguments"]), scrub, secret_keys=True), ensure_ascii=False)}}


def paused_after_deny_ids(conn: sqlite3.Connection) -> list[int]:
    """The ids of denied cards whose run is still paused on the skipped call (`_decided_not_resumed`), waiting for a second Deny
    (`approvals._deny_again`). Not `pending_approvals`, so counted here: `_deny_again`'s condition, narrowed to `needs_approval` runs."""
    out = []
    rows = conn.execute(
        "SELECT a.id, a.trace_id, a.span_id FROM approvals a JOIN runs r ON r.trace_id = a.trace_id "
        "WHERE a.decision = 'denied' AND a.decided_at IS NOT NULL AND r.status = 'needs_approval' AND a.trace_id != '' ORDER BY a.id").fetchall()
    for row in rows:
        held = replay_rows.last_checkpoint(conn, row["trace_id"], "pending_approval")
        if isinstance(held, dict) and held.get("skipped") and not held.get("done") and held.get("span_id") == row["span_id"]:
            out.append(row["id"])
    return out


def approved_unresumed(conn: sqlite3.Connection, trace_id: str | None = None, *, since_ms: int = 0) -> list[dict]:
    """The approved cards whose run was never carried on: `{id, trace_id, span_id}` for each run still `needs_approval` on
    the very call the tap
    allowed, its checkpoint neither skipped nor done (the sentinel or room was unreachable for the resume). `core.agent.loop.resume_retry` tries
    again. `trace_id` narrows to one run; `since_ms` keeps a restart from carrying on an approval given days ago."""
    out = []
    rows = conn.execute(
        "SELECT a.id, a.trace_id, a.span_id FROM approvals a JOIN runs r ON r.trace_id = a.trace_id "
        "WHERE a.decision = 'approved' AND a.decided_at IS NOT NULL AND r.status = 'needs_approval' AND a.trace_id != '' "
        "AND (? IS NULL OR a.trace_id = ?) AND a.decided_at >= ? ORDER BY a.id", (trace_id, trace_id, since_ms)).fetchall()
    for row in rows:
        held = replay_rows.last_checkpoint(conn, row["trace_id"], "pending_approval")
        if isinstance(held, dict) and not held.get("skipped") and not held.get("done") and held.get("span_id") == row["span_id"]:
            out.append({"id": row["id"], "trace_id": row["trace_id"], "span_id": row["span_id"]})
    return out


def paused_after_deny(conn: sqlite3.Connection, keep: Callable[[dict], bool] | None = None) -> list[dict]:
    """The same cards as `paused_after_deny_ids`, in the decided-history row shape (`GET /approvals?state=paused`), newest first."""
    ids = paused_after_deny_ids(conn)
    if not ids:
        return []
    rows, _more = decided_approvals(conn, limit=100, keep=keep, ids=ids)
    return rows


def decided_approvals(conn: sqlite3.Connection, limit: int = 100, *, before: tuple[int, int] | None = None,
                      keep: Callable[[dict], bool] | None = None, ids: Collection[int] | None = None) -> tuple[list[dict], bool]:
    """The decisions already taken, newest first: the record, not the queue. Keyset-paged
    on `(decided_at, id)` descending, and returns whether there is a next page.

    Keyset, not offset: a decision landing between two fetches would shift an offset page. `id`
    breaks ties in one millisecond. `limit + 1` rows are fetched so "another page" is known.
    Rows carry the queue's composed `sentence`/`sentence_source`/`risk`, `run_title`/`parent_trace_id`
    and `decided_reason`: one row shape. `preview`, `content_sha256`, `preview_verified` and `amended`
    are `_decided_card`'s; `sentence` is composed from that `preview` alone, with this process's
    bearers removed. `keep` (`approval_kind.wanted_by`) filters while the walk goes on, so a page is
    full whenever more matching cards exist.
    """
    limit = max(1, int(limit))
    size = limit + 1 if keep is None else _SCAN
    rows: list[tuple[sqlite3.Row, dict]] = []
    while len(rows) <= limit:
        # The owner's Start clean is filed as a closed row (`core.sessions.clean`) because it is the model's floor, and it is no decision on a held call: it is not the record's to list.
        where = "a.decided_at IS NOT NULL AND a.rule != ?"
        params: list = [clean_mod.RULE]
        if ids is not None:
            where += f" AND a.id IN ({','.join('?' * len(ids))})"
            params += list(ids)
        if before is not None:
            where += " AND (a.decided_at < ? OR (a.decided_at = ? AND a.id < ?))"
            params += [before[0], before[0], before[1]]
        got = conn.execute(
            f"SELECT {', '.join('a.' + c for c in APPROVAL_COLUMNS)}, "
            "       a.decided_at, a.decision, a.decided_by, a.decided_via, a.decided_reason, "
            "       a.scope, r.status AS run_status, r.task AS run_task, r.conversation_id AS session_id, "
            "       a.input_sha256, a.cwd, a.decided_mac, a.amended_json, a.amended_sha256 "
            "FROM approvals a LEFT JOIN runs r ON r.trace_id = a.trace_id "
            f"WHERE {where} ORDER BY a.decided_at DESC, a.id DESC LIMIT ?",
            (*params, size)).fetchall()
        described = [(row, describe(row["rule"], row["tool"], row["input_digest"], row["session_id"])) for row in got]
        rows += [(row, seen) for row, seen in described if keep is None or keep(seen)]
        if len(got) < size:
            break
        before = (got[-1]["decided_at"], got[-1]["id"])
    has_more = len(rows) > limit
    page = [dict(row) | seen for row, seen in rows[:limit]]
    bearers = own_bearers()
    # A DECIDED CARD READS AS IT READ WHILE PENDING, from the verdict kept on it: its words (`said_rule`) and its risk (`_risk_for`), so
    # history never says less than the card did.
    ids = [int(item["id"]) for item in page]
    # Only a verdict whose tag verifies (`modeverdict.trusted`): the room writes the column.
    kept = {int(row["id"]): modeverdict.trusted(row) for row in conn.execute(
        f"SELECT id, trace_id, span_id, tool, input_sha256, sentinel_verdict FROM approvals WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    for item in page:
        preview = previews.preview_for(conn, item["span_id"], item.get("trace_id")) if item["span_id"] else None
        item.update(_decided_card(item, preview))
        for column in _BINDING_COLUMNS:
            item.pop(column)
        # The sentence reads the preview the decision bound, never the stored row beside it; a withheld preview
        # leaves the per-rule sentence. Both lose this process's bearers.
        sentence_preview = item["preview"]
        if sentence_preview is None and item["rule"] == "MODEL:delete":
            sentence_preview = _model_delete_preview(
                item["trace_id"], item["tool"], item["input_digest"])
        sentence, item["sentence_source"] = _safe_action_sentence(
            item["rule"], tool=item["tool"], ns=item["ns"], preview=sentence_preview, verdict=kept.get(int(item["id"])))
        item["sentence"] = redact(sentence, bearers)
        if isinstance(item["input_digest"], str):
            item["input_digest"] = redact(item["input_digest"], bearers)
        item["risk"] = _risk_for(item["rule"], kept.get(int(item["id"])))
    _name_the_background_tasks(conn, page)
    return page, has_more


def waiting_cards(conn: sqlite3.Connection, trace_id: str, *, private_link: bool = False) -> list[dict]:
    """The cards a paused run's `done` frame carries, read at the door: the gateway's audit folded in, and only the call the run waits on
    (`supersede.live_span`), or every pending card of the trace when it waits on no held call.

    The door's read, never the room's: `password_for` rests on the sentinel's signed verdict (`modeverdict`), which only the door can
    ask for and check, and on the link the frame goes over (`private_link`, the request's), as the list and the decide read it."""
    audit_mod.ingest(conn)
    live = supersede_mod.live_span(conn, trace_id)
    return [dict(r) for r in pending_approvals(conn, private_link=private_link) if r["trace_id"] == trace_id and (live is None or r["span_id"] == live)]
