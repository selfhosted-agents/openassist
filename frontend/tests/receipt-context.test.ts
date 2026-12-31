/* The receipt's context line: how full the window was on the turn's last call, how many times the prefix was rebuilt on purpose (a pass), and how many times it was lost with no pass
 * to explain it, read off the model calls a turn already holds. A figure the rows do not carry is absent, not zero. */
import { describe, expect, it } from "vitest";

import { billedWord, contextOf, contextWord, sentWord } from "../src/surfaces/chat/contextFacts";

const call = (extra: Record<string, unknown> = {}) => ({ kind: "model_call", provider: "ollama-local", tokens_in: 1_000, cache_read: 0, ts: 1_000_000, latency_ms: 2_000, timings: { context_window: 32_768 }, ...extra });

describe("contextOf", () => {
  it("is the last call's prompt, cached tokens included, as a share of its window", () => {
    const got = contextOf([call({ tokens_in: 4_000, cache_read: 0 }), call({ tokens_in: 1_000, cache_read: 15_384, ts: 1_010_000 })]);
    expect(got).toEqual({ percent: 50, rebuilds: 0, misses: 0 });
  });

  it("carries the last call's request by section, and says nothing of a call that filed none", () => {
    const sent = { persona: 800, memory: 0, system: 300, history: 40, results: 0, schemas: 1_900 };
    const got = contextOf([call({ timings: { context_window: 32_768, context_tokens: { ...sent, persona: 1 } } }), call({ ts: 1_010_000, timings: { context_window: 32_768, context_tokens: sent } })]);
    expect(got?.sent).toEqual(sent);
    expect(sentWord(got)).toBe("What was sent: persona about 800 tokens · instructions about 300 tokens · the chat so far about 40 tokens · tool list about 1,900 tokens");
    expect(sentWord(contextOf([call()]))).toBeNull();
  });

  it("is absent when no call recorded its window (a turn stored before the field)", () => {
    expect(contextOf([call({ timings: {} })])).toBeNull();
    expect(contextOf([{ kind: "tool_call" }])).toBeNull();
  });

  it("reads the window from a timings string too, as a stored row carries it", () => {
    expect(contextOf([call({ timings: JSON.stringify({ context_window: 10_000 }), tokens_in: 1_000 })])?.percent).toBe(10);
  });

  it("counts a call that carries a pass as an expected rebuild and never as a miss", () => {
    const rows = [call({ cache_read: 20_000 }), call({ cache_read: 0, ts: 1_010_000, compaction: { outcome: "summarised", rung: "summary" } })];
    expect(contextOf(rows)).toMatchObject({ rebuilds: 1, misses: 0 });
  });

  it("counts a call that lost most of the cache the call before it read, with no pass and inside five minutes, as a miss", () => {
    const rows = [call({ cache_read: 20_000 }), call({ cache_read: 0, ts: 1_010_000 }), call({ cache_read: 100, ts: 1_020_000 })];
    expect(contextOf(rows)).toMatchObject({ rebuilds: 0, misses: 1 });         // the second lost it; the third had nothing before it to lose
  });

  it("does not count a cold call after a long quiet stretch, or one on a provider that reports no cache", () => {
    const quiet = [call({ cache_read: 20_000 }), call({ cache_read: 0, ts: 1_000_000 + 6 * 60_000 })];
    expect(contextOf(quiet)?.misses).toBe(0);
    const silent = [call({ cache_read: 0 }), call({ cache_read: 0, ts: 1_010_000 })];
    expect(contextOf(silent)?.misses).toBe(0);
  });

  it("leaves a recall or a reviewer (overhead) out of the turn's own calls", () => {
    expect(contextOf([call({ tokens_in: 8_192 }), call({ tokens_in: 30_000, overhead: true })])?.percent).toBe(25);
  });
});

describe("a window nobody knew", () => {
  const assumed = (extra: Record<string, unknown> = {}) => call({ timings: { context_window: 32_768, context_assumed: true }, ...extra });

  it("is drawn as tokens read and says the window is not known, never as a share of the figure it fell back to", () => {
    const got = contextOf([assumed({ tokens_in: 26_000, cache_read: 0 })]);
    expect(got).toMatchObject({ assumed: true, tokens: 26_000, rebuilds: 0, misses: 0 });
    expect(contextWord(got)).toBe("Context 26,000 tokens, window not known");
    expect(contextWord(got)).not.toMatch(/%/);
  });

  it("still counts rebuilds and cache misses, which do not depend on the window", () => {
    expect(contextWord({ percent: 100, rebuilds: 1, misses: 2, assumed: true, tokens: 1_200 })).toBe("Context 1,200 tokens, window not known · 1 rebuild · 2 cache misses");
  });

  it("reads the last call that reported, so a window known on the last call is a share again", () => {
    expect(contextOf([assumed(), call({ tokens_in: 8_192, ts: 1_010_000 })])).toEqual({ percent: 25, rebuilds: 0, misses: 0 });
  });

  it("is a plain share in a stored turn that carries no claim of the kind", () => {
    expect(contextWord(contextOf([call({ tokens_in: 32_000 })]))).toBe("Context 98%");
  });
});

describe("the share is OpenAssist's own measure of the request", () => {
  it("reads the size the trigger read, never the provider's count, and says that count beside it as billed", async () => {
    /* A gateway that summed its own agent's steps counted 210,000 tokens for a request the trigger read as 140,000 (twice the estimate and a harness prompt): 100% was drawn while no pass ran. */
    const rows = [call({ tokens_in: 205_000, cache_read: 5_000, timings: { context_window: 200_000, context_size: 140_000 } })];
    const facts = contextOf(rows);
    expect(facts).toEqual({ percent: 70, rebuilds: 0, misses: 0, billed: 210_000, tokens: 140_000 });
    /* two figures that differ each say what they count, the share its request's size beside it. */
    expect([contextWord(facts), billedWord(facts)]).toEqual(["Context 70% (140,000 tokens sent)", "210,000 billed by the provider"]);
    expect(billedWord(contextOf([call({ tokens_in: 9_000, timings: { context_window: 200_000, context_size: 9_000 } })]))).toBeNull();
    const { render, screen } = await import("@testing-library/react");
    const { receiptOf } = await import("../src/surfaces/chat/receiptFacts");
    const { Receipt } = await import("../src/surfaces/chat/Receipt");
    const { createElement } = await import("react");
    render(createElement(Receipt, { facts: receiptOf(rows as never, "m", null, false), partial: false }));
    expect([screen.getByTestId("receipt-context").textContent, screen.getByTestId("receipt-billed").textContent]).toEqual(["Context 70% (140,000 tokens sent)", "210,000 billed by the provider"]);
  });
});

describe("contextWord", () => {
  it("says the share, then the rebuilds and the misses only when there are some", () => {
    expect(contextWord({ percent: 54, rebuilds: 0, misses: 0 })).toBe("Context 54%");
    expect(contextWord({ percent: 54, rebuilds: 1, misses: 0 })).toBe("Context 54% · 1 rebuild");
    expect(contextWord({ percent: 54, rebuilds: 2, misses: 3 })).toBe("Context 54% · 2 rebuilds · 3 cache misses");
    expect(contextWord(null)).toBeNull();
  });
});

describe("the receipt", () => {
  it("draws the context line beside the speed line, and nothing for a turn that recorded no window", async () => {
    const { render, screen } = await import("@testing-library/react");
    const { receiptOf } = await import("../src/surfaces/chat/receiptFacts");
    const { Receipt } = await import("../src/surfaces/chat/Receipt");
    const { createElement } = await import("react");
    const rows = [call({ tokens_in: 3_000, cache_read: 13_384 })];
    render(createElement(Receipt, { facts: receiptOf(rows as never, "m", null, false), partial: false }));
    expect(screen.getByTestId("receipt-context").textContent).toBe("Context 50%");
    expect(screen.getByTestId("receipt-speed").textContent).toMatch(/82% reused/);
  });
});

describe("a pass on a live turn", () => {
  it("rides the span of the call it made room for into the step the receipt reads, so the rebuild is counted before any reload", async () => {
    const { reduce } = await import("../src/kernel/lib/tracesteps");
    const span = { kind: "model_call", span_id: "b", provider: "ollama-local", model: "m", tokens_in: 3_000, cache_read: 0, ts: 1_010_000, latency_ms: 2_000, status: "ok",
      timings: { context_window: 32_768 }, compaction: { rung: "summary", outcome: "summarised", freed: 8_000 } };
    const steps = reduce([["span", { kind: "model_call", span_id: "a", provider: "ollama-local", model: "m", tokens_in: 1_000, cache_read: 20_000, ts: 1_000_000, latency_ms: 2_000, status: "ok",
      timings: { context_window: 32_768 } }], ["span", span]] as never, "go");
    expect(contextOf(steps as never)).toMatchObject({ rebuilds: 1, misses: 0 });
    expect(contextWord(contextOf(steps as never))).toMatch(/1 rebuild$/);
  });
});
