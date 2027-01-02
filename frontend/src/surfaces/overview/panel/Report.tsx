/* WHAT CROSSED THE WALLS, the Today line's report: where the day reached, what was refused, what asked you, which live rooms hold secrets, and the totals. Each list is the read's own
 * (`facts.reached`, the walls' day marks, `decided`, `plugins`); one a witness could not give says so rather than reading empty. */
import { shortTool } from "../../../kernel/lib/pluginName";
import { clockSeconds } from "../../../kernel/ui/clock";
import { callsOf, decisionsOf, markKind, markTime, spanKey } from "../model";
import type { Sel } from "../sel";
import { REPORT, compact, duration, pluginTitle, reachedTally, spanTitle } from "../words";
import type { Ctx } from "./describe";
import { Empty, Fields, Heading, Li, Note, S } from "./Field";

export function Report({ c, go }: { c: Ctx; go: (s: Sel) => void }) {
  const { read } = c;
  const f = read.facts;
  const decisions = decisionsOf(read.decided);
  const day = callsOf([...read.wall_marks.sentinel, ...c.spans]).filter((x) => markTime(x.span) >= read.spend.since);
  const refused = day.filter((x) => ["denied", "sent-back"].includes(markKind(x, decisions))); // a call the critic sent back is refused, as the counts say
  const crossRefused = read.wall_marks.smokescreen.filter((m) => !m.allowed);
  const live = read.plugins.filter((p) => p.live && p.secrets.length > 0);
  const today = f.today;
  const tokens = f.tokens_in + f.tokens_out + f.cache_read + f.cache_write;
  const cap = read.spend.hint_ceiling;
  const spanOf = (trace: string | null | undefined, span: string | null | undefined, id: number): string | null => (trace && span ? spanKey({ trace_id: trace, span_id: span, id }) : null);
  const asked = [
    ...read.needs.map((n) => ({ id: n.id, name: n.tool ? shortTool(n.tool, n.plugin) : REPORT.heldCall, tag: "open", time: n.requested_at ?? null, span: spanOf(n.trace_id, n.span_id, n.id), dot: "held" as const })),
    ...read.decided.map((d) => ({ id: d.id, name: d.tool ? shortTool(d.tool, d.origin) : REPORT.heldCall, tag: `${d.decision}${d.wait_ms !== null ? ` · ${duration(d.wait_ms)}` : ""}`, time: d.decided_at, span: spanOf(d.trace_id, d.span_id, d.id), dot: d.decision === "approved" ? "allowed" as const : "denied" as const })),
  ];
  return (
    <>
      <Note>{REPORT.intro(f.reached_partial || read.audit_partial)}</Note>
      <Heading>{REPORT.hosts}</Heading>
      {f.reached.length ? f.reached.map((r) => (
        <Li key={`${r.via}|${r.name}|${r.host ?? ""}`} name={<S>{r.host ?? r.name}</S>} tag={r.via === "room" ? <S>{pluginTitle(r.name, read.plugins)}</S> : r.via === "edge" ? "web" : "model"}
          time={reachedTally(r)}
          onPress={r.via === "room" ? () => go({ k: "host", room: r.name }) : r.via === "edge" ? () => go({ k: "host", room: "edge" }) : () => go({ k: "keys" })} />
      )) : <Empty>{read.egress_read ? REPORT.noHosts : REPORT.notRead}</Empty>}
      <Heading>{REPORT.refused(refused.length, f.today.refused)}</Heading>
      {refused.length + crossRefused.length ? (
        <>
          {refused.map((x) => <Li key={x.span.id} dot="denied" name={<>{spanTitle(x.span)}{x.span.host ? <> → <S>{x.span.host}</S></> : null}</>} tag={x.span.rule ? <S>{x.span.rule}</S> : undefined} time={clockSeconds(x.span.sentinel_at ?? x.span.ts)} onPress={() => go({ k: "span", key: spanKey(x.span) })} />)}
          {crossRefused.map((m) => <Li key={`${m.room}|${m.host}|${m.opened_ms}`} dot="denied" name={<S>{m.host}</S>} tag="Smokescreen" time={clockSeconds(m.opened_ms)} onPress={() => go({ k: "cross", key: `${m.room}|${m.host}|${m.opened_ms}` })} />)}
        </>
      ) : <Empty>{REPORT.noRefused}</Empty>}
      <Heading>{REPORT.asked}</Heading>
      {asked.length ? asked.map((a) => <Li key={`${a.id}|${a.tag}`} dot={a.dot} name={<S>{a.name}</S>} tag={a.tag} time={a.time ? clockSeconds(a.time) : undefined} onPress={a.span ? () => go({ k: "span", key: a.span! }) : undefined} />) : <Empty>{REPORT.noAsked}</Empty>}
      <Heading>{REPORT.secrets}</Heading>
      {live.length ? live.map((p) => <Li key={p.name} name={<S>{p.title || p.name}</S>} tag={`${p.secrets.length} secret${p.secrets.length === 1 ? "" : "s"}`} onPress={() => go({ k: "room", room: p.name })} />) : <Empty>{REPORT.noSecrets}</Empty>}
      <Heading>{REPORT.totals}</Heading>
      <Fields rows={[
        { label: "runs", value: String(today.runs), note: "since midnight" },
        { label: "refused", value: String(today.refused), note: "since midnight" },
        { label: "tool calls", value: `${f.tool_calls} · ${f.allowed} allowed · ${f.denied} refused`, note: "last 24 hours" },
        tokens > 0 && { label: "tokens", value: `${compact(tokens)}${f.cache_pct === null ? "" : ` · ${f.cache_pct}% cached`}`, note: "last 24 hours" },
        read.spend.spent !== null && { label: "spend", value: cap === null ? `$${read.spend.spent.toFixed(2)}` : cap <= 0 ? `$${read.spend.spent.toFixed(2)} · nothing may be spent` : `$${read.spend.spent.toFixed(2)} of $${cap.toFixed(2)}`, note: "since midnight" },
      ]} />
    </>
  );
}
