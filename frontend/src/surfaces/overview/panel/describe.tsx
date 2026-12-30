/* What the one panel says about whatever is pressed. Each answer is a kind, a title and a body of fields; each field names the line it was read from, and a field the read did not carry is not
 * drawn. The words that come from the server are drawn as text with every character that acts written out (`S`); the words that are the page's own are plain. Nothing here moves the
 * playhead: a link in a panel selects another thing, it never rewinds. */
import type { ReactNode } from "react";
import { Link as RouterLink } from "react-router-dom";

import type { OverviewLive, OverviewRun, OverviewSpan } from "../../../contract/wire";
import type { Approval } from "../../../kernel/lib/approvaltypes";
import { askTitle } from "../../../kernel/lib/askTitle";
import { exactAction } from "../../../kernel/shell/cardEdit";
import { shortTool } from "../../../kernel/lib/pluginName";
import { clockSeconds } from "../../../kernel/ui/clock";
import {
  callsOf, crossings, decisionsOf, markKind, readersOf, roomOfFlying, roomOfSpan, roomState, runViews, spanKey, startOf, familyOf, busyRooms,
  type Cross, type Room, type RunView,
} from "../model";
import type { Sel } from "../sel";
import { stripOf } from "../strip";
import {
  MAP, MARK_WORD, PANEL, ROOM_STATE_WORD, bytes, costLine, crossedWord, duration, latencyLine, reachedTally, runName, runStateStatus, runStateWords, runStatus, spanStatusWord, spanTitle, tokensLine, verdictWord,
} from "../words";
import { Empty, Env, Fields, Heading, Li, Link, Note, Pill, S } from "./Field";
import { Report } from "./Report";

export type Ctx = {
  read: OverviewLive; spans: readonly OverviewSpan[]; at: number; scrubbed: boolean; now: number; colours: ReadonlyMap<string, number>;
  rooms: readonly Room[]; go: (s: Sel) => void; replay: ((trace: string) => void) | null;
  /** How many things need the owner, the one number the header, the chip and the rail say. */
  waiting: number;
  /** The cards that wait, in full: a held call's exact action is its card's. */
  cards: readonly Approval[];
};
export type Described = { kind: string; title: string; body: ReactNode };

const OUTCOME: Record<string, string> = { "runner-exec": "run in its room", "broker-fetched": "fetched by the edge" };
const at = (ms: number): string => clockSeconds(ms);

/** Every span the page holds, and the day's marks the walls keep: a mark older than the hour still opens its line. */
const everything = (c: Ctx): OverviewSpan[] => [...new Map([...c.read.wall_marks.sentinel, ...c.spans].map((s) => [s.id, s])).values()];
const findSpan = (c: Ctx, key: string): OverviewSpan | undefined => everything(c).filter((s) => spanKey(s) === key).sort((a, b) => a.id - b.id).pop();
const provider = (c: Ctx, slug: string | null): string => (slug ? c.read.providers.find((p) => p.slug === slug)?.name ?? slug : "a provider");
const roomOf = (c: Ctx, key: string): Room | undefined => c.rooms.find((r) => r.key === key);
const viewOf = (c: Ctx, trace: string): RunView | undefined => {
  const all = (vs: readonly RunView[]): RunView[] => vs.flatMap((v) => [v, ...all(v.readers)]);
  return all(runViews(c.read, c.colours, c.at, c.scrubbed, Infinity)).find((v) => v.run.trace_id === trace);
};

const traceLink = (trace: string, words: string): ReactNode => <RouterLink to={`/chat/run/${encodeURIComponent(trace)}`} className="text-brand underline underline-offset-2">{words}</RouterLink>;

/* ---------------------------------------------------------------------- a tool call -- */

function toolSpan(s: OverviewSpan, c: Ctx): Described {
  const call = callsOf(everything(c)).find((x) => spanKey(x.span) === spanKey(s)) ?? { span: s, heldFirst: false };
  const kind = markKind(call, decisionsOf(c.read.decided));
  const room = roomOf(c, roomOfSpan(s));
  const card = c.read.needs.find((n) => n.span_id === s.span_id && n.trace_id === s.trace_id);
  const dec = c.read.decided.find((d) => d.span_id === s.span_id && d.trace_id === s.trace_id);
  const run = c.read.runs.find((r) => r.trace_id === s.trace_id);
  const held = card ? c.cards.find((r) => r.id === card.id) : undefined;
  const ran = kind === "allowed" || kind === "approved";
  return {
    kind: `tool call · ${room?.name ?? roomOfSpan(s)}`, title: spanTitle(s),
    body: (
      <>
        <Pill tone={kind === "denied" ? "bad" : kind === "held" ? "held" : kind === "sent-back" ? "neutral" : "ok"}>{MARK_WORD[kind]}</Pill>
        {kind === "denied" ? <Note>Refused at Sentinel{s.plain ?? s.reason ? <>: <S>{(s.plain ?? s.reason)!}</S></> : null}. It did not run{s.ticket === false ? ", and no ticket was issued" : ""}.</Note> : null}
        {kind === "sent-back" ? <Note>The critic sent this call back to the model, so it did not run.</Note> : null}
        {card ? <Env><S>{askTitle(card as Approval, c.read.plugins)}</S>{held ? <pre className="m-0 mt-1.5 whitespace-pre-wrap font-mono text-meta text-fg-dim [overflow-wrap:anywhere]"><S>{exactAction(held)}</S></pre> : null}</Env> : null}
        {dec ? <Note>You {dec.decision}{dec.wait_ms !== null ? <> it after {duration(dec.wait_ms)}</> : null}.</Note> : null}
        <Fields rows={[
          run && { label: "run", value: <Link onPress={() => c.go({ k: "run", trace: run.trace_id })}><S>{runName(run)}</S></Link> },
          { label: "where", value: room ? <Link onPress={() => c.go({ k: "room", room: room.key })}><S>{room.name}</S></Link> : s.origin ? <S>{s.origin}</S> : null },
          ran && s.latency_ms > 0 && { label: "started", value: at(startOf(s)) },
          { label: "decision", value: <S>{[verdictWord(s) ?? s.verdict, spanStatusWord(s.status)].filter(Boolean).join(" · ")}</S> },
          s.rule && { label: "rule", value: <S>{s.rule}</S> },
          s.reason && { label: "reason", value: <S>{s.reason}</S> },
          s.sentinel_at !== null && { label: "decided", value: `${at(s.sentinel_at)}${s.sentinel_us !== null ? ` · ${(s.sentinel_us / 1000).toFixed(1)} ms` : ""}` },
          s.ticket !== null && { label: "ticket", value: s.ticket ? "signed, bound to this call" : "none issued" },
          s.outcome && { label: "performed", value: <S>{OUTCOME[s.outcome] ?? s.outcome}</S> },
          s.not_run && { label: "not run", value: <S>{s.not_run}</S> },
          s.crossed && { label: "crossed", value: s.crossed.length === 0 ? "nothing crossed" : <>{s.crossed.map((x) => (
            <div key={`${x.host}|${x.opened_ms}`}><S>{x.host}</S>{bytes((x.bytes_in ?? 0) + (x.bytes_out ?? 0) || null) ? ` · ${bytes((x.bytes_in ?? 0) + (x.bytes_out ?? 0))}` : ""}
              {x.allowed ? "" : <> · refused{x.reason ? <>: <S>{x.reason}</S></> : null}</>}{x.error ? <> · failed: <S>{x.error}</S></> : null}{x.outlived ? " · outlived the call" : ""}</div>))}</> },
          s.purpose && { label: "purpose", value: <S>{s.purpose}</S> },
          kind !== "held" && { label: "ended", value: `${at(s.ts)} · ${latencyLine(s.latency_ms)}` },
          s.trace_id && { label: "arguments", value: traceLink(s.trace_id, "Open the run’s trace") },
        ]} />
      </>
    ),
  };
}

/* --------------------------------------------------------------------- a model call -- */

function modelSpan(s: OverviewSpan, c: Ctx): Described {
  const run = c.read.runs.find((r) => r.trace_id === s.trace_id);
  const chain = c.read.providers.filter((p) => p.in_chain);
  const place = chain.findIndex((p) => p.slug === s.provider);
  const skips = c.read.skips.filter((k) => k.span_id === s.span_id && k.trace_id === s.trace_id);
  const total = s.tokens_in + s.cache_read;
  const key = s.key;
  return {
    kind: `model call · ${run ? runName(run) : "a run"}`, title: `${provider(c, s.provider)}${s.model ? ` ${s.model}` : ""}`,
    body: (
      <>
        <Pill tone="ok">done</Pill>
        <Fields rows={[
          run && { label: "run", value: <Link onPress={() => c.go({ k: "run", trace: run.trace_id })}><S>{runName(run)}</S></Link> },
          s.provider && { label: "provider", value: <Link onPress={() => c.go({ k: "keys" })}><S>{provider(c, s.provider)}</S>{place >= 0 ? ` · #${place + 1} in chain` : ""}</Link> },
          s.model && { label: "model", value: <S>{s.model}</S> },
          key && { label: "key", value: <>added by hostd{key.status ? <>; the provider answered <S>{key.status}</S></> : null}{key.head_ms !== null ? ` in ${latencyLine(key.head_ms)}` : ""}</> },
          key && key.gate !== null && { label: "egress", value: key.gate === 200 ? "crossed hostd’s Smokescreen slot" : `Smokescreen answered ${key.gate}` },
          { label: "tokens", value: tokensLine(s) },
          total > 0 && { label: "cached", value: `${Math.round((100 * s.cache_read) / total)}% of input` },
          { label: "latency", value: `${latencyLine(s.latency_ms)}, whole call` },
          s.cost !== null && { label: "cost", value: costLine(s) },
          skips.length > 0 && { label: "fallback", value: <>{skips.map((k) => <div key={k.id}><S>{provider(c, k.provider)}</S> {k.status}{k.reason ? <>: <S>{k.reason}</S></> : null}</div>)}</> },
          { label: "ended", value: at(s.ts) },
        ]} />
      </>
    ),
  };
}

/* ----------------------------------------------------------------------------- a run -- */

function runPanel(run: OverviewRun, c: Ctx): Described {
  const view = viewOf(c, run.trace_id);
  const kids = readersOf(c.read.runs);
  const family = new Set(familyOf(run.trace_id, kids));
  const mine = c.spans.filter((s) => family.has(s.trace_id ?? "") && (!c.scrubbed || s.ts <= c.at));
  const decisions = decisionsOf(c.read.decided);
  const items = [
    ...mine.filter((s) => s.kind === "model_call").map((s) => ({ t: s.ts, key: spanKey(s), name: `model · ${provider(c, s.provider)}`, dot: "none" as const, nested: s.trace_id !== run.trace_id })),
    ...callsOf(mine).map((x) => {
      const k = markKind(x, decisions);
      return { t: x.span.sentinel_at ?? x.span.ts, key: spanKey(x.span), name: spanTitle(x.span), dot: k === "denied" ? "denied" as const : k === "held" ? "held" as const : k === "sent-back" ? "none" as const : "allowed" as const, nested: x.span.trace_id !== run.trace_id };
    }),
  ].sort((a, b) => a.t - b.t);
  const parent = run.parent_trace_id ? c.read.runs.find((r) => r.trace_id === run.parent_trace_id) : undefined;
  const readers = kids.get(run.trace_id) ?? [];
  const status = view ? runStatus(view.phase, run.state, { tool: null, last: view.flying?.last ?? null, readers: view.readers.filter((k) => k.phase !== "done").length }, view.refused) : runStateStatus(run);
  return {
    kind: `run · ${run.parent_trace_id ? "reader" : view?.scheduled ? "scheduled" : "chat"}`, title: runName(run),
    body: (
      <>
        <Pill tone={view?.phase === "waiting" ? "held" : view?.phase === "done" ? "neutral" : "ok"}>{status}</Pill>
        <Fields rows={[
          { label: "title", value: <S>{runName(run)}</S> },
          run.source && { label: "source", value: <S>{run.parent_trace_id ? `reader of ${parent ? runName(parent) : "a run"}` : run.source}</S> },
          run.model && { label: "model", value: <S>{run.model}</S> },
          parent && { label: "parent", value: <Link onPress={() => c.go({ k: "run", trace: parent.trace_id })}><S>{runName(parent)}</S></Link> },
          readers.length > 0 && { label: "readers", value: <>{readers.map((k) => <div key={k.trace_id}><Link onPress={() => c.go({ k: "run", trace: k.trace_id })}><S>{runName(k)}</S></Link></div>)}</> },
          { label: "started", value: at(run.started_ts) },
          run.ended_ts !== null && { label: "ended", value: at(run.ended_ts) },
          { label: "state", value: runStateWords(run.state, run.status) },
          { label: "trace", value: traceLink(run.trace_id, "Open the run’s trace") },
          c.replay && !run.parent_trace_id && { label: "replay", value: <Link onPress={() => c.replay?.(run.trace_id)}>Replay this run</Link>, note: PANEL.replayHint },
        ]} />
        <Heading>Spans</Heading>
        {items.length ? items.map((i) => <Li key={`${i.key}|${i.t}`} dot={i.dot} name={`${i.nested ? "↳ " : ""}${i.name}`} time={at(i.t)} onPress={() => c.go({ k: "span", key: i.key })} />) : <Empty>{PANEL.none}</Empty>}
      </>
    ),
  };
}

/* --------------------------------------------------------------------- rooms, hosts -- */

function crossLine(x: Cross, c: Ctx): ReactNode {
  return (
    <div key={x.key}><S>{x.host}</S>{bytes(x.bytes) ? ` · ${bytes(x.bytes)}` : ""} · {crossedWord(x)}{x.allowed ? "" : x.reason ? <>: <S>{x.reason}</S></> : null}
      {x.span ? <> · <Link onPress={() => c.go({ k: "span", key: spanKey(x.span!) })}><S>{spanTitle(x.span)}</S></Link></> : null}</div>
  );
}

function roomPanel(room: Room, c: Ctx): Described {
  const busy = busyRooms(c.read, c.at, c.scrubbed);
  const past = c.scrubbed ? new Set(callsOf(c.spans.filter((s) => s.ts <= c.at)).map((x) => roomOfSpan(x.span))) : null;
  const state = roomState(room, busy, c.read.rooms_read, past);
  const flyingCall = c.scrubbed ? undefined : c.read.flying.find((f) => f.tool && roomOfFlying(f) === room.key);
  const flying = flyingCall?.tool ? shortTool(flyingCall.tool, flyingCall.plugin) : null;
  const members = room.members ?? [room];
  const keys = new Set(members.map((m) => m.key));
  const calls = callsOf(c.spans).filter((x) => keys.has(roomOfSpan(x.span)));
  const decisions = decisionsOf(c.read.decided);
  const cross = crossings(c.spans, c.read.between_calls).filter((x) => keys.has(x.room));
  const unseen = c.read.unwitnessed.filter((u) => keys.has(u.plugin));
  const note = room.kind === "edge" ? "The web fetch and search service. Its slot allows public hosts only, and Smokescreen refuses private addresses. It is a service, not a connector room."
    : room.kind === "builtin" ? "Memory tools run in-process. There is no container and no egress, but Sentinel still decides every call."
    : room.members ? "More rooms are active than the map has rows for, so the least recent share one row per group. Their marks and crossings land on this row."
    : "Its own container, its own secrets and its own Smokescreen slot. Its only way out is the hosts it declared.";
  const p = room.plugin;
  return {
    kind: room.kind === "builtin" ? "built-in tools" : room.kind === "edge" ? "service" : room.members ? "folded rooms" : "room · connector container", title: room.members ? room.name.slice(1) : room.name,
    body: (
      <>
        <Pill tone={state === "busy" ? "ok" : "neutral"}>{ROOM_STATE_WORD[state]}{flying ? ` · ${flying}` : ""}</Pill>
        <Note>{note}</Note>
        <Fields rows={[
          { label: "state", value: `${ROOM_STATE_WORD[state]}${flying ? ` · ${flying}` : ""}` },
          p && p.up_s !== null && !c.scrubbed && { label: "up for", value: `${Math.max(1, Math.round(p.up_s / 60))} min` },
          room.hosts.length + room.lan.length > 0 && { label: "declared hosts", value: <>{room.hosts.map((h) => <div key={h}><S>{h}</S></div>)}{room.lan.map((h) => <div key={h} className="text-signal"><S>{h}</S> · {MAP.lan}</div>)}</> },
          p && p.lan.length > 0 && { label: "pinned to", value: <>{p.lan.map((l) => <div key={l.host}><S>{l.address}</S>:{l.port} {l.scheme}{l.tls ? ` · ${l.tls} pinned` : ""}</div>)}</> },
          room.secrets.length > 0 && { label: "secret names", value: <>{room.secrets.map((n) => <div key={n}><S>{n}</S></div>)}</> },
          unseen.length > 0 && { label: "unwitnessed", value: `${unseen.reduce((n, u) => n + u.unreadable, 0)} lines of its proxy’s log could not be read, so what crossed is not all here` },
          c.read.egress_read && room.kind !== "builtin" && { label: "crossings", value: cross.length ? `${cross.length}${cross.some((x) => x.bytes !== null) ? ` · ${bytes(cross.reduce((n, x) => n + (x.bytes ?? 0), 0))}` : ""}` : "none today" },
          !c.read.egress_read && room.kind === "plugin" && { label: "crossings", value: "the rooms could not be asked" },
        ]} />
        {room.members ? <><Heading>Rooms</Heading>{room.members.map((m) => <Li key={m.key} name={<S>{m.name}</S>} tag={ROOM_STATE_WORD[roomState(m, busy, c.read.rooms_read, past)]} onPress={() => c.go({ k: "room", room: m.key })} />)}</> : null}
        <Heading>Calls this hour</Heading>
        {calls.length ? calls.map((x) => {
          const k = markKind(x, decisions);
          return <Li key={x.span.id} dot={k === "denied" ? "denied" : k === "held" ? "held" : k === "sent-back" ? "none" : "allowed"} name={spanTitle(x.span)} time={at(x.span.sentinel_at ?? x.span.ts)} onPress={() => c.go({ k: "span", key: spanKey(x.span) })} />;
        }) : <Empty>{PANEL.none}</Empty>}
      </>
    ),
  };
}

function hostPanel(room: Room, c: Ctx): Described {
  const members = room.members ?? [room];
  const keys = new Set(members.map((m) => m.key));
  const cross = crossings(c.spans, c.read.between_calls).filter((x) => keys.has(x.room));
  const reached = c.read.facts.reached.filter((r) => r.via !== "model" && keys.has(r.name));
  const lan = room.group === "lan";
  const declared = [...room.hosts, ...room.lan];
  return {
    kind: `host · ${lan ? MAP.lan : "internet"}`, title: room.kind === "edge" ? MAP.publicHosts : declared[0] ?? room.name,
    body: (
      <>
        <Note>{room.kind === "edge" ? "Where the edge service may go: public hosts only. The egress log names each host it reached."
          : lan ? "A private address. Smokescreen refuses private addresses unless a room declares them, so this slot is drawn hatched."
          : <>Reachable only from <S>{room.name}</S>, through its own Smokescreen slot.</>}</Note>
        <Fields rows={[
          { label: "room", value: <Link onPress={() => c.go({ k: "room", room: room.key })}><S>{room.name}</S></Link> },
          declared.length > 0 && { label: "declared", value: <>{declared.map((h) => <div key={h}><S>{h}</S></div>)}</> },
          reached.length > 0 && { label: "reached today", value: <>{reached.map((r) => <div key={`${r.name}|${r.host}`}><S>{r.host ?? r.name}</S> · {reachedTally(r)}</div>)}</> },
          cross.length > 0 && { label: "crossings", value: <>{cross.slice(-8).map((x) => crossLine(x, c))}</> },
        ]} />
      </>
    ),
  };
}

/* ------------------------------------------------------------------- earlier today -- */

/** The runs of the day that are not a lane, newest first: each opens as a replay of its own record. The read lists at most its cap, so a day with more says how many it is. */
function earlierPanel(c: Ctx): Described {
  const { earlier, earlierRuns } = stripOf(c.read, c.spans, c.colours, c.now, false);
  return {
    kind: "earlier today", title: PANEL.earlier,
    body: (
      <>
        <Note>{PANEL.earlierNote(earlier, earlierRuns.length)}</Note>
        {earlierRuns.map((r) => (
          <Li key={r.trace_id} dot={r.state === "waiting" ? "held" : "none"} name={runName(r)} tag={runStateStatus(r)}
            time={at(r.started_ts)} onPress={c.replay ? () => c.replay?.(r.trace_id) : undefined} />
        ))}
        <div className="mt-3"><Link onPress={() => c.go({ k: "report" })}>{PANEL.reportToday}</Link></div>
      </>
    ),
  };
}

/* ------------------------------------------------------------- keys, walls, a crossing -- */

function keysPanel(c: Ctx): Described {
  const { read } = c;
  const chain = read.providers.filter((p) => p.in_chain);
  const forwards = read.facts.reached.filter((r) => r.via === "model").reduce((n, r) => n + r.calls, 0);
  const cap = read.spend.hint_ceiling;
  return {
    kind: "vault · model gateway", title: MAP.keys,
    body: (
      <>
        <Note>The runs hold no keys and no network. Every model call comes here: hostd adds the key, falls back through the chain and enforces the spend ceiling, then forwards through its own Smokescreen slot.</Note>
        <Fields rows={[
          chain.length > 0 && { label: "chain", value: <>{chain.map((p, i) => <div key={p.slug}>{i + 1}. <S>{p.name}</S> · {p.calls} call{p.calls === 1 ? "" : "s"}</div>)}</>, note: "Key names are never read." },
          read.spend.spent !== null && { label: "spend today", value: cap === null ? `$${read.spend.spent.toFixed(2)}` : cap <= 0 ? `$${read.spend.spent.toFixed(2)} · nothing may be spent` : `$${read.spend.spent.toFixed(2)} of $${cap.toFixed(2)}`, note: cap === null ? "since midnight" : "since midnight, against the console’s own cap" },
          read.forwards_read && { label: "forwards", value: `${forwards} proven today` },
        ]} />
      </>
    ),
  };
}

function providerPanel(c: Ctx): Described {
  return {
    kind: "model provider", title: "Providers",
    body: <Fields rows={c.read.providers.map((p) => ({ label: p.name, value: `${p.calls} call${p.calls === 1 ? "" : "s"}${p.in_chain ? "" : " · not in the chain"}` }))} />,
  };
}

function wallPanel(wall: "sentinel" | "smokescreen", c: Ctx): Described {
  const decisions = decisionsOf(c.read.decided);
  if (wall === "sentinel") {
    const calls = callsOf(c.spans).filter((x) => !c.scrubbed || x.span.ts <= c.at);
    const count: Record<string, number> = {};
    for (const x of calls) { const k = markKind(x, decisions); count[k] = (count[k] ?? 0) + 1; }
    const rules = [...new Set(calls.map((x) => x.span.rule).filter((r): r is string => !!r))];
    return {
      kind: "policy gate", title: "Sentinel",
      body: (
        <>
          <Note>Shut by default. Every tool call meets this wall. An allowed connector call gets a signed ticket; a refusal bounces and leaves a red mark; a call that needs you waits here, and only its own run waits.</Note>
          <Fields rows={[
            calls.length > 0 && { label: "this hour", value: <>{(["allowed", "approved", "held", "denied", "sent-back"] as const).filter((k) => count[k]).map((k) => <div key={k}>{count[k]} {MARK_WORD[k]}</div>)}</> },
            c.waiting > 0 && { label: "waiting on you", value: String(c.waiting) },
            { label: "last 24 hours", value: <>{c.read.facts.allowed} allowed · {c.read.facts.denied} refused or sent back</> },
            rules.length > 0 && { label: "rules", value: <>{rules.map((r) => <div key={r}><S>{r}</S></div>)}</> },
          ]} />
          <Heading>Marks</Heading>
          {calls.length ? [...calls].reverse().slice(0, 40).map((x) => { const k = markKind(x, decisions); return <Li key={x.span.id} dot={k === "denied" ? "denied" : k === "held" ? "held" : k === "sent-back" ? "none" : "allowed"} name={spanTitle(x.span)} tag={x.span.rule ? <S>{x.span.rule}</S> : undefined} time={at(x.span.sentinel_at ?? x.span.ts)} onPress={() => c.go({ k: "span", key: spanKey(x.span) })} />; }) : <Empty>{PANEL.none}</Empty>}
        </>
      ),
    };
  }
  const cross = crossings(c.spans, c.read.between_calls);
  const refused = [...cross, ...c.read.wall_marks.smokescreen.filter((m) => !m.allowed).map((m) => ({ key: `${m.room}|${m.host}|${m.opened_ms}`, host: m.host, reason: m.reason, allowed: false, error: m.error, bytes: null, room: m.plugin ?? m.room, t: m.opened_ms, open: false, span: null, between: m } as Cross))]
    .filter((x) => !x.allowed);
  const forwards = c.spans.filter((s) => s.kind === "model_call" && s.key?.gate === 200).length;
  return {
    kind: "egress gate", title: "Smokescreen",
    body: (
      <>
        <Note>The only way out. Each caller has its own slot with its own host list: hostd for model calls, and one per room. Sealed rooms have no slot. Every crossing is a line in the egress log.</Note>
        <Fields rows={[
          c.read.egress_read && { label: "crossings", value: `${cross.filter((x) => x.allowed).length} this hour` },
          !c.read.egress_read && { label: "crossings", value: "the rooms could not be asked" },
          c.read.forwards_read && { label: "model forwards", value: `${forwards} this hour` },
          c.read.egress_read && { label: "refused here", value: refused.length ? <>{[...new Map(refused.map((x) => [x.key, x])).values()].map((x) => crossLine(x, c))}</> : "none" },
          ...c.rooms.filter((r) => r.kind !== "group" && r.hosts.length + r.lan.length > 0 && c.read.plugins.some((p) => p.name === r.key && p.live)).map((r) => ({ label: r.name, value: <>{[...r.hosts, ...r.lan].map((h) => <div key={h}><S>{h}</S></div>)}</> })),
        ]} />
      </>
    ),
  };
}

function crossPanel(key: string, c: Ctx): Described | null {
  const x = [...crossings(c.spans, c.read.between_calls), ...c.read.wall_marks.smokescreen.map((m) => ({ key: `${m.room}|${m.host}|${m.opened_ms}`, between: m }))].find((r) => r.key === key);
  const m = x && "between" in x ? x.between : null;
  if (!m) return null;
  const room = roomOf(c, m.plugin ?? m.room);
  return {
    kind: m.trace_id ? "crossing" : "crossing · between calls", title: m.host,
    body: (
      <>
        <Pill tone={m.allowed ? (m.error ? "neutral" : "ok") : "bad"}>{crossedWord(m)}</Pill>
        <Fields rows={[
          room && { label: "room", value: <Link onPress={() => c.go({ k: "room", room: room.key })}><S>{room.name}</S></Link> },
          m.reason && { label: "why", value: <S>{m.reason}</S> },
          m.error && { label: "failed", value: <S>{m.error}</S> },
          m.bytes_in !== null && { label: "in", value: bytes(m.bytes_in) },
          m.bytes_out !== null && { label: "out", value: bytes(m.bytes_out) },
          { label: "opened", value: at(m.opened_ms) },
          m.closed_ms !== null && { label: "closed", value: at(m.closed_ms) },
          m.outlived && { label: "outlived", value: "it outlived the call that opened it" },
          m.tool && { label: "call", value: <S>{shortTool(m.tool, m.plugin)}</S> },
        ]} />
      </>
    ),
  };
}

function returnPanel(trace: string, c: Ctx): Described | null {
  const reader = c.read.runs.find((r) => r.trace_id === trace);
  const parent = reader?.parent_trace_id ? c.read.runs.find((r) => r.trace_id === reader.parent_trace_id) : undefined;
  if (!reader || !parent) return null;
  return {
    kind: "reader result", title: `${runName(reader)} → ${runName(parent)}`,
    body: (
      <>
        <Pill>data, not instructions</Pill>
        <Note>A reader’s answer returns only inside this envelope. Text inside cannot call tools or change the plan.</Note>
        <Fields rows={[
          { label: "from", value: <Link onPress={() => c.go({ k: "run", trace })}><S>{runName(reader)}</S></Link> },
          { label: "parent", value: <Link onPress={() => c.go({ k: "run", trace: parent.trace_id })}><S>{runName(parent)}</S></Link> },
          reader.ended_ts !== null && { label: "arrived", value: at(reader.ended_ts) },
        ]} />
      </>
    ),
  };
}

/** What the panel says about a selection, or nothing where the read no longer holds it (the page then closes the panel). */
export function describe(sel: Sel, c: Ctx): Described | null {
  switch (sel.k) {
    case "span": {
      const s = findSpan(c, sel.key);
      return s ? (s.kind === "model_call" ? modelSpan(s, c) : toolSpan(s, c)) : null;
    }
    case "run": { const r = c.read.runs.find((x) => x.trace_id === sel.trace); return r ? runPanel(r, c) : null; }
    case "return": return returnPanel(sel.trace, c);
    case "room": { const r = roomOf(c, sel.room); return r ? roomPanel(r, c) : null; }
    case "host": { const r = roomOf(c, sel.room); return r ? hostPanel(r, c) : null; }
    case "keys": return keysPanel(c);
    case "provider": return providerPanel(c);
    case "wall": return wallPanel(sel.wall, c);
    case "cross": return crossPanel(sel.key, c);
    case "earlier": return earlierPanel(c);
    case "report": return { kind: PANEL.reportKind, title: PANEL.report, body: <Report c={c} go={c.go} /> };
  }
}
