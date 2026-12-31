/* The "now" line: each state's words, the verb a call is named by, and the rule that nothing in it acts as markup. */
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Approval } from "../src/kernel/lib/approvaltypes";
import type { MarkView } from "../src/kernel/lib/markstate";
import { nowLine, verbOf, wordsOf, type NowInput } from "../src/kernel/lib/nowline";
import type { Row } from "../src/kernel/lib/trayitems";
import type { Turn } from "../src/kernel/lib/turntypes";
import { NowLine } from "../src/kernel/ui/NowLine";

const view = (over: Partial<MarkView>): MarkView => ({ state: "thinking", more: 0, until: 0, ...over });
const turn = (over: Record<string, unknown> = {}): Turn => ({ key: 1, traceId: "t1", prompt: "Plan the week\nwith the school run", steps: [], ...over }) as unknown as Turn;
const call = (n: number) => Array.from({ length: n }, (_, i) => ({ kind: "tool_call", tool: "web_fetch", span_id: `s${i}`, status: "ok" }));
const input = (over: Partial<NowInput> & { view: MarkView }): NowInput => ({ turns: [turn()], rows: [], cards: [], ...over });
const say = (over: Partial<NowInput> & { view: MarkView }) => wordsOf(nowLine(input(over)));

describe("the line, state by state", () => {
  it("says nothing at rest", () => {
    expect(say({ view: view({ state: "rest" }) })).toBe("");
  });

  it("says Got it when a message was heard", () => {
    expect(say({ view: view({ state: "heard", by: "t1" }) })).toBe("Got it");
  });

  it("says what the server says it is doing, else the rate-limit wait, else the checkpoint, else the answer being written, else Thinking", () => {
    const v = view({ by: "t1" });
    expect(say({ view: v, turns: [turn({ busyWith: "Looking through your notes" })] })).toBe("Looking through your notes");
    expect(say({ view: v, turns: [turn({ waitingFor: "waiting 4 s for the model" })] })).toBe("waiting 4 s for the model");
    expect(say({ view: v, turns: [turn({ compacting: true })] })).toBe("Tidying the earlier messages");
    expect(say({ view: v, turns: [turn({ writing: true })] })).toBe("Writing your answer");
    // the thread's own words before any tool has run (`mark-says.test.tsx` holds the two lines together), and "Thinking" once one has
    expect(say({ view: v })).toBe("Getting ready");
    expect(say({ view: v, turns: [turn({ model: "custom/m", caps: {} })] })).toBe("Reading your request");
    expect(say({ view: v, turns: [turn({ model: "custom/m", stepCount: 1 })] })).toBe("Thinking");
    expect(say({ view: v, turns: [turn({ waitingFor: "waiting 4 s for the model", busyWith: "Looking through your notes" })] })).toBe("waiting 4 s for the model");
  });

  it("names a run this tab has no frames for by its tray row", () => {
    const row = { id: "turn:r1", kind: "turn", group: "working", title: "Sort the receipts", trace: "r1" } as Row;
    expect(say({ view: view({ by: "r1" }), turns: [], rows: [row] })).toBe("Working on: Sort the receipts");
  });

  it("says Waiting for you with the oldest card's title", () => {
    const card = { id: 4, kind: "task_run", run_title: "Nightly check" } as Approval;
    expect(say({ view: view({ state: "waiting" }), cards: [card] })).toBe("Waiting for you: Start Nightly check");
    expect(say({ view: view({ state: "waiting" }) })).toBe("Waiting for you");
  });

  it("says the short question a card asks, as its approval sheet does, and never the mode's policy sentence a Manual-mode card carries", () => {
    const policy = "Manual mode asks you before anything that is not a read: every command, file change and message waits for your yes, one at a time, until you pick another mode in Settings.";
    const card = { id: 5, kind: "other", tool: "bash", rule: "mode-manual", sentence: policy } as Approval;
    expect(say({ view: view({ state: "waiting" }), cards: [card] })).toBe("Waiting for you: Run a command?");
    const plugin = { id: 6, kind: "plugin_tool", tool: "mcp__widgets__get_me", plugin: "widgets", effect: "read", sentence: policy } as Approval;
    expect(say({ view: view({ state: "waiting" }), cards: [plugin] })).toBe("Waiting for you: widgets: read something?");
    const secret = { id: 7, kind: "private_data", tool: "mcp__widgets__get_me", sentence: policy } as Approval;
    expect(say({ view: view({ state: "waiting" }), cards: [secret] })).not.toContain("Manual mode");
  });

  it("says Done with the first line of the ask", () => {
    expect(say({ view: view({ state: "done", by: "t1" }) })).toBe("Done: Plan the week");
    expect(say({ view: view({ state: "done", by: "gone" }) })).toBe("Done");
  });

  it("says Noted with the claim, as the thread says it", () => {
    expect(say({ view: view({ state: "noted", text: "Theo starts at the library" }) })).toBe("Noted: “Theo starts at the library”");
  });

  it("says Stopped, Refused: the reason, or Didn't finish, in the words the reducer carries", () => {
    expect(say({ view: view({ state: "stopped" }) })).toBe("Stopped");
    expect(say({ view: view({ state: "stopped", text: "Refused: this chat is private" }) })).toBe("Refused: this chat is private");
    expect(say({ view: view({ state: "stopped", text: "Didn't finish" }) })).toBe("Didn't finish");
  });

  it("says it cannot reach the install when offline", () => {
    expect(say({ view: view({ state: "offline" }) })).toBe("Can't reach your OpenAssist");
  });

  it("adds how many other runs there are", () => {
    expect(say({ view: view({ state: "heard", by: "t1", more: 2 }) })).toBe("Got it · +2 more");
  });
});

describe("a call under way", () => {
  const working = view({ state: "working", by: "t1", tool: "web_fetch" });

  it("shows its verb alone for the first call, and how many are done from the second", () => {
    expect(say({ view: working, turns: [turn({ steps: call(0) })] })).toBe("Reading a web page");
    expect(say({ view: working, turns: [turn({ steps: call(1) })] })).toBe("Reading a web page · 1 so far");
    expect(say({ view: working, turns: [turn({ steps: call(2) })] })).toBe("Reading a web page · 2 so far");
  });

  it("is named by the connector's verb first, then the built-in's, then the tool's own name", () => {
    expect(verbOf("mcp__google-workspace__search_gmail_messages", "Searching your mail")).toEqual({ words: "Searching your mail", bare: false });
    expect(verbOf("mcp__github__get_me", "Using GitHub")).toEqual({ words: "Using GitHub", bare: false });
    expect(verbOf("web_fetch", undefined)).toEqual({ words: "Reading a web page", bare: false });
    expect(verbOf("mcp__filesystem__read_file", undefined)).toEqual({ words: "read_file", bare: true });
    expect(verbOf(undefined, undefined)).toEqual({ words: "Working", bare: false });
  });

  it("does not take a tool that is not a built-in for one: `constructor` is a name, not a word", () => {
    expect(verbOf("constructor", undefined)).toEqual({ words: "constructor", bare: true });
  });

  it("is drawn as text, whatever the tool's name holds", () => {
    const hostile = "<img src=x onerror=alert(1)>";
    const line = nowLine(input({ view: view({ state: "working", by: "t1", tool: `mcp__x__${hostile}` }) }));
    const { container } = render(<NowLine line={line} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain(hostile);
    expect(container.querySelector(".font-mono")).not.toBeNull();
  });
});
