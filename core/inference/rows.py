"""Enrolled providers as `<slug>/<model>` rows for the model picker (ADR-034 §1: the user picks).
Reads `core/inference/modelcache` only; the slug is named because it decides which credential is spent."""

from __future__ import annotations

from core.cost import metering as metering_mod
from core.inference import modelcache as modelcache_mod
from core.security import admission as admission_mod

__all__ = ["GROUP_ORDER", "provider_rows", "place_of", "here"]

#: The order the picker and the Models pane group by, sent so three clients do not each invent one.
GROUP_ORDER = ("local", "cloud", "custom")



#: A router's reasons for a model it cannot serve, in the owner's words. Anything else is shown as the endpoint wrote it.
_WHY = {"no_key": "the router holds no key for it", "disabled": "switched off in the router", "no_models": "no model behind it"}


def _wire_rows(slug: str, group: str, *, include_embedders: bool = False, cat: dict | None = None
               ) -> list[tuple[str, dict]]:
    """What a provider last said it serves, from the cache rather than the endpoint. A model the ENDPOINT said it cannot serve now
    is a row with `available: false` and the reason: the endpoint's word hides it and never widens anything."""
    down = modelcache_mod.unavailable_for(slug)
    return [(f"{slug}/{name}", {
        # A cloud model a local row relays (`admission.remote_model`) is grouped and worded cloud: the endpoint is here, the model is not.
        "ns": None, "tier": None, "group": _model_group(group, name), "provider": slug,
        # The name the provider lane sends, set here and nowhere else.
        "provider_model": name,
        "available": name not in down,
        # Whether it takes an image in a chat (`admission.takes_images`): the composer says so before a message with one is sent.
        "images": admission_mod.takes_images(cat, name),
        "unavailable_why": _WHY.get(down[name], down[name].replace("_", " ")) if name in down else None,
        "why": (f"{name}, on this machine" if _model_group(group, name) == "local"
                else f"{name}, relayed by {slug} to its own cloud" if group == "local"
                else f"{name}, on your own {slug} credential")})
        # Embedders out; the pricebook allows unknown models, so only known embedders go.
        for name in modelcache_mod.models_for(slug)
        if include_embedders or metering_mod.chat_capable(name)]


def _model_group(group: str, model: str) -> str:
    """The row's group for one model: `local` only while the model is not a remote one."""
    return "cloud" if group == "local" and admission_mod.remote_model(model) else group


def _rows_for(cat: dict, group: str, *, include_all_local: bool = False
              ) -> list[tuple[str, dict]]:
    """This catalog row's models. `include_all_local` keeps the embedders, which only the
    embeddings lever wants."""
    slug = str(cat.get("slug") or "")
    if not slug:
        return []
    return _wire_rows(slug, group, include_embedders=include_all_local, cat=cat)


def provider_rows(*, include_all_local: bool = False) -> dict[str, dict]:
    """`{"<slug>/<model>": spec}` for every model nameable now. Never raises: an unreadable catalog leaves
    this half of the picker empty; refusing a call is `core/security/admission`'s job alone.
    """
    try:
        catalog = admission_mod.catalog()
    except admission_mod.NotAdmitted:
        return {}
    out: dict[str, dict] = {}
    for group in GROUP_ORDER:
        for cat in catalog:
            if (cat.get("group") or "custom") == group:
                out.update(_rows_for(cat, group, include_all_local=include_all_local))
    return out


def place_of(slug: str) -> tuple[str, dict] | None:
    """The address and catalog row of a provider that answers on this machine (`admission.on_machine_here`), else None: an address that
    cannot be read is called local by nobody."""
    try:
        row = admission_mod.provider(slug) or {}
        endpoint = admission_mod.resolve_base_url(slug, row=row)
        return (endpoint, row) if endpoint and admission_mod.on_machine_here(slug, endpoint, row) else None
    except (admission_mod.NotAdmitted, ValueError):
        return None


def here(spec: dict, place: tuple[str, dict] | None | bool = False) -> bool:
    """Whether a row of `provider_rows` runs on this machine, by `admission.model_on_machine_here` and never by its catalog `group`: a custom endpoint can be on this
    machine and a local row's endpoint can be another's. `place` is `place_of(spec["provider"])` when the caller has read it already."""
    slug = spec.get("provider")
    if not slug:
        return False
    found = place_of(slug) if place is False else place
    return found is not None and admission_mod.model_on_machine_here(slug, spec.get("provider_model"), *found)
