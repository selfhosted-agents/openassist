/* "Tidy memory now": the overnight tidy-up, run now, on the Memory page's head and under a chat answer to "tidy my memory" (`surfaces/chat/MemoryAsks.tsx`),
 * one control in both places. It plans, then acts: the tap asks `POST /memory/curate {preview: true}`, which writes nothing and answers what the tidy-up
 * would keep, change, forget or hold for the owner, with a `plan` id. The owner confirms with Tidy up (`POST /memory/curate {plan}`, which makes exactly
 * that plan, or 409s once the preview is gone) or leaves it with Not now. After, it says how many changes landed (`GET /memory/changes/summary?since=`) and,
 * in a line each, what the run changed (its rows of `GET /memory/changes`), with one Undo for them (`POST /memory/changes/{run}/revert`) while one tap
 * still can, and History one tap away.
 *
 * EACH STEP IS A JOB: a local model takes minutes, past any request's patience, so both POSTs answer at once with a `job` that is read back
 * (`GET /memory/curate/jobs/{job}`) every `POLL_MS` until it is done, while the line says how long it has been reading. A confirm sent while a preview
 * still runs (another tab, a reload) is a 409 `busy` that keeps the plan, and it is sent again every `POLL_MS` until the preview is done. */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { MemoryChange, MemoryDecision } from "../../contract/wire";
import { api, ApiError } from "../lib/api";
import { errorText } from "./feedback";
import { dayWords } from "./claims/words";
import { Button } from "./kit";

/** Memory's History tab, where every change is listed with its own undo. */
const HISTORY = "/memory/changes";
/** The rows read for what the tidy-up changed, and the most of them told here; the most planned lines shown before "and N more". */
const ROWS_READ = 20;
const ROWS_TOLD = 3;
const PLAN_TOLD = 6;

/** A preview's decisions, by what they would do to memory: the rest (echoes, refusals) change nothing and are not told. */
const DOES: Record<string, keyof typeof TIDY.verb> = {
  promoted: "keep", "person-file": "keep", "area-file": "keep", "area-rewrite": "keep",
  consolidated: "change", struck: "forget", "pending-head": "hold",
};

type Planned = { verb: keyof typeof TIDY.verb; claim: string };
/** A step still running: its id, and how long it has run by the door's clock. A step whose answer has no `running: true` is done. */
type Job = { job?: string; running?: boolean; elapsed_ms?: number };
type Preview = Job & { preview?: boolean; plan?: string; day?: string; status?: string; what?: string; decisions?: MemoryDecision[] };
type Applied = Job & { ran?: boolean; trace_id?: string; at?: number; status?: string; what?: string };
type Done = { kind: "done"; ok: boolean; changes: number | null; why?: string; rows: MemoryChange[]; left?: number };
type State = { kind: "idle" } | { kind: "looking"; since: number } | { kind: "plan"; plan: string; lines: Planned[]; day: string; left: number } | { kind: "making"; since: number }
  | Done | { kind: "failed"; why: string };

/** How often a running step is read back, and how many reads in a row may fail (a blip) before it is told as failed. */
export const POLL_MS = 2_000;
const MISSES = 3;

/** "12s", "1m 10s": how long a step has run. */
export function took(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

export const TIDY = {
  button: "Tidy memory now", busy: "Tidying…",
  title: "Shows what the overnight tidy-up would do now with today's notes: merge repeats, retire what is out of date, file what is new. Nothing changes until you say so.",
  looking: (ms: number) => `Reading your notes… ${took(ms)}. This can take a few minutes.`,
  making: (ms: number) => `Tidying memory… ${took(ms)}`,
  verb: { keep: "Keep", change: "Merge", forget: "Forget", hold: "Hold for you" },
  plan: (lines: Planned[]) => {
    const n = (verb: Planned["verb"]) => lines.filter((l) => l.verb === verb).length;
    const parts = [n("keep") && `keep ${n("keep")}`, n("change") && `merge ${n("change")}`, n("forget") && `forget ${n("forget")}`,
      n("hold") && `hold ${n("hold")} for you`].filter(Boolean) as string[];
    return `The tidy-up would ${parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts[0]}.`;
  },
  more: (n: number) => `and ${n} more`,
  confirm: "Tidy up", cancel: "Not now",
  /** Which notes it read, so "nothing" is never read as "nothing anywhere": the page names the day the server did. */
  nothing: (day: string) => {
    const said = dayWords(day);
    return `Nothing needs tidying in ${said === "Today" ? "today's" : said === "Yesterday" ? "yesterday's" : said ? `${said}'s` : "the"} notes.`;
  },
  /** New facts past the most one run files: the next one takes them. */
  left: (n: number) => (n ? ` ${n} more fact${n === 1 ? " is" : "s are"} left for the next tidy-up.` : ""),
  done: (n: number | null) => (n === null ? "Tidy-up finished." : n === 0 ? "Tidy-up finished. Nothing needed changing." : `Tidy-up finished. ${n} change${n === 1 ? "" : "s"}.`),
  ended: (why: string) => `The tidy-up did not finish${why ? `: ${why}` : "."}`,
  failed: (why: string) => `It did not start: ${why}`,
  see: "See what changed", undo: "Undo", undone: "Taken back.",
  stuck: "A later change touched the same notes, so this tidy-up cannot be taken back on its own.",
} as const;

/** What a preview would do, a line each, in the order it decided. */
export function planned(decisions: MemoryDecision[] | undefined): Planned[] {
  return (decisions ?? []).flatMap((d) => {
    const verb = DOES[d.decision];
    return verb && d.claim ? [{ verb, claim: d.claim }] : [];
  });
}

const firstLine = (text: string | undefined) => String(text || "").split("\n")[0];

export function TidyNow({ changed, left = false }: { changed: () => void; left?: boolean }) {
  const [state, setState] = useState<State>({ kind: "idle" });
  const [undo, setUndo] = useState<{ busy: boolean; said: string | null }>({ busy: false, said: null });
  const [now, setNow] = useState(() => Date.now());
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const set = (next: State) => { if (alive.current) setState(next); };
  const busy = state.kind === "looking" || state.kind === "making";
  useEffect(() => {
    if (!busy) return undefined;
    // A timer on purpose, as `Thinking.tsx`'s `Elapsed`: the clock of a step that is alive, not a refresh the SSE stream could drive.
    const tick = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(tick);
  }, [busy]);

  /* A STEP IS READ BACK UNTIL IT IS DONE; the clock starts where the door's does, so a second tap on a running step tells its whole time. */
  const finished = async <T extends Job>(first: T, kind: "looking" | "making"): Promise<T> => {
    let got = first;
    set({ kind, since: Date.now() - (got.elapsed_ms ?? 0) });
    for (let misses = 0; got.running === true && alive.current;) {
      // A timer on purpose: a tidy step lives in the door's memory (`core.jobs.tidyplan`), not the ledger the SSE stream watches.
      await new Promise((r) => window.setTimeout(r, POLL_MS));
      try {
        got = await api<T>(`/memory/curate/jobs/${encodeURIComponent(String(got.job))}`);
        misses = 0;
      } catch (e) {
        if (++misses >= MISSES || (e instanceof ApiError && e.status === 404)) throw e;
      }
    }
    return got;
  };

  const look = () => {
    setUndo({ busy: false, said: null });
    setNow(Date.now());
    setState({ kind: "looking", since: Date.now() });
    api<Preview>("/memory/curate", { method: "POST", body: { preview: true } })
      .then((started) => finished(started, "looking"))
      .then((got) => (got.status === "ok" && got.plan
        ? set({ kind: "plan", plan: got.plan, lines: planned(got.decisions), day: got.day ?? "", left: (got.decisions ?? []).filter((d) => d.decision === "dropped-beyond-cap").length })
        : set({ kind: "done", ok: false, changes: null, why: firstLine(got.what), rows: [] })))
      .catch((e: unknown) => set({ kind: "failed", why: errorText(e) }));
  };

  /* A CONFIRM WAITS OUT A RUNNING STEP: the door keeps the plan and answers `busy` until it can start it. */
  const confirm = async (plan: string): Promise<Applied> => {
    for (;;) {
      try {
        return await api<Applied>("/memory/curate", { method: "POST", body: { plan } });
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 409 && e.code === "busy") || !alive.current) throw e;
      }
      await new Promise((r) => window.setTimeout(r, POLL_MS));
    }
  };

  /* THE CONFIRM MAKES THE PLAN SHOWN, then reads back the run's own rows for the one Undo. */
  const make = (plan: string, left: number) => {
    setNow(Date.now());
    setState({ kind: "making", since: Date.now() });
    confirm(plan)
      .then((started) => finished(started, "making"))
      .then(async (got) => {
        const ok = String(got.status).startsWith("ok");
        const [count, rows] = await Promise.all([
          typeof got.at === "number" ? api<{ changes: number }>(`/memory/changes/summary?since=${got.at}`).then((s) => s.changes, () => null) : null,
          api<MemoryChange[]>(`/memory/changes?limit=${ROWS_READ}`).then((all) => (Array.isArray(all) ? all.filter((r) => r.run === got.trace_id && !r.reverted) : []), () => []),
        ]);
        set({ kind: "done", ok, changes: count, why: ok ? undefined : firstLine(got.what), rows, left });
        changed();
      })
      .catch((e: unknown) => set({ kind: "failed", why: errorText(e) }));
  };

  /* ONE UNDO FOR THE WHOLE TIDY-UP: each of its rows one tap reverts is taken back, newest first, as History would one at a time. */
  const takeBack = async (rows: MemoryChange[]) => {
    setUndo({ busy: true, said: null });
    try {
      for (const row of rows.filter((r) => r.revertible)) await api(`/memory/changes/${encodeURIComponent(row.run)}/revert`, { method: "POST" });
      setUndo({ busy: false, said: TIDY.undone });
      changed();
    } catch (e) {
      setUndo({ busy: false, said: e instanceof ApiError && e.status === 409 ? TIDY.stuck : errorText(e) });
    }
  };

  const told = state.kind === "done" ? state.rows.slice(0, ROWS_TOLD) : [];
  const undoable = state.kind === "done" && state.rows.some((r) => r.revertible) && undo.said !== TIDY.undone;
  const link = "cursor-pointer border-0 bg-transparent p-0 text-meta text-fg-dim underline disabled:cursor-default disabled:no-underline";
  return (
    <span className={`inline-flex flex-wrap items-center gap-x-3 gap-y-1 ${left ? "justify-start" : "justify-end"}`}>
      {/* Empty, it stands out of the row (it stays, since a status is announced only when it was there before its words): in the row its gap pushed the button in from a phone's edge. */}
      <span role="status" className="text-meta text-fg-dim empty:absolute">
        {state.kind === "looking" ? TIDY.looking(now - state.since) : state.kind === "making" ? TIDY.making(now - state.since)
          : state.kind === "plan" && !state.lines.length ? TIDY.nothing(state.day)
          : state.kind === "plan" ? <span data-testid="tidy-plan">
              {TIDY.plan(state.lines)}{TIDY.left(state.left)}
              <ul className="m-0 list-none p-0">
                {state.lines.slice(0, PLAN_TOLD).map((l, i) => <li key={i} data-testid="tidy-line">{`${TIDY.verb[l.verb]}: ${l.claim}`}</li>)}
                {state.lines.length > PLAN_TOLD ? <li>{TIDY.more(state.lines.length - PLAN_TOLD)}</li> : null}
              </ul>
              <span className="inline-flex gap-3">
                <button type="button" className={link} onClick={() => make(state.plan, state.left)}>{TIDY.confirm}</button>
                <button type="button" className={link} onClick={() => setState({ kind: "idle" })}>{TIDY.cancel}</button>
              </span>
            </span>
          : state.kind === "done" ? <>
              {state.ok ? TIDY.done(state.changes) + TIDY.left(state.left ?? 0) : TIDY.ended(state.why ?? "")}
              {told.map((row) => <span key={row.run} data-testid="tidy-what">{` ${row.what}.`}</span>)}
              {" "}{undoable ? <button type="button" disabled={undo.busy} onClick={() => void takeBack(state.rows)} className={link}>{TIDY.undo}</button> : null}
              {undoable ? " · " : null}<Link to={HISTORY}>{TIDY.see}</Link>
              {undo.said ? <span role={undo.said === TIDY.undone ? undefined : "alert"} className="ml-2">{undo.said}</span> : null}
            </>
          : null}
      </span>
      {state.kind === "failed" ? <span role="alert" className="text-meta text-stop">{TIDY.failed(state.why)}</span> : null}
      <Button line onClick={look} busy={busy} busyLabel={TIDY.busy} title={TIDY.title} disabled={state.kind === "plan" && state.lines.length > 0}>{TIDY.button}</Button>
    </span>
  );
}
