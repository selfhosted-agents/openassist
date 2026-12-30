"""The broker: the only place a room starts, policy first. A plugin's call runs on the sentinel's ticket for that call
alone (`domain/ticket.py`), over the bridge to the room's server."""

from __future__ import annotations

import contextlib
import os
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, TYPE_CHECKING

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from core.rooms.bridge.domain import protocol
from core.workload import describe, toolspin
from core.rooms.app.admission import admit
from core.rooms.app.browse import Browse, Listing
from core.rooms.app.folders import folders
from core.rooms.app.gated import deliver
from core.rooms.app.hostlinks import HostLinks
from core.rooms.app.live import Live
from core.rooms.app.kept import SESSION_ENDED, Kept, handed, idlest, same
from core.rooms.app.pinned import with_trust
from core.rooms.app.reclaim import reclaim
from core.rooms.app.refusals import Refusals
from core.rooms.app.rests import Rest, Rests
from core.rooms.app.sweep import IDLE_ROOM_S, RETENTION_DAYS, ROOM_MAX_AGE_S, START_GRACE_S, TOKEN_ROOM_MAX_AGE_S, sweep
from core.rooms.app.witness import Witness
from core.rooms.domain import answer
from core.rooms.domain import ticket as ticket_mod
from core.rooms.domain.answer import Cleaner
from core.rooms.domain.crossing import Crossings
from core.rooms.domain.image import reference
from core.rooms.domain.policy import Policy
from core.workload.spec import Refused, RUNTIMES, RoomSpec, parse
from core.rooms.domain.record import Ran, Refusal, RoomRecord, state_of
from core.rooms.ports import (Bridge, BridgeFailed, BridgeRoom, Engine, EngineError, Handover, NoSuchRoomError, Plugins, SecretsUnavailable, Vault)

if TYPE_CHECKING:
    from core.rooms.adapters.egressdb import SqliteEgress
    from core.rooms.adapters.journal import SqliteJournal

__all__ = ["Answer", "Broker", "DRIFT_SAYS", "IDLE_ROOM_S", "Listing", "NoSuchRoomError", "RETENTION_DAYS", "ROOM_MAX_AGE_S", "START_GRACE_S",
           "TOKEN_ROOM_MAX_AGE_S", "Unavailable"]

#: Bridge time limits for session start and calls, and the most of an answer read.
OPEN_DEADLINE_S = 60.0
#: Why a room listing other tools than accepted was stopped, for `last_refusal` and the agent.
DRIFT_SAYS = "the tools its server listed when this room started are not the ones you accepted at install, so the room was stopped before any call"
CALL_DEADLINE_S = 30.0
CALL_MAX_BYTES = protocol.DEFAULT_BYTES


class Unavailable(Exception):  # noqa: N818
    """The room cannot be started or used, in the owner's words; `code` is the bridge's."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Answer:
    """A call's result with every string of it cleaned, and by class what was taken out (never a value)."""

    result: dict[str, Any]
    stripped: dict[str, int]


#: What the bridge's codes that end a session say. A flood is one message over the bridge's size cap: an answer too large to read.
_ENDED = MappingProxyType({"flood": "the connector's answer was too large to read", "deadline": "the connector did not answer in time", "closed": "the connector went away",
                           "memory": "the connector answered more than the bridge can hold", "protocol": "the connector answered in a way MCP does not allow"})


def _new_id() -> str:
    return secrets.token_hex(8)


def _the_plugins_failure(exc: Exception) -> bool:
    """Whether a failure after hostd's handover is the plugin's, which counts toward its rest: a room the bridge had no slot for (`busy`) is not."""
    if isinstance(exc, Unavailable):
        return exc.code != "busy"
    return isinstance(exc, (EngineError, Refused, SecretsUnavailable))


def _mounts(spec: RoomSpec) -> tuple[str, ...]:
    return tuple(f"{m.src}:{m.dst}:{m.mode}" for m in spec.mounts)


class Broker:
    def __init__(self, engine: Engine, journal: SqliteJournal, policy: Policy, vault: Vault, *, bridge: Bridge, plugins: Plugins,
                 exec_key: Ed25519PublicKey | None, clean: Cleaner, clock: Callable[[], float] = time.time,
                 new_id: Callable[[], str] = _new_id, call_deadline_s: float = CALL_DEADLINE_S,
                 call_bytes: int = CALL_MAX_BYTES, probe_image: str = "", cert_image: str = "", egress: SqliteEgress | None = None) -> None:
        self._engine, self._journal, self._policy, self._vault = engine, journal, policy, vault
        self._bridge, self._plugins, self._exec_key, self._clean = bridge, plugins, exec_key, clean
        self._clock, self._new_id = clock, new_id
        self._call_deadline_s, self._call_bytes, self._cert_image = call_deadline_s, call_bytes, cert_image
        self._links = HostLinks(self.run_once, engine.pull, probe_image)     # `probe_image`: the busybox pinned in `bases.json`
        self._browse = Browse(self.run_once, self._links, engine, policy.engine_socket, probe_image)
        self._refusals = Refusals(journal, clock)
        self._rests = Rests(clock)
        self._witness = Witness(egress, clock, engine.log_begins if egress is not None else None)
        if egress is not None:
            engine.on_unwitnessed(lambda room: self._witness.lost(room, self._stop))
        self._stopping = threading.Lock()
        self._live: dict[str, Live] = {}
        self._kept = Kept()
        self._spent = ticket_mod.SpentNonces()
        #: The broker's boot: tickets name it, so one minted before a restart or for another room is refused.
        self._boot = secrets.token_urlsafe(16)

    def start(self, raw: Any, ticket: str = "", trace: str = "", *, chat: str = "", expect: str = "") -> str:
        """The room's id; `RoomSpecError` and `Refused` mean the engine was not asked.

        Every start is ticketed and names its plugin: the sentinel's ticket is on `trace` and the spec digest the
        broker recomputes; hostd spends it and re-derives the room, so any changed field is refused before a secret is
        read. No image may be named (the broker fills it); the plugin must be stored at that digest (`not_accepted`);
        a tool list other than accepted stops the room (`drift`). Plugin-state refusals are kept (`last_refusal`); a plugin whose starts keep failing rests (`app/rests.py`).

        A `keep` spec with `chat` joins that chat's kept room once the ticket is spent (`_rejoined`, `app/kept.py`): it takes
        `trace`, so only this turn's tickets call it. `expect` is the room a resumed step was approved in: no join, nothing starts."""
        spec = parse(raw)
        if not (ticket and trace):
            raise Refused("ticket_required", "a room starts only on the sentinel's ticket, and the trace it was minted for")
        self._policy.check(spec)
        self._runtime_listed(spec)
        key, pin, accepted = admit(spec, self._plugins, self._journal, self._engine)
        own = accepted is not None                                    # an install room is joined no folder, keeps and clears no refusal, and rests never
        chat = chat if spec.keep and own else ""
        kept = self._kept.of(spec.plugin, chat, expect, self._live)
        self._rests.refuse(spec.plugin, Refused, when=own and kept is None)   # before a ticket is spent, a room is stopped or the engine is asked
        for idle in idlest(self._live) if chat and kept is None else ():
            with contextlib.suppress(NoSuchRoomError, EngineError):
                self._stop(idle)
        if kept is None and len(self._live) >= self._bridge.capacity:   # the bridge's own `busy` is the authority; this saves the ticket
            raise Unavailable("busy", self._why(BridgeFailed("busy"), ()))
        with self._refusals.noting(spec.plugin, own=own):           # the owner's folders are judged the same whoever asks
            spec = replace(spec, image=reference(key), mounts=folders(spec, accepted, self._plugins, self._engine, self._policy.engine_socket, self._links, self._journal.live()))
        room = self._new_id()
        handover: Handover | None = None
        if kept is not None:
            handover = self._handover(room, spec, ticket, trace)     # spent as for any start; a join starts nothing, so it writes no row
            if self._rejoined(kept, spec, handover, trace, expect):
                return kept
            self._rests.refuse(spec.plugin, Refused, when=own)       # the kept room was not the one this start makes, and the plugin rests
        # The row first: a crash leaves a row `sweep` closes, never an untraced container.
        self._journal.opened(RoomRecord(
            room=room, digest=spec.digest(), image=spec.image, network=spec.network, hosts=spec.hosts,
            mounts=_mounts(spec), started=self._clock(),
            secrets=spec.secret_names, plugin=spec.plugin, trace=trace, runtime=spec.runtime, lan=tuple(e.line for e in spec.lan)))
        try:
            handover = handover or self._handover(room, spec, ticket, trace)     # a no here is the request's or the ticket's, never kept as the plugin's
            if accepted is None and handover.tools:                  # nothing is callable in an install room; a tool named for one is hostd breaking the rule
                raise Refused("install_room_offered", "hostd named a tool for an install room, which is offered none")
            with self._refusals.noting(spec.plugin, own=own), self._rests.stretch(spec.plugin, own=own, fails=_the_plugins_failure):
                delivery = deliver(handover.layout, handover.secrets, spec.env, self._journal.has_shell(key),      # what the broker found in the image itself
                                   trust=lambda made: with_trust(self.run_once, self._cert_image, spec, made))
                self._engine.start(room, spec, delivery)
                struck = answer.needles(handover.secrets.values())
                session = self._open(room, pin, struck, delivery.account)
        except (EngineError, Refused, SecretsUnavailable, Unavailable):
            self._journal.closed(room, None, self._clock())
            raise
        self._live[room] = Live(session, key, handover.tools, struck, threading.Lock(), self._clock(), describe.summary(session.instructions),
                                 chat, bool(chat) and self._kept.started(spec.plugin, chat, room), handed(handover.secrets))
        self._refusals.cleared(spec.plugin, own=own)
        return room

    def _rejoined(self, room: str, spec: RoomSpec, handover: Handover, trace: str, expect: str) -> bool:
        """The kept room takes `trace` when it is the one this start would make (same digest, image, folders, tools and secret values) and
        idle; else it is stopped, and a resumed step (`expect`) is `session_ended`."""
        live = self._live.get(room)
        if live is not None and same(live, self._journal.get(room), (spec.digest(), spec.image, _mounts(spec)), handover):
            self._journal.retraced(room, trace, self._clock())
            live.last, live.renewed = self._clock(), False
            return True
        with contextlib.suppress(NoSuchRoomError, EngineError):
            self._stop(room)
        if expect:
            raise Refused("session_ended", SESSION_ENDED)
        return False

    def kept_for(self, room: str) -> tuple[str, bool]:
        """The chat the room is kept for ("" for a room of one turn), and whether that chat's earlier kept room had closed."""
        live = self._live.get(room)
        return (live.chat, live.renewed) if live else ("", False)

    def _open(self, room: str, pin: str | None, struck: tuple[str, ...], account: str = "") -> BridgeRoom:
        """The session on the started room, held to the pin (with `{{account}}` written back, `toolspin.as_installed`);
        any other difference is drift. On any failure the room is removed first."""
        try:
            descriptor = self._engine.attach(room)
            try:
                session = self._bridge.open(room, descriptor, deadline_s=OPEN_DEADLINE_S)
            except BridgeFailed as exc:
                raise Unavailable(exc.code, self._why(exc, struck)) from None
            finally:
                os.close(descriptor)
            if pin is not None and session.pin != pin and not (account and toolspin.pin_of_list(toolspin.as_installed(session.tools, account)) == pin):
                session.close()
                raise Refused("drift", DRIFT_SAYS)
            return session
        except (EngineError, Refused, Unavailable):
            with contextlib.suppress(EngineError):
                self._engine.remove(room)
            raise

    def _why(self, failed: BridgeFailed, struck: tuple[str, ...]) -> str:
        """A bridge failure in plain words for the owner. The server's own words are shown only for its error, and struck."""
        capacity = self._bridge.capacity
        if failed.code == "busy":
            return f"{capacity} connector{'s are' if capacity != 1 else ' is'} already running; one must finish first"
        if failed.code == "server_error":
            return "the connector answered with an error: " + answer.clean(failed.detail, struck, self._clean, {})
        if failed.code == "bad_request":
            return "the bridge would not take the request"
        return f"{_ENDED.get(failed.code, 'the connector failed')}, so its room was stopped"

    def boot_id(self, room: str) -> str:
        """What a ticket for a call into `room` names: the broker's boot, then the room."""
        return f"{self._boot}:{room}"

    def call(self, room: str, tool: str, arguments: dict[str, Any], ns: str, ticket: str) -> Answer:
        """Run `tool` in `room` on this call's `ticket`, spent before the bridge is asked, or `Refused`.

        A session that ends stops the room; a server error does not. The answer is stripped of secrets and filtered."""
        record, live = self._journal.get(room), self._live.get(room)
        if record is None or record.stopped is not None or live is None:
            raise NoSuchRoomError(room)
        now_ms = self._clock() * 1000
        spend = ticket_mod.check(ticket, key=self._exec_key, now_ms=now_ms, plugin=record.plugin, tool=tool, arguments=arguments,
                                 ns=ns, trace=record.trace, boot=self.boot_id(room))
        if tool not in live.offered:
            raise Refused("tool_not_offered", "hostd named no such tool for this room")
        self._spent.take(spend, now_ms)
        with live.lock, self._witness.call(room, record.trace, spend.span, tool):
            live.last = self._clock()
            try:
                result = live.session.call(tool, arguments, deadline_s=self._call_deadline_s, max_bytes=self._call_bytes)
            except BridgeFailed as exc:
                if exc.code not in ("bad_request", "server_error"):
                    with contextlib.suppress(NoSuchRoomError, EngineError):
                        self._stop(room)
                raise Unavailable(exc.code, self._why(exc, live.struck)) from None
            finally:
                live.last = self._clock()
        hits: dict[str, int] = {}
        try:
            return Answer(answer.clean(result, live.struck, self._clean, hits), hits)
        except RecursionError:
            raise Unavailable("protocol", "the connector's answer is nested deeper than it can be read") from None

    def run_once(self, spec: RoomSpec, timeout_s: float, limit: int) -> Ran:
        """A broker one-shot room run to its end: policy, audit row, start, wait, read, remove, close the row.

        The only other door a room starts by (lock rooms, gate fills, folder looks). No room is left on `Refused` or
        `EngineError`; the exit code is the caller's to judge. Its row names no plugin, so nobody stops it."""
        self._policy.check_own(spec, self._links.image)
        self._runtime_listed(spec)
        room = self._new_id()
        code: int | None = None
        self._journal.opened(RoomRecord(room=room, digest=spec.digest(), image=spec.image, network=None, hosts=spec.hosts,
                                        mounts=_mounts(spec), started=self._clock(), runtime=spec.runtime, lan=tuple(e.line for e in spec.lan)))
        try:
            self._engine.start(room, spec)
            code = self._engine.wait(room, timeout_s)
            if code is None:
                raise EngineError(f"the room did not finish within {timeout_s:.0f} seconds")
            stdout, stderr = self._engine.logs(room, limit)
            return Ran(code, stdout, stderr)
        finally:
            try:
                self._engine.remove(room)
            finally:
                self._journal.closed(room, code, self._clock())

    def folders(self, path: str = "") -> Listing:
        """The names of the folders in `path` (the picker's start for none) that a plugin may be given: `Refused` for one it may not."""
        return self._browse(path)

    def _runtime_listed(self, spec: RoomSpec) -> None:
        """A room starts under its runtime or not at all; asked of the engine every start, before any row, ticket or secret."""
        listed = self._engine.runtimes()
        if spec.runtime not in listed:
            have = ", ".join(name for name in RUNTIMES if name in listed) or "none"
            raise Refused("runtime_not_listed", f"the engine lists no {spec.runtime!r} runtime (it lists: {have}); a room never starts "
                                                f"under another than the one it asked for")

    def runtimes(self) -> tuple[str, ...]:
        """The runtimes a room may ask for here: those the engine lists that the spec's vocabulary names. None when it cannot answer."""
        try:
            listed = self._engine.runtimes()
        except EngineError:
            return ()
        return tuple(name for name in RUNTIMES if name in listed)

    def _handover(self, room: str, spec: RoomSpec, ticket: str, trace: str) -> Handover:
        if spec.spec_digest != spec.digest():
            raise Refused("digest_mismatch", "the ticket is on another spec than the room being started")
        return self._vault.hand_over(room, spec, ticket, trace)

    def offered(self, room: str) -> tuple[str, ...]:
        """The tools hostd named for the room at its start: the only ones a call into it may name."""
        live = self._live.get(room)
        return live.offered if live else ()

    def listed(self, room: str) -> tuple[str, list[dict[str, Any]], str, str]:
        """What the server listed at session open, its pin, the image key and its own cleaned one-liner: the facts an install records."""
        live = self._live.get(room)
        if live is None:
            raise NoSuchRoomError(room)
        return live.closure, live.session.tools, live.session.pin, live.summary

    def get(self, room: str) -> tuple[RoomRecord, str]:
        record = self._journal.get(room)
        if record is None:
            raise NoSuchRoomError(room)
        return record, state_of(record, self._engine.state(room))

    def egress(self, trace: str | None = None, *, since_ms: int | None = None) -> Crossings:
        """What crossed the smokescreens of the rooms `trace` started, or (`since_ms`, instead) of every plugin room since then, each with the call it opened in (`app/witness.py`)."""
        return self._witness.crossings(trace) if trace is not None else self._witness.window(since_ms or 0)

    def busy(self, room: str) -> bool:
        """Whether a call is running in the room now: the session carries one request at a time and holds `lock` while it does."""
        live = self._live.get(room)
        return live is not None and live.lock.locked()

    def last_refusal(self, plugin: str) -> Refusal | None:
        """Why the plugin's last start was refused, since its last successful one (`app/refusals.py`)."""
        return self._refusals.last(plugin)

    def rest_of(self, plugin: str) -> Rest | None:
        """The rest the plugin is in while it lasts: its starts failed in a row, and the next is refused until then (`app/rests.py`)."""
        return self._rests.of(plugin)

    def try_now(self, plugin: str) -> bool:
        """The owner's Try now (the console's route alone): begin the failed-start count again, ending any rest. Whether there was one to end."""
        return self._rests.lift(plugin)

    def memory(self, room: str) -> int | None:
        """Bytes the room holds now, or None when the engine cannot say: a number the owner reads and nothing decides on."""
        try:
            return self._engine.memory(room)
        except EngineError:
            return None

    def live(self) -> list[RoomRecord]:
        """The plugins' rooms: a one-shot of the broker's own is not one a caller lists."""
        return [record for record in self._journal.live() if record.plugin]

    def stop(self, room: str) -> RoomRecord:
        record = self._journal.get(room)
        if record is not None and record.stopped is None and not record.plugin:
            raise Refused("own_room", "a room of the broker's own is stopped by the broker alone")
        return self._stop(room)

    def _stop(self, room: str) -> RoomRecord:
        with self._stopping:
            record = self._journal.get(room)
            if record is None or record.stopped is not None:
                raise NoSuchRoomError(room)
            self._hang_up(room)
            code, now = self._engine.remove(room), self._clock()
            self._journal.closed(room, code, now)
        return replace(record, stopped=now, exit_code=code)

    def _hang_up(self, room: str) -> None:
        """End the room's session first, so that its slot at the bridge is free as soon as a stop begins."""
        live = self._live.pop(room, None)
        if live is not None:
            live.session.close()

    def sweep(self) -> list[str]:
        """Sweep: stop rooms past their age, close rows the engine lost, remove orphans, forget expired rows."""
        return sweep(self._engine, self._journal, self._clock(), last_call=self._last_call, stop=self._stop, close_if_lost=self._close_if_lost)

    def reclaim(self, say: Callable[[str], None]) -> list[str]:
        """At boot, before the broker answers a call: what the last run left is removed, and each removal said (`app/reclaim.py`)."""
        return reclaim(self._engine, self._journal, self._stop, say)

    def _last_call(self, room: str) -> float | None:
        live = self._live.get(room)
        return live.last if live else None

    def _close_if_lost(self, room: str, now: float) -> None:
        """Under the lock `stop` takes, so a row is read, judged and closed with no stop in between."""
        with self._stopping:
            record = self._journal.get(room)
            if record is not None and record.stopped is None and self._engine.state(room) is None:
                self._hang_up(room)
                self._journal.closed(room, None, now)

    def engine_reachable(self) -> bool:
        return self._engine.reachable()
