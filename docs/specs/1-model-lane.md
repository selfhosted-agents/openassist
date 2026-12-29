# 1 · Model lane

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

How the assistant calls a language model: which model answers, through which provider, and how the call
is paid for and recorded. Terms: [glossary](../glossary.md).

**Owns:** `core/inference/model.py`, `core/inference/router.py`, `core/config/roles.py`,
`core/agent/`, `core/inference/sdk*.py`, `hostd/routes/forward.py`, `config/routing.json`
**Does not own:** prompts (the loop), credentials (hostd), cost display (observability)
**Contracts:** [`providers.schema.json`](../../contracts/providers.schema.json), [`proxy-hosts.vectors.json`](../../contracts/proxy-hosts.vectors.json) (reference: [providers](../reference/contracts/providers.md))

**Core never holds a key.** Core calls each provider through its official SDK (`anthropic`, `openai`). The SDK is
pointed at the vault (`hostd`, `/v1/anthropic` or `/v1/openai/<slug>`) with the turn's capability as the credential; the
vault adds the API key, tunnels the call through smokescreen and relays the provider's bytes unread
(`hostd/routes/forward.py`). LiteLLM is a price feed, never a dependency (ADR-020).

**The vault knows which models the owner chose** (`hostd/chosen.py`, rt-75). It holds the `(provider, model)` pairs on its own
volume, each with the act that added it: filled once from the routing files, then written only by the console on an owner act on a
route the agent cannot drive (a Models save, a chat pinned to a model, a task's model; `core/inference/chosen.owner_chose`), never
from the model cache or a chat turn's model. Every forwarded call is counted by provider, model, the role the agent said and outcome
(`chosen`, `would refuse`, `would refuse (reported as auto, unverified)`, `no model named`) at `GET /v1/models/chosen`, and the
outcomes that are not `chosen` are logged at WARNING. With refusing on, which a new install starts with, a turn's call for a pair not
chosen is refused (403 `model_not_chosen`) before anything is reserved.

---

## Where it is now

`core/inference/model.py` defines `ModelClient`, a runtime-checkable Protocol for a single turn.
`ProviderClient` satisfies it for every enrolled provider, a model on this machine included, reached through
`hostd`. `core/inference/sdk_openai.py` and `sdk_anthropic.py` speak the two dialects — `openai-compat` and
`anthropic-messages` — and normalise both into one answer shape, so nothing above them knows which ran.

**Proof level.** The `openai-compat` wire has served a capable model in a manual test (a `custom` row; that
test's rubric and scores are not in this repository). The `anthropic-messages` wire is tested only against canned replies through
the real SDK (`tests/inference/test_sdk.py`); no live call is recorded here.

## The decisions that bind this

**LiteLLM is a price feed, not a dependency.** The seam (`model.py`) is ours and small; the wire under it is each
provider's own SDK, so a provider move is a catalog row and never a framework migration.

**The seam is credential-agnostic.** The rule is that a deployment reaches its provider through the relationship the owner
set up and nowhere else (`docs/decisions.md`, decision 12): any OpenAI-compatible endpoint the owner runs may serve inference —
a local model, a metered API key, a router over free tiers, or a bridge over the owner's own subscription (the credential stays
in the bridge, which this product does not ship or see; the provider's terms are the owner's risk). A metered key still pays the daily ceiling
(`assert_model_is_priced`, `core/security/admission.py`); an endpoint the owner declared free records its
tokens at $0 marginal instead (`SECURITY.md`), and its own usage cap is not tracked here.
A model server the owner runs on the host is reachable from hostd only at `host.docker.internal:11434` (Ollama) or
`:3001` (an OpenAI-compatible router) or `:8766` (a local bridge): the vault's
egress proxy admits exactly those three, each by address and port (`docker-compose.yml`), so a server on another port is refused with a 407 until the owner adds its address there. The shipped Ollama row is
on this machine to the admission gate and needs no card, key or free declaration; a router at `:3001` or a bridge at `:8766` is not, so its
provider row still needs an approved endpoint card, a key and the free declaration.

**A lane this product does not own is a whole-turn provider row, never a tool inside another model's loop**; what is
measured there is a fact about that software.

**`think=False` reaches the provider, in the provider's own words.** `ModelClient.chat(think=...)`
goes to the dialect as `think`, and `core/inference/sdk_*.py` add the fields the provider's row in
`config/providers.json` names (`think_control`; `contracts/providers.schema.json` states the shape and cites
each vendor). Only OFF is mapped: `True` and `None` send nothing, because every row that thinks does so
by default and forcing it on is a 400 on a model that cannot. A row with no control (`custom`)
gets the request it always got, and a model that answers 400 naming a field is asked again without
that field, once per field it refuses (`temperature` included). A row may send only
`thinking`, `output_config` and `reasoning_effort`. A new provider's control is a row, not code.

**One cost number.** `events.cost` is tokens times what the model that ran them charges: a model on this machine is
`0.00`, and subscriptions are not modelled.

**The per-run budget counts spend, not bytes, and counts the whole run** — including the
pinned context block re-sent every turn.

## Known gaps

- Through an OpenAI-compatible bridge that does not stream when tools are offered, an answer arrives as one chunk.
- An endpoint the owner declares free records its tokens at $0; its own usage cap is not tracked here.

## How to prove it works

```
openassist run "..."          # answers from a real model, prints tokens and cost
openassist providers models   # the enrolled rows and which role each fills
```

Cache the stable prefix: a byte change anywhere in it re-bills at full price, silently.
