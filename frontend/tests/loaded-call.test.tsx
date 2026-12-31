/* A CALL THAT ONLY LOADED A TOOL IS NOT A CALL THAT RAN (`core/tools/discovery.py`, `core/runs/record.LOADED`).
 *
 * A model that calls a plugin tool the loop held back gets the tool loaded and is asked to call it again. That row has `status: "loaded"` and `allowed: null`. The wall: no
 * surface reads it as a failure (no red, no "needs attention"), as a refusal or a card, or counts it as a tool used; the call that follows is the one that did something.
 * The control: the same row with another status is still a failure, so the exemption is the one word and not a hole.
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: vi.fn(() => Promise.resolve({})) }));

import { isLoaded } from "../src/kernel/lib/loadedCall";
import { NoToolRan, claimsChange, showsNoToolRan } from "../src/surfaces/chat/NoToolRan";
import { callsOf } from "../src/kernel/lib/calls";
import { Steps } from "../src/surfaces/chat/Steps";
import { noticesOf } from "../src/surfaces/chat/SystemNotice";
import { Timeline } from "../src/surfaces/chat/Timeline";
import { receiptOf } from "../src/surfaces/chat/receiptFacts";
import { statsOf } from "../src/surfaces/chat/traceStats";
import { traceRows } from "../src/surfaces/chat/traceRows";

import type { TraceStep } from "../src/contract/wire";

const T0 = 1_000_000;
const FORK = "mcp__github__fork_repo";
const tool = (seq: number, span: string, over: Partial<Extract<TraceStep, { kind: "tool_call" }>> = {}): TraceStep => ({
  seq, kind: "tool_call", ts: T0 + seq * 100, span_id: span, parent_id: null, tool: FORK, input: {}, says: "forked", allowed: 1, status: "ok",
  latency_ms: 20, step: seq, ...over,
});
const LOADED: TraceStep = tool(1, "c1", { allowed: null, status: "loaded", says: `Loaded ${FORK}; call it again with the same arguments.` });
const RAN: TraceStep = tool(2, "c2");
const ASKED: TraceStep = { seq: 0, kind: "prompt", ts: T0, text: "Fork the repo" };

describe("which row is one", () => {
  it("is the status `loaded` with no decision, and nothing else", () => {
    expect(isLoaded(LOADED as { status: string; allowed: number | null })).toBe(true);
    expect(isLoaded({ status: "loaded", allowed: undefined })).toBe(true);
    expect(isLoaded({ status: "loaded", allowed: 1 })).toBe(false);
    expect(isLoaded({ status: "error", allowed: null })).toBe(false);
    expect(isLoaded({ status: "ok", allowed: 1 })).toBe(false);
  });
});

describe("the steps block above the answer", () => {
  it("counts the call that ran and not the one that only loaded its tool, and shows no failure", () => {
    expect(callsOf([LOADED, RAN]).map((c) => c.status)).toEqual(["ok"]);
    render(<Steps calls={callsOf([LOADED, RAN])} ms={900} />);
    expect(screen.getByRole("button", { name: /Used 1 tool · 0\.9s/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Used 1 tool/ }));
    expect(screen.queryByText("Failed")).toBeNull();
  });

  it("control: the same row with a failing status is still a failure", () => {
    render(<Steps calls={callsOf([{ ...LOADED, status: "error" } as TraceStep])} />);
    fireEvent.click(screen.getByRole("button", { name: /Used 1 tool/ }));
    expect(screen.getByText("Failed")).toBeTruthy();
  });
});

describe("the receipt", () => {
  it("counts one call for a heal and the call that followed it", () => {
    const facts = receiptOf([LOADED, RAN], null, null, false);
    expect(facts.calls).toBe(1);
    expect(receiptOf([LOADED], null, null, false).calls).toBe(0);
  });

  it("reads the trace's stats the same way", () => {
    expect(statsOf([LOADED, RAN]).tools).toBe(1);
  });

  it("draws the turn's receipt as one call, not two", () => {
    render(<MemoryRouter><Timeline steps={[ASKED, LOADED, RAN]} traceId="t1" onInspect={() => {}} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-calls").textContent).toMatch(/^1 call\b/);
  });
});

describe("the trace rows", () => {
  it("say loaded and not run, and ask for nobody's attention", () => {
    const { rows } = traceRows([ASKED, LOADED, RAN], "normal");
    const heal = rows.find((r) => r.verdict.startsWith("loaded"))!;
    expect(heal.verdict).toBe("loaded, not run");
    expect(heal.stop).toBe(false);
    expect(heal.needs).toBe(false);
  });

  it("control: a tool call with another odd status still asks", () => {
    const { rows } = traceRows([ASKED, tool(1, "c1", { status: "error", allowed: 1 })], "normal");
    expect(rows.some((r) => r.needs && r.stop)).toBe(true);
  });
});

describe("the notice and the no-tool line", () => {
  it("a heal is no failed connector call, and a turn whose only row is one still ran no tool", () => {
    expect(noticesOf([{ ...LOADED, says: "401 Unauthorized: credential" } as TraceStep])).toEqual([]);
    const claim = "I have created /mnt/notes/today.md for you.";
    expect(claimsChange(claim)).toBe(true);
    expect(showsNoToolRan(claim, [LOADED])).toBe(true);
    expect(showsNoToolRan(claim, [LOADED, RAN])).toBe(false);
    render(<NoToolRan answer={claim} rows={[LOADED]} />);
    expect(screen.getByTestId("no-tool-ran")).toBeTruthy();
  });
});
