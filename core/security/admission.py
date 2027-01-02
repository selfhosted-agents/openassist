"""The provider admission gate: what OKs a metered call, and what refuses one.

One gate for one lane (a user's own provider key, from a catalog, held in the vault), with no
build switch in it.

**SIX CONDITIONS**, and indeterminate is a refusal. In order: the route admits the provider ·
the endpoint is granted (ADR-034) · no env-borne key · enrolled in the vault · the model is priced ·
budget headroom. An unpriced model is refused, never given a silent cheap tier: a zero that means
"could not price it" spends money while reporting it did not.

The refusal is one exception type carrying a sentence, not a taxonomy, so no caller branches on
the reason and falls through on one.
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from core import datadir
from core import runtime
from core.config import routing as dial_mod
from core.cost.metering import estimate_cost
from core.security import hoststore, vault
from core.util import jsonstate

__all__ = [
    "NotAdmitted",
    "PROVIDER_MOUNT",
    "THINK_FIELDS",
    "catalog",
    "catalog_path",
    "provider",
    "think_off",
    "takes_images",
    "resolve_base_url",
    "configured_urls",
    "providers_at_host",
    "assert_endpoint_admitted",
    "assert_provider_admitted",
    "assert_model_is_priced",
    "on_machine_here",
    "CLOUD_SUFFIXES",
    "remote_model",
    "model_on_machine_here",
    "preset_at",
    "refuse_container_loopback",
    "declared_free",
    "loopback_hosts",
]

#: Where a user's provider keys live; not the connector mount. Core needs a provider key's
#: existence to route, never its value: it reads `status()` and never `get()`
#: (`tests/security/test_admission.py` pins that this module has no call to `get`).
PROVIDER_MOUNT = "providers"

def catalog_path() -> Path:
    """Through `datadir.shipped_root()`, never a hand-rolled `parents[n]`: one derivation of the checkout."""
    return datadir.shipped_root() / "config" / "providers.json"

#: Loopback as the admission gate understands it: one definition shared with the model seam, so a
#: credential lane and a model lane cannot disagree by one spelling. A function, not a set bound at
#: import, so it answers with the environment of the call.
def loopback_hosts() -> frozenset[str]:
    return runtime.on_machine_hosts()


class NotAdmitted(RuntimeError):
    """This provider may not be called, and the message says which condition failed."""


class NotOnThisMachine(NotAdmitted):
    """A route pinned to this machine refused a provider or a model that is not on it. A caller that knows what the route is for says how to fix it."""


#: What a task is told when its run is held to this machine (`allow_cloud` is off, the default) and its model is not on it: the sentence says the fix, where the gate's own names the endpoint.
TASK_NOT_LOCAL = "This task may only use a model on this machine. Pick one for it in Tasks, or let it use cloud models."


#: The request fields a row's `think_control` may send, and the only ones: otherwise a row could add
#: a `system` prompt, a `tools` list or `stream` to a turn that had none.
THINK_FIELDS = frozenset({"thinking", "output_config", "reasoning_effort"})

#: The catalog's closed shape, described by `contracts/providers.schema.json` and held to these
#: constants by `tests/contract/test_providers_schema.py`. An unknown key refuses the catalog: it
#: would be a setting somebody thinks is in force.
CATALOG_VERSION = 1
CATALOG_KEYS = ("schema_version", "providers")
#: Every key a row may hold, in the schema's order. `slug` and `wire` are the two a row cannot do without.
ROW_KEYS = ("slug", "name", "group", "kind", "wire", "base_url", "suggest_base_url", "suggest_chain_head", "on_machine",
            "forwards", "needs_key", "env_key", "prompt_cache_key", "think_control", "images", "why")
ROW_REQUIRED = ("slug", "wire")
#: The two wires (`core/inference/model.DIALECTS` names their clients), the Models screen's groups and the one kind left.
WIRES = ("openai-compat", "anthropic-messages")
GROUPS = ("local", "cloud", "custom")
KINDS = ("api",)
SLUG = r"[a-z0-9][a-z0-9-]*"
ENV_KEY = r"[A-Z][A-Z0-9_]*"
_TEXT = ("name", "suggest_chain_head", "why")
_TEXT_OR_NULL = ("base_url", "suggest_base_url")
_FLAGS = ("on_machine", "forwards", "needs_key", "prompt_cache_key")
_CHOICES = {"group": GROUPS, "kind": KINDS, "wire": WIRES}


def catalog() -> tuple[dict, ...]:
    """The provider rows, read per call: the catalog is data a person edits."""
    path = catalog_path()
    try:
        held = jsonstate.raw(path)               # a `stat` unless the file moved: this runs on every call a provider is asked
        if held is None:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        data = json.loads(held.decode("utf-8"))
    except (OSError, ValueError) as exc:
        # A catalog that will not parse admits nothing; a built-in fallback would let a typo change
        # which endpoints this product talks to.
        raise NotAdmitted(
            f"the provider catalog at {path} could not be read ({exc}). No provider "
            f"is admitted while it is unreadable."
        ) from None
    rows = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise NotAdmitted(
            f"the provider catalog at {path} must be an object whose `providers` key is a "
            f"list of objects. No provider is admitted while it is the wrong shape.")
    wrong = next((key for key in data if key not in CATALOG_KEYS), None)
    if wrong is None and "schema_version" in data and (type(data["schema_version"]) is not int or data["schema_version"] != CATALOG_VERSION):
        wrong = "schema_version"
    if wrong is not None:
        raise NotAdmitted(
            f"the provider catalog at {path} has a `{wrong}` this build does not read or of the wrong shape "
            f"(contracts/providers.schema.json says what the file holds). No provider is admitted while it does.")
    seen: set[str] = set()
    for row in rows:
        wrong = _row_problem(row) or _think_control_problem(row) or _images_problem(row)
        if wrong is None and row["slug"] in seen:
            wrong = "slug"
        if wrong:
            raise NotAdmitted(
                f"the provider catalog at {path}: `{row.get('slug')}` has a `{wrong}` that is unknown, "
                f"repeated or of the wrong shape (contracts/providers.schema.json says what a row holds). "
                f"No provider is admitted while it does.")
        seen.add(row["slug"])
    return (*rows, *_saved_under_retired_slugs(rows))


def _row_problem(row: dict) -> str | None:
    """The first key of this row that is unknown, missing or of the wrong type, or None. `think_control` is the next check's."""
    for key in row:
        if key not in ROW_KEYS:
            return key
    for key in ROW_REQUIRED:
        if key not in row:
            return key
    value = row["slug"]
    if not isinstance(value, str) or not re.fullmatch(SLUG, value):
        return "slug"
    for key, value in row.items():
        if key in _TEXT and not isinstance(value, str):
            return key
        if key in _TEXT_OR_NULL and value is not None and not isinstance(value, str):
            return key
        if key in _FLAGS and not isinstance(value, bool):
            return key
        if key in _CHOICES and value not in _CHOICES[key]:
            return key
        if key == "env_key" and value is not None and not (isinstance(value, str) and re.fullmatch(ENV_KEY, value)):
            return key
    return None


def _think_control_problem(row: dict) -> str | None:
    """The key path of the first thing wrong with this row's `think_control`, or None.

    Checked where the catalog is read, so a bad regex stops the catalog rather than 500ing a call.
    """
    control = row.get("think_control")
    if control is None:
        return None
    where = "think_control"
    if not isinstance(control, dict) or "off" not in control or not set(control) <= {"off", "levels"}:
        return where
    for kind in control:
        rules = control[kind]
        if not isinstance(rules, list) or not rules:
            return f"{where}.{kind}"
        for index, rule in enumerate(rules):
            at = f"{where}.{kind}[{index}]"
            if not isinstance(rule, dict) or set(rule) != {"model", "send"}:
                return at
            try:
                re.compile(rule["model"])
            except (TypeError, re.error):
                return f"{at}.model"
            send = rule["send"]
            if send is None:
                continue
            if not isinstance(send, dict) or not send:
                return f"{at}.send"
            for level, fields in (send.items() if kind == "levels" else [(None, send)]):
                named = f"{at}.send" + (f".{level}" if level else "")
                if level is not None and (level not in dial_mod.LEVELS or not isinstance(fields, dict) or not fields):
                    return named
                wrong = next((name for name in fields if name not in THINK_FIELDS), None)
                if wrong is not None:
                    return f"{named}.{wrong}"
    return None


def _images_problem(row: dict) -> str | None:
    """`images` when the row's image rule is not a regex that compiles, else None."""
    if "images" not in row:
        return None
    try:
        re.compile(row["images"])
    except (TypeError, re.error):
        return "images"
    return None


def takes_images(row: dict | None, model: str) -> bool:
    """Whether `model` on this catalog row takes image parts: the row's `images` regex finds it, ignoring case. No row or no
    rule is no, so an image is never sent to a model nobody said can read one."""
    rule = (row or {}).get("images")
    return bool(rule and model and re.search(rule, model, re.IGNORECASE))


def _rule_for(rules, model: str):
    """The `send` of the first rule whose regex finds `model`, or None."""
    for rule in rules or ():
        if re.search(rule["model"], model or "", re.IGNORECASE):
            return rule["send"]
    return None


def think_off(row: dict, model: str) -> dict | None:
    """The request fields that turn thinking off for `model` on this provider, or None.

    The first `think_control.off` rule whose regex finds the model decides; a null `send`, no match
    or no `think_control` means no switch. A copy, because the caller merges it into a request body.
    """
    return copy.deepcopy(_rule_for((row.get("think_control") or {}).get("off"), model))


def think_sent(row: dict, model: str, effort: str | None) -> dict | None:
    """The request fields for `effort` (`none` or one of `LEVELS`) on `model`, or None to send nothing. `none` is `think_off`; a level is
    the first `think_control.levels` rule that finds the model, and a model it does not map is sent nothing. A copy, as `think_off`."""
    if effort == "none":
        return think_off(row, model)
    levels = _rule_for((row.get("think_control") or {}).get("levels"), model) if effort in dial_mod.LEVELS else None
    return copy.deepcopy((levels or {}).get(effort))


def configured_urls() -> list[str]:
    """Where every catalog row answers now (`resolve_base_url`): the endpoints the owner configured, for a screen that must not name any other. Empty when the store will not read."""
    try:
        return [url for row in catalog() if row.get("slug") and (url := resolve_base_url(row["slug"], None, row))]
    except NotAdmitted:
        return []


def providers_at_host(url: str) -> list[str]:
    """The slugs of the catalog rows that answer at this URL's host and port now, each at `resolve_base_url`'s address (an approved one wins over the shipped one): who already points at it.
    The port counts: a second program on `host.docker.internal:3001` is not the one on `:8765`. Empty when the URL or the catalog or the store cannot be read."""
    try:
        where = _host_port(url)[1:]
        return [row["slug"] for row in catalog() if row.get("slug") and (there := resolve_base_url(row["slug"], None, row)) and _host_port(there)[1:] == where]
    except NotAdmitted:
        return []


#: A slug an earlier build shipped as a row of its own and the catalog no longer lists, mapped to the row it became. Everything an install
#: saved is keyed by the slug (the approved address and its free declaration in `hoststore`, the key in the vault, the models a role names), so an
#: install that saved an endpoint under one keeps it working untouched: `_saved_under_retired_slugs` lists it as a copy of that row. An install
#: that saved none never sees the slug, and nothing here moves a key or an approval.
RETIRED_SLUGS = {"bridge": "custom"}


def _saved_under_retired_slugs(rows: list[dict]) -> tuple[dict, ...]:
    """The rows of `RETIRED_SLUGS` this install has an approved endpoint for, each the row it became under its old slug and a name that says
    it was saved earlier. An unreadable store lists none: nothing is admitted from a rail that cannot be read."""
    named = {row["slug"]: row for row in rows}
    wanted = {old: named[new] for old, new in RETIRED_SLUGS.items() if old not in named and new in named}
    if not wanted:
        return ()
    try:
        saved = {row.get("slug") for row in hoststore.endpoints()}
    except (hoststore.StoreError, OSError):
        return ()
    # `forwards` stays on: what was saved under these slugs sends each prompt on to other providers, so it is never counted as this machine.
    return tuple({**row, "slug": old, "name": f"{row.get('name', old)} (saved earlier)", "forwards": True} for old, row in wanted.items() if old in saved)


def provider(slug: str) -> dict | None:
    """One catalog row, or None. `None` is an answer here, not an error — the caller above
    turns it into the refusal, so the message can say what was asked for."""
    return next((row for row in catalog() if row.get("slug") == slug), None)


def _is_loopback(url: str | None) -> bool:
    # The function, not a bound name: a deployment sets the variable.
    # Unparseable is a refusal, not False: `http://[::1` names loopback intent the parse cannot
    # resolve. Userinfo is refused the same way, before the loopback answer: `http://user:pw@127.0.0.1`
    # is a string the wire reads differently.
    return (_split(url).hostname or "").lower() in runtime.on_machine_hosts()


def _split(url: str | None) -> SplitResult:
    """`urlsplit` for an endpoint, refusing what admission and the wire would read two ways: a URL
    `urlsplit` cannot parse (`http://[::1`) and one carrying userinfo (`user@host`)."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        raise NotAdmitted(
            f"{hoststore.redacted(url)!r} is not a URL this build can parse; no endpoint "
            f"is admitted that cannot be resolved.") from None
    if parts.username is not None or parts.password is not None:
        raise NotAdmitted(
            f"{hoststore.redacted(url)!r} carries a credential in the URL itself (userinfo "
            f"before the host). This admission check and the outgoing request read "
            f"that differently, so nothing is admitted rather than resolved two "
            f"different ways.")
    return parts


#: Scheme default ports: `urlsplit(...).port` is None for an implicit port, which would fail a match
#: against an explicit `:80`/`:443`. An unknown scheme gets no default.
_DEFAULT_PORT_BY_SCHEME = {"http": 80, "https": 443}


def _host_port(url: str | None) -> tuple[str, str, int | None]:
    """`(scheme, hostname, effective port)` for one endpoint: what a browser would connect to and how.

    Shared by `on_machine_here`, `declared_free` and `_assert_endpoint_is_granted` so they compare
    alike. The scheme is part of it: a grant for `https://h:443` must not admit `http://h:443`,
    which sends the key in clear.

    Raises `NotAdmitted` (the refusal every caller already handles, a clean 403 not a 500) for a URL
    with userinfo (`.hostname` drops it but `urllib.request.Request` hands `user@host` to the
    resolver, so admission and the wire would disagree about the host), for a port `urlsplit`
    cannot parse (`:99999`), and for a URL it cannot parse (`http://[::1`).
    """
    parts = _split(url)
    try:
        port = parts.port
    except ValueError as exc:
        raise NotAdmitted(
            f"{hoststore.redacted(url)!r} names a port this build cannot parse ({exc}); no "
            f"endpoint is admitted with a port it cannot resolve.") from exc
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if port is None:
        port = _DEFAULT_PORT_BY_SCHEME.get(scheme)
    return scheme, host, port


#: A model Ollama serves from its own cloud (a signed-in daemon relays it to ollama.com) is not on this machine whichever row it is asked of. Ollama's
#: OpenAI-shaped `/v1/models`, the listing the model cache keeps, names no remote marker, so the name is the provider's own metadata here.
CLOUD_SUFFIXES = ("-cloud", ":cloud")


def remote_model(model: str | None) -> bool:
    """Whether `model` answers somewhere else whatever endpoint is asked: a name ending in one of `CLOUD_SUFFIXES`."""
    return bool(model) and str(model).strip().casefold().endswith(CLOUD_SUFFIXES)


def model_on_machine_here(slug: str, model: str | None, endpoint: str | None, row: dict | None = None) -> bool:
    """THE ONE RULE FOR "ON THIS MACHINE" WHEN A MODEL IS NAMED: the endpoint is here (`on_machine_here`) and the model is not a remote one. Every label, gate
    and receipt that has the model asks this, so `ollama-local/gpt-oss:120b-cloud` is never called local."""
    return not remote_model(model) and on_machine_here(slug, endpoint, row)


def _router_ports() -> frozenset[int | None] | None:
    """Where a router listens, whichever row an owner points at it: the port each `forwards` row suggests,
    and the port it was granted at, which may be another. None when the grant store cannot be read."""
    routers = [r for r in catalog() if r.get("forwards")]
    try:
        granted = [hoststore.endpoint_for(r["slug"]) for r in routers if r.get("slug")]
    except hoststore.StoreError:
        return None
    urls = [*(r.get("suggest_base_url") for r in routers), *granted]
    return frozenset(_host_port(u)[2] for u in urls if u)


def on_machine_here(slug: str, endpoint: str | None, row: dict | None = None) -> bool:
    """Whether this call stays on this machine: a loopback host, or the exact host AND port
    an `on_machine: true` catalog row ships with. A row that `forwards` (a router or a gateway) is
    never on this machine, whatever its URL says, and neither is any endpoint on a router's port:
    a `custom` row pointed at the router is the router.

    Host and port, not host alone: the owner's router answers on `host.docker.internal` too, on
    another port, and goes to the cloud. The row ships in the build, which the program cannot rewrite.
    """
    row = row if row is not None else (provider(slug) or {})
    if row.get("forwards"):
        return False
    shipped = str(row.get("base_url") or "")
    here = _is_loopback(endpoint) or bool(row.get("on_machine") and shipped and endpoint and _host_port(endpoint) == _host_port(shipped))
    if not here:
        return False
    # An unreadable grant store could hide a router's port, so nothing counts as this machine.
    ports = _router_ports()
    return ports is not None and _host_port(endpoint)[2] not in ports


def preset_at(endpoint: str | None) -> dict | None:
    """The catalog preset whose suggested URL is this endpoint's host and port, or None: a `custom` row pointed at FreeLLMAPI is FreeLLMAPI."""
    if not endpoint:
        return None
    where = _host_port(endpoint)[1:]
    return next((row for row in catalog()
                 if row.get("suggest_base_url") and _host_port(row["suggest_base_url"])[1:] == where), None)


def refuse_container_loopback(url: str) -> None:
    """Refuse a loopback URL when this process is inside a container. There `localhost` is the container itself, not the owner's
    machine, so nothing answers it, and it would read as on this machine to the checks above."""
    if url and runtime.in_container() and (_split(url).hostname or "").lower() in runtime.LOOPBACK_SPELLINGS:
        raise NotAdmitted("inside OpenAssist, localhost is the container, not your computer — use host.docker.internal "
                          "to reach a program on this machine, for example http://host.docker.internal:3001/v1")


def resolve_base_url(slug: str, base_url: str | None = None,
                     row: dict | None = None) -> str | None:
    """Where this provider answers: the caller's URL, else the granted one, else the catalog's.

    A caller's URL is meant (`providers test --base-url` probes with it). The per-install store
    (ADR-034) makes the `custom` row usable (its catalog `base_url` is null) and may override a
    shipped URL (a LAN Ollama on another box). The catalog's value is the only one a fresh clone has.
    """
    if base_url:
        return base_url
    try:
        granted = hoststore.endpoint_for(slug)
    except hoststore.StoreError:
        # An unreadable store admits nothing; falling through to the catalog would widen a corrupt rail.
        raise NotAdmitted(
            f"the provider endpoint store could not be read, so no endpoint is resolved for "
            f"{slug!r}. It is written only by an approved enrolment; a malformed one means "
            f"the file was edited by hand.") from None
    if granted:
        return granted
    return (row if row is not None else provider(slug) or {}).get("base_url")


def _the_row_and_where_it_answers(slug: str, base_url: str | None) -> tuple[dict, str]:
    """Is there a row here at all, is it the right shape, and does it name an address?

    The refusals that come before any question about reach, each saying something other than "denied".
    """
    row = provider(slug)
    if row is None:
        known = ", ".join(sorted(r.get("slug", "?") for r in catalog())) or "(none)"
        raise NotAdmitted(
            f"{slug!r} is not in the provider catalog, so there is nothing to admit. "
            f"Known providers: {known}. A provider is a row in config/providers.json, not a "
            f"string a caller can invent.")

    # Every row left is a chat wire, so there is no second branch.

    endpoint = resolve_base_url(slug, base_url, row)
    if not endpoint:
        raise NotAdmitted(
            f"{slug!r} has no endpoint. The catalog row leaves `base_url` null on purpose — "
            f"it comes from your own enrolment — so enrol one: that files an approval card "
            f"showing the exact host, and nothing reaches it until somebody taps.")
    return row, endpoint


def assert_endpoint_admitted(
    slug: str,
    *,
    base_url: str | None = None,
    local_only: bool = False,
    env: dict[str, str] | None = None,
    enrolled: bool | None = None,
) -> tuple[dict, str]:
    """The conditions about where, not what a call costs. Returns (row, endpoint).

    Separate from `assert_provider_admitted` because model listing names no model and bills nothing,
    so pricing and budget cannot apply to it.
    """
    row, endpoint = _the_row_and_where_it_answers(slug, base_url)

    # The route admits it: measured from the URL, never the catalog's own `on_machine` claim, which
    # is the lie this check catches and which the `custom` row cannot know.
    on_machine = on_machine_here(slug, endpoint, row)
    # A contained route refuses rather than degrades. The sentence fits a `model_skip` row's 200 characters whole.
    if local_only and not on_machine:
        raise NotOnThisMachine(
            f"this route is pinned to this machine and {slug!r} answers at "
            f"{hoststore.redacted(endpoint)}, which is not, so it was refused.")
    _assert_endpoint_is_granted(slug, row, endpoint, on_machine)
    _assert_no_env_key(row, env)

    # Enrolled in the vault: not asked of an on-machine endpoint, which spends nothing (a loopback
    # LM Studio on `custom` needs no key). This decides whether a key is required; an enrolled one is still sent.
    if row.get("needs_key") and not on_machine:
        if enrolled is None:
            enrolled = _enrolled(slug)
        if not enrolled:
            raise NotAdmitted(
                f"{slug!r} needs a key and none is enrolled. Nothing is being guessed at: "
                f"this gate reads whether a credential is PRESENT, never what it is.")

    return dict(row), endpoint


def assert_provider_admitted(
    slug: str,
    *,
    model: str,
    base_url: str | None = None,
    local_only: bool = False,
    budget_remaining_usd: float | None = None,
    env: dict[str, str] | None = None,
    enrolled: bool | None = None,
) -> tuple[dict, str]:
    """Refuse unless all six conditions hold. Returns `(row, endpoint)` on success.

    The caller must use the returned endpoint: the endpoint a call uses has to be the one admitted,
    never re-derived from the request. `base_url` overrides the resolver for a caller that means
    one endpoint. `enrolled` is injectable so hostd skips a second vault read.

    `budget_remaining_usd=None` refuses a metered provider: indeterminate is a refusal, and a guess
    is a bill. An on-machine provider is not asked.

    This is the room's own reading of that number, not the enforcement: hostd's real check is
    `hostd/spend.py`'s atomic `reserve()`, with `assert_model_is_priced` asked first so the refusal
    reads the same wherever it fires.
    """
    row, endpoint = assert_endpoint_admitted(
        slug, base_url=base_url, local_only=local_only, env=env, enrolled=enrolled)
    if local_only and remote_model(model):
        raise NotOnThisMachine(
            f"this route is pinned to this machine and {model!r} is a cloud model: {slug!r} relays it to its own cloud, so it is refused here.")
    # Free is a thing a person declared, on a card they tapped (the flag's only writer), so the money
    # conditions below do not apply; no program can set it.
    if not on_machine_here(slug, endpoint, row) and not declared_free(slug, endpoint):
        _assert_metered_call_is_accountable(slug, model, budget_remaining_usd)
    return row, endpoint


def declared_free(slug: str, endpoint: str | None) -> bool:
    """Whether this endpoint is one a person approved a free-of-charge card for.

    Scheme, host and port are compared, not just the slug: otherwise one free grant would let a
    caller name any URL for that provider (`resolve_base_url` allows it) unmetered. An unreadable
    store answers False: every caller is deciding whether to relax a condition.
    """
    if not endpoint:
        return False
    try:
        if not hoststore.free_for(slug):
            return False
        granted = hoststore.endpoint_for(slug)
    except hoststore.StoreError:
        return False
    if not granted:
        return False
    return _host_port(endpoint) == _host_port(granted)


def _assert_endpoint_is_granted(slug: str, row: dict, endpoint: str,
                                on_machine: bool) -> None:
    """The sixth condition (ADR-034): an off-box endpoint is one somebody approved.

    Two sources only: the catalog row's shipped `base_url` (in the build, which the program cannot
    rewrite), and the per-install store, whose only writer is an approved `PROVIDER:endpoint` card
    that showed the exact URL. Without it, a `base_url` sent with a call would point the credential
    boundary at an arbitrary host with a real key attached. Loopback is exempt: it cannot leave the box.
    """
    if on_machine:
        return
    host_port = _host_port(endpoint)
    shipped_row = str(row.get("base_url") or "")
    if shipped_row and host_port == _host_port(shipped_row):
        return
    try:
        granted = hoststore.endpoint_for(slug)
    except hoststore.StoreError as exc:
        raise NotAdmitted(f"{exc}. No endpoint is admitted while it is unreadable.") from None
    # Per slug: a global host set would let approving a URL for `custom` admit it for `openai` too,
    # spending a different credential. And per scheme and port (`_host_port`): `example.com:443`
    # must not admit `:8443` or plain `http://`. A bare host on the card equals an explicit `:443`.
    if granted and _host_port(granted) == host_port:
        return
    raise NotAdmitted(
        f"{hoststore.redacted(endpoint)} is not an endpoint anyone approved for {slug!r}. "
        f"A host reaches this lane one of two ways: it ships in the catalog row, or "
        f"somebody taps an approval card that names it — `openassist providers enrol {slug} "
        f"--base-url <url>` files that card. The program cannot widen this by itself, which "
        f"is the point.")


def _assert_no_env_key(row: dict, env: dict[str, str] | None) -> None:
    """Refuse a provider key in the environment: product keys live in the vault, and the exported
    one is the one that leaks into a child process. An empty string counts as set, as the SDKs read it."""
    environ = os.environ if env is None else env
    env_key = row.get("env_key")
    if env_key and env_key in environ:
        raise NotAdmitted(
            f"{env_key} is set in this process's environment. A provider key belongs in the "
            f"vault and reaches the request at call time — `openassist vault` shows what is held. "
            f"An exported key is a second source of truth for the same credential, and the "
            f"one that leaks into a child process is always the exported one.")


def assert_model_is_priced(model: str) -> None:
    """Priced: refuse a model with no rate in `core/cost/pricebook.json`, before any request naming
    it is built. The recorded cost is the ledger's whole claim. hostd's `reserve()` asks this same
    function first, so the sentence is the same whichever door refused.

    The sentence is the owner's, on the chat's own line: what happened and the one tick that fixes it. An unpriced model given a
    silent cheap tier is worse than a run that did not happen (the cost would read 0.00 because nobody could price it, not because it
    was free), so the only way on is the owner's own "Free" on the provider's row, which puts that statement on a card.
    """
    if estimate_cost(model, 1, 1) is None:
        raise NotAdmitted(f"OpenAssist has no price for {model}, so it did not call it. "
                          f"If it costs nothing, tick Free on its row in Models.")


def _assert_metered_call_is_accountable(slug: str, model: str,
                                        budget_remaining_usd: float | None) -> None:
    """The two conditions that only apply once money is involved: priced and headroom (indeterminate refuses)."""
    assert_model_is_priced(model)
    if budget_remaining_usd is None:
        raise NotAdmitted(
            f"how much budget is left for {slug!r} was not established, so this call is "
            f"refused. Indeterminate is a refusal here by design: a caller who has "
            f"not established what is left has not established that there is any.")
    if budget_remaining_usd <= 0:
        raise NotAdmitted(
            f"the budget for metered calls is exhausted ({budget_remaining_usd:.4f} USD "
            f"left), so {slug!r} will not be called.")


def needs_a_key(slug: str, base_url: str | None = None) -> bool:
    """Whether an enrolment matters for this call: an on-machine endpoint spends and exposes nothing."""
    try:
        row, endpoint = _the_row_and_where_it_answers(slug, base_url)
    except NotAdmitted:
        return True          # unresolvable: let the gate refuse, in its own words
    return bool(row.get("needs_key")) and not on_machine_here(slug, endpoint, row)


def _enrolled(slug: str) -> bool:
    """Whether a key is held for this provider. Presence, never the value. Raises `NotAdmitted` for a store that cannot be read.

    `status()`, never `get()`: `status` is pinned to a metadata allowlist (`tests/security/test_vault.py`),
    and `tests/security/test_admission.py` asserts this module never calls `get`.
    """
    try:
        store = vault.LocalEncryptedStore(who="core", because="admission:key-presence")
        return bool(store.status(PROVIDER_MOUNT, slug).get("present"))
    except vault.VaultError as exc:
        # Refusing on an indeterminate answer is the same clause as the budget one above, and it is not said as
        # a missing key: the owner would be sent to enrol one that is there.
        raise NotAdmitted(
            f"whether a key is held for {slug!r} could not be read ({exc}), so this call is refused.") from None
