/* The smaller furniture a turn bubble is built from — extracted from Thread.tsx when that
 * file crossed the line ceiling adding the shared decide-in-place approval card. Nothing
 * here changed shape in the move; it is the same components, the same comments explaining
 * why they are shaped the way they are, filed one hop away from the render that assembles
 * them.
 *
 * `Thread.tsx` keeps `Bubble` (the shell every one of these renders inside) and
 * `PausedForApproval` (the decide-in-place edit itself) beside the `Thread` function, so
 * that change stays readable in one place rather than split across two files on the same
 * diff.
 */
import { useEffect, useRef, useState, type Ref } from "react";

import { usd } from "../../kernel/lib/format";
import { wireWords } from "../../kernel/lib/words";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Chip } from "../../kernel/ui/kit";
import { Elapsed, ThinkingMark } from "../../kernel/ui/Thinking";

import { Thumbs } from "./Attach";
import { editsOf, tipOf, wordingOf } from "./branches";
import { useEndpoint } from "./Endpoint";
import { modeChip, useChatMode } from "./modes";
import { ranHere } from "./receiptFacts";

import type { Message, Turn } from "../../kernel/lib/turntypes";

/** The verbs a question offers, and the versions of it there are to walk between, as the prototype's `mebar` draws them under the
 *  bubble: the pager first (`1 / 2`, with Previous version and Next version), then the pencil. An answer's own verbs (Copy,
 *  Regenerate) are the answer bar's (`./AnswerBar.tsx`).
 *
 *  TWO DIFFERENT KINDS OF CONTROL, treated differently on purpose. The pencil exists on every question, so it appears when you are on the
 *  turn (hover or focus; always on a touch screen, which has neither). The pager exists ONLY where a conversation actually forked, which
 *  is rare and is news — so it stays visible, with the count beside it. A picker that said "1 / 1" on every turn would be the repetition
 *  problem again wearing a number.
 *
 *  THE BAR HAS ITS ROW, drawn under the bubble and not inside it, so its controls are never hidden behind the bubble's padding and
 *  `.turn:hover` reaches them (index.css).
 */
export function QuestionActions({ message, tree, onSwitch, onEdit, penRef }: {
  message: Message;
  tree?: Message[];
  onSwitch?: (headId: number) => void;
  onEdit?: (message: Message) => void;
  /** The pencil, for the page that gives it focus back when an edit is cancelled (`Thread`). */
  penRef?: Ref<HTMLButtonElement>;
}) {
  const spot = wordingOf(tree, message);
  const kin = spot ? editsOf(tree, message) : [];
  const step = (to: number) => {
    const target = kin[to - 1];
    if (target && onSwitch) onSwitch(tipOf(tree, target));
  };
  const button = "grid size-6 pointer-coarse:size-11 cursor-pointer place-items-center rounded-in border-0 bg-transparent text-fg-dimmer "
    + "hover:enabled:bg-surface-3 hover:enabled:text-fg disabled:cursor-default disabled:opacity-35";
  return (
    <div data-testid="question-bar" className="mebar mt-1 flex items-center justify-end gap-0.5 text-meta tnum text-fg-dimmer">
      {spot ? (
        <span role="group" aria-label="Message version" className="inline-flex items-center gap-0.5">
          <button type="button" className={button} aria-label="Previous version"
            disabled={spot.at <= 1} onClick={() => step(spot.at - 1)}>
            <Icon name="chevron-left" size={14} />
          </button>
          {spot.at} / {spot.of}
          <button type="button" className={button} aria-label="Next version"
            disabled={spot.at >= spot.of} onClick={() => step(spot.at + 1)}>
            <Icon name="chevron-right" size={14} />
          </button>
        </span>
      ) : null}
      <span className="row-actions inline-flex">
        {/* THE NAME SAYS THE VERB, not the noun. A control called "Edit" reads as a mode
            you enter; this one says what pressing it will do. */}
        <button ref={penRef} type="button" className={button} aria-label="change this question and try again" title="Edit this question"
          onClick={() => onEdit?.(message)}>
          <Icon name="pen" size={14} />
        </button>
      </span>
    </div>
  );
}


/** Editing a question in place. Saving is an ordinary send with `replaces` set — the
 *  SERVER forks, and this tab learns about the new branch the same way a second tab would.
 *  Nothing here mutates the transcript.
 */
/** One image an edit may keep: what draws it, and what the edit sends for it (the id the chat keeps it under, or its data URL). */
export type EditImage = { src: string; value: string | number };

export function EditQuestion({ message, onSave, onCancel, images = [], noImages = null }: {
  message: Message; onSave: (text: string, images: (string | number)[]) => void; onCancel: () => void;
  /** The question's images, each with a remove button: the edit sends those left, and none drops them. */
  images?: EditImage[];
  /** Said while an image is left, when the model a turn asks first takes none: the edit is not sent until one is removed or the model changes. */
  noImages?: string | null;
}) {
  const [text, setText] = useState(message.content);
  const [kept, setKept] = useState(images);
  const placed = useRef(false);
  const blocked = kept.length > 0 && noImages ? noImages : null;
  const save = () => { if (!blocked) onSave(text, kept.map((image) => image.value)); };
  return (
    <div className="flex flex-col gap-2">
      {/* It opens with focus and the caret after the last word: the pencil that opened it is not drawn while it is. */}
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} autoFocus
        onFocus={(e) => { if (!placed.current) { placed.current = true; e.target.setSelectionRange(e.target.value.length, e.target.value.length); } }}
        aria-label="your question, as you want to ask it"
        className="w-full bg-surface-2 border border-line rounded-sm p-2 text-sm
                   font-sans min-w-0"
        onKeyDown={(e) => {
          if (e.key === "Escape") onCancel();
          if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); save(); }
        }} />
      <Thumbs srcs={kept.map((image) => image.src)} onRemove={(index) => setKept((now) => now.filter((_, at) => at !== index))} />
      {blocked ? <p role="status" data-testid="edit-image-note" className="m-0 text-meta text-signal">{blocked}</p> : null}
      <div className="flex gap-2">
        <Button tone="neutral" onClick={save} disabled={Boolean(blocked)}>ask this instead</Button>
        <Button onClick={onCancel}>keep what I asked</Button>
      </div>
    </div>
  );
}

/** How long a turn may go silent before the line says so. Below this a normal turn would
 *  wear a number that changes every second and means nothing; above it, the silence IS the
 *  news and it is the only thing on screen that can still move. */
const QUIET_AFTER_MS = 10_000;

/** The same clock on a turn that has not done anything yet, where it is not "quiet" — it is
 *  the only honest thing there is to say.
 *
 *  **A tool-free turn emits nothing between routing and its answer.** Many chat turns
 *  call no tool at all, and every one of them writes exactly one `model_call` event —
 *  recorded when the call RETURNS, so the frame arrives with the answer rather than before
 *  it. For that whole wait a line that replayed the last routing decision and counted the
 *  routing lines as steps would say "understood as · 3 steps" and not change again until
 *  the answer landed, which reads as *the thinking not coming up*: nothing on screen
 *  could move.
 *
 *  Three seconds rather than ten, because the median turn is over in twelve: at the higher
 *  threshold the number would appear for the last two seconds of half of them, which is a
 *  clock that arrives after the wait it was meant to describe. */
const ELAPSED_AFTER_MS = 3_000;

/** Seconds as the working line says them: "48s", then "3m 12s". */
const spell = (seconds: number): string => (seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`);

/** How many seconds with no word before the line stops saying a model off this machine is reading the request (`WorkingLine`). */
const WAITING_AFTER_S = 6;

/** What it says then: nothing on this side knows whether that model is still reading or writing an answer it will send in one piece. */
export const WAITING_ON_MODEL = "Waiting for the model…";

/** How many seconds the first turn of a chat waits with no word before the line says a model on this computer can be slow to start (`WorkingLine`). */
const SLOW_FIRST_AFTER_S = 10;

/** What the line adds then: the first answer of a model on this computer can take far longer than its test did. Shown only for a model known to be on this
 *  machine, and only on a chat's first turn. */
export const SLOW_FIRST = "a model on this computer can take half a minute or more to start its first answer";

/** WHEN THE TURN'S CLOCK STARTS: the send, for a turn this tab sent. The run's own row starts after routing and the context stage (2 to 6 s of "routing" under load), so a clock moved
 *  to it when the `routed` frame landed went back to 0; the row's start is read only where it is the earlier, a run this tab took up after a reload. */
export function startedAt(turn: Pick<Turn, "startedMs" | "serverStartedMs">): number {
  return turn.serverStartedMs ? Math.min(turn.startedMs, turn.serverStartedMs) : turn.startedMs;
}

/** Seconds since the turn last did anything visible, or null while it is moving normally.
 *
 *  A SELF-RESCHEDULING `setTimeout`, which is the shape the reconnect backoff already uses
 *  and the shape the contract test permits: it cannot pile up, and it stops when the turn
 *  does.
 *  The banned thing is polling the server on a timer — "subscribe to a revision instead" —
 *  and this polls nothing. It reads a number this tab already knows.
 */
function useQuietFor(turn: Turn, running: boolean, after = QUIET_AFTER_MS): number | null {
  const movedAt = useRef(Date.now());
  const [quietMs, setQuietMs] = useState(0);
  /* Anything the owner can SEE counts as motion; the code has to satisfy that rule, not just state it.
     Step count and output length are two things that change on screen; reasoning is
     a third, streamed a token at a time into an OPEN fold two lines above this one. Counting
     only the first two would show "quiet 22s" over words visibly arriving. Only watching a driven
     run shows it, so the rule is kept here as a rule.

     The blocks themselves rather than a count of them: a chunk extends the last block in
     place, so `thinking.length` does not move while the thought grows. Coerced by the
     template, which is `join(",")` and is a dependency string, not a rendered one. */
  const moved = `${turn.trace.length}:${turn.output.length}:${turn.thinking}:${turn.waitingFor}:${turn.toolUnder}`;

  useEffect(() => {
    movedAt.current = Date.now();
    setQuietMs(0);
  }, [moved]);

  useEffect(() => {
    if (!running) return;
    let live = true;
    let timer = 0;
    const tick = () => {
      if (!live) return;
      setQuietMs(Date.now() - movedAt.current);
      timer = window.setTimeout(tick, 1000);
    };
    timer = window.setTimeout(tick, 1000);
    return () => { live = false; window.clearTimeout(timer); };
  }, [running, moved]);

  return quietMs >= after ? Math.round(quietMs / 1000) : null;
}

/** Past this share of the run's tool-call ceiling the line names the ceiling. */
export const NEAR_LIMIT = 0.75;

/** WHERE THE RUN IS, NOT A PLAN: "step 2", and the ceiling only once the run is near it ("step 62 · limit 80"). "2 of 80 steps" read as a plan of eighty steps, when 80 is
 *  only the most tool calls one run may make. */
export function stepWords(steps: number, limit?: number | null): string | null {
  if (!steps) return null;
  return limit && steps >= limit * NEAR_LIMIT ? `step ${steps} · limit ${limit}` : `step ${steps}`;
}

/** A running turn narrates itself from the frames that already arrive — the latest trace
 *  line is the status, the step count and the running spend are the proof of motion, so a
 *  turn never looks stuck while it works.
 *
 *  **AND how long it has been quiet.** A clock
 *  counting UP FROM THE START implies progress and lies during a stall. A clock
 *  counting since the last visible step cannot lie in that direction — while the turn moves
 *  it stays silent, and the moment it stops moving it is the only thing on the line that
 *  still changes, which is exactly the question being asked. */
/** The live line's verb for the tools a run uses to run helpers: what is happening, not the tool's name. */
const LIVE_VERBS: Record<string, string> = { spawn: "Starting helpers", join: "Collecting results" };
const liveWords = (name: string) => LIVE_VERBS[name] ?? wireWords(name);

export function WorkingLine({ turn, running = true, first = false }: {
  turn: Turn; running?: boolean;
  /** This is the chat's first turn: nothing has answered in it before. */
  first?: boolean;
}) {
  /* STEPS ARE TOOL CALLS, and the number is the SERVER's. `turn.stepCount` is the
     ordinal it assigned to the last tool call, counted against the same rows
     `max_tool_calls` is enforced against — so the numerator and the ceiling beside it
     measure the same thing, and a call that only loaded its tool (`isLoaded`) is one of
     them, because it spends one of the ceiling's calls. The local tally survives as the
     fallback for a run whose server never sent one, and it still excludes the routing
     lines: they are decisions made before anything was spent, and counting them said a
     turn had done three things when it had done none. */
  /* NOT THE MACHINERY'S OWN CALLS (`overhead`): the intent read, the recall and the critic are model calls, not steps, and counting one made an essay with no
     tool in it read as a step beside "looking through your notes". NOR THE ANSWERING MODEL'S OWN CALL: only a tool is a step, so a turn that has called none is
     still waiting on its model, in those words, and does not wear a step count beside the model's name. */
  const ran = turn.trace.filter((line) => !line.decided && !line.overhead && line.source === "tool");
  const steps = turn.stepCount || ran.length;
  /* A FIRST TOOL UNDER WAY is not a wait on the model: the line names it, as it names every later one. */
  const waiting = steps === 0 && !turn.toolUnder;
  /* THE MODE THIS TURN WAS SENT UNDER, on the state line as the page draws it: the turn's own,
     else the conversation's. */
  const inChat = useChatMode();
  const mode = turn.mode ?? inChat.mode;
  const clockFor = useQuietFor(turn, running, waiting ? ELAPSED_AFTER_MS : QUIET_AFTER_MS);

  /* NOTHING HAS RUN YET, so say what is being waited ON rather than replaying the last
     decision. The engine and the lane are already on the turn from the `routed` frame, and
     the pair is the whole answer to "is this thing doing anything": a named model, on a
     named lane. Before routing lands there is no name to give, and "routing" is then the
     literal truth.

     AND WHEN THE CONTROL PLANE IS THE THING TAKING THE TIME, say so instead of naming a
     model that has not been asked anything yet. `busyWith` is set by a non-answer `delta` —
     the intent compile, a compaction, the critic — so it appears within a token of that
     call starting rather than when it ends. Measured on the local lane: the first such
     frame reaches this component 0.23s after send, where the first frame of ANY kind used
     to arrive at 22.7s. It is the honest answer to `quiet 79s`: the turn was never quiet,
     nothing could say what it was doing. */
  /* A RATE-LIMIT WAIT OUTRANKS BOTH ARMS' STATUS: it is the one thing happening, and it is
     the answer to "why has nothing moved" that neither a model name nor the last step's
     label can give. */
  /* WHERE IT RAN is what its calls recorded (the receipt's rule), or the route's pin to this machine; nothing is said before a call has said it. */
  const here = turn.local === true ? true : ranHere((turn.steps ?? []) as Parameters<typeof ranHere>[0]);
  /* A MODEL ON THIS MACHINE, for what the line says of the wait: where it ran, else the provider the route asks first when the server's own record of that endpoint puts it here
     (`/providers`' `on_machine`; a router or gateway on this machine forwards, so it is not). A cloud model behind the owner's own endpoint was told it was "a model on this
     computer". */
  const asked = useEndpoint(here === undefined ? turn.asks : undefined);
  const onMachine = here === true || (here === undefined && asked?.on_machine === true);
  /* BEFORE THE FIRST WORD THE MODEL IS READING THE REQUEST, which on a model on this machine is most of the wait, and the line says so in the design's words
     ("Reading your request…", the prototype's thinking state); the model's name rides beside the lane. Once words or thoughts stream, it is writing. */
  const said = Boolean(turn.output) || Boolean(turn.thinking?.length);
  /* ROUTED once the ceilings are known (`caps`) or a model is named. The model is named for a pin and, for the owner's chain, by the first call that answers: until then the line says
     what is being done and where, never a guess at who (the route's first member is skipped when it cannot answer). */
  const routed = Boolean(turn.model || turn.caps);
  const lane = here === undefined ? null : here ? "on this machine" : "out to the cloud";
  /* PAST A FEW SECONDS WITH NO WORD, A MODEL OFF THIS MACHINE IS NOT STILL READING, or not that anyone here can tell: a cloud model reads a prompt in a moment, and a provider that sends
     its whole answer in one piece at the end (an endpoint that buffers while tools are offered) is writing unseen. The line
     says it is waiting for the model, which claims neither. A model on this machine is reading, and on the chat's first turn the line says it can be slow to start. */
  const unanswered = waiting && routed && !said && !turn.waitingFor && !turn.busyWith;
  const waitingOnModel = unanswered && !onMachine && (clockFor ?? 0) >= WAITING_AFTER_S;
  const slowFirst = first && unanswered && onMachine && (clockFor ?? 0) >= SLOW_FIRST_AFTER_S;
  const bits = waiting
    ? [
        turn.waitingFor || turn.busyWith
          || (!routed ? "Getting ready…" : said ? "Writing your answer…" : waitingOnModel ? WAITING_ON_MODEL : "Reading your request…"),
        [turn.model, lane].filter(Boolean).join(" · ") || null,
        slowFirst ? SLOW_FIRST : null,
      ].filter(Boolean)
    : [
        stepWords(steps, turn.caps?.toolCalls),
        // `ran` is non-empty in this arm by construction, but the compiler cannot see a
        // guard living in a sibling ternary, and `noUncheckedIndexedAccess` is right to
        // insist: the day someone reshapes this branch, the optional chain is the
        // difference between a missing word and a blank screen.
        /* A TOOL IS NAMED AS THE PLAN CARD NAMES IT ("read text file"), not by the wire name the model called it with: the one under way, else the last
           that ran. ONCE THE ANSWER IS BEING WRITTEN the line says so: naming the last tool under words arriving read as the run still in that tool */
        turn.waitingFor || (turn.writing ? "Writing your answer…" : turn.toolUnder ? liveWords(turn.toolUnder)
          : ran.length ? liveWords(ran[ran.length - 1]?.label ?? "") : null),
        turn.spent ? usd(turn.spent) : null,
        /* "quiet", only when something HAS moved and then stopped. On a turn that has done
           nothing the word would be wrong twice over: nothing went quiet, and the wait is
           the normal shape of a cloud call rather than a stall. */
        /* A TOOL UNDER WAY IS NOT QUIET (a four-minute check read "bash · quiet 180s" for three minutes): the clock counts from its start and
           says it is running, in minutes past the first. */
        clockFor ? (turn.toolUnder ? `running ${spell(clockFor)}` : `quiet ${clockFor}s`) : null,
        /* HOW MUCH THE CALL HAS PRINTED, beside its clock while its tail is drawn below (`LiveTail`). */
        turn.toolUnder && turn.toolTail ? `${turn.toolTail.lines.toLocaleString("en-US")} lines` : null,
      ].filter(Boolean);

  return (
    /* THE TURN'S HEADER, as the design draws it: a state chip, the facts in one row, and
       the way to end it on the right. It replaces a sentence beginning "working — ", which
       said the same things in prose and put the state, the clock and the control in one
       undifferentiated line. */
    <div data-testid="working-line"
      className="mb-2 flex items-center gap-2 flex-wrap text-meta text-fg-dim">
      {/* THE GLYPH MOVES AND THE TEXT DOES NOT. This was a pulsing caret inside the
          sentence, which put motion on the one line a reader is trying to read — and under
          reduced motion it stopped dead, leaving nothing at all to say the run was alive.
          The mark is a dedicated glyph outside the words (motion budget entry 8) and the
          chip beside them is static: a chip is text, and no text animates here. */}
      <span className="font-medium text-fg">Working</span>
      {running ? <ThinkingMark /> : null}
      {/* THE COUNT IS UNCONDITIONAL, and that is a change of mind worth recording. It used
          to appear only after a stall, on the sound argument that a clock counting up from
          the start implies progress and lies during one. But a count absent while things
          move is a count absent for exactly the readers who need it — reduced motion leaves
          them a still line and no other signal. The objection is answered by the word
          instead: `quiet 12s` still appears only when something moved and then stopped.

          ONE CLOCK FROM THE SEND (`startedAt`), never restarted when routing ends. */}
      {running ? (
        <span className="text-fg-dimmer">
          <Elapsed startedAt={startedAt(turn)} />
        </span>
      ) : null}
      {bits.map((bit, i) => (
        <span key={i} className="text-fg-dimmer">
          <span aria-hidden="true" className="mr-2">·</span>{bit}
        </span>
      ))}
      {/* the composer names the conversation's mode; this chip is only for a turn sent under another one */}
      {mode !== inChat.mode ? (
        <span className="ml-auto"><Chip title="the mode this turn runs under">{modeChip(mode)}</Chip></span>
      ) : null}
      {/* NO STOP HERE, AND THE DESIGN DRAWS ONE. Its Main board puts a Stop in this header
          and a second in the inspector's "if this stalls", on top of the one the composer
          already has in its send slot — three controls with one accessible name, on one
          screen, which is three things answering to "stop" out loud. A board showing every
          affordance in place is a drawing convention; a surface has to choose. The
          composer's is the one that stays: it is in the send slot, so while a turn runs the
          one button you have is the one that ends it, and it is on screen whether or not
          this turn has scrolled away. */}
    </div>
  );
}
