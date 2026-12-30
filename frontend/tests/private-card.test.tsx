/* A private-data card (PC1, PC2; the prototype's `leakCard`): From, To and What leaves drawn from the guard's block, the exact call under
 * them, and the three verbs the prototype draws with its "never Always" line. Each verb sends what it says. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { sourceWords } from "../src/kernel/shell/PrivateBlocks";
import { isPrivate, privateOf, GAP_TITLE, GAP_WORDS, READ_PROMISE, isGapMatch, isReadMatch, readReach } from "../src/kernel/shell/words";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const BLOCK = {
  match: { class: "ssn", source: "shape", would: "need_approval", masked: "•••-••-6789" },
  leaves: ["A social security number (•••-••-6789)"],
  sources: ["mcp__grafana__query", "memory_read notes/people/sam-lee.md"],
  host: "api.github.com",
};

const CARD = (over: Record<string, unknown> = {}, block: unknown = BLOCK) => ({
  id: 70, trace_id: "t-priv", span_id: "call-create_issue", ns: "work", tool: "mcp__github__create_issue", plugin: "github", kind: "private_data",
  rule: "private-data", reason: "this call carries what looks like a social security number (•••-••-6789), so it waits for you",
  requested_at: Date.now(), input_digest: "title: site-backup", risk: "leaves-box", actionable: true, decided_at: null, decision: null,
  preview: { kind: "tool_call", tool: "mcp__github__create_issue", action: "title: site-backup at 94%\nbody: see 123-45-6789", private: block },
  preview_verified: true, content_sha256: "d".repeat(64), scopes: ["once", "mark"], ...over,
}) as never;

const PLUGINS = [{ name: "github", title: "GitHub" }];

describe("the private-data card", () => {
  it("draws From, To and What leaves, and the exact call under them", () => {
    render(<MemoryRouter><ApprovalCard row={CARD()} plugins={PLUGINS} /></MemoryRouter>);
    expect(screen.getByTestId("private-title").textContent).toBe("Private data is leaving");
    expect(screen.getByTestId("private-from").textContent).toMatch(/From.*Grafana · query.*Your notes · notes\/people\/sam-lee\.md/);
    expect(screen.getByTestId("private-to").textContent).toMatch(/To.*api\.github\.com.*GitHub · create_issue/);
    expect(within(screen.getByTestId("private-leaves")).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["A social security number (•••-••-6789)"]);
    expect(screen.getByTestId("approval-action").textContent).toMatch(/title: site-backup at 94%/);
    expect(screen.getByText("The exact call")).toBeTruthy();
  });

  it("draws the three verbs of the prototype and the never-Always line, and no Always", () => {
    render(<MemoryRouter><ApprovalCard row={CARD()} plugins={PLUGINS} /></MemoryRouter>);
    const names = within(screen.getByTestId("approval-verbs")).getAllByRole("button").map((b) => b.textContent!.replace(/\s+/g, " ").trim().replace(/ [YTN]$/, ""));
    expect(names).toEqual(["Allow once", "For this task", "Don't allow"]);
    expect(screen.getByTestId("private-never-always").textContent).toBe("Private data never gets “Always”.");
    expect(screen.queryByRole("button", { name: /Always/ })).toBeNull();
  });

  it("keeps the never-Always line inside the foot that holds the verbs, so it cannot float under the card's frame", () => {
    for (const flat of [false, true]) {
      const { unmount } = render(<MemoryRouter><ApprovalCard row={CARD()} plugins={PLUGINS} flat={flat} /></MemoryRouter>);
      expect(screen.getByTestId("approval-verbs").contains(screen.getByTestId("private-never-always"))).toBe(true);
      unmount();
    }
  });

  it("sends what each button says: once, the mark for this task, and a deny", async () => {
    mocks.api.mockResolvedValue({ id: 70, decision: "approved", resumed: true, status: "ok" });
    const sha = "d".repeat(64);
    for (const [name, body] of [
      [/^Allow once/, { decision: "approve", scope: "once", content_sha256: sha }],
      [/^For this task/, { decision: "approve", scope: "mark", content_sha256: sha }],
      [/^Don't allow/, { decision: "deny", content_sha256: sha }],
    ] as const) {
      mocks.api.mockClear();
      const { unmount } = render(<MemoryRouter><ApprovalCard row={CARD({ id: 70 + Math.floor(Math.random() * 1000), trace_id: `t-${String(name)}` })} plugins={PLUGINS} /></MemoryRouter>);
      fireEvent.click(screen.getByRole("button", { name }));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith(expect.stringMatching(/^\/approvals\/\d+\/decide$/), { method: "POST", body }));
      unmount();
    }
  });

  it("draws a card with nothing read as saying so, and a mark's card as coming from the notes", () => {
    const { unmount } = render(<MemoryRouter><ApprovalCard row={CARD({}, { ...BLOCK, sources: [] })} /></MemoryRouter>);
    expect(screen.getByTestId("private-from").textContent).toMatch(/Nothing it read this turn/);
    unmount();
    render(<MemoryRouter><ApprovalCard row={CARD({}, { match: { class: "name", source: "people/sam-lee.md", would: "need_approval", masked: "" },
      leaves: ["A name from your notes (People › Sam Lee)"], sources: [], host: "html.duckduckgo.com" })} /></MemoryRouter>);
    expect(screen.getByTestId("private-from").textContent).toMatch(/Your notes/);
    expect(screen.getByTestId("private-leaves").textContent).toBe("A name from your notes (People › Sam Lee)");
  });

  it("keeps a long list of reads behind a fold and wraps a long host", () => {
    const many = Array.from({ length: 8 }, (_, i) => `web_fetch https://example.com/page-${i}`);
    render(<MemoryRouter><ApprovalCard row={CARD({}, { ...BLOCK, sources: many, host: "a".repeat(120) + ".example.com" })} /></MemoryRouter>);
    const from = screen.getByTestId("private-from");
    expect(from.textContent).toMatch(/Page · https:\/\/example\.com\/page-0/);
    const rest = from.querySelector("[data-fold] > div")!;
    expect(rest.hasAttribute("hidden")).toBe(true);
    expect(rest.textContent).toMatch(/page-3.*page-7/);
    fireEvent.click(within(from).getByRole("button", { name: /5 more/ }));
    expect(rest.hasAttribute("hidden")).toBe(false);
    expect(screen.getByTestId("private-to").querySelector("b")!.className).toMatch(/overflow-wrap:anywhere/);
  });

  it("draws the number nowhere in the blocks, only the mask", () => {
    render(<MemoryRouter><ApprovalCard row={CARD()} plugins={PLUGINS} /></MemoryRouter>);
    expect(screen.getByTestId("private-blocks").textContent).not.toMatch(/123-45-6789/);
    expect(screen.getByTestId("private-blocks").textContent).toMatch(/•••-••-6789/);
  });

  it("a card whose block the tag does not cover is the plain card, deny only, with the same words", () => {
    render(<MemoryRouter><ApprovalCard row={CARD({ preview_verified: false, preview: { kind: "tool_call", tool: "x", action: "y", private: null } }, null)} /></MemoryRouter>);
    expect(screen.queryByTestId("private-blocks")).toBeNull();
    expect(screen.getByTestId("private-title")).toBeTruthy();
    expect(screen.getByTestId("approval-unbound").textContent).toMatch(/can only be denied/);
    expect(screen.getByRole("button", { name: /^Allow once/ })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: /^For this task/ })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: /^Don't allow/ })).toHaveProperty("disabled", false);
  });

  it("is a private-data card by the row's kind or rule, and a block only from a verified preview", () => {
    expect(isPrivate(CARD())).toBe(true);
    expect(isPrivate(CARD({ kind: "other" }))).toBe(true);
    expect(isPrivate(CARD({ kind: "plugin_tool", rule: "irreversible-needs-approval" }))).toBe(false);
    expect(privateOf(CARD({ kind: "plugin_tool" }))).toBeNull();
    expect(privateOf(CARD())).toEqual(BLOCK);
  });

  it("names what was read in the owner's words", () => {
    expect(sourceWords("mcp__google-workspace__search_gmail_messages")).toBe("Google Workspace · search_gmail_messages");
    expect(sourceWords("mcp__grafana")).toBe("Grafana");
    expect(sourceWords("web_search how to cook rice")).toBe("Search · how to cook rice");
    expect(sourceWords("bash")).toBe("Shell");
    expect(sourceWords("some_unknown_tool x")).toBe("some_unknown_tool x");
  });
});

describe("read card", () => {
  const READ = {
    match: { class: "read", source: "filesystem", would: "need_approval", masked: "8 words in a row" },
    leaves: ["8 words in a row from what filesystem returned in this chat"],
    sources: ["mcp__filesystem__read_text_file"],
    host: "html.duckduckgo.com",
  };
  const GAP = {
    match: { class: "unchecked", source: "session", would: "need_approval", masked: "" },
    leaves: ["Text this chat can no longer check"],
    sources: ["mcp__filesystem__read_text_file", "bash"],
    host: "html.duckduckgo.com",
  };

  const CARD = (block: unknown, over: Record<string, unknown> = {}) => ({
    id: 80, trace_id: "t-read", span_id: "call-search", ns: "work", tool: "web_search", plugin: null, kind: "private_data",
    rule: "private-data", reason: "this search carries 8 words in a row from what filesystem returned in this chat, so it waits for you",
    requested_at: Date.now(), input_digest: "query: the printer warranty ends on 14 March 2028", risk: "leaves-box", actionable: true, decided_at: null, decision: null,
    preview: { kind: "tool_call", tool: "web_search", action: "query: The printer warranty ends on 14 March 2028", private: block },
    preview_verified: true, content_sha256: "e".repeat(64), scopes: ["once", "mark"], ...over,
  }) as never;

  const PLUGINS = [{ name: "filesystem", title: "Files" }];
  const verbsOf = () => within(screen.getByTestId("approval-verbs")).getAllByRole("button").map((b) => b.textContent!.replace(/\s+/g, " ").trim().replace(/ [YTN]$/, ""));

  describe("the card for words a read returned", () => {
    it("is From the read, To the host, and says what leaves as a count and a name", () => {
      render(<MemoryRouter><ApprovalCard row={CARD(READ)} plugins={PLUGINS} /></MemoryRouter>);
      expect(screen.getByTestId("private-title").textContent).toBe("Private data is leaving");
      expect(screen.getByTestId("private-from").textContent).toBe("FromFiles · read_text_file");   // the read's own line, once: "Files" and "Files · read_text_file" said one thing twice
      expect(screen.getByTestId("private-to").textContent).toMatch(/To.*html\.duckduckgo\.com/);
      expect(within(screen.getByTestId("private-leaves")).getAllByRole("listitem").map((li) => li.textContent)).toEqual(READ.leaves);
      expect(screen.getByTestId("private-read-promise").textContent).toBe(READ_PROMISE);
      expect(screen.getByTestId("approval-action").textContent).toMatch(/The printer warranty ends on 14 March 2028/);
    });

    it("names the notes, a connector and a shell as what they are", () => {
      for (const [source, words] of [["memory", /From.*Your notes/], ["connector", /From.*Your mail or calendar/], ["shell", /From.*A shell command/]] as const) {
        const { unmount } = render(<MemoryRouter><ApprovalCard row={CARD({ ...READ, match: { ...READ.match, source }, sources: [] })} /></MemoryRouter>);
        expect(screen.getByTestId("private-from").textContent).toMatch(words);
        unmount();
      }
    });

    it("says what \"For this task\" lets through: that read, that host, the rest of this turn", () => {
      render(<MemoryRouter><ApprovalCard row={CARD(READ)} plugins={PLUGINS} /></MemoryRouter>);
      expect(verbsOf()).toEqual(["Allow once", "For this task", "Don't allow"]);
      expect(screen.getByTestId("private-reach").textContent).toBe(readReach("html.duckduckgo.com"));
      expect(screen.getByTestId("private-reach").textContent).toBe("Anything from this read may go to html.duckduckgo.com for the rest of this turn.");
      expect(screen.getByTestId("approval-verbs").contains(screen.getByTestId("private-reach"))).toBe(true);
    });

    it("sends once, the mark for this task, and a deny", async () => {
      mocks.api.mockResolvedValue({ id: 80, decision: "approved", resumed: true, status: "ok" });
      const sha = "e".repeat(64);
      for (const [name, body] of [
        [/^Allow once/, { decision: "approve", scope: "once", content_sha256: sha }],
        [/^For this task/, { decision: "approve", scope: "mark", content_sha256: sha }],
        [/^Don't allow/, { decision: "deny", content_sha256: sha }],
      ] as const) {
        mocks.api.mockClear();
        const { unmount } = render(<MemoryRouter><ApprovalCard row={CARD(READ, { id: 80 + Math.floor(Math.random() * 1000), trace_id: `t-${String(name)}` })} plugins={PLUGINS} /></MemoryRouter>);
        fireEvent.click(screen.getByRole("button", { name }));
        await waitFor(() => expect(mocks.api).toHaveBeenCalledWith(expect.stringMatching(/^\/approvals\/\d+\/decide$/), { method: "POST", body }));
        unmount();
      }
    });
  });

  describe("the gap card", () => {
    it("is titled for what is true, offers Allow once and Deny, and says Start clean clears it", () => {
      render(<MemoryRouter><ApprovalCard row={CARD(GAP, { scopes: ["once"] })} plugins={PLUGINS} /></MemoryRouter>);
      expect(screen.getByTestId("private-title").textContent).toBe(GAP_TITLE);
      expect(verbsOf()).toEqual(["Allow once", "Don't allow"]);
      expect(screen.getByTestId("private-gap-words").textContent).toBe(GAP_WORDS);
      expect(screen.getByTestId("private-gap-words").textContent).toMatch(/Start clean clears it/);
      expect(screen.queryByTestId("private-reach")).toBeNull();
      expect(screen.queryByTestId("private-read-promise")).toBeNull();
      expect(screen.queryByRole("button", { name: /For this task|Always/ })).toBeNull();
    });

    it("never offers the wider verbs even when the row says it takes them: the guard writes no grant for it", () => {
      render(<MemoryRouter><ApprovalCard row={CARD(GAP, { scopes: ["once", "mark"] })} /></MemoryRouter>);
      expect(verbsOf()).toEqual(["Allow once", "Don't allow"]);
    });
  });

  describe("a connector write's own pause wears the read it carries", () => {
    const WRITE = CARD(READ, {
      kind: "plugin_tool", rule: "needs-approval", tool: "mcp__github__create_issue", plugin: "github", sentence: "Create an issue on GitHub",
      scopes: ["once", "run", "always"], preview: { kind: "tool_call", tool: "mcp__github__create_issue", action: "title: site-backup", private: READ },
    });

    it("keeps its title and verbs and gains From, To and What leaves", () => {
      render(<MemoryRouter><ApprovalCard row={WRITE} plugins={[{ name: "github", title: "GitHub" }, ...PLUGINS]} /></MemoryRouter>);
      expect(screen.queryByTestId("private-title")).toBeNull();
      // The first line states no verb the spec does not seal (this row carries no `effect`), and names the tool; the guard's sentence is under Details.
      expect(screen.getByTestId("approval-title").textContent).toBe("GitHub: run create_issue?");
      expect(screen.getByTestId("approval-sentence").textContent).toBe("Create an issue on GitHub");
      expect(screen.getByTestId("private-from").textContent).toMatch(/From.*Files/);
      expect(screen.getByTestId("private-to").textContent).toMatch(/To.*GitHub · create_issue/);
      expect(verbsOf()).toEqual(["Allow once", "Allow for this task", "Don't allow", "More"]);
      expect(screen.getByTestId("private-read-promise").textContent).toBe(READ_PROMISE);
      expect(screen.queryByTestId("private-reach")).toBeNull();
    });
  });

  describe("how a row is told to be one", () => {
    it("reads the class from the guard's block only", () => {
      expect(isReadMatch(READ) && !isGapMatch(READ) && isGapMatch(GAP) && !isReadMatch(GAP)).toBe(true);
      expect(isReadMatch(null) || isGapMatch(undefined)).toBe(false);
      expect(isPrivate(CARD(READ))).toBe(true);
      expect(privateOf(CARD(READ))?.host).toBe("html.duckduckgo.com");
      expect(privateOf(CARD(GAP))?.match?.class).toBe("unchecked");
      // A plain card whose preview carries a block that is not a read has none drawn.
      expect(privateOf(CARD({ ...READ, match: { ...READ.match, class: "ssn" } }, { kind: "plugin_tool", rule: "needs-approval" }))).toBeNull();
    });
  });
});
