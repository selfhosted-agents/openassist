"""The closed plan: what the trusted side accepts from a curation ask, and nothing else.

A model's answer is parsed as JSON and checked against a schema naming every key; nothing is
interpreted. A plan that is not an object, or has an unknown key or a non-list, is refused whole. One
bad item is replaced by an empty void item, which its loop books as dropped, so one bad item does not
cost the day. Run by `ClientAsker` before any loop reads the plan; bounds come from `caps`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

__all__ = ["Bounds", "KINDS", "LEAD", "UNUSABLE", "call_failed", "check", "parse_json_object",
           "usable_list"]

#: The asks, and the words a refusal leads with. `analyst`'s items name evidence row ids.
KINDS = ("extract", "curate", "consolidate", "analyst", "prefs", "keys")
LEAD = {"extract": "nothing extracted", "curate": "nothing curated",
        "consolidate": "nothing consolidated", "analyst": "no model finding",
        "prefs": "no preference found", "keys": "no keys written"}

#: What a run says when the model answered with something that is not the JSON asked for.
UNUSABLE = {"extract": "nothing extracted: the model's answer was not usable JSON",
            "curate": "nothing curated: the model's answer was not usable JSON",
            "consolidate": "nothing curated: the model's answer was not usable JSON",
            "analyst": "no model finding: the model's answer was not usable JSON",
            "prefs": "no preference found: the model's answer was not usable JSON",
            "keys": "no keys written: the model's answer was not usable JSON"}


def call_failed(lead: str, exc: BaseException) -> str:
    """`<lead>: the model call did not complete (<Type>: <first line>)`, capped against long error bodies."""
    said = (str(exc).strip().splitlines() or [""])[0][:200]
    return f"{lead}: the model call did not complete ({type(exc).__name__}: {said})"


#: An id the loops look up: `D`, `M`, `L` or `C`, then ASCII digits (`fullmatch`, so no trailing newline).
_ID = re.compile(r"[DMLC][0-9]+")
#: An analyst evidence id (`decisions:20261016:42`, `job_runs:17`): the characters `analyst_rules._safe` keeps.
_ROW_ID = re.compile(r"[A-Za-z0-9_.:@/-]+")
_TIERS = ("critical", "warning", "note")


@dataclass(frozen=True)
class Bounds:
    """The text bounds from `caps` (`claim_chars`, also a name's; `quote_chars`; `id_chars`)."""

    claim_chars: int
    quote_chars: int
    id_chars: int


class _Refused(Exception):
    """Internal: carries the reason a plan was not accepted."""


def _text(value: object, where: str, limit: int, *, required: bool = False) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise _Refused(f"{where} must be text")
    if len(value) > limit:
        raise _Refused(f"{where} is {len(value)} characters, over the {limit} allowed")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _Refused(f"{where} holds a character that cannot be written as UTF-8") from None
    return value


def _id(value: object, where: str, limit: int) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None or len(value) > limit:
        raise _Refused(f"{where} is not an id like D1, M2 or L3 (at most {limit} characters)")
    return value


def _closed(item: object, where: str, keys: tuple[str, ...]) -> dict:
    if not isinstance(item, dict):
        raise _Refused(f"{where} must be an object")
    for key in item:
        if key not in keys:
            raise _Refused(f"{where} has a key the schema does not name: {str(key)[:40]!r}")
    return item


def _items(plan: dict, key: str) -> list:
    value = plan.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise _Refused(f"{key} must be a list")
    return value


def _voided(build, void):
    """`build()`, or `void` when the item is wrong; no reason is kept, as it would carry the model's text."""
    try:
        return build()
    except _Refused:
        return dict(void) if isinstance(void, dict) else void


_VOID_CLAIM = {"claim": "", "quote": "", "message": ""}
#: The most further quotes an extracted claim may lean on: a fact told over one owner message and two more (`extract.quotes`).
ALSO_MAX = 2
_VOID_PROMOTE = {"from": "", "claim": "", "quote": "", "person": ""}
_VOID_SUPERSEDE = {"memory": "", "by": ""}
_VOID_MERGE = {"lines": [], "claim": ""}


def _extract(plan: dict, bounds: Bounds) -> dict:
    out = []
    for i, item in enumerate(_items(plan, "claims")):
        where = f"claims[{i}]"

        def build(item=item, where=where):
            item = _closed(item, where, ("claim", "quote", "message", "also"))
            also = item.get("also")
            if also is not None and (not isinstance(also, list) or len(also) > ALSO_MAX):
                raise _Refused(f"{where}.also must be a list of at most {ALSO_MAX}")
            more = []
            for j, one in enumerate(also or []):
                one = _closed(one, f"{where}.also[{j}]", ("quote", "message"))
                more.append({"quote": _text(one.get("quote"), f"{where}.also[{j}].quote", bounds.quote_chars, required=True),
                             "message": _id(one.get("message"), f"{where}.also[{j}].message", bounds.id_chars)})
            return {"claim": _text(item.get("claim"), f"{where}.claim", bounds.claim_chars),
                    "quote": _text(item.get("quote"), f"{where}.quote", bounds.quote_chars),
                    "message": _id(item.get("message"), f"{where}.message", bounds.id_chars),
                    **({"also": more} if more else {})}
        out.append(_voided(build, _VOID_CLAIM))
    return {"claims": out}


def _curate(plan: dict, bounds: Bounds) -> dict:
    promote = []
    for i, item in enumerate(_items(plan, "promote")):
        where = f"promote[{i}]"

        def build(item=item, where=where):
            item = _closed(item, where, ("from", "claim", "quote", "person", "area"))
            area = _text(item.get("area"), f"{where}.area", bounds.claim_chars)
            return {**({"area": area} if area else {}),
                    "from": _id(item.get("from"), f"{where}.from", bounds.id_chars),
                    "claim": _text(item.get("claim"), f"{where}.claim", bounds.claim_chars),
                    "quote": _text(item.get("quote"), f"{where}.quote", bounds.quote_chars),
                    "person": _text(item.get("person"), f"{where}.person", bounds.claim_chars)}
        promote.append(_voided(build, _VOID_PROMOTE))
    supersede = []
    for i, item in enumerate(_items(plan, "supersede")):
        where = f"supersede[{i}]"

        def build(item=item, where=where):
            item = _closed(item, where, ("memory", "by"))
            return {"memory": _id(item.get("memory"), f"{where}.memory", bounds.id_chars),
                    "by": _id(item.get("by"), f"{where}.by", bounds.id_chars)}
        supersede.append(_voided(build, _VOID_SUPERSEDE))
    return {"promote": promote, "supersede": supersede}


def _consolidate(plan: dict, bounds: Bounds) -> dict:
    merge = []
    for i, item in enumerate(_items(plan, "merge")):
        where = f"merge[{i}]"

        def build(item=item, where=where):
            item = _closed(item, where, ("lines", "claim"))
            lines = item.get("lines")
            if not isinstance(lines, list):
                raise _Refused(f"{where}.lines must be a list")
            return {"lines": [_id(ref, f"{where}.lines[{j}]", bounds.id_chars)
                              for j, ref in enumerate(lines)],
                    "claim": _text(item.get("claim"), f"{where}.claim", bounds.claim_chars)}
        merge.append(_voided(build, _VOID_MERGE))
    supersede = []
    for i, ref in enumerate(_items(plan, "supersede")):
        where = f"supersede[{i}]"

        def build(ref=ref, where=where):
            line = _closed(ref, where, ("line",)).get("line") if isinstance(ref, dict) else ref
            return _id(line, where, bounds.id_chars)
        supersede.append(_voided(build, ""))
    return {"merge": merge, "supersede": supersede}


_VOID_FINDING = {"what": "", "evidence": [], "tier": "", "suggested_action": ""}


def _analyst(plan: dict, bounds: Bounds) -> dict:
    out = []
    for i, item in enumerate(_items(plan, "findings")):
        where = f"findings[{i}]"

        def build(item=item, where=where):
            item = _closed(item, where, tuple(_VOID_FINDING))
            ids = item.get("evidence")
            if not isinstance(ids, list) or not all(
                    isinstance(e, str) and _ROW_ID.fullmatch(e) and len(e) <= bounds.claim_chars for e in ids):
                raise _Refused(f"{where}.evidence must be a list of row ids")
            if item.get("tier") not in _TIERS:
                raise _Refused(f"{where}.tier must be one of {', '.join(_TIERS)}")
            return {"what": _text(item.get("what"), f"{where}.what", bounds.claim_chars),
                    "evidence": list(ids), "tier": item["tier"],
                    "suggested_action": _text(item.get("suggested_action"), f"{where}.suggested_action",
                                              bounds.claim_chars)}
        out.append(_voided(build, _VOID_FINDING))
    return {"findings": out}


_VOID_PREFERENCE = {"rule": "", "quote": "", "message": ""}
_VOID_KEYS = {"claim": "", "keys": []}
#: The most keys one claim may carry in a plan; `core.memory.app.keys.MAX_KEYS` keeps fewer.
_KEYS_PER_ITEM = 8


def _prefs(plan: dict, bounds: Bounds) -> dict:
    out = []
    for i, item in enumerate(_items(plan, "preferences")):
        where = f"preferences[{i}]"

        def build(item=item, where=where):
            item = _closed(item, where, ("rule", "quote", "message"))
            return {"rule": _text(item.get("rule"), f"{where}.rule", bounds.claim_chars),
                    "quote": _text(item.get("quote"), f"{where}.quote", bounds.quote_chars),
                    "message": _id(item.get("message"), f"{where}.message", bounds.id_chars)}
        out.append(_voided(build, _VOID_PREFERENCE))
    return {"preferences": out}


def _keys(plan: dict, bounds: Bounds) -> dict:
    out = []
    for i, item in enumerate(_items(plan, "keys")):
        where = f"keys[{i}]"

        def build(item=item, where=where):
            item = _closed(item, where, ("claim", "keys"))
            keys = item.get("keys")
            if not isinstance(keys, list) or len(keys) > _KEYS_PER_ITEM:
                raise _Refused(f"{where}.keys must be a list of at most {_KEYS_PER_ITEM}")
            return {"claim": _id(item.get("claim"), f"{where}.claim", bounds.id_chars),
                    "keys": [_text(k, f"{where}.keys[{j}]", bounds.claim_chars, required=True)
                             for j, k in enumerate(keys)]}
        out.append(_voided(build, _VOID_KEYS))
    return {"keys": out}


_SHAPES = {
    "extract": (("claims",), _extract),
    "curate": (("promote", "supersede"), _curate),
    "consolidate": (("merge", "supersede"), _consolidate),
    "analyst": (("findings",), _analyst),
    "prefs": (("preferences",), _prefs),
    "keys": (("keys",), _keys),
}


def check(kind: str, plan: object, bounds: Bounds) -> tuple[dict | None, str]:
    """`(normalised plan, "")`, or `(None, why)`; items are exact or void. Never raises on a model's content."""
    lead = LEAD.get(kind)
    if lead is None or kind not in _SHAPES:
        return None, f"unknown ask kind {str(kind)[:40]!r}"
    keys, build = _SHAPES[kind]
    try:
        if not isinstance(plan, dict):
            raise _Refused("the plan must be an object")
        _closed(plan, "the plan", keys)
        return build(plan, bounds), ""
    except _Refused as refusal:
        return None, f"{lead}: the plan was refused ({refusal})"


# ---- the model's text as an object (`curate` re-exports these names) ----

#: A ```json or bare ``` fence around the answer, which some local models add.
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def _balanced_objects(text: str):
    """Each balanced top-level `{...}` run in `text`, in order.

    Quoted braces are skipped and each run ends at its own closing brace. Every `{` gets a turn (the first
    may be prose), except one inside a run already tried: a truncated answer must read as unfinished."""
    resume = 0
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        if start < resume:
            continue
        resume = len(text)
        depth = 0
        in_string = False
        escaped = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    resume = i + 1
                    yield text[start:i + 1]
                    break


def parse_json_object(text: str) -> dict | None:
    """The answer as one JSON object: the text, a ```json fence, then each balanced run; `None` if none is one."""
    text = (text or "").strip()
    candidates = [text]
    fence = _FENCE.search(text)
    if fence:
        candidates.append(fence.group(1).strip())
    candidates.extend(_balanced_objects(text))
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def usable_list(value: object) -> list | None:
    """`value` as a list, `[]` when absent, `None` when present but not a list (a string would iterate as characters)."""
    if value is None:
        return []
    return value if isinstance(value, list) else None
