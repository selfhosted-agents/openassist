"""What a role left on `auto` answers with today, as `(members, words)` for `core.inference.resolve`.

Invariant 6: `auto` is never silent. A model here is picked only among the pairs the owner chose (`chosen.held`) that `ollama-local`
lists; until the owner has chosen one, the first listed only while refusing is off (`chosen.refusing`, rt-75), never one the vault refuses.

* background: this machine's model while one fits, else the chat chain (it reads attacker-influenced text,
  so local is recommended; it never reaches a provider the owner did not choose for chat).
* reader: the chat chain's first model, else this machine's model, else none.
* utility: the first chat-capable model on this machine the owner chose, by name.

A cloud model relayed by `ollama-local` (`admission.remote_model`) is never this machine's model.
"""

from __future__ import annotations

import re

from core.config.roles import LOCAL_PROVIDER_SLUG
from core.cost import metering
from core.inference import capability, chosen, modelcache
from core.security import admission

__all__ = ["Members", "background", "local_model", "offers", "reader", "utility"]

Members = tuple[tuple[str, str], ...]

#: Memory a 4-bit local model takes per billion parameters, and what the machine keeps. An unknown size or
#: memory is not held against the model.
_GB_PER_BILLION = 0.75
_HEADROOM_GB = 4.0
_SIZE = re.compile(r"(\d+(?:\.\d+)?)b\b", re.IGNORECASE)

def _here() -> list[str]:
    """The chat-capable models `ollama-local` lists that answer on this machine, by name."""
    return sorted(m for m in modelcache.models_for(LOCAL_PROVIDER_SLUG) if metering.chat_capable(m) and not admission.remote_model(m))


def _picked() -> set[str]:
    """The chat models on this machine the owner chose, by name (the embedder is no pick)."""
    return {model for slug, model in chosen.held() if slug == LOCAL_PROVIDER_SLUG and metering.chat_capable(model) and not admission.remote_model(model)}


def _chosen_first() -> str | None:
    picked = _picked()
    return next((m for m in _here() if m in picked), None)


def local_model() -> str | None:
    """The first model on this machine the owner chose that `ollama-local` lists, by name; while they have chosen none and refusing is off,
    the first it lists. None when there is none: with refusing on, a model nobody chose would be refused, so it is offered (`offers`)."""
    here = _here()
    if _picked():
        return _chosen_first()
    return here[0] if here and not chosen.refusing() else None


def offers() -> list[str]:
    """Models on this machine nobody chose that sort before the first chosen one (all of them while none is): what auto takes or would
    have taken, the owner's to choose on the Models page."""
    first, picked = _chosen_first(), _picked()
    return [m for m in _here() if m not in picked and (first is None or m < first)]


def _fits_here(model: str) -> bool:
    size = _SIZE.search(model)
    return not (size and 0 < capability.detect().ram_gb < float(size.group(1)) * _GB_PER_BILLION + _HEADROOM_GB)


def utility() -> tuple[Members, str]:
    model = local_model()
    if not model:
        return (), ""
    return ((LOCAL_PROVIDER_SLUG, model),), f"{model}, the first model on this machine {'you chose' if _picked() else 'lists'}, by name"


def background(chat: Members) -> tuple[Members, str]:
    """This machine's model if one is installed and fits, else `chat` (the chat chain), else nothing."""
    model = local_model()
    if model and _fits_here(model):
        return ((LOCAL_PROVIDER_SLUG, model),), f"{model}, on this machine"
    if chat:
        return chat, "your chat models"
    return (), "nothing yet, since no chosen model on this machine fits it and no chat model is set"


def reader(chat: Members) -> tuple[Members, str]:
    """The chat chain's first model, else this machine's model (one page read: no memory gate), else nothing."""
    if chat:
        return chat[:1], f"your chat model, {chat[0][1]}"
    model = local_model()
    if model:
        return ((LOCAL_PROVIDER_SLUG, model),), f"the local model {model}, since no chat model is set"
    return (), "nothing yet, since no chat model is set and no model on this machine is chosen"
