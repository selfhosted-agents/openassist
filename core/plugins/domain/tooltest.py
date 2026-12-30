"""The owner's Test of one plugin tool, from its page, with no model: which tools, the argument form, and the check.

Only a read at Allow (sealed read, not destructive, Allow): exactly the tools a model may run with no card;
`refusal` names why for the rest. The read goes through the space-watch path and the sentinel decides it.

The form's words are the product's: a property is a typed field only with an identifier name (`NAME`) within
the bounds; otherwise one JSON box. `checked_args` refuses undeclared, missing or ill-typed arguments; the
server validates again.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.plugins.domain.accountarg import without_account
from core.plugins.domain.effects import label
from core.plugins.domain.settings import Posture
from core.plugins.domain.stored import Plugin
from core.plugins.domain.workload_spec import Direction

__all__ = ["ARGS_BYTES", "CHOICES_MAX", "CHOICE_CHARS", "INPUT_KINDS", "INPUTS_MAX", "Input", "NAME", "OUTLINE_CHARS", "OUTLINE_FIELDS", "OUTLINE_ROWS",
           "checked_args", "inputs", "outline", "refusal", "schema_of"]

#: The most an owner's arguments may be, as JSON: a test is a few typed values, not a payload.
ARGS_BYTES = 8192
#: The field kinds the form draws. `json` takes any JSON value, typed as text.
INPUT_KINDS = ("string", "number", "integer", "boolean", "json")
#: The most fields a form draws: a schema with more is the single JSON box.
INPUTS_MAX = 24
#: An argument name the form may draw as a label: an identifier, never a sentence.
NAME = re.compile(r"[A-Za-z0-9_.-]{1,40}")
#: The most choices a field lists, and the longest a choice may be; past either the schema is the single JSON box.
CHOICES_MAX, CHOICE_CHARS = 20, 40
#: Bounds of an answer's outline: the first rows, first plain fields, and cut names and values.
OUTLINE_ROWS, OUTLINE_FIELDS, OUTLINE_CHARS = 8, 4, 120


@dataclass(frozen=True)
class Input:
    name: str
    kind: str
    required: bool
    #: The values a `string`, `number` or `integer` field may hold, when the schema lists them; empty for any.
    choices: tuple[Any, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "required": self.required, **({"choices": list(self.choices)} if self.choices else {})}


def refusal(plugin: Plugin, tool: str) -> str | None:
    """Why `tool` has no Test, in the owner's words, or None when it is a sealed, non-destructive read at Allow."""
    if tool not in plugin.spec.tools:
        return f"{tool} is not one of the tools you accepted for {plugin.spec.identity.name}."
    direction = dict(plugin.spec.directions or ()).get(tool)
    if direction is not Direction.READ:
        how = {Direction.WRITE: "it changes something", Direction.SEND: "it can carry content out"}.get(direction, "it is not labelled a read")  # type: ignore[arg-type]
        return f"Only a read can be tested, and {tool} is not one: {how}."
    if any(label(advertised) == "destructive" for advertised in plugin.tools if advertised.get("name") == tool):
        return f"The connector labels {tool} destructive, so it has no Test even though it is sealed as a read."
    position = dict(plugin.settings.tools).get(tool)
    if position is not Posture.ALLOW:
        word = "Ask" if position is Posture.ASK else "Off"
        return f"{tool} is set to {word}. Only a read set to Allow can be tested: a test never stands in for the card an Ask would show."
    return None


def schema_of(plugin: Plugin, tool: str) -> Mapping[str, Any]:
    """The tool's advertised `inputSchema` without the room-filled account argument; an empty object schema otherwise."""
    for advertised in plugin.tools:
        if advertised.get("name") == tool:
            schema = advertised.get("inputSchema")
            if isinstance(schema, Mapping):
                return without_account(schema)
    return {"type": "object", "properties": {}}


def _kind(prop: object) -> str:
    kind = prop.get("type") if isinstance(prop, Mapping) else None
    return kind if isinstance(kind, str) and kind in INPUT_KINDS[:4] else "json"


def _choices(prop: object, kind: str) -> tuple[Any, ...] | None:
    """The values a field may hold (empty for any), or None for a list past the bounds."""
    listed = prop.get("enum") if isinstance(prop, Mapping) else None
    if kind not in ("string", "number", "integer") or not isinstance(listed, list):
        return ()
    if len(listed) > CHOICES_MAX or any(isinstance(value, str) and len(value) > CHOICE_CHARS for value in listed):
        return None
    return tuple(value for value in listed if _fits(kind, value))


def _required(schema: Mapping[str, Any]) -> set[str]:
    named = schema.get("required")
    return {str(name) for name in named} if isinstance(named, list) else set()


def inputs(schema: Mapping[str, Any]) -> tuple[Input, ...] | None:
    """The form's fields, one per declared property in the schema's order; None for the single JSON box (see the module)."""
    props = schema.get("properties")
    props = props if isinstance(props, Mapping) else {}
    required = _required(schema)
    if len(props) > INPUTS_MAX or not all(NAME.fullmatch(str(name)) for name in (*props, *required)):
        return None
    out = []
    for name, prop in props.items():
        kind = _kind(prop)
        if (choices := _choices(prop, kind)) is None:
            return None
        out.append(Input(str(name), kind, str(name) in required, choices))
    return tuple(out)


def _said(name: str) -> str:
    """`_named`, to begin a sentence."""
    named = _named(name)
    return named[0].upper() + named[1:]


def _named(name: str) -> str:
    """An argument as an error sentence may name it: "argument `limit`" for an identifier, and no name at all for anything else."""
    return f"argument `{name}`" if NAME.fullmatch(name) else "an argument whose name is not a plain identifier"


def _fits(kind: str, value: Any) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return kind == "number" or isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def checked_args(schema: Mapping[str, Any], args: object) -> dict[str, Any]:
    """`args` held to the tool's schema, or `ValueError` with the owner's sentence."""
    if not isinstance(args, Mapping):
        raise ValueError("The arguments are an object of field names and values.")
    try:
        size = len(json.dumps(args, ensure_ascii=False, allow_nan=False).encode())
    except (TypeError, ValueError):
        raise ValueError("The arguments are not JSON.") from None
    if size > ARGS_BYTES:
        raise ValueError(f"The arguments are {size} bytes; a test takes at most {ARGS_BYTES}.")
    props = schema.get("properties")
    props = props if isinstance(props, Mapping) else {}
    closed = bool(props) or schema.get("additionalProperties") is False
    for name in args:
        if closed and name not in props:
            raise ValueError(f"{_said(str(name))} is not one this tool declares.")
    for name in sorted(_required(schema)):
        if name not in args:
            raise ValueError(f"{_said(name)} is required.")
    for name, prop in props.items():
        if name in args:
            kind = _kind(prop)
            _check(Input(str(name), kind, False, _choices(prop, kind) or ()), args[name])
    return dict(args)


def _check(field: Input, value: Any) -> None:
    if field.kind != "json" and not _fits(field.kind, value):
        raise ValueError(f"{_said(field.name)} is {'an' if field.kind == 'integer' else 'a'} {field.kind}.")
    if field.choices and value not in field.choices:
        raise ValueError(f"{_said(field.name)} is one of the values the tool lists.")


def _said_as(value: Any) -> str:
    """One value of an outline as it reads: a string as it is, a list as how many items it holds, an object as `{…}`, anything else as JSON."""
    if isinstance(value, str):
        text = value
    elif isinstance(value, list):
        text = f"{len(value)} item{'' if len(value) == 1 else 's'}"
    elif isinstance(value, Mapping):
        text = "{…}"
    else:
        text = json.dumps(value)
    return text if len(text) <= OUTLINE_CHARS else f"{text[:OUTLINE_CHARS - 1]}…"


def _pairs(item: Any, most: int) -> list[list[str]]:
    """An item's first `most` fields as `[name, value]`, the plain ones (a string, a number, a yes or no) first; a value that is not an object is one pair with no name."""
    if not isinstance(item, Mapping):
        return [["", _said_as(item)]]
    plain = [(k, v) for k, v in item.items() if not isinstance(v, (list, Mapping))]
    nested = [(k, v) for k, v in item.items() if isinstance(v, (list, Mapping))]
    return [[_said_as(str(k)), _said_as(v)] for k, v in [*plain, *nested][:most]]


def outline(data: Mapping[str, Any]) -> dict[str, Any] | None:
    """A tool's answer as a person reads it: a list's `count` and first `rows`, or an object's `fields`; None for words.

    A one-field object holding a list is that list. Bounded by `OUTLINE_*`."""
    value: Any = data
    if set(data) == {"text"} and isinstance(data["text"], str):
        try:
            value = json.loads(data["text"])
        except ValueError:
            return None
    if isinstance(value, Mapping) and len(value) == 1 and isinstance(only := next(iter(value.values())), list):
        value = only
    if isinstance(value, list):
        return {"count": len(value), "rows": [_pairs(item, OUTLINE_FIELDS) for item in value[:OUTLINE_ROWS]]}
    if isinstance(value, Mapping) and value:
        return {"fields": _pairs(value, OUTLINE_FIELDS * 4), "more": max(0, len(value) - OUTLINE_FIELDS * 4)}
    return None
