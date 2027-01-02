"""Why a turn was refused, as facts the page can act on rather than a sentence it would have to read.

A `refused` turn ends with one sentence (`runs.output`); a turn the vault's proxy refused ends `error` with
facts (`PROXY_REFUSED`, host and port) carrying the owner's sentence and fix (`core/inference/proxy_refusal`),
never replayed to the model. When the next step is a link (the plugin whose tools filled the window, the model
picker), the loop writes the facts as a `refusal` checkpoint and this reads them back for the done frame and
the thread. SECURITY: the room writes these, so reads are untrusted: an unknown reason is no refusal, a plugin
name must look like one, a number a plain count; the only words are `says`, built from checked host and port.
"""

from __future__ import annotations

import json
import re
import sqlite3

from core.inference import proxy_refusal
from core.security import admission

__all__ = ["KIND", "KEY_REFUSED", "NO_MODEL_ALLOWED", "NO_MODEL_ALLOWED_SAYS", "NOT_ON_THIS_MACHINE", "TOOLS_FILL_WINDOW", "PROXY_REFUSED", "REASONS", "read", "read_many"]

#: The checkpoint kind. A resume never reads it (`replay.last_checkpoint` asks for its own kinds by name).
KIND = "refusal"
#: The tools offered this turn, with the answer kept back, fill the model's window: no message could fit.
TOOLS_FILL_WINDOW = "tools_fill_window"
#: The vault's proxy refused the model's endpoint: `{reason, host, port, says}`.
PROXY_REFUSED = proxy_refusal.CODE
#: The model's provider refused its key or sign-in (its own 401 or 403, not hostd's): the page links to Models › Providers, where the row says which.
KEY_REFUSED = "key_refused"
#: A task run held to this machine met a model off it (`admission.NotOnThisMachine`): Tasks says the way out, where its model is picked. No facts: the endpoint is not the owner's to read.
NOT_ON_THIS_MACHINE = "not_on_this_machine"
#: Every model the turn could use was refused by the admission gate (no allowed address, key or price): the page links to Models, where one is allowed. No facts: the gate's own account stays in the turn's text, behind Why.
NO_MODEL_ALLOWED = "no_model_allowed"
#: The turn's own sentence for it, which the page draws as the note; the gate's account follows it after a blank line.
NO_MODEL_ALLOWED_SAYS = "No model can answer yet: none of the models you chose is allowed, so nothing was sent."
REASONS = frozenset({TOOLS_FILL_WINDOW, PROXY_REFUSED, KEY_REFUSED, NOT_ON_THIS_MACHINE, NO_MODEL_ALLOWED})

_PLUGIN = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_COUNT_MAX = 100_000_000


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _COUNT_MAX else None


def _clean(raw: object) -> dict | None:
    if not isinstance(raw, dict) or raw.get("reason") not in REASONS:
        return None
    if raw["reason"] == PROXY_REFUSED:
        where = proxy_refusal.configured(proxy_refusal.target(raw.get("host"), raw.get("port")), admission.configured_urls())     # the room's word, held to the owner's endpoints
        return {"reason": PROXY_REFUSED, **where, "says": proxy_refusal.says(**where)} if where else None
    if raw["reason"] in (KEY_REFUSED, NOT_ON_THIS_MACHINE, NO_MODEL_ALLOWED):
        return {"reason": raw["reason"]}
    plugin, model = raw.get("plugin"), raw.get("model")
    return {"reason": raw["reason"],
            "plugin": plugin if isinstance(plugin, str) and _PLUGIN.fullmatch(plugin) else None,
            "model": model[:200] if isinstance(model, str) else None,
            "window": _count(raw.get("window")), "tools": _count(raw.get("tools"))}


def read_many(conn: sqlite3.Connection, traces: list[str]) -> dict[str, dict]:
    """`{trace: refusal}` for the runs among `traces` that wrote one; the newest checkpoint of a run wins. One statement."""
    if not traces:
        return {}
    marks = ",".join("?" * len(traces))
    out: dict[str, dict] = {}
    try:
        rows = conn.execute(f"SELECT trace_id, payload FROM checkpoints WHERE kind = ? AND trace_id IN ({marks}) ORDER BY seq",
                            (KIND, *traces)).fetchall()
    except sqlite3.Error:
        return {}
    for row in rows:
        try:
            found = _clean(json.loads(row["payload"]))
        except (ValueError, TypeError):
            found = None
        if found:
            out[row["trace_id"]] = found
    return out


def read(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    return read_many(conn, [trace_id]).get(trace_id)
