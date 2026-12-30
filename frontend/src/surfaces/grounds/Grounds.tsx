/* The Grounds: the living map of your assistant (`docs/specs/6-interface.md`). The plate is your machine, the wall and the gate are the
 * sentinel, the sealed rooms are behind it, and the figures are the work open right now. Every place and figure comes from a real read
 * (`read.ts`), so an idle system is a still scene. A page of Activity, reached from its head and ⌘K, with a list that says the same thing. */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { ago, clip } from "../../kernel/lib/format";
import { reachOf } from "../../kernel/lib/reach";
import { useSentinel, type Sentinel } from "../../kernel/lib/sentinel";
import { Icon } from "../../kernel/ui/Icon";
import { Page, Seg } from "../../kernel/ui/kit";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { Figures } from "./Figures";
import { planFor, type Lot, type Plan } from "./layout";
import { Panel, type Picked } from "./Panel";
import { useGrounds, type Figure, type Grounds as Read, type Plugin } from "./read";
import { Scene, type Word } from "./Scene";
import type { PlaceId } from "./where";

const sentinelWords = (s: Sentinel): string => (s.state === "on" ? "On" : s.state === "silent" ? "Not answering" : s.state === "unread" ? "Could not be read" : "Reading");

function words(plugins: readonly Plugin[], figures: readonly Figure[], waiting: number, sentinel: Sentinel): Record<string, Word> {
  const busy = new Set(figures.filter((figure) => !figure.ending).map((figure) => figure.spot.place as string));
  const count = (place: string) => figures.filter((figure) => figure.spot.place === place).length;
  const said = (name: string, place: string) => {
    const n = count(place);
    return n ? `${name}, ${n} working here` : name;
  };
  const out: Record<string, Word> = {};
  for (const [id, name] of [["chats", "Chats"], ["memory", "Memory"], ["tasks", "Tasks"], ["vault", "Vault"], ["box", "Box"]] as const) {
    out[id] = { lit: busy.has(id), label: said(name, id) };
  }
  for (const plugin of plugins) {
    const id = `room:${plugin.name}`;
    const title = plugin.title || plugin.name;
    out[id] = {
      lit: busy.has(id), label: said(`${title}, a sealed room`, id), letter: title.slice(0, 1).toUpperCase(), name: clip(title, 18),
      mast: reachOf(plugin).length > 0,
    };
  }
  out.gate = { lit: busy.has("gate"), label: `Sentinel, ${sentinelWords(sentinel).toLowerCase()}${waiting ? `, ${waiting} waiting for you` : ""}` };
  out.add = { lit: false, label: "Add a connector" };
  return out;
}

function headline(read: Read): string {
  const live = read.figures.filter((figure) => !figure.ending);
  const running = live.filter((figure) => figure.spot.tone === "run").length + read.extra;
  const parts = [running ? `${running} working` : "", read.waiting ? `${read.waiting} waiting for you` : ""].filter(Boolean);
  if (parts.length) return parts.join(" · ");
  return read.lastEnded ? `All quiet. Last work ended ${ago(read.lastEnded)}.` : "All quiet.";
}

/** The width of what it is on, in CSS pixels, so a unit of the plan is a pixel. */
function useWidth(): [(node: HTMLDivElement | null) => void, number] {
  const [width, setWidth] = useState(0);
  const seen = useRef<ResizeObserver | null>(null);
  const ref = useCallback((node: HTMLDivElement | null) => {
    seen.current?.disconnect();
    if (!node || typeof ResizeObserver !== "function") { if (node) setWidth(node.clientWidth || 1024); return; }
    seen.current = new ResizeObserver(([entry]) => { if (entry) setWidth(Math.round(entry.contentRect.width)); });
    seen.current.observe(node);
    setWidth(node.clientWidth || 1024);
  }, []);
  return [ref, width];
}

function List({ read, plan, onPick }: { read: Read; plan: Plan | null; onPick: (picked: Picked) => void }) {
  const live = read.figures.filter((figure) => !figure.ending);
  const row = "flex min-h-11 w-full items-center gap-3 border-0 border-t border-line bg-transparent px-3.5 py-2 text-left first:border-t-0 hover:bg-surface-2";
  const dot = (figure: Figure) => (figure.spot.tone === "wait" ? "bg-signal-solid" : figure.spot.tone === "stop" ? "bg-stop" : "bg-brand");
  return (
    <div className="grid gap-5">
      <section aria-label="Working now">
        <h2 className="m-0 mb-2 text-eyebrow font-semibold uppercase text-fg-dimmer">Working now</h2>
        {live.length ? (
          <ul className="m-0 list-none overflow-hidden rounded-m bg-surface p-0 shadow-rest">
            {live.map((figure) => (
              <li key={figure.id}>
                <button type="button" className={row} onClick={() => onPick({ figure: figure.id })}>
                  <span aria-hidden="true" className={`size-2 shrink-0 rounded-pill ${dot(figure)}`} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-ui font-medium text-fg">{figure.title || "A run"}</span>
                    <span className="block truncate text-meta text-fg-dim">{figure.spot.doing}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : <p className="m-0 text-body text-fg-dim">Nothing is running.</p>}
      </section>
      <section aria-label="Places">
        <h2 className="m-0 mb-2 text-eyebrow font-semibold uppercase text-fg-dimmer">Places</h2>
        <ul className="m-0 list-none overflow-hidden rounded-m bg-surface p-0 shadow-rest">
          {[{ id: "gate" as const, name: "Sentinel" }, ...(plan?.lots ?? []).filter((lot) => lot.kind !== "add" && lot.kind !== "more").map((lot) => ({ id: lot.id as PlaceId, name: lot.name }))].map((place) => {
            const here = read.figures.filter((figure) => figure.spot.place === place.id).length;
            return (
              <li key={place.id}>
                <button type="button" className={row} onClick={() => onPick({ place: place.id })}>
                  <span className="min-w-0 flex-1 truncate text-ui font-medium text-fg">{place.name}</span>
                  {here ? <span className="text-meta text-fg-dim">{here} here</span> : null}
                  <Icon name="chevron-right" size={14} className="text-fg-dimmer" />
                </button>
              </li>
            );
          })}
        </ul>
      </section>
    </div>
  );
}

export default function Grounds() {
  const { data, error, retry } = useGrounds();
  const sentinel = useSentinel();
  const navigate = useNavigate();
  const [view, setView] = useState<"map" | "list">("map");
  const [picked, setPicked] = useState<Picked | null>(null);
  const [frame, width] = useWidth();
  const close = useCallback(() => setPicked(null), []);

  const rooms = useMemo(() => (data?.plugins ?? []).filter((plugin) => plugin.state === "installed").map((plugin) => ({ name: plugin.name, title: plugin.title || plugin.name })), [data?.plugins]);
  const plan = useMemo(() => (width > 0 ? planFor(width, rooms) : null), [width, rooms]);
  const figures = useMemo(() => data?.figures ?? [], [data?.figures]);
  const named = useMemo(() => words(data?.plugins ?? [], figures, data?.waiting ?? 0, sentinel), [data?.plugins, data?.waiting, figures, sentinel]);
  const onTap = useCallback((place: PlaceId) => setPicked({ place }), []);
  const onFigure = useCallback((figure: Figure) => setPicked({ figure: figure.id }), []);
  const onAdd = useCallback((lot: Lot) => navigate(lot.kind === "add" ? "/plugins/marketplace" : "/plugins"), [navigate]);

  /* What a screen reader hears when the map changes: only what needs the owner, once. */
  const heard = data?.figures.find((figure) => figure.spot.tone === "wait" && !figure.ending);
  const [say, setSay] = useState("");
  /* The run's name is the owner's own words and may end in a full stop of its own, which would open the next sentence with one. */
  useEffect(() => { if (heard) setSay(`${(heard.title || "").replace(/[\s.!?:;,]+$/, "") || "A run"} is waiting for you at the gate.`); }, [heard?.id, heard]);

  const selected = picked ? ("figure" in picked ? picked.figure : picked.place) : null;
  return (
    <Page title="Map" subtitle={data ? headline(data) : undefined}
      actions={<Seg label="Show as" value={view} onChange={setView} small options={[{ key: "map", label: "Map" }, { key: "list", label: "List", hint: "The same thing, as a list" }]} />}>
      <span role="status" className="sr-only">{say}</span>
      {error ? (
        data ? <p role="alert" className="m-0 mb-2 text-meta text-stop">The map could not be refreshed: {error}</p> : <Failed error={error} retry={retry} />
      ) : null}
      <div ref={frame} className="relative min-w-0">
        {!data ? (error ? null : <Skeleton shape="card" lines={3} />) : view === "list" ? (
          <List read={data} plan={plan} onPick={setPicked} />
        ) : plan ? (
          <svg role="group" aria-label="Map of your assistant" viewBox={`0 0 ${plan.width} ${plan.height}`} width={plan.width} height={plan.height} className="block max-w-full select-none">
            <Scene plan={plan} words={named} sentinelOn={sentinel.state === "on"} selected={selected} onTap={onTap} onAdd={onAdd} />
            <Figures plan={plan} figures={figures} selected={selected} onTap={onFigure} />
          </svg>
        ) : null}
        {picked && data ? (
          <Panel picked={picked} figures={figures} plugins={data.plugins} waiting={data.waiting} sentinelWords={sentinelWords(sentinel)} onPick={setPicked} onClose={close} />
        ) : null}
      </div>
      {data && view === "map" ? (
        <p className="m-0 mt-3 text-meta text-fg-dimmer">
          Every place here is a real part of your assistant. A figure is work running now. <Link to="/activity" className="text-fg-dim hover:text-fg">All activity</Link>
        </p>
      ) : null}
    </Page>
  );
}
