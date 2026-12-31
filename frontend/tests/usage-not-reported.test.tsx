/* A call whose provider sent no usage (a gateway that ends a tool-call stream with nothing, or with zeros) is not a call that read nothing: its tokens are unknown. The server marks it
 * (`timings.usage_reported: false`, `core/inference/model.py`) and every reading of tokens leaves it out: the receipt says "usage not reported", the cache-miss count does not count it
 * as a cold call, the trace row says so instead of "0 in / 0 out", and the share of the window comes from the last call that reported. */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Receipt } from "../src/surfaces/chat/Receipt";
import { contextOf, usageMissing } from "../src/surfaces/chat/contextFacts";
import { receiptOf, speedWord, thoughtWord, usageWord } from "../src/surfaces/chat/receiptFacts";
import { callOut } from "../src/surfaces/chat/traceRows";

const reported = (extra: Record<string, unknown> = {}) => ({ kind: "model_call", model: "claude/sonnet", provider: "custom", tokens_in: 800, cache_read: 9_444, ts: 1_000_000, latency_ms: 2_000,
                                                             timings: { context_window: 200_000, ttft_ms: 1_500 }, ...extra });
const silent = (extra: Record<string, unknown> = {}) => reported({ tokens_in: 0, cache_read: 0, timings: { context_window: 200_000, usage_reported: false }, ...extra });

describe("usageMissing", () => {
  it("is the server's exact claim and nothing else, on a model call", () => {
    expect(usageMissing(silent())).toBe(true);
    expect(usageMissing({ ...silent(), timings: JSON.stringify({ usage_reported: false }) })).toBe(true);
    expect(usageMissing(reported())).toBe(false);
    expect(usageMissing(reported({ timings: { usage_reported: true } }))).toBe(false);
    expect(usageMissing({ ...silent(), kind: "tool_call" })).toBe(false);
    expect(usageMissing({ kind: "model_call", tokens_in: 0, cache_read: 0 })).toBe(false);      // a row from before the flag says nothing: it is not guessed at
  });
});

describe("the cache-miss count", () => {
  it("leaves a call that reported no usage out, and compares the calls either side of it", () => {
    const rows = [reported(), silent({ ts: 1_010_000 }), reported({ ts: 1_020_000 })];
    expect(contextOf(rows)).toMatchObject({ misses: 0 });
  });

  it("still counts a real loss between two calls that reported", () => {
    const rows = [reported({ cache_read: 20_000 }), silent({ ts: 1_010_000 }), reported({ cache_read: 0, ts: 1_020_000 })];
    expect(contextOf(rows)).toMatchObject({ misses: 1 });
  });

  it("takes the window's share from the last call that reported, not from a silent one", () => {
    const rows = [reported({ tokens_in: 20_000, cache_read: 0 }), silent({ ts: 1_010_000 })];
    expect(contextOf(rows)?.percent).toBe(10);
  });

  it("has no context line when no call reported", () => {
    expect(contextOf([silent(), silent({ ts: 1_010_000 })])).toBeNull();
  });
});

describe("the receipt", () => {
  const facts = (rows: Record<string, unknown>[]) => receiptOf(rows as never, "custom/claude/sonnet", null, false);

  it("counts the calls that reported nothing, out of the turn's own model calls", () => {
    const got = facts([reported(), silent({ ts: 1_010_000 }), silent({ ts: 1_020_000 }), silent({ overhead: true, ts: 1_030_000 })]);
    expect([got.modelCalls, got.unreported]).toEqual([3, 2]);
    expect(usageWord(got)).toBe("usage not reported on 2 of 3 calls");
  });

  it("says plainly when none of them reported, and says nothing when all did", () => {
    expect(usageWord(facts([silent()]))).toBe("usage not reported");
    expect(usageWord(facts([reported(), reported({ ts: 1_010_000 })]))).toBeNull();
  });

  it("does not count a silent call as one that read nothing in the share it reused", () => {
    const got = facts([reported(), silent({ ts: 1_010_000 })]);
    expect(got.read).toBe(10_244);
    expect(speedWord(got)).toBe("First word 1.5 s · 92% reused");
  });

  it("is drawn beside the speed line", () => {
    render(<Receipt facts={facts([reported(), silent({ ts: 1_010_000 })])} partial={false} />);
    expect(screen.getByTestId("receipt-usage").textContent).toBe("usage not reported on 1 of 2 calls");
  });

  it("draws nothing for a turn whose calls all reported", () => {
    render(<Receipt facts={facts([reported()])} partial={false} />);
    expect(screen.queryByTestId("receipt-usage")).toBeNull();
  });
});

describe("the thinking line", () => {
  const facts = (rows: Record<string, unknown>[]) => receiptOf(rows as never, "custom/claude/sonnet", null, false);
  const thought = (n: number | null, out: number, extra: Record<string, unknown> = {}) => reported({ tokens_out: out, timings: { context_window: 200_000, thought_tokens: n }, ...extra });

  it("says the output and the thinking inside it, beside what was sent", () => {
    render(<Receipt facts={facts([thought(1_116, 1_146)])} partial={false} detailed />);
    expect(screen.getByTestId("receipt-thought").textContent).toBe("1,146 out, 1,116 of it thinking");
  });

  it("says not reported for a provider that gave no count, never 0", () => {
    render(<Receipt facts={facts([thought(null, 40)])} partial={false} detailed />);
    expect(screen.getByTestId("receipt-thought").textContent).toBe("40 out, thinking not reported");
    expect(thoughtWord(facts([thought(30, 100), thought(null, 40, { ts: 1_010_000 })]))).toBe("140 out, 30 of it thinking, not reported on 1 of 2 calls");
  });

  it("draws nothing for a turn stored before the count", () => {
    expect(thoughtWord(facts([reported({ tokens_out: 40 })]))).toBeNull();
  });
});

describe("the trace row", () => {
  const step = (extra: Record<string, unknown>) => ({ kind: "model_call", tokens_in: 800, tokens_out: 40, cache_read: 0, cost: 0, ...extra }) as never;

  it("says usage was not reported where it would have said 0 in / 0 out", () => {
    expect(callOut(step({ tokens_in: 0, tokens_out: 0, timings: { usage_reported: false } }))).toBe("usage not reported");
  });

  it("keeps the figures of a call that reported", () => {
    expect(callOut(step({}))).toBe("800 in / 40 out");
  });
});
