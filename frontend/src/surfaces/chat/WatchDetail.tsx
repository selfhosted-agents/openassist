/* ONE NODE OF THE WATCH TREE, OPENED: what the task was asked, what it thought, what it called
 * and how each call was decided, the model it ran on and why, and where it stands.
 *
 * THE STEPS ARE THE TRACE's, read the way the thread reads a turn's. The stored `trace/2`
 * (`GET /runs/{id}/trace`) is the truth; while the task is still going, its own stream
 * (`GET /runs/{id}/stream`, which falls back to the room for a task the door never launched)
 * REPLAYS FROM ITS FIRST FRAME and then goes live, so the steps are rebuilt from that replay with
 * the thread's own reducer (`kernel/lib/tracesteps.reduce`) rather than appended to what was
 * fetched — the reconnect's rule in `runfollow.ts`, for the same reason. When the stream ends
 * the stored trace is asked again, and while the task is still going a stream that broke, or ended
 * without the task's ending, is followed again after a growing pause. The subscription is aborted on
 * unmount and whenever the task's status moves; one node is followed at a time, the one that is open.
 *
 * TEXT A TASK RECEIVED IS TEXT: the task, a thought and a tool's arguments are rendered as text
 * nodes, never markup. Thinking is plain text, folded, and open while the task runs — it is the
 * best answer to "is it doing anything?" then, and a wall of draft afterwards.
 */
import { useEffect, useRef, useState } from "react";

import { api, follow } from "../../kernel/lib/api";
import { num, usd } from "../../kernel/lib/format";
import { isHeldCall, isRefusal, wordsOf } from "../../kernel/lib/calls";
import { callsUnderWay, reduce } from "../../kernel/lib/tracesteps";
import { Button, Out, Pill, Stamp } from "../../kernel/ui/kit";
import type { DeltaFrame, SubagentNode, ToolStartedFrame, Trace, TraceStep } from "../../contract/wire";

import { ChildMark } from "./ChildMark";
import { isLive, isOpen, statusTone, statusWords } from "./subagentwords";

type ToolStep = Extract<TraceStep, { kind: "tool_call" }>;

/** How long a followed stream must stay up before a drop starts the pauses over: longer than the server's 15 s ping. */
const STEADY_MS = 30_000;

/** The trace of `traceId`, live while `status` says the task is going. `steps` is `null` while
 *  the first read is in flight and `undefined` when it failed; `gapped` when the replay said
 *  frames were lost, which the next stored read repairs. */
export function useWatchedSteps(traceId: string, status: string)
    : { steps: TraceStep[] | null | undefined; gapped: boolean; writing: string; going: ToolStartedFrame[] } {
  const [generation, setGeneration] = useState(0);
  // What was read last stays on screen while the next read is in flight: a refetch because
  // the status moved must not blank a trace the reader is part-way through.
  const [stored, setStored] = useState<TraceStep[] | null | undefined>(null);
  const [live, setLive] = useState<{ key: string; frames: [string, unknown][] } | null>(null);

  useEffect(() => {
    let alive = true;
    void api<Trace>(`/runs/${encodeURIComponent(traceId)}/trace`)
      .then((trace) => { if (alive) setStored(trace.steps); })
      .catch(() => { if (alive) setStored((was) => was ?? undefined); });
    return () => { alive = false; };
  }, [traceId, status, generation]);

  // How many times in a row the stream broke without having worked, and the clock of the next ask.
  const [attempt, setAttempt] = useState(0);
  const misses = useRef(0);
  const followed = useRef("");

  useEffect(() => {
    if (!isLive(status)) return undefined;
    const controller = new AbortController();
    const following = `${traceId}:${status}`;
    if (followed.current !== following) { followed.current = following; misses.current = 0; }   // a new task or status starts over
    let ended = false;
    let again: ReturnType<typeof setTimeout> | undefined;
    const opened = Date.now();
    setLive({ key: following, frames: [] });
    void follow(`/runs/${encodeURIComponent(traceId)}/stream`, (name, payload) => {
      if (controller.signal.aborted) return;
      if (name === "ping") return;                         // the heartbeat says nothing about the task
      if (name === "done" || name === "error") ended = true;
      setLive((was) => ({ key: following,
                          frames: [...(was?.key === following ? was.frames : []),
                                   [name, payload]] }));
    }, controller.signal)
      .catch(() => undefined)
      .finally(() => {
        if (controller.signal.aborted) return;
        // THE STREAM IS OVER: the stored trace is the truth again, and it is asked afresh.
        setLive(null);
        setGeneration((n) => n + 1);
        // A STREAM THAT BROKE, OR ENDED WITHOUT THE TASK'S ENDING, WHILE THE TASK IS STILL GOING is followed again
        // after a pause that grows: the steps froze at the stored trace otherwise, until the status next moved.
        if (!ended) {
          // A STREAM HAS WORKED when it stayed up, not when a frame came: the ring replays from its first frame
          // on every connection and a ping is the connection's own word, so counting either would follow a
          // stream that replays and ends again every second for as long as the status reads live.
          misses.current = Date.now() - opened >= STEADY_MS ? 1 : misses.current + 1;
          again = setTimeout(() => setAttempt((n) => n + 1), Math.min(1_000 * 2 ** (misses.current - 1), 30_000));
        }
      });
    return () => { controller.abort(); clearTimeout(again); };
  }, [traceId, status, attempt]);

  const frames = live && live.key === `${traceId}:${status}` ? live.frames : null;
  // THE WORDS THE TASK IS WRITING NOW: its answer lane's deltas, as the thread streams a turn's (`chatframes.ts`); the stored trace has them once it ends.
  const writing = (frames ?? []).map(([name, payload]) => {
    const d = payload as DeltaFrame;
    return name === "delta" && d.label === "answer" && d.channel !== "thinking" ? d.text ?? "" : "";
  }).join("");
  // THE CALLS IT IS RUNNING NOW: a span lands when its call ends, so a long command is drawn from its start until then.
  const going = frames ? callsUnderWay(frames) : [];
  if (frames && frames.some(([name]) => name === "span" || name === "routed")) {
    const first = stored?.[0];
    const prompt = first && first.kind === "prompt" ? first : null;
    return { steps: reduce(frames, prompt?.text ?? "", prompt?.ts ?? 0),
             gapped: frames.some(([name]) => name === "lost"), writing, going };
  }
  return { steps: stored, gapped: false, writing, going };
}

function Thinking({ texts, live }: { texts: string[]; live: boolean }) {
  const [open, setOpen] = useState(live);
  // THE READER'S OWN TOGGLE WINS once pressed; until then the fold follows the task — open
  // while it runs, closed once it stops — the same rule `Timeline.tsx` keeps for a turn.
  const toggled = useRef(false);
  const wasLive = useRef(live);
  useEffect(() => {
    if (!toggled.current && wasLive.current !== live) setOpen(live);
    wasLive.current = live;
  }, [live]);
  if (!texts.length) {
    return (
      <p className="m-0 mt-2 text-xs text-fg-dimmer">
        {live ? "no thinking yet" : "no thinking was recorded — the model kept it or had none"}
      </p>
    );
  }
  return (
    <div className="mt-2">
      <button type="button" aria-expanded={open} data-testid="watch-thinking-toggle"
        onClick={() => { toggled.current = true; setOpen(!open); }}
        className="inline-flex items-baseline gap-1 bg-transparent border-0 p-0 font-mono
                   text-meta text-fg-dim hover:text-fg cursor-pointer">
        <span aria-hidden="true" className="chevron-turn inline-block"
          data-open={open ? "true" : undefined}>▾</span>
        thinking · {texts.length} {texts.length === 1 ? "block" : "blocks"}
      </button>
      {open ? (
        <pre data-testid="watch-thinking"
          className="m-0 mt-1 max-w-[88ch] whitespace-pre-wrap break-words border-l-2
                     border-line pl-2 font-mono text-meta text-fg-dim">
          {texts.join("\n\n")}
        </pre>
      ) : null}
    </div>
  );
}

/** A call's verdict: WAITING while a card holds it, DENIED when the guard refused it, the shared word for what its outcome came to otherwise (a parked step reads as the
 *  morning card it becomes, a row with no outcome as not recorded). The pills are words, so the state survives greyscale. */
function Verdict({ step }: { step: ToolStep }) {
  if (isHeldCall(step)) return <Pill tone="signal">WAITING</Pill>;
  if (isRefusal(step)) return <Pill tone="stop">DENIED</Pill>;
  return (
    <span className="text-fg-dimmer">{wordsOf(step.outcome).verdict}</span>
  );
}

function Calls({ steps }: { steps: ToolStep[] }) {
  if (!steps.length) {
    return <p className="m-0 mt-2 text-xs text-fg-dimmer">no tool called yet</p>;
  }
  return (
    <ol className="m-0 mt-2 p-0 list-none font-mono text-meta" data-testid="watch-calls">
      {steps.map((step) => (
        <li key={step.seq} data-kind="tool_call"
          className="py-1 border-t border-line flex flex-wrap items-baseline gap-x-1.5">
          <span className="text-fg-dimmer">tool ·</span>
          <span className="text-fg">{step.tool || "a tool"}</span>
          {step.input_summary ? (
            <span className="min-w-0 break-all text-fg-dim">{step.input_summary}</span>
          ) : null}
          <Verdict step={step} />
        </li>
      ))}
    </ol>
  );
}

export function WatchDetail({ node, isRoot, name }: {
  node: SubagentNode; isRoot: boolean; name: string;
}) {
  const { steps, gapped } = useWatchedSteps(node.trace_id, node.status);
  const [stop, setStop] = useState<string | null>(null);
  const live = isLive(node.status);
  const rows = steps || [];
  const asked = rows.find((step) => step.kind === "prompt");
  const thoughts = rows.filter((step) => step.kind === "thinking")
    .map((step) => (step.kind === "thinking" ? step.text : ""));
  const calls = rows.filter((step): step is ToolStep => step.kind === "tool_call");

  return (
    <section aria-label={`what ${name} is doing`} data-testid="watch-detail"
      className="mt-3 pt-3 border-t border-line">
      <p className="m-0 flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="text-fg">{name}</span>
        <Pill tone={statusTone(node.status)}>{statusWords(node.status)}</Pill>
        {node.effort ? <span className="font-mono text-meta text-fg-dimmer">{node.effort}</span>
          : null}
      </p>
      {isRoot ? null : (
        <ChildMark testId="watch-scope" className="mt-1" scope={node.scope ?? null} box={node.box}
          outside={node.outside} ended={!isOpen(node.status)} />
      )}
      <p className="m-0 mt-1 font-mono text-meta tnum text-fg-dim" data-testid="watch-route">
        {node.model || "no model yet"}
        {node.why ? <span className="text-fg-dimmer"> · {node.why}</span> : null}
      </p>
      <p className="m-0 mt-0.5 flex flex-wrap gap-x-2 font-mono text-meta tnum text-fg-dimmer">
        <span>{num(node.tokens_in)} in / {num(node.tokens_out)} out</span>
        {node.cost ? <span>{usd(node.cost)}</span> : null}
        <span>started <Stamp ms={node.started} /></span>
        {node.ended ? <span>ended <Stamp ms={node.ended} /></span> : null}
      </p>
      {node.pending_card ? (
        <p className="m-0 mt-2 flex flex-wrap items-baseline gap-x-2 text-ui"
          data-testid="watch-card">
          <Pill tone="signal">WAITING</Pill>
          <span className="min-w-0 break-words text-fg">{node.pending_card.preview}</span>
          <span className="text-xs text-fg-dimmer">
            its card is in the conversation and on <Out to="/activity">Activity →</Out>
          </span>
        </p>
      ) : null}

      <p className="m-0 mt-3 font-mono text-meta text-fg-dimmer">asked</p>
      {steps === null ? (
        <p className="m-0 text-xs text-fg-dimmer">loading the trace…</p>
      ) : steps === undefined ? (
        <p className="m-0 text-xs text-fg-dimmer">
          the trace could not be read — close and reopen to try again
        </p>
      ) : (
        <p className="m-0 whitespace-pre-wrap break-words text-ui text-fg-dim"
          data-testid="watch-task">
          {asked && asked.kind === "prompt" ? asked.text : "—"}
        </p>
      )}
      <Thinking texts={thoughts} live={live} />
      <Calls steps={calls} />
      {gapped ? (
        <p className="m-0 mt-1 text-xs text-fg-dimmer">
          some steps were missed while connecting; they are read back when it ends
        </p>
      ) : null}

      <p className="m-0 mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
        <Out to={`/chat/run/${encodeURIComponent(node.trace_id)}`}>see the work →</Out>
        {!isRoot && isOpen(node.status) ? (
          <Button disabled={stop === "asking"}
            title={stop === "asking" ? "asking it to stop" : undefined}
            onClick={() => {
              setStop("asking");
              void api(`/runs/${encodeURIComponent(node.trace_id)}/cancel`, { method: "POST" })
                .then(() => setStop("asked to stop — it ends at its next step"))
                .catch((error: unknown) => setStop(
                  `it did not stop — ${error instanceof Error ? error.message : String(error)}`));
            }}>
            stop this task
          </Button>
        ) : null}
        {stop && stop !== "asking" ? (
          <span role="status" className="text-xs text-fg-dimmer">{stop}</span>
        ) : null}
      </p>
    </section>
  );
}
