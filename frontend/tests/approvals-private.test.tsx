/* A private-data card on the Approvals page (PC2): titled by what it is, listed with its plugin and tool, drawn as the one card with its three
 * verbs, and decided from the page by the verbs' own keys; a private card that was decided is titled the same way in Decided today. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "0" }));

import { setSingleKeys } from "../src/kernel/lib/singlekeys";
import { sourceWords } from "../src/kernel/shell/PrivateBlocks";
import Approvals from "../src/surfaces/approvals/Approvals";
import { decidedReach, decidedTitle } from "../src/surfaces/approvals/words";

const BLOCK = {
  match: { class: "ssn", source: "shape", would: "need_approval", masked: "•••-••-6789" },
  leaves: ["A social security number (•••-••-6789)"], sources: ["mcp__grafana__query"], host: "api.github.com",
};
/** Each card is a new id and trace: the card keeps what it was told in module state. */
let next = 300;
const PRIVATE = (over: Record<string, unknown> = {}) => ({
  id: ++next, trace_id: `t-${next}`, span_id: `call-${next}`, ns: "work", tool: "mcp__github__create_issue", plugin: "github", kind: "private_data",
  rule: "private-data", reason: "this call carries what looks like a social security number (•••-••-6789), so it waits for you",
  sentence: "This call would send something private of yours, shown above: an ID or account number, words from your notes, or a secret key.",
  requested_at: Date.now() - 120_000, input_digest: "title: x", risk: "leaves-box", actionable: true, decided_at: null, decision: null,
  preview: { kind: "tool_call", tool: "mcp__github__create_issue", action: "title: x\nbody: 123-45-6789", private: BLOCK },
  preview_verified: true, content_sha256: "a".repeat(64), session_id: "s-chat", scopes: ["once", "mark"], run_title: null, parent_trace_id: null, ...over,
});

const posts: { path: string; body: Record<string, unknown> }[] = [];
function serve(pending: unknown[]) {
  posts.length = 0;
  mocks.api.mockImplementation((path: string, init?: { method?: string; body?: Record<string, unknown> }) => {
    const url = new URL(path, "http://x");
    if (url.pathname === "/approvals" && !init?.method) {
      if (url.searchParams.get("state") === "history") return Promise.resolve({ items: [], total: 0, limit: 25, cursor: null });
      if (url.searchParams.get("state") === "paused") return Promise.resolve([]);
      return Promise.resolve(pending);
    }
    if (url.pathname === "/plugins") return Promise.resolve([{ name: "github", title: "GitHub" }]);
    if (/\/decide$/.test(url.pathname) && init?.method === "POST") {
      posts.push({ path: url.pathname, body: init.body ?? {} });
      return Promise.resolve({ id: 0, decision: "approved", resumed: false, status: "ok" });
    }
    return Promise.resolve({});
  });
}
const open = () => render(<MemoryRouter initialEntries={["/approvals"]}><Routes><Route path="/approvals" element={<Approvals />} /></Routes></MemoryRouter>);

beforeEach(() => { mocks.api.mockReset(); setSingleKeys(true); });

describe("a private-data card on the Approvals page", () => {
  it("is titled by what it is in the list and the header, under its connector and tool, never by the server's paragraph", async () => {
    serve([PRIVATE()]);
    open();
    const item = await screen.findByTestId("queue-item");
    expect(item.textContent).toMatch(/Private data is leaving/);
    expect(item.textContent).toMatch(/GitHub · create_issue/);
    expect(item.textContent).not.toMatch(/an ID or account number/);
    const header = within(screen.getByTestId("queue-detail")).getByRole("heading", { level: 2 });
    expect(header.textContent).toBe("Private data is leaving");
  });

  it("draws From, To and What leaves, the three verbs and the never-Always line in the detail", async () => {
    serve([PRIVATE()]);
    open();
    await screen.findByTestId("private-blocks");
    expect(screen.getByTestId("private-from").textContent).toMatch(/Grafana · query/);
    expect(screen.getByTestId("private-to").textContent).toMatch(/api\.github\.com.*GitHub · create_issue/);
    expect(screen.getByTestId("private-leaves").textContent).toBe("A social security number (•••-••-6789)");
    const verbs = within(screen.getByTestId("approval-verbs")).getAllByRole("button").map((b) => b.textContent!.replace(/\s+/g, " ").trim().replace(/ [YTN]$/, ""));
    expect(verbs).toEqual(["Allow once", "For this task", "Don't allow"]);
    expect(screen.getByTestId("private-never-always").textContent).toBe("Private data never gets “Always”.");
  });

  it("is decided from the page: For this task signs the mark scope", async () => {
    const card = PRIVATE();
    serve([card]);
    open();
    await screen.findByTestId("private-blocks");
    fireEvent.click(screen.getByRole("button", { name: /^For this task/ }));
    await waitFor(() => expect(posts).toHaveLength(1), { timeout: 6000 });
    expect(posts[0]).toEqual({ path: `/approvals/${card.id}/decide`, body: { decision: "approve", scope: "mark", content_sha256: "a".repeat(64) } });
  });

  it("lists a card whose block the tag does not cover, titled the same, and offers it only to be denied", async () => {
    serve([PRIVATE({ preview_verified: false, preview: { kind: "tool_call", tool: "x", action: "y", private: null } })]);
    open();
    await screen.findByTestId("approval-unbound");
    expect(screen.queryByTestId("private-blocks")).toBeNull();
    expect(screen.getByRole("button", { name: /^Allow once/ })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: /^Don't allow/ })).toHaveProperty("disabled", false);
  });
});

describe("the From line names a connector as its maker spells it", () => {
  it("reads GitHub, not Github, whether or not the connectors list has a row for it", () => {
    expect(sourceWords("mcp__github__search_issues")).toBe("GitHub · search_issues");
    expect(sourceWords("mcp__github")).toBe("GitHub");
    expect(sourceWords("mcp__google-workspace__get_events")).toBe("Google Workspace · get_events");
    expect(sourceWords("mcp__github__search_issues", [{ name: "github", title: "GitHub Issues" }])).toBe("GitHub Issues · search_issues");
    expect(sourceWords("mcp__grafana__query", [])).toBe("Grafana · query");
  });

  it("is drawn that way on the card", async () => {
    serve([PRIVATE({ preview: { kind: "tool_call", tool: "mcp__github__create_issue", action: "title: x", private: { ...BLOCK, sources: ["mcp__github__search_issues", "mcp__gitlab"] } } })]);
    open();
    await screen.findByTestId("private-blocks");
    expect(screen.getByTestId("private-from").textContent).toMatch(/GitHub · search_issues/);
    expect(screen.getByTestId("private-from").textContent).toMatch(/GitLab/);
    expect(screen.getByTestId("private-from").textContent).not.toMatch(/Github/);
  });
});

describe("a decided model address card", () => {
  it("reads 'until you revoke it', not 'once': the address stays allowed", () => {
    expect(decidedReach({ kind: "endpoint", decision: "approved", scope: "once" } as never)).toBe("until you revoke it");
    expect(decidedReach({ kind: "endpoint", decision: "denied", scope: null } as never)).toBeNull();
  });
});

describe("a decided private-data card", () => {
  it("is titled by what it asked and reads 'for this task' when the mark was granted", () => {
    expect(decidedTitle(PRIVATE() as never, [])).toBe("Private data is leaving");
    expect(decidedReach({ ...PRIVATE(), decision: "approved", scope: "mark" } as never)).toBe("for this task");
    expect(decidedReach({ ...PRIVATE(), decision: "approved", scope: "once" } as never)).toBe("once");
  });
});
