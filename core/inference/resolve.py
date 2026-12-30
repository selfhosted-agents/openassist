"""Which models answer, decided in one place: `resolve(role, ...)`, for the five roles the owner sees.

* `chat`: `models.chain`; the turn's pick (`request.provider`) is a one-member chain that beats it.
* `background`: `models.background`, unset is `auto` (`autos.background`); a turn's pick beats it too.
* `reader`: `models.reader_class`; reads untrusted pages, so the turn's pick never reaches it.
* `utility`: `models.utility`, else the first local model by name.
* `summariser`: `models.summariser`; unset is the run's own model.

Unset roles carry `auto_means` (invariant 6). No role resolves to a model the owner did not enrol or install.
Pure given `dial=` and the model cache."""

from __future__ import annotations

from dataclasses import dataclass

from core.config import routing as dial_mod
from core.config.roles import FOLLOWS_CHAT, LOCAL_PROVIDER_SLUG, ON_THIS_MACHINE
from core.inference import autos
from core.inference.router import NO_MODEL_REFUSAL

__all__ = ["Resolved", "ROLES", "READER_CLASSES", "READER_KEY", "SUMMARISER_KEY", "SUMMARISER_AUTO", "resolve", "task_chain", "role_model", "role_for", "picked", "RULE_TURN_PICK",
           "RULE_ROLE_CHAIN", "RULE_AUTO", "RULE_REFUSE", "NO_LOCAL_MODEL", "NO_LOCAL_BACKGROUND", "NO_READER_MODEL"]

ROLES = dial_mod.Dial.ROLES

#: The reader's lever and the words it takes besides a named `<slug>/<model>`: `auto` is what nothing-picked means.
READER_KEY = "models.reader_class"
SUMMARISER_KEY = "models.summariser"
#: What an unset summariser means, in the words the Models page prints.
SUMMARISER_AUTO = "your chat model"
READER_CLASSES = ("auto", "local", "chat")

RULE_TURN_PICK = "turn-pick"
RULE_ROLE_CHAIN = "role-chain"
RULE_AUTO = "auto"
RULE_REFUSE = "refuse-no-model"

NO_LOCAL_MODEL = "no model on this machine is chosen for utility work"
NO_LOCAL_BACKGROUND = "your background jobs are set to stay on this machine and no model on it is chosen"
NO_READER_MODEL = "no chat model is set and no model on this machine is chosen to read pages with"

Members = autos.Members

#: The roles a turn's own pick may take over. The reader holds untrusted pages, and the utility model is the owner's own pick for small chores.
_PICKABLE = ("chat", "background")


@dataclass(frozen=True)
class Resolved:
    #: `(provider slug, model)` pairs, in order; empty means nobody may answer.
    members: Members
    role: str
    #: One line saying how the members were chosen; the refusal's words when there are none.
    why: str
    #: Which rule decided, one of the `RULE_*` names.
    rule: str
    #: What `auto` means today, in words, when the owner set nothing and the role answers by rule; "" otherwise.
    auto_means: str = ""
    #: True when the chain holds "stay on this machine" (`ON_THIS_MACHINE`): contained, never retried on the
    #: chat chain.
    pinned_here: bool = False
    #: The chat chain's backups that do not answer because the owner never kept them (`Dial.chain_kept`).
    held_back: Members = ()


def picked(request) -> tuple[str, str] | None:
    slug, model = getattr(request, "provider", None) or (None, None)
    return (slug, model) if slug and model else None


def role_for(request) -> str:
    """A request's own `role` (a background task's), else `chat`."""
    return getattr(request, "role", None) or "chat"


def _owner(role: str, members: Members, where: str) -> Resolved:
    return Resolved(members, role, f"the {where} in Settings → Models", RULE_ROLE_CHAIN)


def _expanded(members: Members, chat: Members) -> Resolved | None:
    """A background chain's markers made models: `ON_THIS_MACHINE` the local model, `FOLLOWS_CHAT` the chat
    chain. With nothing left, a refusal in the owner's words, never another provider's model. None when there
    is no marker."""
    here, follows = tuple(ON_THIS_MACHINE.split("/")), tuple(FOLLOWS_CHAT.split("/"))
    if here not in members and follows not in members:
        return None
    local = autos.local_model()
    out: list[tuple[str, str]] = []
    for member in members:
        out.extend(((LOCAL_PROVIDER_SLUG, local),) if member == here and local else chat if member == follows else (() if member == here else (member,)))
    pinned = here in members
    if not out:
        return Resolved((), "background", NO_LOCAL_BACKGROUND if pinned else NO_MODEL_REFUSAL, RULE_ROLE_CHAIN, pinned_here=pinned)
    return Resolved(tuple(dict.fromkeys(out)), "background", "the background chain in Settings → Models", RULE_ROLE_CHAIN, pinned_here=pinned)


def _auto(role: str, members: Members, means: str, refusal: str) -> Resolved:
    if not members:
        return Resolved((), role, refusal, RULE_REFUSE, means)
    return Resolved(members, role, f"nothing is set, so auto answers: {means}", RULE_AUTO, means)


def _reader(dial, rows) -> Resolved:
    value = dial.reader()
    if value == "auto":
        members, means = autos.reader(dial.model_chain("chat"))
        return _auto("reader", members, means, NO_READER_MODEL)
    if value == "local":
        model = autos.local_model()
        return (_owner("reader", ((LOCAL_PROVIDER_SLUG, model),), "page reader") if model
                else Resolved((), "reader", NO_LOCAL_MODEL, RULE_REFUSE))
    if value == "chat":
        chat = dial.model_chain("chat")
        return (_owner("reader", chat[:1], "page reader (your chat model)") if chat
                else Resolved((), "reader", NO_MODEL_REFUSAL, RULE_REFUSE))
    slug, _, model = value.partition("/")
    if slug and model:
        return _owner("reader", ((slug, model),), "page reader")
    return Resolved((), "reader", f"{value!r} is not a reader class — pick local, chat or an enrolled model in Settings → Models",
                    RULE_REFUSE)


def _kept_chat(dial) -> Members:
    """The chat chain as it answers: without a backup nobody kept (as `resolve("chat")` holds it back), so a background task or a helper that falls back to chat never
    reaches the model the Models page says will not answer."""
    chain = dial.model_chain("chat")
    return chain if getattr(dial, "chain_kept", lambda: True)() else chain[:1]       # a dial with no record keeps its chain


def resolve(role: str, *, request=None, dial=None, rows=None) -> Resolved:
    """The members that may answer `role`, how they were chosen and what `auto` means. `rows` is accepted,
    unread."""
    pick = picked(request) if request is not None and role in _PICKABLE else None
    if pick is not None:
        return Resolved((pick,), role, f"you picked {pick[1]} on {pick[0]}", RULE_TURN_PICK)
    dial = dial_mod.current() if dial is None else dial
    if role == "reader":
        return _reader(dial, rows)
    set_by_owner = dial.model_chain(role)
    if role == "chat" and set_by_owner and not getattr(dial, "chain_kept", lambda: True)():       # a dial with no record keeps its chain
        # A backup nobody kept does not answer: the first model answers alone and the Models page offers the
        # rest.
        rest = set_by_owner[1:]
        names = ", ".join(model for _, model in rest)
        return Resolved(set_by_owner[:1], role, f"the chat chain in Settings → Models; {names} {'is' if len(rest) == 1 else 'are'} listed behind it "
                        "and will not answer until you keep it there", RULE_ROLE_CHAIN, held_back=rest)
    if set_by_owner:
        if role == "background" and (marked := _expanded(set_by_owner, _kept_chat(dial))) is not None:
            return marked
        return _owner(role, set_by_owner, f"{role} chain" if role not in ("utility", "summariser") else f"{role} model")
    if role == "background":
        members, means = autos.background(_kept_chat(dial))
        return _auto(role, members, means, NO_MODEL_REFUSAL)
    if role == "utility":
        members, means = autos.utility()
        return _auto(role, members, means, NO_LOCAL_MODEL)
    if role == "summariser":
        return Resolved((), role, "no summariser is set, so a chat's checkpoint is written by the model that chat runs on", RULE_AUTO, SUMMARISER_AUTO)
    return Resolved((), role, NO_MODEL_REFUSAL, RULE_REFUSE)


def task_chain(role: str, *, dial=None) -> Resolved:
    """What a task dispatches over: `resolve(role)`, except that a `background` cleared since routing answers
    on the chat chain. `auto` for `background` is the memory jobs', never a task's."""
    got = resolve(role, dial=dial)
    if role == "background" and got.rule != RULE_ROLE_CHAIN:
        got = resolve("chat", dial=dial)
    return got


def role_model(role: str) -> tuple[str | None, str | None]:
    """`(slug, model)` of a role's head, or `(None, None)`, for callers that name one model, never for a turn.
    Never raises: an unreadable overlay resolves to unset.
    """
    try:
        members = resolve(role).members
    except Exception:                                                     # noqa: BLE001
        return (None, None)
    return members[0] if members else (None, None)
