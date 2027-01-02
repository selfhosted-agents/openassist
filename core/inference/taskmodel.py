"""Which model a task the owner wrote runs on, and whether one can run it.

A task runs on the model the owner pinned to it or, with none, on the chat chain. A task is held to this machine unless the
owner picked a cloud model for it (`allow_cloud`), and a run held there refuses a model that is not on it
(`admission.TASK_NOT_LOCAL`), so a task no model is able to run fails at its first run. `why_not` says so before that, and the
switch, the card's tap and Health all ask it. `pick` is the one place a model pick becomes the task's `model` and `allow_cloud`.
"""

from __future__ import annotations

from core.inference import resolve as resolve_mod
from core.inference import rows as rows_mod

__all__ = ["NO_MODEL", "NOT_LISTED", "HELD_HERE", "pick", "why_not", "background_reach"]

NO_MODEL = "No model is set up yet, so nothing can run it."
NOT_LISTED = "Its model is not listed or not available now, so nothing can run it. Pick another for it."
HELD_HERE = "It stays on this machine, and none of your models is on it. Pick one for it."


def pick(model: str) -> dict:
    """`{"model", "allow_cloud"}` for an owner's pick: `<provider>/<model>` or `""` for the chat chain. A cloud model is the owner's say-so to
    use models that bill them; a local one or the chain takes it back. It goes by the row's group and not by where the endpoint is: what a task may spend does not move with a
    label. `ValueError` for a model no enrolled provider lists now, so a typo is not stored as a task that fails every night."""
    model = model.strip()
    rows = rows_mod.provider_rows()
    if model and model not in rows:
        raise ValueError(f"{model!r} is not a model an enrolled provider lists now")
    return {"model": model, "allow_cloud": bool(model) and rows[model].get("group") != "local"}


def why_not(entry: dict) -> str:
    """Why no model can run this task, in a line; "" when one can. Reads the task's own pick and cloud leave, else the chat chain: a member counts only while its provider
    lists it and it is available, and a task held to this machine needs one that is on it (by the endpoint, as a run is admitted). A script and a reminder ask no model."""
    if entry.get("kind"):
        return ""
    members = [entry["model"]] if entry.get("model") else ["/".join(m) for m in resolve_mod.resolve("chat").members]
    if not members:
        return NO_MODEL
    rows = rows_mod.provider_rows()
    usable = [rows[m] for m in members if m in rows and rows[m].get("available", True)]
    if not usable:
        return NOT_LISTED
    if entry.get("allow_cloud"):
        return ""
    return "" if _any_here(usable) else HELD_HERE


def _any_here(specs: list[dict]) -> bool:
    """Whether any of these rows runs on this machine, each provider's address read once."""
    places: dict[str, tuple[str, dict] | None] = {}
    for spec in specs:
        slug = str(spec.get("provider") or "")
        if slug not in places:
            places[slug] = rows_mod.place_of(slug) if slug else None
        if rows_mod.here(spec, places[slug]):
            return True
    return False


def background_reach() -> str:
    """Where the model a shipped job asks may be: `unset` when the background role has no member, `cloud` when any member is not on this machine, else `here`. A shipped job's
    `allow_cloud` does not hold it: the role's own members do (`core.jobs.asker`)."""
    rows = rows_mod.provider_rows()
    members = resolve_mod.resolve("background").members
    if not members:
        return "unset"
    return "cloud" if any(not rows_mod.here(rows.get("/".join(m)) or {}) for m in members) else "here"
