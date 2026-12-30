/* The calm panel: what a figure is doing, or what a place holds, and the way on to the real thing. It floats beside the map rather than
 * over it, so the work stays in view; on a phone it rises from the tab bar. It reads only what it is about, when it opens. */
import { useEffect, useRef, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { IconName } from "../../contract/icons";
import { api } from "../../kernel/lib/api";
import { ago, since, when } from "../../kernel/lib/format";
import { useRevision } from "../../kernel/lib/stream";
import { useResource } from "../../kernel/lib/useResource";
import { lanNote, reachOf } from "../../kernel/lib/reach";
import { Icon } from "../../kernel/ui/Icon";
import type { Figure, Plugin } from "./read";
import type { PlaceId } from "./where";

export type Picked = { figure: string } | { place: PlaceId };

const KIND: Record<Figure["kind"], string> = { turn: "Chat turn", child: "Background task", job: "Scheduled task" };
const TONE_WORD = { run: "Working", wait: "Waiting for you", stop: "Stopped" } as const;
const TONE_CLASS = { run: "text-brand", wait: "text-signal", stop: "text-stop" } as const;

const count = (n: number, one: string, many = `${one}s`) => `${n === 0 ? "No" : n} ${n === 1 ? one : many}`;

function Way({ to, icon, children }: { to: string; icon: IconName; children: ReactNode }) {
  return (
    <Link to={to} className="flex min-h-11 items-center gap-2.5 rounded-in px-2.5 text-ui font-medium text-fg no-underline hover:bg-surface-2 active:bg-surface-2">
      <Icon name={icon} size={16} className="text-fg-dim" />
      <span className="min-w-0 flex-1 truncate">{children}</span>
      <Icon name="chevron-right" size={14} className="text-fg-dimmer" />
    </Link>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-1.5 text-meta">
      <dt className="shrink-0 text-fg-dimmer">{label}</dt>
      <dd className="m-0 min-w-0 truncate text-right text-fg-dim">{children}</dd>
    </div>
  );
}

function runPath(figure: Figure): string {
  if (figure.session) return `/chat/${encodeURIComponent(figure.session)}`;
  return figure.trace ? `/chat/run/${encodeURIComponent(figure.trace)}` : "/tasks";
}

function FigureBody({ figure }: { figure: Figure }) {
  return (
    <>
      <p className={`m-0 text-meta font-semibold ${TONE_CLASS[figure.spot.tone]}`}>{figure.ending === "done" ? "Finished" : TONE_WORD[figure.spot.tone]}</p>
      <h2 className="m-0 mt-1 line-clamp-3 text-title font-semibold text-fg">{figure.title || KIND[figure.kind]}</h2>
      <p className="m-0 mt-2 line-clamp-4 text-body text-fg-dim">{figure.spot.doing.replace(/^Waiting for you: /, "")}</p>
      <dl className="m-0 mt-3 border-t border-line pt-1.5">
        <Fact label="Kind">{KIND[figure.kind]}</Fact>
        {figure.started ? <Fact label="Running for">{since(Date.now() - figure.started)}</Fact> : null}
      </dl>
      <div className="mt-2 grid">
        {figure.card ? <Way to="/approvals" icon="approvals">Decide in Approvals</Way> : null}
        <Way to={runPath(figure)} icon="runs">{figure.kind === "job" && !figure.trace ? "Open Tasks" : "Open the run"}</Way>
      </div>
    </>
  );
}

type Held = { entries: { service: string; last_used_ms?: number | null }[] };
type Schedule = { jobs?: { name: string; enabled?: boolean; next_ms?: number | null }[] };

function VaultFacts() {
  const vault = useResource<Held>(() => api<Held>("/vault"), []);
  const entries = vault.data?.entries ?? [];
  const used = Math.max(0, ...entries.map((entry) => entry.last_used_ms ?? 0));
  if (vault.error) return <Fact label="Secrets">could not be read</Fact>;
  return (
    <>
      <Fact label="Secrets">{vault.data ? count(entries.length, "secret") : "reading"}</Fact>
      {used ? <Fact label="Last used">{ago(used)}</Fact> : null}
    </>
  );
}

function TaskFacts() {
  const schedule = useRevision("schedule");
  const read = useResource<Schedule>(() => api<Schedule>("/schedule"), [schedule]);
  const jobs = (read.data?.jobs ?? []).filter((job) => job.enabled !== false);
  const next = jobs.map((job) => job.next_ms ?? Infinity).reduce((a, b) => Math.min(a, b), Infinity);
  if (read.error) return <Fact label="Tasks">could not be read</Fact>;
  return (
    <>
      <Fact label="Switched on">{read.data ? count(jobs.length, "task") : "reading"}</Fact>
      {Number.isFinite(next) ? <Fact label="Next">{when(next)}</Fact> : null}
    </>
  );
}

type About = { name: string; line: string; facts?: ReactNode; ways: { to: string; icon: IconName; words: string }[] };

function about(place: PlaceId, plugins: readonly Plugin[], waiting: number, sentinelWords: string): About {
  switch (place) {
    case "chats": return { name: "Chats", line: "Where a conversation starts. A turn comes back here to answer.", ways: [{ to: "/chat", icon: "chat", words: "Open Chat" }] };
    case "memory": return { name: "Memory", line: "What it has written down, kept as files on this machine. Notes it uses go to the model you chose.", ways: [{ to: "/memory", icon: "memory", words: "Open Memory" }] };
    case "tasks": return { name: "Tasks", line: "What runs without you, on its own clock.", facts: <TaskFacts />, ways: [{ to: "/tasks", icon: "tasks", words: "Open Tasks" }] };
    case "vault": return { name: "Vault", line: "Secrets, kept apart. A connector gets what it may use and never sees the rest.", facts: <VaultFacts />, ways: [{ to: "/vault", icon: "vault", words: "Open the Vault" }] };
    case "box": return { name: "Box", line: "Where built-in tools run, sealed off from the rest of the machine.", ways: [{ to: "/activity", icon: "activity", words: "See its calls" }] };
    case "gate": {
      const calls = plugins.reduce((sum, plugin) => sum + (plugin.calls_today ?? 0), 0);
      return {
        name: "Sentinel", line: "Every call goes through this gate. It checks each one, and stops anything you have to decide.",
        facts: <><Fact label="State">{sentinelWords}</Fact><Fact label="Waiting for you">{waiting}</Fact><Fact label="Connector calls today">{calls}</Fact></>,
        ways: [
          ...(waiting ? [{ to: "/approvals", icon: "approvals" as const, words: "Open Approvals" }] : []),
          { to: "/activity/asked", icon: "activity", words: "What it asked you" },
          { to: "/activity/refused", icon: "ban", words: "What it refused" },
          { to: "/settings/security", icon: "security", words: "How it works" },
        ],
      };
    }
    default: {
      const name = place.slice("room:".length);
      const plugin = plugins.find((one) => one.name === name);
      /* What it reaches is its Access card's list (`reachOf`): a plugin that reaches only machines of your own network is not "no network". */
      const hosts = (plugin ? reachOf(plugin) : []).map((reach) => (reach.lan ? `${reach.host} (${lanNote(reach)})` : reach.host));
      return {
        name: plugin?.title || name,
        line: hosts.length ? "A sealed sandbox. It can reach only the hosts below." : "A sealed sandbox with no network.",
        facts: (
          <>
            <Fact label="Can reach">{hosts.length ? hosts.join(", ") : "Nothing outside"}</Fact>
            <Fact label="Calls today">{plugin?.calls_today ?? 0}</Fact>
            {plugin?.last_call_ms ? <Fact label="Last call">{ago(plugin.last_call_ms)}</Fact> : null}
          </>
        ),
        ways: [
          { to: `/plugins/${encodeURIComponent(name)}`, icon: "plugins", words: "Open the connector" },
          { to: `/activity/plugin/${encodeURIComponent(name)}`, icon: "activity", words: "See its calls" },
        ],
      };
    }
  }
}

function PlaceBody({ place, plugins, figures, waiting, sentinelWords, onFigure }: {
  place: PlaceId; plugins: readonly Plugin[]; figures: readonly Figure[]; waiting: number; sentinelWords: string; onFigure: (figure: Figure) => void;
}) {
  const info = about(place, plugins, waiting, sentinelWords);
  const here = figures.filter((figure) => figure.spot.place === place);
  return (
    <>
      <h2 className="m-0 text-title font-semibold text-fg">{info.name}</h2>
      <p className="m-0 mt-2 text-body text-fg-dim">{info.line}</p>
      {info.facts ? <dl className="m-0 mt-3 border-t border-line pt-1.5">{info.facts}</dl> : null}
      {here.length ? (
        <ul className="m-0 mt-3 grid list-none gap-0.5 border-t border-line p-0 pt-2">
          {here.map((figure) => (
            <li key={figure.id}>
              <button type="button" onClick={() => onFigure(figure)}
                className="flex min-h-11 w-full items-center gap-2.5 rounded-in border-0 bg-transparent px-2.5 text-left text-ui text-fg hover:bg-surface-2">
                <span aria-hidden="true" className={`size-2 shrink-0 rounded-pill ${figure.spot.tone === "wait" ? "bg-signal-solid" : figure.spot.tone === "stop" ? "bg-stop" : "bg-brand"}`} />
                <span className="min-w-0 flex-1 truncate">{figure.title || KIND[figure.kind]}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <div className="mt-2 grid">{info.ways.map((way) => <Way key={way.to} to={way.to} icon={way.icon}>{way.words}</Way>)}</div>
    </>
  );
}

export function Panel({ picked, figures, plugins, waiting, sentinelWords, onPick, onClose }: {
  picked: Picked; figures: readonly Figure[]; plugins: readonly Plugin[]; waiting: number; sentinelWords: string;
  onPick: (picked: Picked) => void; onClose: () => void;
}) {
  const shut = useRef<HTMLButtonElement>(null);
  const key = "figure" in picked ? picked.figure : picked.place;
  useEffect(() => { shut.current?.focus({ preventScroll: true }); }, [key]);
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const figure = "figure" in picked ? figures.find((one) => one.id === picked.figure) : undefined;
  return (
    <aside aria-label="Details" className="map-panel">
      <button ref={shut} type="button" onClick={onClose} aria-label="Close"
        className="float-right -mr-1.5 -mt-1.5 ml-2 grid size-11 place-items-center rounded-in border-0 bg-transparent text-fg-dim hover:bg-surface-2">
        <Icon name="close" size={16} />
      </button>
      {"figure" in picked ? (
        figure ? <FigureBody figure={figure} /> : <p className="m-0 text-body text-fg-dim">This run has finished.</p>
      ) : (
        <PlaceBody place={picked.place} plugins={plugins} figures={figures} waiting={waiting} sentinelWords={sentinelWords}
          onFigure={(one) => onPick({ figure: one.id })} />
      )}
    </aside>
  );
}
