"""What each enrolled provider last said it can run: a cache that decides nothing.

The settings registry validates `models.chain` against it offline. A name here does not make a model
callable. `owner_windows` outranks a published window. Every write rewrites the file under `_locked`."""

from __future__ import annotations

import time
from pathlib import Path

from core import datadir
from core.util import jsonstate

__all__ = ["path", "remember", "models_for", "all_models", "forget",
           "cache_the_listing", "refresh_models", "window_for", "remember_ceiling",
           "ceiling_for", "unavailable_for", "owner_window_for", "set_owner_window",
           "OWNER_WINDOW_MIN", "OWNER_WINDOW_MAX"]

SCHEMA_VERSION = 1

#: Most names cached per provider: a legibility bound, not a security one.
MAX_PER_PROVIDER = 500

#: What an owner may write as a model's window: under the floor a turn could not hold its tools and an answer, over the ceiling no model here is held.
OWNER_WINDOW_MIN, OWNER_WINDOW_MAX = 4_096, 10_000_000


def path(data_root: Path | None = None) -> Path:
    """`<data root>/provider-models.json`, resolved per call rather than at import."""
    return (data_root or datadir.data_root()) / "provider-models.json"


def _state(data_root: Path | None = None) -> jsonstate.JsonState:
    return jsonstate.JsonState(lambda: path(data_root), indent=2, newline=True)


def _locked(data_root: Path | None = None):
    """The file's one writer at a time, across threads and processes: a write is a read of the whole and a write of the whole, so two at once lose the first one's change."""
    return _state(data_root).locked()


def _write(data: dict, data_root: Path | None = None) -> None:
    _state(data_root).write(data)


def _read(data_root: Path | None = None) -> dict:
    """The cache as the file holds it, SHARED with every other reader (a caller copies what it changes). An unreadable cache is an EMPTY cache:
    unlike `hoststore`, which gates where content goes and so must refuse everything, the worst case here is a picker with fewer names."""
    try:
        data = jsonstate.view(path(data_root))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("providers"), dict):
        return {"schema_version": SCHEMA_VERSION, "providers": {}}
    return data


def remember(slug: str, models: list[str] | tuple[str, ...],
             windows: dict[str, int] | None = None,
             data_root: Path | None = None, *,
             unavailable: dict[str, str] | None = None) -> tuple[str, ...]:
    """Record what this provider just said and return it; replaces, so a dropped model stops being offered.
    `windows` is `{model: context_length}`; `unavailable` is `{model: reason}` (still listed)."""
    names = sorted({str(m).strip() for m in models if str(m).strip()})[:MAX_PER_PROVIDER]
    kept = {n: int(w) for n, w in (windows or {}).items()
            if n in names and isinstance(w, int) and w > 0}
    with _locked(data_root):
        data = _read(data_root)
        providers = dict(data.get("providers") or {})
        # A ceiling measures the model, not the listing, so a fresh listing carries it forward (`remember_ceiling`). So does the owner's window (`set_owner_window`).
        ceilings = {n: c for n, c in ((providers.get(slug) or {}).get("ceilings") or {}).items()
                    if n in names and isinstance(c, int) and c > 0}
        mine = {n: w for n, w in _owner_windows(providers.get(slug)).items() if n in names and isinstance(w, int) and not isinstance(w, bool) and w > 0}
        down = {n: str(why)[:80] for n, why in (unavailable or {}).items() if n in names}
        providers[slug] = {"models": names, "windows": kept, "ceilings": ceilings, "owner_windows": mine, "unavailable": down,
                           "fetched_ms": int(time.time() * 1000)}
        _write({"schema_version": SCHEMA_VERSION,
                "_": ("What each provider last said it can run, cached so the model-role pickers "
                      "have names to offer without a network call. A CACHE: nothing here decides "
                      "whether a call is allowed — core/security/admission does that, and a name "
                      "in this file that the endpoint has retired simply fails at call time with "
                      "the provider's own error."),
                "providers": providers}, data_root)
    return tuple(names)


def cache_the_listing(slug: str, answer, *, keep_a_full_list: bool = False) -> int:
    """Remember what an endpoint said it serves; returns the count. `answer` is unchecked. `keep_a_full_list`
    is for unattended callers, so a degenerate 200 cannot empty a full picker.
    """
    rows = [m for m in ((answer or {}).get("models") or []) if m.get("id")]
    names = [str(m.get("id")) for m in rows]
    if keep_a_full_list and not names and models_for(slug):
        return len(models_for(slug))
    windows = {str(m["id"]): m["context_length"] for m in rows
               if isinstance(m.get("context_length"), int) and m["context_length"] > 0}
    # THE ENDPOINT'S OWN WORD, `available: false` only: a row that says nothing is not down.
    down = {str(m["id"]): str(m.get("unavailable_reason") or "unavailable") for m in rows if m.get("available") is False}
    return len(remember(slug, names, windows, unavailable=down))


def refresh_models(slug: str, *, timeout: float = 45.0,
                   keep_a_full_list: bool = False) -> int | None:
    """Ask what `slug` serves and remember it; the count, or None. Best effort: never fails the caller.
    """
    from core.inference import listing     # deferred: it reaches `model`, which imports this module

    try:
        # The parse is inside the try: a 200 with an odd body raises here.
        return cache_the_listing(slug, listing.list_models(slug, timeout_s=timeout), keep_a_full_list=keep_a_full_list)
    except Exception:                                                     # noqa: BLE001
        return None


def models_for(slug: str, data_root: Path | None = None) -> tuple[str, ...]:
    row = (_read(data_root).get("providers") or {}).get(slug) or {}
    return tuple(str(m) for m in (row.get("models") or []))


def unavailable_for(slug: str, data_root: Path | None = None) -> dict[str, str]:
    """`{model: reason}` for the models this provider's endpoint last said it cannot serve right now (a router with no key for
    one, or one switched off). It only ever hides a row: admission, the approved endpoint and the gate decide what may be called."""
    row = (_read(data_root).get("providers") or {}).get(slug) or {}
    found = row.get("unavailable")
    return {str(m): str(why) for m, why in found.items()} if isinstance(found, dict) else {}


def window_for(slug: str, model: str, data_root: Path | None = None) -> int | None:
    """The window the endpoint stated for `slug/model`, or None (unknown, not small: the provider then refuses
    in its own words, `core/inference/window.window_for`).
    """
    row = (_read(data_root).get("providers") or {}).get(slug) or {}
    found = (row.get("windows") or {}).get(model)
    return found if isinstance(found, int) and found > 0 else None


def owner_window_for(slug: str, model: str, data_root: Path | None = None) -> int | None:
    """The window the owner wrote for `slug/model`, or None. It outranks what the endpoint published (`core/inference/window`)."""
    found = _owner_windows((_read(data_root).get("providers") or {}).get(slug)).get(model)
    return found if isinstance(found, int) and not isinstance(found, bool) and found > 0 else None


def _owner_windows(row: object) -> dict:
    """A provider row's `owner_windows`, or `{}` when the row or the field is not what this build writes: the file is a cache a person or an older build may have written."""
    found = row.get("owner_windows") if isinstance(row, dict) else None
    return found if isinstance(found, dict) else {}


def set_owner_window(slug: str, model: str, tokens: int | None, data_root: Path | None = None) -> int | None:
    """Keep the owner's window for `slug/model` (`tokens`), or drop it (None); returns what is kept. It
    outranks a published window and survives fresh listings. `LookupError` when the listing does not name the
    model, `ValueError` outside `OWNER_WINDOW_MIN`..`OWNER_WINDOW_MAX`."""
    with _locked(data_root):
        data = _read(data_root)
        providers = dict(data.get("providers") or {})
        row = dict(providers.get(slug) or {})
        if model not in (row.get("models") or []):
            raise LookupError(model)
        mine = dict(_owner_windows(row))
        if tokens is None:
            mine.pop(model, None)
        elif not isinstance(tokens, int) or isinstance(tokens, bool) or not OWNER_WINDOW_MIN <= tokens <= OWNER_WINDOW_MAX:
            raise ValueError(f"a window is a whole number of tokens from {OWNER_WINDOW_MIN:,} to {OWNER_WINDOW_MAX:,}")
        else:
            mine[model] = tokens
        row["owner_windows"] = mine
        providers[slug] = row
        _write({**data, "schema_version": SCHEMA_VERSION, "providers": providers}, data_root)
        return mine.get(model)


def remember_ceiling(slug: str, model: str, refused: int,
                     data_root: Path | None = None) -> int | None:
    """Keep `refused` (a request size this provider refused as too long) as a ceiling for `slug/model`; the
    lowest wins. Stored beside the listed windows, never in them. Best effort.
    """
    if not slug or not model or not isinstance(refused, int) or refused <= 0:
        return None
    try:
        with _locked(data_root):
            data = _read(data_root)
            providers = dict(data.get("providers") or {})
            row = dict(providers.get(slug) or {"models": [], "windows": {}})
            ceilings = dict(row.get("ceilings") or {})
            known = ceilings.get(model)
            ceilings[model] = min(refused, known) if isinstance(known, int) and known > 0 \
                else refused
            row["ceilings"] = ceilings
            providers[slug] = row
            _write({**data, "schema_version": SCHEMA_VERSION, "providers": providers}, data_root)
            return ceilings[model]
    except OSError:
        return None


def ceiling_for(slug: str, model: str, data_root: Path | None = None) -> int | None:
    """The smallest request `slug/model` has refused as too long, or None."""
    row = (_read(data_root).get("providers") or {}).get(slug) or {}
    found = (row.get("ceilings") or {}).get(model)
    return found if isinstance(found, int) and found > 0 else None


def all_models(data_root: Path | None = None) -> dict[str, tuple[str, ...]]:
    """Every cached listing, by slug — what the settings registry reads."""
    return {slug: tuple(str(m) for m in (row.get("models") or []))
            for slug, row in (_read(data_root).get("providers") or {}).items()
            if isinstance(row, dict)}


def forget(slug: str, data_root: Path | None = None) -> bool:
    """Drop one provider's listing when it is forgotten, so a picker stops offering its models."""
    with _locked(data_root):
        data = _read(data_root)
        providers = dict(data.get("providers") or {})
        if slug not in providers:
            return False
        providers.pop(slug)
        _write({**data, "schema_version": SCHEMA_VERSION, "providers": providers}, data_root)
        return True
