/* A card's title reads as a person would say it. The guard's own sentence is kept when it is one; "Uses <tool> on <call> — this machine can't tell what it does" is a machine admitting
 * it is confused, so it is replaced by a plain question built from the tool's own name and the first row of its call. */
import { describe, expect, it } from "vitest";

import type { Approval } from "../src/kernel/lib/approvaltypes";
import { askTitle, plainQuestion, readableSentence, UNCLEAR_LINE, unclearLine } from "../src/kernel/lib/askTitle";

const card = (over: Record<string, unknown> = {}): Approval => ({
  id: 1, trace_id: "t", tool: "mcp__github__search_issues", plugin: "github", kind: "plugin_tool", rule: "effect-not-understood",
  requested_at: 0, decided_at: null, input_digest: "", ...over }) as unknown as Approval;
const SEARCH = card({ sentence: "Uses search issues on state:open repo:modelcontextprotocol/servers — this machine can't tell what it does.",
  preview: { kind: "tool_call", tool: "mcp__github__search_issues", action: "state:open repo:modelcontextprotocol/servers\nper_page: 5" } });

describe("a card's plain question", () => {
  it("names the tool as a verb phrase, the connector by its title, and the call's own first row", () => {
    expect(plainQuestion(SEARCH, [{ name: "github", title: "GitHub" }])).toBe("Search issues on GitHub: state:open repo:modelcontextprotocol/servers?");
    expect(askTitle(SEARCH, [{ name: "github", title: "GitHub" }])).toBe("Search issues on GitHub: state:open repo:modelcontextprotocol/servers?");
  });

  it("says nothing of a machine that cannot tell, and never draws the model's `Uses` sentence", () => {
    const text = askTitle(SEARCH, []);
    expect(text).not.toMatch(/can't tell|^Uses/);
    expect(text.endsWith("?")).toBe(true);
  });

  it("keeps a path's end, cuts a long one, and says only the tool when the call names no target", () => {
    const long = "/mnt/workspace/" + "deep/".repeat(30) + "report.txt";
    const list = card({ tool: "mcp__filesystem__list_directory", plugin: "filesystem", sentence: "Uses list directory on /x — this machine can't tell what it does.",
      preview: { kind: "tool_call", tool: "mcp__filesystem__list_directory", action: long } });
    expect(plainQuestion(list, [])!.endsWith("report.txt?")).toBe(true);
    expect(plainQuestion(list, [])!.length).toBeLessThan(120);
    const bare = card({ preview: { kind: "tool_call", tool: "mcp__github__search_issues", action: "mcp__github__search_issues(query)\n" } });
    expect(plainQuestion(bare, [])).toBe("Search issues on github?");
  });

  it("asks a built-in tool as its card asks it, never as its name with a question mark", () => {
    const head = card({ tool: "memory_edit_head", plugin: null, kind: "other", sentence: "Uses memory_edit_head — this machine can't tell what it does.",
      preview: { kind: "tool_call", tool: "memory_edit_head", action: "memory_edit_head(action, file)\n" } });
    expect(askTitle(head, [])).toBe("Change a line of your memory?");
    expect(askTitle(head, [])).not.toMatch(/edit head/i);
  });

  it("keeps the guard's own sentence when it reads as a person's", () => {
    const write = card({ sentence: "Writes /mnt/notes/a.txt — can't be undone.", rule: "irreversible-needs-approval" });
    expect(readableSentence(write, [])).toBe("Writes /mnt/notes/a.txt — can't be undone.");
    expect(askTitle(write, [])).toBe("Writes /mnt/notes/a.txt — can't be undone.");
  });
});

describe("the plain question does not stand alone", () => {
  it("keeps the safety check's can't-tell as a second line under a headline made from the tool's name", () => {
    expect(unclearLine(SEARCH)).toBe(UNCLEAR_LINE);
    expect(UNCLEAR_LINE).toMatch(/can't tell what it does/);
    expect(askTitle(SEARCH, [])).not.toMatch(/can't tell/);
  });

  it("draws it for no card whose own sentence is a person's, or that is no call to a tool", () => {
    expect(unclearLine(card({ sentence: "Writes /mnt/notes/a.txt — can't be undone.", rule: "irreversible-needs-approval" }))).toBeNull();
    expect(unclearLine(card({ tool: undefined, sentence: "Uses x — this machine can't tell what it does." }))).toBeNull();
  });
});
