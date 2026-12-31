/* The Full record tab tells a call as one sentence (`surfaces/activity/words.ts`). The rule that decided it reads as a clause of that sentence, not as the Log's chip glued on with "by": the owner's own tap
 * is the verdict already ("You denied it"), a switch is why a call ran or asked, and nothing reads "You denied it by You said no" or "Allowed by posture allow". */
import { describe, expect, it, afterEach, vi } from "vitest";
import { type Call, deriveCalls } from "../src/surfaces/activity/callRows";
import { sentenceOf, whoOf } from "../src/surfaces/activity/words";
import { buildWords } from "../src/kernel/lib/format";
import { cachedWords } from "../src/surfaces/chat/traceStats";
import { whyHeld } from "../src/surfaces/memory/Held";
import { budgetWords, dayAndTime, humanName, barOf, fixOf, lastParts, lastWords, type Job } from "../src/surfaces/tasks/words";
import type { RunSource, Approval, SpanFrame, TraceStep } from "../src/contract/wire";
import { aboutOf, sourceLine } from "../src/surfaces/chat/words";
import { failedLine } from "../src/kernel/lib/words";
import { KIND_WORDS, decidedTitle } from "../src/surfaces/approvals/words";
import { askTitle } from "../src/kernel/lib/askTitle";
import { taskTitle } from "../src/kernel/lib/morning";
import { traceLineForSpan } from "../src/kernel/lib/traceshape";
import { runOutcome } from "../src/kernel/lib/runOutcome";
import { briefTag } from "../src/surfaces/today/words";
import { isParked } from "../src/kernel/lib/parked";
import { receiptOf } from "../src/surfaces/chat/receiptFacts";
import { traceRows } from "../src/surfaces/chat/traceRows";
import { sourceOf } from "../src/kernel/lib/dataSources";
import { parentOf } from "../src/kernel/shell/BackLink";
import { VIEWS } from "../src/surfaces";
import { alertsWord, summaryLine } from "../src/kernel/lib/spaces";
import { BOOT_ID, assistantAvatar, assistantName, signInAgain } from "../src/kernel/lib/api";
import { pluginName, shortTool } from "../src/kernel/lib/pluginName";
import refusal from "./fixtures/wire/refusal.json";

const call = (over: Partial<Call>): Call => ({
  key: "k", at: 1, tool: "get_services", plugin: "status", sub: "", host: null, trace: "t", kind: "allowed", tag: { words: "allowed", tone: "neutral" }, waiting: false, ran: true,
  rule: "allowed", plain: null, ns: null, prev: null, scope: null, approvalId: null, system: false, job: null, tile: null, ...over,
});
const said = (over: Partial<Call>) => { const s = sentenceOf(call(over)); return s.verdict; };

describe("the verdict of an audit sentence", () => {
  it("says an allowed call is allowed because its switch is Allow, and does not read 'Allowed by posture allow'", () => {
    expect(said({})).toBe("Allowed: its switch is set to Allow");
  });

  it("says a call that asked asked because its switch is Ask, and a call that was then approved is the owner's tap, not the switch's", () => {
    expect(said({ kind: "asked", tag: { words: "asked", tone: "signal" }, rule: "plugin-ask" })).toBe("It asked you: its switch is set to Ask");
    expect(said({ kind: "asked", tag: { words: "allowed once", tone: "neutral" }, rule: "plugin-ask" })).toBe("You approved it, once");
    expect(said({ kind: "asked", tag: { words: "allowed for this task", tone: "neutral" }, rule: "plugin-ask", scope: "run" })).toBe("You approved it for this task");
  });

  it("says the owner's own no as the owner's no, with no 'by you' after it", () => {
    const denied = said({ kind: "asked", tag: { words: "denied", tone: "stop" }, rule: "plugin-ask" });
    expect(denied).toBe("You denied it");
    expect(denied).not.toMatch(/by you|You said no|you · deny/);
  });

  it("says a tool that is Off is Off, with no posture after it, and any other rule after a colon", () => {
    expect(said({ kind: "off", tag: { words: "off", tone: "stop" }, rule: "plugin-tool-off" })).toBe("The tool is Off");
    expect(said({ kind: "refused", tag: { words: "refused", tone: "stop" }, rule: "egress-not-allowlisted" })).toBe("Refused: its address is not on the list");
    expect(said({ kind: "refused", tag: { words: "refused", tone: "stop" }, rule: "something-new" })).toBe("Refused");
  });
});

describe("who made a call", () => {
  it("names a space's tile read as the space's, not the chat agent's", () => {
    const [read] = deriveCalls({
      lines: [{ ts_ms: 5, tool: "mcp__status__get_services", trace_id: "space-watch:home:services:0a1b2c3d4e5f", span_id: "s", decision: "allow", rule: "allowed", known: false }],
      cards: [], runs: [], show: "all",
    });
    expect(read?.tile).toBe("home");
    expect(read?.system).toBe(true);
    expect(whoOf(read!)).toBe("system");
    expect(sentenceOf(read!).by).toBe("The home space");
  });

  it("keeps a plain connector call by a chat as the chat agent's", () => {
    const [read] = deriveCalls({
      lines: [{ ts_ms: 5, tool: "mcp__status__get_services", trace_id: "t1", span_id: "s", decision: "allow", rule: "allowed", known: true }],
      cards: [], runs: [], show: "all",
    });
    expect(read?.tile).toBeNull();
    expect(sentenceOf(read!).by).toBe("The chat agent");
  });
});

describe("the Tool calls chip says what decided a call in a few plain words", async () => {
  const { ruleWords, didWords } = await import("../src/surfaces/activity/words");
  const words = (over: Partial<Call>) => ruleWords(call(over));

  it("is a sentence and never the gateway's own label", () => {
    expect(words({ tool: "memory_search" })).toBe("Allowed · searched memory");
    expect(words({ tool: "mcp__status__get_services", rule: "plugin-ask", kind: "asked", tag: { words: "asked", tone: "signal" } })).toBe("Asked first · get services");
    expect(words({ tool: "send_message", rule: "plugin-tool-off", kind: "off", tag: { words: "off", tone: "stop" } })).toBe("Switched off · send message");
    expect(words({ kind: "asked", tag: { words: "allowed once", tone: "neutral" } })).toBe("You allowed it once");
    expect(words({ kind: "asked", tag: { words: "denied", tone: "stop" } })).toBe("You said no");
    expect(words({ kind: "refused", tag: { words: "refused", tone: "stop" }, rule: "egress-not-allowlisted" })).toBe("Blocked · its address is not on the list");
    expect(words({ rule: "something-new" })).toBeNull();
    for (const rule of ["allowed", "plugin-ask", "plugin-tool-off", "approved-by-owner", "egress-not-allowlisted", "path-outside-namespace"]) expect(words({ rule })).not.toMatch(/posture|you · |files · |outside call/);
  });

  it("says a tool's name as what it did, and as the tool's own words when it holds no verb it knows", () => {
    expect(didWords("memory_search")).toBe("searched memory");
    expect(didWords("write_file")).toBe("wrote file");
    expect(didWords("mcp__filesystem__list_directory")).toBe("listed directory");
    expect(didWords("system_state")).toBe("system state");
  });
});

describe("build words", () => {
  describe("the build line", () => {
    it("says a build off a tag by its commit, not by the tag and the count of commits since", () => {
      expect(buildWords("pre-cut-863-gce89c612a")).toBe("build ce89c612a");
      expect(buildWords("v0.364.0-12-g0123abc")).toBe("build 0123abc");
    });

    it("says a changed tree is changed", () => {
      expect(buildWords("pre-cut-863-gce89c612a-dirty")).toBe("build ce89c612a, edited");
    });

    it("keeps a release tag, a bare commit and an unknown build as they are", () => {
      expect(buildWords("v0.364.0")).toBe("v0.364.0");
      expect(buildWords("ce89c612a")).toBe("ce89c612a");
      expect(buildWords("unknown")).toBe("unknown");
    });
  });
});

describe("cached words", () => {
  describe("what the trace says was cached", () => {
    it("says the cached part as a share of the fresh part plus the cached part", () => {
      expect(cachedWords({ tokensIn: 1500, cached: 500 })).toBe("25% cached");
      expect(cachedWords({ tokensIn: 0, cached: 2000 })).toBe("100% cached");
    });
    it("never says more than a hundred percent, however much came from the cache", () => {
      expect(cachedWords({ tokensIn: 1000, cached: 132_150 })).toBe("99% cached");
    });
    it("says nothing of the cache when nothing was cached", () => {
      expect(cachedWords({ tokensIn: 1000, cached: 0 })).toBe("this turn");
    });
  });

  describe("the trace's tokens line", () => {
    it("never writes a percentage over 100", async () => {
      const { cachedShare } = await import("../src/kernel/lib/format");
      expect(cachedShare(104, 3789)).toBeNull();
      expect(cachedShare(1200, 600)).toBe(50);
      expect(cachedShare(0, 5)).toBeNull();
    });
  });
});

describe("locality words", () => {
  describe("locality words", () => {
    it("calls a $0 task local only while its model is not a cloud one", () => {
      expect(budgetWords(0)).toBe("$0.00 · local");
      expect(budgetWords(0, true)).toBe("$0.00 · cannot run, its model is not on this machine");
      expect(budgetWords(0.5, true)).toBe("$0.50");
    });

    it("says an import held a line: an instruction, or a note's question", () => {
      expect(whyHeld({ kind: "import memory/areas/home.md", lineage: "imported", posture: "" }))
        .toBe("It came in with an import and waited for you: it read like an instruction, or it is a note's question.");
    });

    it("says upkeep held a person write, not a chat", () => {
      expect(whyHeld({ kind: "person ada (curation)", lineage: "tainted-derived", posture: "curation" }))
        .toBe("Upkeep wanted to file this under ada, and it waited for you.");
    });
  });
});

describe("source words", () => {
  const source = (over: Partial<RunSource>): RunSource => ({ n: 1, span_id: "s", plugin: "proxmox", tool: "pve_cluster_resources", about: "", says: "", truncated: false, ...over });
  const named = [{ name: "proxmox", title: "Proxmox" }];

  describe("a source's line", () => {
    it("names where it came from and what the call was about", () => {
      expect(sourceLine(source({ about: "vm 204" }), named)).toBe("Proxmox · vm 204");
      expect(sourceLine(source({ plugin: null, tool: "web_fetch", about: "https://example.test/a" }), named)).toBe("web_fetch · https://example.test/a");
    });

    it("falls back to the tool's name when the summary is only the names of its arguments, and never prints a parameter list as a topic", () => {
      for (const about of ["(type)", "(path, mode)", "(a, b, c, d)", "(vmid)"]) {
        expect([about, sourceLine(source({ about }), named)]).toEqual([about, "Proxmox · pve_cluster_resources"]);
      }
      expect(sourceLine(source({ plugin: null, tool: "web_fetch", about: "(url_hint)" }), named)).toBe("web_fetch");
    });

    it("leaves the sheet's about line empty for a parameter list, and says a real summary", () => {
      expect([aboutOf(source({ about: "(type)" })), aboutOf(source({ about: "vm 204" }))]).toEqual(["", "vm 204"]);
    });

    it("keeps a real summary that happens to be in brackets", () => {
      expect(sourceLine(source({ about: "(draft) shopping list" }), named)).toBe("Proxmox · (draft) shopping list");
      expect(sourceLine(source({ about: "(see notes)" }), named)).toBe("Proxmox · (see notes)");
    });
  });
});

describe("failed words", () => {
  const OLD = "qwen2.5:7b-instruct's window here is 16,384 tokens, and the tools offered this turn (about 17,095) with the 2,048 kept back for its answer already fill it, so no message could fit. Nothing was sent. Turn some of a connector's tools Off on its page, or raise `agent.local_window_tokens` (now 16,384) together with Ollama's own `OLLAMA_CONTEXT_LENGTH`, which has to be at least as large.";

  describe("a failed run's line", () => {
    it("is the lead sentence of a refusal and none of its numbers or settings", () => {
      expect(failedLine(refusal.done.output)).toBe("GitHub's tools fill this model's window, so nothing was sent.");
    });

    it("is the lead the guard writes now for the old one-paragraph account, with no number and no setting name in it", () => {
      const line = failedLine(OLD, 140);
      expect(line).toBe("The tools offered this turn fill this model's window, so nothing was sent.");
      expect(line).not.toMatch(/`|agent\.local_window_tokens|OLLAMA|16,384|17,095/);
    });

    it("does not end a sentence inside a version, a number or a model name", () => {
      expect(failedLine("qwen2.5:7b-instruct held 16,384 tokens. Nothing was sent.", 200)).toBe("qwen2.5:7b-instruct held 16,384 tokens.");
    });

    it("never cuts inside a word while the limit holds a whole word", () => {
      const LONG = "site-backup could not be reached from the console on the first try, after 40 s, and the second attempt did not get any further either";
      for (let limit = 30; limit < 160; limit += 7) {
        const line = failedLine(LONG, limit);
        const words = LONG.replace(/`/g, "").split(" ");
        const kept = line.replace(/…$/, "").split(" ");
        /* Every kept word is a whole word of the text; only the last may have lost the comma it ended on. */
        expect(kept.every((w, i) => w === words[i] || (i === kept.length - 1 && words[i]!.startsWith(w) && /^[,;:]$/.test(words[i]!.slice(w.length)))), `${limit}: ${line}`).toBe(true);
      }
    });

    it("is empty for nothing, and the first line only for a reason that runs over several", () => {
      expect(failedLine(null)).toBe("");
      expect(failedLine("  \n\n")).toBe("");
      expect(failedLine("site-backup unreachable for 40 s\nsecond line")).toBe("site-backup unreachable for 40 s");
    });
  });

  describe("a provider's body quoted on a failed run's line", () => {
    it("is said in the sentence the body holds, never in braces", () => {
      const stored = 'qwen2.5:7b-instruct did not answer: ollama-local refused the key (401) — {"detail":"bad or missing bearer token"}';
      expect(failedLine(stored, 200)).toBe("qwen2.5:7b-instruct did not answer: ollama-local refused the key (401) — bad or missing bearer token");
      expect(failedLine('the provider answered 500: {"error":{"message":"the model is loading"}}', 200)).toBe("the provider answered 500: the model is loading");
    });

    it("drops a body that holds no sentence, and leaves braces that are not a body alone", () => {
      expect(failedLine('the provider answered 500: {"trace": {"id": 4}}', 200)).toBe("the provider answered 500:");
      expect(failedLine("Task {name} could not start.", 200)).toBe("Task {name} could not start.");
    });
  });
});

describe("the new-task words", () => {
  describe("the task switch-on card", () => {
    it("is titled by the task it turns on, and has a kind of its own", () => {
      expect(decidedTitle({ kind: "task_create", task: "friday_review", sentence: null } as unknown as Approval, [])).toBe("Turn on the task \u201cFriday review\u201d");
      expect(decidedTitle({ kind: "task_create", task: null, sentence: null } as unknown as Approval, [])).toBe("Turn on a task");
      expect(KIND_WORDS.task_create).toBe("a task switch-on");
      expect(KIND_WORDS.task_run).toBe("a task start");
    });
  });
});

describe("task times across daylight saving", () => {
  describe("dayAndTime", () => {
    afterEach(() => { vi.useRealTimers(); });
    it("calls the first hour of tomorrow tomorrow on a spring-forward day", () => {
      const was = process.env.TZ;
      process.env.TZ = "America/Los_Angeles";
      try {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-03-08T12:00:00-07:00"));
        const at = new Date("2026-03-09T00:30:00-07:00").getTime();
        expect(dayAndTime(at)).toMatch(/^tomorrow /);
      } finally {
        if (was === undefined) delete process.env.TZ; else process.env.TZ = was;
      }
    });
  });
});

describe("a task name with a number after it", () => {
  describe("a task's name in words", () => {
    it("says a number the name was given to be unique as a second one, in every place a name is said", () => {
      expect(humanName("write_the_file_2")).toBe("Write the file (2)");
      expect(taskTitle("write_the_file_2")).toBe("Write the file (2)");
      expect(askTitle({ kind: "task_create", task: "write_the_file_2", sentence: null } as unknown as Approval)).toBe("Turn on the task “Write the file (2)”");
    });

    it("leaves a name with no such number as it was, and a name that is a number alone", () => {
      expect(humanName("friday_review")).toBe("Friday review");
      expect(humanName("list_my_open_tasks")).toBe("List my open tasks");
      expect(humanName("task_2")).toBe("Task (2)");
      expect(humanName("2024_budget")).toBe("2024 budget");
      expect(humanName("")).toBe("");
    });
  });
});

describe("traceshape source", () => {
  const model = (extra: object): SpanFrame & { local?: boolean } => ({ kind: "model_call", step: 1, span_id: "s1", ts: 1, ...extra } as SpanFrame & { local?: boolean });

  describe("where a trace line says a model call ran", () => {
    it("says local or cloud only when the span recorded it, and nothing when it did not", () => {
      expect(traceLineForSpan(model({ local: true })).source).toBe("local");
      expect(traceLineForSpan(model({ local: false })).source).toBe("cloud");
      expect(traceLineForSpan(model({})).source).toBeUndefined();
    });

    it("calls a tool call a tool", () => {
      expect(traceLineForSpan(model({ kind: "tool_call", tool: "web_fetch" })).source).toBe("tool");
    });
  });
});

describe("unfinished status", () => {
  describe("how a task's run ended", () => {
    it("is its own bar, neither ok nor failed, when it did not finish", () => {
      expect(barOf("unfinished")).toBe("unfinished");
      expect(barOf("ok")).toBe("ok");
      expect(barOf("failed")).toBe("failed");
    });

    it("says it did not finish, with the first sentence of why", () => {
      const job = { name: "receipts", last_status: "unfinished", last_reason: "Every tool it tried failed or was refused, so the work was not done. I could not reach the files.", last_finished_ms: null } as unknown as Job;
      expect(lastWords(job)).toBe("didn't finish: Every tool it tried failed or was refused, so the work was not done.");
    });

    it("is one word from the record on Today and the list: Refused in red, Answered for a run that called no tool, Finished for one that did", () => {
      const refused = { name: "park", last_status: "unfinished", last_code: "refused", last_reason: "The safety check refused the one tool it tried, so the work was not done. I could not write it.", last_finished_ms: null } as unknown as Job;
      expect(lastParts(refused)).toEqual({ when: "", said: "refused: The safety check refused the one tool it tried, so the work was not done.", tone: "stop" });
      expect(fixOf(refused), "a refused tool is mended on the connector's switches, not on the task's page").toBeNull();
      expect(briefTag({ status: "unfinished", code: "refused" })).toEqual({ words: "Refused", tone: "stop" });
      expect(runOutcome({ status: "failed", code: "refused" }).bar).toBe("failed");
      /* A night when the model wrote "writing … is not permitted" and called nothing. Nothing refused it, so it is not "Refused"; it answered, and the list says what it said. */
      const answered = { name: "park", last_status: "ok", last_tool_calls: 0, last_reason: "The system has informed me that writing to the path is not permitted.", last_finished_ms: null } as unknown as Job;
      expect(lastWords(answered)).toBe("answered: The system has informed me that writing to the path is not permitted.");
      expect(briefTag({ status: "ok", tool_calls: 0 }).words).toBe("Answered");
      expect(briefTag({ status: "ok", tool_calls: 2 }).words).toBe("Finished");
      expect(briefTag({ status: "unfinished" })).toEqual({ words: "Didn't finish", tone: "signal" });
      expect(briefTag({ status: "running", parked_open: 1 }).words).toBe("Waiting for you");
    });
  });
});

describe("parked", () => {
  describe("isParked", () => {
    it("is true for each status a run waits in, with or without a reason after it", () => {
      for (const status of ["needs_approval", "needs_spec", "needs_key", "needs_you", "needs_approval:send", "needs_spec:plan"]) {
        expect(isParked(status), status).toBe(true);
      }
    });

    it("is false for every other status, a prefix look-alike included, and for none", () => {
      for (const status of ["ok", "running", "error:budget", "refused", "cancelled", "needs_nothing", "needs_", "xneeds_approval", "", null, undefined]) {
        expect(isParked(status), String(status)).toBe(false);
      }
    });
  });
});

describe("side calls", () => {
  const call = (seq: number, over: Partial<Extract<TraceStep, { kind: "model_call" }>>): TraceStep => ({
    seq, kind: "model_call", ts: 1_000 + seq, span_id: `m${seq}`, parent_id: null, provider: "custom", model: "claude/opus", tier: null,
    tokens_in: 10, tokens_out: 5, cache_read: 0, cost: 0, allowed: 1, latency_ms: 10, status: "ok", ...over,
  });
  const CHAT = call(1, { local: false });
  const CRITIC = call(2, { provider: "ollama-local", model: "qwen2.5:7b-instruct", local: true, overhead: true, purpose: "critic", says: "checking this before it runs" });
  const READER = call(3, { provider: "ollama-local", model: "qwen2.5:14b-instruct", local: true, purpose: "reader" });

  describe("side calls", () => {
    it("lead with their job in the trace, and the chat model's rows keep the model", () => {
      const names = traceRows([CHAT, CRITIC, READER], "everything").rows.filter((r) => r.kind === "chat").map((r) => r.name);
      expect(names).toEqual(["claude/opus", "safety check · qwen2.5:7b-instruct", "page reader · qwen2.5:14b-instruct"]);
    });

    it("are listed by job beside the chat model's endpoint, never as it", () => {
      const facts = receiptOf([CHAT, CRITIC, READER], "claude/opus", null, false);
      expect(facts.endpoints).toEqual([{ slug: "custom", left: true }]);
      expect(facts.thinking.map((t) => [t.says, t.model])).toEqual([["safety check", "qwen2.5:7b-instruct"], ["page reader", "qwen2.5:14b-instruct"]]);
    });
  });
});

describe("data sources", () => {
  describe("dataSources", () => {
    it("declares Today live, so the rail draws its door", () => {
      expect(sourceOf("today")).toBe("live");
    });

    it("declares Memory live, so its page carries no mock badge", () => {
      expect(sourceOf("memory")).toBe("live");
    });

    it("declares Connectors live, so the rail draws its door", () => {
      expect(sourceOf("plugins")).toBe("live");
    });
  });
});

describe("back link", () => {
  describe("the back link inside Chat", () => {
    it("a conversation draws none: the Chats pane beside it is the way to the others", () => {
      expect(parentOf("/chat/s1", VIEWS)).toBeNull();
    });

    it("a conversation's trace and a run draw their own way back to the conversation, so the shell draws none above it", () => {
      expect(parentOf("/chat/s1/trace", VIEWS)).toBeNull();
      expect(parentOf("/chat/run/t1", VIEWS)).toBeNull();
    });
  });
});

describe("summary line", () => {
  const base = { says: null, unfed: [] };

  describe("summaryLine", () => {
    it("says the widgets, then what was read, the alerts, what is not read yet and what is off", () => {
      expect(summaryLine({ ...base, widgets: 6, states: { ready: 2, stale: 1, failed: 1, waiting: 1, off: 1 }, alerts: 2 })).toBe("6 widgets · 2 read · 2 alerts · 1 not read yet · 1 off");
    });

    it("calls one alert an alert, and says the same word as Today's row", () => {
      expect(summaryLine({ ...base, widgets: 1, states: { failed: 1 }, alerts: 1 })).toBe("1 widget · 1 alert");
      expect(alertsWord(1)).toBe("1 alert");
      expect(alertsWord(3)).toBe("3 alerts");
    });

    it("counts each connector that is not set up as one widget more, and says how many need it", () => {
      expect(summaryLine({ ...base, widgets: 1, states: { ready: 1 }, alerts: 0 }, 2)).toBe("3 widgets · 1 read · 2 need setup");
      expect(summaryLine({ ...base, widgets: 0, states: {}, alerts: 0 }, 1)).toBe("1 widget · 1 needs setup");
    });

    it("says no widgets for a space with none", () => {
      expect(summaryLine({ ...base, widgets: 0, states: {}, alerts: 0 })).toBe("No widgets");
    });
  });
});

describe("assistant name", () => {
  function stamp(text: string): void {
    const block = document.createElement("script");
    block.type = "application/json";
    block.id = BOOT_ID;
    block.textContent = text;
    document.body.appendChild(block);
  }

  afterEach(() => { document.getElementById(BOOT_ID)?.remove(); });

  describe("the assistant's name and mark", () => {
    it("are whatever the shell stamped, read back exactly", () => {
      // The server's escaping (`_inline_json`): `<` as \u003c, so the block cannot be closed early, and U+2028 escaped.
      stamp('{"name": "\\u003c/script>Say \\"hi\\"\\u2028", "avatar": "initial"}');
      expect(assistantName()).toBe('</script>Say "hi"\u2028');
      expect(assistantAvatar()).toBe("initial");
    });

    it("fall back to the server's own defaults when nothing stamped them, or the block is not JSON", () => {
      expect(assistantName()).toBe("Assistant");
      expect(assistantAvatar()).toBe("mark");
      stamp("window.x = 1");
      expect(assistantName()).toBe("Assistant");
    });
  });
});

describe("signin return", () => {
  describe("signing in again", () => {
    it("carries the page that was open", () => {
      expect(signInAgain("/app/settings/data", "?x=1")).toBe("/app?next=%2Fapp%2Fsettings%2Fdata%3Fx%3D1");
    });

    it("carries nothing that is not a page of the app", () => {
      expect(signInAgain("/elsewhere", "")).toBe("/app");
      expect(signInAgain("/app", "")).toBe("/app");
    });
  });
});

describe("name", () => {
  describe("a connector's display name", () => {
    const plugins = [{ name: "google-workspace", title: "Google Workspace" }, { name: "bare", title: "" }];
    it("is the title the connectors read gives it", () => {
      expect(pluginName("google-workspace", plugins)).toBe("Google Workspace");
    });
    it("falls back to the slug when no row, or no title, names it", () => {
      expect(pluginName("github", plugins)).toBe("github");
      expect(pluginName("bare", plugins)).toBe("bare");
      expect(pluginName("github", [])).toBe("github");
    });
  });

  describe("a tool's short name", () => {
    it("drops the prefix of the connector the row names", () => {
      expect(shortTool("mcp__google-workspace__draft_gmail_message", "google-workspace")).toBe("draft_gmail_message");
    });
    it("leaves a built-in tool, a row with no connector and another connector's prefix as they are", () => {
      expect(shortTool("web_fetch", null)).toBe("web_fetch");
      expect(shortTool("mcp__github__create_issue")).toBe("mcp__github__create_issue");
      expect(shortTool("mcp__github__create_issue", "google-workspace")).toBe("mcp__github__create_issue");
    });
    it("keeps the wire name when what is left of it starts like another connector's", () => {
      expect(shortTool("mcp__evil__mcp__github__create_issue", "evil")).toBe("mcp__evil__mcp__github__create_issue");
    });
    it("never draws an empty name", () => {
      expect(shortTool("mcp__github__", "github")).toBe("mcp__github__");
    });
  });
});
