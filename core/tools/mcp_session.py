"""A plugin's room as the agent holds it: started on the first call, called on the sentinel's ticket.

No MCP server runs in or is spoken to from the agent container: it runs in a broker room (`core.rooms`). This
module is the broker's client (`core.sandbox.rooms`) and imports no process API
(`tests/architecture/test_no_mcp_process_in_the_agent.py`).

The room starts before the call is decided: a ticket is bound to the boot id. A plugin whose tool list drifted
from the accepted one starts no room this turn. Once up, a failure is a result, not an exception; a room the
broker dropped is let go. A dead token is read only when the whole answer is Google's refresh-refused text.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable
from typing import Any

from core.plugins.adapters import hostd as hostd_doors
from core.plugins.adapters import keys as keys_mod
from core.plugins.adapters.policystore import PolicyStore
from core.plugins.domain.canonical import SpecError
from core.sandbox.rooms import RoomsBroker, RoomsError
from core.security import roomticket
from core.tools import outputfilter
from core.workload import invisible

__all__ = ["Failure", "NotRecorded", "McpUnavailable", "PROXY_407", "RoomSession", "TimedOut"]

logger = logging.getLogger(__name__)

#: What a Google server's tool answers, as plain text, when its token is refused at the room's proxy.
PROXY_407 = "Unexpected error: Socket error: 407: Request rejected by proxy"

#: Google's 403 for a Cloud project with the API off: about the project, not the token, so it is said plainly
#: and never read as a refused sign-in. The API's name is taken from the sentence when given.
_API_OFF = re.compile(r"SERVICE_DISABLED|accessNotConfigured|has not been used in project|is not enabled for (?:your|this) project", re.IGNORECASE)
_API_NAME = re.compile(r"\b((?:Google )?[A-Z][A-Za-z]*(?: [A-Z][A-Za-z]*)* API) (?:has not been used|is not enabled)")


def _api_off(plugin: str, said: str) -> str | None:
    """The plain sentence for a Google API the owner's Cloud project has not turned on, pointing at the plugin page's setup steps; None for any other failure."""
    if not _API_OFF.search(said):
        return None
    named = _API_NAME.search(said)
    return (f"{named[1] if named else 'A Google API this tool needs'} isn't enabled in your Cloud project — APIs & Services › Library › Enable, then try again. "
            f"The steps are under the sign-in setup on /plugins/{plugin}#plugin-setup.")


#: The statuses of a broker that failed rather than refused: it may have begun what it was asked (`McpUnavailable.transport`).
_BROKER_FAILED = frozenset({500, 502, 504})

#: Broker codes meaning the room cannot be used again (session ended, or not the ticket's room). The next call
#: starts another.
_LET_GO = frozenset({"no_such_room", "wrong_boot", "trace_mismatch", "deadline", "flood", "closed", "memory", "protocol"})


#: Broker codes proving the room never got the call (room gone, caller or ticket did not check, tool not
#: offered, request did not parse). Any other failure may follow a call the room took, so it keeps its hosts.
_NEVER_TAKEN = frozenset({"no_such_room", "caller_not_granted", "bad_request", "tool_not_offered", "no_ticket", "no_public_key",
                          "bad_signature", "expired", "wrong_kind", "wrong_tool", "fingerprint_mismatch", "trace_mismatch",
                          "wrong_boot", "replayed"})


class Failure(str):
    """A failure sentence from a plugin call: still the words the model reads, but the ledger can tell it from an answer."""


class NotRecorded(Failure):
    """A plugin answered and the sentinel could not be told what it said, so the answer is withheld (docs/specs/read-leak.md, "How core tells the sentinel"). Still a
    failure sentence to the model; the loop's record can tell it from a server's own."""


class TimedOut(Failure):
    """The room did not answer in its deadline (the bridge's `deadline`), or the broker did not answer in the client's: still a failure sentence to the model;
    the owner's Test of a tool (`core.tools.watchread`) says "timed out" for it rather than "the plugin failed"."""


class McpUnavailable(RuntimeError):
    """This plugin's room could not be started or could not be spoken to.

    Carried, not raised past the loop: a broken plugin costs its own tools and nothing else. `transport` is
    True when the broker could not be reached or failed after taking the request: the start may have reached a
    room, and the failure is the platform's, not a policy decision.
    """

    def __init__(self, message: str, *, transport: bool = False) -> None:
        super().__init__(message)
        self.transport = transport


class RoomSession:
    """One plugin's room for one turn: nothing is asked of the broker until `boot_id`, and `close` ends what was started."""

    def __init__(self, plugin: str, *, store: PolicyStore, broker: RoomsBroker, trace_id: str, lineage: dict | None = None,
                 keys: Callable[[str, str, str | None], None] | None = None, chat: str = "") -> None:
        self.plugin = plugin
        self._store, self._broker, self._trace = store, broker, trace_id
        #: The chat whose own turn this is ("" for a subagent or a task): a plugin whose spec keeps its room joins the chat's (`RoomSpec.keep`).
        #: `_expect` is the room a resumed step was approved in; `_kept` that the room outlives `close`; `_renewed` that the chat's earlier one had closed.
        self._chat, self._expect, self._kept, self._renewed = chat, "", False, False
        #: Told what each answered call found of the plugin's key (`core.plugins.adapters.keys`): the failure sentence, or None for an answer.
        self._keys = keys or keys_mod.note
        #: The run's lineage when it is a subagent (`core.agent.subagents.lineage_of`), said to the sentinel with the room start.
        self._lineage = lineage or {}
        self._room, self._boot = "", ""
        #: The started room's hosts, from the spec the start ticket is bound to (the one the broker enforces).
        #: Read at boot only, so a spec widened since `attach` cannot change it.
        self._hosts: tuple[str, ...] = ()
        #: The hosts of the room the latest call was posted to, or None when no room took it (incl.
        #: `_NEVER_TAKEN`). A call that may have reached the room keeps them.
        self.reach: tuple[str, ...] | None = None
        #: Whether the broker took tag characters out of the latest answer (`core.workload.invisible`): the answer says so.
        self._hid = False
        #: Why this plugin starts no room for the rest of the turn; empty while it may.
        self.down = ""

    # ------------------------------------------------------------------ lifetime --

    def boot_id(self) -> str:
        """The boot id the room's tickets are bound to, starting the room if there is none. Raises `McpUnavailable`."""
        if self.down:
            raise McpUnavailable(self.down)
        if self._boot:
            return self._boot
        if not self._trace:
            raise McpUnavailable(f"{self.plugin}: this call belongs to no turn, and a room is held for a turn")
        held = self._store.read(self.plugin)
        if held is None:
            raise McpUnavailable(f"{self.plugin}: it is off: its files in the connector store are missing, torn or not from one install")
        try:
            room = hostd_doors.room_of(held)
        except SpecError as exc:
            raise McpUnavailable(str(exc)) from None
        if not room.tools:
            raise McpUnavailable(f"{self.plugin}: what its sign-in was granted covers none of its tools that are on")
        started, why = roomticket.room_ticket(room, trace_id=self._trace, span_id=f"room-{uuid.uuid4().hex[:12]}", lineage=self._lineage)
        if started is None:
            raise McpUnavailable(f"{self.plugin}: its room was not started: {why}")
        kept = {"chat": self._chat, "expect": self._expect} if self._chat and started.spec.keep else {}
        try:
            opened = self._broker.open(started.spec, started.ticket, self._trace, **kept)
        except RoomsError as exc:
            if exc.code == "session_ended":
                self.down = f"The {self.plugin} session this step was approved for has closed, so it did not run. Nothing was run anywhere else"
                raise McpUnavailable(self.down) from None
            if exc.code == "drift":
                # WHAT HAPPENED AND THE ONE PLACE IT IS MENDED: the model repeats this to the owner, so it names no step that is not a control.
                self.down = (f"{self.plugin} was not started, so none of its tools ran: {exc.msg}. Trying again in this chat will not "
                             f"change that, and there is nothing to re-sync. The one place to mend it is the connector's page, Connectors › "
                             f"{self.plugin}, which shows this refusal: remove the connector there and install it again to review the tools it "
                             f"lists now")
                raise McpUnavailable(self.down) from None
            # THE BROKER'S OWN FAILURES (the engine would not start the container, an error of its own) may follow work it began; a refusal of the request (busy, a ticket, a spec) did not.
            raise McpUnavailable(f"{self.plugin}: its room could not be started: {exc.msg}", transport=exc.code == "engine" or exc.status in _BROKER_FAILED) from None
        except OSError as exc:
            raise McpUnavailable(f"{self.plugin}: the rooms broker could not be reached ({exc})", transport=True) from None
        self._room, self._boot, self._hosts = opened.room, opened.boot_id, tuple(started.spec.hosts)
        self._kept, self._expect, self._renewed = bool(kept), "", bool(kept) and opened.renewed
        return self._boot

    def expect(self, room: str) -> None:
        """The kept room a resumed step was approved in: the start joins it or refuses (`session_ended`), never starting another under the tap."""
        self._expect = room

    @property
    def kept_room(self) -> str:
        """The room kept for this chat that this turn holds, which a pause records; "" for a room of one turn."""
        return self._room if self._kept else ""

    @property
    def running(self) -> bool:
        """Does this plugin have a room started for the run?"""
        return bool(self._room)

    def release(self) -> None:
        """Let go of the room, stopping it if the broker still holds it. Safe twice, and from a `finally`: a stop that fails is
        left to the broker's sweep, which ends a room nobody calls."""
        room, self._room, self._boot = self._room, "", ""
        if not room:
            return
        try:
            self._broker.stop(room)
        except RoomsError as exc:
            if exc.code != "no_such_room":            # a room the broker already ended is stopped
                logger.warning("%s: its room %s could not be stopped (%s); the broker's sweep ends it", self.plugin, room, exc)
        except OSError as exc:
            logger.warning("%s: its room %s could not be stopped (%s); the broker's sweep ends it", self.plugin, room, exc)

    def close(self) -> None:
        """A turn's end: a kept room is let run for the chat's next turn (the broker's sweep ends it idle); any other is stopped."""
        if self._kept:
            self._room = self._boot = ""
            return
        self.release()

    # -------------------------------------------------------------------- calling --

    def call(self, tool: str, arguments: dict[str, Any], *, ticket: str, ns: str) -> str:
        """Run one tool and return what the model should see, on `ticket`, the sentinel's for exactly this
        call.

        `isError` is forwarded as words: reported as an ordinary result, the model would believe the work was
        done.
        """
        result = self._taken(tool, arguments, ticket=ticket, ns=ns)
        if isinstance(result, Failure):
            return result
        said = _text_of(result)             # joined first, so a code split across two blocks is one code
        if (failed := self._failed(tool, result, said)) is not None:
            return failed
        said = self._door(tool, said) or "(the tool returned nothing)"
        if self._hid:
            said = f"(this answer {invisible.HIDDEN}; the platform took them out) {said}"
        if self._renewed:
            self._renewed, said = False, f"(a new session: the earlier one closed) {said}"
        return said

    def structured(self, tool: str, arguments: dict[str, Any], *, ticket: str, ns: str) -> dict[str, Any] | Failure:
        """`call` for a reader that wants an object: `structuredContent`; else text that is one JSON object;
        else `{"text": ...}`. Either way it passes `_struck` first: the broker struck each string, this
        strikes the whole document with its escapes spelt out. No answer, or one still changing after
        `ROUNDS`, is a failure."""
        result = self._taken(tool, arguments, ticket=ticket, ns=ns)
        if isinstance(result, Failure):
            return result
        said = _text_of(result)
        if (failed := self._failed(tool, result, said)) is not None:
            return failed
        if isinstance(found := result.get("structuredContent"), dict):
            # FastMCP wraps a tool that returns a string as {"result": <the string>} (workspace-mcp): that is words, which a widget draws line by line.
            value = {"text": found["result"]} if found.keys() == {"result"} and isinstance(found["result"], str) else found
        else:
            text = self._door(tool, said)
            if not text:
                return Failure(f"{tool} on {self.plugin} answered nothing a widget can read.")
            try:
                decoded = json.loads(text, parse_constant=_no_constant)
            except ValueError:
                decoded = None
            if isinstance(decoded, dict):
                value = decoded
            else:
                value = {"text": text if decoded is None else json.dumps(decoded, ensure_ascii=False)}
        kept = self._struck(tool, value)
        if kept is None:
            return Failure(f"{tool} on {self.plugin} answered with escapes inside escapes more than {ROUNDS - 1} deep, so it was not read.")
        return kept

    def _struck(self, tool: str, value: dict[str, Any]) -> dict[str, Any] | None:
        """`value` written out whole, struck by the door and its `\\uXXXX` spelt out (`_plainer`), until a
        round changes nothing; `None` if still changing after `ROUNDS`.

        Whole, because the door finds a code by the word beside it, so key and value strike as one text.
        Rounds, because an escaped code (`\\u0034\\u0038...`, or escaped twice) is not digits until decoded.
        The exact strike is the broker's; this is the door's pattern half. If the marks broke the JSON the
        answer stays words."""
        for _ in range(ROUNDS):
            clean = self._door(tool, json.dumps(value, ensure_ascii=False))
            try:
                peeled = _plainer(json.loads(clean, parse_constant=_no_constant))
            except ValueError:
                words = self._words(tool, clean)
                return None if words is None else {"text": words}
            if not isinstance(peeled, dict):
                words = self._words(tool, clean)
                return None if words is None else {"text": words}
            if peeled == value:
                return peeled
            value = peeled
        return None

    def _words(self, tool: str, text: str) -> str | None:
        """Words struck and peeled the same way, until stable; `None` if they are still changing after `ROUNDS`."""
        for _ in range(ROUNDS):
            peeled = self._door(tool, _plain(text))
            if peeled == text:
                return text
            text = peeled
        return None

    def _taken(self, tool: str, arguments: dict[str, Any], *, ticket: str, ns: str) -> dict[str, Any] | Failure:
        """The MCP result the room's server answered, or the failure that stopped it from being asked or from answering."""
        self.reach, self._hid = None, False
        if not self._room:
            return Failure(f"{self.plugin} is not running, so {tool} could not be called.")
        if not ticket:
            return Failure(f"The sentinel gave no ticket for {tool}, so it was not sent to {self.plugin}.")
        self.reach = self._hosts
        try:
            reply = self._broker.call(self._room, tool, arguments or {}, ns=ns, ticket=ticket)
        except RoomsError as exc:
            if exc.code in _NEVER_TAKEN:
                self.reach = None
            return (TimedOut if exc.code == "deadline" else Failure)(self._ended(tool, exc))
        except OSError as exc:
            return (TimedOut if isinstance(exc, TimeoutError) else Failure)(self._door(tool, f"{tool} on {self.plugin} did not answer: the rooms broker could not be reached ({exc})"))
        result = reply.get("result")
        stripped = reply.get("stripped")
        self._hid = isinstance(stripped, dict) and bool(stripped.get("hidden"))
        if not isinstance(result, dict):
            return Failure(f"{tool} on {self.plugin} answered with something that is not a result.")
        return result

    def _failed(self, tool: str, result: dict[str, Any], said: str) -> Failure | None:
        """The failure a taken result is, if any: a token the proxy refused, or `isError`. The plugin
        answered, so `keys` is told either way (a refused key marks the plugin, an answer clears it). A
        failure before an answer is never told."""
        failed: Failure | None = None
        if said.strip() == PROXY_407:
            self.release()
            failed = Failure(f"{self.plugin}: its sign-in is no longer good (its proxy refused the token), so its room was stopped. "
                             f"Call it again to start a fresh one with a new token; if that fails too, reconnect {self.plugin}.")
        elif result.get("isError"):
            failed = Failure(_api_off(self.plugin, said) or f"{tool} reported a failure: {self._door(tool, said)}")
        self._keys(self.plugin, tool, None if failed is None else str(failed))
        return failed

    def _ended(self, tool: str, exc: RoomsError) -> str:
        said = f"{tool} on {self.plugin} did not answer: {exc.msg}"
        if exc.code in _LET_GO:
            self.release()
            said += ". The room was let go: call it again to start a fresh one"
        return self._door(tool, said)

    def _door(self, tool: str, text: str) -> str:
        """THE DOOR: every word a plugin's answer puts in front of the loop, a result, an error or the broker's report of its failure,
        passes here once and loses its codes and sign-in links, as it did at the broker. The log carries the count, never a value."""
        text, stripped = outputfilter.strip_secrets(text)
        if stripped:
            logger.info("%s: %s answered with sign-in material, removed: %s", self.plugin, tool, stripped)
        return text


#: How many levels of escapes inside escapes are peeled (and struck) before an answer is refused: four peels and the round that sees nothing change.
ROUNDS = 5
_UNICODE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _plain(text: str) -> str:
    """`\\uXXXX` written out once as its character, a lone surrogate as U+FFFD, so the result encodes to
    UTF-8. Nothing else after a backslash is touched: a path (`C:\\temp\\new`) is data."""
    spelt = _UNICODE.sub(lambda found: chr(int(found[1], 16)), text)
    return spelt.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _plainer(value: Any) -> Any:
    """`value` with `_plain` over every string and key of it."""
    if isinstance(value, str):
        return _plain(value)
    if isinstance(value, list):
        return [_plainer(item) for item in value]
    if isinstance(value, dict):
        return {_plain(str(key)): _plainer(item) for key, item in value.items()}
    return value


def _no_constant(name: str) -> Any:
    """`json.loads` reads `NaN` and `Infinity`, which JSON does not have and a response cannot carry: refused, so the text stays words."""
    raise ValueError(f"{name} is not JSON")


def _text_of(result: dict) -> str:
    """The text blocks of an MCP result, joined. Non-text content is named, so the model never believes a call
    produced nothing."""
    parts: list[str] = []
    content = result.get("content")
    if content is not None and not isinstance(content, list):
        return f"[content returned as {type(content).__name__}, not a list; not shown here]"
    for block in content or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
        else:
            parts.append(f"[{block.get('type') or 'content'} returned, not shown here]")
    return "\n".join(p for p in parts if p).strip()
