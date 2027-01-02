import { describe, expect, it } from "vitest";
import { clock, clock24, dayGap, midnight, sinceMidnight } from "../src/kernel/ui/clock";
import { madeCall, noPrice } from "../src/kernel/lib/price";
import { notPricedOf, priceWord, receiptOf, type Facts } from "../src/surfaces/chat/receiptFacts";
import { cost, spend } from "../src/kernel/lib/format";
import rule from "./fixtures/price-rule.json";

const at = new Date(2026, 9, 15, 13, 4).getTime();

describe("clock", () => {
  it("says the 12-hour time", () => expect(clock(at)).toBe("01:04 PM"));
  it("clock24 says the 24-hour time", () => expect(clock24(at)).toBe("13:04"));
});

describe("and price", () => {
  const facts = (over: Partial<Facts>): Facts => ({
    model: null, calls: 0, asked: 0, waiting: 0, refused: 0, left: [], stayed: [], unrecorded: 0, endpoints: [], cost: 0, open: 0, ...over,
  });
  const money = (usd: number) => `$${usd}`;

  describe("the owner's day", () => {
    const noon = new Date(2026, 10, 5, 12, 0).getTime();

    it("starts at local midnight, and a window from it is never zero", () => {
      expect(new Date(midnight(noon)).getHours()).toBe(0);
      expect(sinceMidnight(noon)).toBe("0.500000");
      expect(sinceMidnight(midnight(noon))).toBe("0.000001");
    });

    it("counts calendar days between midnights, so the night the clocks move is still one day", () => {
      expect(dayGap(noon, noon - 3_600_000)).toBe(0);
      expect(dayGap(noon, new Date(2026, 10, 4, 23, 59).getTime())).toBe(1);
      /* 2026-11-01 is the night a US clock goes back: that day is 25 hours long. */
      expect(dayGap(new Date(2026, 10, 2, 0, 30).getTime(), new Date(2026, 10, 1, 0, 30).getTime())).toBe(1);
    });
  });

  describe("the receipt's price word", () => {
    const ENDPOINT = { slug: "ollama-local", left: false };

    it("says local only when a model answered, none of it left and no task of its is still going", () => {
      expect(priceWord(facts({ endpoints: [ENDPOINT] }), money)).toBe("local");
      expect(priceWord(facts({ endpoints: [ENDPOINT], open: 1 }), money)).toBeNull();
      expect(priceWord(facts({ endpoints: [ENDPOINT], open: 1, cost: 0.5 }), money)).toBe("$0.5");
      expect(priceWord(facts({ endpoints: [ENDPOINT, { slug: "openai", left: true }] }), money)).toBe("$0");
    });

    it("draws a figure for spend with no model call and nothing for a turn that cost nothing and called nothing", () => {
      expect(priceWord(facts({ cost: 0.25 }), money)).toBe("$0.25");
      expect(priceWord(facts({}), money)).toBeNull();
    });

    it("says not priced for calls that left and recorded no price (an endpoint declared free records 0), never $0, beside the priced calls' dollars", () => {
      const call = (over: Record<string, unknown> = {}) => ({ kind: "model_call", provider: "custom", model: "claude/haiku", local: false,
        tokens_in: 3000, cache_read: 15000, tokens_out: 1000, cost: 0, ...over });
      const price = (rows: ReturnType<typeof call>[]) => priceWord(receiptOf(rows, null, null, false), money);
      expect(price([call()])).toBe("not priced");
      expect(price([call(), call({ provider: "anthropic", cost: 0.004 })])).toBe("$0.004, 1 call not priced");
      expect(price([call({ local: true })])).toBe("local");
      // A call whose provider reported no usage has no tokens: it is the usage line's, not a call nobody priced.
      expect(receiptOf([call({ tokens_in: 0, cache_read: 0, tokens_out: 0 })], null, null, false).unpriced).toBe(0);
    });

    it("holds the server's rule (price-rule.json): a task's pause, stop, resume or crash row is no call nobody priced, and declared free is said only of a call that left", () => {
      /* Each row as the server sends a call (`core/sessions/transcript._work`): `local` only when the row recorded where it ran. */
      const rows = rule.rows.map(({ provider, status, cost, tokens_in, cache_read, tokens_out, on_machine }) => ({
        kind: "model_call", provider, status, cost, tokens_in, cache_read, tokens_out, ...(on_machine === null ? {} : { local: on_machine === 1 }) }));
      expect(rows.map((row) => [madeCall(row), noPrice(row)])).toEqual(rule.rows.map((row) => [row.made, row.no_price]));
      /* THE SAME ROWS AS A BACKGROUND TASK'S CALLS, under a turn whose own call was priced: only the calls nobody priced are said so. */
      const turn = (reach: typeof rows) => receiptOf([{ kind: "model_call", provider: "anthropic", local: false, cost: 0.007, tokens_in: 10, tokens_out: 5 },
        { outcome: "ran", kind: "tool_call", tool: "spawn", span_id: "s", status: "ok", allowed: 1, unfinished: 0, reach }], null, null, false);
      const facts = turn(rows);
      expect([facts.unpriced, facts.unpricedUnsaid]).toEqual([3, 1]);
      expect(priceWord(facts, (usd) => usd.toFixed(4))).toBe("0.0077, 3 calls not priced");
      expect(notPricedOf(facts)).toBe("2 calls went to an endpoint declared free of charge, so no price is recorded. A call recorded no price, and not where it ran. The tokens are real.");
      /* A priced task that paused on a card and was resumed is priced whole: its closing row and its resume's stamp are no calls, even cut to keys with no tokens. */
      const paused = rows.filter((_, i) => ["priced by the book", "the closing row of a task that paused on a card", "the stamp of a task's resume"].includes(rule.rows[i]!.case));
      expect(priceWord(turn(paused), (usd) => usd.toFixed(4))).toBe("0.0077");
      expect(priceWord(turn(paused.map(({ tokens_in: _in, cache_read: _cached, tokens_out: _out, ...row }) => row)), (usd) => usd.toFixed(4))).toBe("0.0077");
    });
  });
});

describe("cost rule", () => {
  describe("the one cost rule", () => {
    it("says local, zero, under a cent, and dollars", () => {
      expect(cost(0, "local")).toBe("local");
      expect(cost(0, "priced")).toBe("$0.00");
      expect(cost(0.004, "priced")).toBe("<$0.01");
      expect(cost(1.239, "priced")).toBe("$1.24");
    });
    it("says not priced, never a dollar figure, for work a call of which has no price, and a dash for no runs", () => {
      expect(cost(0.5, "unpriced")).toBe("not priced");
      expect(cost(null, "unpriced")).toBe("not priced");
      expect(spend(1200, null, "unpriced")).toBe("1,200 · not priced");
      expect(spend(0, null, "none")).toBe("—");
      expect(spend(1200, 0.04, "priced")).toBe("1,200 · $0.04");
    });
  });
});
