/* The Overview's reads, as the server sends them, for the rooms the page has to draw: idle, a night of jobs, three chats with one held call, a busy day of twelve rooms, and one run replayed.
 * Every time is relative to `now`, so a page drawn at any hour reads the same. Shared by the component tests and the browser journey, which serves these as `GET /overview/live`. */
import type { OverviewCard, OverviewCrossed, OverviewDayRun, OverviewDecided, OverviewFlying, OverviewLive, OverviewPlugin, OverviewRun, OverviewSpan } from "../src/contract/wire";

export const MIN = 60_000;
export const HOUR = 60 * MIN;
/** The fixed clock the component tests use. */
export const NOW = 1_800_000_000_000;

export const FACTS = {
  runs: 0, model_calls: 0, tool_calls: 0, allowed: 0, held: 0, approved: 0, denied: 0, tokens_in: 0, tokens_out: 0, cache_read: 0, cache_write: 0, cache_pct: null, hosts: 0,
  last_run_ts: null, reached: [], reached_partial: false, today: { runs: 0, refused: 0 }, today_runs: [],
};

/** The runs of the day that ended before the strip's stretch: `n` of them, newest first, each a quarter hour apart from `NOW - 2 h`. */
export const earlierRuns = (n: number, now: number = NOW): OverviewDayRun[] =>
  Array.from({ length: n }, (_, i) => ({ trace_id: `e${i + 1}`, title: `Earlier run ${i + 1}`, state: "ok", started_ts: now - 2 * HOUR - i * 15 * MIN, ended_ts: now - 2 * HOUR - i * 15 * MIN + 40_000 }));

export const bare = (now: number = NOW): OverviewLive => ({
  now, cursor: 0, since: null, trace: null, window_ms: HOUR, span_cap: 500, audit_partial: false, tree_partial: false, runs: [], spans: [], needs: [], facts: FACTS,
  skips: [], decided: [], spend: { spent: 0, hint_ceiling: null, since: now - 8 * HOUR }, providers: [], plugins: [], hosts: [], flying: [], rooms_read: true,
  egress_read: true, forwards_read: true, unwitnessed: [], between_calls: [], wall_marks: { sentinel: [], smokescreen: [] }, next_job: null,
});

let ids = 0;
export const resetIds = (): void => { ids = 0; };

export const span = (over: Partial<OverviewSpan> = {}): OverviewSpan => ({
  id: ++ids, trace_id: "t1", span_id: `s${ids}`, parent_id: null, ts: NOW - 60_000, kind: "tool_call", provider: null, model: null, tool: "mcp__gmail__search_threads", origin: "gmail",
  tokens_in: 0, tokens_out: 0, cache_read: 0, cache_write: 0, latency_ms: 420, status: "ok", came_to: "ran", verdict: "allowed", purpose: null, rule: "plugin-read", host: null, plain: null,
  cost: null, reason: null, sentinel_at: null, sentinel_us: null, ticket: null, outcome: null, not_run: null, crossed: null, key: null, ...over,
});

export const crossed = (host: string, at: number, over: Partial<OverviewCrossed> = {}): OverviewCrossed => ({
  host, allowed: true, reason: "", error: "", bytes_in: 12_400, bytes_out: 800, opened_ms: at, closed_ms: at + 600, outlived: false, ...over,
});

export const run = (over: Partial<OverviewRun> = {}): OverviewRun => ({
  trace_id: "t1", title: "Check my mail", status: "ok", model: "anthropic/claude-sonnet", source: "chat", state: "ok", live: false, started_ts: NOW - 120_000, ended_ts: NOW - 30_000,
  depth: 0, parent_trace_id: null, parent_span_id: null, ...over,
});

export const plugin = (name: string, over: Partial<OverviewPlugin> = {}): OverviewPlugin => ({
  name, title: name, installed: true, live: false, busy: false, up_s: null, hosts: [`api.${name}.example`], secrets: [`${name.toUpperCase()}_TOKEN`], lan: [], trace: null, ...over,
});

export const lan = (host: string, address: string): OverviewPlugin["lan"][number] => ({ host, address, port: 443, scheme: "https", tls: "leaf", pin: "ab".repeat(32) });

export const flying = (trace: string, over: Partial<OverviewFlying> = {}): OverviewFlying => ({ trace_id: trace, last: "delta", model: "claude-sonnet", tool: null, plugin: null, tool_span: null, tool_ts: null, ...over });

export const card = (id: number, over: Partial<OverviewCard> = {}): OverviewCard => ({
  id, trace_id: "t1", span_id: "held1", tool: "mcp__gmail__create_draft", plugin: "gmail", rule: "plugin-ask", kind: "plugin_tool", sentence: "Save a draft in Gmail to Marco",
  plain: "", requested_at: NOW - 20_000, run_title: null, parent_trace_id: null, ...over,
});

export const decided = (over: Partial<OverviewDecided> = {}): OverviewDecided => ({
  id: 1, trace_id: "t1", span_id: "held0", tool: "mcp__gmail__create_draft", origin: "gmail", rule: "plugin-ask", requested_at: NOW - 70_000, decided_at: NOW - 64_000, decision: "approved", wait_ms: 6_000, ...over,
});

const PROVIDERS = [
  { slug: "freellm", name: "FreeLLMAPI", in_chain: true, calls: 6 }, { slug: "claude", name: "Claude", in_chain: true, calls: 3 }, { slug: "ollama", name: "Ollama", in_chain: true, calls: 1 },
];

/** Nothing running: the day's last marks sit dim on the walls, the Today line says the day, no card waits. */
export function idle(now: number = NOW): OverviewLive {
  resetIds();
  const sentinel = [
    span({ trace_id: "d1", ts: now - 5 * HOUR, tool: "mcp__gmail__search_threads", origin: "gmail", sentinel_at: now - 5 * HOUR - 400, ticket: true, outcome: "runner-exec", crossed: [crossed("gmail.googleapis.com", now - 5 * HOUR - 300)] }),
    span({ trace_id: "d1", ts: now - 5 * HOUR + 4_000, tool: "mcp__ledger__get_income", origin: "ledger", sentinel_at: now - 5 * HOUR + 3_600, ticket: true, outcome: "runner-exec", crossed: [crossed("ledger.lan", now - 5 * HOUR + 3_700)] }),
    span({ trace_id: "d1", ts: now - 5 * HOUR + 9_000, tool: "web_search", origin: "edge", host: "search.brave.com", sentinel_at: now - 5 * HOUR + 8_500, outcome: "broker-fetched" }),
    span({ trace_id: "d1", ts: now - 5 * HOUR + 12_000, tool: "web_fetch", origin: "edge", verdict: "denied", status: "denied", rule: "private-data", plain: "That page’s address would carry something private.", sentinel_at: now - 5 * HOUR + 11_900 }),
    span({ trace_id: "d1", ts: now - 5 * HOUR + 30_000, tool: "memory_search", origin: "built-in", sentinel_at: now - 5 * HOUR + 29_900, rule: "allowed" }),
  ];
  return {
    ...bare(now), cursor: 40, wall_marks: { sentinel, smokescreen: [
      { host: "gmail.googleapis.com", allowed: true, reason: "", error: "", bytes_in: 12_400, bytes_out: 800, opened_ms: now - 5 * HOUR - 300, closed_ms: now - 5 * HOUR + 300, outlived: false, room: "r-gmail", plugin: "gmail", trace_id: "d1", span_id: sentinel[0]!.span_id, tool: "mcp__gmail__search_threads" },
      { host: "evil.example", allowed: false, reason: "host is not on the room’s list", error: "", bytes_in: null, bytes_out: null, opened_ms: now - 5 * HOUR + 6_000, closed_ms: now - 5 * HOUR + 6_010, outlived: false, room: "r-gmail", plugin: "gmail", trace_id: null, span_id: null, tool: null },
    ] },
    facts: { ...FACTS, today: { runs: 9, refused: 1 }, today_runs: earlierRuns(9, now), runs: 14, model_calls: 31, tool_calls: 52, allowed: 49, held: 0, approved: 2, denied: 3, tokens_in: 90_000, tokens_out: 12_000, cache_read: 200_000, cache_pct: 69, hosts: 5, last_run_ts: now - 5 * HOUR,
              reached: [
                { host: "gmail.googleapis.com", via: "room", name: "gmail", calls: 11, bytes_in: 140_000, bytes_out: 6_000 }, { host: "ledger.lan", via: "room", name: "ledger", calls: 2, bytes_in: 4_000, bytes_out: 300 },
                { host: "search.brave.com", via: "edge", name: "edge", calls: 4, bytes_in: null, bytes_out: null }] },
    spend: { spent: 0.41, hint_ceiling: 3, since: now - 8 * HOUR }, providers: PROVIDERS, next_job: { title: "Nightly check", at: now + 2 * HOUR },
    plugins: [plugin("gmail", { title: "Google Workspace", live: true, hosts: ["gmail.googleapis.com", "www.googleapis.com"], up_s: 600, secrets: ["GOOGLE_CLIENT_ID", "GOOGLE_REFRESH_TOKEN"] }),
              plugin("ledger", { title: "Ledger", hosts: [], lan: [lan("ledger.lan", "10.123.0.30")] }), plugin("github", { title: "GitHub", hosts: ["api.github.com"] }),
              plugin("homelab", { title: "Homelab Ops", hosts: [], lan: [lan("node1.lan", "10.123.0.10")] }), plugin("filesystem", { title: "Filesystem", hosts: [], secrets: [] })],
    hosts: [{ host: "gmail.googleapis.com", calls: 11, last_ms: now - 5 * HOUR, via: ["gmail"] }, { host: "ledger.lan", calls: 2, last_ms: now - 5 * HOUR, via: ["ledger"] }],
  };
}

/** Three chats and two jobs: one chat waits on a held call, one holds two readers, one is in a tool call at the Sentinel, one in a model call. */
export function multi(now: number = NOW): OverviewLive {
  resetIds();
  const jobs = run({ trace_id: "j1", title: "Inbox triage (every 30 min)", source: "schedule", state: "running", live: true, status: "running", started_ts: now - 40_000, ended_ts: null });
  const inbox = run({ trace_id: "r1", title: "Any emails worth replying to?", state: "running", live: true, status: "running", started_ts: now - 3 * MIN, ended_ts: null });
  const readerA = run({ trace_id: "r1a", title: "Gmail reader", source: "subagent", state: "ok", parent_trace_id: "r1", depth: 1, started_ts: now - 150_000, ended_ts: now - 120_000 });
  const readerB = run({ trace_id: "r1b", title: "Finance reader", source: "subagent", state: "running", live: true, status: "running", parent_trace_id: "r1", depth: 1, started_ts: now - 145_000, ended_ts: null });
  const homelab = run({ trace_id: "r3", title: "Is VM 101 stuck? Restart it if so.", state: "waiting", live: true, status: "needs_approval", started_ts: now - 100_000, ended_ts: null });
  const review = run({ trace_id: "r4", title: "Review the change in example/app", state: "running", live: true, status: "running", started_ts: now - 70_000, ended_ts: null });
  const curate = run({ trace_id: "j2", title: "Memory curate: merge duplicates", source: "schedule", state: "running", live: true, status: "running", started_ts: now - 20_000, ended_ts: null });
  const t = (ms: number): number => now - ms;
  const spans = [
    span({ trace_id: "r1", kind: "model_call", provider: "freellm", model: "auto · free", tool: null, origin: null, ts: t(170_000), latency_ms: 900, tokens_in: 3200, tokens_out: 300, cache_read: 2800, cost: 0, key: { gate: 200, status: "200", head_ms: 300, end_ms: 900 } }),
    span({ trace_id: "r1", ts: t(160_000), tool: "memory_search", origin: "built-in", sentinel_at: t(160_200), latency_ms: 120, rule: "allowed" }),
    span({ trace_id: "r1a", ts: t(140_000), tool: "mcp__gmail__search_threads", origin: "gmail", sentinel_at: t(141_500), latency_ms: 1400, ticket: true, outcome: "runner-exec", crossed: [crossed("gmail.googleapis.com", t(141_400))] }),
    span({ trace_id: "r1b", ts: t(100_000), tool: "mcp__ledger__get_income", origin: "ledger", sentinel_at: t(100_700), latency_ms: 600, ticket: true, outcome: "runner-exec", crossed: [crossed("ledger.lan", t(100_600), { bytes_in: 3200 })] }),
    span({ trace_id: "r1", ts: t(60_000), tool: "web_search", origin: "edge", sentinel_at: t(60_900), latency_ms: 900, host: "search.brave.com", outcome: "broker-fetched" }),
    span({ trace_id: "r3", ts: t(90_000), tool: "mcp__homelab__list_vms", origin: "homelab", sentinel_at: t(90_700), latency_ms: 700, ticket: true, outcome: "runner-exec", crossed: [crossed("10.123.0.10", t(90_600))] }),
    span({ trace_id: "r3", span_id: "held-vm", ts: t(30_000), tool: "mcp__homelab__restart_vm", origin: "homelab", verdict: "held", status: "needs_approval", rule: "what-asks-first", sentinel_at: t(30_000), latency_ms: 0 }),
    span({ trace_id: "r4", ts: t(40_000), tool: "mcp__github__get_pull", origin: "github", sentinel_at: t(40_800), latency_ms: 800, ticket: true, outcome: "runner-exec", crossed: [crossed("api.github.com", t(40_700))] }),
    span({ trace_id: "j1", ts: t(30_000), tool: "mcp__gmail__search_threads", origin: "gmail", sentinel_at: t(30_900), latency_ms: 900, ticket: true, outcome: "runner-exec", crossed: [crossed("gmail.googleapis.com", t(30_800))] }),
    span({ trace_id: "r1", ts: t(20_000), tool: "web_fetch", origin: "edge", verdict: "denied", status: "denied", rule: "private-data", plain: "That page’s address would carry something private.", sentinel_at: t(20_100), latency_ms: 0 }),
  ];
  return {
    ...bare(now), cursor: spans.length, runs: [jobs, inbox, readerA, readerB, homelab, review, curate], spans,
    needs: [card(9, { trace_id: "r3", span_id: "held-vm", tool: "mcp__homelab__restart_vm", plugin: "homelab", rule: "what-asks-first", sentence: "Restart VM 101 (web-app) on node1. It has been unresponsive for 12 min.", requested_at: t(30_000) })],
    flying: [flying("r4", { last: "tool_started", tool: "mcp__github__get_diff", plugin: "github", tool_span: "s-gd", tool_ts: t(3_000) }), flying("r1", { last: "delta", model: "auto · free" }), flying("j2", { last: "routed", model: "qwen 7B" })],
    decided: [decided({ trace_id: "r1", span_id: "held0", tool: "mcp__gmail__create_draft", requested_at: t(110_000), decided_at: t(103_800), wait_ms: 6_200 })],
    facts: { ...FACTS, today: { runs: 12, refused: 2 }, today_runs: [...[jobs, inbox, homelab, review, curate].map((r): OverviewDayRun => ({ trace_id: r.trace_id, title: r.title, state: r.state, started_ts: r.started_ts, ended_ts: r.ended_ts })), ...earlierRuns(7, now)], runs: 18, model_calls: 40, tool_calls: 62, allowed: 56, held: 1, approved: 3, denied: 5, tokens_in: 60_000, tokens_out: 8_000, cache_pct: 50, last_run_ts: t(40_000), hosts: 4,
             reached: [{ host: "gmail.googleapis.com", via: "room", name: "gmail", calls: 6, bytes_in: 40_000, bytes_out: 1_000 }] },
    providers: PROVIDERS, spend: { spent: 0.12, hint_ceiling: 3, since: now - 8 * HOUR }, next_job: { title: "Nightly check", at: now + 30_000 },
    plugins: [plugin("gmail", { title: "Google Workspace", live: true, hosts: ["gmail.googleapis.com"], up_s: 200 }), plugin("github", { title: "GitHub", live: true, busy: true, up_s: 60, hosts: ["api.github.com"] }),
              plugin("homelab", { title: "Homelab Ops", live: true, hosts: [], lan: [lan("node1.lan", "10.123.0.10")], up_s: 95 }), plugin("ledger", { title: "Ledger", live: true, hosts: [], lan: [lan("ledger.lan", "10.123.0.30")], up_s: 140 }),
              plugin("filesystem", { title: "Filesystem", hosts: [], secrets: [] })],
    hosts: [{ host: "gmail.googleapis.com", calls: 6, last_ms: t(30_800), via: ["gmail"] }, { host: "api.github.com", calls: 2, last_ms: t(40_700), via: ["github"] },
            { host: "10.123.0.10", calls: 2, last_ms: t(90_600), via: ["homelab"] }, { host: "ledger.lan", calls: 1, last_ms: t(100_600), via: ["ledger"] }],
  };
}

/** The twelve rooms a busy day touches, six runs, three of them waiting on you: past eight rooms the map folds the least recent into one row a group. */
export function busy(now: number = NOW): OverviewLive {
  resetIds();
  const base = multi(now);
  const rooms: [string, string, "public" | "lan" | "sealed"][] = [
    ["gmail", "Google Workspace", "public"], ["github", "GitHub", "public"], ["linear", "Linear", "public"], ["todoist", "Todoist", "public"], ["notion", "Notion", "public"], ["spotify", "Spotify", "public"],
    ["ledger", "Ledger", "lan"], ["homelab", "Homelab Ops", "lan"], ["ha", "Home Assistant", "lan"], ["immich", "Immich", "lan"], ["filesystem", "Filesystem", "sealed"], ["obsidian", "Obsidian vault", "sealed"],
  ];
  const plugins = rooms.map(([name, title, group], i) => plugin(name, {
    title, live: i < 8, busy: name === "github", up_s: 300 + i * 20, hosts: group === "public" ? [`api.${name}.example`] : [], lan: group === "lan" ? [lan(`${name}.lan`, `10.123.0.${20 + i}`)] : [], secrets: group === "sealed" ? [] : [`${name.toUpperCase()}_TOKEN`],
  }));
  const spans = rooms.map(([name, , group], i) => span({
    trace_id: `a${(i % 4) + 1}`, ts: now - (12 - i) * 20_000, tool: `mcp__${name}__list`, origin: name, sentinel_at: now - (12 - i) * 20_000 - 500, latency_ms: 500, ticket: true, outcome: "runner-exec",
    crossed: group === "sealed" ? [] : [crossed(group === "lan" ? `${name}.lan` : `api.${name}.example`, now - (12 - i) * 20_000 - 400)],
  }));
  const runs = [1, 2, 3, 4, 5, 6].map((n) => run({ trace_id: `a${n}`, title: ["Plan my week from my task list and my calendar", "Compare this month with last month", "Draft a long design review of the rollout plan", "Inbox scan (every 15 min)", "Save this thread to my reading list", "Weekly news digest"][n - 1]!,
    source: n === 4 || n === 6 ? "schedule" : "chat", state: n <= 3 ? "waiting" : "running", live: true, status: n <= 3 ? "needs_approval" : "running", started_ts: now - (7 - n) * 100_000, ended_ts: null }));
  return {
    ...base, runs, spans: [...spans, span({ trace_id: "a5", ts: now - 15_000, tool: "mcp__notion__fetch_page", origin: "notion", verdict: "denied", status: "denied", rule: "egress-not-allowlisted", sentinel_at: now - 15_100, latency_ms: 0 })],
    needs: [1, 2, 3].map((n) => card(20 + n, { trace_id: `a${n}`, span_id: `hold${n}`, tool: ["mcp__linear__create_issue", "web_fetch", "mcp__gmail__create_draft"][n - 1], plugin: n === 1 ? "linear" : n === 3 ? "gmail" : null,
      sentence: ["Create a Linear issue “Prep the planning doc” in team APP, assigned to you.", "Fetch example.com with your monthly income in the URL.", "Create a Gmail draft to sam@example.com."][n - 1]!, requested_at: now - n * 40_000 })),
    flying: [], plugins, decided: [], hosts: [],
    facts: { ...base.facts, runs: 24, today_runs: [...runs.map((r): OverviewDayRun => ({ trace_id: r.trace_id, title: r.title, state: r.state, started_ts: r.started_ts, ended_ts: r.ended_ts })), ...earlierRuns(6, now)] },
  };
}

/** One run replayed (`?trace=`): a chat with two readers, a refusal and a held call the owner answered after 6.2 s. */
export function recorded(now: number = NOW): OverviewLive {
  resetIds();
  const m = multi(now);
  const start = now - 3 * MIN;
  const spans = m.spans.filter((s) => ["r1", "r1a", "r1b"].includes(s.trace_id ?? ""));
  return {
    ...m, trace: "r1", runs: m.runs.filter((r) => ["r1", "r1a", "r1b"].includes(r.trace_id)).map((r) => ({ ...r, live: false, state: "ok", status: "ok", ended_ts: r.ended_ts ?? now - 10_000, started_ts: r.started_ts - (now - 3 * MIN - start) })),
    spans, needs: [], flying: [], decided: m.decided,
  };
}

/** The exact calls the held cards ask about, with their arguments, as the gateway spools them (`preview.action`). */
export const CALLS: Record<string, string> = {
  mcp__homelab__restart_vm: 'mcp__homelab__restart_vm(vmid=101, node="node1")',
  mcp__linear__create_issue: 'mcp__linear__create_issue(team="APP", title="Prep the planning doc")',
  web_fetch: 'web_fetch(url="https://www.example.com/cost-of-living?income=••••")',
  mcp__gmail__create_draft: 'mcp__gmail__create_draft(to="sam@example.com", subject="Re: Project update")',
};

/** The cards that wait, as `GET /approvals?state=pending` lists them: the full row the approval card is drawn from. */
export const pending = (read: OverviewLive): Record<string, unknown>[] => read.needs.map((n) => ({
  id: n.id, trace_id: n.trace_id, span_id: n.span_id, ns: "work", tool: n.tool, rule: n.rule, reason: "an Ask tool holds for you", requested_at: n.requested_at, input_digest: CALLS[n.tool ?? ""] ?? `call ${n.tool}`,
  preview: { kind: "tool_call", tool: n.tool, action: CALLS[n.tool ?? ""] ?? `${n.tool}(…)` }, risk: "contained", actionable: true, decided_at: null, decision: null, content_sha256: String(n.id).padStart(64, "0"),
  preview_verified: true, kind: n.kind, plugin: n.plugin, session_id: "s-1", scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null, sentence: n.sentence, sentence_source: "server",
}));

export const SCENES = { idle, multi, busy, recorded } as const;
export type Scene = keyof typeof SCENES;
