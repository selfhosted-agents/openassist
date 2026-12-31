"""`POST /v1/embeddings` at the door: a vector made on this machine and nowhere else.

Local-only is a refusal here, not a gate setting: an embedding reads the owner's notes, and hostd would carry
it to any provider, so every slug but `ollama-local` is refused here."""

from __future__ import annotations

import functools
from typing import NamedTuple

from core.clients import hostd as hostd_client
from core.config import roles as roles_mod
from core.config import routing as dial_mod
from core.inference import sdk, sdk_openai
from core.security import admission
from core.util import jsonstate

#: `models.embedder`'s fallback: small, shipped with Ollama, and able to run on a laptop with nothing else set.
DEFAULT_EMBED_MODEL = "nomic-embed-text"
TIMEOUT_S = 60.0
#: The estimate for a server that reports no usage; `core.agent.context` holds the shared figure and is above this
#: layer.
CHARS_PER_TOKEN = 4


class Chosen(NamedTuple):
    """The owner's embedder: whether memory is searched by meaning at all (`models.embedder_on`, on by default) and the model that makes the vectors."""

    on: bool
    model: str


def chosen() -> Chosen:
    """`models.embedder` and `models.embedder_on` off the routing dial's two files, or the shipped default.
    Not via `Dial` (an embedder is not in its `ROLES`); a missing or malformed layer is nothing. The call only
    goes to this machine's row, so a model name is never a way to a cloud embedder."""
    merged: dict = {}
    for path in (dial_mod.config_path(), dial_mod.overlay_path()):
        try:
            merged.update(jsonstate.view(path, {}))
        except (OSError, ValueError):
            continue
    held = merged.get("models")
    models = held if isinstance(held, dict) else {}
    named = str(models.get("embedder") or "").strip().removeprefix(f"{roles_mod.LOCAL_PROVIDER_SLUG}/")
    on = models.get("embedder_on")
    return Chosen(on if isinstance(on, bool) else True, named or DEFAULT_EMBED_MODEL)


#: The admission gate's rule for a model that answers somewhere else whatever row it is asked of (`admission.remote_model`).
CLOUD_SUFFIXES = admission.CLOUD_SUFFIXES


def on_this_machine(slug: str = roles_mod.LOCAL_PROVIDER_SLUG) -> bool:
    """Whether `slug` answers from this machine: the admission gate's own measure of where its endpoint is (an owner may approve a LAN Ollama as `ollama-local`'s), never the provider's
    name. An answer that cannot be had (an endpoint store that will not read) is no."""
    try:
        return admission.on_machine_here(slug, admission.resolve_base_url(slug))
    except Exception:                                                     # noqa: BLE001
        return False


def _as_inputs(raw) -> list[str]:
    """The OpenAI shape's `input` as a non-empty, ordered list of strings; `[]` for anything else. A bare string is
    one input, not a list of its characters."""
    if isinstance(raw, str):
        return [raw] if raw else []
    if isinstance(raw, list) and raw and all(isinstance(item, str) for item in raw):
        return list(raw)
    return []


def embed(body: dict, *, timeout_s: float = TIMEOUT_S) -> dict:
    """The OpenAI embeddings response for `body`. Raises `HostdRefused` for a refused body, `HostdUnavailable`
    when hostd does not answer."""
    slug = str(body.get("provider") or roles_mod.LOCAL_PROVIDER_SLUG).strip()
    if slug != roles_mod.LOCAL_PROVIDER_SLUG:
        raise hostd_client.HostdRefused("embeddings are local-only", status=400)
    if not on_this_machine(slug):
        raise hostd_client.HostdRefused(
            f"embeddings are made on this machine only, and {slug} answers somewhere else: a vector is your text in another form", status=400)
    inputs = _as_inputs(body.get("input"))
    if not inputs:
        raise hostd_client.HostdRefused(
            "input is required: a non-empty string or a non-empty list of strings", status=400)
    model = str(body.get("model") or "").strip() or chosen().model
    if model.casefold().endswith(CLOUD_SUFFIXES):
        raise hostd_client.HostdRefused(f"{model} is a cloud model, and an embedding is made on this machine only", status=400)
    answer = sdk.unbilled(functools.partial(sdk_openai.embed, slug=slug, payload={"model": model, "input": inputs}),
                          timeout_s=timeout_s)
    vectors = answer["vectors"]
    if len(vectors) != len(inputs):     # never zipped against the wrong text: that hands back someone else's vector
        raise hostd_client.HostdRefused(
            f"the embedder returned {len(vectors)} vector(s) for {len(inputs)} input(s)", status=502)
    tokens = answer["tokens_in"]
    if tokens is None:
        tokens = sum(len(text) for text in inputs) // CHARS_PER_TOKEN
    return {"object": "list",
            "data": [{"object": "embedding", "index": i, "embedding": vector} for i, vector in enumerate(vectors)],
            "model": answer.get("model") or model, "usage": {"prompt_tokens": tokens, "total_tokens": tokens}}
