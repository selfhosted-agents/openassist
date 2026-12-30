"""`/api/v1/plugins/install`: add a plugin from the checked list or by its registry name, and follow the install to its card (`docs/specs/plugins.md`).

`POST` starts the install in the console under the `plugin-install` principal and answers its job at once; the install itself (the
image, the install room, the listed tools) takes as long as it takes, on a thread, and `GET` reports the job: `{state, step, kind,
started_ms, step_ms, now_ms, name?, title?, image?, cancellable?, card_id?, error?}`. `POST /plugins/install/{job}/cancel` stops a job before its
card step (`Installs.cancel`): 409 `not_cancellable` once it files its card or writes, or has ended. The card is a `PLUGIN:install`
approval, decided at `POST /approvals/{id}/decide`. The routes are the owner's: the agent holds no bearer that opens them
(`tests/api/test_the_agents_hop_writes_nothing.py`).
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable
from typing import Any

from fastapi import Body, HTTPException, Request

from core.api.v1._base import guarded
from core.views import reads
from core.api.v1.plugins_fit import fit_of
from core.api.v1.spaces import space_route
from core.db import migrate as migrations
from core.plugins.adapters import checked, knownhosts, policystore, riskprofile
from core.plugins.adapters.bundles import StagedBundles
from core.plugins.adapters.hostd import HostdVault
from core.plugins.adapters.pending import console_writer
from core.plugins.adapters.registry import EdgeRegistry
from core.plugins.adapters.rooms import ConsoleRooms
from core.plugins.adapters.sentinel import PRINCIPAL, InstallTickets
from core.plugins.app.install import SOURCE_MAX, InstallError, pasted_source, trace_of
from core.plugins.app.installs import CANCELLED, Install, StillStopping, Sweep, execute
from core.plugins.app.pages import flight_name
from core.security import audit as audit_mod
from core.plugins.ports import StoreError
from core.security import rails
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.ports import StoreError as SpacesStoreError
from core.types import plugin_title

__all__ = ["cancel_install", "card_pending", "card_waiting", "install_job", "install_plugin", "sweep_staged"]



def card_pending(db: Any) -> Callable[[int], bool]:
    """Whether the card with this id still waits for its tap: filed, and neither decided nor withdrawn."""

    def pending(card_id: int) -> bool:
        with contextlib.closing(migrations.connect(db)) as conn:
            row = reads.card_state(conn, card_id)
        return row is not None and row["decided_at"] is None

    return pending


def card_waiting(db: Any) -> Callable[[int], bool]:
    """Whether the card with this id may still be tapped, or has been: filed, and not denied, withdrawn or expired. An approved card counts: the
    decision is recorded before the accept claims the install, and what the install staged is the accept's to register."""

    def waiting(card_id: int) -> bool:
        with contextlib.closing(migrations.connect(db)) as conn:
            row = reads.card_state(conn, card_id)
        return row is not None and (row["decided_at"] is None or row["decision"] == "approved")

    return waiting


def sweep_staged(installs: Any, db: Any) -> None:
    """Remove the skills a package staged for a card that is gone (denied, withdrawn, or expired by `approvals.expire_stale`): the door's hourly
    sweep."""
    installs.sweep(Sweep(card_waiting(db), StagedBundles().keep))


def _names(db: Any) -> set[str]:
    """The names a new plugin may not take: the installed plugins' and the installed spaces' (a package's space reserves its name too, since a
    plugin and a space of one name would have one name for two removals). Spaces that cannot be read refuse the install."""
    try:
        spaces = {item.space.name for item in SqliteSpaces(lambda: migrations.connect(db)).installed()}
    except SpacesStoreError as exc:
        raise StoreError(f"the installed spaces could not be read ({exc})") from None
    return {*policystore.files().names(), *spaces}


def collaborators(db: Any) -> dict[str, Any]:
    """What an install runs on: the checked list, the rooms broker, the sentinel's tickets, the place the install room's source is staged,
    the risk profile and the day it is applied on, the registry (read through the edge) and the known hosts a registry plugin is given, the approval the card is filed as, the vault that says which secrets are held, the sentinel's `egress_allowlist` (which hosts keep the plugin off), whether a card still waits for its tap (`pending`, which `Installs.begin` asks and `execute` does not), and the route a space of the checked list takes (`spaces`)."""

    def file(job: str, card: dict[str, Any]) -> int | None:
        with contextlib.closing(migrations.connect(db)) as conn:
            return audit_mod.file_plugin_install(conn, trace=trace_of(job), job=job, plugin=card, by=f"job:{PRINCIPAL}")

    return {"load": checked.load, "rooms": ConsoleRooms(), "tickets": InstallTickets(), "staging": console_writer(), "profile": riskprofile.load,
            "today": riskprofile.today, "file": file, "vault": HostdVault(), "pending": card_pending(db),
            "registry": EdgeRegistry(), "known": knownhosts.load, "bundles": StagedBundles(), "installed": lambda: _names(db),
            "claimed": policystore.files().secret_names, "admitted": rails.egress_allowlist, "spaces": space_route(db)}


def begin(installs: Any, source: str, pending: Any, **how: Any) -> tuple[Install, bool]:
    """`Installs.begin`, with a cancelled install of the same source that is still stopping refused as a 409 the page says beside what was typed."""
    try:
        return installs.begin(source, pending, **how)
    except StillStopping as exc:
        raise HTTPException(409, {"error": "still_stopping", "detail": str(exc)}) from None


@guarded.post("/plugins/install")
def install_plugin(request: Request, body: dict = Body(default={})) -> dict:
    source = body.get("source")
    if isinstance(source, str) and source.startswith("line:"):
        try:
            source = pasted_source(source.removeprefix("line:"), EdgeRegistry().latest)
        except InstallError as exc:
            raise HTTPException(400, str(exc)) from None
    if not isinstance(source, str) or not source.strip() or len(source) > SOURCE_MAX:
        raise HTTPException(400, "source is the connector to add, as checked:<name>, registry:<name>, package:<https url>#sha256=<hex> or line:<pasted line>")
    wiring = collaborators(request.app.state.openassist_db)
    installs = request.app.state.plugin_installs
    pending, waiting = wiring.pop("pending"), card_waiting(request.app.state.openassist_db)
    sweep, installed = Sweep(waiting, wiring["bundles"].keep), wiring["claimed"]
    # A package may not name a secret that a plugin installed, or one whose card waits or is being accepted, would hold.
    wiring["claimed"] = lambda name: {*installed(), *installs.declared(waiting, name)}
    kept, fresh = begin(installs, source.strip(), pending, sweep=sweep, name=flight_name(source.strip()) or "")
    if fresh:
        threading.Thread(target=execute, args=(installs, kept), kwargs={**wiring, "sweep": sweep}, name=f"plugin-install-{kept.id[:8]}",
                         daemon=True).start()
    return {"job": kept.id}


@guarded.get("/plugins/install/{job}")
def install_job(job: str, request: Request) -> dict:
    found = request.app.state.plugin_installs.get(job)
    if found is None:
        raise HTTPException(404, "no install by that id")
    # The console's own clock beside the step's start, so a page counts how long it has waited however far off the browser's clock is.
    report = {**found.report(), "now_ms": int(time.time() * 1000)}
    if report.get("name"):
        report["title"] = plugin_title(report["name"])
    # THE CARD'S ONE EXTRA LINE, read here and never sealed into the card: the plugin's tools alone would fill the default local model's window (`plugins_fit`).
    # WHAT THE PULL OR BUILD HAS STREAMED (`core/rooms/domain/progress.py`), on the same one-second poll, in `tool_progress`'s shape: while it pulls,
    # and after a failure, so the last lines stay on the page under the error. Read from the broker; nothing is kept here.
    if found.image is not None and ((found.state == "installing" and found.step == "pulling") or found.state == "failed"):
        read = getattr(collaborators(request.app.state.openassist_db)["rooms"], "progress", None)
        if read is not None and (progress := read(found.image)) is not None:
            report["progress"] = progress
    fit = fit_of(found.result) if found.state == "needs_accept" and not found.update else None
    return {**report, "fit": fit} if fit else report


@guarded.post("/plugins/install/{job}/cancel")
def cancel_install(job: str, request: Request) -> dict:
    """Stop an install or an update before its card step. What it held its own steps undo; a pull under way finishes and is left unused."""
    found = request.app.state.plugin_installs.cancel(job)
    if found is None:
        raise HTTPException(404, "no install by that id")
    if found.state != CANCELLED:
        raise HTTPException(409, {"error": "not_cancellable", "detail": "It is past the point where it can be stopped: it files its card or "
                                  "writes now. Answer its card instead." if found.state == "installing" else "It has already ended."})
    return install_job(job, request)
