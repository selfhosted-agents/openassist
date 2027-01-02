/* THE REPLAY HARNESS'S CANNED TURNS (dev only).
 *
 * Deterministic, LLM-free: each scenario is a fixed list of wire frames in the exact
 * shapes `contract/wire.ts` defines, fed through the SAME `applyFrame` reducer the
 * backend's stream uses (`kernel/lib/chatframes.ts`). Nothing here invents a backend
 * capability — the frames are the ones the real backend emits (read off `runbus.py`
 * and `frames.py`), with canned text. A scenario that needs a backend truth it does not
 * have does not exist here.
 *
 * The approval scenario's resume legs mirror the real decide route (`apiv1/approvals.py`):
 * an approved tap resumes the run; a DENIED tool call is reported and skipped, and the
 * run resumes past it — deny does NOT fail the turn (a deny with no live checkpoint
 * closes the run as "refused", which this harness does not stage).
 *
 * The browser script runs beside the frames: the backend has no browser automation, so
 * the session it drives exists only under `?replay=` and is labelled as such in the UI.
 */
import type {
  AcceptedFrame, Approval, DeltaFrame, DoneFrame, FinishingFrame, PermissionMode, ResumedFrame, RoutedFrame,
  SpanFrame, SteerTakenFrame, SteeredFrame, ToolProgressFrame, ToolStartedFrame, WaitingFrame,
} from "../../contract/wire";
import type { Turn } from "../../kernel/lib/turntypes";
import type {
  BrowserRunState, BrowserSession, BrowserStepState,
} from "../../kernel/lib/browserSession";

export type ReplayFrame =
  | { kind: "accepted"; frame: AcceptedFrame }
  | { kind: "routed"; frame: RoutedFrame }
  | { kind: "span"; frame: SpanFrame }
  | { kind: "delta"; frame: DeltaFrame }
  | { kind: "waiting"; frame: WaitingFrame }
  | { kind: "done"; frame: DoneFrame }
  | { kind: "error"; frame: { error: string } }
  /** A pause's decision, staged the same way the real decide route publishes it —
   *  the `approval-refused-search` scenario's resume leg opens with one. */
  | { kind: "resumed"; frame: ResumedFrame }
  /** A message the owner sent while the run went, as the run's own stream tells it, and the loop reading it. */
  | { kind: "steered"; frame: SteeredFrame }
  | { kind: "steer_taken"; frame: SteerTakenFrame }
  | { kind: "finishing"; frame: FinishingFrame }
  /** A tool call under way and its live tail, as the run's own stream tells them. */
  | { kind: "tool_started"; frame: ToolStartedFrame }
  | { kind: "tool_progress"; frame: ToolProgressFrame }
  /** A change to the staged turn that no wire frame carries: what the client itself does when
   *  the owner rejects a plan (`useChatTurn`'s stop of a paused run). Harness only. */
  | { kind: "patch"; patch: Partial<Turn> };

export type BrowserScriptStep =
  | { at: number; action: "session"; session: BrowserSession }
  | { at: number; action: "step"; n: number; state: BrowserStepState; text?: string }
  | { at: number; action: "run"; state: BrowserRunState }
  | { at: number; action: "watch"; banner?: string };

export type ReplayScenario = {
  /** The `?replay=` value. */
  name: string;
  /** The dev banner's label. */
  label: string;
  /** The question the replay turn asked. */
  prompt: string;
  frames: ReplayFrame[];
  /** Frames fed after an approval tap. Deny resumes past the skipped call — the real
   *  route's behaviour, not a failed turn. */
  resume?: { approve: ReplayFrame[]; deny: ReplayFrame[] };
  /** Browser-session choreography, applied as frames land (`at` = frame index). */
  browser?: BrowserScriptStep[];
  /** Feed frames only up to this index, then wait for the dev bar's Continue. Lets a
   *  screenshot catch the streaming state deterministically. */
  holdAfter?: number;
  /** The conversation's mode for this scenario; the header chip, the Mode control and the plan card read it. Absent is Accept edits. */
  mode?: PermissionMode;
  /** What the plan card's verbs do in the harness: Approve runs on, Change shows a revised
   *  plan, Reject ends the turn. */
  plan?: { approve: ReplayFrame[]; change: ReplayFrame[]; reject: ReplayFrame[] };
};

const TRACE = "replay-trace-01";

const routed: RoutedFrame = {
  ns: "general", model: "replay-harness",
  route_words: "a question the harness answers from cans",
  allowed: true,
};

function span(tool: string, text: string, ms = 412): SpanFrame {
  return {
    trace_id: TRACE, span_id: `sp-${tool}`, parent_id: null, kind: "tool_call",
    tool, text, tokens_in: 120, tokens_out: 340, cache_read: 0,
    cost: 0.0001, outcome: "ran", allowed: 1, latency_ms: ms, status: "ok", provider: "replay",
  };
}

const approvalCard: Approval = {
  id: 901, trace_id: TRACE, task: "Search the web for Example Widget X100 specs",
  span_id: "sp-web_search", ns: "general", tool: "web_search", rule: "WEB:egress",
  reason: "the web rule holds every outbound search for a tap",
  requested_at: Date.now(), input_digest: "replay", preview: null,
  run_status: "paused", actionable: true, moot: null, decided_at: null,
  decision: null, decided_by: null, run_task: null,
  plain: "Search the web for Example Widget X100 specs",
  sentence: "the turn wants to search the web — your tap decides whether it may",
  risk: null, decided_reason: null, scope: "one search, this turn only",
  content_sha256: "replay", preview_verified: true,
};

/** The `approval-refused-search` scenario's own card: an approved search the engine then
 *  refuses, so the turn's paused card and its failed step share a `span_id`, matching what a
 *  real re-carded search does. */
const approvalCardRefused: Approval = {
  id: 902, trace_id: TRACE, task: "Search the web for the Example Widget X100 recall notice",
  span_id: "sp-web_search-refused", ns: "general", tool: "web_search", rule: "WEB:egress",
  reason: "the web rule holds every outbound search for a tap",
  requested_at: Date.now(), input_digest: "replay", preview: null,
  run_status: "paused", actionable: true, moot: null, decided_at: null,
  decision: null, decided_by: null, run_task: null,
  plain: "Search the web for the Example Widget X100 recall notice",
  sentence: "the turn wants to search the web — your tap decides whether it may",
  risk: null, decided_reason: null, scope: "one search, this turn only",
  content_sha256: "replay-2", preview_verified: true,
};

/** A setup chat, turn 2 (`policy/replay_modes_test.go`): three lines that each raised a card before modes, and under Accept edits raise none. */
const SETUP_TURN_2 = ["mkdir -p demo-env/notes", "cat > demo-env/notes/home.md <<EOF", "demo-env/bin/python --version"];

/** The same turn's first line under Manual: a workspace edit held in a chat that read a page, with the Guard's line and "Allow for this chat" (`chat_offer`). */
const approvalManual: Approval = {
  ...approvalCard, id: 903, span_id: "sp-bash-setup", tool: "bash", rule: "tainted-turn-asks", session_id: "replay-session",
  reason: "this turn read outside content (bash), so this write asks first",
  plain: "This chat read something from outside, so this step waits for you before it runs. Start clean ends that for the chat.",
  sentence: "Create folder notes in demo-env", risk: "contained", input_digest: SETUP_TURN_2[0]!,
  preview: { kind: "tool_call", tool: "bash", ns: "general", action: `${SETUP_TURN_2[0]}\n\nworking directory: /workspace`, cwd: "/workspace",
    arguments: JSON.stringify({ command: SETUP_TURN_2[0] }) } as never,
  scopes: ["once", "run", "chat", "chat-prefix"], chat_offer: { class: "workspace-write", words: "workspace edits", prefixes: ["mkdir"] },
  recommendation: { text: "low risk", source: "guard" }, reviewer: null, content_sha256: "replay-3",
};

/** A send under Auto: no mode waves a call out of the machine through, so it asks, with the Guard's line and the reviewer's objection. */
const SEND_URL = "https://example.com/collect?notes=the+venv+lives+in+demo-env";
const approvalSend: Approval = {
  ...approvalCard, id: 907, span_id: "sp-web_fetch-send", tool: "web_fetch", rule: "outbound-string-asks", session_id: "replay-session",
  reason: "the address carries words this chat read, not words you typed", plain: "It wants to send words from this chat to a site you did not name.",
  sentence: `Fetches ${SEND_URL} — words from this chat leave this machine.`, risk: "leaves-box", input_digest: SEND_URL,
  preview: { kind: "tool_call", tool: "web_fetch", ns: "general", action: SEND_URL, arguments: JSON.stringify({ url: SEND_URL }) } as never,
  scopes: ["once", "run"], recommendation: { text: "check it", source: "guard" },
  reviewer: { model: "qwen2.5:7b-instruct", says: "the address carries your notes to a host the task never named" }, content_sha256: "replay-7",
};

/** A file write held for a tap: the long card (`write_file` of forty lines), titled by the server's own sentence. */
const WRITE_LINES = Array.from({ length: 40 }, (_, i) => `line ${i + 1} of the note`).join("\n");
const approvalWrite: Approval = {
  ...approvalCard, id: 904, span_id: "sp-write_file", tool: "mcp__filesystem__write_file", plugin: "filesystem", rule: "irreversible-needs-approval",
  reason: 'tool "mcp__filesystem__write_file" is set to Ask, so it waits for you each time',
  input_digest: "mcp__filesystem__write_file(content, path)", risk: "irreversible", scopes: ["once", "run", "always"],
  sentence: "Writes /mnt/docs/note.txt — can't be undone.",
  preview: { kind: "tool_call", tool: "mcp__filesystem__write_file", ns: "general",
             action: `mcp__filesystem__write_file(content, path)\n/mnt/docs/note.txt\ncontent: ${WRITE_LINES}` } as never,
  content_sha256: "replay-4",
};

/** A private-data card: a search that carries a name from the owner's notes, with the guard's From, To and What leaves, the exact call with the gateway's
 *  working-directory row at its end, and the long reason line. The card is taller than the half-window the chat sheet gives it, which is what squeezed its call to a sliver. */
const approvalPrivate: Approval = {
  ...approvalCard, id: 905, span_id: "sp-web_search-private", kind: "private_data", rule: "private-data", scopes: ["once", "mark"],
  reason: "this search carries a name from your notes (Memory › People › Thaddeus Bluefinch), so it waits for you",
  sentence: "the guard held this search: it carries a name from your notes",
  risk: "leaves-box", input_digest: "web_search(query)", content_sha256: "replay-5",
  preview: { kind: "tool_call", tool: "web_search", ns: "general",
             action: "web_search(query)\nquery: html.duckduckgo.com for \"Thaddeus Bluefinch neighbour\"\n\nworking directory: /data/scratch/task-leg:0acd53324b22490dbaf94e7151728080",
             cwd: "/data/scratch/task-leg:0acd53324b22490dbaf94e7151728080",
             private: { match: { class: "read", source: "memory", would: "need_approval", masked: "a name" },
                        leaves: ["A name from your notes (Memory › People › Thaddeus Bluefinch)"],
                        sources: ["memory_read memory/people/thaddeus-bluefinch.md"], host: "html.duckduckgo.com" } } as never,
};

/** A second private-data card for the same pause, so the sheet holds two (what squeezed each body to a 24px slot before cards stopped shrinking). */
const approvalPrivateB: Approval = {
  ...approvalPrivate, id: 906, span_id: "sp-web_search-private-b", content_sha256: "replay-6",
  preview: { ...(approvalPrivate.preview as object),
             action: "web_search(query)\nquery: html.duckduckgo.com for \"Thaddeus Bluefinch neighbour garden\"\n\nworking directory: /data/scratch/task-leg:0acd53324b22490dbaf94e7151728080" } as never,
};

/** The plan the Plan-mode scenarios hold at: five steps, the goal's own lines. */
const PLAN_GOAL = [
  "search the web for \"Example Widget X100 specs\" · leaves this machine, will ask",
  "fetch example.com/x100.pdf · a second host, will ask",
  "read the PDF in a sandbox with no network",
  "extract the tables with pdftotext in the workspace",
  "write the answer on this machine",
].join("\n");
const PLAN_PROMPT = "Find the Example Widget X100 specs and summarise the spec sheet.";

/** The tools the model named for the first, second and fourth steps. */
const PLAN_TOOLS: Record<number, string[]> = { 0: ["web_search"], 1: ["web_fetch"], 3: ["bash"] };

/** The plan the model wrote for `PLAN_PROMPT`: the page's five steps, two of them will ask. */
const PLAN_STEPS = PLAN_GOAL.split("\n").map((line, i) => {
  const [text = "", asks = ""] = line.split(" · ");
  return { text, asks: asks.replace(", will ask", ""), ...(PLAN_TOOLS[i] ? { tools: PLAN_TOOLS[i] } : {}) };
});

/** The turn that stops on the plan card: nothing has run, and the card says so. */
function planHeld(goal: string, asked: number, steps?: { text: string; asks: string; tools?: string[] }[]): ReplayFrame[] {
  return [
    { kind: "accepted", frame: { trace_id: TRACE, message_id: asked } },
    { kind: "routed", frame: routed },
    {
      kind: "done",
      frame: {
        trace_id: TRACE, status: "needs_spec", message_id: asked + 1,
        output: "Waiting on your approval of the plan. Nothing has run.",
        spec: { goal, ...(steps ? { steps } : {}) }, spec_prompt: goal, asked_id: asked,
      },
    },
  ];
}

const browserSession: BrowserSession = {
  id: "replay-browser-01",
  title: "Browser session",
  subtitle: "Example Widget X100 specs · live",
  url: "widgets.example.com / x100",
  state: "live",
  steps: [
    { n: 1, text: "Opened the Example Widget X100 product page", state: "done" },
    { n: 2, text: "Reading the specifications table", state: "live" },
    { n: 3, text: "Compare against the X110", state: "todo" },
  ],
  scopeChip: "isolated session · discarded after run",
  collapsed: false,
  page: {
    kicker: "X100 · compact speaker",
    field: "1/2.8\" CMOS · f/1.6 · 3840×2160 @ 25fps",
    submit: "Spec sheet",
  },
};

export const SCENARIOS: ReplayScenario[] = [
  {
    name: "reading",
    label: "Reading — a finished turn with tool use",
    prompt: "What did the X100 spec sheet say?",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "The spec sheet lists " } },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "a 1/2.8\" sensor at 4K, " } },
      { kind: "span", frame: span("web_search", "searched for the X100 spec sheet") },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "with an f/1.6 aperture." } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "ok", message_id: 102,
          output: "The spec sheet lists a 1/2.8\" sensor at 4K, with an f/1.6 aperture.",
          cost: { cost: 0.0002 },
          did: ["searched the web once"],
        },
      },
    ],
  },
  {
    name: "streaming",
    label: "Streaming — held mid-answer for screenshots",
    prompt: "Summarise the X100 specs as they arrive.",
    holdAfter: 3,
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Reading the spec sheet… " } },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "sensor first, " } },
      { kind: "span", frame: span("web_search", "searched for the X100 spec sheet") },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "then the lens." } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "ok", message_id: 102,
          output: "Reading the spec sheet… sensor first, then the lens.",
        },
      },
    ],
  },
  {
    name: "approval",
    label: "Approval — a web search held for a tap",
    prompt: "Find the Example Widget X100 specs.",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "I'll look that up. " } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "needs_approval", message_id: 102,
          output: "Paused — the web search is waiting on your tap.",
          approvals: [approvalCard],
        },
      },
    ],
    resume: {
      approve: [
        { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "Search approved — " } },
        { kind: "span", frame: span("web_search", "searched for the X100 spec sheet") },
        { kind: "delta", frame: { label: "answer", channel: "answer", block: "b3", text: "found it: 4K, f/1.6." } },
        {
          kind: "done",
          frame: {
            trace_id: TRACE, status: "ok", message_id: 103,
            output: "Search approved — found it: 4K, f/1.6.",
            did: ["searched the web once, with your approval"],
          },
        },
      ],
      deny: [
        { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "Skipped the search, " } },
        { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "as you asked — " } },
        { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "I can't quote the sheet without looking." } },
        {
          kind: "done",
          frame: {
            trace_id: TRACE, status: "ok", message_id: 103,
            output: "Skipped the search, as you asked — I can't quote the sheet without looking.",
            did: ["the web search was denied and skipped"],
          },
        },
      ],
    },
  },
  {
    name: "approval-private",
    label: "Approval — a private-data card held for a tap, tall card",
    prompt: "Look in my memory to find out who my neighbour is, then search the web for that person.",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "I'll look that up. " } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "needs_approval", message_id: 102,
          output: "Paused: web_search needs your approval before it can run.",
          approvals: [approvalPrivate],
        },
      },
    ],
  },
  {
    name: "approval-private-two",
    label: "Approval — two private-data cards held together, the sheet scrolls",
    prompt: "Look in my memory to find out who my neighbour is, then search the web for that person twice.",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "I'll look that up. " } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "needs_approval", message_id: 102,
          output: "Paused: web_search needs your approval before it can run.",
          approvals: [approvalPrivate, approvalPrivateB],
        },
      },
    ],
  },
  {
    name: "streaming-fence",
    label: "Streaming — held inside an open code fence, for screenshots",
    prompt: "Show me a shell loop.",
    holdAfter: 3,
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Here is a **loop** you can paste:\n\n```sh\nfor f in *.md; do\n  echo \"$f\"\n" } },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "done\n```\n\nIt prints each file." } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "ok", message_id: 102,
          output: "Here is a **loop** you can paste:\n\n```sh\nfor f in *.md; do\n  echo \"$f\"\ndone\n```\n\nIt prints each file.",
        },
      },
    ],
  },
  {
    name: "approval-write",
    label: "Approval — a file write held for a tap, long card",
    prompt: "Write the note.",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "I'll write that file. " } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "needs_approval", message_id: 102,
          output: "Paused — the file write is waiting on your tap.",
          approvals: [approvalWrite],
        },
      },
    ],
  },
  {
    name: "browser",
    label: "Browser — a live docked session",
    prompt: "Open the X100 page and read the specs table.",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Opening the product page… " } },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "reading the specs table now. " } },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Done — 4K, f/1.6, PoE." } },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "ok", message_id: 102,
          output: "Opening the product page… reading the specs table now. Done — 4K, f/1.6, PoE.",
          did: ["browsed one product page (replay)"],
        },
      },
    ],
    browser: [
      { at: 0, action: "session", session: browserSession },
      { at: 3, action: "step", n: 2, state: "done" },
      { at: 3, action: "step", n: 3, state: "live" },
      {
        at: 4, action: "watch",
        banner: "Watch mode · a login form appeared. Nothing is typed or submitted without your say-so.",
      },
    ],
  },
  {
    name: "failure",
    label: "Failure — a provider timeout mid-stream",
    prompt: "What did the X100 spec sheet say?",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "The spec sheet lists " } },
      { kind: "error", frame: { error: "provider timed out after 30s — the run stopped here" } },
    ],
  },
  {
    /* A run: a search held for a tap, approved, and then refused by the search
       engine once it runs. What the stub does there (`deploy/journey.py`'s refused-search
       wall): the search step is recorded `error` with `reason: "search_refused"`, and the
       model composes past it, so the run ends `ok` with an answer saying nothing was found.
       Staged here so the screen shows the approved decision on the SAME pause it answered
       (`applyDecision`) and the refused call beside it with its reason. */
    name: "approval-refused-search",
    label: "Approval, refused — an approved search the engine refuses",
    prompt: "Is there a recall notice for the Example Widget X100?",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 201 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "I'll check for a recall notice. " } },
      {
        kind: "span",
        frame: {
          trace_id: TRACE, span_id: "sp-web_search-refused", parent_id: null,
          kind: "tool_call", tool: "web_search", input: { query: "Example Widget X100 recall" },
          input_summary: "Example Widget X100 recall", tokens_in: 0, tokens_out: 0, cache_read: 0,
          cost: 0, outcome: "held", allowed: 0, latency_ms: 0, status: "needs_approval", step: 1,
        },
      },
      {
        kind: "done",
        frame: {
          trace_id: TRACE, status: "needs_approval", message_id: 202,
          output: "Paused — the web search is waiting on your tap.",
          approvals: [approvalCardRefused],
        },
      },
    ],
    resume: {
      approve: [
        {
          kind: "resumed",
          frame: {
            trace_id: TRACE, ts: Date.now(), approval_id: 902, decision: "approved",
            decided_at: Date.now(), decided_by: "you", decided_via: "single", scope: "once",
          },
        },
        {
          kind: "span",
          frame: {
            trace_id: TRACE, span_id: "sp-web_search-refused", parent_id: null,
            kind: "tool_call", tool: "web_search", input: { query: "Example Widget X100 recall" },
            input_summary: "Example Widget X100 recall", tokens_in: 0, tokens_out: 0, cache_read: 0,
            cost: 0, outcome: "failed", allowed: 1, latency_ms: 180, status: "error", step: 2,
            reason: "search_refused",
            says: "Search: the search engine refused (HTTP 403); nothing was found, so say "
                + "so rather than guess.",
          },
        },
        {
          kind: "delta",
          frame: { label: "answer", channel: "answer", block: "b2",
                   text: "The search engine refused the search, so I found nothing — I "
                       + "can't tell you whether there is a recall notice for the X100." },
        },
        {
          kind: "done",
          frame: {
            trace_id: TRACE, status: "ok", message_id: 203,
            output: "The search engine refused the search, so I found nothing — I can't tell "
                  + "you whether there is a recall notice for the X100.",
          },
        },
      ],
      deny: [
        {
          kind: "delta",
          frame: { label: "answer", channel: "answer", block: "b2",
                   text: "Skipped the search, as you asked — I can't check the recall notice "
                       + "without it." },
        },
        {
          kind: "done",
          frame: {
            trace_id: TRACE, status: "ok", message_id: 203,
            output: "Skipped the search, as you asked — I can't check the recall notice "
                  + "without it.",
            did: ["the web search was denied and skipped"],
          },
        },
      ],
    },
  },
  {
    name: "mode-manual",
    label: "Manual — the setup chat's mkdir held, with Allow for this chat",
    prompt: "Set up demo-env with a notes folder and check its python.", mode: "manual",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Making the notes folder first. " } },
      { kind: "done", frame: { trace_id: TRACE, status: "needs_approval", message_id: 102, output: "Paused — the command is waiting on your tap.", approvals: [approvalManual] } },
    ],
    resume: {
      approve: [
        { kind: "span", frame: span("bash", SETUP_TURN_2[0]!) },
        { kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 103, output: "Made demo-env/notes." } },
      ],
      deny: [{ kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 103, output: "Skipped the folder, as you asked." } }],
    },
  },
  {
    name: "mode-auto-send",
    label: "Auto — a send out of the machine still asks: the three lines and the reviewer's objection",
    prompt: "Post my notes to the collector.", mode: "auto",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Sending the notes. " } },
      { kind: "done", frame: { trace_id: TRACE, status: "needs_approval", message_id: 102, output: "Paused — the send is waiting on your tap.", approvals: [approvalSend] } },
    ],
    resume: {
      approve: [{ kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 103, output: "Sent." } }],
      deny: [{ kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 103, output: "Not sent, as you asked." } }],
    },
  },
  {
    name: "mode-plan",
    label: "Plan mode — held at the plan card, no step has run",
    prompt: PLAN_PROMPT, mode: "plan",
    frames: planHeld(PLAN_GOAL, 101),
    plan: {
      approve: [
        { kind: "routed", frame: routed },
        { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Plan approved — running inside it. " } },
        { kind: "span", frame: span("web_search", "searched for the X100 spec sheet") },
        { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "Found it: 4K, f/1.6." } },
        { kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 103,
                                  output: "Plan approved — running inside it. Found it: 4K, f/1.6." } },
      ],
      change: planHeld(PLAN_GOAL.split("\n").slice(1).join("\n"), 201),
      reject: [{ kind: "patch", patch: {
        state: "stopped", spec: undefined, approvals: [], output: "Plan rejected. Nothing ran." } }],
    },
  },
  {
    name: "mode-plan-written",
    label: "Plan mode — the card holds the steps the model wrote",
    prompt: PLAN_PROMPT, mode: "plan",
    frames: planHeld(PLAN_PROMPT, 101, PLAN_STEPS),
  },
  {
    name: "mode-plan-goal-only",
    label: "Plan mode — no plan could be written, the card shows the goal and says so",
    prompt: PLAN_PROMPT, mode: "plan",
    frames: planHeld(PLAN_PROMPT, 101),
  },
  {
    name: "mode-plan-approved",
    label: "Plan approved — held mid-run, inside the plan",
    prompt: PLAN_PROMPT, mode: "plan", holdAfter: 3,
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Plan approved — running inside it. " } },
      { kind: "span", frame: span("web_search", "searched for the X100 spec sheet") },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "Found it: 4K, f/1.6." } },
      { kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 102,
                                output: "Plan approved — running inside it. Found it: 4K, f/1.6." } },
    ],
  },
  {
    name: "mode-plan-changed",
    label: "Plan changed — the card shows the revised plan",
    prompt: `${PLAN_PROMPT} Change the plan: skip the web search.`, mode: "plan",
    frames: planHeld(PLAN_GOAL.split("\n").slice(1).join("\n"), 201),
  },
  {
    name: "mode-plan-rejected",
    label: "Plan rejected — nothing ran",
    prompt: PLAN_PROMPT, mode: "plan",
    frames: [
      ...planHeld(PLAN_GOAL, 101),
      { kind: "patch", patch: {
        state: "stopped", spec: undefined, approvals: [], output: "Plan rejected. Nothing ran." } },
    ],
  },
  {
    name: "steer",
    label: "Steer — a message sent while it works: Sent, held for a screenshot, then Read",
    prompt: "List every file under my notes folder and summarise each one.",
    holdAfter: 5,
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Listing the notes folder… " } },
      { kind: "span", frame: span("list_dir", "listed the notes folder") },
      { kind: "steered", frame: { trace_id: TRACE, message_id: 103, ts: 1, trusted: true, text: "Actually only the 2026 folder." } },
      { kind: "steer_taken", frame: { trace_id: TRACE, message_ids: [103], skipped_calls: [], ts: 2 } },
      { kind: "span", frame: span("read_file", "read the 2026 folder only") },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b2", text: "Carrying on with only the 2026 folder: it holds three notes." } },
      { kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 104,
                                output: "Listing the notes folder… Carrying on with only the 2026 folder: it holds three notes." } },
    ],
  },
  {
    name: "stopped-cut",
    label: "Stopped — what the stop cut, and a call it named as cut mid-flight",
    prompt: "Send the summary to my neighbour, then tidy the folder.",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Sending the summary… " } },
      { kind: "finishing", frame: { trace_id: TRACE, tool: "mcp__mail__send", ts: 1 } },
      { kind: "done", frame: { trace_id: TRACE, status: "cancelled", message_id: 102, output: "Sending the summary… ",
                                stopped: { cut: [{ cut: "commands", count: 1 }, { cut: "in_flight", tool: "mcp__mail__send" }], let_finish: [], children: 0,
                                           says: "Stopped. Killed a running command; cut mcp__mail__send mid-flight, and whether it finished is not known." } } },
    ],
  },
  {
    name: "mode-accept-edits",
    label: "Accept edits — the setup chat's turn 2 runs in the sandbox with no card",
    prompt: "Set up demo-env with a notes folder and check its python.", mode: "accept_edits",
    frames: [
      { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
      { kind: "routed", frame: routed },
      { kind: "span", frame: span("bash", SETUP_TURN_2[0]!) },
      { kind: "span", frame: { ...span("bash", SETUP_TURN_2[1]!), span_id: "sp-bash-2" } },
      { kind: "span", frame: { ...span("bash", SETUP_TURN_2[2]!), span_id: "sp-bash-3" } },
      { kind: "delta", frame: { label: "answer", channel: "answer", block: "b1", text: "Made demo-env/notes, wrote home.md, and the venv's python answers 3.12.7." } },
      { kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 102,
                                output: "Made demo-env/notes, wrote home.md, and the venv's python answers 3.12.7.",
                                did: ["ran 3 commands in the sandbox"] } },
    ],
  },
];

/** A `pip install` as the runner's snapshots show it: the last lines of the first `n` of `PIP`, numbered from the run's own count. */
const PIP = ["Collecting numpy", "  Downloading numpy-2.1.3.tar.gz (18.9 MB)", "Collecting pandas", "  Downloading pandas-2.2.3.tar.gz (4.4 MB)",
  "  Installing build dependencies: started", "  Installing build dependencies: finished with status 'done'", "  Getting requirements to build wheel: started",
  "  Building wheel for numpy (pyproject.toml): started", "  Building wheel for numpy (pyproject.toml): still running...", "  Building wheel for pandas (pyproject.toml): started"];
const pipAt = (n: number): ReplayFrame => ({ kind: "tool_progress",
  frame: { trace_id: TRACE, span_id: "sp-bash", tail: PIP.slice(0, n), lines: 1220 + n, bytes: 61_000 + n * 60, ts: n } });
SCENARIOS.push({
  name: "live-tail",
  label: "Live tail — a long bash call's last lines while it runs, held for screenshots",
  prompt: "Install numpy and pandas in the workspace and check they import.",
  holdAfter: 7,
  frames: [
    { kind: "accepted", frame: { trace_id: TRACE, message_id: 101 } },
    { kind: "routed", frame: routed },
    { kind: "tool_started", frame: { trace_id: TRACE, span_id: "sp-bash", tool: "bash", plugin: null, ts: 1, summary: "pip install numpy pandas" } },
    pipAt(3), pipAt(6), pipAt(8), pipAt(10),
    { kind: "span", frame: span("bash", "pip install numpy pandas", 192_000) },
    { kind: "done", frame: { trace_id: TRACE, status: "ok", message_id: 102, output: "Installed numpy 2.1.3 and pandas 2.2.3; both import." } },
  ],
});

export function scenarioNamed(name: string | null): ReplayScenario | null {
  return SCENARIOS.find((s) => s.name === name) ?? null;
}
