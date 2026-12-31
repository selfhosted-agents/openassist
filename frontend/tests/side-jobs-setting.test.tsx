/* A side call says where its model is chosen, and the Models page can put every side job on the chat model in one tap.
 *
 * The row links to the job's Models row, a link to a folded row opens the fold on it, and "Use my chat model for all side jobs" writes the reader,
 * the safety check, the summariser and the utility model in one `PUT /settings`. Nothing is written until the tap: a job is a role the owner points at any model. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => "" }));

import type { TraceStep } from "../src/contract/wire";
import { traceRows } from "../src/surfaces/chat/traceRows";
import Models from "../src/surfaces/models/Models";
import { SideJobs } from "../src/surfaces/models/SideJobs";
import type { Setting } from "../src/surfaces/settings/parts";

const model = (over: Record<string, unknown> = {}): TraceStep => ({
  seq: 1, kind: "model_call", ts: 1_000, span_id: "m1", parent_id: null, provider: "ollama-local", model: "qwen2.5:7b-instruct", local: true,
  tier: "fast", tokens_in: 10, tokens_out: 5, cache_read: 0, cost: 0, allowed: 1, latency_ms: 100, status: "ok", ...over,
}) as TraceStep;

const lever = (key: string, value: unknown, over: Partial<Setting> = {}): Setting => ({
  key, label: key, help: "", kind: Array.isArray(value) ? "list" : "enum", unit: "", choices: [], minimum: null, maximum: null, value, source: "default", ...over,
});

const LEVERS = [
  lever("models.chain", ["anthropic/claude-sonnet-4-5"], { source: "set" }),
  lever("models.reader_class", "auto"),
  lever("models.reviewer", "chain"),
  lever("models.summariser", "chat/*"),
  lever("models.utility", "ollama-local/qwen2.5:7b-instruct"),
];

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(
    path === "/settings" ? { settings: LEVERS } : path === "/models" ? { data: [] } : path === "/models/chain" ? { chain: [], answers_now: null }
      : path === "/models/roles" || path === "/approvals" ? [] : path === "/providers" ? { providers: [] } : {}));
});

describe("a side call in the trace", () => {
  it("links to its job's row on the Models page; the chat model's own call does not", () => {
    const reader = model({ purpose: "reader", span_id: "r1" });
    const critic = model({ purpose: "critic", overhead: true, span_id: "c1", seq: 2 });
    const chat = model({ provider: "anthropic", model: "claude-sonnet-4-5", local: false, span_id: "a1", seq: 3 });
    const rows = traceRows([reader, critic, chat], "normal").rows;
    expect(rows.map((r) => r.name)).toEqual(["page reader · qwen2.5:7b-instruct", "safety check · qwen2.5:7b-instruct", "claude-sonnet-4-5"]);
    expect(rows.map((r) => r.setting?.to ?? null)).toEqual(["/models#page-reader", "/models#safety-check", null]);
    expect(rows[0]!.setting!.words).toBe("Change in Settings › Models");
  });
});

describe("the Models page", () => {
  it("opens the folded jobs on the row a link names", async () => {
    render(<MemoryRouter initialEntries={["/models#safety-check"]}><Models /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Safety check" })).toBeTruthy();
    expect(screen.getByTestId("more-model-jobs").getAttribute("aria-expanded")).toBe("true");
  });

  it("opens on Memory search for the link a Health warning carries (`/models#memory-search`)", async () => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(
      path === "/settings" ? { settings: [...LEVERS, lever("models.embedder_on", true), lever("models.embedder", "nomic-embed-text")] } : path === "/models" ? { data: [] }
        : path === "/models/chain" ? { chain: [], answers_now: null } : path === "/models/roles" || path === "/approvals" ? [] : path === "/providers" ? { providers: [] }
          : path === "/memory/embedder" ? { on: true, model: "nomic-embed-text", present: true, done: 1, total: 2, last_error: { reason: "x", at: 1 } } : {}));
    render(<MemoryRouter initialEntries={["/models#memory-search"]}><Models /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Memory search" })).toBeTruthy();
    expect(screen.getByTestId("more-model-jobs").getAttribute("aria-expanded")).toBe("true");
  });

  it("keeps the jobs folded when no row is named", async () => {
    render(<MemoryRouter initialEntries={["/models"]}><Models /></MemoryRouter>);
    expect((await screen.findByTestId("more-model-jobs")).getAttribute("aria-expanded")).toBe("false");
  });
});

describe("all side jobs on the chat model", () => {
  const byKey = (levers: Setting[]) => new Map(levers.map((l) => [l.key, l]));

  it("writes the reader, the safety check, the summariser and the utility model in one save, and only on the tap", async () => {
    const saveAll = vi.fn().mockResolvedValue(undefined);
    render(<ul><SideJobs chain={LEVERS[0]} byKey={byKey(LEVERS)} saveAll={saveAll} /></ul>);
    expect(saveAll).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Use my chat model for all side jobs" }));
    await waitFor(() => expect(saveAll).toHaveBeenCalledWith({
      "models.reader_class": "chat", "models.reviewer": "chain", "models.summariser": "chat/*", "models.utility": "anthropic/claude-sonnet-4-5",
    }));
  });

  it("says it is done once every side job follows the chat model, and asks for a main model while there is none", () => {
    const on = [LEVERS[0]!, lever("models.reader_class", "chat"), lever("models.reviewer", "chain"), lever("models.summariser", "chat/*"),
      lever("models.utility", "anthropic/claude-sonnet-4-5")];
    const { unmount } = render(<ul><SideJobs chain={LEVERS[0]} byKey={byKey(on)} saveAll={vi.fn()} /></ul>);
    expect(screen.queryByRole("button", { name: /Use my chat model/ })).toBeNull();
    expect(screen.getByTestId("side-jobs-state").textContent).toContain("use claude-sonnet-4-5, your chat model");
    unmount();
    render(<ul><SideJobs chain={lever("models.chain", [])} byKey={byKey([])} saveAll={vi.fn()} /></ul>);
    expect(screen.getByTestId("side-jobs-state").textContent).toBe("Choose a main model first.");
  });
});
