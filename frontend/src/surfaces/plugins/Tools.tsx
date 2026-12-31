/* A plugin's tools, each with its Allow / Ask / Off switch (`docs/specs/plugins.md`). A tap writes `PUT /plugins/{name}/tools/{tool}`; an Allow
 * on a tool that is not a read comes back as a warning with nothing written, and is written only by the second, confirmed tap. A group's head
 * has one more control, `Turn all off` (`PUT /plugins/{name}/tools {direction, posture}`), which can only narrow: its Undo puts each tool back
 * through the single-tool route, so an Allow that needs its second word comes back as Ask and the toast says so. Its Reset puts the tools that
 * are Off back on at Ask, never at the Allow a read starts at (what stood before the Off is stored nowhere), and the toast says so. The
 * page draws the position the latest read of the plugin holds: the answer to a write stands in only until that read arrives, and a read that
 * disagrees with it wins and says so, once: the next read has the last word and the note goes. */
import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { api } from "../../kernel/lib/api";
import { AllowWarning } from "../../kernel/ui/AllowWarning";
import { Button } from "../../kernel/ui/kit";
import { Toast } from "../../kernel/ui/Toast";
import { Said, notSaved } from "../../kernel/ui/feedback";
import { Seg } from "../../kernel/ui/Seg";
import { Shown } from "../../kernel/ui/Shown";
import type { PluginDetail, Posture, Tool } from "./types";
import { useStart } from "./SignIn";
import { reachOf } from "../../kernel/lib/reach";
import { providerOf, DIRECTION_WORDS, DOES_COUNT, DOES_ORDER, DOES_WORDS, riskOf, toolTitle, cap, DIRECTIONS, NOT_GRANTED, OFF_ONLY, OFF_TOOL, POSITIONS, POSITIONS_ASK_OR_OFF, POSITIONS_LEGEND, askOnlyLine, refusedBy, serverSays, stale } from "./words";

const META = "text-micro text-fg-dimmer";

type Written = { posture: Posture; warning?: { reason: string } };
type Grant = ReturnType<typeof useStart>;

function ToolRow({ plugin, tool, risk, reload, grant, checked }: { plugin: string; tool: Tool; risk: string; reload: () => void; grant: Grant; checked: boolean }) {
  const [busy, setBusy] = useState(false);
  const [warning, setWarning] = useState<string | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  /* The position a switch change left, and the one it came from: the toast offers the way back for as long as it stays. */
  const [undo, setUndo] = useState<{ from: Posture; to: Posture } | null>(null);
  /* What the server answered to the last write, standing in for the position only while the read it was made against is the latest: any
     later read is a new object, so it wins whatever it says. A disagreement is told with the first read that shows it (`told`) and with no
     read after it, since by then the position is another writer's and "Not saved" would blame this tap for it. */
  const [wrote, setWrote] = useState<{ of: Tool; to: Posture; told?: Tool } | null>(null);
  const posture = wrote && wrote.of === tool ? wrote.to : tool.posture;
  const telling = wrote !== null && wrote.of !== tool && (wrote.told === undefined || wrote.told === tool);
  const disagrees = telling && wrote.to !== tool.posture;
  useEffect(() => {
    if (wrote && wrote.of !== tool && wrote.told === undefined) setWrote({ ...wrote, told: tool });
  }, [wrote, tool]);
  const yours = posture !== tool.default_posture;

  const write = (to: Posture, confirm = false, undoable = true) => {
    const from = posture;
    setBusy(true);
    setSaid(null);
    setWarning(null);
    setWrote(null);
    setUndo(null);
    api<Written>(`/plugins/${encodeURIComponent(plugin)}/tools/${encodeURIComponent(tool.name)}`,
      { method: "PUT", body: confirm ? { posture: to, confirm: true } : { posture: to } })
      .then((done) => {
        if (done.warning) return setWarning(done.warning.reason);
        setWrote({ of: tool, to: done.posture });
        if (undoable && done.posture !== from) setUndo({ from, to: done.posture });
        reload();
      })
      .catch((e: unknown) => setSaid(notSaved(e)))
      .finally(() => setBusy(false));
  };

  /* Escape is Keep from wherever the hand is in the row: after an Allow from the keyboard the focus is still on the switch. */
  return (
    <li aria-label={tool.name} onKeyDown={(e) => { if (e.key === "Escape" && warning !== null) setWarning(null); }}
      className="border-t border-line px-4 py-3 first:border-0">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-[14rem]">
          {/* A plain title with the tool's own name small under it, as the install card draws it. */}
          <b className="text-ui font-semibold text-fg [overflow-wrap:anywhere]"><Shown text={toolTitle(tool.name)} /></b>
          {tool.description ? <p className="m-0 mt-0.5 text-body text-fg-dim"><Shown text={tool.description} /></p> : null}
          {/* THE ONE RISK THAT MATTERS, in the row and in words (`riskOf`): a command, a change, a send or outside text, never the same four phrases on every read. The name
              is under it in mono, as the prototype draws the row, with what the server says of the tool on its title. */}
          {risk ? <p data-testid="tool-risk" className="m-0 mt-0.5 text-meta text-fg">{risk}</p> : null}
          <div className={`mt-1 ${META}`}>
            <span data-testid="tool-name" title={serverSays(tool, checked)} className="font-mono [overflow-wrap:anywhere]"><Shown text={tool.name} /></span>
          </div>
        </div>
        {tool.off_only ? (
          <span data-testid="off-only" className="shrink-0 rounded-pill bg-surface-2 px-2.5 py-1 text-meta text-fg-dim">{OFF_ONLY}</span>
        ) : tool.not_granted ? (
          <span data-testid="not-granted" className="shrink-0 rounded-pill bg-surface-2 px-2.5 py-1 text-meta text-fg-dim">{NOT_GRANTED.pill}</span>
        ) : (
          <div className="flex shrink-0 items-center gap-2">
            <Seg radio small busy={busy} label={`${tool.name}: what happens when it is called`} value={posture}
              options={(tool.ask_only ? POSITIONS_ASK_OR_OFF : POSITIONS).map(({ key, label, hint }) => ({ key, label, hint }))}
              onChange={(to) => { if (to !== posture) write(to); }} />
            <span className={`w-[3.25rem] ${META}`}>{yours ? "yours" : "default"}</span>
            {yours ? (
              <Button size="xs" ghost label={`Reset ${tool.name}`} onClick={() => { if (!busy) write(tool.default_posture); }}>Reset</Button>
            ) : null}
          </div>
        )}
      </div>
      {tool.not_granted ? (
        <p className="m-0 mt-1 text-meta text-fg-dim">
          {tool.not_granted} {posture === "off" ? "" : NOT_GRANTED.kept(cap(posture))}
          {/* The consent for what this tool lacks, and no more (`grant`, the console's own body); the position stays the owner's. */}
          {tool.grant ? <Button size="xs" busy={grant.busy} label={`${NOT_GRANTED.grant}: ${tool.name}`} onClick={() => grant.start(tool.grant)}>{NOT_GRANTED.grant}</Button> : null}
        </p>
      ) : null}
      {tool.ask_only && !tool.off_only ? <p data-testid="asks-always" className="m-0 mt-1 text-meta text-fg-dim">{askOnlyLine(tool)}</p> : null}
      {posture === "off" && !tool.not_granted && !tool.off_only ? <p className="m-0 mt-1 text-meta text-fg-dim">{OFF_TOOL}</p> : null}
      {tool.refused_by ? (
        <p className="m-0 mt-1 text-meta text-stop">
          {refusedBy(tool.refused_by)} (<Link to="/settings" className="text-stop underline">Settings</Link>)
        </p>
      ) : null}
      {/* One live region per row, there before the warning is: a region that arrives already holding its text is often not read out. */}
      <div role="status">
        {warning !== null ? (
          <AllowWarning tool={tool.name} posture={posture} reason={warning} onConfirm={() => write("allow", true)} onKeep={() => setWarning(null)} />
        ) : null}
      </div>
      <Said text={said ?? (disagrees ? stale(tool.posture, wrote.to) : null)} bad />
      {/* Going back to a position the owner already held needs no second warning: they confirmed it then. */}
      {undo ? (
        <Toast message={`${tool.name} set to ${cap(undo.to)}.`} onGone={() => setUndo(null)} testId="tool-undo-toast"
          action={{ label: "Undo", run: () => write(undo.from, undo.from === "allow", false) }} />
      ) : null}
    </li>
  );
}

/** A group's tools counted: "2 write tools" for a group by direction, "2 tools that change things" for one by what they do. */
const many = (n: number, group: string, byDoes: boolean) => (byDoes && DOES_COUNT[group] ? DOES_COUNT[group]!(n) : `${n} ${group} tool${n === 1 ? "" : "s"}`);

/** One group of the plugin's tools, as the prototype draws it: its name and count over a list, with the group's one switch beside the head. */
function Group({ direction, tools, busy, turn, children }: {
  direction: string; tools: Tool[]; busy: boolean; turn: (to: "off" | "default") => void; children: ReactNode;
}) {
  const allOff = tools.every((t) => t.posture === "off");
  return (
    <div>
      <div className="mb-2 flex items-center justify-between gap-3 pl-1">
        <h3 className="m-0 text-body font-semibold text-fg-dim">{`${DOES_WORDS[direction] ?? DIRECTION_WORDS[direction] ?? direction} · ${tools.length}`}</h3>
        {allOff
          ? <Button size="xs" ghost busy={busy} label={`Reset ${direction} tools`} onClick={() => turn("default")}>Reset</Button>
          : <Button size="xs" ghost busy={busy} label={`Turn all off: ${direction} tools`} onClick={() => turn("off")}>Turn all off</Button>}
      </div>
      <div className="card overflow-hidden">{children}</div>
    </div>
  );
}

/** The group a tool is drawn in: what it does (`does`: reads, changes things, sends, runs commands) when the console says it, else its sealed direction. */
const groupOf = (tool: Tool) => tool.does ?? tool.direction;

/** Tools by group, in the order a person weighs them; a group the page does not know comes last. */
function byGroup(tools: Tool[]): [string, Tool[]][] {
  const known = tools.some((t) => t.does) ? DOES_ORDER : DIRECTIONS;
  const seen = [...new Set(tools.map(groupOf))];
  const order = [...known.filter((d) => seen.includes(d)), ...seen.filter((d) => !known.includes(d)).sort()];
  return order.map((d) => [d, tools.filter((t) => groupOf(t) === d)]);
}

/** Where a plugin's change, send or command lands, for the risk in each row: its first host and how many more, or its folders. */
function whereOf(plugin: PluginDetail): { on: string; files: boolean } {
  const reach = reachOf(plugin);
  const on = reach.length ? `on ${reach[0]!.host}${reach.length > 1 ? ` and ${reach.length - 1} more` : ""}` : "";
  return { on, files: Boolean(plugin.files?.length) };
}

type Moved = { direction: string; tools: Record<string, Posture> };
type Told = { message: string; undo?: () => void; long?: boolean };

export function ToolsSection({ plugin, reload }: { plugin: PluginDetail; reload: () => void }) {
  /* One group is written at a time, and one toast stands for the card: the way back from the latest group write. */
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<Told | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const base = `/plugins/${encodeURIComponent(plugin.name)}/tools`;
  /* A GROUP IS SWITCHED AS IT IS DRAWN: by what its tools do when the console groups them so (`{does}`), else by direction. */
  const byDoes = plugin.tools.some((t) => t.does);
  const group = (direction: string, posture: "off" | "default") =>
    api<Moved>(base, { method: "PUT", body: byDoes ? { does: direction, posture } : { direction, posture } });
  const where = whereOf(plugin);
  const grant = useStart(plugin.name, plugin.limited?.secret, providerOf(plugin.services?.[0]?.provider ?? ""), reload);

  /* Back to where each tool stood, one tool at a time on the route that warns. A tool that stood at Allow and is not a read, or whose Allow the
     server holds back, comes back at Ask: the group route could not have written an Allow, and neither does its Undo. */
  const putBack = async (direction: string, was: Record<string, Posture>, moved: string[]) => {
    let lower = 0;
    for (const name of moved) {
      const stood = was[name]!;
      const one = (posture: Posture) => api<{ posture: Posture; warning?: unknown }>(`${base}/${encodeURIComponent(name)}`, { method: "PUT", body: { posture } });
      let done = await one(stood === "allow" && direction !== "read" ? "ask" : stood);
      if (done.warning) done = await one("ask");
      if (done.posture !== stood) lower += 1;
    }
    return lower;
  };

  const run = (work: () => Promise<Told | null>) => {
    if (busy) return;
    setBusy(true);
    setFailed(null);
    setToast(null);
    work().then(setToast).catch((e: unknown) => setFailed(notSaved(e))).finally(() => { setBusy(false); reload(); });
  };

  const turn = (direction: string, tools: Tool[], to: "off" | "default") => run(async () => {
    const was = Object.fromEntries(tools.map((t) => [t.name, t.posture]));
    const answer = (await group(direction, to)).tools;
    const moved = Object.keys(answer);
    if (moved.length === 0) return null;
    if (to === "default") {
      /* The server answers Ask for every tool it lifts. Each tool goes on to where it starts, one at a time on the route that warns: a read goes to Allow, and a
         tool whose Allow would need the owner's second word stays at Ask, which the toast says. */
      let apart = 0;
      for (const [name, lifted] of Object.entries(answer)) {
        const starts = tools.find((t) => t.name === name)?.default_posture ?? lifted;
        if (starts === lifted) continue;
        const done = await api<{ posture: Posture; warning?: unknown }>(`${base}/${encodeURIComponent(name)}`, { method: "PUT", body: { posture: starts } });
        if (done.warning || done.posture !== starts) apart += 1;
      }
      const undo = () => run(async () => { await group(direction, "off"); return { message: "Turned off again." }; });
      return apart === 0 ? { message: `${cap(many(moved.length, direction, byDoes))} back where they start.`, undo }
        : { message: `${cap(many(moved.length, direction, byDoes))} back on. ${apart} stay at Ask: an Allow takes its own tap.`, undo, long: true };
    }
    return { message: `${cap(many(moved.length, direction, byDoes))} turned off.`,
      undo: () => run(async () => {
        const lower = await putBack(direction, was, moved);
        return lower === 0 ? { message: "Put back." }
          : { message: `Put back. ${lower} stand at Ask, not Allow: an Allow takes its own tap.`, long: true };
      }) };
  });

  return (
    <section>
      {/* The heading carries the legend, as the prototype draws it. */}
      <h2 className="m-0 mb-3 flex flex-wrap items-baseline gap-x-2 text-title font-semibold">
        Tools{" "}
        <span className="ml-auto text-body font-normal text-fg-dimmer">{POSITIONS_LEGEND}</span>
      </h2>
      {plugin.tools.length ? (
        <div className="flex flex-col gap-5">
          {byGroup(plugin.tools).map(([direction, tools]) => (
            <Group key={direction} direction={direction} tools={tools} busy={busy} turn={(to) => turn(direction, tools, to)}>
              <ul aria-label={`${direction} tools`} className="m-0 list-none p-0">
                {tools.map((tool) => <ToolRow key={tool.name} plugin={plugin.name} tool={tool} risk={riskOf(tool, where)} reload={reload} grant={grant} checked={plugin.publisher === "checked"} />)}
              </ul>
            </Group>
          ))}
          <Said text={failed} bad />
          <Said text={grant.said} plain />
          {toast ? (
            <Toast message={toast.message} onGone={() => setToast(null)} testId="tools-group-toast" lasts={toast.long ? 8000 : undefined}
              action={toast.undo ? { label: "Undo", run: toast.undo } : undefined} />
          ) : null}
        </div>
      ) : (
        <p className="m-0 text-meta text-fg-dim">
          {plugin.state === "off" ? "Nothing to switch while it is off." : "This connector lists no tools."}
        </p>
      )}
    </section>
  );
}
