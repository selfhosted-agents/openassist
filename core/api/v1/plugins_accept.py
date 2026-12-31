"""The owner's tap on a `PLUGIN:install` card, and on a `PLUGIN:update` card (`docs/specs/plugins.md`): the arms `POST /approvals/{id}/decide` carries out for them.

The decision is recorded before this runs, so a refusal here is an answered tap that installed nothing (`status: failed` and the
sentence), as for the other arms. The arm takes the install from the console's memory by the job the card names and acts on the card
only as a thing to compare (`core.plugins.app.accept`): of what the decide call carries, only the positions the owner chose for the tools (`postures`) are read.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

from core.api.v1.spaces import rearm_rules_of, space_route
from core.db import migrate as migrations
from core.plugins.adapters import checked, policystore, riskprofile
from core.plugins.adapters.changes import PluginChanges
from core.plugins.adapters.bundles import StagedBundles
from core.plugins.adapters.hostd import HostdConnect, HostdVault
from core.plugins.adapters.rooms import ConsoleRooms
from core.plugins.adapters.sentinel import Reloader
from core.plugins.adapters.skills import PluginSkills
from core.plugins.app import accept, sendsask, unvouched
from core.plugins.app.install import InstallError
from core.plugins.app.installs import Installs
from core.plugins.domain.settings import Posture
from core.security import approvals as approvals_store
from core.security import rails
from core.views import reads

__all__ = ["accept_the_install", "accept_the_update", "collaborators", "decline_the_install", "sends_always_ask", "unvouched_reads", "update_collaborators"]

_UNREADABLE = "Approved, and the card could not be read unambiguously. Nothing was installed."


def collaborators(db: Any, redirect_uri: str = "") -> dict[str, Any]:
    """What an accept runs on: the checked list, the risk profile and the day it is applied on, the plugin store, the skills registry, the sentinel's reload, and hostd's vault and
    consent flow, which comes back to `redirect_uri`, this door's own callback, and the space-only route a space of the checked list is kept by."""
    return {"load": checked.load, "profile": riskprofile.load, "today": riskprofile.today, "store": policystore.files(),
            "skills": PluginSkills(lambda: migrations.connect(db)), "bundles": StagedBundles(), "sentinel": Reloader(), "vault": HostdVault(),
            "connect": HostdConnect(redirect_uri), "admitted": rails.egress_allowlist, "spaces": space_route(db),
            "changes": PluginChanges(lambda: migrations.connect(db))}


def update_collaborators(db: Any, redirect_uri: str = "") -> dict[str, Any]:
    """What the tap on an update's card runs on: an accept's, less the skills registry, and the rooms broker and the plugin's activity."""
    wired = collaborators(db, redirect_uri)
    return {key: wired[key] for key in ("load", "profile", "today", "store", "sentinel", "vault", "connect", "changes")} | {"rooms": ConsoleRooms()}


def _loaded(done: accept.Accepted) -> str:
    """What became of the plugin once the sentinel was asked to read the store. A host it does not admit keeps the plugin off whatever the reload
    answered, so that is said first and the plugin is never reported loaded."""
    if done.unadmitted:
        return (f"It is off: this machine does not admit {', '.join(done.unadmitted)}, so the safety check keeps it off until it does. "
                "Nothing was added to the hosts the agent may reach.")
    if done.not_loaded:
        return f"It is not ready yet ({done.not_loaded}); it stays off until it is."
    return "It is ready to use."


def decline_the_install(installs: Installs, approval_id: int) -> None:
    """The owner said no to a `PLUGIN:install` card: the skills its package staged go now, found by the card's id in this console's own record and
    never by a job named in the approvals row, which the agent's side can write."""
    installs.declined(approval_id, StagedBundles().clear)


def _failed(why: str) -> dict:
    return {"status": "failed", "output": f"Approved, and installing it failed: {why}"}


def _tap(row, *, conn, approval_id: int, take: Callable[[dict], accept.Accepted], then: str) -> dict:
    """The arm both cards share: the card's inputs, the decision it was approved by, `take` over them, and the answer to the tap."""
    inputs = approvals_store.executor_inputs(conn, row)
    if inputs is None:
        return {"status": "failed", "output": _UNREADABLE}
    decided = reads.card_state(conn, approval_id)
    if decided is None or decided["decision"] != "approved":
        return _failed("the card was withdrawn or never approved, so nothing was installed.")
    try:
        done = take(inputs)
    except InstallError as exc:
        return _failed(str(exc))
    if done.space:
        return {"status": "installed", "connect": [], "output": "It runs no code and installed no connector."}
    loaded = _loaded(done)
    connect = [{key: value for key, value in dataclasses.asdict(flow).items() if value} for flow in done.connect]
    # A flow that could not start is in `connect` with its own sentence, which the card draws once; saying it here too printed it twice.
    waiting = " ".join(f"Connect {flow.name} to finish: the {'link' if flow.url else 'sign-in'} is on the card." for flow in done.connect if flow.url or flow.levels)
    held = f"{', '.join(done.held_back)} stayed at Ask: an Allow on a tool that changes or sends waits for its warning to be confirmed." if done.held_back else ""
    return {"status": "installed", "connect": connect, "output": f"{then} {held} {loaded} {waiting}".replace("  ", " ").strip()}


def accept_the_install(row, *, conn, db_path, approval_id: int, decided_by: str, installs: Installs,
                       redirect_uri: str = "", postures: dict[str, tuple[Posture, bool]] | None = None) -> dict:
    """`postures` is what the owner's own tap carried: a position and its confirmation for each tool they chose on the card, and no other part of the
    request is read. The console holds each to the rules of `effects.chosen`."""
    # THE CARD'S PAGE ALREADY SAYS "<Title> is installed": this line carries what that does not, and never says it again under the slug.
    then = "Each tool is set as you chose on its card." if postures else "Each tool is set as its card showed."
    return _tap(row, conn=conn, approval_id=approval_id, then=then, take=lambda inputs: accept.accept(
        job=inputs["job"], card_id=approval_id, shown=inputs["plugin"], by=decided_by, installs=installs, postures=postures,
        **collaborators(db_path, redirect_uri)))


def accept_the_update(row, *, conn, db_path, approval_id: int, decided_by: str, installs: Installs,
                      redirect_uri: str = "") -> dict:
    """The tap on an update's card: the plugin is written at the new pin and each tool keeps the position the owner gave it. The failing rules of the spaces that read it start over."""

    return _tap(row, conn=conn, approval_id=approval_id, then="Each tool is where you had put it.", take=lambda inputs: accept.accept_update(
        job=inputs["job"], card_id=approval_id, shown=inputs["plugin"], installs=installs, landed=lambda plugin: rearm_rules_of(db_path, plugin),
        **update_collaborators(db_path, redirect_uri)))


def unvouched_reads(say: Callable[[str], None]) -> None:
    """The console's start: installed plugins from outside the checked list lose the reads their server's label alone made
    (`core.plugins.app.unvouched`), postures kept; then the sentinel reads the rewritten files, since a plugin written since its last reload is
    off until it does."""
    if unvouched.migrate(policystore.files(), say):
        say(f"plugins: the sentinel's reload after the rewrite: {Reloader().reload()}")


def sends_always_ask(db: Any, say: Callable[[str], None]) -> None:
    """The console's start, after `unvouched_reads`: installed connectors keep a tool that sends to people at Ask for good
    (`core.plugins.app.sendsask`), any Allow on one turned back to Ask with a line of the connector's activity; then the sentinel reads the rewritten files."""
    if sendsask.migrate(policystore.files(), PluginChanges(lambda: migrations.connect(db)), say):
        say(f"plugins: the sentinel's reload after the send tools were held at Ask: {Reloader().reload()}")
