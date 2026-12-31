"""Which `(provider, model)` pairs the owner chose, as the console tells the vault (observe only for now).

`routing_pairs` reads only the two routing files; `owner_chose` hands pairs to the vault on an owner act, and `mirror` copies the vault's
answer to the policy volume, which the console alone writes, for `held` and `refusing` (what `auto` may pick, `autos`). Never from the
model cache or `/data`: both are on the agent-writable state volume."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from core import datadir
from core.clients import hostd as hostd_client
from core.config import roles as roles_mod
from core.config import routing as dial_mod
from core.inference.embeddings import DEFAULT_EMBED_MODEL
from core.util import jsonstate

__all__ = ["Pair", "ROLE_KEYS", "is_chosen", "MIRROR", "RoutingUnreadable", "routing_pairs", "pair_of", "owner_chose", "settings_saved", "mirror", "held",
           "refusing"]

#: The console's copy of the vault's pairs, on the policy volume (`datadir.policy_dir`): the agent reads it and cannot write it.
MIRROR = "chosen-pairs.json"

_log = logging.getLogger(__name__)

_seq_lock = threading.Lock()
_last_seq = 0

Pair = tuple[str, str]

#: What a read of a file that is not there answers, as against a file that holds `null`.
_ABSENT = object()

#: The `models.*` values that are markers, not a model: "this machine's model" and "the chat chain" stand for pairs named elsewhere.
_MARKERS = frozenset({roles_mod.ON_THIS_MACHINE, roles_mod.FOLLOWS_CHAT})


def pair_of(value: object) -> Pair | None:
    """`<slug>/<model>` as a pair, or None for anything else (a marker, `auto`, a stray value a hand edit left)."""
    said = value.strip() if isinstance(value, str) else ""
    slug, _, model = said.partition("/")
    return (slug, model) if said not in _MARKERS and slug and model and model != "*" else None


#: The `models.*` keys that name a model a role runs on. Nothing else in the files counts (a legacy `light` list the upgrade drops included).
ROLE_KEYS = ("chain", "background", "reader_class", "utility", "summariser", "reviewer")


#: A provider's dated release of a chosen name (`claude-sonnet-4-5-20250929`, `gpt-4o-2024-08-06`) is the same choice.
_DATED = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})")


def is_chosen(slug: str, model: str, held: set[Pair]) -> bool:
    """Exact, or a dated release of a chosen name: the vault's rule (`hostd/chosen.py`) and the health check's."""
    return (slug, model) in held or any(s == slug and model.startswith(m) and _DATED.fullmatch(model[len(m):]) for s, m in held)


class RoutingUnreadable(ValueError):
    """A routing file exists and could not be read: `routing_pairs(strict=True)` says so rather than answering a smaller set. `path` is the
    file (the overlay when a merged role is misshapen: the shipped file is the code's)."""

    def __init__(self, message: str, path: object) -> None:
        super().__init__(message)
        self.path = str(path)


def routing_pairs(*, strict: bool = False) -> set[Pair]:
    """Every pair the routing files name for a role (`ROLE_KEYS`), and the embedder while it is on.

    A missing file, `models` key or role is nothing. With `strict` (every read that replaces what the vault
    holds), a non-JSON or misshapen file (`null` included) raises `RoutingUnreadable`."""
    merged: dict = {}
    for path in (dial_mod.config_path(), dial_mod.overlay_path()):
        try:
            loaded = jsonstate.view(path, _ABSENT)          # shared with every reader: only read below
        except (OSError, ValueError) as exc:
            if strict:
                raise RoutingUnreadable(f"{path.name}: {type(exc).__name__}", path) from None
            continue
        if loaded is _ABSENT:
            continue
        if not isinstance(loaded, dict) or not isinstance(loaded.get("models", {}), dict):
            if strict:
                raise RoutingUnreadable(f"{path.name}: not a routing table", path)
            continue
        # THE ROUTER'S OWN UPGRADE (`routing.upgraded`): a pre-upgrade `light` chain on this machine runs as `background`, so it is named here.
        merged.update(dial_mod.upgraded(loaded))
    models = merged.get("models") if isinstance(merged.get("models"), dict) else {}
    out: set[Pair] = set()
    for key in ROLE_KEYS:
        value = models.get(key)
        items = value if isinstance(value, list) else [value]
        if strict and key in models and not all(isinstance(item, str) for item in items):
            raise RoutingUnreadable(f"models.{key}: not a model name", dial_mod.overlay_path())
        for item in items:
            if (pair := pair_of(item)) is not None:
                out.add(pair)
    if strict and "embedder" in models and not isinstance(models["embedder"], str):
        raise RoutingUnreadable("models.embedder: not a model name", dial_mod.overlay_path())
    if models.get("embedder_on") is not False:
        named = str(models.get("embedder") or "").strip().removeprefix(f"{roles_mod.LOCAL_PROVIDER_SLUG}/")
        out.add((roles_mod.LOCAL_PROVIDER_SLUG, named or DEFAULT_EMBED_MODEL))
    return out


def _next_seq() -> int:
    """A number above every one this console handed out: a Models save's place in line, taken BEFORE the routing files are read."""
    global _last_seq
    with _seq_lock:
        _last_seq = max(time.time_ns(), _last_seq + 1)
        return _last_seq


def settings_saved() -> bool:
    """After a Models save, hand the vault exactly the pairs the settings now name (`replace`), stamped with `_next_seq` so a slower,
    older save cannot land over it. Whether the vault took them: an unreadable routing file changes nothing and is logged at WARNING."""
    seq = _next_seq()
    try:
        found = routing_pairs(strict=True)
    except RoutingUnreadable as exc:
        _log.warning("chosen models: a routing file could not be read (%s); the vault's record was left as it was", exc)
        return False
    return owner_chose(found, source="settings", replace=True, seq=seq)


def owner_chose(pairs: Iterable[Pair | None], *, source: str, replace: bool = False, seq: int | None = None) -> bool:
    """Tell the vault the owner chose these pairs by `source` (`hostd/chosen.SOURCES`), and `mirror` its answer.
    Only from an owner act the agent cannot drive. Never raises: a failed record must not cost the act. Whether the vault took them."""
    wanted = sorted({pair for pair in pairs if pair})
    if not wanted and not replace:
        return True
    try:
        answer = hostd_client.models_chosen_add(wanted, source=source, replace=replace, seq=seq)
    except Exception as exc:                                            # noqa: BLE001
        _log.warning("chosen models: the vault did not take %d pair(s) from %s: %s", len(wanted), source, type(exc).__name__)
        return False
    if isinstance(getattr(answer, "pairs", None), list):
        mirror(answer.pairs, enforce=answer.enforce)
    return True


def _mirror_path() -> Path:
    return datadir.policy_dir() / MIRROR


def _mirror() -> jsonstate.JsonState:
    return jsonstate.JsonState(_mirror_path, newline=True)


def mirror(rows: Iterable[dict], *, enforce: bool = True) -> None:
    """Copy the vault's pairs (`GET /v1/models/chosen`'s rows) and its `enforce` where the agent reads them. Never raises: logged."""
    pairs = sorted({(row["slug"], row["model"]) for row in rows
                    if isinstance(row, dict) and isinstance(row.get("slug"), str) and isinstance(row.get("model"), str)})
    try:
        _mirror().write({"schema_version": 1, "pairs": [list(pair) for pair in pairs], "enforce": bool(enforce)})
    except OSError as exc:
        _log.warning("chosen models: the copy for the agent could not be written (%s)", type(exc).__name__)


def held() -> set[Pair]:
    """The pairs the owner chose, as the vault last told the console (`mirror`); before it has, what the routing files name."""
    try:
        data = jsonstate.view(_mirror_path(), _ABSENT)
        if data is not _ABSENT:
            return {(slug, model) for slug, model in data["pairs"] if isinstance(slug, str) and isinstance(model, str)}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _log.warning("chosen models: the copy for the agent could not be read (%s); the routing files stand for it", type(exc).__name__)
    return routing_pairs()


def refusing() -> bool:
    """Whether the vault refuses a pair not chosen, as it last told the console (`mirror`). Until it has, or when the copy cannot be read
    or predates `enforce`, True: a new install refuses (`hostd/chosen.NEW_RECORD`), and assuming so only narrows what `auto` picks."""
    try:
        data = jsonstate.view(_mirror_path())
    except (OSError, ValueError):
        return True
    return not (isinstance(data, dict) and data.get("enforce") is False)
