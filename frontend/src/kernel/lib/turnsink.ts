/* What a frame does to ONE turn: the sink members every caller of the turn machinery shares (`useChatTurn.ts`). */
import type { SteerTakenFrame, SteeredFrame } from "../../contract/wire";
import type { Steer, TraceLine, Turn } from "./turntypes";
import type { FrameSink } from "./chatframes";


/** The sink members that are pure functions of ONE turn, built once for every caller, so
 *  `send` and `watch` cannot grow copies of them: two implementations of what a frame does
 *  to a turn is how the two drift, which is the same argument `applyFrame` makes one layer
 *  up.
 *
 *  `addCost` and `rememberTrace` stay at the call sites, because they are the two members the
 *  callers genuinely disagree about — a tab that wandered in prices nothing and names no run.
 *
 *  TAKES A PREDICATE RATHER THAN A KEY, so `turnSink` and `turnSinkByTrace` below share this
 *  body: `resume()` needs the same members keyed by TRACE — a pause has a trace id before
 *  the tap that resumes it ever learns the turn's local `key`. */
function turnSinkOver(setTurns: (u: (prev: Turn[]) => Turn[]) => void,
                      matches: (turn: Turn) => boolean):
    Pick<FrameSink, "patch" | "trace" | "addThinking" | "addStream" | "addUse" | "addStep"
      | "addSubagent" | "markGapIf" | "steered" | "steerTaken"> {
  const on = (fn: (turn: Turn) => Turn) =>
    setTurns((prev) => prev.map((t) => (matches(t) ? fn(t) : t)));
  return {
    patch: (change: Partial<Turn>) => on((t) => ({ ...t, ...change })),
    trace: (added: TraceLine) => on((t) => ({ ...t, trace: [...t.trace, added] })),
    addThinking: (text) => on((t) => _thought(t, text, undefined)),
    addStep: (update) => on((t) => ({ ...t, steps: update(t.steps) })),
    markGapIf: (missing) => on((t) => (missing(t.steps) ? { ...t, stepsGap: true } : t)),
    addSubagent: (frame) => on((t) => {
      if (!frame.subagent) return t;
      const known = t.subagents || [];
      return { ...t, subagents: known.some((s) => s.subagent === frame.subagent)
        ? known.map((s) => (s.subagent === frame.subagent ? frame : s)) : [...known, frame] };
    }),
    steered: (frame) => on((t) => _steered(t, frame)),
    steerTaken: (frame) => on((t) => _read(t, frame)),
    addUse: (tokensIn, tokensOut, cacheRead) => on((t) => ({
      ...t,
      tokensIn: (t.tokensIn || 0) + tokensIn,
      tokensOut: (t.tokensOut || 0) + tokensOut,
      cacheRead: (t.cacheRead || 0) + cacheRead,
    })),
    addStream: (channel, block, text) => on((t) => {
      /* NOTHING TO ADD, AND NOTHING TO ADD IT TO. An empty chunk is a no-op, and a `done`
         turn is not a place to append: `done` carries the authoritative text, so a delta
         arriving behind it from a slow socket must not grow the answer past what the
         transcript on disk says. A delta behind a pending Stop still lands: what the turn SHOWS is frozen (`asShown`). */
      if (!text || t.state === "done") return t;
      if (channel === "thinking") return _thought(t, text, block);
      /* A NEW BLOCK ON THE ANSWER LANE STARTS A NEW PARAGRAPH — on an agent loop the ordinary
         case: the model says what it is about to do, calls a tool, and comes back with
         something that is not a continuation of that sentence. THE EARLIER BLOCK STAYS ON
         SCREEN (`earlier`): replacing `output` with the new block took the words the owner
         was reading away from under them. */
      if (t.streamBlock === block) return { ...t, output: t.output + text, writing: true };
      /* AN ANSWER WRITTEN AGAIN WITH ITS TASKS' REPORTS (`reports_taken`) TAKES THE OLD ONE'S PLACE: two versions of one answer are never stacked, and the old
         words stay until the new ones arrive and then leave under the quiet line that says why (`updated`), never silently. */
      if (t.rewrite) return { ...t, streamBlock: block, output: text, rewrite: false, fold: false, updated: t.updated || Boolean(t.output.trim()), writing: true };
      /* AN ANSWER A MESSAGE CAME IN BEHIND GOES ON (`fold`): the next block continues it, one answer, never a second under it. */
      if (t.fold) return { ...t, streamBlock: block, output: `${t.output.trimEnd()}\n\n${text}`, fold: false, writing: true };
      return { ...t, streamBlock: block, output: text, earlier: _kept(t.earlier, t.output), writing: true };
    }),
  };
}

/** The words a turn shows: while a Stop is pending on a running turn, those at the press (`Turn.frozen`). The deltas behind it still land on `output`,
 *  so a cancel the server refused loses nothing, and a stream that reattached rebuilds the answer the run ends on. */
export function asShown(turn: Turn): Turn {
  return turn.stop && turn.frozen && (turn.state === "running" || turn.state === "reconnecting")
    ? { ...turn, output: turn.frozen.output, earlier: turn.frozen.earlier } : turn;
}

/** EXPORTED FOR THE REPLAY HARNESS (`dev/replay/`) — and nothing else. The harness feeds
 *  canned frames through the same `applyFrame` reducer as the backend stream, so it must
 *  write through the same per-turn sink rather than a second implementation of one. */
export function turnSink(setTurns: (u: (prev: Turn[]) => Turn[]) => void, key: number) {
  return turnSinkOver(setTurns, (t) => t.key === key);
}

/** `resume()` does not mint a turn — the pause already owns one — and the only id a decide
 *  POST or an `onDecided` prop ever carries is the run's trace, not that turn's local `key`. */
export function turnSinkByTrace(setTurns: (u: (prev: Turn[]) => Turn[]) => void, traceId: string) {
  return turnSinkOver(setTurns, (t) => t.traceId === traceId);
}


/** A message the owner sent while this turn worked, as the run's stream or the door's own answer tells it. A message this tab typed is already on the turn under
 *  the id it gave (`client_msg_id`), and the frame fills in what only the door knows (its row, whether the sentinel confirmed it); one another tab typed is new here
 *  and is drawn from the frame's own words. A frame that arrives after the run has READ the message (`steer_taken` is quick) does not un-read it. */
function _steered(turn: Turn, frame: SteeredFrame): Turn {
  const steers = [...(turn.steers ?? [])];
  const at = steers.findIndex((s) => (frame.client_msg_id && s.id === frame.client_msg_id)
    || (frame.message_id != null && s.messageId === frame.message_id));
  const earlier = at >= 0 ? steers[at] : undefined;
  const read = frame.message_id != null && (turn.steersRead ?? []).includes(frame.message_id);
  const next: Steer = {
    id: frame.client_msg_id || earlier?.id || `m${frame.message_id}`,
    text: earlier?.text ?? frame.text ?? "",
    state: read || earlier?.state === "read" ? "read" : "sent",
    ...(frame.message_id != null ? { messageId: frame.message_id } : {}),
    ...(frame.trusted === false ? { trusted: false } : {}),
  };
  if (at >= 0) steers[at] = next; else steers.push(next);
  return { ...turn, steers };
}

/** The loop read these messages: their bubbles say so. The ids are kept even when the bubble is not here yet, since the two frames can cross.
 *
 *  THIS IS WHERE THE THREAD'S ORDER IS MADE (`Turn.said`): the messages are drawn where they were read, and what streams next is the turn's `output`, as the server stores it
 *  (the messages' rows, then the run's one answer). `answered` says the run had written its answer when it read them: the answer goes on, so its words stay
 *  and the next block continues them after a blank line (`fold`) rather than starting a second answer. Read between two tool calls, the words on screen were narration before
 *  a call, which the thread never stores: they go with the piece as `earlier`. The model call that reads them has written nothing yet, so the working line stops saying an
 *  answer is being written (`writing`) until its first word. */
function _read(turn: Turn, frame: SteerTakenFrame): Turn {
  const ids = frame.message_ids ?? [];
  /* NARRATION IS NOT AN ANSWER, BUT IT WAS ON SCREEN: it goes with the piece as `earlier` (its notes line, above the messages it came before), never dropped. */
  const earlier = frame.answered ? turn.earlier ?? [] : _kept(turn.earlier, turn.output);
  const goesOn = Boolean(frame.answered && turn.output.trim());
  return { ...turn, steersRead: [...(turn.steersRead ?? []), ...ids],
           steers: (turn.steers ?? []).map((s) => (s.messageId != null && ids.includes(s.messageId) ? { ...s, state: "read" as const } : s)),
           said: [...(turn.said ?? []), { text: "", messageIds: ids, ...(earlier.length ? { earlier } : {}), steps: (turn.steps ?? []).length }],
           output: goesOn ? turn.output : "", fold: goesOn, streamBlock: undefined, earlier: [], writing: false, toolUnder: undefined, doingUnder: undefined, toolTail: undefined };
}

/** The blocks said so far, with `text` after them when it says anything. */
function _kept(earlier: string[] | undefined, text: string): string[] {
  return text.trim() ? [...(earlier ?? []), text] : earlier ?? [];
}

/** One thought, whether it arrived a token at a time or whole.
 *
 *  BOTH, because on the local lane the same reasoning arrives TWICE — streamed on the
 *  `thinking` channel while the model produces it, and then complete, on the `thinking` span
 *  the adapter emits when the turn ends. Appending both would print every thought twice.
 *  `block` is what tells the two apart: a chunk of the open block extends it, a chunk of a
 *  new one starts a paragraph, and the span (no block) REPLACES the draft it is the finished
 *  version of — the span's copy is the one that has been through the `<think>`-tag split.
 *
 *  One function rather than a branch in each of two sink members, so there is one reading of
 *  what a thinking block means. */
function _thought(turn: Turn, text: string, block: string | undefined): Turn {
  const blocks = [...(turn.thinking || [])];
  const last = blocks.length - 1;
  if (turn.thinkBlock && last >= 0 && (!block || block === turn.thinkBlock)) {
    blocks[last] = block ? blocks[last] + text : text;
  } else blocks.push(text);
  return { ...turn, thinking: blocks, thinkBlock: block };
}
