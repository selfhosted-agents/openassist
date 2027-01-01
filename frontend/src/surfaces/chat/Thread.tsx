/* The conversation itself: what was said, how it was answered, and what it cost.
 *
 * The thing this must never get wrong: **an irreversible action pauses mid-turn**, and the
 * pause has to be visible in the conversation where it happened, showing the actual command
 * rather than the tool's name. A run that stopped and said nothing is indistinguishable from
 * a run that finished badly.
 *
 * Under every answer, one Timeline (`./Timeline.tsx`): the turn's receipt, which unfolds
 * the trace inline under the turn (`./TraceSection.tsx`); the slide-over inspector
 * (`./TurnInspector.tsx`) stays one click from there for the detail the rows do not carry.
 * An error is one human line, never raw JSON.
 *
 * THE DECIDE CARD IS NOT HERE. A paused turn's approval card lives in the floating
 * approval sheet (`./ApprovalSheet.tsx`), bottom-anchored above the composer — never a
 * transcript row. The thread keeps the pause marker (the "Paused:" line) and the quiet
 * record of each decision (`DecisionRecords`), so the pause is visible where it
 * happened without the thing you tap scrolling away.
 */
import { Fragment, lazy, memo, Suspense, useContext, useMemo, useRef, useState } from "react";

import { useNavigate } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { PANE_LIMITS, setPaneWidth, usePaneWidths } from "../../kernel/lib/panePrefs";
import { Splitter } from "../../kernel/ui/Splitter";
import { Markdown, type FenceRenderers } from "../../kernel/ui/Markdown";
import { LiveLine } from "../../kernel/ui/LiveLine";
import { CitedAnswer } from "./Cited";
import { ranHeavy, splitJudged, splitNoticed } from "./judged";
import { ChartBlock } from "../../kernel/ui/ChartBlock";
import { PlanCard } from "./PlanCard";
import { Bubble } from "./Turn";
import { AskedText } from "./AskedText";
import { imageSrc, Thumbs } from "./Attach";
import { FinishingNote, SteerBubble, SteerLine, StopNote, unreadSteers } from "./Steer";
import { UnverifiedLine } from "./Unverified";
import { MemoryAsks } from "./MemoryAsks";
import { MemorySaved } from "./MemorySaved";
import { ReportLine } from "./ReportLine";
import { plainWire } from "../../kernel/lib/words";
import { DecisionRecords } from "../../kernel/shell/decisionRecords";
import { StillPausedTraces } from "./stillPaused";
import { EditQuestion, QuestionActions, WorkingLine } from "./TurnParts";
import { LiveTail } from "./LiveTail";
import { Streaming, unmarked } from "./Streaming";
import { Timeline } from "./Timeline";
import { copyAnswer } from "./copyAnswer";
import { questionAbove, rerunsOf, tipOf } from "./branches";
import { Toast } from "../../kernel/ui/Toast";
import { askedBefore, askedOfTurn, NoneRan } from "./NoneRan";
import { NoToolRan } from "./NoToolRan";
import { PageInstructions } from "./PageInstructions";
import { CompactingNote } from "./CompactingNote";
import { AnswerOrFailedCall, toolsCalled } from "./ToolCallAsAnswer";
import { callsOf } from "../../kernel/lib/calls";
import { DidLine, Steps } from "./Steps";
import { RunStatePill, type RunState } from "./Composer";
import { OffNote } from "./OffNote";
import { SystemNotices } from "./SystemNotice";
import { FailedTurn } from "./FailedTurn";
import { failedStatus, stoppedStatus } from "./failed";
const TurnInspector = lazy(() => import("./TurnInspector"));
import { CONTINUE_TEXT, ContinueLine, FOLLOWUP, FollowUpLine, UpdatedLine, inThread } from "./ContinueLine";
import { useChildren } from "./children";
import { ForksBlock } from "./Forks";
import { HelpersBlock } from "./Helpers";
import { spawnedBy } from "./Watch";
import { arrivals, buildTimeline, workAround } from "./threadOrder";
import { useScrollAnchor } from "./scrollAnchor";
import { useStickToBottom } from "./stickToBottom";
import type { SpanFrame } from "../../contract/wire";
import type { Message, Turn } from "../../kernel/lib/turntypes";
import { asShown } from "../../kernel/lib/turnsink";

/* ` ```chart ` blocks in an ANSWER render as real charts, through the lazy chart split. */
const ANSWER_FENCES: FenceRenderers = { chart: ChartBlock };

/* A SETTLED ANSWER'S MARKDOWN IS PARSED ONCE. The thread re-renders wholesale on every
 * streaming frame, and nothing memoized the leaf — so a long answer above the turn being
 * watched was re-parsed for every chunk that landed below it. A settled turn's source
 * string never changes, so this memo hits on every frame after the first; the streaming
 * answer is Markdown too (`Streaming.tsx`), and its one block is the only thing that is re-read per chunk. */
export const SettledAnswer = memo(function SettledAnswer({ source, traceId, heavy = false }: { source: string; traceId?: string | null; heavy?: boolean }) {
  /* A HEAVY TURN'S JUDGING FOLDS (`judged.ts`), its `[n]` marks the same chips as the answer's, and so does an answer under the unverified notice (`splitNoticed`). */
  const { answer, judged } = heavy ? splitJudged(source) : { answer: source, judged: null };
  const { notice, rest } = splitNoticed(answer);
  return (
    <div className="answer-type">
      {notice === null ? <CitedAnswer source={answer} traceId={traceId} fences={ANSWER_FENCES} /> : (
        <>
          <Markdown source={notice} />
          {rest ? (
            <details data-testid="unverified-fold" className="mt-2">
              <summary className="cursor-pointer text-micro text-fg-dim">Show what it wrote</summary>
              <CitedAnswer source={rest} traceId={traceId} fences={ANSWER_FENCES} />
            </details>
          ) : null}
        </>
      )}
      {judged !== null ? (
        <details data-testid="judged-fold" className="mt-2 text-fg-dim">
          <summary className="cursor-pointer text-micro">How this was judged</summary>
          <CitedAnswer source={judged} traceId={traceId} />
        </details>
      ) : null}
    </div>
  );
});

/** WHERE EACH PIECE OF `Turn.said` DRAWS THE CALLS BEFORE IT: a piece with words (the answer it had given, or what it said while it worked) draws, in one block above
 *  them, the calls made since the block before it. A piece with none (it read the message between two calls and had written nothing) is no block: an empty "Used 4
 *  tools" above the message read as an answer of its own, and its calls go with the next block, the answer, as a reload draws them. `from` is where
 *  each piece's calls start, and `rest` where the answer's own do. */
function saidSpans(said: Turn["said"]): { from: number[]; words: boolean[]; rest: number } {
  const from: number[] = [];
  const words: boolean[] = [];
  let start = 0;
  for (const piece of said ?? []) {
    const has = Boolean(piece.text.trim() || piece.earlier?.some((block) => block.trim()));
    from.push(start);
    words.push(has);
    if (has) start = piece.steps ?? start;
  }
  return { from, words, rest: start };
}

/** WHAT A RUN SAID WHEN IT READ THE OWNER'S MESSAGES, drawn between the question and the answer that follows them: each answer it had already given, then the messages it read after it. This is
 *  the order the stored thread has (`Turn.said`), so a turn watched live and the same turn after a reload read alike. */
function SaidBefore({ turn, onWithdraw, onResend }: { turn: Turn; onWithdraw?: (messageId: number) => void; onResend?: (text: string, clientMsgId?: string) => void }) {
  const spans = saidSpans(turn.said);
  return (
    <>
      {(turn.said ?? []).map((piece, at) => {
        /* THE CALLS IT MADE BEFORE IT READ THEM stand above them, with the words they led to, in one block (`saidSpans`); the running answer below draws the rest. */
        const calls = spans.words[at] ? callsOf(turn.steps?.slice(spans.from[at], piece.steps ?? 0)) : [];
        return (
          <Fragment key={at}>
            {spans.words[at] ? (
              <Bubble role="assistant">
                <Steps calls={calls} /><Narration blocks={piece.earlier} />
                {piece.text ? <SettledAnswer source={piece.text} traceId={turn.traceId} heavy={ranHeavy(turn.steps)} /> : null}
              </Bubble>
            ) : null}
            {(turn.steers ?? []).filter((steer) => steer.messageId != null && piece.messageIds.includes(steer.messageId)).map((steer) => (
              <SteerBubble key={steer.id} steer={steer} onWithdraw={onWithdraw} onResend={onResend} />
            ))}
          </Fragment>
        );
      })}
    </>
  );
}

/** WHAT THE RUN SAID WHILE IT WORKED (`Turn.earlier`): notes, not the answer; the last text it wrote is the answer. One quiet line,
 *  "Notes while working", that opens to each earlier block on a tap, above the answer they led to: a model that wrote its answer, called a tool and wrote
 *  it again is read once, and nothing it wrote is dropped. Never `.answer-type`, and a reload draws it in the trace and not here. A block the final answer
 *  holds word for word is not kept twice. */
const Narration = memo(function Narration({ blocks, answer = "" }: { blocks?: string[]; answer?: string }) {
  const shown = (blocks ?? []).map(unmarked).filter((block) => block.trim() && !answer.includes(block.trim()));
  if (!shown.length) return null;
  return (
    <LiveLine testId="narration" className="mb-3" label="Notes while working">
      <div className="flex flex-col gap-1 border-l-2 border-line-hi pl-3.5 text-fg-dim">
        {shown.map((block, at) => <Markdown key={at} source={block} breaks />)}
      </div>
    </LiveLine>
  );
});

/** WHERE THE RUN STANDS, as the thread's last line while the reader is at the bottom (`Composer.tsx` floats it above the box once they leave): in the flow, so
 *  the receipt, a card or a line that arrived after the thread followed the bottom is never under it. Always this tall, drawn or not, and the room the
 *  float takes when the reader leaves, so nothing moves as they come and go. */
function ThreadEnd({ state }: { state: RunState | null }) {
  return (
    <div data-testid="thread-end" className="flex h-[3.25rem] items-end nav:-ml-2">
      {state ? <RunStatePill state={state} /> : null}
    </div>
  );
}

/** The opening line every checkpoint carries for the model (`core/compaction/domain/checkpoint.SUMMARY_OPEN`): an instruction to it, not news to the reader, so the
 *  summary opened from the divider starts at what was summarised. A checkpoint without it is shown whole. */
const MODEL_ONLY_OPENING = /^Checkpoint of earlier conversation, for reference only\.[^\n]*\n+/;

/** A compaction's row (the loop's summary pass or a manual `/compact`): one thin line, never a bubble. It is not an answer to the turn above it, so it offers
 *  no Regenerate, no branch arrows, no edit, and it does not read as one: the checkpoint is the product's own paraphrase of turns that are still there, written
 *  for the model. The summary is one tap away ("view") rather than gone. */
function CompactionDivider({ message }: { message: Message }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="my-2" role="separator" aria-label="earlier messages summarised">
      <div className="flex items-center gap-2">
        <span className="h-px flex-1 bg-line" aria-hidden="true" />
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
          className="text-micro text-fg-dimmer hover:text-fg whitespace-nowrap">
          Earlier messages summarised · <span className="underline underline-offset-2">{open ? "hide" : "view"}</span>
        </button>
        <span className="h-px flex-1 bg-line" aria-hidden="true" />
      </div>
      {open ? (
        <div className="mt-2 px-2.5 py-2 bg-surface-2 border border-line rounded text-ui">
          <Markdown source={message.content.replace(MODEL_ONLY_OPENING, "")} />
        </div>
      ) : null}
    </div>
  );
}

export function Thread({ messages, turns, stored, busy, onRetry, onPinnedChange, pinned,
                        tree, headId, onSend, onSwitch, onWithdraw, note, modelBackAt = null, session, noImages = null,
                        cleanAfter = null, fill = false, runState = null }: {
  messages: Message[];
  turns: Turn[];
  /** The stored work of each turn this tab owns, by trace id (`mergeThread`): what the thread says of its background tasks once it has been read after they ran. */
  stored?: ReadonlyMap<string, SpanFrame[]>;
  busy: boolean;
  /** Every message including the branches you are NOT looking at, sent only when a
   *  conversation has actually forked. Absent is the common case and means "one of one". */
  tree?: Message[];
  /** Re-ask, with `replaces` naming the question being replaced. The server forks; nothing
   *  here mutates the transcript, so a second tab sees the same thing this one does. */
  onSend?: (text: string, opts?: { replaces?: number; without?: string; images?: (string | number)[] }) => void;
  /** Said under an edit that keeps an image when the model a turn asks first takes none (`Chat.tsx`): the edit waits until it is removed. */
  noImages?: string | null;
  /** Take back a message sent to a running turn before it reads it (`DELETE /sessions/{id}/steers/{message_id}`). */
  onWithdraw?: (messageId: number) => void;
  /** Which tip the conversation is looking at. With `tree`, this is what says which live
   *  turns belong to the branch on screen and which to one you walked away from. */
  headId?: number | null;
  /** Move the conversation's durable head to another branch's tip. */
  onSwitch?: (headId: number) => void;
  /** Own the available height instead of capping at a fraction of the viewport. */
  fill?: boolean;
  /** The `seq` of the newest message the owner's Start clean removed from the model's view: a line is drawn after it, so what the model no longer holds is visible. */
  cleanAfter?: number | null;
  /** The conversation these turns belong to: its forks are read and drawn under the answers they were made from. */
  session?: string;
  /** When the chain's cooling model is back (`modelBackAt`), so a failed turn's Retry counts down to it. */
  modelBackAt?: number | null;
  onRetry: (prompt: string, clientMsgId?: string) => void;
  /** The host owns "am I following the stream", because the jump-to-latest button lives in
   *  the composer row beneath this box. */
  onPinnedChange: (pinned: boolean) => void;
  pinned: boolean;
  /** Where the conversation's run stands: the thread's last line while the reader is at the bottom (`ThreadEnd`). */
  runState?: RunState | null;
  /** What `/compact` found on the pass that summarised nothing — never a message, since
   *  that pass wrote no row at all. `Chat.tsx` clears it the moment anything else happens
   *  here, so it never outlives the exchange it was about. */
  note?: string | null;
}) {
  const widths = usePaneWidths();
  /* A live turn's image is the data URL this tab sent, or an id the chat keeps (an edit's). */
  const srcOf = (value: string | number): string => (typeof value === "number" ? imageSrc(session ?? "", value) : value);
  const boxRef = useRef<HTMLDivElement | null>(null);
  // WHICH question is open for editing, by id. Held here rather than per-bubble so
  // opening a second edit closes the first — two open editors are two answers to
  // "what am I about to ask", and only one of them can be sent.
  const [editing, setEditing] = useState<number | null>(null);
  /* WHERE FOCUS GOES WHEN AN EDIT CLOSES, which takes the box that held it away: cancelled, to that question's pencil as it is drawn again; sent, to the message box, since the
     question it was on is replaced. */
  const cancelled = useRef<number | null>(null);
  const penOf = (id: number) => (el: HTMLButtonElement | null) => {
    if (el && cancelled.current === id) { cancelled.current = null; el.focus(); }
  };
  const closeEdit = (id: number, sent: boolean) => {
    cancelled.current = sent ? null : id;
    setEditing(null);
    if (sent) document.querySelector<HTMLElement>("textarea[aria-label=message]")?.focus();
  };
  const children = useChildren(session);
  /* THE PAUSE SENTENCE IS THE SERVER'S, written when the run paused: "needs your approval ... one tap runs it". Once the owner has denied that card and the run is still paused it
     would send them to approve what they refused, so it is not drawn; the record under the answer says what is true, with its Deny again. A name the model calls a tool by is said as
     what the tool does (`plainWire`), as the cards say it. */
  const denied = useContext(StillPausedTraces);
  const forksOf = (answer: number | null | undefined) =>
    answer == null || !children.data ? [] : children.data.forks.filter((f) => f.forked_at_message === answer);
  /* WHAT THE ANSWER BAR'S LAST PRESS SAID. Held here and not in the bar: Regenerate replaces the row it was pressed on, and a
     toast kept by that row would go with it. */
  const [said, setSaid] = useState<string | null>(null);
  const copyOf = (text: string) => () => { void copyAnswer(text).then(setSaid); };
  /* THE VERSIONS OF AN ANSWER are the question's siblings that say the same words: each time it was asked again the server forked
     the conversation, so paging between them is switching the head to another branch's tip. */
  const pagerFor = (question: { id: number } | null) => {
    const asked = question ? tree?.find((m) => m.id === question.id) : undefined;
    if (!tree || !asked) return undefined;
    const kin = rerunsOf(tree, asked);
    const at = kin.findIndex((m) => m.id === asked.id) + 1;
    if (kin.length < 2 || at < 1) return undefined;
    return { at, of: kin.length, go: (to: number) => {
      const target = kin[to - 1];
      if (target && onSwitch) onSwitch(tipOf(tree, target));
    } };
  };
  /* FORK FROM HERE: the conversation up to and including this answer becomes a new one, opened at once. */
  const navigate = useNavigate();
  const forkOf = (answer: number | null | undefined) => (session && answer != null ? () => {
    api<{ id: string }>(`/sessions/${encodeURIComponent(session)}/fork`, { method: "POST", body: { message_id: answer } })
      .then((made) => navigate(`/chat/${encodeURIComponent(made.id)}`))
      .catch((error: unknown) => setSaid(`It was not forked: ${error instanceof Error ? error.message : String(error)}`));
  } : undefined);
  /* "TRY AGAIN" ON A FOLDER JUST WIDENED (`SystemNotice.tsx`): the ordinary send, a new message with its own id, offered only while nothing runs here. */
  const tryAgain = onSend && !busy ? (text: string) => onSend(text) : undefined;
  const againOf = (asked: { id: number; content: string } | null) => (onSend && asked ? () => {
    onSend(asked.content, { replaces: asked.id });
    setSaid("Regenerating. Both versions are kept.");
  } : undefined);
  /* WHICH TURN'S INSPECTOR IS OPEN. The thread owns this — one open panel at a time,
     keyed so each turn gets a fresh tab state, closed by Esc or ×. */
  const [inspected, setInspected] = useState<{
    key: string; turn?: Turn; message?: Message; question: string;
  } | null>(null);

  /* SCROLL IS SACRED (checklist item 6). The thread follows the bottom only while the reader is there, and only for NEW CONTENT (`arrivals`) that made the column
     taller; a gesture up lets go at once, and only a move back down to the end (or Jump to latest) pins again (`stickToBottom.ts`). `useScrollAnchor` holds an
     unpinned reader's place when something above them changes height. */
  const stick = useStickToBottom(boxRef, pinned, onPinnedChange, arrivals(messages, turns));
  /* A column that SHRINKS (a trace closed from its footer) lowers the height the follow compares against: left at the taller
     figure, the next row to land under a reader still at the bottom would not read as growth and would not be followed. */
  const registerRow = useScrollAnchor(boxRef, stick.pinnedNow, stick.shrank, stick.wrote);

  /* ONE TIMELINE, NOT TWO LISTS.
     This rendered every server message and then every local turn, so the moment anything
     wrote to the conversation from somewhere else — an approval decided on /approvals, a
     detached run finishing after you came back — that newer answer appeared ABOVE a turn
     you had already watched happen. It was caught in a gate screenshot rather
     than by any assertion, because both lists were individually in the right order.

     Both clocks are this machine's, so they are comparable. Server rows are forward-filled
     from the last known timestamp: an old row without `created_ms` inherits the position it
     already had rather than jumping to the top of the conversation, and `sort` is stable so
     rows sharing a millisecond keep their sequence order. */
  /* WHAT A LATER TURN REPLACED IS NOT DRAWN, and neither is a stored row a live turn is
     already drawing. Two ways the same message reaches this list twice.

     The transcript this replaced projected everything into a branching repository, where a
     superseded turn became a sibling and only the head branch rendered — so both problems
     were solved by the structure and neither had to be thought about. A flat timeline has
     no such notion, so it is stated here: regenerating showed the old answer and the new
     one at once, and a reloaded turn appeared twice, once as a row and once as itself. */
  /* WHICH TURNS ARE ON THE BRANCH YOU ARE LOOKING AT, and which stored rows they are
     already drawing. Two ways one message reaches this list twice, and one way it reaches
     it zero times if you get the order wrong.

     The transcript this replaced projected everything into a branching repository, so a
     superseded turn became a sibling and only the head branch rendered — the structure
     answered both questions and neither had to be thought about. A flat timeline has no
     such notion, so the rule is stated:

       · THE SERVER'S HEAD PATH DECIDES. `messages` is the branch being looked at, so a
         live turn whose question is not on it belongs to a branch you walked away from.
       · A stored row is skipped only when a turn that IS BEING DRAWN already draws it.
         Computing that before deciding which turns are hidden is the way to render
         nothing at all: the first version suppressed the row AND the turn, so walking
         back to an earlier answer showed an empty conversation.

     Extracted to `./timeline.ts` (`buildTimeline`) so the pending-card dock can ask the
     same question — "is the paused turn still the newest thing here" — from the exact
     ordering this renders, rather than a second computation that could disagree with it. */
  /* A HELPER'S ROWS ARE NOT CHAT MESSAGES (`Helpers.tsx`): its report and its card's bubble live in its line under the answer that started it, and the parent's follow-up
     turn reads them and answers once (`core/subagents/followup.py`), under a system line rather than a question (`FollowUpLine`). */
  const timeline = buildTimeline(messages.filter(inThread), turns, tree, headId);
  /* A RUN THAT READ THE OWNER'S MESSAGES draws its work around them on a reload as it did live (`workAround`). */
  const around = useMemo(() => workAround(messages), [messages]);
  /* THE TOOLS THIS CONVERSATION HAS CALLED: a reply that is a JSON call counts as a failed call only for a tool that exists (`ToolCallAsAnswer`). */
  const called = useMemo(() => toolsCalled(...messages.map((m) => m.work), ...turns.map((t) => t.steps)), [messages, turns]);
  /* ONLY THE NEWEST FAILURE COUNTS DOWN. The chain's cooldown is one fact about now: an old failed turn, or one that failed for
     another reason, must not tick beside it and open its Retry at the same moment. */
  const lastFailed = [...timeline].reverse().map((entry) => (entry.message && failedStatus(entry.message.status) ? `m${entry.message.id}`
    : entry.turn?.state === "failed" ? `t${entry.turn.key}` : null)).find(Boolean) ?? null;
  /* A turn that is not settled (paused on a card, failed) offers no Copy, Regenerate or Fork: a reloaded row gates exactly as a live one. */
  const settled = (message: Message) => !message.status || message.status === "ok";
  /* `?trace=1` opens the newest answer's trace, the page's own deep link to it. */
  const traceFirst = new URLSearchParams(window.location.search).get("trace") === "1"
    ? timeline.reduce((at, entry, i) => (entry.turn || entry.message?.role !== "user" ? i : at), -1)
    : -1;
  /* ONE RUN, SEVERAL ANSWER ROWS: a run that read the owner's messages as it went stores the answer it had given in front of each (`append_before`), so two messages
     read make three rows of one trace. Each is drawn where it was said, and only the LAST carries the run's steps, receipt and helpers: drawn under every piece, one
     run read as three. */
  const pieces = new Set<number>();
  const answered = new Set<string>();
  [...messages].reverse().forEach((m) => {
    if (m.role !== "assistant" || m.kind || !m.trace_id || !settled(m)) return;
    if (answered.has(m.trace_id)) pieces.add(m.id);
    answered.add(m.trace_id);
  });

  /* THE INSPECTOR'S TITLE. A stored answer carries no question of its own — the title is
     the nearest question above it (a live turn's own prompt, or the closest user
     message), so the panel always names what it is the trace of. */
  const questionFor = (idx: number): string => {
    for (let i = idx - 1; i >= 0; i--) {
      const entry = timeline[i];
      if (entry?.turn) return entry.turn.prompt;
      if (entry?.message?.role === "user") return entry.message.content;
    }
    return "";
  };

  return (
    <>
    {/* role=log + aria-live: a stream a screen reader cannot hear is a stream only some
        people can follow. */}
    <div ref={boxRef}
      onScroll={stick.onScroll}
      role="log" aria-live="polite" aria-relevant="additions text"
      aria-label="conversation" aria-busy={busy}
      className={`overflow-y-auto pr-1 [overflow-anchor:none] ${fill ? "flex-1 min-h-0" : "max-h-[56vh]"}`}>
      {/* The prototype's thread is one 760px column; the scroll container is full-bleed and this
          column is the measure. */}
      <div id="chat-thread" className="relative max-w-thread mx-auto w-full px-4 nav:px-6 pt-6 pb-1">
      {/* THE THREAD'S WIDTH IS THE OWNER'S: its right edge drags it between 640 and 1280 px, centred, so the drag counts twice. */}
      <Splitter label="Resize the conversation" controls="chat-thread" value={widths.thread} min={PANE_LIMITS.thread.min} max={PANE_LIMITS.thread.max}
        reset={PANE_LIMITS.thread.default} scale={2} className="absolute inset-y-0 right-0"
        onChange={(width, done) => setPaneWidth("thread", width, done)} />
      {timeline.map(({ message, turn: held }, idx) => {
        const turn = held && asShown(held);
        const rowKey = message ? `m${message.id}` : `t${turn?.key}`;
        /* THE INSPECTOR'S OPENER. Every turn summary carries this; the panel it opens
           is rendered once below, owned by the thread. */
        const inspect = (entry: { turn?: Turn; message?: Message }) => () =>
          setInspected({
            key: entry.turn ? `t${entry.turn.key}` : `m${entry.message?.id}`,
            turn: entry.turn,
            message: entry.message,
            question: entry.turn ? entry.turn.prompt : questionFor(idx),
          });
        const row = message && message.kind === "compaction" ? (
        <CompactionDivider message={message} />
      ) : message && message.kind === FOLLOWUP ? (
        <FollowUpLine />
      ) : message && pieces.has(message.id) ? (
        <Bubble role="assistant">
          <Steps calls={callsOf(around.get(message.id))} />
          <AnswerOrFailedCall text={message.content} rows={message.work} called={called} traceId={message.trace_id}>
            <SettledAnswer source={message.content} traceId={message.trace_id} heavy={ranHeavy(message.work)} />
          </AnswerOrFailedCall>
        </Bubble>
      ) : message ? (
        <>
        <Bubble role={message.role}
          tone={message.status === "needs_approval" || message.status === "needs_spec" ? "paused"
            : failedStatus(message.status) ? "bad"
            : message.status && message.status !== "ok" && !stoppedStatus(message.status) ? "pending" : undefined}
          below={message.role === "user" && editing !== message.id ? (
            <>
              <QuestionActions message={message} tree={tree} penRef={penOf(message.id)}
                onSwitch={onSwitch} onEdit={(m) => setEditing(m.id)} />
              {message.origin === "unverified" ? <UnverifiedLine /> : null}
              {message.steer ? (
                <SteerLine state={message.steer}
                  onWithdraw={message.steer === "sent" && onWithdraw ? () => onWithdraw(message.id) : undefined}
                  onResend={message.steer === "not_delivered" ? () => onRetry(message.content) : undefined} />
              ) : null}
            </>
          ) : undefined}>
          {message.role === "user"
            ? (editing === message.id
                ? <EditQuestion message={message} onCancel={() => closeEdit(message.id, false)} noImages={noImages}
                    images={session ? (message.images ?? []).map((image) => ({ src: imageSrc(session, image.id), value: image.id })) : []}
                    onSave={(text, images) => {
                      closeEdit(message.id, Boolean(text.trim()));
                      if (text.trim()) onSend?.(text, { replaces: message.id, images });
                    }} />
                : <><AskedText text={message.content} />
                    {session && message.images?.length ? <Thumbs srcs={message.images.map((image) => imageSrc(session, image.id))} /> : null}</>)
            : <>
                <Steps calls={callsOf(around.get(message.id) ?? message.work)} ms={message.took_ms}
                  waiting={message.status === "needs_approval"} />
                {failedStatus(message.status)
                  ? <FailedTurn text={message.content} kept={message.kept} refusal={message.refusal} reason={message.refusal?.reason}
                      backAt={rowKey === lastFailed ? modelBackAt : null}
                      onRetry={(() => {
                        const asked = questionAbove(messages, message.id);
                        return onSend && asked ? () => onSend(asked.content, { replaces: asked.id }) : undefined;
                      })()}
                      onSendWithout={(() => {
                        const asked = questionAbove(messages, message.id);
                        return onSend && asked ? (plugin: string) => onSend(asked.content, { replaces: asked.id, without: plugin }) : undefined;
                      })()} />
                  : message.status === "needs_approval" && message.trace_id && denied.has(message.trace_id) ? null
                  : <AnswerOrFailedCall text={message.status === "ok" && !message.kind ? message.content : null} rows={message.work} called={called} traceId={message.trace_id}>
                      {message.status === "ok" && message.trace_id && !message.kind ? <NoneRan message={askedBefore(messages, message)} rows={around.get(message.id) ?? message.work} /> : null}
                      <SettledAnswer source={message.status === "needs_approval" ? plainWire(message.content) : message.content} traceId={message.trace_id} heavy={ranHeavy(message.work)} />
                      {message.status === "ok" && message.trace_id && !message.kind ? <NoToolRan answer={message.content} rows={message.work} traceId={message.trace_id} /> : null}
                    </AnswerOrFailedCall>}
                <DidLine lines={message.did} />
              </>}
          {message.role !== "user" && message.stopped ? <StopNote facts={message.stopped} /> : null}
          {message.role === "assistant" && message.capped ? <ContinueLine limit={message.capped} onContinue={onSend && !busy && idx === timeline.length - 1 ? () => onSend(CONTINUE_TEXT) : undefined} /> : null}
          {message.role === "assistant" && !message.kind ? <MemorySaved traceId={message.trace_id} ok={message.status === "ok"} /> : null}
          {message.role === "assistant" && message.status === "ok" && !message.kind ? <MemoryAsks asked={questionAbove(messages, message.id)?.content} traceId={message.trace_id} /> : null}
          {message.role !== "user" && message.trace_id
            ? <DecisionRecords traceId={message.trace_id} />
            : null}
          {message.role !== "user" ? <><ReportLine session={session} traceId={message.trace_id} rows={message.work} /><PageInstructions rows={message.work} /><OffNote rows={message.work} /><SystemNotices rows={message.work} onTryAgain={tryAgain} /></> : null}
          {message.role !== "user" ? <ForksBlock forks={forksOf(message.id)} /> : null}
          {message.role !== "user" && message.trace_id ? (
            <HelpersBlock traceId={message.trace_id} session={session ?? ""}
              count={spawnedBy({ work: message.work })} />
          ) : null}
          {message.role !== "user" ? (
            <Timeline thinking={message.thinking} work={message.work}
              traceId={message.trace_id} onInspect={inspect({ message })}
              waiting={message.status === "needs_approval"}
              defaultOpen={idx === traceFirst || undefined}
              onCopy={settled(message) && message.content ? copyOf(message.content) : undefined}
              onAgain={settled(message) ? againOf(questionAbove(messages, message.id)) : undefined}
              onFork={settled(message) ? forkOf(message.id) : undefined}
              pager={pagerFor(questionAbove(messages, message.id))} />
          ) : null}
        </Bubble>
        </>
      ) : turn ? (
        <div>
          {/* A FOLLOW-UP TURN HAS NO QUESTION OF THE OWNER'S to draw: the tab adopts it with an empty prompt (`Chat.tsx`). */}
          {turn.prompt ? <Bubble role="user"
            below={turn.messageId && editing !== turn.messageId ? (
              <QuestionActions
                message={{ id: turn.messageId, seq: 0, role: "user", content: turn.prompt }}
                tree={tree} onSwitch={onSwitch} penRef={penOf(turn.messageId)}
                onEdit={() => setEditing(turn.messageId ?? null)} />
            ) : undefined}>
            {editing === turn.messageId
              ? <EditQuestion
                  message={{ id: turn.messageId, seq: 0, role: "user", content: turn.prompt }}
                  onCancel={() => { if (turn.messageId) closeEdit(turn.messageId, false); }} noImages={noImages}
                  images={(turn.images ?? []).map((value) => ({ src: srcOf(value), value }))}
                  onSave={(text, images) => {
                    if (turn.messageId) closeEdit(turn.messageId, Boolean(text.trim()));
                    if (text.trim()) onSend?.(text, { replaces: turn.messageId, images });
                  }} />
              : <><AskedText text={turn.prompt} /><Thumbs srcs={(turn.images ?? []).map(srcOf)} /></>}
          </Bubble> : null}
          <SaidBefore turn={turn} onWithdraw={onWithdraw} onResend={onRetry} />
          <Bubble role="assistant"
            tone={turn.state === "failed" ? "bad"
              : turn.state === "paused" ? "paused"
              : turn.state === "running" || turn.state === "reconnecting" ? "pending"
                : undefined}>
            <Steps calls={callsOf(turn.steps?.slice(saidSpans(turn.said).rest))} waiting={turn.state === "paused"}
              live={(turn.state === "running" || turn.state === "reconnecting") && !turn.writing}
              going={turn.toolUnder ? { tool: turn.toolUnder, doing: turn.doingUnder } : undefined}
              ms={turn.state === "done" ? turn.tookMs : null} />
            <Narration blocks={turn.earlier} answer={turn.output} />
            {turn.spec && onSend ? (
              <PlanCard spec={turn.spec} prompt={turn.specPrompt || ""}
                replaces={turn.messageId} onSend={onSend} />
            ) : null}
            {turn.state === "done"
              ? <AnswerOrFailedCall text={turn.stepsGap ? null : turn.output} rows={turn.steps} called={called} traceId={turn.traceId}>
                  {turn.stepsGap ? null : <NoneRan message={askedOfTurn(turn)} rows={turn.steps?.slice(saidSpans(turn.said).rest)} />}
                  <SettledAnswer source={turn.output} traceId={turn.traceId} heavy={ranHeavy(turn.steps)} />{turn.stepsGap ? null : <NoToolRan answer={turn.output} rows={turn.steps} traceId={turn.traceId} />}
                </AnswerOrFailedCall>
              : turn.state === "failed"
                ? <FailedTurn text={turn.output} kept={turn.kept} reason={turn.reason} refusal={turn.refusal}
                    backAt={rowKey === lastFailed ? modelBackAt : null}
                    onRetry={() => (onSend && turn.messageId ? onSend(turn.prompt, { replaces: turn.messageId }) : onRetry(turn.prompt))}
                    onSendWithout={onSend && turn.messageId ? (plugin) => onSend(turn.prompt, { replaces: turn.messageId, without: plugin }) : undefined} />
              : turn.state === "running" && !turn.output
                ? null
                : turn.output.startsWith("Paused:")
                  ? (turn.traceId && denied.has(turn.traceId) ? null : (
                    <p data-testid="paused-note" className="whitespace-pre-wrap m-0">
                      {plainWire(turn.output)}
                    </p>
                  ))
                  : <Streaming text={turn.output} live={turn.state === "running" && !turn.stop} />}
            {turn.updated && turn.state !== "failed" ? <UpdatedLine /> : null}
            {turn.state !== "running" && turn.state !== "reconnecting" ? <DidLine lines={turn.did} /> : null}
            {/* THE LIVE STATUS IS BELOW THE WORDS, as a terminal's spinner is: it goes when the run ends, and what goes from under the
                reader moves nothing they are reading. Above the answer, its going pulled the answer up by a line at the end of every run. */}
            {turn.state === "running" || turn.state === "reconnecting" ? (
              <div className="mt-2">
                {turn.stop === "heard" ? <p role="status" data-testid="stop-heard" className="m-0 text-meta text-fg-dimmer">Stopped</p>
                  : <WorkingLine turn={turn} first={turns.length === 1 && !messages.some((m) => m.role === "assistant")} />}
                {turn.toolUnder ? <LiveTail tail={turn.toolTail} /> : null}
                {turn.finishing ? <FinishingNote tool={turn.finishing} /> : null}
                {turn.compacting || turn.compactTrimmed
                  ? <CompactingNote since={turn.compactingSince} local={turn.compactingLocal} trimmed={!turn.compacting && turn.compactTrimmed} /> : null}
              </div>
            ) : null}
            {turn.stopped ? <StopNote facts={turn.stopped} /> : null}
            {turn.state === "done" && turn.capped ? <ContinueLine limit={turn.capped} onContinue={onSend && !busy && idx === timeline.length - 1 ? () => onSend(CONTINUE_TEXT) : undefined} /> : null}
            {turn.state !== "running" && turn.state !== "reconnecting" ? <MemorySaved traceId={turn.traceId} ok={turn.state === "done"} /> : null}
            {turn.state === "done" ? <MemoryAsks asked={turn.prompt} traceId={turn.traceId} /> : null}
            {/* A paused turn's card lives in the floating sheet (`ApprovalSheet.tsx`);
                the thread keeps only the quiet record of each decision. */}
            <DecisionRecords traceId={turn.traceId} />
            {turn.state !== "running" && turn.state !== "reconnecting" ? <ReportLine session={turn.session} traceId={turn.traceId} rows={turn.steps} /> : null}
            <PageInstructions rows={turn.steps} />
            <OffNote rows={turn.steps} />
            <SystemNotices rows={turn.steps} onTryAgain={tryAgain} />
            <ForksBlock forks={forksOf(turn.answerId)} />
            {turn.traceId ? (
              <HelpersBlock traceId={turn.traceId} session={turn.session}
                count={spawnedBy({ frames: turn.subagents, steps: turn.steps })} />
            ) : null}
            {/* LIVE: the steps grow while the turn runs, from the same frames the reducer in
                `kernel/lib/tracesteps.ts` already builds `turn.steps` from; the model is the
                done frame's (`runs.model`) once it lands, and the last answering call's
                until then. `paused` counts as live too: more steps are coming once
                `resume()` carries this turn to its second leg, so collapsing the Timeline
                here would be the same "turn over" lie a red tone and a Retry button told. */}
            <Timeline steps={turn.steps} stepsGap={turn.stepsGap} model={turn.model}
              settled={turn.traceId ? stored?.get(turn.traceId) : undefined}
              traceId={turn.traceId} onInspect={inspect({ turn })}
              approvals={turn.approvals} defaultOpen={idx === traceFirst || undefined}
              live={turn.state === "running" || turn.state === "reconnecting" || turn.state === "paused"}
              onCopy={turn.state === "done" && turn.output ? copyOf(turn.output) : undefined}
              onAgain={turn.state === "done" && !turn.spec && turn.messageId
                ? againOf({ id: turn.messageId, content: turn.prompt }) : undefined}
              onFork={turn.state === "done" && !turn.spec ? forkOf(turn.answerId) : undefined}
              pager={turn.messageId ? pagerFor({ id: turn.messageId }) : undefined} />
          </Bubble>
          {/* WHAT THE OWNER SENT WHILE IT WORKED, and has not been read: ordinary bubbles, each with the one quiet line that is true of it (`Steer.tsx`). */}
          {unreadSteers(turn).map((steer) => (
            <SteerBubble key={steer.id} steer={steer} onWithdraw={onWithdraw} onResend={onRetry} />
          ))}
        </div>
      ) : null;
        /* THE ROW WRAPPER: the unit the scroll anchor tracks (`.turn-row` in
           `index.css`). A plain div — no margin, no padding — so the transcript's
           rhythm is exactly what it was. */
        return (
          <div key={rowKey} ref={registerRow(rowKey)} className="turn-row">
            {row}
            {cleanAfter !== null && message?.seq === cleanAfter ? (
              <p role="separator" data-testid="started-clean"
                className="m-0 my-4 flex items-center gap-3 text-meta text-fg-dimmer before:h-px before:flex-1 before:bg-line after:h-px after:flex-1 after:bg-line">
                <span>Started clean · the model no longer sees what is above. Memory is untouched.</span>
              </p>
            ) : null}
          </div>
        );
      })}
      {note ? (
        <p className="font-mono text-micro text-fg-dimmer mt-1 mb-1 px-1" role="status">
          {note}
        </p>
      ) : null}
      <ThreadEnd state={pinned ? runState : null} />
      </div>
    </div>
    {/* THE TURN INSPECTOR: one panel at a time, opened from any turn's summary line.
        The panel is `fixed` and portals into `#chat-inspector-root`, so it floats above
        the thread rather than shifting it — closing returns focus to the summary. */}
    {said ? <Toast message={said} onGone={() => setSaid(null)} testId="answer-toast" /> : null}
    {inspected ? (
      <Suspense fallback={null}>
        <TurnInspector key={inspected.key}
          /* THE TURN AS IT IS NOW, not as it was when the panel opened: the panel keeps streaming beside the chat. */
          turn={inspected.turn ? turns.find((t) => t.key === inspected.turn?.key) ?? inspected.turn : undefined} message={inspected.message}
          question={inspected.question} onClose={() => setInspected(null)} />
      </Suspense>
    ) : null}
    </>
  );
}
