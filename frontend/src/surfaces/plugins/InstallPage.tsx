/* `/plugins/install/<job>`: where Add and Update land, and the page that asks before a plugin is installed or updated. The address carries everything, so a refresh draws
 * the same page: the job reports its step until the card is filed, and the card is read by its id. The key may also be the approval's own id (a number; a job is 32 hex
 * characters), for a link from a card that is not in a conversation.
 *
 * The page names what it is doing ("Adding Obsidian", "Updating Gatus") and draws its own way back, to the Marketplace for an add and to the plugin for an update
 * (`kernel/shell/BackLink.tsx` draws none here; a new space's card is the Spaces room's, which does). While the job works, the steps say where it is, a line says what it
 * fetches or builds and for how long, and Cancel stops it while that is safe: before its card step, when nothing has been written (`Installs.cancel`). One that failed
 * keeps its steps, marks the one that failed and says why, with Try again back to what was typed. */
import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import type { Approval } from "../../kernel/lib/approvaltypes";
import { api, ApiError } from "../../kernel/lib/api";
import { titleOf } from "../../kernel/lib/pluginName";
import { useResource } from "../../kernel/lib/useResource";
import { errorText, Said } from "../../kernel/ui/feedback";
import { Icon } from "../../kernel/ui/Icon";
import { Button, Fold } from "../../kernel/ui/kit";
import { Shown } from "../../kernel/ui/Shown";
import { Loaded } from "../../kernel/ui/State";
import { fetchingWords, JOB } from "./words";
import { MARKET, useAgain } from "./again";
import { InstallCard, withJobs } from "./InstallCard";
import { Stepper } from "./Stepper";
import type { InstallJob as Job, InstallProgress } from "./types";

const POLL_MS = 1000;
const MISSING = { title: "No install by that id.", hint: "This console forgets an install when it restarts. Add the connector again." };
const PLUGIN_PAGE = /^\/plugins\/([a-z0-9][a-z0-9-]{0,63})$/;

/** The space a card sets up (`docs/specs/spaces.md`), from the preview or, once decided, from the card the row records; null for any other card. */
function spaceOf(row: Approval): { title?: string } | null {
  try { return row.preview?.plugin?.space ?? JSON.parse(row.input_digest ?? "").plugin?.space ?? null; } catch { return null; }
}
const aSpace = (row: Approval): boolean => spaceOf(row) !== null;

const H1 = "m-0 text-greeting text-fg text-balance max-nav:text-[1.625rem] [overflow-wrap:anywhere]";

function SetUp({ title }: { title: string }) {
  return (
    <header>
      <h1 className={H1}>Set up <Shown text={title} /></h1>
      <p className="m-0 mt-1 text-body text-fg-dimmer">Nothing is created until you accept this card.</p>
    </header>
  );
}

/** Where the page goes back to: the plugin an update is of (from the job once it is read, else from where the owner came), else the Marketplace as it was left. */
function wayBack(again: string, job?: Job | null): { to: string; label: string } {
  if (job?.kind === "update" && job.name) return { to: `/plugins/${encodeURIComponent(job.name)}`, label: job.title ?? titleOf(job.name) };
  const page = PLUGIN_PAGE.exec(again);
  if (page && again !== MARKET) return { to: again, label: titleOf(page[1]!) };
  return { to: again, label: JOB.backToMarket };
}

function Crumb({ to, label }: { to: string; label: string }) {
  return (
    <Link to={to} aria-label={`back to ${label}`}
      className="-mb-2 inline-flex w-fit items-center gap-1 self-start text-body text-fg-dim no-underline hover:text-fg max-nav:min-h-11">
      <Icon name="chevron-left" size={14} /><Shown text={label} />
    </Link>
  );
}

/** What the page is doing, in its title: an update or an add, by the plugin's name once the job knows it, and that it could not, was stopped or is done once it ended. */
const doing = (job: Job): string => {
  const named = job.title ?? (job.name ? titleOf(job.name) : undefined);
  if (job.state === "cancelled") return job.kind === "update" ? JOB.stoppedUpdating(named ?? "the connector") : named ? JOB.stoppedAdding(named) : JOB.stoppedAddingSome;
  if (job.kind === "update" && job.says) return JOB.updateDone(named ?? "the connector");
  if (job.kind === "update") return job.error ? JOB.failedUpdate(named ?? "the connector") : JOB.updating(named ?? "the connector");
  if (job.error) return named ? JOB.failed(named) : JOB.failedSome;
  return named ? JOB.adding(named) : JOB.addingSome;
};

/** A count that moves once a second while the job works, from the console's own clock: `now_ms` is when it answered, so a browser whose clock is off counts right. */
function useWaited(job: Job, read: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    // A timer on purpose: a clock for a job that is alive, which no revision of the stream moves (as `ui/Thinking`'s `Elapsed`).
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  if (job.now_ms === undefined || job.step_ms === undefined) return 0;
  return Math.max(0, Math.round((job.now_ms - job.step_ms + (now - read)) / 1000));
}

/** Seconds since the pull or build last printed a line, counted from when this page saw the count move. */
function useQuiet(lines: number | undefined): number {
  const [changed, setChanged] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { setChanged(Date.now()); }, [lines]);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return Math.max(0, Math.floor((now - changed) / 1000));
}

/** THE LOG, as the engine streamed it: untrusted text from package scripts, drawn as text in a box that follows the tail and scrolls back. */
function LogBox({ tail, lines, testId }: { tail: string; lines?: number; testId: string }) {
  const box = useRef<HTMLPreElement | null>(null);
  const shown = lines ? tail.split("\n").slice(-lines).join("\n") : tail;
  useEffect(() => {
    const el = box.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [shown]);
  return (
    <pre ref={box} data-testid={testId} tabIndex={0}
      className="m-0 mt-1 max-h-[15rem] overflow-y-auto whitespace-pre-wrap rounded-in border border-line bg-surface-2 px-2.5 py-1.5 font-mono text-micro leading-[1.25rem] text-fg-dim [overflow-wrap:anywhere]">
      <Shown text={shown} lines />
    </pre>
  );
}

/** How far the pull or build is: a pull's bar by its bytes, a build's step; the log under a fold, closed until asked for. */
function Progress({ progress, npm }: { progress: InstallProgress; npm: boolean }) {
  const quiet = useQuiet(progress.lines);
  const last = progress.tail.split("\n").filter(Boolean).pop() ?? "";
  return (
    <div data-testid="install-progress" className="flex flex-col gap-1">
      {progress.percent !== null ? (
        <div role="progressbar" data-testid="install-bar" aria-valuenow={progress.percent} aria-valuemin={0} aria-valuemax={100} aria-label={JOB.pulled(progress.percent)}
          className="h-1.5 w-full max-w-[24rem] overflow-hidden rounded-pill bg-surface-3">
          <div className="h-full bg-brand transition-[width]" style={{ width: `${progress.percent}%` }} />
        </div>
      ) : null}
      {progress.step ? <p data-testid="install-step" className="m-0 text-meta text-fg-dim">
        {JOB.stepOf(progress.step[0], progress.step[1])}{last ? <> · <span className="font-mono"><Shown text={last} /></span></> : null}</p> : null}
      {quiet >= 20 ? <p data-testid="install-quiet" className="m-0 text-meta text-fg-dimmer">{progress.lines === 0 && npm ? JOB.quietNpm : JOB.quiet(quiet)}</p> : null}
      {progress.tail ? (
        <Fold label={JOB.showLog} testId="install-log-fold" className="text-meta">
          <LogBox tail={progress.tail} testId="install-log" />
        </Fold>
      ) : null}
    </div>
  );
}

/** The job at work: its steps, what it fetches and for how long, and Cancel while a cancel is safe. */
function Working({ job, read, reload }: { job: Job; read: number; reload: () => void }) {
  const waited = useWaited(job, read);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const [gone, setGone] = useState<Job | null>(null);
  const fetching = job.step === "pulling" && job.image ? fetchingWords(job.image) : null;
  const line = fetching?.line ?? JOB.stepLine[job.step];
  const cancel = () => {
    setBusy(true);
    setSaid(null);
    api<Job>(`/plugins/install/${encodeURIComponent(job.id ?? "")}/cancel`, { method: "POST" })
      .then((stopped) => { setGone({ ...stopped, id: job.id }); reload(); })
      .catch((e: unknown) => { setSaid(JOB.notCancelled(e instanceof ApiError ? e.message : errorText(e))); setBusy(false); reload(); });
  };
  if (gone) return <Stopped job={gone} />;
  return (
    <div className="flex flex-col gap-3">
      <Stepper step={job.step} update={job.kind === "update"} />
      <div role="status" className="flex flex-col gap-1">
        <p className="m-0 text-body text-fg">
          {line ? `${line} · ` : null}<span className="tabular-nums text-fg-dim">{JOB.waited(waited)}</span>
        </p>
        {fetching?.detail ? <p className="m-0 font-mono text-micro text-fg-dimmer [overflow-wrap:anywhere]"><Shown text={fetching.detail} /></p> : null}
        {waited >= 20 ? <p className="m-0 text-meta text-fg-dimmer">{JOB.slow}</p> : null}
      </div>
      {job.step === "pulling" && job.progress ? <Progress progress={job.progress} npm={job.image?.kind === "npm"} /> : null}
      {job.cancellable ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button busy={busy} busyLabel="Cancelling…" onClick={cancel} title={job.kind === "update" ? JOB.cancelUpdateWhy : JOB.cancelWhy}>{JOB.cancel}</Button>
          <span className="text-meta text-fg-dimmer">{job.kind === "update" ? JOB.cancelUpdateWhy : JOB.cancelWhy}</span>
        </div>
      ) : null}
      <Said text={said} bad plain />
    </div>
  );
}

/** A job the owner cancelled: nothing was installed or changed, and the way back. */
function Stopped({ job }: { job: Job }) {
  const again = useAgain();
  const back = wayBack(again, job);
  return (
    <div role="status" className="flex flex-col gap-3">
      <p className="m-0 max-w-[62ch] text-body text-fg">{job.kind === "update" ? JOB.cancelledUpdate(back.label) : JOB.cancelled}</p>
      <div><Button to={back.to}>{job.kind === "update" ? `Back to ${back.label}` : "Back to the Marketplace"}</Button></div>
    </div>
  );
}

/** An update that needed no card: the sentence of what it wrote (or that the plugin was at the pin already), and the way to the plugin. */
function Wrote({ job }: { job: Job }) {
  return (
    <div role="status" className="flex flex-col gap-3">
      <p className="m-0 max-w-[62ch] text-body text-fg"><Shown text={job.says ?? ""} /></p>
      <div className="flex flex-wrap gap-3">
        {job.kind === "update" && job.name ? <Button to={`/plugins/${encodeURIComponent(job.name)}`}>{`Open ${job.title ?? titleOf(job.name)}`}</Button> : null}
        <Button to="/plugins">{JOB.backToPlugins}</Button>
      </div>
    </div>
  );
}

/** A job that stopped on an error: its steps with the one that failed marked, the console's own sentence, and the ways on. */
function Failed({ job }: { job: Job }) {
  const again = useAgain();
  return (
    <div className="flex flex-col gap-3">
      <Stepper step={job.step} failed update={job.kind === "update"} />
      <p role="alert" className="m-0 max-w-[62ch] text-body text-stop"><Shown text={job.error ?? ""} /></p>
      {/* THE LAST LINES STAY on a failure: what the build printed before it stopped, under the console's sentence. */}
      {job.progress?.tail ? <div><p className="m-0 text-meta text-fg-dimmer">{JOB.lastLines}</p><LogBox tail={job.progress.tail} lines={12} testId="install-log-last" /></div> : null}
      <div className="flex flex-wrap gap-3">
        <Button to={again}>{JOB.tryAgain}</Button>
        <Button to="/plugins">{JOB.backToPlugins}</Button>
      </div>
    </div>
  );
}

/** `steps` draws the steps of the install above the card. A space ran none of the image's or the tools' steps, so it draws none. */
function CardRead({ id, job, steps }: { id: number; job?: Job; steps?: boolean }) {
  const alongside = withJobs(useSearchParams()[0].get("with"));
  const found = useResource<Approval>(() => api<Approval>(`/approvals/${id}`), [id]);
  return (
    <Loaded resource={found} read="this card" skeleton={4} skeletonShape="card"
      missing={{ title: "No card by that id.", hint: "It may have been cleared." }}>
      {(row) => {
        const plugin = row.preview?.plugin;
        const update = Boolean(plugin?.update) || row.rule === "PLUGIN:update";
        const pending = row.decided_at == null;
        return (
          <div className="flex flex-col gap-gap">
            {/* A SPACE'S CARD IS TITLED FOR THE SPACE: this page is also where a new space lands, and "Install" over a name the owner typed in Spaces read as the wrong room. */}
            {spaceOf(row) ? <SetUp title={spaceOf(row)?.title ?? plugin?.name ?? ""} />
              : pending && plugin?.name ? <h1 className={H1}>{update ? JOB.updating(titleOf(plugin.name)) : JOB.adding(titleOf(plugin.name))}</h1> : null}
            {/* ONE PROGRESS ROW on an install: the steps of the job (`Stepper`), which end at the card in front of you. The Marketplace's path (`MarketSteps`) is the catalog's, and a second row here said the same thing in other words. */}
            {steps && !aSpace(row) ? <Stepper step="card" update={update} /> : null}
            <InstallCard row={row} job={job} reload={found.reload} alongside={alongside} />
          </div>
        );
      }}
    </Loaded>
  );
}

function FollowJob({ job }: { job: string }) {
  const found = useResource<Job>(() => api<Job>(`/plugins/install/${encodeURIComponent(job)}`), [job]);
  const [read, setRead] = useState(() => Date.now());
  const running = found.data?.state === "installing";
  /* A timer and not the stream: an install's steps live in the console's memory and move no revision the stream carries. */
  useEffect(() => {
    setRead(Date.now());
    if (!running) return;
    const timer = setTimeout(found.reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [running, found.data, found.reload]);
  return (
    <Loaded resource={found} read="this install" skeleton={4} skeletonShape="card" missing={MISSING}>
      {(one) => {
        const it = { ...one, id: job };
        if (one.card_id !== undefined) return <CardRead id={one.card_id} job={it} steps />;
        return (
          <div className="flex flex-col gap-gap">
            <h1 className={H1}>{doing(one)}</h1>
            {one.says ? <Wrote job={it} /> : one.state === "cancelled" ? <Stopped job={it} /> : one.error ? <Failed job={it} />
              : <Working job={it} read={read} reload={found.reload} />}
          </div>
        );
      }}
    </Loaded>
  );
}

/* Keyed on the address: what the page holds belongs to the card this address reads, and the router keeps the route mounted when only `:key` changes. */
export default function InstallPage() {
  const { key = "" } = useParams();
  return <Install key={key} at={key} />;
}

function Install({ at }: { at: string }) {
  const again = useAgain();
  const space = useSearchParams()[0].has("space");
  const byCard = /^\d{1,9}$/.test(at);
  /* The job's own read names an update's plugin; until it is in, the way back is where the owner came from. Read again here only for the crumb's sake would be a second
     poll, so the crumb follows the address the owner came from, and an update's page carries its plugin's address in it (`Update.tsx`). */
  /* A card opened by its own id came from a card elsewhere (Today, a chat): its way back is the Plugins list, not a Marketplace it never left. */
  const back = byCard ? { to: "/plugins", label: "Connectors" } : wayBack(again);
  return (
    <div className="grow shrink-0">
      <div className="flex max-w-[45rem] flex-col gap-gap">
        {space ? null : <Crumb to={back.to} label={back.label} />}
        {byCard ? <CardRead id={Number(at)} /> : <FollowJob job={at} />}
      </div>
    </div>
  );
}
