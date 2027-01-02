/* WHAT BECAME OF A TOOL CALL IS THE SERVER'S WORD (`outcome`, `core/outcome.py`), worded in one place (`kernel/lib/calls.ts`).
 *
 * The wall: no other file in `src/` says a call was refused or sent back from `allowed` or `status` (the bug class that made three screens disagree). The control: the same
 * scan does find such a line. And a row that carries no outcome, or one this build does not know, reads "not recorded" everywhere: never "Allowed", never "Ran", never a throw.
 */
import { describe, expect, it } from "vitest";

import { NOT_RECORDED, callsOf, outcomeOf, wordsOf } from "../src/kernel/lib/calls";
import { toolVerdict } from "../src/surfaces/activity/words";
import { applySpan } from "../src/kernel/lib/tracesteps";
import { traceRows } from "../src/surfaces/chat/traceRows";
import { taskLog } from "../src/surfaces/chat/watchModel";

import type { TraceStep } from "../src/contract/wire";

const FILES = import.meta.glob("../src/**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>;
const HOME = "../src/kernel/lib/calls.ts";
const PREDICATE = /\b(?:status\s*[!=]==?\s*["'](?:challenged|denied)["']|allowed\s*[!=]==?\s*0\b)/;

const offenders = (files: Record<string, string>): string[] =>
  Object.entries(files).filter(([path, text]) => path !== HOME && text.split("\n").some((line) => PREDICATE.test(line.replace(/\/\/.*$/, "")))).map(([path]) => path).sort();

describe("what became of a call is read off its outcome, in one file", () => {
  it("no file but calls.ts asks a row's status or allowed whether a call was refused or sent back", () => {
    expect(Object.keys(FILES).length).toBeGreaterThan(100);
    expect(offenders(FILES)).toEqual([]);
  });

  it("finds one when a file does", () => {
    expect(offenders({ "a.ts": 'const x = s.status === "challenged" ? 1 : 2;', "b.ts": "const y = step.allowed === 0;", "c.ts": "const z = step.allowed === 1;", [HOME]: "s.allowed === 0" })).toEqual(["a.ts", "b.ts"]);
  });
});

describe("a call with no outcome, or one this build does not know, is not recorded and never ran", () => {
  const row = (over: Record<string, unknown>) => ({ kind: "tool_call", tool: "bash", span_id: "s1", allowed: 1, status: "ok", ...over });

  it("words it neutral from the one table, with and without a gate decision", () => {
    for (const outcome of [undefined, null, "", "sideways", "toString", "constructor"]) {
      for (const allowed of [1, null, 0]) {
        const call = callsOf([row({ outcome, allowed }) as never])[0]!;
        const said = outcomeOf(call);
        expect(said.word, `${String(outcome)}/${allowed}`).toBe("Not recorded");
        expect(said.tone).toBe("neutral");
      }
      expect(wordsOf(outcome as string)).toEqual(NOT_RECORDED);
      expect(toolVerdict({ outcome })).toBe("not recorded");
    }
  });

  it("a non-zero exit or a reason does not make a call with no outcome a failure: the word is read before any execution metadata", () => {
    for (const outcome of [undefined, null, "", "sideways"]) {
      for (const meta of [{ exit: 1 }, { exit: 127, reason: "exception" }, { reason: "room_unavailable" }, { exit: 2, ran_ms: 40, allowed: 1 }]) {
        const said = outcomeOf({ tool: "bash", outcome, ...meta } as never);
        expect(said, `${String(outcome)}/${JSON.stringify(meta)}`).toEqual({ word: "Not recorded", tone: "neutral" });
      }
    }
    const [call] = callsOf([{ kind: "tool_call", tool: "bash", span_id: "s1", exit: 1, status: "error" } as never]);
    expect(outcomeOf(call!)).toEqual({ word: "Not recorded", tone: "neutral" });
  });

  it("a known outcome is still worded by the table, and a call that could not start is Not run, in the stop hue", () => {
    expect(wordsOf("refused").word).toBe("Refused");
    expect(wordsOf("not_run")).toMatchObject({ word: "Not run", tone: "stop" });
    expect(outcomeOf({ tool: "bash", outcome: "not_run", reason: "room_unavailable" })).toEqual({ word: "Not run", tone: "stop", note: "room unavailable" });
    expect(outcomeOf({ tool: "bash", outcome: "ran", allowed: 1 }).word).toBe("Allowed");
    expect(outcomeOf({ tool: "bash", outcome: "failed", exit: 1 })).toEqual({ word: "Failed", tone: "stop", note: "exit 1" });
  });

  it("a live span that names none is a step that names none, and neither the run view nor the task's log says it ran", () => {
    const [first] = applySpan([], { kind: "tool_call", span_id: "s1", tool: "bash", allowed: 1, status: "ok", ts: 1 } as never);
    expect((first as Extract<TraceStep, { kind: "tool_call" }>).outcome).toBeNull();
    const steps = [first!, { ...first!, span_id: "s2", seq: 2, outcome: "sideways" as never }] as TraceStep[];
    const { rows } = traceRows(steps, "normal");
    const lines = taskLog(steps, rows, null, false);
    expect(rows.map((r) => r.verdict)).toEqual(["not recorded", "not recorded"]);
    expect(lines.map((l) => l.verdict)).toEqual(["not recorded", "not recorded"]);
  });
});
