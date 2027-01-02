/* THE WEB PATH under a turn's waterfall (`WebPath.tsx`): search, fetch, the reader, its capped answer, the chat model, drawn only for a turn that
 * fetched a page and only from that turn's own steps. A reader that did not answer is said, not drawn as if it had. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TraceStep } from "../src/contract/wire";
import { WebPath, webPath } from "../src/surfaces/chat/WebPath";

const tool = (seq: number, name: string, input: unknown = null): TraceStep => ({
  seq, kind: "tool_call", ts: 1_000 + seq, span_id: `c${seq}`, parent_id: null, tool: name, input, says: "", outcome: "ran", allowed: 1, status: "ok", latency_ms: 5, step: seq,
});
const reader = (seq: number, over: Partial<Extract<TraceStep, { kind: "model_call" }>> = {}): TraceStep => ({
  seq, kind: "model_call", ts: 1_000 + seq, span_id: `m${seq}`, parent_id: null, provider: "ollama-local", model: "llama3.2:3b", tier: null,
  tokens_in: 900, tokens_out: 312, cache_read: 0, cost: 0, allowed: 1, latency_ms: 200, status: "ok", local: true, purpose: "reader", ...over,
});
const labels = (steps: TraceStep[]) => webPath(steps)?.map((h) => h.text);

describe("the hops a page took", () => {
  it("is search, fetch, the toolless reader, its capped answer and the chat model", () => {
    const steps = [tool(1, "web_search", { query: "vzdump" }), tool(2, "web_fetch", { url: "https://pve.proxmox.com/pve-docs/chapter-vzdump.html", prompt: "keep-weekly?" }), reader(3)];
    expect(labels(steps)).toEqual(["web_search · edge", "fetch pve.proxmox.com · edge", "page reader · toolless · local", "capped answer · 312 tokens", "chat model"]);
  });

  it("leaves the search out of a turn that did not search, and says a cloud reader is cloud", () => {
    expect(labels([tool(2, "web_fetch", { url: "https://a.example/x" }), reader(3, { local: false, provider: "anthropic" })])).toEqual([
      "fetch a.example · edge", "page reader · toolless · cloud", "capped answer · 312 tokens", "chat model"]);
  });

  it("says nothing of where a reader ran when any reader recorded nothing", () => {
    expect(labels([tool(2, "web_fetch", { url: "https://a.example/x" }), reader(3, { local: undefined, provider: "anthropic" })])).toEqual([
      "fetch a.example · edge", "page reader · toolless", "capped answer · 312 tokens", "chat model"]);
    expect(labels([tool(2, "web_fetch", { url: "https://a.example/x" }), reader(3), reader(4, { local: undefined })])?.[1]).toBe("page reader · toolless");
  });

  it("names how many pages were fetched and sums what the reader wrote", () => {
    const steps = [tool(1, "web_fetch", { url: "https://a.example/1" }), tool(2, "web_fetch", { url: "https://b.example/2" }), tool(3, "web_fetch", { url: "https://a.example/3" }),
                   reader(4), reader(5, { tokens_out: 100 })];
    expect(labels(steps)).toEqual(["fetch a.example and 1 more · edge", "page reader · toolless · local", "capped answer · 412 tokens", "chat model"]);
    expect(webPath(steps)![0].title).toBe("a.example, b.example");
  });

  it("says a reader that did not answer, and draws no capped answer for it", () => {
    expect(labels([{ ...tool(1, "web_fetch", { url: "https://a.example/" }), status: "error" }])).toEqual(["fetch a.example · edge", "page reader · did not answer", "chat model"]);
  });

  it("says the reader answered when the fetch came back with its answer though the reader's own call is not among the steps", () => {
    expect(labels([tool(1, "web_fetch", { url: "https://a.example/" })])).toEqual(["fetch a.example · edge", "page reader · answered", "chat model"]);
  });

  it("reads a host from the one-line summary when the arguments were not kept", () => {
    expect(labels([{ ...tool(1, "web_fetch", null), input_summary: "https://docs.example/page?q=1" }])?.[0]).toBe("fetch docs.example · edge");
  });

  it("is nothing for a turn that fetched no page, a search alone included, and nothing for another model call", () => {
    expect(webPath([tool(1, "web_search", { query: "x" })])).toBeNull();
    expect(webPath([reader(1, { purpose: undefined })])).toBeNull();
    expect(webPath([])).toBeNull();
  });
});

describe("the strip", () => {
  it("is drawn with the sentence that says the chat model never saw the page, and a capped answer marked", () => {
    render(<WebPath steps={[tool(1, "web_fetch", { url: "https://pve.proxmox.com/x" }), reader(2)]} />);
    const strip = screen.getByRole("group", { name: "How web content reached the answer" });
    expect(strip.textContent).toContain("The chat model never saw the page.");
    expect(strip.textContent).toContain("capped answer · 312 tokens");
  });

  it("draws nothing for a turn with no page", () => {
    render(<WebPath steps={[tool(1, "bash")]} />);
    expect(screen.queryByTestId("web-path")).toBeNull();
  });
});

describe("the waterfall's row for the reader", () => {
  it("names the page reader's call as that and not as the turn's plan or answer", async () => {
    const { traceRows } = await import("../src/surfaces/chat/traceRows");
    const steps: TraceStep[] = [tool(1, "web_fetch", { url: "https://a.example/" }), reader(2),
      { seq: 3, kind: "answer", ts: 2_000, text: "It says so.", status: "ok" }];
    const names = traceRows(steps, "normal").rows.map((r) => r.name);
    expect(names).toContain("page reader · llama3.2:3b");
  });
});
