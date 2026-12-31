"""`/api/v1/plugins`, `/plugins/checked` and `/plugins/{name}`: what the Plugins page and a plugin's page read (`docs/specs/plugins.md`).

All three are the owner's reads, behind the bearer like the rest. The use case is `core.plugins.app.pages`; this module wires what it
reads: the plugin store, the checked list, the sentinel's `/healthz`, the vault's yes or no, the gateway's record for the day's calls,
the approvals queue for the cards waiting and whether the plugin's latest call found its key refused (`plugin_key_refused`). `/plugins/checked` is registered before `/plugins/{name}`, and `checked` is a name the store
refuses, so the one route can never be shadowed by a plugin.
"""

from __future__ import annotations

import contextlib
import functools
from collections import Counter
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Request

from core import lab as lab_file
from core.api.v1._base import _conn, guarded
from core.views import reads
from core.api.v1.ledger import plugin_activity
from core.api.v1.plugins_install import card_pending
from core.api.v1.spaces import space_route
from core.clients import hostd as hostd_client
from core.db import migrate as migrations
from core.plugins.adapters import checked, policystore
from core.plugins.adapters.changes import PluginChanges
from core.plugins.adapters.hostd import HostdVault
from core.plugins.adapters.keys import KeyRefusals
from core.plugins.adapters.refusals import BrokerRefusals, BrokerRuntimes
from core.plugins.adapters.sentinel import SentinelHealth
from core.plugins.adapters.skills import PluginSkills
from core.plugins.app.pages import Activity, Pages, checked_row, flight_name
from core.plugins.ports import StoreError
from core.rooms.domain.ticket import plugin_of
from core.security import audit as audit_mod
from core.security import rails
from core.settings import store as settings_mod
from core.workload import catalog

__all__ = ["checked_plugins", "collaborators", "list_plugins", "listed_of", "plugin_detail", "plugin_prepare", "today"]


def today() -> str:
    """The day the gateway names its files after: a UTC one."""
    return datetime.now(UTC).strftime("%Y-%m-%d")


def collaborators(db: Any) -> dict[str, Any]:
    """What the pages read: the checked list, the plugin store, the sentinel's account of each plugin, the vault, the skills a plugin brought,
    the rooms broker's word on why a start was refused and on its runtimes, what the owner changed on a plugin, and the sentinel's `egress_allowlist`, which names the hosts that keep a plugin off.
    hostd is asked once per request for its sign-ins and once for its entries, however many grant reads the page makes."""
    vault = HostdVault(functools.cache(hostd_client.connector_status), functools.cache(hostd_client.vault_entries))
    return {"load": checked.load, "store": policystore.files(), "health": SentinelHealth(), "vault": vault,
            "skills": PluginSkills(lambda: migrations.connect(db)).names, "refusals": BrokerRefusals(), "runtimes": BrokerRuntimes(),
            "changes": PluginChanges(lambda: migrations.connect(db)), "admitted": rails.egress_allowlist}


def _denied() -> Collection[str]:
    """The class levers the owner set to deny, which refuse a plugin tool whatever its position."""
    return frozenset(family for family, _label, _help in settings_mod.ASK_FAMILIES if settings_mod.get(None, f"ask.{family}") == "deny")


def listed_of(wired: dict[str, Any]) -> Any:
    """The checked list, or a 503: a caller that read 'nothing is checked' would call every plugin another publisher's."""
    try:
        return wired["load"]()
    except StoreError as exc:
        raise HTTPException(503, {"error": "checked_list_unreadable", "detail": str(exc)}) from None


def _activity(request: Request, names: Collection[str]) -> dict[str, Activity]:
    calls = plugin_activity(audit_mod.audit_dir(), set(names), today())
    with contextlib.closing(_conn(request)) as conn:
        queued = reads.waiting_plugin_tools(conn)
    waiting = Counter(plugin_of(tool) for tool in queued)
    refused = KeyRefusals(lambda: migrations.connect(request.app.state.openassist_db)).all()
    return {name: Activity(*calls.get(name, (0, None)), waiting[name],
                           (refused[name].at_ms, refused[name].tool) if name in refused else None) for name in names}


def _spaces(request: Request) -> Callable[[], Collection[str]]:
    """The names a space is installed under (the checked list's and the drafts'): a space is installed through a connector's card and is no connector. Names that cannot be read
    are none, and this page still draws."""
    def read() -> Collection[str]:
        try:
            return space_route(request.app.state.openassist_db).names()
        except StoreError:
            return ()
    return read


def _pages(request: Request, wired: dict[str, Any]) -> Pages:
    return Pages(store=wired["store"], listed=listed_of(wired), health=wired["health"], vault=wired["vault"], skills=wired["skills"],
                 denied=_denied(), refusals=wired["refusals"], runtimes=wired["runtimes"], changes=wired["changes"],
                 admitted=wired.get("admitted"), spaces=_spaces(request))


@guarded.get("/plugins/checked")
def checked_plugins(request: Request) -> list[dict]:
    wired = collaborators(request.app.state.openassist_db)
    installed, listed = set(wired["store"].names()), listed_of(wired)
    try:
        opted = lab_file.read().rows
    except ValueError as exc:
        raise HTTPException(503, {"error": "checked_list_unreadable", "detail": str(exc)}) from None
    return [checked_row(name, found, installed=name in installed) for name, found in sorted(listed.items()) if catalog.offered(found.raw, opted)]


@guarded.get("/plugins")
def list_plugins(request: Request) -> list[dict]:
    wired = collaborators(request.app.state.openassist_db)
    names = wired["store"].names()
    installs = request.app.state.plugin_installs.in_flight(card_pending(request.app.state.openassist_db))
    flying = {name for i in installs if (name := flight_name(i.source)) is not None}
    return _pages(request, wired).rows(_activity(request, {*names, *flying}), installs)


def _with_image(request: Request, name: str, page: dict) -> dict:
    """The page with `image: {state, says?}` while the plugin's image is being made ready again or could not be (`core/plugins/app/prepare.py`)."""
    state = request.app.state.plugin_prepare.state(name)
    return page if state is None else {**page, "image": state.to_dict()}


@guarded.get("/plugins/{name}")
def plugin_detail(name: str, request: Request) -> dict:
    """One plugin's page. Opening it checks, off the request, that its image is still held and, when it is not, starts making it ready again: the page says `preparing`."""
    wired = collaborators(request.app.state.openassist_db)
    page = _pages(request, wired).one(name, _activity(request, {name}))
    if page is None:
        raise HTTPException(404, {"error": "no_such_plugin", "detail": "No connector by that name."})
    request.app.state.plugin_prepare.glance(name)
    return _with_image(request, name, page)


@guarded.post("/plugins/{name}/prepare")
def plugin_prepare(name: str, request: Request) -> dict:
    """Try again to make the plugin's image ready (`Try again` on its page): `{image: {state, says?} | null}`, null when it is held."""
    if name not in policystore.files().names():
        raise HTTPException(404, {"error": "no_such_plugin", "detail": "No connector by that name."})
    request.app.state.plugin_prepare.kick(name, force=True)
    state = request.app.state.plugin_prepare.state(name)
    return {"image": state.to_dict() if state is not None else None}
