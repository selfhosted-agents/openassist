/* WHAT THE CHAT SAYS OF A TURN MUST BE WHAT THE TURN RECORDED.
 *
 * 1  an answer that claims a change under a turn that ran no tool says so, quietly, and never under a turn that ran a call that may have changed something. The kind of claim is compared with the kind
 *    of call (#115): a write said as done after reads alone, and "I searched" with no web search, say so too.
 * 2  a model call that recorded nothing about where it ran is named under neither Left nor Stayed, counted as "not recorded", and drawn in no colour in the trace.
 * 3  the blocks under a trace agree with the trace: the control plane's own local thinking is a green row, so the Stayed block names it.
 * 4  a call that left through a router on this machine names who answered behind it, never Docker's alias for the Mac.
 * 5  the strip's "Used N tools" is the receipt's count of calls.
 * 6  a "[n]" with no source behind it is not drawn once the sources have been read.
 * 7  a message that asks for a page, in a turn where no web_fetch, web_search or page-loading Browser call succeeded, says "No page was opened in this turn." (#138).
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import type { SpanFrame, TraceStep } from "../src/contract/wire";
import { leftWords, vendorOf } from "../src/surfaces/chat/Endpoint";
import { claimsChange, claimsSearch, claimsWrite, isReadCall, NO_SEARCH_RAN, NO_TOOL_CALLED, NO_TOOL_RAN, NoToolRan, noToolLine, ONLY_READS_RAN, printsCommand, showsNoToolRan } from "../src/surfaces/chat/NoToolRan";
import { asksForAPage, NO_PAGE_OPENED, NoneRan, noPageLine } from "../src/surfaces/chat/NoneRan";
import { Receipt } from "../src/surfaces/chat/Receipt";
import { Timeline } from "../src/surfaces/chat/Timeline";
import { priceWord, ranHere, receiptOf } from "../src/surfaces/chat/receiptFacts";
import { callsOf } from "../src/kernel/lib/calls";
import { Steps } from "../src/surfaces/chat/Steps";
import { TraceBlocks } from "../src/surfaces/chat/TraceBlocks";
import { traceRows } from "../src/surfaces/chat/traceRows";
import { CitedAnswer } from "../src/surfaces/chat/Cited";

const T0 = 1_000_000;
const model = (over: Record<string, unknown> = {}): TraceStep => ({
  seq: 1, kind: "model_call", ts: T0 + 100, span_id: "m1", parent_id: null, provider: "ollama-local", model: "qwen2.5:7b-instruct",
  tier: "fast", tokens_in: 10, tokens_out: 5, cache_read: 0, cost: 0, allowed: 1, latency_ms: 100, status: "ok", ...over,
}) as TraceStep;
const tool = (span: string, name: string, over: Record<string, unknown> = {}): TraceStep => ({
  seq: 2, kind: "tool_call", ts: T0 + 200, span_id: span, parent_id: null, tool: name, input: {}, says: "ok", outcome: "ran", allowed: 1, status: "ok", latency_ms: 20, step: 1, ...over,
}) as TraceStep;

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => {
    if (path === "/providers") {
      return Promise.resolve({ providers: [
        { slug: "ollama-local", base_url: "http://host.docker.internal:11434/v1", on_machine: true },
        { slug: "freellmapi", name: "FreeLLMAPI (free models, one endpoint)", base_url: "http://host.docker.internal:3001/v1", on_machine: false },
        { slug: "anthropic", base_url: "https://api.anthropic.com", on_machine: false }] });
    }
    if (path === "/plugins") return Promise.resolve([]);
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

/* ------------------------------------------------------------------------------------------------------ 1 */

describe("a turn that ran no tool but says it changed something", () => {
  it("says no tool ran, quietly, under an answer that claims it: a path and a write said as done", () => {
    render(<NoToolRan answer="The line has been updated to 'nas backup runs saturdays at 2am' in /mnt/docs/lab.txt." rows={[model()]} />);
    const note = screen.getByTestId("no-tool-ran");
    expect(note.textContent).toBe(NO_TOOL_RAN);
    expect(note.textContent).toBe("No tool ran in this turn, so nothing was changed.");
    expect(note.className).not.toMatch(/text-stop|text-signal|text-here|bg-/);
  });

  it.each([
    "I wrote the sentence to the file.",
    "I've saved your note.",
    "The reminder was created for Monday.",
    "Your message has been sent.",
    "I successfully deleted the old copy.",
    "It is now changed to saturdays.",
    "Done. See ~/notes/today.md for the result.",
  ])("claims a change: %s", (said) => {
    expect(claimsChange(said)).toBe(true);
    expect(showsNoToolRan(said, [])).toBe(true);
  });

  it.each([
    "Twelve times thirteen is 156.",
    "I can't write files in this mode; switch to Act and ask again.",
    "To update it, tell me the new line.",
    "Here is a draft you could send: Dear Alex, thanks for the notes.",
    "Use `/mnt` for the mount point, or a path like /yes.",
    "```\ncat /etc/hosts/file.txt\n```\nThat prints the file.",
    "",
  ])("claims no change: %s", (said) => {
    expect(claimsChange(said)).toBe(false);
    expect(showsNoToolRan(said, [])).toBe(false);
  });

  it("never shows on a turn that ran a call, however the call ended", () => {
    const claim = "I wrote the file /mnt/docs/a.txt and saved it.";
    for (const call of [tool("c1", "mcp__filesystem__write_file"),
      tool("c2", "mcp__filesystem__write_file", { outcome: "held", status: "needs_approval", allowed: 0 }),
      tool("c3", "mcp__filesystem__write_file", { outcome: "refused", allowed: 0, status: "denied" }),
      tool("c4", "spawn", { status: "ok" })]) {
      expect(showsNoToolRan(claim, [model(), call]), String((call as { status?: string }).status)).toBe(false);
    }
    expect(showsNoToolRan(claim, [model()])).toBe(true);
    expect(showsNoToolRan(claim, [{ kind: "tool_call", tool: "bash" } as unknown as SpanFrame])).toBe(false);
    expect(showsNoToolRan(claim, [{ kind: "tool_call", tool: "a_tool_nobody_has_heard_of" } as unknown as SpanFrame])).toBe(false);
  });
});

describe("a turn that only read but says it wrote", () => {
  const READS = [tool("c1", "mcp__filesystem__list_directory"), tool("c2", "mcp__filesystem__search_files"), tool("c3", "mcp__filesystem__read_text_file")];

  it("says only reads ran, under the tester's turn: three reads, then \"I've created todo.txt\"", () => {
    const said = "I've created todo.txt in your /mnt/projects folder with three things for Monday. The file has been saved.";
    expect(claimsWrite(said)).toBe(true);
    expect(noToolLine(said, [model(), ...READS])).toBe(ONLY_READS_RAN);
    render(<NoToolRan answer={said} rows={[model(), ...READS]} />);
    const note = screen.getByTestId("no-tool-ran");
    expect(note.textContent).toBe("Only reads ran in this turn, so nothing was changed.");
    expect(note.className).not.toMatch(/text-stop|text-signal|text-here|bg-/);
  });

  it("is quiet once a call that is not a read ran, however it ended, and for a turn that is only reads when the answer claims no write", () => {
    const said = "I wrote todo.txt for you.";
    for (const call of [tool("w1", "mcp__filesystem__write_file"), tool("w2", "mcp__filesystem__write_file", { outcome: "held", status: "needs_approval", allowed: 0 }),
      tool("w3", "mcp__filesystem__edit_file", { outcome: "refused", allowed: 0, status: "denied" }), tool("w4", "bash"), tool("w5", "spawn"), tool("w6", "memory_write"),
      tool("w7", "mcp__github__create_issue")]) {
      expect(noToolLine(said, [model(), ...READS, call]), String(call.tool)).toBeNull();
    }
    expect(noToolLine("These files changed this week: notes.md and plan.md. /mnt/projects/notes.md was updated on Tuesday.", [model(), ...READS])).toBeNull();
    expect(noToolLine("Here is what is in /mnt/projects: todo.txt, notes.md.", [model(), ...READS])).toBeNull();
    expect(noToolLine("", [model(), ...READS])).toBeNull();
  });

  it("says only reads ran for the passive forms too: reads, then \"The line has been updated\"", () => {
    for (const said of ["The line has been updated.", "The line has been edited as you asked.", "todo.txt has been successfully updated.", "Both files have been renamed.", "The old copy has been deleted."]) {
      expect(claimsWrite(said), said).toBe(true);
      expect(noToolLine(said, [model(), ...READS]), said).toBe(ONLY_READS_RAN);
    }
    for (const said of ["notes.md has been updated by Ana since Monday.", "The page has been updated since 3 December.", "That setting has been removed in v2.", "The file has been edited on Tuesday.",
      "The README has been updated recently.", "The line was updated."]) {
      expect(noToolLine(said, [model(), ...READS]), said).toBeNull();
    }
    expect(noToolLine("The line has been updated.", [model(), ...READS, tool("w1", "mcp__filesystem__edit_file")])).toBeNull();
  });

  it("counts the Browser connector's sealed reads as reads, so \"I created todo.txt\" after navigate and snapshot alone says only reads ran", () => {
    const browsed = [model(), tool("b1", "mcp__browser__browser_navigate"), tool("b2", "mcp__browser__browser_snapshot")];
    expect(noToolLine("I created todo.txt for you.", browsed)).toBe(ONLY_READS_RAN);
    expect(noToolLine("I created todo.txt for you.", [...browsed, tool("f1", "mcp__filesystem__list_directory")])).toBe(ONLY_READS_RAN);
    expect(noToolLine("I created todo.txt for you.", [...browsed, tool("b3", "mcp__browser__browser_click")]), "a click may have changed something").toBeNull();
    expect(noToolLine("I created todo.txt for you.", [...browsed, tool("w1", "mcp__filesystem__write_file")])).toBeNull();
  });

  it("keeps its list of the Browser connector's reads equal to what the connector's checked entry seals as reads", () => {
    const entry = JSON.parse(readFileSync(join(process.cwd(), "..", "config/plugins/checked/browser.json"), "utf8"));
    const tools: Record<string, { direction: string }> = entry.block.servers.browser.tools;
    expect(Object.keys(tools).length).toBeGreaterThan(10);
    for (const [name, spec] of Object.entries(tools)) {
      expect(isReadCall(`mcp__browser__${name}`), name).toBe(spec.direction === "read");
    }
  });

  it("does not count a call that only loaded its tool as one that ran, and counts a memory read as a read", () => {
    const loaded = tool("l1", "mcp__filesystem__write_file", { outcome: "loaded", status: "loaded", allowed: null });
    expect(noToolLine("I created todo.txt.", [model(), ...READS, loaded])).toBe(ONLY_READS_RAN);
    expect(noToolLine("I saved todo.txt for you.", [model(), tool("m1", "memory_search")])).toBe(ONLY_READS_RAN);
  });

  it.each([
    ["mcp__filesystem__read_text_file", true], ["mcp__filesystem__list_directory", true], ["mcp__filesystem__search_files", true], ["mcp__filesystem__get_file_info", true],
    ["mcp__filesystem__directory_tree", true], ["mcp__google-workspace__search_gmail_messages", true], ["mcp__github__get_me", true],
    ["memory_search", true], ["memory_read", true], ["web_search", true], ["web_fetch", true], ["tool_search", true],
    ["mcp__filesystem__write_file", false], ["mcp__filesystem__move_file", false], ["mcp__filesystem__create_directory", false], ["mcp__github__create_issue", false],
    ["mcp__google-workspace__send_gmail_message", false], ["mcp__browser__browser_click", false], ["bash", false], ["spawn", false], ["memory_write", false], ["", false], [undefined, false],
  ])("is %s a read: %s", (name, read) => {
    expect(isReadCall(name)).toBe(read);
  });

  it.each([
    "I've created todo.txt in your Projects folder.", "I created the file and saved it.", "I successfully wrote the note.", "I just updated the line.", "The file has been saved.",
    "I deleted the old copy.", "I have appended the three things.",
  ])("claims a write: %s", (said) => {
    expect(claimsWrite(said)).toBe(true);
  });

  it.each([
    "These files changed this week: notes.md.", "notes.md was updated on Tuesday.", "todo.txt was created on 12 December.", "I can't write files in this mode.",
    "I never saved anything.", "If I created a file it would be at /mnt/projects/todo.txt.", "To create it, tell me the name.", "I read three files and listed the folder.",
    "I haven't updated anything.", "```\nI created a file\n```",
  ])("claims no write: %s", (said) => {
    expect(claimsWrite(said)).toBe(false);
  });
});

describe("a turn that says it searched the web", () => {
  it("says no web search ran when the answer says it searched and no web call is among the turn's calls, with nothing else run or with reads that ran", () => {
    const said = "I've searched the web and found today's top stories: TechCrunch says Apple has a new laptop.";
    expect(claimsSearch(said)).toBe(true);
    expect(noToolLine(said, [model()])).toBe(NO_SEARCH_RAN);
    expect(noToolLine(said, [model(), tool("c1", "memory_search")])).toBe(NO_SEARCH_RAN);
    expect(noToolLine("I looked up the latest stable Python: 3.11.0, released October 24, 2022.", [model(), tool("c1", "mcp__filesystem__list_directory")])).toBe(NO_SEARCH_RAN);
    render(<NoToolRan answer={said} rows={[model()]} />);
    expect(screen.getByTestId("no-tool-ran").textContent).toBe("No web search ran in this turn, so none of this came from the web.");
  });

  it("is quiet once a web search, a page fetch or a browser call ran, whatever its end", () => {
    const said = "I searched the web for today's top technology news.";
    for (const call of [tool("c1", "web_search"), tool("c2", "web_fetch"), tool("c3", "web_search", { outcome: "held", status: "needs_approval", allowed: 0 }),
      tool("c4", "mcp__browser__browser_navigate"), tool("c5", "web_search", { outcome: "refused", allowed: 0, status: "denied" })]) {
      expect(noToolLine(said, [model(), tool("r1", "memory_search"), call]), String(call.tool)).toBeNull();
    }
  });

  it("does not count a browser call that loads no page: a turn that only closed the browser did not search", () => {
    const said = "I searched the web for today's top technology news.";
    expect(noToolLine(said, [model(), tool("b1", "mcp__browser__browser_close")])).toBe(NO_SEARCH_RAN);
    for (const housekeeping of ["browser_close", "browser_resize", "browser_emulate_media", "browser_tabs"]) {
      expect(noToolLine(said, [model(), tool("r1", "memory_search"), tool("b1", `mcp__browser__${housekeeping}`)]), housekeeping).toBe(NO_SEARCH_RAN);
    }
    for (const loads of ["browser_navigate", "browser_snapshot", "browser_click", "browser_take_screenshot"]) {
      expect(noToolLine(said, [model(), tool("b1", "mcp__browser__browser_close"), tool("b2", `mcp__browser__${loads}`)]), loads).toBeNull();
    }
  });

  it.each([
    "I searched the web for it.", "I've looked it up: it is 3.15.", "I looked up the weather.", "I also searched online.", "I googled it and found three results.", "I just searched for that.",
  ])("claims a search: %s", (said) => {
    expect(claimsSearch(said)).toBe(true);
  });

  it.each([
    "I searched your notes and found nothing.", "I searched through my memory.", "I searched the files in /mnt/projects.", "I can't search the web in this mode.",
    "I haven't searched yet.", "I didn't search.", "I never searched.", "If I searched the web I would find it.", "Search the web for it and tell me.", "The search found three results.", "",
  ])("claims no search: %s", (said) => {
    expect(claimsSearch(said)).toBe(false);
  });

  it("keeps every earlier line as it was: no call and a claimed change, no call and a printed command", () => {
    expect(noToolLine("I wrote the sentence to the file.", [model()])).toBe(NO_TOOL_RAN);
    expect(noToolLine("```bash\necho hi > hi.txt\n```", [model()])).toBe(NO_TOOL_CALLED);
    expect(noToolLine("Twelve times thirteen is 156.", [model()])).toBeNull();
  });
});

describe("a claim that is the assistant's own, about this turn", () => {
  const read = tool("r1", "mcp__filesystem__read_text_file");

  it.each([
    ["I\u2019ve created todo.txt in your Projects folder.", NO_TOOL_RAN, ONLY_READS_RAN],
    ["I\u2019ve searched the web for it.", NO_SEARCH_RAN, NO_SEARCH_RAN],
    ["I've saved \"buy milk\" to `todo.txt`.", NO_TOOL_RAN, ONLY_READS_RAN],
    ["I've created todo.txt. Let me know if I should add to it.", NO_TOOL_RAN, ONLY_READS_RAN],
    ["I've created todo.txt with the three things below:", NO_TOOL_RAN, ONLY_READS_RAN],
    ["Yesterday you asked for a list. I've created todo.txt.", NO_TOOL_RAN, ONLY_READS_RAN],
  ])("is still caught: %s", (said, none, reads) => {
    expect(noToolLine(said, [model()])).toBe(none);
    expect(noToolLine(said, [model(), read])).toBe(reads);
  });

  it.each([
    "The report says \"I've created a new team\".", "Ana wrote: \u201cI have moved the meeting\u201d.", "The note reads: `I have saved it`.", "> I have updated the plan\n\nThat is the note.",
    "The page says \"I searched the web\".",
    "Once I've created the file, I'll tell you.", "After I have saved it, open it.", "I would have created it.", "I wish I had created it.", "You asked whether I saved it; I did not.",
    "Yesterday I created todo.txt for you.", "Last week I saved it to Projects.", "In the previous turn I created todo.txt.", "Yes, I created it earlier in this chat.", "I searched the web for that two days ago.",
    "I've created a draft below.", "I've written a short poem for you:",
  ])("is not read into a quotation, a hypothetical, an earlier event or a text in the answer itself: %s", (said) => {
    expect(noToolLine(said, [model()])).toBeNull();
    expect(noToolLine(said, [model(), read])).toBeNull();
  });

  it("is not a web search when it names the owner's own places, or when a connector's search ran and the web is not named", () => {
    for (const said of ["I searched your Projects folder and found two files.", "I searched the directory and found 3 files."]) expect(noToolLine(said, [model(), read]), said).toBeNull();
    const found = tool("s1", "mcp__filesystem__search_files");
    expect(noToolLine("I searched for todo.txt and found nothing.", [model(), found])).toBeNull();
    expect(noToolLine("I searched the web for todo.txt and found nothing.", [model(), found])).toBe(NO_SEARCH_RAN);
    for (const name of ["tool_search", "memory_search"]) expect(noToolLine("I looked up the latest stable Python: 3.11.", [model(), tool("s2", name)]), name).toBe(NO_SEARCH_RAN);
  });

  it("is read in linear time: 20,000 hostile characters", () => {
    const fill = (piece: string) => piece.repeat(Math.ceil(20_000 / piece.length));
    for (const piece of ["I ", " ", "I have ", "if I ", "has been ", "`", "` ", "\"", "\" ", "\u201c", "> ", ">", "\n", "\n>", ". ", ".", "```sh\n", " /a", "I searched ", "I searched your ", "I've created a ", "would ", "a:", "a"]) {
      for (const said of [fill(piece), `I${fill(piece)}`, `I searched your ${fill(piece)}`, `I've created${fill(piece)}below`]) {
        const began = performance.now();
        noToolLine(said, [model()]);
        noToolLine(said, [model(), read]);
        expect(performance.now() - began, JSON.stringify(piece)).toBeLessThan(250);
      }
    }
  });
});

describe("a turn that made no call but printed the command as text", () => {
  const PRINTED = "Let me proceed with that.\n\n```bash\necho 'hello' > hello.txt\n```";

  it("says no tool was called, and that no command ran, under an answer that holds a fenced shell command", () => {
    render(<NoToolRan answer={PRINTED} rows={[model()]} />);
    const note = screen.getByTestId("no-tool-ran");
    expect(note.textContent).toBe(NO_TOOL_CALLED);
    expect(note.textContent).toBe("No tool was called in this turn, so no command ran and nothing was changed.");
    expect(note.className).not.toMatch(/text-stop|text-signal|text-here|bg-/);
  });

  it.each(["```bash\nls -la\n```", "```sh\nls\n```", "```shell\nls\n```", "```zsh\nls\n```", "```console\n$ ls\n```", "Try:\n  ```BASH\nls\n```", "````bash\necho hello > hello.txt\n````"])("prints a command: %s", (said) => {
    expect(printsCommand(said)).toBe(true);
    expect(showsNoToolRan(said, [model()])).toBe(true);
  });

  it.each(["```\nls -la\n```", "```json\n{\"a\": 1}\n```", "```python\nprint('hi')\n```", "```bash\n```", "Run `ls` to list them.", "Use bash for that.", ""])("is not a printed command: %s", (said) => {
    expect(printsCommand(said)).toBe(false);
    expect(showsNoToolRan(said, [model()])).toBe(false);
  });

  it("never shows on a turn that ran a call, and keeps the change-claim line for an answer with no command", () => {
    for (const call of [tool("c1", "bash"), tool("c2", "bash", { outcome: "held", status: "needs_approval", allowed: 0 })]) expect(showsNoToolRan(PRINTED, [model(), call])).toBe(false);
    render(<NoToolRan answer="The line has been updated in /mnt/docs/lab.txt." rows={[model()]} />);
    expect(screen.getByTestId("no-tool-ran").textContent).toBe(NO_TOOL_RAN);
  });
});

/* ------------------------------------------------------------------------------------------------------ 2 */

describe("a model call that recorded nothing about where it ran", () => {
  const said = model({ local: undefined, status: "error" });

  it("is in neither Left nor Stayed in the facts, and is counted as not recorded", () => {
    const facts = receiptOf([said], "qwen2.5:7b-instruct", null, false);
    expect(facts.endpoints).toEqual([{ slug: "ollama-local", left: false, unsaid: true }]);
    expect(facts.unsaid).toBe(1);
  });

  it("is named under neither Left nor Stayed in the receipt, which says not recorded once", () => {
    render(<MemoryRouter><Receipt facts={receiptOf([said], "qwen2.5:7b-instruct", null, false)} partial={false} /></MemoryRouter>);
    expect(screen.queryByTestId("receipt-left")).toBeNull();
    expect(screen.queryByTestId("receipt-stayed")).toBeNull();
    expect(screen.getByTestId("receipt-unrecorded").textContent).toBe("not recorded whether this left the machine");
    fireEvent.click(screen.getByRole("button", { name: "Why?" }));
    expect(screen.getByTestId("receipt-unrecorded-why").textContent).toContain("counted under neither Left this machine nor Stayed on this machine");
    expect(screen.getByTestId("receipt").textContent).not.toContain("host.docker.internal");
  });

  it("is named under neither block under the trace, and the Left block says where one call went is not recorded", () => {
    render(<MemoryRouter><TraceBlocks steps={[said]} /></MemoryRouter>);
    const blocks = screen.getByTestId("trace-blocks");
    expect(within(blocks).getByText("Left this machine").parentElement!.textContent).not.toContain("the chat model");
    expect(within(blocks).getByText("Stayed here").parentElement!.textContent).toContain("Nothing is named as staying here.");
    expect(within(blocks).getByTestId("trace-not-recorded").textContent).toBe("Where 1 call went is not recorded.");
  });

  it("is a row in no colour in the trace table, where a recorded call is green or purple", () => {
    const rows = (over: Record<string, unknown>) => traceRows([model(over)], "normal").rows.map((r) => r.where);
    expect(rows({ local: undefined })).toEqual([null]);
    expect(rows({ local: true })).toEqual(["here"]);
    expect(rows({ local: false })).toEqual(["sent"]);
  });

  it("says neither stayed nor left on the collapsed line for a call that recorded nothing, and says each for one that did", () => {
    const line = (over: Record<string, unknown>) => {
      const { container, unmount } = render(<MemoryRouter><Timeline steps={[model(over)]} traceId="t1" model="qwen2.5:7b-instruct" /></MemoryRouter>);
      const text = container.textContent ?? "";
      unmount();
      return text;
    };
    expect(line({ local: undefined })).not.toMatch(/stayed on this machine|left this machine/);
    expect(line({ local: true })).toContain("stayed on this machine");
    expect(line({ local: false })).toContain("left this machine");
  });

  it("never prices a turn as local while one of its calls recorded nothing", () => {
    const facts = receiptOf([model({ local: true }), model({ local: undefined, span_id: "m2" })], "qwen", null, false);
    expect(facts.endpoints).toEqual([{ slug: "ollama-local", left: false, unsaid: true }]);
    expect(priceWord(facts, (usd) => "$" + usd)).not.toBe("local");
    expect(priceWord(receiptOf([model({ local: true })], "qwen", null, false), (usd) => "$" + usd)).toBe("local");
  });
});

/* ------------------------------------------------------------------------------------------------------ 3 */

describe("a cloud model the prompt never left for", () => {
  /* The closing row of a turn whose proxy was down: it names the model it meant to ask, and `sent: false` says nothing went. */
  const down = model({ provider: "anthropic", model: "claude-haiku-4-5", local: false, status: "model_unavailable", tokens_in: 0, tokens_out: 0, timings: { sent: false } });

  it("is under neither Left nor Stayed, in the receipt and in the blocks, and is not called unrecorded", () => {
    render(<MemoryRouter><Receipt facts={receiptOf([down], null, null, false)} partial={false} /><TraceBlocks steps={[down]} /></MemoryRouter>);
    for (const id of ["receipt-left", "receipt-stayed", "receipt-unrecorded", "trace-not-recorded"]) expect(screen.queryByTestId(id), id).toBeNull();
    expect(screen.getByTestId("trace-blocks").textContent).toContain("No call is recorded as leaving this machine.");
  });

  it("is a row in no colour, and the collapsed line does not say it left", () => {
    expect(traceRows([down], "normal").rows.map((row) => row.where)).toEqual([null]);
    const { container } = render(<MemoryRouter><Timeline steps={[down]} traceId="t1" model="claude-haiku-4-5" /></MemoryRouter>);
    expect(container.textContent).not.toMatch(/stayed on this machine|left this machine/);
    expect(ranHere([down])).toBeUndefined();
    expect(ranHere([model({ local: true }), down])).toBe(true);
  });

  it("still says Left for a call that went, beside one that did not", () => {
    expect(receiptOf([model({ provider: "anthropic", local: false }), down], null, null, false).endpoints).toEqual([{ slug: "anthropic", left: true }]);
  });

  it("is left out of a background task's reach too", () => {
    const spawn = tool("s1", "spawn", { unfinished: 0, reach: [down] });
    expect(receiptOf([spawn], null, null, false).endpoints).toEqual([]);
  });
});

describe("a connector under Stayed", () => {
  it("is named by its title, not its slug", async () => {
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string) => (path === "/plugins" ? Promise.resolve([{ name: "apple-notes", title: "Apple Notes" }]) : was(path)));
    const rows = [tool("t1", "mcp__apple-notes__list", { hosts: [] })];
    render(<MemoryRouter><Receipt facts={receiptOf(rows, null, null, false)} partial={false} /><TraceBlocks steps={rows} /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("receipt-stayed").textContent).toBe("Stayed on this machine: Apple Notes"));
    expect(screen.getByTestId("trace-blocks").textContent).toContain("Apple Notes");
    expect(document.body.textContent).not.toContain("apple-notes");
  });
});

describe("the blocks under a trace agree with the trace", () => {
  const recall = model({ local: true, overhead: true, purpose: "recall", says: "looking through your notes", span_id: "m0", seq: 1 });
  const answer = model({ provider: "freellmapi", model: "poolside/laguna-xs-2.1", local: false, span_id: "m1", seq: 2, cost: 0.002 });

  it("names the control plane's own local thinking under Stayed here, beside the green row the trace draws for it", () => {
    expect(traceRows([recall, answer], "normal").rows.map((r) => r.where)).toEqual(["here", "sent"]);
    render(<MemoryRouter><TraceBlocks steps={[recall, answer]} /></MemoryRouter>);
    const stayed = within(screen.getByTestId("trace-blocks")).getByText("Stayed here").parentElement!;
    expect(stayed.textContent).toContain("ollama-local: notes lookup");
    expect(stayed.textContent).toContain("a side call, not the chat");
    expect(stayed.textContent).not.toContain("Nothing is named as staying here.");
  });

  it("does not make that thinking an endpoint the turn answered on, so the receipt still says Left for the answer", () => {
    const facts = receiptOf([recall, answer], "poolside/laguna-xs-2.1", null, false);
    expect(facts.endpoints).toEqual([{ slug: "freellmapi", left: true }]);
    expect(facts.thinking.map((t) => [t.slug, t.says])).toEqual([["ollama-local", "notes lookup"]]);
  });
});

/* ------------------------------------------------------------------------------------------------------ 4 */

describe("where a call that left went", () => {
  const router = { slug: "freellmapi", name: "FreeLLMAPI (free models, one endpoint)", base_url: "http://host.docker.internal:3001/v1" };

  it("names the vendor behind a router on this machine, never Docker's alias for the Mac", () => {
    expect(leftWords("freellmapi", router, "poolside/laguna-xs-2.1")).toBe("poolside, via FreeLLMAPI");
  });

  it("says a cloud model when the model id names no vendor, or only the router", () => {
    expect(leftWords("freellmapi", router, "gemini-3.1-flash-lite-preview")).toBe("a cloud model, via FreeLLMAPI");
    expect(leftWords("freellmapi", router, "freellmapi/auto")).toBe("a cloud model, via FreeLLMAPI");
    expect(leftWords("freellmapi", router, null)).toBe("a cloud model, via FreeLLMAPI");
    expect(vendorOf("poolside/laguna-xs-2.1", "freellmapi")).toBe("poolside");
  });

  it("names a cloud provider by its host, and says nothing more than the slug until the list is read", () => {
    expect(leftWords("anthropic", { slug: "anthropic", base_url: "https://api.anthropic.com" }, "claude-haiku-4-5")).toBe("api.anthropic.com");
    expect(leftWords("freellmapi", undefined, "poolside/x")).toBe("freellmapi");
    for (const alias of ["http://localhost:3001/v1", "http://127.0.0.1:3001/v1", "http://[::1]:3001/v1"]) {
      expect(leftWords("freellmapi", { ...router, base_url: alias }, "poolside/x")).toBe("poolside, via FreeLLMAPI");
    }
  });

  it("reads so in the receipt line and in the Left block under the trace", async () => {
    const steps = [model({ provider: "freellmapi", model: "poolside/laguna-xs-2.1", local: false })];
    const { unmount } = render(<MemoryRouter><Receipt facts={receiptOf(steps, "poolside/laguna-xs-2.1", null, false)} partial={false} /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("receipt-left").textContent).toBe("Left this machine: poolside, via FreeLLMAPI"));
    expect(screen.getByTestId("receipt").textContent).not.toContain("docker");
    unmount();
    render(<MemoryRouter><TraceBlocks steps={steps} /></MemoryRouter>);
    await waitFor(() => expect(within(screen.getByTestId("trace-blocks")).getByText("Left this machine").parentElement!.textContent).toContain("poolside, via FreeLLMAPI: the chat model"));
    expect(screen.getByTestId("trace-blocks").textContent).not.toContain("docker");
  });
});

/* ------------------------------------------------------------------------------------------------------ 5 */

describe("the strip's count is the receipt's", () => {
  const held = tool("c1", "mcp__filesystem__write_file", { outcome: "held", status: "needs_approval", allowed: 0, decision: "approved" });
  const ran = tool("c1", "mcp__filesystem__write_file", { outcome: "ran", status: "ok", allowed: 1 });
  const denied = tool("c2", "bash", { outcome: "held", status: "needs_approval", allowed: 0, decision: "denied" });
  const refused = tool("c2", "bash", { outcome: "refused", status: "denied", allowed: 0 });

  it.each([
    ["a write that paused on a card and ran", [model(), held, ran]],
    ["a call denied on its card", [model(), denied, refused]],
    ["a plain call and a spawn", [model(), tool("c3", "memory_search"), tool("c4", "spawn")]],
    ["a call still waiting on its card", [model(), held]],
    ["no call", [model()]],
  ])("%s", (_name, rows) => {
    expect(callsOf(rows as never).length).toBe(receiptOf(rows as never, null, null, false).calls);
  });

  it("reads Used 1 tool over a receipt of 1 call after a write that paused and ran", () => {
    const rows = [model(), held, ran] as never;
    render(<Steps calls={callsOf(rows)} ms={108_000} />);
    expect(screen.getByRole("button", { name: /Used 1 tool/ })).toBeTruthy();
    expect(receiptOf(rows, null, null, false)).toMatchObject({ calls: 1, asked: 1 });
  });
});

/* ------------------------------------------------------------------------------------------------------ 6 */

describe("a citation mark with no source behind it", () => {
  const serve = (sources: object[]) => mocks.api.mockImplementation((path: string) => {
    if (path === "/runs/t1/sources") return Promise.resolve({ sources });
    if (path === "/plugins") return Promise.resolve([]);
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });

  it("is not drawn once the sources have been read and hold none, with no space left before the full stop", async () => {
    serve([]);
    const { container } = render(<MemoryRouter><CitedAnswer source="The write was denied [1]." traceId="t1" /></MemoryRouter>);
    await waitFor(() => expect(container.textContent).toBe("The write was denied."));
    expect(screen.queryByTestId("cite")).toBeNull();
  });

  it("leaves an index glued to a word as written, and a mark that has a source as its chip", async () => {
    serve([{ n: 1, kind: "plugin", tool: "mcp__filesystem__read_text_file", ref: "/mnt/docs/a.txt" }]);
    const { container } = render(<MemoryRouter><CitedAnswer source="items[2] is read from the file [1], and never from [7]." traceId="t1" /></MemoryRouter>);
    await waitFor(() => expect(screen.getAllByTestId("cite")).toHaveLength(1));
    expect(container.textContent).toContain("items[2]");
    expect(container.textContent).not.toContain("[7]");
    expect(container.textContent).toContain("never from.");
  });

  it("stays as written while the sources are still being read", () => {
    mocks.api.mockImplementation(() => new Promise(() => {}));
    const { container } = render(<MemoryRouter><CitedAnswer source="The write was denied [1]." traceId="t1" /></MemoryRouter>);
    expect(container.textContent).toBe("The write was denied [1].");
  });
});

/* ------------------------------------------------------------------------------------------------------ 7 */

describe("a message that asks for a page, in a turn that opened none", () => {
  const ASKED = "Open https://example.org/pricing and tell me the heading.";

  it("says no page was opened when the turn made no call at all, whatever heading the answer invented", () => {
    expect(noPageLine(ASKED, [model()])).toBe(NO_PAGE_OPENED);
    render(<NoneRan message={ASKED} rows={[model()]} />);
    expect(screen.getByTestId("no-page").textContent).toBe("No page was opened in this turn.");
    expect(screen.getByTestId("no-page").className).not.toMatch(/text-stop|text-signal|bg-/);
  });

  it.each([
    "Open https://example.org/pricing", "fetch http://example.org/a", "Browse to www.example.org for me", "what is on example.org?", "open the page about pricing", "Can you BROWSE the docs",
    "fetch the latest release notes",
  ])("asks for a page: %s", (said) => {
    expect(asksForAPage(said)).toBe(true);
    expect(noPageLine(said, [model()])).toBe(NO_PAGE_OPENED);
  });

  it.each(["What is twelve times thirteen?", "Summarise notes.md", "Read todo.txt in /mnt/projects", "Is the door ajar?", "", undefined])(
    "asks for no page: %s", (said) => {
      expect(asksForAPage(said)).toBe(false);
      expect(noPageLine(said, [model()])).toBeNull();
    });

  it("is quiet once a page was fetched, a search ran or a page-loading Browser call succeeded", () => {
    for (const call of [tool("c1", "web_fetch"), tool("c2", "web_search"), tool("c3", "mcp__browser__browser_navigate"), tool("c4", "mcp__browser__browser_snapshot")]) {
      expect(noPageLine(ASKED, [model(), call]), String(call.tool)).toBeNull();
    }
  });

  it("still says it when the only page-loading calls were refused, failed or are waiting on a card, or when only housekeeping and other tools ran", () => {
    for (const call of [tool("c1", "web_fetch", { outcome: "refused", allowed: 0, status: "denied" }), tool("c2", "mcp__browser__browser_navigate", { outcome: "failed", status: "error" }),
      tool("c3", "web_fetch", { outcome: "held", allowed: 0, status: "needs_approval" }), tool("c4", "mcp__browser__browser_navigate", { outcome: "parked", allowed: 0, status: "parked" }),
      tool("c5", "mcp__browser__browser_close"), tool("c6", "mcp__browser__browser_tabs"), tool("c7", "memory_search"), tool("c8", "mcp__filesystem__read_text_file")]) {
      expect(noPageLine(ASKED, [model(), call]), String(call.tool)).toBe(NO_PAGE_OPENED);
    }
  });

  it("does not count a Browser call that loads or reads no page: a failed navigate beside a successful hover opened nothing", () => {
    const failedNavigate = tool("c1", "mcp__browser__browser_navigate", { outcome: "failed", status: "error" });
    for (const other of ["browser_hover", "browser_drag", "browser_select_option", "browser_handle_dialog", "browser_wait_for", "browser_console_messages"]) {
      expect(noPageLine(ASKED, [model(), failedNavigate, tool("c2", `mcp__browser__${other}`)]), other).toBe(NO_PAGE_OPENED);
    }
    for (const reads of ["browser_navigate", "browser_navigate_back", "browser_snapshot", "browser_take_screenshot", "browser_find", "browser_click"]) {
      expect(noPageLine(ASKED, [model(), failedNavigate, tool("c2", `mcp__browser__${reads}`)]), reads).toBeNull();
    }
  });

  it("gives way to the line about steps that did not run: one line at most", () => {
    render(<NoneRan message={ASKED} rows={[model(), tool("c1", "mcp__browser__browser_navigate", { outcome: "refused", allowed: 0, status: "denied" })]} />);
    expect(screen.queryByTestId("no-page")).toBeNull();
    expect(screen.getByTestId("none-ran").textContent).toBe("None of the steps ran: 1 refused. This answer did not come from them.");
  });

  it("is not drawn at all for a turn that opened its page, or a message that asked for none", () => {
    const { container, rerender } = render(<NoneRan message={ASKED} rows={[model(), tool("c1", "web_fetch")]} />);
    expect(container.textContent).toBe("");
    rerender(<NoneRan message="Hello there" rows={[model()]} />);
    expect(container.textContent).toBe("");
  });
});
