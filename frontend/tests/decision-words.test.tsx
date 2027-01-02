/* ONE READING OF A CLOSED PAUSE, ON BOTH SURFACES THAT DRAW ONE. The Timeline's decided line
 * (`TimelineBody.tsx`) and the inspector's tool pill (`TurnInspector.tsx`) disagreed — one
 * said "decided · withdrawn", the other "held → expired" for the very same row — because
 * each had its own mapping. Both now call `decidedAs` (`ApprovalCard.tsx`); this table drives
 * every way a card is closed through BOTH renderers, so a word or a tone that drifts on
 * either one fails here.
 *
 * Every row is a shape the server stamps (`approvals.decided_via`): a tap (`single`), the
 * clock (`expire_stale`: decision `expired`, via `expired`), a run that moved past the card
 * (`supersede.withdraw_superseded`: decision `expired`, via `withdrawn`), and a stop
 * (`cancel.close_cards`: decision `denied`, via `stopped`). */
import { fireEvent, render, screen, act, cleanup } from "@testing-library/react";
import { describe, expect, it, afterEach, vi } from "vitest";
import TimelineBody from "../src/surfaces/chat/TimelineBody";
import TurnInspector from "../src/surfaces/chat/TurnInspector";
import { traceRows } from "../src/surfaces/chat/traceRows";
import type { TraceStep } from "../src/contract/wire";
import type { Turn } from "../src/kernel/lib/turntypes";
import { endpointSaid, hostRefused, listingWords } from "../src/surfaces/models/parts";
import { NEW } from "../src/surfaces/tasks/words";
import { SLOW_FIRST, WorkingLine } from "../src/surfaces/chat/TurnParts";


type Row = {
  name: string;
  fields: { decision: "approved" | "denied" | "expired";
            decided_via: "single" | "expired" | "withdrawn" | "stopped";
            scope: "once" | "run" | null;
            decided_by: string };
  lead: "decided" | "closed";
  words: string;
  stop: boolean;
};

const TABLE: Row[] = [
  { name: "approved, once", lead: "decided", words: "allowed once", stop: false,
    fields: { decision: "approved", decided_via: "single", scope: "once",
              decided_by: "session:3f9a1c2e@127.0.0.1" } },
  { name: "approved, for the run", lead: "decided", words: "allowed for this task", stop: false,
    fields: { decision: "approved", decided_via: "single", scope: "run",
              decided_by: "session:3f9a1c2e@127.0.0.1" } },
  { name: "approved, no scope (a plain approve is once)", lead: "decided",
    words: "allowed once", stop: false,
    fields: { decision: "approved", decided_via: "single", scope: null,
              decided_by: "session:3f9a1c2e@127.0.0.1" } },
  { name: "denied", lead: "decided", words: "denied", stop: true,
    fields: { decision: "denied", decided_via: "single", scope: null,
              decided_by: "session:3f9a1c2e@127.0.0.1" } },
  { name: "expired by the clock", lead: "closed", words: "expired", stop: true,
    fields: { decision: "expired", decided_via: "expired", scope: null,
              decided_by: "system" } },
  { name: "withdrawn by the run moving on", lead: "closed", words: "withdrawn", stop: false,
    fields: { decision: "expired", decided_via: "withdrawn", scope: null,
              decided_by: "system" } },
  { name: "stopped with the run", lead: "closed", words: "stopped", stop: true,
    fields: { decision: "denied", decided_via: "stopped", scope: null,
              decided_by: "session:3f9a1c2e@127.0.0.1" } },
];

const ASKED: TraceStep = { seq: 0, kind: "prompt", ts: 1_000, text: "any release notes?" };

function pause(row: Row): TraceStep {
  return {
    seq: 1, kind: "tool_call", ts: 1_100, span_id: "call-1", parent_id: null,
    tool: "web_search", input: null, says: "", outcome: "held", allowed: 0, status: "needs_approval",
    latency_ms: 0, step: 1, input_summary: 'query: "release notes"',
    approval_id: 7, decided_at: 1_760_000_001_200, ...row.fields,
  };
}

function timelineLine(row: Row): Element {
  render(<TimelineBody steps={[ASKED, pause(row)]} traceId="t1" live />);
  return screen.getByTestId("tool-decided");
}

function pill(row: Row): Element {
  const turn: Turn = {
    key: 1, startedMs: 1_000, session: "s1", prompt: "any release notes?", output: "",
    trace: [], state: "done", approvals: [], spent: 0, traceId: "t1",
    steps: [ASKED, pause(row)],
  };
  render(<TurnInspector turn={turn} question="any release notes?" onClose={() => {}} />);
  fireEvent.click(screen.getByRole("tab", { name: "Tools" }));
  return screen.getByTestId("tool-pill");
}

describe("a closed pause reads the same on the Timeline and in the inspector's pill", () => {
  for (const row of TABLE) {
    it(`${row.name}: the Timeline says "${row.lead} · ${row.words}"`, () => {
      const line = timelineLine(row);
      expect(line.textContent).toMatch(new RegExp(`^${row.lead} · ${row.words} · `));
      const words = [...line.querySelectorAll("span")].find((el) => el.textContent === row.words);
      expect(words?.className).toBe(row.stop ? "text-stop" : "text-fg-dim");
      if (row.fields.decision !== "approved") expect(line.textContent).not.toContain("allowed");
    });

    it(`${row.name}: the pill says "held · ${row.words}"`, () => {
      const found = pill(row);
      expect(found.textContent).toBe(`held · ${row.words}`);
      expect(found.className).toContain(row.stop ? "text-stop" : "text-fg-dim");
      // No hue on a call that went ahead or a card the run simply moved past — the
      // signal amber belongs to a card still waiting, and red to one that did not go ahead.
      expect(found.className).not.toContain("text-signal");
      if (!row.stop) expect(found.className).not.toContain("text-stop");
      if (row.fields.decision !== "approved") expect(found.textContent).not.toContain("allowed");
    });
  }

  it("the control: an undecided pause is still the one amber thing, and says it waits", () => {
    const turn: Turn = {
      key: 1, startedMs: 1_000, session: "s1", prompt: "any release notes?", output: "",
      trace: [], state: "paused", approvals: [], spent: 0, traceId: "t1",
      steps: [ASKED, { ...pause(TABLE[0]!), decision: undefined, decided_via: undefined,
                       scope: undefined, decided_at: undefined, decided_by: undefined,
                       approval_id: undefined }],
    };
    render(<TurnInspector turn={turn} question="any release notes?" onClose={() => {}} />);
    fireEvent.click(screen.getByRole("tab", { name: "Tools" }));
    const found = screen.getByTestId("tool-pill");
    expect(found.textContent).toBe("held · waiting approval");
    expect(found.className).toContain("text-signal");
  });
});

/* A ROW NOTHING SIGNED (`decision_verified: false`, `decision_mac.vouches`): the room can write
 * the `approvals` table, so a forged `approved` by a browser session would otherwise read
 * "decided · allowed once · you". Both surfaces say "unverified" in the stop colour, and the
 * Timeline names nobody and no time — both are the room's to write. */
describe("an unverified decision is drawn as unverified, never as a tap", () => {
  const forged: Row = { ...TABLE[0]!, name: "forged approve" };
  const unverified = (step: TraceStep): TraceStep => ({ ...step, decision_verified: false } as TraceStep);

  it("the Timeline says \"closed · unverified\" and names nobody", () => {
    render(<TimelineBody steps={[ASKED, unverified(pause(forged))]} traceId="t1" live />);
    const line = screen.getByTestId("tool-decided");
    expect(line.textContent).toBe("closed · unverified");
    expect(line.textContent).not.toContain("allowed");
    expect(line.textContent).not.toContain("you");
    const words = [...line.querySelectorAll("span")].find((el) => el.textContent === "unverified");
    expect(words?.className).toBe("text-stop");
  });

  it("the pill says \"held · unverified\" in the stop colour", () => {
    const turn: Turn = {
      key: 1, startedMs: 1_000, session: "s1", prompt: "any release notes?", output: "",
      trace: [], state: "done", approvals: [], spent: 0, traceId: "t1",
      steps: [ASKED, unverified(pause(forged))],
    };
    render(<TurnInspector turn={turn} question="any release notes?" onClose={() => {}} />);
    fireEvent.click(screen.getByRole("tab", { name: "Tools" }));
    const found = screen.getByTestId("tool-pill");
    expect(found.textContent).toBe("held · unverified");
    expect(found.className).toContain("text-stop");
  });

  it("the control: the same row verified reads as the tap it is", () => {
    render(<TimelineBody steps={[ASKED, { ...pause(forged), decision_verified: true } as TraceStep]}
      traceId="t1" live />);
    expect(screen.getByTestId("tool-decided").textContent).toMatch(/^decided · allowed once · .* · you$/);
  });
});

/* A STOPPED CARD NAMES NO DECIDER, ON EITHER SURFACE. `traceRows.ts:39` suppresses the
 * decider on every closed card (`decided.unverified || decided.closed`), but
 * `TimelineBody.tsx:252` suppressed only `unverified` — so a stopped card read "stopped" in
 * the inline trace while the Timeline's decided line read "closed · stopped · <clock> · you",
 * breaking the one-wording promise in `surfaces/chat/words.ts`. The Timeline now suppresses on
 * `closed` too, and this table pins both surfaces to the same "nobody named" reading. */
describe("a stopped card names no decider on the Timeline or in the inline trace", () => {
  const STOPPED = TABLE[6]!;

  it("the Timeline's decided line reads \"closed · stopped\" and names nobody", () => {
    render(<TimelineBody steps={[ASKED, pause(STOPPED)]} traceId="t1" live />);
    const line = screen.getByTestId("tool-decided");
    expect(line.textContent).toMatch(/^closed · stopped · /);
    expect(line.textContent).not.toContain("you");
  });

  it("the inline trace's row reads \"stopped\" and names nobody", () => {
    const { rows } = traceRows([pause(STOPPED)], "everything");
    const row = rows.find((r) => r.kind === "tool");
    expect(row?.verdict).toBe("stopped");
    expect(row?.verdict).not.toContain("you");
  });
});

describe("small sentences held to what the product does", () => {
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  describe("why a listing failed, in one plain sentence", () => {
    it("says a key is missing, never the endpoint's JSON or the guard's own words", () => {
      const raw = `the provider answered 403: {"detail":"'custom' needs a key and none is enrolled. Nothing is being guessed at: this gate reads whether a credential is PRESENT, never what it is."}`;
      const said = listingWords(raw);
      expect(said).toBe("It needs an API key before it can list its models. Press Edit and paste the key.");
      expect(said).not.toMatch(/[{}]|PRESENT|gate/);
    });

    it("says the status of any other answer that carries a body, quotes the endpoint's own first line as its words, and keeps a sentence the product wrote", () => {
      expect(listingWords(`the provider answered 401: {"error":"bad key"}`)).toBe("It refused the request (401). It said: \u201cbad key\u201d. Check the key under Edit.");
      expect(listingWords(`the provider answered 418: {"x":1}`)).toBe("It answered with an error (418) when asked which models it has.");
      expect(listingWords(`the provider answered 500: {"error":{"message":"the model is loading"}}`)).toBe("It answered with an error (500) when asked which models it has. It said: \u201cthe model is loading\u201d.");
      const ours = "custom answered 502 when asked what it serves: the endpoint is failing, not your request.";
      expect(listingWords(ours)).toBe(ours);
      expect(listingWords("custom could not be reached. If it runs on this machine, check that it is running.")).toBe("custom could not be reached. If it runs on this machine, check that it is running.");
    });
  });

  describe("the endpoint's own message beside the status", () => {
    const SHIM = "Host host.docker.internal is not allowed. Without an API key this server only answers to localhost";

    it("says an endpoint that refused this machine's host did, with its words, and does not blame the key", () => {
      const said = listingWords(`the provider answered 403: {"detail":"${SHIM}"}`);
      expect(said).toBe(`The endpoint refused this machine (403). It said: \u201c${SHIM}\u201d. If it only answers to localhost, give it an API key and paste it under Edit.`);
      expect(said).not.toMatch(/Key refused|Check the key/);
      expect(hostRefused(`the provider answered 403: ${SHIM}`)).toBe(true);
      expect(hostRefused(`the provider answered 401: ${SHIM}`)).toBe(false);
      expect(hostRefused(`the provider answered 403: {"error":"bad or missing bearer token"}`)).toBe(false);
      expect(hostRefused(null)).toBe(false);
    });

    it("takes the sentence from a JSON body, a plain body or a body cut before it closed, only its first line, and cuts a long one at a word", () => {
      expect(endpointSaid(`the provider answered 403: ${SHIM}\nsecond line`)).toBe(SHIM);
      expect(endpointSaid(`the provider answered 403: [{"error":{"message":"Permission denied on resource"}}]`)).toBe("Permission denied on resource");
      expect(endpointSaid(`the provider answered 403: {"message":"Blocked request.\\nsecond","trace":"` + "x".repeat(900))).toBe("Blocked request.");
      expect(endpointSaid(`the provider answered 403: {"x":{"y":1}}`)).toBe("");
      expect(endpointSaid("custom could not be reached.")).toBe("");
      const long = endpointSaid(`the provider answered 403: {"detail":"${"word ".repeat(80)}"}`);
      expect(long.length).toBeLessThanOrEqual(161);
      expect(long.endsWith("word\u2026")).toBe(true);
    });

    it("still gives its first line when the error was cut at the cap inside the detail, before the string closed", () => {
      const cut = `the provider answered 403: {"detail":"${SHIM}.\\n${"more words ".repeat(80)}`.slice(0, 600);
      expect(cut).toHaveLength(600);
      expect(cut).not.toMatch(/"\}?$/);
      expect(endpointSaid(cut)).toBe(`${SHIM}.`);
      expect(listingWords(cut)).toBe(`The endpoint refused this machine (403). It said: \u201c${SHIM}.\u201d If it only answers to localhost, give it an API key and paste it under Edit.`);
      expect(endpointSaid(`the provider answered 403: {"detail":"cut mid-escape\\`)).toBe("cut mid-escape");
      expect(endpointSaid(`the provider answered 403: {"detail":"cut mid-unicode \\u00`)).toBe("cut mid-unicode u00");
    });

    it("says one full stop after what the endpoint said, never two: the stop goes inside the quote when its words already end in one", () => {
      expect(listingWords(`the provider answered 401: {"error":"Invalid API key."}`)).toBe("It refused the request (401). It said: \u201cInvalid API key.\u201d Check the key under Edit.");
      expect(listingWords(`the provider answered 401: {"error":"Invalid API key"}`)).toBe("It refused the request (401). It said: \u201cInvalid API key\u201d. Check the key under Edit.");
      expect(listingWords(`the provider answered 500: {"error":{"message":"Is it loading?"}}`)).toBe("It answered with an error (500) when asked which models it has. It said: \u201cIs it loading?\u201d");
      expect(listingWords(`the provider answered 401: {"error":"Invalid API key."}`)).not.toMatch(/\.\u201d\./);
    });

    it("does not throw on a body that is not valid JSON: a bad escape or a raw newline inside the message", () => {
      expect(() => endpointSaid(`the provider answered 500: {"detail":"bad \\q escape \\u00e9 and a raw\nnewline"}`)).not.toThrow();
      expect(endpointSaid(`the provider answered 500: {"detail":"bad \\q escape \\u00e9 and a raw\nnewline"}`)).toBe("bad q escape \u00e9 and a raw");
      expect(endpointSaid(`the provider answered 500: {"message":"tab\there,\nsecond", oops}`)).toBe("tab here,");
      expect(endpointSaid(`the provider answered 500: {"detail":`)).toBe("");
      expect(() => listingWords(`the provider answered 403: {"detail":"\\x \\u12 {{ \n"`)).not.toThrow();
    });
  });

  describe("an address the owner did not allow", () => {
    it("says it was not allowed, not that it has none, once its card was denied", () => {
      const raw = `the provider answered 403: {"detail":"'custom' has no endpoint. The catalog row leaves \`base_url\` null on purpose — set one"}`;
      expect(listingWords(raw, false, true)).toBe("Its address was not allowed. Press Edit to ask for it again.");
      expect(listingWords(raw, false, false)).toBe("It has no address yet. Press Edit and type its address.");
      expect(listingWords(raw, true, true)).toBe("Waiting for your OK on its address card below. It lists its models once you allow it.");
    });
  });

  describe("a custom endpoint waiting on its address card", () => {
    it("says it waits for the card, never the guard's refusal, and an endpoint with no address says to type one", () => {
      const raw = `the provider answered 403: {"detail":"'custom' has no endpoint. The catalog row leaves \`base_url\` null on purpose — set one"}`;
      expect(listingWords(raw, true)).toBe("Waiting for your OK on its address card below. It lists its models once you allow it.");
      expect(listingWords(raw)).toBe("It has no address yet. Press Edit and type its address.");
      expect(listingWords(raw)).not.toMatch(/[{}]|base_url|catalog/);
    });
  });

  describe("New task says what Save does", () => {
    it("says a task is saved switched off and a reminder on, not that it is reviewed before it is saved", () => {
      expect(NEW.sub).toBe("Say what and when. Check what it understood, then save. A task is saved switched off, and runs only once you turn it on; a reminder starts on.");
      expect(NEW.sub).not.toContain("before it's saved");
    });
  });

  describe("the first turn of a chat, waiting on a model with no word", () => {
    const aTurn = (fields: Partial<Turn> = {}): Turn => ({
      key: 1, startedMs: Date.now(), session: "s", prompt: "hello", output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [],
      model: "ollama-local/qwen2.5:7b-instruct", caps: { toolCalls: 80 } as never, local: true, ...fields,
    });
    const line = () => screen.getByTestId("working-line").textContent || "";
    const wait = (seconds: number) => act(() => { vi.advanceTimersByTime(seconds * 1000); });

    it("says a model on this computer can be slow to start, after a few quiet seconds, on the first turn only", () => {
      vi.useFakeTimers();
      render(<WorkingLine turn={aTurn()} first />);
      wait(4);
      expect(line()).not.toContain(SLOW_FIRST);
      wait(10);
      expect(line()).toContain(SLOW_FIRST);
      cleanup();
      render(<WorkingLine turn={aTurn()} />);
      wait(30);
      expect(line(), "a later turn says nothing of it").not.toContain(SLOW_FIRST);
    });

    it("says nothing of it once words come, or for a model known to be in the cloud", () => {
      vi.useFakeTimers();
      render(<WorkingLine turn={aTurn({ output: "Hi" })} first />);
      wait(30);
      expect(line()).not.toContain(SLOW_FIRST);
      cleanup();
      render(<WorkingLine turn={aTurn({ local: undefined, steps: [{ kind: "model_call", provider: "anthropic", local: false, status: "ok" }] as never })} first />);
      wait(30);
      expect(line()).not.toContain(SLOW_FIRST);
    });
  });
});
