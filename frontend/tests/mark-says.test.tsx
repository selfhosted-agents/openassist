/* THE PILL AND THE CHAT LINE SAY THE SAME WORDS during a model call, because both read the one turn. The server's `says` (`busyWith`) is the same string in both; where the turn has no `says` the chat
 * line and the pill used to fall back to different words ("Reading your request…" against "Thinking"), and where a turn had both a rate-limit wait and a `says` they chose differently. This drives the
 * real chat line (`WorkingLine`) and the real now line (`nowLine`) over the same turns. A cloud model that has been silent for a while is "Waiting for the model…" in the chat alone: that is a clock and a
 * provider lookup, which the pill does not make. */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { nowLine, wordsOf } from "../src/kernel/lib/nowline";
import type { Turn } from "../src/kernel/lib/turntypes";
import { WorkingLine } from "../src/surfaces/chat/TurnParts";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: async () => ({ providers: [] }) }));
afterEach(cleanup);

const aTurn = (fields: Partial<Turn> = {}): Turn => ({
  key: 1, traceId: "t1", startedMs: Date.now(), session: "s", prompt: "write about 700 words", output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [],
  model: "custom/claude/sonnet", caps: { toolCalls: 80 } as never, ...fields,
});
const think = { state: "thinking", more: 0, until: 0, by: "t1" } as const;
const pill = (turn: Turn) => wordsOf(nowLine({ view: think, turns: [turn], rows: [], cards: [] }));
/** The chat line, whole. */
const chatSays = (turn: Turn) => {
  render(<WorkingLine turn={turn} />);
  const text = screen.getByTestId("working-line").textContent || "";
  cleanup();
  return text;
};

describe("one turn, two lines", () => {
  const turns: [string, Turn][] = [
    ["the server's own words", aTurn({ busyWith: "Looking through your notes" })],
    ["a rate-limit wait", aTurn({ waitingFor: "waiting 4 s for claude/sonnet — rate-limited" })],
    ["a rate-limit wait over the server's words", aTurn({ waitingFor: "waiting 4 s for claude/sonnet — rate-limited", busyWith: "Looking through your notes" })],
    ["a model routed and not yet heard from", aTurn()],
    ["a request not yet routed", aTurn({ model: undefined, caps: undefined })],
    ["words arriving", aTurn({ output: "The" })],
  ];
  it.each(turns)("say the same for %s", (_name, turn) => {
    expect(chatSays(turn)).toContain(pill(turn));
  });

  it("keep the pill's own word once the turn has run a tool, where the chat's line is about the steps", () => {
    const ran = aTurn({ stepCount: 1, steps: [{ kind: "tool_call", tool: "web_fetch", span_id: "s1", status: "ok" }] as never });
    expect(pill(ran)).toBe("Thinking");
  });
});
