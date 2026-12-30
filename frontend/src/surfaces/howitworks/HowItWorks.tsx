/* `/security`, How it works: the four walls between the model and the owner's things, the architecture drawn from what is installed, which rooms run now (`GET /rooms` with each
 * plugin's hosts from `GET /plugins`), the calls the sentinel refused lately (`GET /audit?decision=deny`), a way to the Details of a real turn, and who works for you: the agents roster, which
 * was Advanced's Agents page and is a section here (`/agents` and `/advanced/agents` land on it; one agent keeps its page at `/advanced/agents/<name>`). Every row is read live; a read that
 * failed is said on its own section and never drawn as an empty one. Nothing here changes anything.
 *
 * THE WALLS ARE SAID IN PLAIN WORDS and how each is built (the language it is written in, the container flags) is one fold behind them, for the person who wants it. */
import { Suspense, lazy, useEffect } from "react";
import { Link, useLocation } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { useResource } from "../../kernel/lib/useResource";
import { clock24 } from "../../kernel/ui/clock";
import { Button, Fold, Page } from "../../kernel/ui/kit";
import { Failed, Skeleton } from "../../kernel/ui/State";
import { PluginAvatar } from "../../kernel/ui/PluginAvatar";
import { Shown } from "../../kernel/ui/Shown";
import { Tag } from "../../kernel/ui/Tag";
import type { CallLine } from "../plugins/types";
import type { LanEntry } from "../../contract/wire";
import { lanNote, reachOf } from "../../kernel/lib/reach";
import { upWord, useRooms } from "../../kernel/lib/rooms";
import { Diagram, type DiagramRoom } from "./Diagram";

const Roster = lazy(() => import("../settings/roster/Roster"));

type Row = { name: string; title: string; state: string; hosts?: string[]; lan?: LanEntry[] };
type Session = { id: string };

const WALLS: [string, string][] = [
  ["The agent holds nothing", "No API keys, no tokens, no network route. It can only ask."],
  ["The sentinel decides", "A separate safety check looks at each call against your switches and rules. If it can’t decide, it refuses."],
  ["Each connector is sealed", "Its own box, reaching only the addresses it lists."],
  ["Keys stay in the vault", "The vault hands each connector only its own key. Models are called by the vault, not the agent."],
];
/** How each wall is built, for the person who wants the engineering: behind a fold, never in the first read. */
const BUILT: string[] = [
  "The sentinel is a separate program, written in Go, and it is fail-closed: a call it cannot decide is refused.",
  "Each connector's box runs as a non-root user with a read-only root filesystem and every Linux capability dropped (cap_drop ALL), and it can reach only its listed hosts.",
  "The vault service (hostd) keeps the keys and gives each box only its own, as a file. It makes the model calls; the agent never does.",
];
const LEGEND: [string, string][] = [
  ["bg-brand", "Every call: agent → sentinel → broker → room"], ["bg-here", "Stays inside your network, a connector's hosts there included"],
  ["bg-sent", "Leaves: web pages, cloud models, a connector's public hosts"], ["bg-stop", "Blocked"],
];
const H2 = "m-0 flex flex-wrap items-center gap-2 text-title font-semibold text-fg";

/** A tool's own name from its wire name, `mcp__<plugin>__<tool>`. */
const toolOf = (wire: string) => wire.replace(/^mcp__[^_]+(?:_[^_]+)*?__/, "");

/** The drawing's main path, said in order where the drawing is too wide to read. */
const PATH = [["You", "browser, phone"], ["Agent", "no keys · no network"], ["Sentinel", "decides every call"], ["Broker", "starts rooms, relays"]] as const;

export default function HowItWorks() {
  /* `/agents` lands on `#agents`: the roster is the last section, so the address says where to look. */
  const { hash } = useLocation();
  useEffect(() => { if (hash === "#agents") document.getElementById("agents")?.scrollIntoView?.(); }, [hash]);
  const plugins = useResource<Row[]>(() => api<Row[]>("/plugins"), []);
  const providers = useResource<{ providers?: { slug: string; name?: string; state: string }[] }>(() => api("/providers"), []);
  const rooms = useRooms();
  const blocks = useResource<{ lines?: CallLine[] }>(() => api("/audit?decision=deny&limit=6"), []);
  const latest = useResource<Session[]>(() => api<Session[]>("/sessions?spoken_in=true&overhead=false&limit=1"), []);
  const live = (plugins.data ?? []).filter((p) => p.state !== "installing" && p.state !== "needs_accept");
  /* WHAT EACH ROOM REACHES IS ITS PLUGIN'S ACCESS CARD'S LIST (`reachOf`): public hosts and the hosts of your own network alike, never "offline" for a plugin that reaches either. */
  const drawn: DiagramRoom[] = live.map((p) => ({ title: p.title, reach: reachOf(p), running: rooms.by?.has(p.name) ?? false }));
  const running = live.filter((p) => rooms.by?.has(p.name)).length;
  const models = (providers.data?.providers ?? []).filter((p) => p.state === "ready").map((p) => p.name?.replace(/\s*[—(].*$/, "") || p.slug);
  const turn = Array.isArray(latest.data) ? latest.data[0] : undefined;
  return (
    <Page title="How it works" subtitle="Four walls between the model and your stuff. Live state below.">
      <div className="flex flex-col gap-8">
        <div className="flex flex-col gap-2">
          {/* The drawing is kept at a size its words can be read at; under the nav width it gives way to the same path stacked, one step under the other. */}
          <div className="card overflow-x-auto p-4 max-nav:hidden" role="region" aria-label="Architecture drawing" tabIndex={0}>
            <div className="min-w-[51rem]"><Diagram rooms={drawn} models={models} /></div>
          </div>
          <ol aria-label="How a call travels" className="card m-0 flex list-none flex-col gap-1 p-4 nav:hidden">
            {[...PATH, ["A room per connector", `only its listed hosts · ${drawn.length} installed`]].map(([title, says], i) => (
              <li key={title} className="flex flex-col">
                {i ? <span aria-hidden="true" className="pl-4 text-fg-dimmer">↓</span> : null}
                <span className="rounded-m border border-line px-3 py-2 text-body"><b className="text-fg">{title}</b> <span className="text-fg-dim">· {says}</span></span>
              </li>
            ))}
          </ol>
        </div>
        <ul aria-label="what the drawing says" className="m-0 flex list-none flex-wrap gap-x-4 gap-y-1.5 p-0 text-meta text-fg-dimmer">
          {LEGEND.map(([bar, words]) => <li key={words} className="inline-flex items-center gap-1.5"><i aria-hidden="true" className={`inline-block h-2 w-2.5 rounded-[0.125rem] ${bar}`} />{words}</li>)}
        </ul>
        <ol aria-label="the four walls" className="m-0 grid list-none grid-cols-1 gap-3 p-0 min-[40rem]:grid-cols-2 min-[64rem]:grid-cols-4">
          {WALLS.map(([title, says], i) => (
            <li key={title} className="card p-4 text-body text-fg-dim">
              <b className="mb-1 flex items-center gap-2 text-ui text-fg">
                <span aria-hidden="true" className="grid size-[1.375rem] shrink-0 place-items-center rounded-pill bg-brand-soft text-micro font-bold text-brand">{i + 1}</span>{title}
              </b>
              {says}
            </li>
          ))}
        </ol>
        <Fold label="How each wall is built" testId="walls-built" className="-mt-4">
          <ul aria-label="how each wall is built" className="m-0 mt-2 flex list-disc flex-col gap-1.5 pl-5 text-body text-fg-dim">
            {BUILT.map((line) => <li key={line}>{line}</li>)}
          </ul>
        </Fold>
        <section aria-labelledby="hw-rooms" className="flex flex-col gap-2.5">
          <h2 id="hw-rooms" className={H2}>Rooms right now {rooms.by ? <Tag>{`${running} running`}</Tag> : null}</h2>
          {plugins.error ? <Failed error={plugins.error} retry={plugins.reload} read="the connectors" /> : !plugins.data ? <Skeleton lines={3} shape="row" /> : (<>
            {rooms.error ? <p role="alert" className="m-0 text-meta text-stop">{`Could not ask which rooms run: ${rooms.error}`}</p> : null}
            {live.length ? (
              <div className="card overflow-x-auto">
                <table className="tbl">
                  <thead><tr><th>Room</th><th>State</th><th>Allowed hosts</th><th className="max-sm:hidden">Up</th></tr></thead>
                  <tbody>
                    {live.map((p) => {
                      const room = rooms.by?.get(p.name);
                      const hosts = reachOf(p);
                      return (
                        <tr key={p.name}>
                          <td><span className="flex items-center gap-2.5"><PluginAvatar name={p.title} /><b><Link to={`/plugins/${encodeURIComponent(p.name)}`} className="text-fg no-underline hover:underline"><Shown text={p.title} /></Link></b></span></td>
                          <td>{p.state !== "installed" ? "Stopped" : !rooms.by ? "—" : room ? "Running" : "Idle"}</td>
                          <td className="m">{hosts.length ? hosts.map((h) => (
                            <div key={`${h.lan ? "lan" : "pub"}:${h.host}`}><Shown text={h.host} />{h.lan ? <span className="font-sans text-fg-dimmer">{` · ${lanNote(h)}`}</span> : null}</div>
                          )) : <span className="font-sans text-fg-dimmer">none · offline</span>}</td>
                          <td className="num max-sm:hidden">{room ? upWord(room.up_s) : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : <p className="m-0 text-body text-fg-dim">No connector is installed, so no room exists. A room starts the first time a chat needs a connector.</p>}
          </>)}
        </section>
        <section aria-labelledby="hw-blocks" className="flex flex-col gap-2.5">
          <h2 id="hw-blocks" className={H2}>
            Recent blocks
            <Link to="/activity/audit" className="ml-auto text-body font-medium text-brand no-underline hover:underline">Full record</Link>
          </h2>
          {blocks.error ? <Failed error={blocks.error} retry={blocks.reload} read="the audit log" /> : !blocks.data ? <Skeleton lines={3} shape="row" /> : (blocks.data.lines ?? []).length ? (
            <ul aria-label="recent blocks" className="card m-0 list-none overflow-hidden p-0">
              {(blocks.data.lines ?? []).map((line, i) => (
                <li key={`${line.ts_ms}:${i}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line px-4 py-3 first:border-t-0">
                  <span className="w-[4.25rem] shrink-0 text-body text-fg-dimmer tnum">{line.ts_ms ? clock24(line.ts_ms) : "—"}</span>
                  <div className="min-w-0 flex-1">
                    <p className="m-0 text-ui text-fg [overflow-wrap:anywhere]"><span className="font-mono"><Shown text={toolOf(line.tool ?? "a call")} /></span></p>
                    <p className="m-0 text-body text-fg-dim"><Shown text={line.plain || line.rule || "refused by the sentinel"} /></p>
                  </div>
                  <Tag tone="stop">Blocked</Tag>
                </li>
              ))}
            </ul>
          ) : <p className="m-0 text-body text-fg-dim">Nothing has been blocked lately.</p>}
        </section>
        <section aria-labelledby="hw-turn" className="flex flex-col gap-2.5">
          <h2 id="hw-turn" className={H2}>What a turn looks like</h2>
          <div className="card flex flex-wrap items-center gap-4 p-4">
            <p className="m-0 min-w-[14rem] flex-1 text-ui text-fg-dim">Open <b>Details</b> under any answer for its waterfall: each model call, each tool call, which room ran it, and the rule that allowed it.</p>
            {turn ? <Button primary to={`/chat/${encodeURIComponent(turn.id)}/trace`}>See an example</Button> : null}
          </div>
        </section>
        <section id="agents" aria-labelledby="hw-agents" className="flex scroll-mt-4 flex-col gap-2.5">
          <h2 id="hw-agents" className={H2}>Who works for you</h2>
          <Suspense fallback={<Skeleton lines={3} shape="row" />}><Roster /></Suspense>
        </section>
      </div>
    </Page>
  );
}
