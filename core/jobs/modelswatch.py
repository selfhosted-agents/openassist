"""What the vault saw of model calls, told to the owner on a clock (rt-75): the `models-watch` job and the Models page both call `tell`.

The bell gets: each pair refused, the page reader refused three times in a row, a chosen list set aside (refusing is off), and while
refusing is off, the calls that used a model the owner did not choose. After `CLEAN_DAYS` with calls and no call refusing would have
stopped, it offers once per clean run to turn refusing on. The offer is a link to the Models page's switch: nothing here turns it on
(invariant 6: the owner picks). A model name is the agent's words: a JSON string, so quotes, line breaks and every non-ASCII character are escapes (`_quoted`).
"""

from __future__ import annotations

import json

from core.clients import hostd as hostd_client
from core.config import roles as roles_mod
from core.inference import chosen as chosen_mod
from core.inference import embeddings as embeddings_mod
from core.runs import notices as notices_mod
from core.settings import roletable as roletable_mod
from core.types import now_ms

__all__ = ["CLEAN_DAYS", "JOB", "JOBS", "role_pairs", "would_refuse", "clean_since", "tell", "run"]

JOB = "models-watch"
#: Days of calls with none that refusing would have stopped before the owner is offered the switch (owner decision O3).
CLEAN_DAYS = 7
_DAY_MS = 86_400_000
#: The vault's outcomes (`hostd/chosen.CHOSEN`, `REFUSED`): every other outcome of a turn's call is one refusing would stop.
CHOSEN, REFUSED = "chosen", "refused"
#: How many models one notice names.
_NAMED = 3
#: The jobs hostd's switch checks (`hostd/chosen.ROLES`), in the Models page's words.
JOBS = {"chat": "Chat", "reader": "Page reader", "reviewer": "Safety check", "summariser": "Summariser", "background": "Background tasks",
        "utility": "Utility", "embedder": "Memory search"}
_WHERE = "/models"


def role_pairs() -> dict[str, list[tuple[str, str]]]:
    """Each job in `JOBS` and the pairs it answers from now: the role table's (`resolve`), and the embedder while it is on."""
    used = {row["role"]: [p for name in row["answers"] if (p := chosen_mod.pair_of(name))] for row in roletable_mod.table(None)}
    embedder = embeddings_mod.chosen()
    return used | {"embedder": [(roles_mod.LOCAL_PROVIDER_SLUG, embedder.model)] if embedder.on else []}


def would_refuse(row: dict) -> bool:
    """A call refusing stops or would stop: a turn's call for a model not chosen or none, and the `other` row, whose calls cannot be told
    apart. A row with no `bearer` (written before the vault noted it) counts as a turn's; the standing bearer's probes are never refused."""
    if row.get("other"):
        return True
    return row.get("bearer") != "full" and row.get("outcome") != CHOSEN


def clean_since(observed: list[dict]) -> int | None:
    """When the current clean run began: the vault's first count, or the last call refusing would have stopped, whichever is later.
    None while the vault has counted nothing, or no turn's call for a chosen model came after it: idle days prove nothing."""
    if not observed:
        return None
    since = max([min(int(row.get("first_ms") or 0) for row in observed)]
                + [int(row.get("last_ms") or 0) for row in observed if would_refuse(row)])
    ran = any(int(row.get("last_ms") or 0) > since for row in observed if not would_refuse(row) and row.get("bearer") != "full")
    return since if ran else None


def _quoted(model: object) -> str:
    return json.dumps(str(model or "")[:80])


def _named(rows: list[dict]) -> str:
    said = ", ".join(f"{_quoted(row.get('model'))} on {_quoted(row.get('slug'))}" for row in rows[:_NAMED])
    return said + (f" and {len(rows) - _NAMED} more" if len(rows) > _NAMED else "")


def tell(conn, vault: hostd_client.api.ModelsChosen, *, now: int | None = None) -> list[str]:
    """Raise the bell's notices for what the vault saw in the last day, and the offer; answer the keys told now."""
    now = now_ms() if now is None else now
    recent = [row for row in vault.observed if not row.get("other") and int(row.get("last_ms") or 0) > now - _DAY_MS]
    told: list[str] = []

    def say(key: str, title: str, said: str, **kw) -> None:
        if notices_mod.tell_owner(conn, key, title, said, where=_WHERE, **kw):
            told.append(key)

    for row in recent:
        if row.get("outcome") != REFUSED or not row.get("model"):
            continue
        slug, model = str(row.get("slug") or ""), str(row.get("model"))[:80]
        say(f"models:refused:{slug}/{model}", "A model call was refused",
            f"A call asked for {_named([row])}, which you have not chosen, so it was refused. Choose it on the Models page if you meant to use it.")
        if row.get("breaker_ms"):
            say(f"models:the-reader:{slug}/{model}", "Page reading keeps failing",
                f"The page reader asked for {_named([row])} three times in a row and was refused each time. "
                "Choose a model for reading on the Models page. Refusing stays on.")
    if vault.refilled_from:
        say("models:set-aside", "Refusing models is off",
            f"Your list of chosen models could not be read. It was kept as {_quoted(vault.refilled_from)} and rebuilt from your settings, "
            "so refusing models you did not choose is off until you turn it on again.")
    held = {(p.get("slug"), p.get("model")) for p in vault.pairs if isinstance(p, dict)}
    unchosen = sorted((row for row in recent if row.get("model") and row.get("outcome") != REFUSED and would_refuse(row)
                       and (row.get("slug"), row.get("model")) not in held), key=lambda row: -int(row.get("last_ms") or 0))
    if unchosen and not vault.enforce:
        say("models:unchosen", "Calls used models you did not choose",
            f"In the last day, calls asked for {_named(unchosen)}. Refusing is off, so they went ahead. "
            "Choose them on the Models page, or pick another model for those jobs.")
    since = clean_since(vault.observed)
    if since is None or vault.enforce or vault.refilled_from or now - since < CLEAN_DAYS * _DAY_MS:
        return told
    if any(pair not in held for found in role_pairs().values() for pair in found):
        return told
    say("models:offer-refusing", "Refuse models you did not choose?",
        f"For {CLEAN_DAYS} days every call used a model you chose. Turning refusing on stops any call for another model; "
        "the Models page lists what it would refuse before you confirm.", act="Turn on refusing", since_ms=since)
    return told


def run(conn) -> str:
    """The job's pass: the vault's state, its copy for the agent refreshed (`chosen.mirror`), then `tell`; the run's detail line."""
    vault = hostd_client.models_chosen(timeout=10.0)
    chosen_mod.mirror(vault.pairs, enforce=vault.enforce)
    told = tell(conn, vault)
    since = clean_since(vault.observed)
    days = "no clean run yet" if since is None else f"clean for {(now_ms() - since) // _DAY_MS} of {CLEAN_DAYS} days"
    return f"refusing is {'on' if vault.enforce else 'off'}; {days}; {len(told)} told"
