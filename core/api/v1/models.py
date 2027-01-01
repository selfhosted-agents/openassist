from __future__ import annotations

import contextlib
from urllib.parse import urlsplit

from fastapi import Body, HTTPException, Request

from core.api.v1._base import _conn, _writable, guarded, model_catalog, model_why, router
from core.api.v1.account import require_presence
from core.api.v1.windowfacts import window_facts
from core.clients import hostd as hostd_client
from core.config import roles as roles_mod
from core.inference import autos as autos_mod
from core.inference import chain as chain_mod
from core.inference import chosen as chosen_mod
from core.jobs import modelswatch
from core.security import admission as admission_mod, presenceacts
from core.tools import overlay as overlay_mod
from core.views.reads import usage as usage_mod
from core.settings import modelroles as modelroles_mod, roletable as roletable_mod


def _place_of(slug: str) -> tuple[str, dict] | None:
    """The address and catalog row of a provider that answers on this machine, else None: an address that cannot be read is called local
    by nobody, and neither is one on the port a shipped router listens on, which sends what it is given on."""
    try:
        catalog = admission_mod.catalog()
        row = next((r for r in catalog if r.get("slug") == slug), {})
        endpoint = admission_mod.resolve_base_url(slug, row=row)
        routers = {urlsplit(r["suggest_base_url"]).port for r in catalog if r.get("forwards") and r.get("suggest_base_url")}
        if not endpoint or not admission_mod.on_machine_here(slug, endpoint, row) or urlsplit(endpoint).port in routers:
            return None
        return endpoint, row
    except (admission_mod.NotAdmitted, ValueError):
        return None


def model_where(spec: dict, places: dict | None = None) -> dict:
    """Where a pick actually runs: a provider row names its own slug; Auto runs on
    `models.chain`, which the turn resolves per model call.

    `local` is the Models page's and a receipt's rule (`admission.model_on_machine_here`), never the row's `group`: a custom endpoint can be
    on this machine, and `group` also decides a task's `allow_cloud` (`owner.set_task_model`), which a label must not move. `places` is
    `_place_of` by slug, so a list reads each address once."""
    slug = spec.get("provider")
    if not slug:
        return {"local": False, "provider": "the chat chain"}
    place = places[slug] if places is not None else _place_of(slug)
    return {"local": place is not None and admission_mod.model_on_machine_here(slug, spec.get("provider_model"), *place), "provider": slug}


#: What a picker may show: a short `label` and at most two `tags` per entry, composed here and not
#: in the client, which would go on saying "local only" the day the dial stopped making that true.
#: `kind` is `class` (HOW a turn runs) or `provider` (WHO answers, ADR-034). Auto names no model on
#: purpose: it is `models.chain`.
_LABELS = {
    "openassist-auto":  ("Auto", ()),
    "openassist-raw":   ("Raw", ("exact words",)),
}


def model_words(name: str, spec: dict, local: bool) -> dict:
    """`label`, `tags` and `kind` for one catalog entry; `local` is `model_where`'s, so the tag and the flag agree."""
    if name in _LABELS:
        label, tags = _LABELS[name]
        return {"label": label, "tags": list(tags), "kind": "class"}
    # A PROVIDER ROW IS `<slug>/<model>` AND ITS LABEL IS THE MODEL: the slug is already the group
    # heading above it ("Ollama — ollama-local/qwen3.8" under a heading that says Local).
    if spec.get("provider") and "/" in name:
        _, _, model = name.partition("/")
        tags = ["local"] if local else []
        if not spec.get("available", True):
            # THE TAG SAYS IT TOO, not only the disabled attribute: a greyed row with no word on it
            # reads as broken.
            tags = ["not yet"]
        return {"label": model, "tags": tags[:2], "kind": "provider"}
    return {"label": name.replace("openassist-", ""), "tags": [], "kind": "class"}


#: Listed by the OpenAI-shaped `/v1/models`, never in the picker: `openassist-raw` is `openassist-auto` under an older name.
#: `resolve_model` still accepts it, so a client that has it stored keeps working.
_NOT_IN_THE_PICKER = frozenset({"openassist-raw"})


def _health(conn, names: list[str]) -> dict[str, dict]:
    """What the chain's `model_health` remembers of each of these `<slug>/<model>`: cooling or not, why, and when it last answered. A
    model nobody has asked has no row and no entry. The same table and the same words as a chain member's, so a model that failed as
    a pick reads as it would in the chain."""
    seen = chain_mod.health(conn)
    members = [member for name in names if name in seen and (member := chain_mod.parse(name))]
    return {row["model"]: {key: row[key] for key in ("available", "reason", "unavailable_until_ms", "last_ok_ms", "last_failed")}
            for row in chain_mod.status_of(members, conn)}


@router.get("/models")
def models(request: Request) -> dict:
    catalog = {name: spec for name, spec in model_catalog().items() if name not in _NOT_IN_THE_PICKER}
    with contextlib.closing(_conn(request)) as c:
        health = _health(c, [name for name, spec in catalog.items() if spec.get("provider") and "/" in name])
        typical = usage_mod.typical_first_word_ms(c)
    # `typical_ms` is the median first-word time from the usage ledger (`core/views/reads/usage.py`); null for a model nobody has watched answer, and for Auto, which is no one model.
    places = {slug: _place_of(slug) for slug in {spec["provider"] for spec in catalog.values() if spec.get("provider")}}
    where = {name: model_where(spec, places) for name, spec in catalog.items()}
    return {"object": "list", "data": [
        {"id": name, "object": "model", "owned_by": "openassist", **spec,
         **where[name], "why": model_why(spec), **model_words(name, spec, where[name]["local"]), "typical_ms": typical.get(name),
         **({"health": health[name]} if name in health else {})}
        for name, spec in catalog.items()]}


@guarded.post("/models/refresh")
def refresh_models() -> dict:
    """Ask every enrolled provider what it serves now, so a key added since the last listing shows (the Models page does this when it
    opens). Declines to replace a full list with an empty one, and fails no one: a provider that is slow or down keeps the list it had."""
    from core.api import door

    return {"asked": door.refill_the_model_lists_now()}


@router.get("/models/chain")
def model_chain(request: Request) -> dict:
    """The chat chain in order, each member's health from `model_health`, and which member
    would answer a turn now (`core/inference/chain.describe`)."""

    with contextlib.closing(_conn(request)) as c:
        described = chain_mod.describe(c)
        typical = usage_mod.typical_first_word_ms(c)
    # `typical_ms` as on `GET /models`: how long the member usually takes to say its first word, null for one nobody has watched. The Models page warns on a slow one.
    # `window` is the one the provider's model rows carry (`windowfacts`), so the chain says "assumed 32,768" as the sheet does; a member on this machine carries none.
    def window_of(member: dict) -> dict:
        slug, _, model = str(member["model"]).partition("/")
        facts = window_facts(slug, model)
        return {"window": facts} if facts else {}

    return {**described, "chain": [{**member, "typical_ms": typical.get(member["model"]), **window_of(member)} for member in described["chain"]]}


@router.get("/models/roles")
def model_roles(request: Request) -> list[dict]:
    """The Models page's five roles, one row per lever: chat (`models.chain`), background (`models.background`), reader
    (`models.reader_class`), utility (`models.utility`) and summariser (`models.summariser`, which says `your chat model` while unset).
    Each is written through `PUT /settings`; this route has no writer of its own."""

    with contextlib.closing(_conn(request)) as c:
        return modelroles_mod.roles(c)


@router.get("/models/resolved")
def model_resolved(request: Request) -> list[dict]:
    """Settings › Models' role table, read-only: each role, what the owner set, which model answers it now and why, and when it last
    answered (`core/settings/roletable.py`, every row `resolve.resolve`'s)."""

    with contextlib.closing(_conn(request)) as c:
        return roletable_mod.table(c)


@router.get("/models/chosen")
def models_chosen(request: Request) -> dict:
    """The Models page's note on the vault's list of chosen models, refreshing the agent's copy of it (`chosen.mirror`):
    `routing_unreadable`, the model settings file a save would be refused over (its path), else null; `offers`, models on this machine
    nobody chose that auto would have taken (`autos.offers`); `refused`, the calls the vault saw for a pair not chosen, newest first;
    `enforce`, whether such calls are refused; `refilled_from`, the kept file of a list that could not be read; `pairs`, the list, each
    with the jobs that answer from it. Raises the bell's notices for what the vault saw (`modelswatch.tell`)."""
    try:
        chosen_mod.routing_pairs(strict=True)
        unreadable = None
    except chosen_mod.RoutingUnreadable as exc:
        unreadable = exc.path
    try:
        vault = hostd_client.models_chosen(timeout=5.0)
    except Exception:                                                       # noqa: BLE001
        vault = None
    if vault is not None:
        chosen_mod.mirror(vault.pairs, enforce=vault.enforce)
        with contextlib.closing(_writable(request)) as c:
            modelswatch.tell(c, vault)
    held = chosen_mod.held()
    refused = sorted((row for row in (vault.observed if vault is not None else []) if not row.get("other") and row.get("model")
                      and row.get("outcome") not in (_CHOSEN, _NO_MODEL) and (row.get("slug"), row.get("model")) not in held),
                     key=lambda row: -int(row.get("last_ms") or 0))
    used = modelswatch.role_pairs()
    return {"routing_unreadable": unreadable, "vault": vault is not None,
            "enforce": bool(vault and vault.enforce), "refilled_from": vault.refilled_from if vault is not None else None,
            "pairs": [{"slug": s, "model": m, "roles": [role for role, found in used.items() if (s, m) in found]} for s, m in sorted(held)],
            "offers": [{"slug": roles_mod.LOCAL_PROVIDER_SLUG, "model": model} for model in autos_mod.offers()],
            "refused": [{key: row.get(key) for key in ("slug", "model", "said_role", "outcome", "count", "last_ms")} for row in refused[:_REFUSED_SHOWN]]}


#: The vault's outcomes that need nothing from the owner (`hostd/chosen.CHOSEN`, `NO_MODEL`), and how many refused rows the page lists.
_CHOSEN, _NO_MODEL = "chosen", "no model named"
_REFUSED_SHOWN = 20
_CHOOSE_SOURCES = ("auto", "choose")
_UNAVAILABLE = {"error": "vault_unavailable", "detail": "the vault did not answer; nothing changed"}


@guarded.post("/models/enforce")
def models_enforce(request: Request, body: dict = Body(default={})) -> dict:
    """`{on}`: refuse a chat's or task's call for a model the owner did not choose, or stop (rt-75). Off asks for the password, since calls
    may then reach any model; on narrows and asks nothing, but every job must answer from a chosen model: a 409 names those that do not."""
    on = (body or {}).get("on")
    if not isinstance(on, bool):
        raise HTTPException(400, {"error": "bad_value", "detail": "on must be true or false"})
    if not on:
        require_presence(request, high_stakes=True)
    try:
        vault = hostd_client.models_enforce(on, modelswatch.role_pairs() if on else None)
    except hostd_client.HostdRefused as exc:
        roles = exc.detail.get("roles") if exc.status == 409 and isinstance(exc.detail, dict) else None
        if not isinstance(roles, dict):
            raise HTTPException(503, _UNAVAILABLE) from None
        jobs = ", ".join(modelswatch.JOBS.get(role, role) for role in roles)
        raise HTTPException(409, {"error": "roles_not_chosen", "detail": f"Not turned on: {jobs} would use a model that is "
                                  "not on your list. Choose that model below, or pick another one for the job."}) from None
    except Exception:                                                       # noqa: BLE001
        raise HTTPException(503, _UNAVAILABLE) from None
    chosen_mod.mirror(vault.pairs, enforce=vault.enforce)                  # what `auto` may pick changes with the switch (`autos.local_model`)
    return {"enforce": vault.enforce}


@guarded.post("/models/unchoose")
def unchoose_model(body: dict = Body(default={})) -> dict:
    """`{slug, model}`: take a model off the list calls may use. It narrows, so no password; one a job answers from is refused (409, naming
    the job), since its calls would then be refused."""
    slug, model = (body or {}).get("slug"), (body or {}).get("model")
    if not (isinstance(slug, str) and slug and isinstance(model, str) and model):
        raise HTTPException(400, {"error": "bad_value", "detail": "name the model by slug and model"})
    jobs = [modelswatch.JOBS.get(role, role) for role, found in modelswatch.role_pairs().items() if (slug, model) in found]
    if jobs:
        raise HTTPException(409, {"error": "in_use", "detail": f"{', '.join(jobs)} uses {model}. Pick another model for that job first."})
    try:
        vault = hostd_client.models_chosen_remove([(slug, model)])
    except Exception:                                                       # noqa: BLE001
        raise HTTPException(503, _UNAVAILABLE) from None
    chosen_mod.mirror(vault.pairs, enforce=vault.enforce)
    return {"removed": [slug, model]}


@guarded.post("/models/choose")
def choose_model(request: Request, body: dict = Body(default={})) -> dict:
    """`{slug, model, source}`: the owner takes a model for the vault's list, `auto` from an offer or `choose` from a refused call. Only a
    model an enrolled provider lists now; asks for the password, as a call to it may then go out."""
    slug, model, source = (body or {}).get("slug"), (body or {}).get("model"), (body or {}).get("source")
    require_presence(request, high_stakes=True, act=presenceacts.use_model(f"{slug}/{model}"))
    if source not in _CHOOSE_SOURCES:
        raise HTTPException(400, {"error": "bad_value", "detail": f"source must be one of {', '.join(_CHOOSE_SOURCES)}"})
    if not (isinstance(slug, str) and isinstance(model, str) and model_catalog().get(f"{slug}/{model}", {}).get("provider")):
        raise HTTPException(422, {"error": "bad_value", "detail": "not a model an enrolled provider lists now, named slug and model"})
    if not chosen_mod.owner_chose([(slug, model)], source=source):
        raise HTTPException(503, {"error": "vault_unavailable", "detail": "the vault did not take it; nothing changed"})
    return {"chosen": [slug, model]}


@guarded.post("/models/reset")
def reset_model_choices(request: Request) -> dict:
    """"Reset model choices": the routing overlay's `models` goes back to the shipped table (the file is kept aside,
    `overlay.set_aside_key`), and the vault's list is replaced with what that names. Asks for the password: it changes every role at once."""
    require_presence(request, high_stakes=True, act="Reset every model role to the shipped choices")
    aside = overlay_mod.set_aside_key("routing", "models")
    if not chosen_mod.settings_saved():
        kept = f" The old file was kept as {aside.name}." if aside else ""
        raise HTTPException(503, {"error": "vault_unavailable", "detail": "the settings went back to the shipped choices, but the vault did "
                                  f"not take the new list, so calls are still held to the old one; try again.{kept}"})
    return {"set_aside": aside.name if aside else None}
