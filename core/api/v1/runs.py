
from __future__ import annotations

import asyncio
import contextlib
import sqlite3

from fastapi import Body, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from core.views import reads
from core.views.reads import citations as citations_mod
from core.views.reads import trace as trace_mod
from core.views.surfaces import activity as activity_mod
from core.views.surfaces import live as live_mod
from core.types import now_ms
from core.api.v1 import _streams as streams_mod
from core.api.v1._base import _conn, _decider, _sse, _writable, guarded, router
from core.agent.loop import presenter as presenter_mod
from core.agent.loop import frames as frames_mod
from core import version as version_mod
from core.runs import ack as ack_mod
from core.runs import cancel as cancel_mod
from core.runs import kept as kept_mod
from core.agent.loop import runbus as runbus_mod
from core.security import approvals as approvals_mod
from core.security import parks as parks_mod


@router.get("/runs")
def list_runs(request: Request, limit: int = Query(50, ge=1, le=500),
              ns: str | None = None, state: str | None = None, job: str | None = None) -> dict:
    """The runs list, filterable by state and by job, with every state's count in the same envelope so chips
    and list agree. States are grouped on the server (`core/runs/states.py`), not in the browser."""
    with contextlib.closing(_conn(request)) as c:
        rows = reads.list_runs(c, limit=limit, ns=ns, state=state, job=job)
        counts = activity_mod.run_state_counts(c, ns=ns)
    return {"items": rows, "total": sum(counts.values()), "states": counts}


@router.get("/runs/{trace_id}")
def get_run(request: Request, trace_id: str) -> dict:
    with contextlib.closing(_conn(request)) as c:
        found = reads.run_tree(c, trace_id)
        if found is None:
            raise HTTPException(404, "no such run")

        # Composed per request rather than stored: it is a pure function of the row and
        # its events, and a run's own record must not gain a second copy of itself that
        # can drift from the ledger it summarises.
        found["presented"] = presenter_mod.compose_run(found).to_dict()
        # The disclosure, beside the summary: same words the chat footer shows, from the
        # same one composer, so the two surfaces cannot drift.
        found["did"] = presenter_mod.did_lines(c, trace_id)
        return found


@router.get("/runs/{trace_id}/trace")
def get_run_trace(request: Request, trace_id: str) -> dict:
    """One run as the ordered steps it took, the stored twin of the `span` frames its live stream
    carried. The ordering rule and the version live with the reader, `core/views/reads/trace.py`."""
    with contextlib.closing(_conn(request)) as c:
        found = reads.steps_of(c, trace_id)
    if found is None:
        raise HTTPException(404, "no such run")
    return found


@router.get("/runs/{trace_id}/sources")
def get_run_sources(request: Request, trace_id: str) -> dict:
    """The tool results of one run its answer may cite as `[n]`, numbered as the loop numbered them.
    The binding lives with the reader, `core/views/reads/citations.py`."""
    with contextlib.closing(_conn(request)) as c:
        found = citations_mod.sources_of(c, trace_id)
    if found is None:
        raise HTTPException(404, "no such run")
    return found


@router.get("/runs/{trace_id}/subagents")
def get_run_subagents(request: Request, trace_id: str) -> dict:
    """A turn and the background tasks it started, for the Watch view's tree. Why the reader is
    three statements however many tasks there are: `core/views/reads/subagents.py`."""
    with contextlib.closing(_conn(request)) as c:
        found = reads.subagent_tree(c, trace_id)
    if found is None:
        raise HTTPException(404, "no such run")
    return found


def _schema_version(conn: sqlite3.Connection) -> int:
    """Read it, never hardcode it: a constant that describes the database is wrong one migration
    later, and the browser cannot notice."""
    return reads.schema_version(conn)


def contract_versions() -> dict:
    """The wire's version numbers, read from beside each producer; `/health` and the `hello`
    frame serve this one dict. Bump rule: `TURN_CONTRACT` in `core/agent/loop/frames.py`."""
    return {
        "turn": frames_mod.TURN_CONTRACT,
        "trace": trace_mod.TRACE_CONTRACT,
        "approval": approvals_mod.APPROVAL_CONTRACT,
    }


async def _until_shutdown(sub, stop, *, quiet_after: float):
    """Frames from this tab's queue; `None` after `quiet_after` seconds of silence; the end of the
    iterator when the server is shutting down."""
    # RACED, NOT POLLED: a poll could not notice shutdown inside uvicorn's five-second graceful
    # drain, which then cancelled a stream built never to close. THE PENDING GET SURVIVES THE LOOP,
    # deliberately: rebuilding it each pass would cancel a `Queue.get` that may already hold an
    # item, dropping a frame whenever the stream goes quiet or the server stops.
    pending: asyncio.Task | None = None
    try:
        while stop is None or not stop.is_set():
            if pending is None:
                pending = asyncio.ensure_future(sub.queue.get())
            watching = asyncio.ensure_future(stop.wait()) if stop is not None else None
            done, _ = await asyncio.wait(
                {pending} | ({watching} if watching is not None else set()),
                timeout=quiet_after, return_when=asyncio.FIRST_COMPLETED)
            if watching is not None and watching not in done:
                watching.cancel()
            if pending in done:
                frame, pending = pending.result(), None
                yield frame
            elif stop is None or not stop.is_set():
                yield None
    finally:
        if pending is not None:
            pending.cancel()


#: How long the live stream's endpoint waits on its queue before it checks the watcher and pings. The
#: watcher pings every 15 s itself; this is the backstop for one that is not, so the same pace.
_ENDPOINT_PING_S = 15.0


@guarded.get("/events/stream")
async def events_stream(request: Request) -> StreamingResponse:
    """Tells the open tab what changed: versions, not payloads, so a dropped frame costs one
    refresh. `core.views.surfaces.live` polls once per process; this endpoint subscribes."""
    # No credential is read from the query string (the bearer comes from the Authorization header
    # alone, `supplied_token`): there it would land in logs, history and referrers.
    watcher = live_mod.watcher_for(request.app.state.openassist_db)

    with contextlib.closing(_conn(request)) as c:
        schema_version = _schema_version(c)

    # THE SERVER-SIDE CAP, one layer under the leader election every tab runs: a client holding a
    # saturating number of tabs is refused HERE, with a sentence, rather than accepted onto a
    # connection pool that is already starving every other fetch. `_decider` is the fingerprint the
    # audit trail uses. Checked before the StreamingResponse exists: a 429 raised inside the
    # generator would arrive as a truncated 200, because headers are already sent.
    try:
        sub = watcher.subscribe(client=_decider(request))
    except live_mod.StreamCapExceeded as exc:
        raise HTTPException(status_code=429, detail={
            "error": "too_many_streams",
            "hint": (f"{exc.held} live streams are already open for this client "
                     f"(limit {live_mod.MAX_STREAMS_PER_CLIENT}). Close an old tab and "
                     f"reload — a saturated connection pool is why pages stall silently "
                     f"instead of failing."),
        }) from exc

    async def frames():
        try:
            revisions, counts = watcher.current()
            yield _sse("hello", {
                "schema_version": schema_version, "ts": now_ms(),
                # WHETHER THE FEED BEHIND THIS STREAM IS WORKING (`Watcher.feed_error`). The frames that follow come
                # from the watcher's cache, so a tab reconnecting over a failing feed would read "live" on them
                # and be stale; it waits for a `ping` instead, which only a good poll sends.
                "feed_error": watcher.feed_error,
                "frames": list(live_mod.FRAME_NAMES), **version_mod.identity(),
                # THE WIRE'S OWN VERSIONS, same dict `/health` serves — a tab open across a
                # contract bump notices here, on the connection it already holds, rather than
                # waiting for its next unrelated fetch.
                "contract": contract_versions(),
            })
            # Seed the tab with the world as it is: a connection that lands between two changes
            # would otherwise show nothing until something happens, which on a quiet system looks
            # like a broken stream.
            yield _sse("counts", {**counts, "ts": now_ms()})
            yield _sse("rev", {"v": revisions, "ts": now_ms()})

            stop = getattr(request.app.state, "shutting_down", None)
            async for frame in _until_shutdown(sub, stop, quiet_after=_ENDPOINT_PING_S):
                if await request.is_disconnected():
                    return
                if frame is None:
                    # The watcher pings every 15s; this is the backstop for the case where
                    # the watcher itself is wedged. An idle stream that stops emitting is
                    # indistinguishable from a dead one to every proxy in between. A watcher task
                    # that ended is started again here.
                    #
                    # NOT WHILE THE FEED IS NOT WORKING (it raised, or it hung): a ping from here would keep
                    # every tab reading "live" over a feed that has stopped. Say nothing and the browser's idle
                    # timeout (`STALL_MS`) flips the badge in about 45 s; the first good poll pings at once.
                    watcher.ensure_running()
                    if watcher.feed_error is None:
                        yield _sse("ping", {"ts": now_ms(), "source": "endpoint"})
                    continue
                yield _sse(*frame)
            # THE ONLY WAY THAT LOOP ENDS is the server saying it is going away, so this frame is
            # never a guess: a tab that is TOLD can reconnect on purpose, which makes an upgrade a
            # reload rather than a mystery.
            yield _sse("bye", {"reason": "server_shutdown", "ts": now_ms()})
        finally:
            watcher.unsubscribe(sub)

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/events")
def list_events(request: Request, limit: int = Query(100, ge=1, le=500),
                tool: str | None = None, ns: str | None = None, kind: str | None = None,
                trace_id: str | None = None, since_ms: int | None = None,
                status: str | None = None, model: str | None = None, plugin: str | None = None, refused: bool = False) -> dict:
    """The ledger's rows, sliceable: by tool, namespace, kind, trace, status, model, or one connector's tools (`plugin`), or only the tool calls the chat calls "Refused" (`refused`). A refused tool call carries `says`, the words it was refused with."""
    filters = {"tool": tool, "ns": ns, "kind": kind, "trace_id": trace_id, "status": status, "model": model, "plugin": plugin, "refused": refused}
    with contextlib.closing(_conn(request)) as c:
        return reads.events_page(c, filters, since_ms=since_ms, limit=limit)


def _rejects_the_plan(body: dict | None) -> bool:
    """Is this stop the plan card's Reject? `{"reason": "plan-rejected"}` is; no body, no reason or
    a null one is a plain stop. Any other reason is a 422, not a guess, and is not echoed back."""
    reason = (body or {}).get("reason")
    if reason is None:
        return False
    if reason != cancel_mod.PLAN_REJECTED:
        raise HTTPException(422, {
            "error": "bad_reason",
            "detail": f"reason must be absent or {cancel_mod.PLAN_REJECTED!r}",
            "hint": "Nothing was stopped."})
    return True


@guarded.post("/runs/{trace_id}/cancel")
def cancel_run(request: Request, trace_id: str,
               body: dict | None = Body(default=None)) -> dict:
    """Stop a run that is not over: going (it stops at its next boundary) or PARKED on a card
    (ends here). 200 either way; 409 once ended. `plan-rejected` is the plan card's Reject."""

    rejecting = _rejects_the_plan(body)

    with contextlib.closing(_writable(request)) as c:
        try:
            stopped = cancel_mod.request(c, trace_id, plan_rejected=rejecting)
        except cancel_mod.CancelRefused as exc:
            raise HTTPException(409, {
                "error": "not_cancellable", "detail": str(exc),
                "hint": "Open the run to see how it ended."}) from exc
    # THE OWNER'S STOP IS ONE OF THE FEW THINGS THAT CLOSES A PARK (never `cancel_mod`, which a forged `cancel_requested_ms` reaches): the calls
    # this run had parked for the morning go with it.
    parks_mod.close_run(trace_id, "the run was stopped")
    return {**stopped, **_the_agent_is_away(request, trace_id)}


@guarded.post("/operations/{operation_id}/ack")
def acknowledge_operation(operation_id: int, request: Request) -> dict[str, list[int]]:
    """Dismiss on a failed operation's card (`core.views.surfaces.activity.operations`): it and the other failures of its conversation, which the feed draws as one card.
    `acknowledged` is the ids this call marked, none when it was dismissed already. Behind the owner's bearer; it marks news seen and grants nothing."""
    with contextlib.closing(_writable(request)) as conn:
        row = ack_mod.failed(conn, operation_id)
        if row is None:
            raise HTTPException(404, {"error": "no_such_operation", "detail": "No failed operation by that id."})
        if row["acked_ms"] is not None:
            # A repeat changes nothing: a failure that came after the first dismissal was not on the card it dismissed.
            return {"acknowledged": []}
        siblings = activity_mod.unacked_siblings(conn, row["trace_id"], operation_id)
        return {"acknowledged": ack_mod.stamp(conn, [operation_id, *siblings])}


#: How long a Stop waits on the agent's health before it answers: the stop is already recorded, and this only chooses the words of the answer.
STOP_PROBE_S = 0.3


def _the_agent_is_away(request: Request, trace_id: str) -> dict:
    """`{"says": ...}` when this stop landed on a GOING run and the agent that would read it does not answer, else nothing: a parked run ends in the stop itself, and a
    deployment with no agent runs its turns here. The answer is the same 200 either way (the stop is recorded), and a stop that cannot bite yet says so.

    THE ASK COSTS A STOP ONE SHORT PROBE: the call waits up to `STOP_PROBE_S` for the agent's health, and only for a stop that landed on a going run, so a busy agent
    never holds the owner's Stop. An agent that is down refuses at once; one silent past the probe is said to be away."""
    from core.clients import cell as cell_client
    from core.jobs.scheduler import ready as ready_mod

    if not cell_client.configured():
        return {}
    with contextlib.closing(_conn(request)) as c:
        status = reads.run_status(c, trace_id)
    if status not in cancel_mod.UNSETTLED or ready_mod.agent_answers(STOP_PROBE_S):
        return {}
    return {"says": cancel_mod.STOPPED_WITH_THE_AGENT_AWAY}


#: How long the door waits for the room to open a stream before answering from the stored row. The
#: room's first frame is its own `accepted`, sent before it reads anything, so a room silent this
#: long is down or wedged (`stream_turn`'s own timeout is a generation's, an hour). Only the opening
#: is bounded: once the room has answered, a live run's frames may be minutes apart and the stream
#: waits.
ROOM_PATIENCE_S = 3.0

#: The statuses a stream still asks the room about: UNSETTLED, and PARKED too, since a subagent's
#: resumed leg takes its slot (`legs.resumed_leg`) before `replay.claim_resume` flips the row off
#: `needs_approval`/`needs_spec`, and a CLI resume registers its ring in another process. Once a run
#: is `ok`/`error`/`cancelled` nothing is launched into it again, and the row alone answers.
_MAY_BE_LIVE_IN_THE_ROOM = (*cancel_mod.UNSETTLED, *cancel_mod.PARKED)


async def _from_the_room(trace_id: str):
    """The room's frames for a run, minus its own `accepted` and live-edge marker; none when
    there is no room, it is unreachable or refuses, or is slow to open (`ROOM_PATIENCE_S`)."""
    # lazy on purpose: the trace path keeps its module-level imports to a short list, and the
    # cell client is not on it.
    from core.clients import cell as cell_client

    if not cell_client.configured():
        return
    frames = cell_client.stream_turn(trace_id).__aiter__()
    try:
        # `asyncio.timeout`, not `wait_for`: the stream's HTTP client is entered in this task
        # and must be read and closed in it, and `wait_for` would run the first read in
        # another.
        async with asyncio.timeout(ROOM_PATIENCE_S):
            name, payload = await frames.__anext__()
        while True:
            if name not in (runbus_mod.THE_LIVE_EDGE, runbus_mod.ACCEPTED):
                yield name, payload
            name, payload = await frames.__anext__()
    except (TimeoutError, StopAsyncIteration, cell_client.CellUnavailable,
            cell_client.CellRefused):
        return
    finally:
        with contextlib.suppress(Exception):
            await frames.aclose()


def _stored(request: Request, trace_id: str):
    with contextlib.closing(_conn(request)) as c:
        return reads.stored_run(c, trace_id)


@router.get("/runs/{trace_id}/stream")
async def stream_run(request: Request, trace_id: str) -> StreamingResponse:
    """Subscribe to a run you did not start, or reconnect to one you did; a finished run answers at
    once, from the ring or else the database. An UNSETTLED or PARKED row asks the room next."""

    row = _stored(request, trace_id)
    # A RUN THIS PROCESS HAS DECLARED IS A RUN, FROM ITS FIRST MOMENT: the one a Stop with a message waiting hands over to is registered when its
    # predecessor ends and its row is written when it starts, a beat later. A browser that follows it at once finds a topic with no frames, and
    # a 404 there was read as a dropped stream.
    if row is None and not runbus_mod.backlog_of(trace_id) and not runbus_mod.is_live(trace_id):
        raise HTTPException(404, "no such run")

    async def stream():
        yield _sse("accepted", {"trace_id": trace_id})
        seen = False
        async for frame in streams_mod.heartbeat(runbus_mod.follow(trace_id), every=streams_mod.STREAM_PING_S):
            if frame is None:
                yield _sse("ping", {"ts": now_ms()})
                continue
            seen = True
            yield _sse(*frame)
        if seen:
            return
        stored = row
        # ONLY a settled run is the whole answer without asking: asking there would make every run
        # older than the ring wait on a round trip to the room. A room that does not open in time,
        # or ends without a terminal frame, gives way to the row.
        if stored is not None and stored["status"] in _MAY_BE_LIVE_IN_THE_ROOM:
            ended = False
            async for frame in streams_mod.heartbeat(_from_the_room(trace_id), every=streams_mod.STREAM_PING_S):
                if frame is None:
                    yield _sse("ping", {"ts": now_ms()})
                    continue
                yield _sse(*frame)
                ended = ended or frame[0] in runbus_mod.TERMINAL
            if ended:
                return
            stored = _stored(request, trace_id)
        # The ring has been garbage-collected, or the room had nothing to add. The database
        # is the authority — say what it says rather than leaving the stream silent. A failed
        # turn's words ride `kept`, as on the live frame (`core.runs.kept`).
        status, output = (stored["status"], stored["output"]) if stored else ("unknown", None)
        yield _sse("done", {"trace_id": trace_id, "status": status, **kept_mod.done_fields(status, output),
                            "replayed": False, "from_store": True})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no"})


