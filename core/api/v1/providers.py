"""`/api/v1/providers` (ADR-034). `enrol` stores a KEY at once but files an APPROVAL for an
ENDPOINT, the one runtime widening of where content may go (`core/security/rails.OVERLAY_KEYS`
refuses every other). NO ROUTE HERE HOLDS A KEY LONGER THAN ONE CALL OR READS ONE BACK.
"""

from __future__ import annotations

import contextlib
import os
import re

from fastapi import Body, HTTPException, Request

from core.api.v1._base import guarded, router, _conn, _decider, _writable
from core.api.v1.account import presented_password, require_presence
from core.security import presenceacts
from core.clients import hostd as hostd_mod
from core.api.v1.windowfacts import window_facts
from core.config.roles import LOCAL_PROVIDER_SLUG
from core.cost import metering as metering_mod
from core.inference import chain as chain_mod
from core.inference import daemon as daemon_mod
from core.inference import ollama_reach
from core.inference import listing as listing_mod
from core.inference import modelcache as modelcache_mod
from core.inference import probe as probe_mod
from core.inference import proxy_refusal
from core.inference import refusal as refusal_mod
from core.inference import resolve as resolve_mod
from core.inference import window as window_mod
from core.inference import model as model_mod
from core.inference.model import ModelUnavailable
from core.security import admission as admission_mod
from core.security import audit as audit_mod
from core.security import hoststore as hoststore_mod
# NO `vault` IMPORT, and its absence is the rail: every provider-key write is a courier call to the
# process that holds the secrets volume. A vault import reappearing here is the regression.


#: A body that is a page (an HTML error from a proxy in front of the endpoint), whose words would not read as a sentence.
_MARKUP_BODY = re.compile(r"<\s*(?:!doctype|html|head|body)\b", re.IGNORECASE)


def _held() -> dict[str, dict]:
    """What the process that holds the keys says it holds: presence and metadata, never a value, ASKED ONCE PER LISTING. With the secrets volume in
    `vault` alone, a local read says "no key" for all. A refusal or no answer is nothing held."""
    try:
        return hostd_mod.providers_held()
    except (hostd_mod.HostdRefused, hostd_mod.HostdUnavailable):
        return {}


def _in_use() -> set[str] | None:
    """The `<slug>/<model>` names a role still asks, so a model dropped from every role does not hold its provider's pill at Not answering. None when no
    role could be read: that says nothing of which models are asked, and "none are" would hide the pill."""
    names: set[str] = set()
    read = False
    for role in resolve_mod.ROLES:
        try:
            names.update(chain_mod.spell(slug, model) for slug, model in resolve_mod.resolve(role).members)
        except Exception:                                                   # noqa: BLE001
            continue
        read = True
    return names if read else None


def _proxy_listed() -> dict[str, bool] | None:
    """`{slug: listed}` for the hosts the owner typed, as the vault's proxy list says (`hostd/proxylist.py`); None when it could not be asked."""
    try:
        return {row.slug: row.listed for row in hostd_mod.egress_hosts(timeout=5.0).hosts}
    except (hostd_mod.HostdRefused, hostd_mod.HostdUnavailable, ValueError):
        return None


def _tell_the_proxy(request: Request, slug: str, url: str, *, key_stored: bool = False) -> str | None:
    """Hand the vault the address the owner just saved and the password they proved it with, so its proxy may carry the host once the card is
    approved. The vault checks the password itself. None when it took it; else the sentence the owner reads."""
    password = presented_password(request)
    if password is None:
        return ("The vault's proxy was not told about this address: that takes your account password, which this request did not carry. "
                "Save it from Settings → Models to let calls through.")
    try:
        hostd_mod.egress_put(slug, url, password)
    except hostd_mod.HostdRefused as exc:
        said = exc.detail.get("detail") if isinstance(exc.detail, dict) else None
        if isinstance(exc.detail, dict) and exc.detail.get("error") == "proxy_refuses":
            # AN ADDRESS THE PROXY CAN NEVER CARRY files no card: approving it could not make it answer.
            raise HTTPException(400, f"The vault's proxy cannot carry this address. {said}" + (" The key was stored." if key_stored else "")) from None
        return f"The vault's proxy was not told about this address: {said or exc.detail}"
    except hostd_mod.HostdUnavailable as exc:
        return f"The vault's proxy was not told about this address ({exc}). Save it again once the vault answers."
    return None


def _forget_what_it_said(request: Request, slug: str) -> None:
    """A new key or endpoint answers nothing yet: the refusal the old one drew, and the answers it gave, go."""
    with contextlib.closing(_writable(request)) as conn:
        refusal_mod.clear(conn, slug, forget_answers=True)


def _note_listing(request: Request, slug: str, refused: str | None) -> None:
    """What a listing says of the key, written where the chain reads it: accepted lifts a refusal, `refused` (a line with no
    provider body) records one. Only the provider's own 401 or 403 is called here: hostd's (a closed gate, a lapsed bearer) says
    nothing of the key."""
    with contextlib.closing(_writable(request)) as conn:
        if refused is None:
            chain_mod.mark_ok(conn, chain_mod.Member(slug, ""))
        else:
            refusal_mod.mark(conn, slug, [""], line=refused)


def _stop(said: str) -> str:
    """The full stop after a quote of what an endpoint said, unless those words already end in a stop: one, never two."""
    return "" if said.endswith((".", "!", "?", "\u2026")) else "."


def _name(slug: str) -> str:
    """The catalog's name as a person says it, cut at its dash or bracket (`frontend/src/kernel/lib/words.providerWord`)."""
    try:
        name = str((admission_mod.provider(slug) or {}).get("name") or "")
    except admission_mod.NotAdmitted:
        name = ""
    return re.split(r"\s*[—(]", name)[0] or slug


def _row(cat: dict, granted: dict[str, dict], held: dict[str, dict], *, auth: str = "unknown", known_as: str | None = None,
         trouble: dict | None = None, denied: bool = False) -> dict:
    """One catalog row as the screen needs it. `state` is composed here, not in the client: it
    depends on the vault and the endpoint store, which a client cannot read. `auth` is what the provider
    last said of the key (`refusal.standing`), `known_as` the preset this row's endpoint really is, and `trouble` what the provider's own
    models last said when every try failed (`chain.provider_trouble`): a provider that answers 502 to each turn is not connected. `denied` is whether the
    owner's last answer to this provider's address card was no, so the row can say the address was not allowed rather than that it has none."""
    slug = str(cat.get("slug") or "")
    kind = str(cat.get("kind") or "api")
    endpoint = granted.get(slug, {}).get("base_url") or cat.get("base_url")
    needs_key = bool(cat.get("needs_key"))
    has_key = bool(held.get(slug, {}).get("enrolled")) if needs_key else True
    on_machine = admission_mod.on_machine_here(slug, endpoint, cat) if endpoint else False

    if not endpoint:
        state = "needs-endpoint"
    elif needs_key and not has_key and not on_machine:
        state = "needs-key"
    else:
        state = "ready"

    return {
        "slug": slug,
        "name": cat.get("name"),
        "group": cat.get("group") or "custom",
        "kind": kind,
        "wire": cat.get("wire"),
        "base_url": endpoint,
        "on_machine": on_machine,
        "needs_key": needs_key,
        "has_key": has_key,
        # WHERE the endpoint came from: a shipped endpoint and one the owner approved are different
        # facts about the same row, and the second is the one somebody revokes.
        "endpoint_source": ("approved" if slug in granted
                            else "shipped" if cat.get("base_url") else None),
        "endpoint_denied": denied and slug not in granted,
        "granted": granted.get(slug),
        "state": state,
        "last_auth": auth,
        "trouble": trouble,
        # A hint for the sheet, never an endpoint: nothing reaches a host until its card is approved.
        "suggest_base_url": cat.get("suggest_base_url"),
        "suggest_chain_head": cat.get("suggest_chain_head"),
        "known_as": known_as,
        "why": cat.get("why"),
    }


@router.get("/providers")
def providers(request: Request) -> dict:
    """The catalog plus what this install has done with it. No key and no key-shaped field:
    `has_key` is presence, so a surface can say "configured" without saying what."""
    try:
        cat = admission_mod.catalog()
    except admission_mod.NotAdmitted as exc:
        raise HTTPException(503, str(exc)) from None
    try:
        granted = {r["slug"]: r for r in hoststore_mod.endpoints()}
    except hoststore_mod.StoreError as exc:
        raise HTTPException(503, str(exc)) from None
    held = _held()
    listed = _proxy_listed()
    with contextlib.closing(_conn(request)) as conn:
        health = chain_mod.health(conn)
        refused_cards = audit_mod.endpoint_cards_denied(conn)
    in_use = _in_use()
    rows = []
    for row in cat:
        slug = str(row.get("slug") or "")
        preset = None if row.get("suggest_base_url") else admission_mod.preset_at(
            granted.get(slug, {}).get("base_url") or row.get("base_url"))
        rows.append(_row(row, granted, held, auth=refusal_mod.standing(health, slug), known_as=preset and preset.get("slug"),
                         trouble=chain_mod.provider_trouble(health, slug, in_use=in_use), denied=slug in refused_cards))
        # WHETHER THE VAULT'S PROXY CARRIES THE HOST the owner saved for it: None when they saved none, or the vault could not say.
        rows[-1]["proxy_listed"] = None if listed is None else listed.get(slug)
    return {
        "providers": rows,
        # The screen groups by these, in this order; sent so that no client invents its own.
        "groups": ["local", "cloud", "custom"],
    }


@guarded.post("/providers/{slug}/enrol")
def providers_enrol(slug: str, request: Request, body: dict = Body(default={})) -> dict:
    """A key goes in the vault now; an endpoint files an approval and waits. THE ASYMMETRY IS THE
    DESIGN: a key comes IN and widens nothing, an endpoint adds a place for notes to go."""
    try:
        cat = admission_mod.provider(slug)
    except admission_mod.NotAdmitted as exc:
        raise HTTPException(503, str(exc)) from None
    if cat is None:
        raise HTTPException(404, f"{slug!r} is not in the provider catalog")
    out: dict = {"slug": slug, "key_stored": False, "approval": None}
    try:
        admission_mod.refuse_container_loopback(str(body.get("base_url") or "").strip())
    except admission_mod.NotAdmitted as exc:
        raise HTTPException(422, str(exc)) from None
    typed = str(body.get("base_url") or "").strip()
    if typed:
        try:
            hoststore_mod.normalise_base_url(typed)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    elif not str(body.get("key") or "").strip():
        raise HTTPException(400, "send a key, a base_url, or both — this call did neither")
    # THE PASSWORD IS ASKED AFTER THE CHECKS OF THE REQUEST'S OWN SHAPE (rt-31): the catalog, an address the product refuses and an empty
    # call each say so first. Nothing past here is answered before it: whether a key is held or an endpoint is set stays behind it.
    # A NEW ADDRESS CARRIES THE PASSWORD ITSELF, in the first-run steps too: the vault checks it before its proxy takes the host (`_tell_the_proxy`), so one saved
    # without it could not answer once its card was approved.
    require_presence(request, high_stakes=True, act=presenceacts.provider(slug, typed or None), grace=not typed)

    key = str(body.get("key") or "").strip()
    if key:
        # HANDED TO CREDENTIALS, not written here. See `hostd_mod.provider_key_put`.
        try:
            hostd_mod.provider_key_put(slug, key)
        except hostd_mod.HostdRefused as exc:
            raise HTTPException(400 if exc.status == 400 else 503,
                                f"the key could not be stored: {exc.detail}") from None
        except hostd_mod.HostdUnavailable as exc:
            raise HTTPException(503, f"the key could not be stored: {exc}") from None
        out["key_stored"] = True
        _forget_what_it_said(request, slug)
    # `key` is not referenced past this point and appears in nothing returned: a masked suffix or a
    # logged key length is how a credential reaches a log file.

    base_url = str(body.get("base_url") or "").strip()
    if base_url:
        try:
            url = hoststore_mod.normalise_base_url(base_url)
            already = hoststore_mod.endpoint_for(slug)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except hoststore_mod.StoreError as exc:
            raise HTTPException(503, str(exc)) from None
        # THE DECLARATION IS PART OF WHAT IS BEING DECIDED, not just the URL: the short-circuit
        # below stops a re-saved form filing a second card, but an unchanged URL with a changed
        # `free` is a new decision and gets its own card.
        wants_free = bool(body.get("free"))
        try:
            declared = hoststore_mod.free_for(slug)
        except hoststore_mod.StoreError as exc:
            raise HTTPException(503, str(exc)) from None
        # THE PROXY HEARS OF EVERY SAVED ADDRESS, a re-saved one too (the Models page's Allow sends the approved one again): it carries the host once the
        # card for exactly this URL is approved, never before.
        proxy_says = _tell_the_proxy(request, slug, url, key_stored=out["key_stored"])
        if url == already and wants_free == declared:
            out["base_url"] = url
            out["note"] = (f"The vault's proxy carries {hoststore_mod.host_of(url)} for {slug}: it lists its models in a few seconds."
                           if proxy_says is None else f"{slug} already answers at {url}; nothing to approve.")
        else:
            host = hoststore_mod.host_of(url)
            # ONTO THE CARD, never onto the row from here: `free` switches off the pricebook
            # requirement and the budget check, so it is a claim a PERSON makes and approves, and
            # the only path from this field to the store runs through a card that spells it out.
            with contextlib.closing(_writable(request)) as c:
                filed = audit_mod.file_provider_endpoint(
                    c, slug=slug, base_url=url, host=host, by=_decider(request),
                    free=wants_free)
            out["approval"] = filed
            out["base_url"] = url
            # A CARD ALREADY WAITING IS NOT THIS CARD: `file_provider_endpoint` dedups on the slug
            # and files nothing, so the note below has to say what the waiting card carries.
            if filed is not None:
                out["note"] = (f"Waiting in Approvals: the card shows {host}, and nothing "
                               f"reaches it until you allow it.")
            else:
                # WHAT THE WAITING CARD ACTUALLY SAYS, read off it: a sentence about what a person
                # would be approving has to be read off the thing they will approve.
                with contextlib.closing(_writable(request)) as c:
                    already_free = audit_mod.declared_free_on_the_pending_card(c, slug)
                out["note"] = (
                    f"Already waiting for a decision on {host}, and that card does not "
                    f"carry this declaration. Deny it and enrol again."
                    if wants_free and already_free is False
                    else f"Already waiting for a decision on {host}.")
        if proxy_says:
            out["proxy"] = proxy_says
            out["note"] = f"{out.get('note') or ''} {proxy_says}".strip()
    elif not out["key_stored"]:
        raise HTTPException(400, "send a key, a base_url, or both — this call did neither")

    # THE PICKER FILLS ON SAVE (`providers_forget` clears the same cache). Short timeout because
    # somebody is waiting, and `None` rather than 0 because an endpoint still pending its approval
    # card refuses this and SHOULD.
    out["models_cached"] = modelcache_mod.refresh_models(slug, timeout=8.0)

    return out


@guarded.post("/providers/{slug}/test")
def providers_test(slug: str, request: Request, body: dict = Body(default={})) -> dict:
    """ONE real call: "configured" is a claim, answering once is a fact. `GET /providers` reports
    presence, not validity."""
    model = str(body.get("model") or "").strip()
    if not model:
        raise HTTPException(
            400, "a model name is required: this makes a real call, and which model it bills "
                 "is not something to guess at.")
    if body.get("tools"):
        # `{"tools": true}` ASKS THE OTHER QUESTION INSTEAD, after the first answered (a call of its own, so each keeps the client's wait): whether the model answers with a call when
        # offered one tool that does nothing. Nothing runs and no card is filed (`probe.NOOP_TOOL`); `null` is "could not be checked", never "cannot".
        try:
            tools = probe_mod.takes_tools(slug, model, budget_remaining_usd=body.get("budget_remaining_usd", 1.0))
        except admission_mod.NotAdmitted:
            tools = None                                                    # the gate said no: nothing is known about the model
        return {"slug": slug, "model": model, "tools": tools}
    try:
        answer = probe_mod.probe(slug, model, budget_remaining_usd=body.get("budget_remaining_usd", 1.0))
    except admission_mod.NotAdmitted as exc:
        # The refusal already carries the gate's own sentence naming the failed condition, and
        # forwarding it is the whole value: a bare "failed" sends somebody to a vendor status page
        # for a configuration problem.
        raise HTTPException(400, str(exc)) from None
    except ModelUnavailable as exc:
        # An HTTP status means hostd or the provider answered and said no; none means nothing answered at all. The proxy's refusal names the host and the fix.
        if where := proxy_refusal.configured(exc.unreached, admission_mod.configured_urls()):
            raise HTTPException(400 if exc.status else 503, proxy_refusal.says(**where)) from None
        # THE PROXY DID NOT ANSWER, SO THE PROVIDER WAS NEVER ASKED: its refusal is not the line.
        if exc.proxy_down:
            raise HTTPException(503, proxy_refusal.down_says()) from None
        if not exc.status:
            raise HTTPException(503, str(exc)) from None
        # THE PROVIDER'S OWN WORDS ARE NOT THIS PRODUCT'S SENTENCE: `str(exc)` may carry the provider's body (`ModelUnavailable`), so the refusal is coded
        # `provider_refused` and a screen shows its own line, with these words only under Details (`Trial.plainError`).
        raise HTTPException(400, {"error": "provider_refused", "detail": str(exc)}) from None
    answered = answer.get("model")
    # ANSWERING ONCE IS NOT CHAT READY when Ollama holds the model with less than this install plans a turn for: the first message is refused
    # for it, so the test says the refusal's own fix now. Asked after the call, which loaded the model, so the daemon's number is read fresh.
    daemon_mod.forget(slug)
    short = window_mod.daemon_is_short(model, slug).strip()
    # THE ROUTER CAN SUBSTITUTE A MODEL (its `auto` row does, by design), so
    # `requested`/`substituted` let the Settings card say so instead of a person finding out from
    # the ledger.
    return {"slug": slug, "ok": True, "requested": model, "model": answered,
            "substituted": bool(answered) and answered != model,
            "wire": answer.get("wire"), "latency_ms": answer.get("latency_ms"),
            "tokens_in": answer.get("tokens_in"), "tokens_out": answer.get("tokens_out"),
            "said": str(answer.get("text") or "")[:200], "window_short": short or None}


@router.get("/providers/{slug}/models")
def providers_models(slug: str, request: Request) -> dict:
    """What the endpoint says it can run, asked through hostd where the key is: this route holds no
    credential, so it could not make the call itself."""
    try:
        answer = listing_mod.list_models(slug)
    except hostd_mod.HostdRefused as exc:
        by_hostd = isinstance(exc.detail, dict) and bool(exc.detail.get("by_hostd"))
        # A 403 THAT NAMES THE HOST is the endpoint's word on this machine's address, not on the key: no key is marked refused for it.
        if exc.status in (401, 403) and not by_hostd and not refusal_mod.about_the_host(exc.status, str(exc)):
            _note_listing(request, slug, f"the provider answered {exc.status} to a listing")
        # THE ENDPOINT'S OWN SERVER ERROR IS NOT THE OWNER'S MISTAKE: a 400 told the screen it had asked wrongly. A bad gateway, in a sentence of ours, and what the endpoint said
        # after it, as `provider_said` redacts it (a body that is markup says nothing), quoted so the screen draws it as the endpoint's words and not ours.
        if exc.status >= 500 and not by_hostd:
            said = "" if _MARKUP_BODY.search(str(exc)) else model_mod.provider_said(str(exc))
            raise HTTPException(502, f"{slug} answered {exc.status} when asked what it serves: the endpoint is failing, not your request."
                                     + (f" It said: \u201c{said}\u201d{_stop(said)}" if said else "")) from None
        # hostd's own "could not be reached" (a daemon that is stopped) is a sentence too: the wire's line carries hostd's JSON body, which the screen drew as it came.
        if exc.status == 502 and by_hostd and (where := proxy_refusal.configured(exc.detail.get("unreached"), admission_mod.configured_urls())):
            raise HTTPException(503, proxy_refusal.says(**where)) from None
        if exc.status == 502 and by_hostd and exc.detail.get("proxy_down"):
            raise HTTPException(503, proxy_refusal.down_says()) from None
        if exc.status == 502 and by_hostd:
            if slug == LOCAL_PROVIDER_SLUG:
                # THE DOCTOR'S FIX, IN ITS WORDS (`ollama_reach`): on Linux the cause is Ollama on loopback, which "check that it is running" never finds.
                raise HTTPException(503, {"error": ollama_reach.CODE, "detail": ollama_reach.unreachable(_name(slug), os.environ.get(ollama_reach.BIND_ENV) or None)}) from None
            raise HTTPException(503, f"{slug} could not be reached. If it runs on this machine, check that it is running.") from None
        raise HTTPException(400, str(exc)) from None
    except hostd_mod.HostdUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    _note_listing(request, slug, None)
    # CACHED HERE, because this route is the screen's "Fetch available models" button and the
    # model-role levers are enum settings whose `choices` are validated on write: without a cache a
    # picker could show a name the registry would refuse to store. A person asked, so an empty
    # answer empties the list.
    answer["cached"] = modelcache_mod.cache_the_listing(slug, answer)
    # Each model says its window; a row on this machine says none (`window_facts`). A MODEL THAT CANNOT CHAT IS NOT LISTED (`metering.chat_capable`: the
    # pricebook's embedders), so no picker that reads this list offers it for chat; the cache above keeps it for the note-search lever.
    answer["models"] = [{**row, **({"window": facts} if (facts := window_facts(slug, str(row.get("id") or ""))) else {})} for row in answer.get("models") or []
                        if metering_mod.chat_capable(str(row.get("id") or ""))]
    return answer


@guarded.post("/providers/{slug}/window")
def providers_window(slug: str, body: dict = Body(...)) -> dict:
    """The owner's word for how much one request to a model may hold, for an endpoint that publishes no `context_length` (where one is published the owner's number outranks it): `{model, tokens}`, `tokens`
    null to take it back. It moves where a conversation compacts and what a too-long turn is refused at, and nothing about which models may be called.
    A row on this machine is held to its daemon's number and the install's (`core/inference/window`), so it has no window to write."""
    model = str(body.get("model") or "").strip()
    if window_mod.local_window(slug) is not None:
        raise HTTPException(400, f"{slug} runs on this machine: its window is what the daemon loaded and `agent.local_window_tokens` says, not a number to write here")
    try:
        modelcache_mod.set_owner_window(slug, model, body.get("tokens"))
    except LookupError:
        raise HTTPException(404, f"{slug} lists no model {model!r}: fetch its models first") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"slug": slug, "model": model, **(window_facts(slug, model) or {})}


@guarded.delete("/providers/{slug}")
def providers_forget(slug: str, request: Request) -> dict:
    """Forget the key and the endpoint. NO APPROVAL: withdrawing reach is rail 6's shape (what
    leaves the box stops for a tap, what stops leaving does not), as in `hoststore.revoke`."""
    # A revocation that waited on a decision would be pending in exactly the window somebody is
    # revoking for.
    forgot_key = False
    with contextlib.suppress(hostd_mod.HostdRefused, hostd_mod.HostdUnavailable):
        forgot_key = bool(hostd_mod.provider_key_forget(slug).get("forgotten"))
    with contextlib.suppress(hostd_mod.HostdRefused, hostd_mod.HostdUnavailable, ValueError):
        hostd_mod.egress_forget(slug)
    try:
        forgot_endpoint = hoststore_mod.revoke(slug)
    except hoststore_mod.StoreError as exc:
        raise HTTPException(503, str(exc)) from None
    # The cached listing goes too, or a picker goes on offering models from an endpoint this
    # install no longer holds a key or a URL for.
    modelcache_mod.forget(slug)
    _forget_what_it_said(request, slug)
    return {"slug": slug, "key_forgotten": forgot_key,
            "endpoint_forgotten": forgot_endpoint,
            "note": ("nothing was held for this provider"
                     if not (forgot_key or forgot_endpoint)
                     else "forgotten — enrol again to use it")}
