/* One row per call, from the gateway's own record (`GET /audit`), none of it composed here beyond words.
 *
 * A call that stopped on a card is `asked`, whatever the owner then decided; its card (`GET /approvals`, matched by the call's span)
 * says where it stands: waiting, or decided in the card's own words (`decidedAs`). The gateway writes a held call twice, the
 * `need_approval` row and, once a tap pays for it, an `allow` that carries the approval: the second is the same call, so it is not a
 * row of its own. A refusal is `refused`, or `off` when the rule is the owner's own Off switch. The outcome rows the gateway writes after
 * a call ran (`executed`, `not_run`) are skipped, as that log's contract asks of a reader that does not draw them. */
import { backgroundOf } from "../../kernel/lib/background";
import { cardHeadline } from "../../kernel/lib/cardframe";
import type { Approval } from "../../kernel/lib/approvaltypes";
import type { Price } from "../../contract/wire";
import { day } from "../../kernel/lib/format";
import { taskTitle } from "../../kernel/lib/morning";
import { decidedAs, type PauseDecision } from "../../kernel/shell/decisionRecords";
import { VERB_WORDS, verbOfScope } from "../../kernel/shell/decisionRecords";
import { clock, dayGap } from "../../kernel/ui/clock";

export type AuditLine = {
  ts_ms?: number | null; trace_id?: string | null; span_id?: string | null; tool_use_id?: string | null; tool?: string | null;
  decision?: string | null; rule?: string | null; host?: string | null; input_digest?: string | null;
  approval_id?: string | null; scope?: string | null; known?: boolean;
  /** The rule's sentence, sent on every row whose rule has one (`core/api/v1/ledger.py`). */
  plain?: string | null;
  /** The namespace the call ran in, and the hash of the line before it in the gateway's chain. */
  ns?: string | null; prev?: string | null;
  /** A line the console wrote from its own ledger (`GET /events?refused=1`), not the gateway: a call the chat calls "Refused" that the gateway has no refusal of (`Log.refusedBeforeTheGate`). */
  fromEvents?: true;
};
export type Audit = { lines?: AuditLine[]; total?: number; truncated?: boolean; note?: string };
export type Run = {
  trace_id: string; task?: string; raw_prompt?: string; model?: string | null;
  adapter?: string | null; started_ts?: number; ended_ts?: number | null; status?: string;
  output?: string | null; job?: string | null; conversation_id?: string | null; cost?: number;
  /** Everything the run's calls read (fresh + cache read + cache write), and the cache-read part of it, both summed by
   *  `core/reads/runs.py`, never recomputed here. */
  total_input?: number; cache_read?: number;
  /** Whether the run's calls stayed on this machine, as each recorded it when the admission gate measured the endpoint (`events.on_machine`, `core/util/stayed.py`): true when every call
   *  stayed, false when one left, null until a call says. Never the adapter's name, and null is never Local. */
  local?: boolean | null;
  /** How a task's occurrence ended when the run itself reads `ok` and the occurrence says it did not do the work: `unfinished` (`core/scheduler/honest.py`). Absent otherwise. */
  occurrence?: string;
  /** What `cost` may say (`core/cost/pricestate.py`): `local` every call stayed here, `unpriced` a call left for an endpoint declared free of charge (its $0 is no price). */
  price?: Price;
};
export type Runs = { items: Run[]; total: number };

export type Show = "all" | "asked" | "refused";
export type Tag = { words: string; tone: "signal" | "stop" | "neutral" };
export type Call = {
  key: string; at: number; tool: string; plugin: string | null; sub: string; host: string | null;
  trace: string | null; kind: "allowed" | "asked" | "refused" | "off"; tag: Tag; waiting: boolean;
  /** True when the call was let through (allowed, or its card approved), so it went where its host says. False for a call that waits, was
   *  denied, expired, was refused or is off: it never ran, and its host is only where it would have gone. Null when what was read does
   *  not say: a held call with no card and no paid-for allow in the window (an older card, or a failed read of the cards). */
  ran: boolean | null;
  /** What the sheet reads about the row: the gateway's rule, its sentence, the namespace, the chain link, and what the owner tapped. */
  rule: string | null; plain: string | null; ns: string | null; prev: string | null; scope: string | null; approvalId: string | null;
  /** The product's own reads (an audit read, a room start, a job's lookup) as against a call the owner would recognise. */
  system: boolean;
  /** The task whose run made the call, when its trace belongs to a job's run. */
  job: string | null;
  /** The space whose tile read it was (the sentinel traces a watch rule's read as `space-watch:<space>:<rule>:<hex>`): the product's own, not the chat agent's. */
  tile: string | null;
};

const TILE = /^space-watch:([^:]+):/;

/** The gateway's own verbs, which no owner asked for: a read of its audit, a room's start, a state read, a lookup, a connector's API. A call
 *  by a scheduled job is the product's too, whatever it is called (`deriveCalls` reads the run). */
export const SYSTEM_TOOLS: ReadonlySet<string> = new Set(
  ["audit_read", "room_start", "room_stop", "system_state", "cve_lookup", "connector_api", "box_exec", "box_release"]);

/** The gateway's rule for a tool the owner switched off (`RulePluginOff`). */
const OFF_RULE = "plugin-tool-off";
/** The sentinel's note that a parked call's file is gone (`RuleParkClosed`), written in the `deny` shape for the owner's Allow as much as for a Deny, a lapse or a
 *  stop. It is a fact about a card, not a call and not a refusal: the card's own history says how it ended. */
const FACT_RULES: ReadonlySet<string> = new Set(["park-closed"]);

export function firstLine(text: string | null | undefined, limit = 60): string {
  const line = String(text || "").split("\n").find((l) => l.trim()) || "";
  return line.length > limit ? `${line.slice(0, limit - 1)}…` : line;
}

/** Where a run opens: its conversation's trace, or the run on its own; a waiting call opens the thread, where its card can be tapped. */
export function opensTrace(conversationOf: Map<string, string | null | undefined>, trace: string | null | undefined, waiting?: boolean): string | null {
  if (!trace) return null;
  // An endpoint card is decided where the endpoint is, not in a thread.
  if (trace.startsWith("provider-endpoint:")) return "/models";
  const conversation = conversationOf.get(trace);
  return conversation ? `/chat/${conversation}${waiting ? "" : "/trace"}` : `/chat/run/${trace}`;
}

/** The time a row wears: the clock today, the word for yesterday, the date after. */
export function stamp(ms: number, now = Date.now()): string {
  const days = dayGap(now, ms);
  return days <= 0 ? clock(ms) : days === 1 ? "Yesterday" : day(ms);
}

/** The id a call's card is matched by: the span, or the tool-use id the ingest falls back to (`core/security/audit.py`). */
const spanOf = (line: AuditLine) => line.span_id || line.tool_use_id || null;

/** The words of an allow that a tap paid for, the card's own (`VERB_WORDS`). */
const spendTag = (line: AuditLine): Tag => ({ words: VERB_WORDS[verbOfScope(line.scope)], tone: "neutral" });

/** Whether the tap behind this call wrote a grant that outlives it (for the task or the chat): the sheet's verdict is then a button that opens the grant and
 *  Revoke (`GrantChip`). Read from the words the row already says, so a row and its sheet never disagree. */
export const granted = (call: Pick<Call, "approvalId" | "tag">): boolean =>
  Boolean(call.approvalId) && /for this (task|chat)$/.test(call.tag.words);

/** Where a held call stands by its card: `ran` is true only for a decision that let it go ahead. */
function askedBy(card: Approval | undefined, spend: AuditLine | undefined): { tag: Tag; ran: boolean | null } {
  if (!card) return spend ? { tag: spendTag(spend), ran: true } : { tag: { words: "asked", tone: "neutral" }, ran: null };
  if (card.decided_at == null) return { tag: { words: "waiting", tone: "signal" }, ran: false };
  const as = decidedAs(card as PauseDecision);
  return { tag: { words: as?.words ?? "decided", tone: as?.tone === "stop" ? "stop" : "neutral" }, ran: Boolean(as && !as.closed && as.tone !== "stop") || Boolean(spend) };
}

/** Records found by the call they name, its trace and its span. A provider's call ids repeat across traces ("toolu_01…", a scripted "c1"), so a card or a paid allow of another trace never settles this
 *  one's call. A record with no trace (an older audit line) names its span for any trace, and a call with no trace meets any record of that span. */
type Index<T> = { get(trace: string | null | undefined, span: string | null | undefined): T | undefined };
function indexed<T>(entries: Iterable<readonly [string | null | undefined, string | null | undefined, T]>): Index<T> {
  const exact = new Map<string, T>();
  const anyTrace = new Map<string, T>();
  for (const [trace, span, value] of entries) {
    if (!span) continue;
    exact.set(`${trace ?? ""}\u0000${span}`, value);
    if (!anyTrace.has(span)) anyTrace.set(span, value);
  }
  return { get: (trace, span) => (!span ? undefined : exact.get(`${trace ?? ""}\u0000${span}`) ?? (trace ? exact.get(`\u0000${span}`) : anyTrace.get(span))) };
}

/** The ids a gateway line may name a call by. */
const idsOf = (line: AuditLine): string[] => [line.span_id, line.tool_use_id].filter((id): id is string => Boolean(id));
const namesOf = (lines: readonly AuditLine[]): Index<true> => indexed(lines.flatMap((line) => idsOf(line).map((id) => [line.trace_id, id, true as const] as const)));
const names = (index: Index<true>, line: AuditLine): boolean => idsOf(line).some((id) => index.get(line.trace_id, id));

/** THE CONSOLE'S OWN REFUSALS (`fromEvents`) AND THE GATEWAY'S LINES FOR THE SAME CALL. A call the gateway refused, or whose card the owner answered, is shown once, by the gateway's line. A call the gateway
 *  wrote only a `need_approval` line for, which no card answers, is one the loop refused instead of asking (nobody to ask, the memory door) or the reviewer sent back: the console's line is the one that says
 *  so, and it takes the gateway's "asked" row's place. A refusal the console recorded AFTER the owner let the call go (on a resume the loop refuses what a tap had allowed: `core/agent/resume.py`) is the
 *  later word and the one that stands: it takes the place of the card's row and the paid allow, and an owner's own "no" is never overwritten. */
function withTheConsolesRefusals(lines: AuditLine[], cards: Approval[]): AuditLine[] {
  const own = lines.filter((line) => line.fromEvents);
  if (!own.length) return lines;
  const cardOf = indexed(cards.map((card) => [card.trace_id, card.span_id, card] as const));
  const gateway = lines.filter((line) => !line.fromEvents);
  const paid = indexed(gateway.filter((l) => l.decision === "allow" && l.approval_id).map((l) => [l.trace_id, spanOf(l), l] as const));
  const loose = (line: AuditLine) => line.decision === "need_approval" && !cardOf.get(line.trace_id, spanOf(line)) && !paid.get(line.trace_id, spanOf(line));
  const after = namesOf(own.filter((line) => {
    const card = cardOf.get(line.trace_id, line.span_id);
    const spend = paid.get(line.trace_id, line.span_id);
    const letGo = Math.max(Number(card?.decided_at ?? 0), Number(spend?.ts_ms ?? 0));
    return letGo > 0 && askedBy(card, spend).ran === true && Number(line.ts_ms ?? 0) > letGo;
  }));
  const kept = gateway.filter((line) => !((line.decision === "need_approval" || (line.decision === "allow" && line.approval_id)) && names(after, line)));
  const settled = namesOf(kept.filter((line) => !loose(line)));
  const added = own.filter((line) => !names(settled, line));
  const replaced = namesOf(added);
  return [...kept.filter((line) => !(loose(line) && names(replaced, line))), ...added];
}

export function deriveCalls({ lines: given, cards, runs, show }: {
  lines: AuditLine[]; cards: Approval[]; runs: Run[]; show: Show;
}): Call[] {
  const lines = withTheConsolesRefusals(given, cards);
  const held = indexed(lines.filter((l) => l.decision === "need_approval").map((l) => [l.trace_id, spanOf(l), true as const] as const));
  const spent = indexed(lines.filter((l) => l.decision === "allow" && l.approval_id).map((l) => [l.trace_id, spanOf(l), l] as const));
  const cardOf = indexed(cards.map((c) => [c.trace_id, c.span_id, c] as const));
  const turnOf = new Map(runs.map((r) => [r.trace_id, r.job ? taskTitle(r.job) : firstLine(r.raw_prompt || r.task, 48)]));
  const jobOf = new Map(runs.filter((r) => r.job).map((r) => [r.trace_id, r.job]));
  const calls: Call[] = [];
  lines.forEach((line, i) => {
    /* A row with no tool is named by where it went, and "a call" only when it names nothing. */
    const wire = line.tool || line.host?.trim() || "a call";
    const [, plugin = null, tool = wire] = /^mcp__([a-z0-9-]+)__(.+)$/.exec(wire) ?? [];
    const span = spanOf(line);
    const card = cardOf.get(line.trace_id, span);
    let kind: Call["kind"];
    let tag: Tag;
    let ran: boolean | null = false;
    let note = "";
    if (line.decision === "need_approval") {
      kind = "asked";
      ({ tag, ran } = askedBy(card, spent.get(line.trace_id, span)));
      note = firstLine(card?.preview?.action ? cardHeadline(card.preview.action, card.preview.tool || line.tool) : line.input_digest, 72);
    } else if (line.decision === "allow") {
      if (held.get(line.trace_id, span)) return;
      kind = line.approval_id ? "asked" : "allowed";
      tag = line.approval_id ? spendTag(line) : { words: "allowed", tone: "neutral" };
      ran = true;
      note = firstLine(line.input_digest, 72);
    } else if (line.decision === "deny") {
      if (line.rule && FACT_RULES.has(line.rule)) return;
      kind = line.rule === OFF_RULE ? "off" : "refused";
      tag = { words: kind, tone: "stop" };
      note = line.plain || line.rule || "";
    } else return;
    const waiting = tag.tone === "signal";
    /* WHOSE CARD, for a background task's: its question is about work left running, not about what was just asked. */
    const turn = card?.parent_trace_id ? backgroundOf(card.run_title) : line.trace_id ? turnOf.get(line.trace_id) : "";
    const jobRun = line.trace_id ? jobOf.get(line.trace_id) : undefined;
    const tile = (line.trace_id && TILE.exec(line.trace_id)?.[1]) || null;
    calls.push({
      rule: line.rule ?? null, plain: line.plain ?? null, ns: line.ns ?? null, prev: line.prev ?? null, scope: line.scope ?? null,
      approvalId: line.approval_id ?? (card ? String(card.id) : null), job: jobRun ?? null, tile, system: Boolean(tile) || (!plugin && (SYSTEM_TOOLS.has(tool) || Boolean(jobRun))),
      key: `${line.ts_ms}:${span ?? i}:${line.decision}`, at: Number(line.ts_ms || 0), tool, plugin,
      sub: [turn, note].filter(Boolean).join(" · "),
      host: line.host?.trim() || null, trace: line.known === false ? null : line.trace_id ?? null, kind, tag, waiting, ran,
    });
  });
  return calls.filter((c) => show === "all" || (show === "asked" ? c.kind === "asked"
    : c.kind === "refused" || c.kind === "off" || (c.kind === "asked" && c.tag.tone === "stop")))
    .sort((a, b) => b.at - a.at);
}
