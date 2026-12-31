/* THE FRAME REDUCER: one server frame in, one change to a turn out.
 *
 * It answers *what does this frame mean for the turn on screen* — a pure function over a
 * sink, with no fetch, no socket, no timer and no React in it. The hook keeps the transport.
 * `applyFrame` is the ONE place a live turn and a REATTACHED turn are made to agree: a
 * reducer with no transport in it cannot grow a second copy.
 */
import type {
  AcceptedFrame, DeltaFrame, DoneFrame, ErrorFrame, ResumedFrame, RoutedFrame, SpanFrame,
  CompactingFrame, FinishingFrame, SteerTakenFrame, SteeredFrame, SubagentFrame, TraceLine, TraceStep, WaitingFrame,
} from "./turntypes";
import type { ReportsTakenFrame, ToolProgressFrame, ToolStartedFrame } from "../../contract/wire";

import { feed } from "./markfeed";
import { markRunSettled } from "./runsended";
import * as tracesteps from "./tracesteps";
import { traceLineForSpan } from "./traceshape";

/** How a route names the provider it asks (`core/types.provider_adapter`). */
const PROVIDER_ADAPTER = "provider:";

/** Everything a frame handler needs to touch, so that ONE handler can serve every caller: a
 *  caller can only decline a capability by handing in a sink that does not do it.
 *
 *  `addCost` and `rememberTrace` are the two members a caller declines. A rejoined stream
 *  passes a no-op `addCost` for a reason worth stating precisely: `GET /runs/{id}/stream`
 *  REPLAYS THE FRAME RING before going live, so it delivers spans that were already priced
 *  once — by the connection that dropped, by another tab, or by this turn's earlier leg —
 *  and pricing them again would double the turn's spend. The `done` frame carries the
 *  conversation's authoritative totals either way. */
export type FrameSink = {
  patch: (fields: Record<string, unknown>) => void;
  trace: (line: TraceLine) => void;
  addThinking: (text: string) => void;
  addCost: (spent: number) => void;
  rememberTrace: (traceId: string) => void;
  /** WORDS, AS THEY ARRIVE. Its own member rather than a `patch`, because appending is not
   *  setting: two chunks racing through `patch` would each write the value they read, so the
   *  second would erase the first. This one reads the turn it is updating.
   *
   *  `block` says which model call the words belong to. A block this turn has not seen starts
   *  a new paragraph — for `answer` that means replacing what was on screen, because an agent
   *  loop's narration before a tool call is not a prefix of the answer that comes after it.
   *
   *  Takes the frame's fields RAW rather than a narrowed channel and two coerced strings: the
   *  narrowing says something the implementation has to decide anyway, and the front door's
   *  size ceiling is a real budget (ADR-009) rather than a formality. */
  addStream: (channel: string | undefined, block: string | undefined,
              text: string | undefined) => void;
  /** WHAT THIS TURN HAS USED, summed from its own spans. Beside `addCost` rather than folded
   *  into it: tokens are not pricing — they are what the run consumed, which is true whoever
   *  is watching, and they are the numerator of the one fraction on the inspector that a
   *  reader can act on. */
  addUse: (tokensIn: number, tokensOut: number, cacheRead: number) => void;
  /** THE ONE VOCABULARY FOR LIVE AND STORED (shared with `kernel/lib/tracesteps.ts`). A
   *  pure update over the turn's own `steps`, never a step handed in ready-made — a tool
   *  call's running count and a thought's `index` are both counted off the array as it
   *  stands, which only the caller holding that array can do without threading a second
   *  piece of state through every member here. */
  addStep: (update: (steps: TraceStep[]) => TraceStep[]) => void;
  /** A HOLE ONLY THE STEPS CAN SHOW: `missing` is asked of this turn's steps as they stand
   *  when it applies — in order with every `addStep` before it — and `stepsGap` is set when
   *  it says yes, never cleared here. `patch` cannot say this: it sets fields blind, and the
   *  frame that knows what it needs does not hold the array. Optional: a sink that draws no
   *  Timeline loses nothing by leaving it out. */
  markGapIf?: (missing: (steps: TraceStep[]) => boolean) => void;
  /** A BACKGROUND TASK THIS TURN STARTED, merged by its trace id so a replay after a reconnect
   *  names each task once — what puts the Watch control on a turn watched live. Optional: a
   *  sink that draws no Watch control leaves it out and loses nothing else. */
  addSubagent?: (frame: SubagentFrame) => void;
  /** A MESSAGE THE OWNER SENT WHILE THE RUN WENT, as the run's own stream tells it (`steered`: the door took it; `steer_taken`: the loop read it). Optional: a sink
   *  that draws no steers loses nothing else. A tab that sent the message already holds it; a second tab learns it here. */
  steered?: (frame: SteeredFrame) => void;
  steerTaken?: (frame: SteerTakenFrame) => void;
};

function _oneLine(text: string | undefined, limit = 96): string {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  return clean.length > limit ? `${clean.slice(0, limit - 1)}…` : clean;
}

/** A `done` frame's status that PARKS the run rather than ending it — the two pauses that
 *  show a card in the thread and carry a `resume()` back to a second leg. Named apart
 *  from `merge.ts`'s wider `PAUSED` (which also holds `needs_key`/`needs_you`, server states
 *  with no in-thread resume path yet): the smallest set that is true today, not the
 *  server's whole pause vocabulary, so a run nothing can resume is never parked. */
const PARKED_STATUSES = new Set(["needs_approval", "needs_spec"]);

/** WHAT A FAILED TURN SAYS: the server's own sentence when the frame brought one, and
 *  otherwise the same sentence composed around the exception — `relay._a_leg_that_died`'s
 *  and `runbus.launch`'s crash arm's own wording, so an older server that sent only `error`
 *  reads exactly as a current one does. Never the exception on its own, which reads like a
 *  crash dump, and never a bare "(error)", which says nothing at all. */
function failedSaying(output: string | undefined, error: string | null | undefined): string {
  if (output) return output;
  if (error) return `This turn stopped on an unexpected error (${error}).`;
  return "This turn ended in an error the server did not explain.";
}

/** THE TWO ENDINGS THE REAPER WRITES where a silent room used to read `error` (`core/loop/reap.py`), in words for a frame that
 *  brought none: a restart took the room (`abandoned`, a failed turn: its answer is lost), or a stop was pending when it died
 *  (`cancelled`, a stopped turn: the owner's own Stop, which is not a failure). Never the bare status in brackets. */
const ENDED_WORDS: Record<string, string> = {
  abandoned: "This turn was lost in a restart before it finished. Ask again to run it.",
  cancelled: "This turn was stopped before it finished.",
};

export function applyFrame(name: string, payload: unknown, sink: FrameSink): void {
  /* THE HEARTBEAT, FIRST: it exists for the transport (`readSSE` reads three missed as a dead connection) and says nothing about the turn, so it
     must not end a rate-limit wait the way every other frame does, just below. */
  if (name === "ping") return;
  /* THE MARK WATCHES EVERY FRAME GO BY, live, rejoined or replayed, and decides what it shows (`markstate`); a turn is still made here and only here. */
  feed({ on: "frame", name, payload }, sink.patch);
  /* A RATE-LIMIT WAIT IS SAID UNTIL THE NEXT FRAME, whichever frame that is: the chain asks
     again the moment the wait is over, so anything arriving after it is the wait having
     ended. The line names the model it waits on and why, never a countdown the server did
     not send. */
  if (name === "waiting") {
    const d = payload as WaitingFrame;
    /* A reason that already names the model ("m is answering another chat first", "m is loading") is the whole line: the
       seconds are the load deadline there, not a wait anyone promised. */
    const model = d.model || "the model";
    sink.patch({ waitingFor: d.reason?.startsWith(model) ? d.reason
      : `waiting ${Math.ceil(Number(d.seconds) || 0)} s for ${model} — ${d.reason || "rate-limited"}` });
    return;
  }
  sink.patch({ waitingFor: undefined });
  /* A TOOL CALL BEGAN (the Overview's "busy · <tool>"): while it runs the run is not writing, and the working line names it until its `span` lands.
     A start taken back (`tool_settled`: held or refused) is no longer under way. The step list draws the call from its span, as before. */
  if (name === "tool_started") { sink.patch({ writing: false, toolUnder: (payload as ToolStartedFrame).tool || undefined, doingUnder: (payload as ToolStartedFrame).doing, toolTail: undefined }); return; }
  if (name === "tool_settled") { sink.patch({ toolUnder: undefined, doingUnder: undefined, toolTail: undefined }); return; }
  /* ITS LAST LINES WHILE IT RUNS, drawn under the working line (`LiveTail`) until the call's span lands; the stored output takes over then. */
  if (name === "tool_progress") { sink.patch({ toolTail: payload as ToolProgressFrame }); return; }
  /* A MESSAGE THE OWNER SENT WHILE THE RUN WENT: the door took it (`steered`) and the loop read it (`steer_taken`). The bubble is the turn's own (`Turn.steers`); the
     step list says when it was read, in the owner's words. */
  /* A STOP IS LETTING AN APPROVED CALL FINISH: said once, so the box is not silent until the call returns. */
  if (name === "finishing") { sink.patch({ finishing: String((payload as FinishingFrame).tool || "an approved step") }); return; }
  /* THE LOOP IS WRITING A CHECKPOINT: the wait before the first word is named while it lasts (`CompactingNote`). Its end also ends the summary's own working line
     ("summarising the earlier turns"), which no later frame clears before the answer's first word; a summary whose budget ran out says what stood in for it. */
  if (name === "compacting") {
    const d = payload as CompactingFrame;
    if (!d.done) { sink.patch({ compacting: true, compactingSince: Date.now(), compactingLocal: d.on_machine, compactTrimmed: false }); return; }
    sink.patch({ compacting: false, busyWith: undefined, ...(d.trimmed ? { compactTrimmed: true } : {}) });
    if (d.trimmed) sink.trace({ label: "trimmed older steps", detail: "the summary took too long" });
    return;
  }
  if (name === "steered") { sink.steered?.(payload as SteeredFrame); return; }
  if (name === "steer_taken") {
    sink.steerTaken?.(payload as SteerTakenFrame);
    sink.trace({ label: "read your message", detail: "the agent took it into this run" });
    return;
  }
  /* ITS BACKGROUND TASKS REPORTED BACK: after an answer, the run writes the answer again with them, and the next answer block takes the old one's place
     (`turnsink.addStream`) under a quiet line, so the reader never sees two versions stacked. */
  if (name === "reports_taken") {
    const d = payload as ReportsTakenFrame;
    if (d.answered) sink.patch({ rewrite: true });
    const n = d.tasks?.length ?? 0;
    sink.trace({ label: "read task reports", detail: `${n || "its"} background task${n === 1 ? "" : "s"} reported back` });
    return;
  }
  if (name === "accepted") {
    /* The run is named before it has done anything: a turn the owner wants to stop while it
       is still compiling could not be addressed otherwise — the Stop button can only
       cancel a run it can name. */
    const d = payload as AcceptedFrame;
    if (d.trace_id) sink.rememberTrace(d.trace_id);
    // `messageId` from the same frame: the question's row already exists when this
    // arrives, so the turn on screen and the row on disk share one identity from the
    // first frame rather than trading places later. A run followed from its stream route
    // (`GET /runs/{id}/stream`) opens with an `accepted` that names the run alone: it must not
    // erase the row id a turn that carries on a message was made with.
    sink.patch({ traceId: d.trace_id, ...(d.message_id != null ? { messageId: d.message_id } : {}) });
    return;
  }
  if (name === "routed") {
    const d = payload as RoutedFrame;
    /* ONLY A PIN NAMES THE MODEL HERE. For the owner's chain the route's model is its FIRST member, which the chain skips when it cannot answer (a cloud member on a machine-only turn,
       a key that was refused), so naming it drew "claude/haiku" over an answer from a local model. The model that answers is the one a call records (`span`, below). */
    const pinned = (d.rules_fired || []).some((rule) => rule.startsWith("provider-explicit("));
    sink.patch({
      /* ONLY A PIN IS KNOWN HERE: `local_only` is the route refusing any endpoint off this machine. Where an unpinned turn ran is what its calls record, and nothing has
         been called yet, so it is left unsaid (the provider's name is not a place: `ollama-local` can be re-pointed). */
      ...(pinned ? { model: d.model } : {}), ns: d.ns, local: d.local_only === true ? true : undefined,
      asks: d.adapter?.startsWith(PROVIDER_ADAPTER) ? d.adapter.slice(PROVIDER_ADAPTER.length) : undefined,
      /* THE CEILINGS AND THE CLOCK, off the wire rather than invented here. Undefined
         rather than a fallback when the server sends nothing: a client that filled in a
         plausible default would render a fraction that looks measured and is not, which is
         a worse answer than no fraction at all. */
      caps: {
        tokens: d.cap_max_tokens ?? undefined,
        toolCalls: d.cap_max_tool_calls ?? undefined,
        wallS: d.cap_max_wall_s ?? undefined,
      },
      serverStartedMs: d.started_ts ?? undefined,
      /* A resumed leg starts here rather than at zero — the count belongs to the run, not
         to the connection this tab happens to be holding. */
      stepCount: d.steps_before || 0,
    });
    /* WHAT THE CONTEXT STAGE ALREADY READ happened before this frame was sent, so it is the
       one decision frame that becomes a STEP, not just a working line: `applyRouted` inserts
       it right after `prompt`, where a reopened trace puts it. No-op when the turn read
       nothing. */
    sink.addStep((steps) => tracesteps.applyRouted(steps, d));
    /* WORDS, NOT CODES. The server sends the routing decisions in plain language
       (`route_words`, composed beside the rules themselves); the rule ids survive in the
       hover title and on the run row, because Audit is the technical record and a
       conversation is not. */
    /* `decided` on every line this branch emits: they are the routing decision, made
       before anything is spent, and a working line that counted them as steps would tell
       the reader a turn had done things when it had done none. */
    sink.trace({ label: "routed",
                 detail: `${d.model}${d.local_only === true ? " · local" : ""}`
                       + (d.route_words ? ` · ${d.route_words}` : ""),
                 title: (d.rules_fired || []).join(" → "),
                 source: d.local_only === true ? "local" : undefined, decided: true });
    /* WHY THERE IS NO FOLD: Opus returns its reasoning encrypted — an empty `thinking`
       field beside a signature, `display: "omitted"` by the vendor's documented default —
       and an absent fold is indistinguishable from a broken one, so the line says so. It
       rides in the under-the-hood trail rather than the transcript: it is a fact about the
       engine, and a line on every single turn would bloat the conversation. */
    if (d.reasoning === "private") {
      sink.trace({ label: "reasoning", decided: true,
                   detail: "kept private by the model — it returns a signature, not the text" });
    }
    if (!d.allowed) sink.patch({ state: "done", output: `⛔ ${d.reason}` });
    return;
  }
  if (name === "delta") {
    /* THE WORDS, WHILE THEY ARE BEING WRITTEN. `done` is the only other frame carrying the
       answer's text, so without this the first word would appear when the last one does.

       TWO KINDS OF STREAM, and conflating them would put the compiler's JSON in the
       transcript. `label === "answer"` is the run's own work and belongs on screen; every
       other label is the control plane thinking ABOUT the turn — the intent compile, the
       critic, a compaction — whose text is machinery and whose only readable content is
       `says`, composed server-side. So the machinery drives the working line and nothing
       else. */
    const d = payload as DeltaFrame;
    if (d.label !== "answer") {
      sink.patch({ busyWith: d.says });
      return;
    }
    /* THE MACHINERY HAS HANDED OVER: the answer lane streaming means the intent read, the recall and the critic are done, and the line must not go on saying
       "looking through your notes" under an essay being written. */
    if (d.channel !== "thinking" && d.text) sink.patch({ busyWith: undefined });
    sink.addStream(d.channel, d.block, d.text);
    return;
  }
  if (name === "lost") {
    /* The replay ring rolled while we were away. The totals stay right (the `done` frame
       is authoritative); what is owed is the admission that the middle of a long run's
       replay was dropped. */
    const d = payload as { frames?: number; reason?: string };
    /* THE DOOR'S OWN `lost` (the agent's stream to this run ended with no ending) names no count: it says so, in its own words, and the working line says it too, so
       the tab does not read Working for as long as the agent is away. The answer's next words take the line down. */
    if (d.frames === undefined && d.reason) {
      sink.trace({ label: "gap", bad: true, detail: d.reason });
      sink.patch({ busyWith: d.reason, stepsGap: true });
      return;
    }
    sink.trace({ label: "gap", bad: true,
                 detail: `${d.frames || "some"} step(s) happened while disconnected and `
                       + `are not shown — the run's totals still count them` });
    // THE RING'S HOLE IS A HOLE IN `steps` TOO — it is built from these same frames, one
    // at a time, and a frame that never arrived is a step this array will never have.
    // Flagged rather than patched around: once the turn settles, `Timeline.tsx` refetches
    // `GET /api/v1/runs/{trace_id}/trace`, which reads the ledger rather than this
    // connection's own view of it.
    sink.patch({ stepsGap: true });
    return;
  }
  if (name === "span") {
    const d = payload as SpanFrame;
    // The first span is where the client learns which run it is watching, which is what
    // makes the Stop button able to name it.
    if (d.trace_id) sink.rememberTrace(d.trace_id);
    if (d.kind === "thinking") {
      /* The reasoning, as it arrives: most of the wait on a deep turn, which is why it
         streams. */
      sink.addThinking(d.text || "");
      sink.trace({ label: "thinking", detail: _oneLine(d.text), source: "thinking" });
      sink.addStep((steps) => tracesteps.applySpan(steps, d));
      return;
    }
    sink.trace(traceLineForSpan(d));
    /* WHO ANSWERED, as the call recorded it: the answering model's own call (never the machinery's: the intent read, the recall and the critic carry `overhead`). The last one wins, so a skip
       that handed the call on names the model that took it. */
    if (d.kind === "model_call" && !d.overhead && d.model) sink.patch({ model: d.model });
    // This turn's own spend, accumulated as it happens. The `done` frame carries the
    // CONVERSATION's running total, which answers a different question.
    sink.addCost(Number(d.cost || 0));
    sink.addUse(Number(d.tokens_in || 0), Number(d.tokens_out || 0),
                Number(d.cache_read || 0));
    /* THE STEP NUMBER THE SERVER ASSIGNED, not a count of what arrived. Only a tool call
       carries one, so this is left alone by every other span rather than being recomputed
       from the trace, which would count routing lines too. */
    /* A CALL THAT ENDED is no longer under way, and nothing has been written since it (`Turn.writing`). */
    if (d.kind === "tool_call") sink.patch({ writing: false, toolUnder: undefined, doingUnder: undefined, toolTail: undefined, ...(d.step ? { stepCount: d.step } : {}) });
    else if (d.step) sink.patch({ stepCount: d.step });
    sink.addStep((steps) => tracesteps.applySpan(steps, d));
    return;
  }
  if (name === "done") {
    const d = payload as DoneFrame;
    const parked = Boolean(d.status && PARKED_STATUSES.has(d.status));
    /* THE COUNTS HEAR IT HERE, at the end or the pause the owner sees, not when a re-read of the server's lists catches the row (`lib/runsended`). */
    markRunSettled(d.trace_id, parked);
    /* A RUN STOPPED WITH A MESSAGE WAITING IS NOT A STOPPED FLOW: the server started the next run with it, and the tab follows (`continues`). This turn ends on
       what it had said, with the quiet line its stop facts carry (`stopped.interrupted`, the same on a reload), so the thread reads as one conversation and not a "stopped" turn followed by a new one. */
    const carried = Boolean(d.continues && d.status === "cancelled");
    sink.patch({
      state: parked ? "paused"
        : carried ? "done"
        : d.status === "cancelled" ? "stopped"
        : d.status && !d.status.startsWith("ok") ? "failed" : "done",
      ...(d.stopped ? { stopped: d.stopped } : {}),
      ...(d.capped ? { capped: d.capped } : {}),
      ...(carried ? { continues: { traceId: d.continues!.trace_id, messageId: d.continues!.message_id, text: d.continues!.text } } : {}),
      /* THE WHY, NOT JUST THE FACT. Three rules, by what the ending is:
         - PARKED: the pause's own text, or nothing. A resume the room refused ends as
           `done{status: "needs_approval", error: "CellRefused: …", resumed: false}` — a
           routine outcome, the pause still standing — and its `error` is the exception,
           for the log: written here it would put a stack-trace line in the paused bubble,
           and the card's record already carries the decide route's sentence for it.
         - `status: "error"`: the room's sentence (`output`), or one composed around the
           exception for an older server that sent only `error` (`failedSaying`).
         - anything else: `output`, then `error`, then the words for a reaper ending (`ENDED_WORDS`), then the status template. */
      ...(parked ? (d.output ? { output: d.output } : {})
        : carried ? {}
        : { output: d.status === "error" ? failedSaying(d.output, d.error)
          : d.output || d.error || ENDED_WORDS[d.status ?? ""] || `(${d.status})` }),
      approvals: d.approvals || [],
      cost: d.cost,
      traceId: d.trace_id,
      status: d.status,
      report: d.report || "",
      did: d.did || [],
      // WHY A FAILED TURN FAILED, beside the sentence `output` already carries — absent on
      // every ending that is not `model_unavailable`/`crash`/`refused`/`room_unreachable`/`restarting`.
      ...(d.reason ? { reason: d.reason } : {}),
      // THE FACTS BEHIND A REFUSAL, when the server has them: the page links the plugin whose tools filled the window.
      ...(d.refusal ? { refusal: d.refusal } : {}),
      // THE WORDS IT HAD ALREADY WRITTEN, as their own field: `output` is why it stopped.
      ...(d.kept ? { kept: d.kept } : {}),
      // The answer's row id, completing the pair `accepted` started: a branch switch has to
      // send back a head the server can store.
      answerId: d.message_id,
      // The plan, when the run stopped to show it. Read here rather than fetched,
      // so the card is on screen in the same frame the pause is.
      spec: d.spec,
      specPrompt: d.spec_prompt,
      askedId: d.asked_id,
      /* THE STREAM IS OVER AND THIS FRAME IS AUTHORITATIVE: `output` above is the run's own
         final text, which is not necessarily what was last streamed. What stops a late delta
         appending to it is `addStream`'s own refusal to touch a `done` turn, not a clearing
         of the block ids here. */
      /* WHO ANSWERED, when the server says: the `routed` frame named the chain's first
         member, and a skip hands the call on. */
      ...(d.model ? { model: d.model } : {}),
      /* THE BADGE'S NUMBER, from the server's own clocks: the run's wall time, not the
         span sum — the receipt's figure, so the two never disagree again. */
      ...(d.took_ms != null ? { tookMs: d.took_ms } : {}),
    });
    sink.addStep((steps) => tracesteps.applyDone(steps, d));
    return;
  }
  if (name === "subagent") {
    /* A BACKGROUND TASK WAS STARTED BY THIS TURN. One trace line, and the task itself on the
       turn so it can be watched; its report lands in the thread as its own row when it ends,
       written by the server. */
    const d = payload as SubagentFrame;
    sink.trace({ label: "background", detail: `${d.title || "a task"} — ${d.status || "queued"}` });
    sink.addSubagent?.(d);
    return;
  }
  if (name === "queued") {
    /* THIS TURN IS BEHIND ANOTHER ONE IN THE SAME CONVERSATION, and it has not started.
       Sent only when the wait is real: one turn at a time per conversation is enforced
       server-side (`core/loop/runbus._hold_conversation`), and an uncontended turn never
       emits this.

       WHY IT IS WORTH A FRAME: "it is thinking" and "it has not begun" look identical on
       screen and are different facts, and the trace row is what a reader sees afterwards — a
       turn that took ninety seconds because it waited eighty is a different story from one
       that took ninety seconds thinking. */
    const d = payload as { note?: string };
    sink.patch({ state: "running" });
    sink.trace({ label: "waiting", detail: d.note || "another turn of this conversation is finishing first" });
    return;
  }
  if (name === "resumed") {
    const d = payload as ResumedFrame;
    /* THE PAUSE IS OVER AND THE TURN IS WORKING AGAIN — one frame, and it is what makes a
       resumed run watchable at all. A trace that paused closed its stream with
       `done{status: needs_approval}`, so everything downstream of that frame — this
       reducer, the ring replay, `follow` itself — treated the turn as finished.

       Clearing `approvals` is the load-bearing half: the pause card renders from that list
       and nothing else would empty it, so a resumed turn would stream its new work under a
       card still asking for a decision that was made. `output` goes with it: the parked
       turn's text is the pause message ("waiting for your approval"), and would caption
       live work with the reason it had stopped.

       REPLAY-SAFE BY CONSTRUCTION, which is why it is a frame in the ring rather than a
       flag on the listener: a tab arriving an hour later replays routed → spans →
       done(paused) → resumed → spans → done(ok) and lands in the state a tab that watched
       it live ends in. */
    // `streamBlock` is deliberately NOT cleared with `output`. Every model call mints its
    // own block id server-side, so the second leg's first chunk carries one this turn has
    // not seen and starts a fresh paragraph on its own; and in the impossible case that it
    // carried the old id, appending to the `""` this line just wrote is the same answer.
    // `writing` goes with `output`: the plan's words made it true, and the second leg has
    // written nothing yet, so the working line must not say an answer is being written.
    sink.patch({ state: "running", approvals: [], output: "", writing: false, toolUnder: undefined, doingUnder: undefined, toolTail: undefined });
    sink.trace({ label: "resumed", detail: "decided — continuing", decided: true });
    // THE PAUSE STEP GOES WITH THE PAUSE CARD: the `answer` step added for the
    // `done{status: needs_approval}` that closed the first leg is the same contradiction one
    // layer down, and `applyResumed` undoes it. THE DECISION THAT LIFTED THE PAUSE rides
    // this frame, folded onto the pause step rather than a step of its own, so a live tab
    // and a reopened trace agree.
    //
    // A DECISION WITH NO PAUSE TO LAND ON is a hole, not a no-op: a tab that picked this run
    // up from a ring that no longer holds the pause cannot draw what was decided, so its
    // steps are marked gapped and the Timeline reads `/trace` instead. Asked BEFORE the
    // fold below, which is what makes the pause no longer undecided.
    sink.markGapIf?.((steps) => tracesteps.applyDecision(steps, d).missed);
    sink.addStep((steps) => tracesteps.applyResumed(steps, d));
    return;
  }
  if (name === "error") {
    const d = payload as ErrorFrame;
    // THE SAME RULE AS `done`'s error ending: `output` is the sentence `runbus.launch`'s
    // crash arm composes, `error` the exception beside it for the log. An older server
    // sent only `error`, and the sentence is composed around it the same way.
    sink.patch({ state: "failed", output: failedSaying(d.output, d.error),
                ...(d.reason ? { reason: d.reason } : {}) });
    sink.addStep((steps) => tracesteps.applyError(steps, d));
  }
}
