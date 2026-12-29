"""The models the owner chose, per provider, held beside the keys; what every forwarded call asked for; and whether a turn's call for
another is refused.

`chosen-models.json` and `chosen-observed.json` live in `vault_root().parent`. The record's writers are the full-scope `/v1/models/*`
routes, on an owner act in the console; never filled from `/data`, the model cache or a provider's listing. Every change leaves a trail row.

The first read fills it from the routing files alone (source `backfill`). An unreadable record is moved aside (`.corrupt-<UTC date>-<ms>`)
and refilled with `refilled_from` naming that file; one that cannot be moved is never written. Writes are atomic; a Models save whose `seq`
is not above the last is dropped.

Refusing is the record's `enforce`: on for a new install (`NEW_RECORD`, rt-75), kept as held by a record that exists, off for one set
aside or unreadable. `observe` counts each call (bounded, `OBSERVED_MAX`); with refusing on, a turn's call for a pair not chosen or naming
no model is `REFUSED`. Three refused reader calls in a row for one pair mark its row (`breaker_ms`); the role word (`X-OA-Pick`) labels.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from core.inference import chosen as chosen_mod
from core.security import vault as vault_mod
from core.tools import overlay as overlay_mod

__all__ = ["CHOSEN", "UNCHOSEN", "NEW_RECORD", "SAID_AUTO", "NO_MODEL", "REFUSED", "ROLES", "BREAKER", "SOURCES", "OBSERVED_MAX", "TRAIL_MOUNT", "RecordUnreadable",
           "path", "observed_path", "pairs", "rows", "change", "remove_slug", "enforcing", "switch", "enforce", "is_chosen", "said_role", "observe",
           "observed"]

_log = logging.getLogger("hostd.chosen")

SCHEMA_VERSION = 1

CHOSEN = "chosen"
UNCHOSEN = "would refuse"
#: The agent said `auto` chose this model. Its word, unverified: it only labels the row.
SAID_AUTO = "would refuse (reported as auto, unverified)"
NO_MODEL = "no model named"
#: A turn's call refused because refusing is on and its pair is not chosen, or it names no model.
REFUSED = "refused"

#: A new install's switch (rt-75): refusing on, since no record yet means nothing was chosen.
NEW_RECORD = {"enforce": True}
#: The roles the console resolves to pairs when it turns refusing on; each must answer from chosen pairs.
ROLES = ("reader", "chat", "background", "summariser", "reviewer", "utility", "embedder")
#: Refused reader calls in a row for one pair, with no chosen reader call between, that mark its observed row for the owner.
BREAKER = 3

#: The acts a pair may be added by; `backfill` is the first read's and no route's. `auto` is the owner taking a model for auto on the Models page,
#: `choose` the owner's "Choose" on a model a call asked for; a Models save (`replace`) takes off `settings` alone.
SOURCES = ("settings", "pin", "task", "auto", "choose")
_BACKFILL = "backfill"
#: The custody trail's mount for the record's rows: `chose` and `unchose`, path `<slug>/<model>`, outcome the act.
TRAIL_MOUNT = "models"
#: A state that keeps failing is said again this often, with how many times it failed since.
_SAY_EVERY_S = 3600.0

#: Distinct kinds of call kept (slug, model, role, outcome), each with a row per bearer; past it every new kind is counted in one `other` row. The model name is the agent's, so the file is bounded.
OBSERVED_MAX = 200
#: How often the counts are written while no new row arrives.
_FLUSH_S = 5.0

#: A provider's dated release of a chosen name (`claude-sonnet-4-5-20250929`, `gpt-4o-2024-08-06`) is the same choice.
_DATED = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})")
_LABEL = re.compile(r"[^\x21-\x7e]")

_lock = threading.RLock()
_seen: dict[str, dict] | None = None
_seen_at: Path | None = None
_flushed = 0.0
_said: dict[str, tuple[float, int]] = {}
_streak: dict[tuple[str, str], int] = {}


def path() -> Path:
    """Resolved per call: `OPENASSIST_VAULT_DIR` is set per instance and per test."""
    return vault_mod.vault_root().parent / "chosen-models.json"


def observed_path() -> Path:
    return vault_mod.vault_root().parent / "chosen-observed.json"


def _now_ms() -> int:
    return int(time.time() * 1000)


class RecordUnreadable(OSError):
    """The record could not be read and could not be moved aside either: nothing may write over it (the route answers 503)."""


def _say(state: str, message: str, *args) -> None:
    """ERROR once when `state` begins, then at most hourly with the count of repeats; `_settled` ends it, so its next start is said at once."""
    now = time.monotonic()
    at, quiet = _said.get(state, (None, 0))
    if at is not None and now - at < _SAY_EVERY_S:
        _said[state] = (at, quiet + 1)
        return
    _log.error(message + (f" ({quiet} more since it was last said)" if quiet else ""), *args)
    _said[state] = (now, 0)


def _settled(state: str) -> None:
    _said.pop(state, None)


def _trail(action: str, claims: set[tuple[tuple[str, str], str]]) -> None:
    """One trail row per `(pair, act)` claim gained (`chose`) or lost (`unchose`). A trail that cannot take a row is logged: the record stands."""
    for (slug, model), source in sorted(claims):
        if not _row(action, f"{slug}/{model}", source):
            return


def _row(action: str, at: str, outcome: str) -> bool:
    try:
        vault_mod.audit(action, TRAIL_MOUNT, at, outcome=outcome, by="hostd")
        return True
    except Exception as exc:                                                        # noqa: BLE001
        _log.error("chosen models: the custody trail did not take a row (%s)", type(exc).__name__)
        return False


def _claims(held: dict[tuple[str, str], dict[str, int]]) -> set[tuple[tuple[str, str], str]]:
    return {(pair, source) for pair, sources in held.items() for source in sources}


def _parse(raw: str) -> tuple[dict[tuple[str, str], dict[str, int]], bool, int, dict]:
    """The pairs, whether the first fill is still owed (`backfill_pending`), the last Models save's `seq`, and the switch's fields (`enforce`,
    `refilled_from`). ALL OR NOTHING: one bad row is a bad record."""
    data = json.loads(raw)
    out: dict[tuple[str, str], dict[str, int]] = {}
    for row in data["pairs"]:
        sources = {str(k): int(v) for k, v in row["sources"].items()}
        if not (isinstance(row["slug"], str) and row["slug"] and isinstance(row["model"], str) and row["model"] and sources):
            raise ValueError("a row with no slug, model or source")
        out[(row["slug"], row["model"])] = sources
    seq = data.get("replace_seq", 0)
    if not isinstance(seq, int) or isinstance(seq, bool):
        raise ValueError("replace_seq is not a whole number")
    flags = {"enforce": True} if data.get("enforce") is True else {}
    if isinstance(data.get("refilled_from"), str):
        flags["refilled_from"] = data["refilled_from"]
    return out, data.get("backfill_pending") is True, seq, flags


def _write(held: dict[tuple[str, str], dict[str, int]], *, pending: bool = False, seq: int = 0, was: dict | None = None,
           flags: dict | None = None) -> None:
    """Temp file, fsync, rename in the same directory, directory fsync (`core.util.atomic`): a process that dies mid-write leaves the previous
    record whole, never half of either."""
    overlay_mod.atomic_write(path(), {
        "schema_version": SCHEMA_VERSION,
        "_": "The (provider, model) pairs the owner chose, each with the acts that added it. Written by hostd alone (hostd/chosen.py).",
        **({"backfill_pending": True} if pending else {}),
        **({"replace_seq": seq} if seq else {}),
        **(flags or {}),
        "pairs": [{"slug": slug, "model": model, "sources": sources} for (slug, model), sources in sorted(held.items())]})
    before, after = _claims(was or {}), _claims(held)
    _trail("chose", after - before)
    _trail("unchose", before - after)


def _backfill() -> dict[tuple[str, str], dict[str, int]] | None:
    try:
        found = chosen_mod.routing_pairs(strict=True)
    except chosen_mod.RoutingUnreadable as exc:
        _say("fill owed", "chosen models: a routing file could not be read (%s); nothing filled, tried again on the next read", exc)
        return None
    _settled("fill owed")
    now = _now_ms()
    return {pair: {_BACKFILL: now} for pair in found}


def _set_aside(exc: Exception) -> str:
    """Move an unreadable record to `chosen-models.json.corrupt-<UTC date and time>-<ms>`, kept for the owner to read, say so at ERROR, and
    answer the kept file's name. The refill lacks the pins and tasks' models, so it carries no `enforce`: refusing is off until the owner
    turns it on again over the refilled list."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    aside = path().with_name(f"{path().name}.corrupt-{stamp}-{_now_ms() % 1000:03d}")
    try:
        path().replace(aside)
    except OSError:
        _say("unreadable", "chosen models: the record could not be read (%s) nor moved aside; it is left in place and nothing writes over it",
             type(exc).__name__)
        raise RecordUnreadable(f"the chosen-models record could not be read ({type(exc).__name__}) nor moved aside") from None
    _log.error("chosen models: the record could not be read (%s); moved to %s and filled again from the routing files; refusing is off",
               type(exc).__name__, aside.name)
    return aside.name


def _load() -> tuple[dict[tuple[str, str], dict[str, int]], bool, int, dict]:
    """`(record, fill still owed, last Models save's seq, switch fields)`, filling it on the first read. Under `_lock`. Raises
    `RecordUnreadable` when a bad record cannot be moved aside.

    A FILL THAT CANNOT READ THE ROUTING FILES IS OWED, NOT SKIPPED: an act that writes the record meanwhile (a pin) marks it `backfill_pending`,
    and each later read tries the fill again and adds what it finds. Only a Models save, which read the routing files itself, settles it."""
    aside = None
    try:
        held, pending, seq, flags = _parse(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        held, pending, seq, flags = {}, True, 0, dict(NEW_RECORD)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        aside = _set_aside(exc)
        held, pending, seq, flags = {}, True, 0, {"refilled_from": aside}
    _settled("unreadable")
    if not pending:
        return held, False, seq, flags
    filled = _backfill()
    if filled is None:
        if aside:
            _write(held, pending=True, flags=flags)                 # the kept file's name outlives a fill that must wait
        return held, True, seq, flags
    was = {pair: dict(sources) for pair, sources in held.items()}
    for pair, sources in filled.items():
        held.setdefault(pair, {}).update(sources)
    _write(held, seq=seq, was=was, flags=flags)
    _log.warning("chosen models: filled from the routing files with %d pair(s)", len(filled))
    return held, False, seq, flags


def _held() -> tuple[dict[tuple[str, str], dict[str, int]], dict]:
    """The record and the switch for a reader: one that cannot be read at all reads as empty and off, and is never written over."""
    try:
        held, _, _, flags = _load()
        return held, flags
    except RecordUnreadable:
        return {}, {}


def pairs() -> set[tuple[str, str]]:
    with _lock:
        return set(_held()[0])


def rows() -> list[dict]:
    """Every pair with the acts that added it, `{slug, model, sources: {act: ms}}`."""
    with _lock:
        return [{"slug": s, "model": m, "sources": dict(src)} for (s, m), src in sorted(_held()[0].items())]


def enforcing() -> bool:
    with _lock:
        return _held()[1].get("enforce") is True


def switch() -> dict:
    """`{enforce, refilled_from}` for the Models page: whether refusing is on, and the kept file of a record set aside since it was last on."""
    with _lock:
        flags = _held()[1]
    return {"enforce": flags.get("enforce") is True, "refilled_from": flags.get("refilled_from")}


def enforce(on: bool, roles: dict[str, list[tuple[str, str]]] | None = None) -> dict[str, list[tuple[str, str]]]:
    """Turn refusing on or off, and answer the roles that kept it off, each with its pairs not chosen (empty when it moved). On only when
    every role in `ROLES` answers from chosen pairs (`roles`, the console's resolution, checked against this record); turning on is the owner
    confirming the list, so it drops `refilled_from`. Off always moves. A trail row each time."""
    with _lock:
        held, pending, seq, flags = _load()
        if on:
            failing = {role: [p for p in (roles or {}).get(role, []) if not is_chosen(*p, set(held))] for role in ROLES}
            if failing := {role: found for role, found in failing.items() if found}:
                return failing
        _write(held, pending=pending, seq=seq, was=held,
               flags={"enforce": True} if on else {k: v for k, v in flags.items() if k != "enforce"})
    _row("refusing", "enforce", "on" if on else "off")
    _log.warning("chosen models: refusing models the owner did not choose is now %s", "on" if on else "off")
    return {}


def change(add: list[tuple[str, str]], remove: list[tuple[str, str]], *, source: str, replace: bool = False,
           seq: int | None = None) -> set[tuple[str, str]]:
    """Add pairs as `source`, drop pairs, and with `replace` first take `source` (and the first fill, which read the same files) off every
    pair, so a Models save leaves exactly what the settings name. One read and one write under one lock: a concurrent add is never lost.
    The console sends `replace` only with pairs it read strictly (`core.inference.chosen.settings_saved`), so it also settles an owed fill.
    A `replace` whose `seq` is not above the record's last is an older save arriving late: dropped, the record unchanged.
    Raises `RecordUnreadable` rather than write over a record it could not read, and whatever the write raised with the old record whole."""
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}")
    with _lock:
        held, pending, last, flags = _load()
        if replace and seq is not None:
            if seq <= last:
                _log.warning("chosen models: a Models save older than the last one arrived late (%d after %d); dropped", seq, last)
                return set(held)
            last = seq
        was = {pair: dict(sources) for pair, sources in held.items()}
        if replace:
            pending = False
            for sources in held.values():
                sources.pop(source, None)
                sources.pop(_BACKFILL, None)
        now = _now_ms()
        for pair in add:
            held.setdefault(pair, {})[source] = now
        for pair in remove:
            held.pop(pair, None)
        held = {pair: sources for pair, sources in held.items() if sources}
        _write(held, pending=pending, seq=last, was=was, flags=flags)
        return set(held)


def remove_slug(slug: str) -> int:
    """Drop every pair of one provider: what replacing its endpoint will do. How many went."""
    with _lock:
        held, pending, seq, flags = _load()
        kept = {pair: sources for pair, sources in held.items() if pair[0] != slug}
        if len(kept) != len(held):
            _write(kept, pending=pending, seq=seq, was=held, flags=flags)
        return len(held) - len(kept)


def is_chosen(slug: str, model: str, held: set[tuple[str, str]]) -> bool:
    """Exact, or a dated release of a chosen name."""
    return (slug, model) in held or any(s == slug and model.startswith(m) and _DATED.fullmatch(model[len(m):]) for s, m in held)


def said_role(raw: str | None) -> str:
    """The agent's `X-OA-Pick` as a label: printable ASCII only, at most 40 characters."""
    return _LABEL.sub("", raw or "")[:40]


def _load_seen() -> dict[str, dict]:
    try:
        data = json.loads(observed_path().read_text(encoding="utf-8"))
        return {row["key"]: row for row in data["rows"] if isinstance(row, dict) and isinstance(row.get("key"), str)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _counts() -> dict[str, dict]:
    """The observed rows of this instance's file, loaded once per path. Under `_lock`."""
    global _seen, _seen_at
    if _seen is None or _seen_at != observed_path():
        _seen, _seen_at = _load_seen(), observed_path()
    return _seen


def _flush() -> None:
    global _flushed
    overlay_mod.atomic_write(observed_path(), {"schema_version": SCHEMA_VERSION, "rows": list((_seen or {}).values())})
    _flushed = time.monotonic()


def observe(slug: str, model: str | None, *, said: str = "", bearer: str = "") -> str:
    """Count one forwarded call and answer its outcome: `REFUSED` for a `turn` bearer's call not chosen while refusing is on. `said` is the
    agent's `X-OA-Pick` (`<role>` or `<role>:auto`): it names the row, picks between the two `would refuse` labels and finds reader calls
    for the breaker, never whether the call is chosen."""
    label = said_role(said)
    with _lock:
        held, flags = _held()
    if model is None:
        outcome = NO_MODEL
    elif is_chosen(slug, model, set(held)):
        outcome = CHOSEN
    else:
        outcome = SAID_AUTO if label.endswith(":auto") else UNCHOSEN
    if outcome != CHOSEN and bearer == "turn" and flags.get("enforce") is True:
        outcome = REFUSED
    name = (model or "")[:200]
    now = _now_ms()
    with _lock:
        seen = _counts()
        key = json.dumps([slug, name, label, outcome, bearer])
        new = key not in seen
        # THE CAP COUNTS KINDS OF CALL: the same call under the other bearer keeps a row of its own beside the first, so rows stay under twice the cap.
        if new and len(seen) >= OBSERVED_MAX and not any(row.get("slug") == slug and row.get("model") == name and row.get("said_role") == label
                                                         and row.get("outcome") == outcome for row in seen.values()):
            key, new = "other", "other" not in seen
        row = seen.setdefault(key, {"key": key, "count": 0, "first_ms": now} | (
            {} if key == "other" else {"slug": slug, "model": name, "said_role": label, "outcome": outcome, "bearer": bearer}))
        row["count"] += 1
        row["last_ms"] = now
        tripped = label.split(":")[0] == "reader" and _breaker((slug, name), outcome)
        if tripped:
            row["breaker_ms"] = now
        if new or tripped or time.monotonic() - _flushed >= _FLUSH_S:
            try:
                _flush()
            except OSError as exc:
                _log.error("chosen models: the observed counts could not be written (%s)", type(exc).__name__)
    line = json.dumps({"slug": slug, "model": name, "said_role": label or None, "bearer": bearer or None, "outcome": outcome})
    _log.log(logging.INFO if outcome == CHOSEN else logging.WARNING, "chosen models: %s", line)
    return outcome


def _breaker(pair: tuple[str, str], outcome: str) -> bool:
    """A reader call: True on the `BREAKER`th refusal in a row for `pair`; a chosen reader call starts every count again. Under `_lock`."""
    if outcome == CHOSEN:
        _streak.clear()
    elif outcome == REFUSED:
        _streak[pair] = _streak.get(pair, 0) + 1
        return _streak[pair] == BREAKER
    return False


def observed() -> list[dict]:
    """The observed rows, `{slug, model, said_role, outcome, bearer, count, first_ms, last_ms}` and `breaker_ms` on a row whose pair the
    reader breaker marked, and an `other` row past `OBSERVED_MAX`. `bearer` (`turn` or `full`) says whether refusing would apply to the call."""
    with _lock:
        return [{k: v for k, v in row.items() if k != "key"} | ({"other": True} if row["key"] == "other" else {})
                for row in _counts().values()]
