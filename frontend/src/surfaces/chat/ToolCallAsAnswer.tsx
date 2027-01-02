/* A MODEL'S ANSWER THAT IS A TOOL CALL WRITTEN OUT AS TEXT, in a turn that made no call: a small model told to use a tool sometimes prints `{"name": "list_directory", "arguments": {...}}`
 * as its reply and stops. Nothing ran, so the owner reads a failed tool call, not an answer: the tool it meant is named, the raw text is one tap away, and nothing is drawn as a
 * reply. The rule is plain text and counts, never a model's judgement. The WHOLE answer (a fenced block around it allowed) is one JSON object, or a list of them,
 * that names a tool this product has and gives its arguments as an object (or a JSON string of one), and the turn holds no tool call of any kind (the same count `NoToolRan` uses).
 *
 * A JSON ANSWER THE OWNER ASKED FOR STAYS AN ANSWER: `{"name": "email", "input": "text"}` for a form field, or `{"name": "get_weather", "arguments": {"city": "Paris"}}` as an example call, name
 * no tool this turn had, so they are drawn as the reply. A name is a tool when the turn was OFFERED it (`GET /tools?trace=`: the built-ins and the plugins' tools by wire name, as the turn
 * was offered them: a memory turn holds two readers, a turn sent without a plugin none of its tools, and a plugin installed or removed since is not read into it), by its wire name or its bare one.
 * A run from before the turn's list was stored answers the plugins installed NOW (`plugins_from: "installed_fallback"`), which is not what that turn was offered: its plugin tools are the ones
 * the conversation has called, and its built-ins are the turn's own. A prefix is no proof: `mcp__gmail__search` for a plugin that is not installed is an example. A reply with no trace to
 * ask about is held to every tool the product has, and the tools the conversation has called.
 *
 * A call in `<tool_call>` tags never reaches here: the server takes it out of the answer and names it in the answer's opening notice (`core/runs/markup.py`), and the raw reply
 * stays on the model call's row for the turn's details.
 */
import { useEffect, useState, type ReactNode } from "react";

import type { CallOutcome, SpanFrame, TraceStep } from "../../contract/wire";
import { api } from "../../kernel/lib/api";
import { isLoaded } from "../../kernel/lib/loadedCall";
import { Fold } from "../../kernel/ui/kit";

/** The names the reply writes as calls, when the whole reply is one call or a list of them whose arguments are objects; else null. */
function writtenCalls(answer: string | null | undefined): string[] | null {
  let text = String(answer ?? "").trim();
  const fenced = /^```[\w-]*\s*([\s\S]*?)\s*```$/.exec(text);
  if (fenced) text = fenced[1]!.trim();
  if (!text.startsWith("{") && !text.startsWith("[")) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return null;
  }
  const calls = Array.isArray(parsed) ? parsed : [parsed];
  const names = calls.map((call) => {
    const one = (call ?? {}) as { name?: unknown; tool?: unknown; function?: { name?: unknown }; arguments?: unknown; parameters?: unknown; input?: unknown };
    const name = one.name ?? one.tool ?? one.function?.name;
    return typeof name === "string" && name && isObject(one.arguments ?? one.parameters ?? one.input) ? name : null;
  });
  return names.length > 0 && names.every((name) => name !== null) ? (names as string[]) : null;
}

/** An arguments value that is an object, or a string holding the JSON of one (OpenAI writes it so). */
function isObject(value: unknown): boolean {
  if (typeof value === "string") {
    try {
      return isObject(JSON.parse(value) as unknown);
    } catch {
      return false;
    }
  }
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Is this name one of the `known` tools: by its wire name, or by the bare name after `mcp__<plugin>__`. */
function isATool(name: string, known: ReadonlySet<string>): boolean {
  return known.has(name) || [...known].some((tool) => tool.endsWith(`__${name}`));
}

/** Does the whole reply look like a call, whatever tools exist (the shape alone, which costs no read)? */
export const looksLikeACall = (answer: string | null | undefined): boolean => writtenCalls(answer) !== null;

type Row = { kind?: string; tool?: string; status?: string | null; outcome?: CallOutcome };

/** The tool the reply wrote out instead of calling, when this turn's rows hold no call at all and `known` says it is one; else null. */
export function failedToolCall(answer: string | null | undefined, rows: readonly (SpanFrame | TraceStep)[] | undefined, known: ReadonlySet<string>): string | null {
  if (((rows ?? []) as Row[]).some((row) => row.kind === "tool_call" && !isLoaded(row))) return null;
  const names = writtenCalls(answer);
  return names && names.every((name) => isATool(name, known)) ? names[0]! : null;
}

/** The tools a conversation has called, by the name each row recorded. */
export function toolsCalled(...lists: (readonly (SpanFrame | TraceStep)[] | undefined)[]): Set<string> {
  const out = new Set<string>();
  for (const rows of lists) for (const row of (rows ?? []) as Row[]) if (row.kind === "tool_call" && row.tool) out.add(row.tool);
  return out;
}

/** What `GET /tools[?trace=]` answers (`core/api/v1/ops.py`). `plugins_from` says whose list `plugins` is: the `turn`'s own, the `installed` set (no trace asked), or `installed_fallback` (a trace whose run
 *  stored no list: the installed set now, which that turn was not necessarily offered). */
type Offered = { builtin?: string[]; plugins?: string[]; plugins_from?: "turn" | "installed" | "installed_fallback" };

/** The names a reply is held to. The turn's own list is read as it stands; a read with no trace is every tool there is and the tools the conversation has called; a turn with no stored list is its
 *  built-ins and the plugin tools the conversation has called, never the installed set (a plugin added since would make an example a failed call, one removed since a failed call an answer). */
export function knownTools(got: Offered, traceId: string, called: ReadonlySet<string>): Set<string> {
  const builtin = got.builtin ?? [], plugins = got.plugins ?? [];
  if (!traceId) return new Set([...builtin, ...plugins, ...called]);
  if (got.plugins_from === "installed_fallback") return new Set([...builtin, ...[...called].filter((name) => name.startsWith("mcp__"))]);
  return new Set([...builtin, ...plugins]);
}

/* ONE READ OF THE OFFERED NAMES PER TURN, per page load, asked only when a reply has the shape of a call. A turn with no trace asks for every tool there is. A read that fails is no names:
 * the reply stays an answer. */
const asked = new Map<string, Promise<Offered>>();
const read = new Map<string, Offered>();
function offeredTools(trace: string): Promise<Offered> {
  let answer = asked.get(trace);
  if (!answer) {
    answer = api<Offered>(trace ? `/tools?trace=${encodeURIComponent(trace)}` : "/tools")
      .then((got) => { read.set(trace, got); return got; })
      .catch(() => { asked.delete(trace); return {}; });
    asked.set(trace, answer);
  }
  return answer;
}

/* NOTHING IS DRAWN FOR A CALL-SHAPED REPLY UNTIL THE READ HAS ANSWERED: drawn as the reply first, a failed call would flip into place once the names came, under the owner's eyes. */
function Checked({ text, rows, called, traceId, children }: { text: string; rows: readonly (SpanFrame | TraceStep)[] | undefined; called: ReadonlySet<string>; traceId: string; children: ReactNode }) {
  const [offered, setOffered] = useState<Offered | null>(read.get(traceId) ?? null);
  useEffect(() => {
    let live = true;
    setOffered(read.get(traceId) ?? null);                     // another turn's names are not this one's while its own are read
    void offeredTools(traceId).then((got) => { if (live) setOffered(got); });
    return () => { live = false; };
  }, [traceId]);
  if (offered === null) return null;
  const tool = failedToolCall(text, rows, knownTools(offered, traceId, called));
  return tool ? <FailedToolCall tool={tool} text={text} /> : <>{children}</>;
}

/** The reply, or a failed tool call in its place when the reply is a call written out. `traceId` is the turn's, whose offered tools the name is checked against; `called` is the tools the
 *  conversation has called, which stand in for it when the turn has no trace. */
export function AnswerOrFailedCall({ text, rows, called, traceId, children }: {
  text: string | null | undefined; rows: readonly (SpanFrame | TraceStep)[] | undefined; called: ReadonlySet<string>; traceId?: string | null; children: ReactNode;
}) {
  return looksLikeACall(text) ? <Checked text={text!} rows={rows} called={called} traceId={traceId ?? ""}>{children}</Checked> : <>{children}</>;
}

export function FailedToolCall({ tool, text }: { tool: string; text: string }) {
  return (
    <div data-testid="failed-tool-call" role="note" className="text-body text-fg">
      <p className="m-0">The model tried to use the tool <b className="font-semibold">{tool}</b> but wrote the call out as text instead of making it, so nothing ran.</p>
      <Fold label="What it wrote" className="mt-1 text-meta text-fg-dim">
        <pre className="m-0 mt-1.5 overflow-x-auto whitespace-pre-wrap rounded-in bg-surface-2 p-2.5 font-mono text-meta text-fg-dim">{text}</pre>
      </Fold>
    </div>
  );
}
