/* THE ONE NUMBER IS READ ONCE: the shell's provider makes the four reads a revision costs one time and every place that says "needs you" below it takes the number
 * from it, so a revision is four requests and not one set per place, and two places cannot say different numbers for a moment. */
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "1" }));

import { NeedsYouProvider, useNeedsYou } from "../src/kernel/lib/needsyou";
import Approvals from "../src/surfaces/approvals/Approvals";

const card = (id: number) => ({
  id, trace_id: `t${id}`, span_id: `c${id}`, ns: "work", tool: "mcp__widgets__get_me", rule: "plugin-ask", reason: "an Ask tool holds for you", requested_at: 1_700_000_000_000 - id,
  input_digest: "call", preview: { kind: "tool_call", tool: "mcp__widgets__get_me", action: "mcp__widgets__get_me()" }, risk: "contained", actionable: true, decided_at: null,
  decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true, kind: "plugin_tool", plugin: "widgets", session_id: "s", scopes: ["once"], run_title: null, parent_trace_id: null,
});

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation(async (path: string) => {
    if (path === "/approvals" || path === "/approvals?state=pending") return [card(1), card(2)];
    if (path.startsWith("/approvals?")) return [];
    if (path === "/parked") return { readable: true, cards: [], recent: [], refused: null };
    if (path === "/plugins") return [{ name: "widgets", title: "Widgets", state: "needs_secret" }];
    return [];
  });
});

const Says = ({ id }: { id: string }) => <b data-testid={id}>{String(useNeedsYou())}</b>;

describe("the shell's one read of the number", () => {
  it("asks the four reads once for six places, and every one of them says the same sum", async () => {
    render(<NeedsYouProvider><Says id="a" /><Says id="b" /><Says id="c" /><Says id="d" /><Says id="e" /><Says id="f" /></NeedsYouProvider>);
    await waitFor(() => expect(screen.getByTestId("a").textContent).toBe("3"));
    expect(["a", "b", "c", "d", "e", "f"].map((id) => screen.getByTestId(id).textContent)).toEqual(Array(6).fill("3"));
    const asked = mocks.api.mock.calls.map(([path]) => path as string);
    expect(asked.filter((path) => path === "/approvals")).toHaveLength(1);
    expect(asked.filter((path) => path === "/parked")).toHaveLength(1);
    expect(asked.filter((path) => path === "/plugins")).toHaveLength(1);
    expect(asked.filter((path) => path === "/approvals?state=paused")).toHaveLength(1);
  });

  it("is read by a page drawn alone, which has no provider above it", async () => {
    render(<Says id="alone" />);
    await waitFor(() => expect(screen.getByTestId("alone").textContent).toBe("3"));
  });

  it("is the number the Approvals page says under its title, token-waiting connectors included, so the page and the badge agree", async () => {
    render(<MemoryRouter initialEntries={["/approvals"]}><NeedsYouProvider><Says id="badge" /><Approvals /></NeedsYouProvider></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("badge").textContent).toBe("3"));
    expect(await screen.findByText("3 waiting on you")).toBeTruthy();
  });
});
