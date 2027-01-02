/* THE RECEIPT'S FACTS, derived from the rows a turn already holds: model, calls, what stopped on a card, and the hosts that
 * were left and stayed. Pure: rows in, facts out, nothing fetched. The rows are `TraceStep[]` (a turn watched, or its stored
 * trace) or the session's `work` spans (a turn reloaded): one function reads both, so a receipt never rewords itself when you
 * walk away and come back.
 *
 * A FACT IS WHAT THE ROWS CARRY, AND THE RECEIPT NEVER OVERCLAIMS "STAYED". A plugin call names the hosts of the room that took it
 * (`hosts`, off the spec that room was started from): a non-empty list could have left this machine, `[]` stayed. A plugin call
 * that ran with no `hosts` (a turn stored before the field, a room that never took it) is counted `unrecorded`, and the receipt
 * says "hosts not recorded" beside whatever it can claim: it is never written down as having stayed. A `web_fetch` or `web_search`
 * that ran left, under the name "web". A call that did not run (held on a card, refused) reached nothing, so it names no host.
 * "Left" is where a call COULD have gone, not a log of what it sent.
 *
 * A TURN'S BACKGROUND TASKS ARE PART OF ITS RECEIPT (`reach` on the spawn row, `core/sessions/transcript.reach_of_children`): a task on its own model, or on
 * a plugin the turn never called, reaches endpoints and hosts the turn's own rows do not name. Their calls are folded into Left, Stayed and the price by
 * the same rules as the turn's own; they are not counted as the turn's calls or cards, which the strip under the answer counts for them.
 *
 * AND A TASK OUTLIVES THE TURN THAT STARTED IT, so a receipt drawn while one is not over is not final: it can say Stayed and "local" over a task about to go to
 * the cloud. `Facts.open` counts them (`openTasks`), and the receipt says no "local" while it is above 0 (the helper rows say the task is going). A stored spawn row says how many
 * are not over (`unfinished`); a row only watched (a live frame) carries no count, so a spawn whose answer names a task counts one until the thread is read
 * again and `withStoredReach` lays the stored count and the task's calls over it. The page reads the thread again when the `sessions` revision moves, which
 * includes the count of running runs, so the receipt settles to the truth when the task ends, wherever it went.
 *
 * ASKED AND WAITING ARE DIFFERENT WORDS (`docs/specs/6-interface.md`): a call that stopped on a card is asked whatever you
 * then decided; it is waiting only while the card is pending.
 */
import type { CallOutcome } from "../../contract/wire";
import { isHeldCall, isRefusal, isWait, neverStarted } from "../../kernel/lib/calls";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { madeCall, NOT_PRICED, noPrice, notPricedWhy } from "../../kernel/lib/price";
import { contextOf, usageMissing, type ContextFacts } from "./contextFacts";
import { pluginOf } from "../../kernel/lib/pluginName";
import { sideCallLabel } from "../../kernel/lib/sidecalls";

type Row = {
  kind?: string; tool?: string; span_id?: string; status?: string | null; outcome?: CallOutcome;
  hosts?: string[]; decision?: string; cost?: number; model?: string | null; provider?: string | null;
  local?: boolean; overhead?: boolean; purpose?: string;
  /** What a model call read: `tokens_in` is the part not from the cache, so what it read is that plus `cache_read`. `timings.ttft_ms` is its first word (`core/inference/sdk.py`). */
  tokens_in?: number; cache_read?: number; tokens_out?: number; timings?: string | { ttft_ms?: number; usage_reported?: false; thought_tokens?: number | null; sent?: false } | null;
  /** On a `spawn` row: where the background tasks it started went (`ChildCall`), for the Left and Stayed lines and the price. */
  reach?: Row[];
  /** On a stored `spawn` row: how many of those tasks are not over. Absent on a row only watched. */
  unfinished?: number;
  /** A tool's answer: a `spawn` that started a task names it. */
  says?: string;
  /** A `web_fetch`'s arguments: the page's address is the host the receipt names. */
  input?: unknown; input_summary?: string;
};

/** Whether a call stayed on this machine: only when the row says so. `local` is the fact the server recorded when the admission gate measured the call's endpoint,
 *  carried on both the live span and the stored step in the same field. NEVER THE PROVIDER'S NAME: `ollama-local` can be re-pointed at another host, and a row that
 *  says nothing (an older one, a failed call with no client behind it) is not Stayed. */
export function stayed(row: { local?: boolean }): boolean {
  return row.local === true;
}

/** Whether a model call is the closing row of a turn whose prompt never left (`timings.sent` is false: the vault's proxy was down, the call was refused before it was built). It names
 *  the model the turn meant to ask, which is nowhere the turn went (`core/util/stayed.py`, `NEVER_LEFT`). */
export function neverLeft(row: { kind?: string; timings?: unknown }): boolean {
  try {
    const timings: unknown = typeof row.timings === "string" ? JSON.parse(row.timings) : row.timings;
    return row.kind === "model_call" && typeof timings === "object" && timings !== null && (timings as { sent?: unknown }).sent === false;
  } catch {
    return false;
  }
}

/** The hover of a figure that says "not priced": how many of its calls left for an endpoint declared free and how many recorded no place, or undefined when none.
 *  Which call is priced is `kernel/lib/price.noPrice`, the server's `core/cost/pricestate.py` for one call, which `core/agent/selfstate.py` tells the agent too. A task's
 *  calls carry their tokens (`ChildCall`), so a task's closing row, a pause or a resume's stamp is no call nobody priced; a call that reported no usage is `usageWord`'s. */
export function notPricedOf(counts: { unpriced: number; unpricedUnsaid: number }): string | undefined {
  return notPricedWhy(counts.unpriced - counts.unpricedUnsaid, counts.unpricedUnsaid);
}

export type Facts = {
  model: string | null;
  calls: number;
  asked: number;
  waiting: number;
  refused: number;
  /** Hostnames and plugin names, in the order the turn first used them. */
  left: string[];
  /** What `left` calls "web", said: the hosts of the pages the turn read (in order), whether it read one at all (a call that kept no address names none), and whether it searched the web. */
  pages: string[]; fetched: boolean; searched: boolean;
  stayed: string[];
  /** Plugin and connector calls that ran and recorded no hosts: nothing to name under Left or Stayed, and not a claim that they stayed. */
  unrecorded: number;
  /** The models the chain went past before one answered (asked and failed, or passed over without asking), in order: what the receipt says did not answer. Empty when no model answered. */
  passedOver: string[];
  /** The model endpoints the turn used, by provider slug. `left` is true only when a call recorded that it left this machine; `unsaid` is true when none of the slug's
   *  calls recorded where it ran and none recorded leaving, so the endpoint is named under neither Left nor Stayed (`core/util/stayed.py`: unsaid is never Local and is not
   *  asserted Cloud either). */
  endpoints: { slug: string; left: boolean; unsaid?: boolean; side?: boolean }[];
  /** The model each endpoint answered with, by provider slug (the newest call's): it names the vendor behind a router. */
  models: Record<string, string>;
  /** Model calls that recorded nothing about where they ran: counted, and named in neither Left nor Stayed. */
  unsaid: number;
  /** The control plane's own local thinking that stayed here (a recall, a summary: `overhead`), by provider and what it was doing. It is no endpoint the turn answered on, but
   *  it is a call that stayed, so the blocks under a trace name it beside the green row the trace draws for it. */
  thinking: { slug: string; says: string | null; model?: string | null }[];
  cost: number;
  /** Model calls that recorded no price (`noPrice`): `cost` is the priced calls' sum and says nothing of these. `unpricedUnsaid` are those of them that recorded no place
   *  either, so the hover never says they went to a free endpoint (`notPricedOf`). */
  unpriced: number; unpricedUnsaid: number;
  /** How long the turn's first model call took to say anything, in ms, from the call's own record (`timings.ttft_ms`); null when none recorded one (a call nobody watched stream). */
  firstWordMs: number | null;
  /** What the turn's own model calls read, cached tokens included, and the cached part: `cached / read` is the cache share. Zero before a call has reported usage. */
  read: number; cached: number;
  /** The turn's own model calls, and how many of them the provider sent no usage for (`usageMissing`): their tokens are unknown, so `read` and `cached` leave them out. */
  modelCalls: number; unreported: number;
  /** What those calls wrote, and the thinking inside it: `thought` sums the calls that counted it, `thoughtUnsaid` the calls whose provider gave no count. */
  written: number; thought: number; thoughtSaid: number; thoughtUnsaid: number;
  /** Background tasks this turn started that are not over (waiting, going, or parked for you). Above 0 the receipt says no "local". */
  open: number;
  /** How full the window was on the turn's last call, and its rebuilds and cache misses (`contextFacts.ts`); absent when no call recorded its window. */
  context?: ContextFacts | null;
};

/** A call's first word in ms, from its `timings` (an object live and stored, defensively a JSON string), or null. */
function firstWord(row: Row): number | null {
  try {
    const timings = typeof row.timings === "string" ? JSON.parse(row.timings) : row.timings;
    return typeof timings?.ttft_ms === "number" ? timings.ttft_ms : null;
  } catch {
    return null;
  }
}

/** A call's thinking count: a number, null when the provider gave none, undefined on a row from before the field. */
function thoughtOf(row: Row): number | null | undefined {
  try {
    const timings = typeof row.timings === "string" ? JSON.parse(row.timings) : row.timings;
    const said: unknown = timings?.thought_tokens;
    return typeof said === "number" || said === null ? said : undefined;
  } catch {
    return undefined;
  }
}

/** "1,146 out, 1,116 of it thinking", "40 out, thinking not reported", or with "not reported on 1 of 2 calls"; null when no call recorded either (an older turn). */
export function thoughtWord(facts: Pick<Facts, "written" | "thought" | "thoughtSaid" | "thoughtUnsaid">): string | null {
  const calls = facts.thoughtSaid + facts.thoughtUnsaid;
  if (!calls) return null;
  const out = `${facts.written.toLocaleString("en-US")} out`;
  if (!facts.thoughtSaid) return `${out}, thinking not reported`;
  const thought = `${out}, ${facts.thought.toLocaleString("en-US")} of it thinking`;
  return facts.thoughtUnsaid ? `${thought}, not reported on ${facts.thoughtUnsaid} of ${calls} calls` : thought;
}

/** The receipt's speed line: "First word 1.8 s · 82% reused", the parts a turn recorded, or null when it recorded neither. "Reused" is what the model already had from earlier in the
 *  conversation (the cache): the words the trace and the usage page keep for it. */
export function speedWord(facts: Facts): string | null {
  const parts = [
    facts.firstWordMs === null ? null : `First word ${(facts.firstWordMs / 1000).toFixed(1)} s`,
    facts.read > 0 ? `${Math.round((100 * facts.cached) / facts.read)}% reused` : null,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : null;
}

/** "usage not reported", or "usage not reported on 2 of 5 calls": which of the turn's model calls the provider said nothing of, so its tokens, cache share and cost are of the others. Null when every call reported. */
export function usageWord(facts: Pick<Facts, "modelCalls" | "unreported">): string | null {
  if (!facts.unreported) return null;
  return facts.unreported >= facts.modelCalls ? "usage not reported" : `usage not reported on ${facts.unreported} of ${facts.modelCalls} calls`;
}

/** Tools the gateway performs against the web: a call that ran left this machine, though it names no plugin host. */
const WEB = new Set(["web_fetch", "web_search"]);

/** The built-in tool that reads from a vendor (mail, calendar) through hostd. It reaches a host and records none, so it is never counted as staying. */
const CONNECTOR = "connector_api";

const added = (list: string[], name: string) => { if (!list.includes(name)) list.push(name); };

/** What the web part of `left` is called to the owner: the pages it read by host, else "a web page" when it read one that kept no address, else "a web search". */
export function webNames(facts: Pick<Facts, "pages" | "fetched">): string[] {
  return facts.pages.length ? facts.pages : [facts.fetched ? "a web page" : "a web search"];
}

/** The host of a page a `web_fetch` read, from the call's own arguments; the argument's own text when it is not an address, and "" when the call kept none. */
export function pageHost(row: { input?: unknown; input_summary?: string }): string {
  const input = row.input as { url?: unknown } | string | null | undefined;
  const url = typeof input === "string" ? input : typeof input?.url === "string" ? input.url : (row.input_summary ?? "");
  try {
    return new URL(url).host || url;
  } catch {
    return url.replace(/^https?:\/\//, "").split(/[/?#\s]/)[0] ?? "";
  }
}

/** A `model_skip` row of a member the chain SENT THE PROMPT TO and that failed (`status` is `SENT_STATUS`, `core/types.py`), against `skipped` for one it passed over without asking. The prompt left
 *  for that member's endpoint whatever came of the call, so it is a call for the receipt: a cloud member that failed is Left, though a local one then answered or nobody did. */
function sentAndFailed(row: Row): boolean {
  return row.kind === "model_skip" && row.status === "failed";
}

/** The endpoint a model call counts for, or null when it counts for none. THE CONTROL PLANE'S OWN LOCAL THINKING (a recall, a summary: `overhead`) is not an endpoint the turn
 *  answered on, so it does not say "Stayed" beside a model that was asked and failed: that was a failed turn reading "Left: the router, Stayed: ollama". A side call that left
 *  (the critic on a cloud model) still says Left.
 *  A `refused` ROW IS THE TURN'S OWN ENDING (`AgentLoop._terminal`), NOT A CALL, and it has two writers. The fit check writes it before anything is sent: the row names
 *  who would have been asked, and Left is where a call could have gone. The daemon check writes it after a call the local daemon answered from a request it cut: that
 *  call was sent and has its own row just before this one, which counts the endpoint. So a refused row adds none, and the call it follows is never missed. */
function endpointOf(row: Row): { slug: string; local: boolean | undefined } | null {
  if (!row.provider && !row.local) return null;
  if (row.status === "refused" || (!stayed(row) && neverLeft(row))) return null;
  if (sideCallLabel(row) && stayed(row)) return null;
  return row.provider ? { slug: row.provider, local: row.local } : null;
}

/** A model call's endpoint, once, and what it cost. WHERE IT RAN IS ONLY WHAT THE CALL RECORDED: one that left makes the endpoint Left, and one that recorded nothing
 *  is neither Left nor Stayed (it is counted in `unsaid`). A later call of the same endpoint can only move it towards Left. */
function modelCall(out: Facts, row: Row): void {
  out.cost += Number(row.cost || 0);
  const why = noPrice(row);
  if (why) out.unpriced += 1;
  if (why === "unsaid") out.unpricedUnsaid += 1;
  const at = endpointOf(row);
  if (!at) {
    /* A SIDE CALL THAT STAYED (the safety check, the page reader) is named by its job, with its model beside it: never as the chat's endpoint. */
    const side = row.kind === "model_call" && stayed(row) ? sideCallLabel(row) : null;
    if (side && row.provider && !out.thinking.some((t) => t.slug === row.provider && t.says === side)) {
      out.thinking.push({ slug: row.provider, says: side, model: row.model ?? null });
    }
    return;
  }
  /* AN ENDPOINT ONLY A SIDE CALL REACHED (the safety check on a cloud model) is marked, so it is not read as where the chat ran. */
  const side = Boolean(sideCallLabel(row));
  const unsaid = at.local == null;
  if (unsaid) out.unsaid += 1;
  if (row.model) out.models[at.slug] = row.model;
  const seen = out.endpoints.find((e) => e.slug === at.slug);
  if (seen && !side) seen.side = undefined;
  if (!seen) {
    out.endpoints.push({ slug: at.slug, left: at.local === false, ...(unsaid ? { unsaid: true } : {}), ...(side ? { side: true } : {}) });
  } else if (at.local === false) {
    seen.left = true;
    seen.unsaid = undefined;
  } else if (unsaid && !seen.left) {
    seen.unsaid = true;
  }
}

/** Where a call that RAN could have gone. A call held on a card, refused, stepped over or that never started reached nothing, so it names no host and a web call among them searched and fetched nothing. */
function reached(out: Facts, row: Row): void {
  if (isWait(row) || isRefusal(row) || isLoaded(row) || neverStarted(row)) return;
  if (row.tool && WEB.has(row.tool)) {
    added(out.left, "web");
    if (row.tool === "web_search") out.searched = true;
    else {
      out.fetched = true;
      const page = pageHost(row);
      if (page) added(out.pages, page);
    }
  }
  else if (row.hosts) {
    if (row.hosts.length) row.hosts.forEach((host) => added(out.left, host));
    else added(out.stayed, pluginOf(row.tool) ?? row.tool ?? "");
  } else if (pluginOf(row.tool) || row.tool === CONNECTOR) out.unrecorded += 1;
}

const SPAWN = "spawn";

/** Whether a `spawn` call's answer names a task it started: `{"subagent": "<trace id>", ...}`, against `{"error": ...}` for one the room refused. */
function startedATask(says: string | undefined): boolean {
  try {
    const answer: unknown = JSON.parse(says || "");
    return typeof answer === "object" && answer !== null && typeof (answer as { subagent?: unknown }).subagent === "string"
      && Boolean((answer as { subagent: string }).subagent);
  } catch {
    return false;
  }
}

/** How many tasks a `spawn` call started that are not over. A card it stopped on, or a call refused, started none. A stored row counts them (`unfinished`, 0 for
 *  none); a row only watched has no count, so a spawn whose answer names a task is one task nobody has seen end. */
export function openTasks(row: Row): number {
  if (row.kind !== "tool_call" || row.tool !== SPAWN || isHeldCall(row) || isRefusal(row)) return 0;
  if (typeof row.unfinished === "number") return row.unfinished;
  return startedATask(row.says) ? 1 : 0;
}

/** Where a turn's model calls ran, by `core/util/stayed.py`'s rule: true only when EVERY call recorded that it stayed, false when one recorded that it left, and undefined while none has
 *  been recorded and whenever one call recorded nothing (an older row, a call with no client behind it): unsaid is never Local and is not asserted Cloud either. Never the provider's name. */
export function ranHere(rows: readonly Row[]): boolean | undefined {
  const calls: Row[] = [];
  for (const row of rows) {
    if (row.kind === "model_call" || sentAndFailed(row)) calls.push(row);
    for (const call of row.kind === "tool_call" ? row.reach ?? [] : []) if (call.kind === "model_call" || sentAndFailed(call)) calls.push(call);
  }
  const placed = calls.map(endpointOf).filter((at) => at !== null);
  if (!placed.length) return undefined;
  if (placed.some((at) => at.local === false)) return false;
  return placed.every((at) => at.local === true) ? true : undefined;
}

/** The price a receipt draws for a turn: "local" only when a model answered, none of it left, AND nothing it started is still going (a task that outlives the turn can still go to
 *  the cloud, and a local figure over it would be the receipt saying it stayed); "not priced" when its calls recorded no price (`noPrice`), with the priced calls' dollars beside it
 *  when some were priced, never a $0 for calls nobody priced; otherwise dollars in the caller's own spelling, or null with no cost and no model call to draw one for. */
export function priceWord(facts: Facts, money: (usd: number) => string): string | null {
  if (facts.open === 0 && facts.endpoints.length && facts.endpoints.every((e) => !e.left && !e.unsaid)) return "local";
  if (facts.unpriced) return facts.cost ? `${money(facts.cost)}, ${facts.unpriced} call${facts.unpriced === 1 ? "" : "s"} ${NOT_PRICED}` : NOT_PRICED;
  return facts.cost || (facts.open === 0 && facts.endpoints.length) ? money(facts.cost) : null;
}

/** The rows a turn this tab watched, with what the stored thread says of each of its `spawn` calls laid over them: the tasks' calls (`reach`) and how many are not
 *  over (`unfinished`), which no frame carries. Matched by the call's span; a call the stored thread has not read yet, or whose stored line carries no count, keeps
 *  the row as watched. The rows are otherwise untouched, so a watched turn never rewords itself except on the facts only the stored read has. */
export function withStoredReach<T extends Row>(rows: readonly T[], stored: readonly Row[] | undefined): readonly T[] {
  if (!stored?.length) return rows;
  const counted = new Map<string, Row>();
  for (const line of stored) {
    if (line.kind === "tool_call" && line.tool === SPAWN && !isHeldCall(line) && typeof line.unfinished === "number" && line.span_id) counted.set(line.span_id, line);
  }
  if (!counted.size) return rows;
  let changed = false;
  const laid = rows.map((row) => {
    const line = row.kind === "tool_call" && row.tool === SPAWN && !isHeldCall(row) && row.span_id ? counted.get(row.span_id) : undefined;
    if (!line) return row;
    changed = true;
    return { ...row, unfinished: line.unfinished, ...(line.reach ? { reach: line.reach } : {}) };
  });
  return changed ? laid : rows;
}

/** `pending` is how many cards are waiting now, when the caller knows (a live turn's `approvals`); otherwise a held call nobody
 *  has decided is waiting only when the caller says the turn is (`waitingNow`). */
export function receiptOf(rows: readonly Row[], model: string | null, pending: number | null,
                          waitingNow: boolean): Facts {
  const calls = rows.filter((row) => row.kind === "tool_call" && !isLoaded(row));      // a call that only loaded its tool is not one the turn made
  const last = new Map<string, number>();
  calls.forEach((row, i) => { if (row.span_id) last.set(row.span_id, i); });
  const out: Facts = { model, calls: 0, asked: 0, waiting: 0, refused: 0, left: [], pages: [], fetched: false, searched: false, stayed: [], unrecorded: 0, passedOver: [], endpoints: [], models: {}, unsaid: 0, thinking: [], cost: 0, unpriced: 0, unpricedUnsaid: 0, firstWordMs: null, read: 0, cached: 0, modelCalls: 0, unreported: 0, written: 0, thought: 0, thoughtSaid: 0, thoughtUnsaid: 0, open: 0 };
  let undecided = 0;
  calls.forEach((row, i) => {
    out.cost += Number(row.cost || 0);
    out.open += openTasks(row);
    const held = isHeldCall(row);
    // A held call that ran later is one call: the pause is the card it stopped on, the later row is the call itself.
    if (held && row.span_id && (last.get(row.span_id) ?? i) > i) { out.asked += 1; return; }
    out.calls += 1;
    if (held) {
      if (row.decision) out.asked += 1; else undecided += 1;
    } else if (isRefusal(row)) {
      out.refused += 1;
    } else {
      reached(out, row);
    }
  });
  out.waiting = pending ?? (waitingNow ? undecided : 0);
  out.asked += undecided - Math.min(undecided, out.waiting);
  for (const row of rows) {
    if (row.kind === "model_call" || sentAndFailed(row)) modelCall(out, row);
    // The turn's own calls only: a recall or a reviewer (`overhead`) is not what the owner waited on or what the answer read, and a closing row or a pause made no call.
    if (madeCall(row) && !row.overhead) {
      out.modelCalls += 1;
      if (usageMissing(row)) out.unreported += 1;
      else {
        out.written += Number(row.tokens_out || 0);
        const thought = thoughtOf(row);
        if (typeof thought === "number") { out.thought += thought; out.thoughtSaid += 1; } else if (thought === null) out.thoughtUnsaid += 1;
      }
      out.read += Number(row.tokens_in || 0) + Number(row.cache_read || 0);
      out.cached += Number(row.cache_read || 0);
      out.firstWordMs ??= firstWord(row);
    }
  }
  out.context = contextOf(rows);
  if (rows.some((row) => row.kind === "model_call" && !row.overhead)) {
    for (const row of rows) if (row.kind === "model_skip" && row.model) added(out.passedOver, row.model);
  }
  /* AND WHAT ITS BACKGROUND TASKS DID, last: the turn's own calls come first in Left, Stayed and the endpoints. */
  for (const row of rows) {
    for (const call of row.kind === "tool_call" ? row.reach ?? [] : []) {
      if (call.kind === "model_call" || sentAndFailed(call)) modelCall(out, call);
      else if (call.kind === "tool_call") reached(out, call);
    }
  }
  return out;
}
