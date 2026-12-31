/* THE RECEIPT'S CONTEXT LINE: how full the window was on the turn's last call, how many times the prefix was rebuilt on purpose (a pass: the call carries its record), and how many
 * times a call lost most of the cache the call before it read with no pass to explain it and not much time gone.
 * Pure: rows in, figures out. A figure the rows do not carry is absent, never zero: a turn stored before a call recorded its window draws no line, and a provider that reports no cache
 * has no misses to count. A call whose provider sent no usage (`usageMissing`) is not a call that read nothing: it is left out of every count of the provider's.
 *
 * THE SHARE IS OPENASSIST'S OWN MEASURE OF THE REQUEST (`timings.context_size`), the number its compaction trigger reads, so the line and the trigger never disagree. The provider's count
 * of the same call is what it billed, said beside it when it differs (`billedWord`): a gateway that adds its own agent's steps can count several times the tokens of one request, and the
 * share drawn from that read 100% while no pass ran. A row that filed no measure (a server before the field) is read by the provider's count, as before.
 */
type Row = {
  kind?: string; overhead?: boolean; tokens_in?: number; cache_read?: number; ts?: number; latency_ms?: number;
  timings?: string | { ttft_ms?: number; context_window?: number; context_size?: number; context_tokens?: Record<string, number>; context_assumed?: true; usage_reported?: false } | null;
  compaction?: Record<string, unknown>;
};

/** `assumed`: no window was known for the model, so `percent` is a share of the fallback size and is never drawn. `billed`: the provider's count of the last call, present only when it
 *  reported one that is not the size the share is of. `tokens` is the request's size, present with either: two figures that differ are each said with what it counts. */
export type ContextFacts = { percent: number; rebuilds: number; misses: number; billed?: number; assumed?: boolean; tokens?: number;
  /** That call's request by section (`timings.context_tokens`, `core/agent/context/sections.py`), as the loop estimated it; absent on a call that filed none. */
  sent?: Record<string, number> };

/** A cold call this soon after the one before it is a loss; later, the provider's cache has expired on its own clock (five minutes). */
const QUIET_MS = 5 * 60_000;

type Timings = Exclude<Row["timings"], string | null | undefined>;

function timingsOf(row: Row): Timings | null {
  try {
    const timings: unknown = typeof row.timings === "string" ? JSON.parse(row.timings) : row.timings;
    return timings && typeof timings === "object" ? (timings as Timings) : null;
  } catch {
    return null;
  }
}

/** The window a call recorded, and whether the server only assumed it (`timings.context_assumed`: no window was known, and the figure is the one compaction falls back to). */
function windowOf(row: Row): { window: number; assumed: boolean } | null {
  const timings = timingsOf(row);
  return typeof timings?.context_window === "number" && timings.context_window > 0 ? { window: timings.context_window, assumed: timings.context_assumed === true } : null;
}

/** What the provider counted for a call: its fresh and cached input together. */
const counted = (row: Row) => Number(row.tokens_in || 0) + Number(row.cache_read || 0);

/** The size of a call's request: the one the trigger read when the call filed it, else the provider's count, else nothing (a call that reported no usage and filed no size). */
function sizeOf(row: Row): number | null {
  const filed = timingsOf(row)?.context_size;
  if (typeof filed === "number" && filed > 0) return filed;
  return usageMissing(row) ? null : counted(row);
}

const rebuilt = (row: Row) => typeof row.compaction?.outcome === "string";

/** Whether a model call's provider sent no usage: the server's exact claim (`timings.usage_reported: false`, `core/inference/model.py`) and nothing guessed from zeros, so a row stored before
 *  the flag is read as it always was. Such a call has no tokens, cost or cache figures to count, and counting its zeros would call it a cold read. */
export function usageMissing(row: { kind?: string; timings?: unknown }): boolean {
  if (row.kind !== "model_call") return false;
  try {
    const timings = typeof row.timings === "string" ? JSON.parse(row.timings) : row.timings;
    return (timings as { usage_reported?: unknown } | null)?.usage_reported === false;
  } catch {
    return false;
  }
}

export function contextOf(rows: readonly Row[]): ContextFacts | null {
  const own = rows.filter((row) => row.kind === "model_call" && !row.overhead);
  /* THE SHARE IS THE LAST CALL WITH A SIZE: a silent one that filed the trigger's measure has one, and one that filed none and reported nothing read something nobody knows. */
  const last = own.filter((row) => sizeOf(row) !== null).at(-1);
  const found = last ? windowOf(last) : null;
  const size = last ? sizeOf(last) : null;
  if (!last || !found || size === null) return null;
  /* ONLY THE CALLS THAT REPORTED are the provider's: a miss is a loss between two that did. */
  const calls = own.filter((row) => !usageMissing(row));
  let misses = 0;
  calls.forEach((row, i) => {
    const before = calls[i - 1];
    if (!before || rebuilt(row)) return;
    const had = Number(before.cache_read || 0);
    const began = Number(row.ts || 0) - Number(row.latency_ms || 0);
    if (had > 0 && Number(row.cache_read || 0) < had / 2 && began - Number(before.ts || 0) < QUIET_MS) misses += 1;
  });
  const billed = usageMissing(last) ? size : counted(last);
  const sent = timingsOf(last)?.context_tokens;
  return { ...(sent && typeof sent === "object" ? { sent } : {}), percent: Math.min(100, Math.round((100 * size) / found.window)), rebuilds: calls.filter(rebuilt).length, misses,
           ...(billed !== size ? { billed } : {}), ...(found.assumed || billed !== size ? { tokens: size } : {}), ...(found.assumed ? { assumed: true } : {}) };
}

/** "Context 54% · 1 rebuild · 2 cache misses": the share always, the rest only when there is some. A window nobody knew is said as the request's tokens and that the window is not known:
 *  a share of a size the model may not have would read 100% on a chat that has hardly begun. */
export function contextWord(facts: ContextFacts | null): string | null {
  if (!facts) return null;
  return [
    facts.assumed ? `Context ${(facts.tokens ?? 0).toLocaleString()} tokens, window not known`
      : facts.tokens !== undefined ? `Context ${facts.percent}% (${facts.tokens.toLocaleString()} tokens sent)` : `Context ${facts.percent}%`,
    facts.rebuilds ? `${facts.rebuilds} rebuild${facts.rebuilds === 1 ? "" : "s"}` : "",
    facts.misses ? `${facts.misses} cache miss${facts.misses === 1 ? "" : "es"}` : "",
  ].filter(Boolean).join(" · ");
}

/** "211,923 billed by the provider": what the provider counted for the call the share is of, when that is not the request's own size; null when it is, or when it reported nothing. */
export function billedWord(facts: ContextFacts | null): string | null {
  return facts?.billed === undefined ? null : `${facts.billed.toLocaleString()} billed by the provider`;
}

/** Each section in the owner's words, in the order a request is built. */
const SENT_WORDS: [string, string][] = [["persona", "persona"], ["memory", "memory"], ["system", "instructions"], ["history", "the chat so far"], ["results", "tool results"],
  ["schemas", "tool list"]];

/** "What was sent: persona about 812 tokens · tool list about 1,904 tokens": the last call's request by section, an empty one left out; null when the call filed none. */
export function sentWord(facts: ContextFacts | null): string | null {
  const sent = facts?.sent ?? {};
  const parts = SENT_WORDS.filter(([key]) => (sent[key] ?? 0) > 0).map(([key, word]) => `${word} about ${(sent[key] ?? 0).toLocaleString()} tokens`);
  return parts.length ? `What was sent: ${parts.join(" · ")}` : null;
}
