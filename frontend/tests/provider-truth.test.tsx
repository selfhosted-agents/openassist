/* WHAT THE PICKER AND THE MODELS PAGE SAY OF A PROVIDER MUST BE WHAT ITS CALLS DID (claude/haiku read CONNECTED and "answers now" while it returned a 502 to every turn, and the
 * composer's label flipped between the model chosen and the one that answered).
 *
 *  - A provider whose own models all failed their last try is set up, and it is not Connected: the pill says Not answering with the status.
 *  - A chain member whose last call failed is asked again but is not the one that answers: its row says so, the pill names the member that answers, and the chain's own sentence says why.
 *  - A turn that was answered after the chain went past a model says which model did not answer.
 */
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ChainRow } from "../src/kernel/ui/ChainRow";
import { AUTO_MODEL, answeredBy, autoWords, healthWords, type ChainHealth } from "../src/kernel/lib/modelchoice";
import { ModelPick } from "../src/surfaces/chat/ModelPick";
import { Receipt } from "../src/surfaces/chat/Receipt";
import { receiptOf } from "../src/surfaces/chat/receiptFacts";
import { standing, troubleWords, type Provider } from "../src/surfaces/models/parts";
import type { Setting } from "../src/surfaces/settings/parts";

beforeEach(() => { mocks.api.mockReset(); mocks.api.mockResolvedValue({ providers: [] }); });

const READY = { slug: "custom", group: "custom", state: "ready", has_key: true } as Provider;
const NOTE = "claude/haiku is asked first; its last try failed (502), so qwen2.5:7b-instruct answers if it fails again.";
/** The chain as the server reads it once claude/haiku's wait is over: asked first again, and failed last time. */
const FELL_BACK: ChainHealth = { answers_now: "ollama-local/qwen2.5:7b-instruct", note: NOTE, chain: [
  { model: "custom/claude/haiku", available: true, answers_now: false, last_failed: "failing (502)", last_ok_ms: 1_000 },
  { model: "ollama-local/qwen2.5:7b-instruct", available: true, answers_now: true, last_ok_ms: 2_000 }] };

describe("a provider that answers every try with an error", () => {
  it("is not Connected: it says Not answering, with the status, in the colour of something that needs you", () => {
    expect(standing({ ...READY, trouble: { reason: "failing (502)", said: "bad gateway" } }, null)).toEqual({ word: "Not answering · 502", tone: "signal" });
    expect(standing(READY, null)).toEqual({ word: "Connected", tone: "here" });
    expect(standing({ ...READY, trouble: null }, null)).toEqual({ word: "Connected", tone: "here" });
  });

  it("is not Connected while its own listing has not answered or when it did not: the page's question to the provider outranks the key", () => {
    expect(standing(READY, null, "silent")).toEqual({ word: "Not answering", tone: "signal" });
    expect(standing(READY, null, "checking")).toEqual({ word: "Checking\u2026", tone: "neutral" });
    expect(standing({ ...READY, trouble: { reason: "failing (502)" } }, null, "silent")?.word).toBe("Not answering \u00b7 502");
    expect(standing({ ...READY, last_auth: "refused" }, null, "silent")?.word).toBe("Key refused \u2014 replace the key");
  });

  it("says an endpoint that refused this machine's host did, in a listing or in a chat's own call, and never as a refused key", () => {
    expect(standing({ ...READY, last_auth: "refused" }, null, "refused-host")).toEqual({ word: "Endpoint refused this machine", tone: "signal" });
    expect(standing({ ...READY, trouble: { reason: "host refused" } }, null)).toEqual({ word: "Endpoint refused this machine", tone: "signal" });
    expect(troubleWords("host refused")).toBe("Endpoint refused this machine");
  });

  it("keeps the refused key as the first thing it says", () => {
    expect(standing({ ...READY, last_auth: "refused", trouble: { reason: "failing (502)" } }, null)?.word).toBe("Key refused — replace the key");
  });

  it.each([["failing (503)", "Not answering · 503"], ["dead (503)", "Not answering · 503"], ["unreachable", "Not reachable"], ["timed out", "Timed out"], ["slow", "Too slow"]])(
    "says %s as %s", (reason, words) => expect(troubleWords(reason)).toBe(words));
});

describe("a chain member whose last try failed", () => {
  it("does not read as answering now: its row says it did not answer last time", () => {
    expect(healthWords({ available: true, answers_now: false, last_failed: "failing (502)" })).toBe("did not answer last time · 502");
    expect(healthWords({ available: true, answers_now: true, last_failed: null })).toBe("answers now");
    expect(healthWords({ available: true, answers_now: false, last_failed: "timed out" })).toBe("did not answer last time: timed out");
  });

  it("is still named by Auto once its wait is over, because a turn asks it first", () => {
    expect(answeredBy(AUTO_MODEL, FELL_BACK)).toBe("custom/claude/haiku");
    const onlyFailed: ChainHealth = { answers_now: null, chain: [
      { model: "custom/claude/haiku", available: true, answers_now: false, last_failed: "failing (502)", last_ok_ms: 1_000 }] };
    expect(answeredBy(AUTO_MODEL, onlyFailed)).toBe("custom/claude/haiku");
  });

  it("is passed over by Auto while it cools, and a member that has never answered is not named", () => {
    const cooling: ChainHealth = { answers_now: "ollama-local/qwen2.5:7b-instruct", chain: [
      { model: "custom/claude/haiku", available: false, answers_now: false, unavailable_until_ms: 9_000, reason: "rate-limited", last_ok_ms: 1_000 },
      { model: "ollama-local/qwen2.5:7b-instruct", available: true, answers_now: true, last_ok_ms: 2_000 }] };
    expect(answeredBy(AUTO_MODEL, cooling)).toBe("ollama-local/qwen2.5:7b-instruct");
    const unheard: ChainHealth = { answers_now: "custom/claude/haiku", chain: [
      { model: "custom/claude/haiku", available: true, answers_now: true, last_ok_ms: null },
      { model: "ollama-local/qwen2.5:7b-instruct", available: true, answers_now: false, last_ok_ms: 2_000 }] };
    expect(answeredBy(AUTO_MODEL, unheard)).toBeNull();
  });

  it("is drawn on the Models page as not answering, never as answers now", async () => {
    const row = { key: "models.chain", label: "Chat", help: "", kind: "list", unit: "", choices: ["custom/claude/haiku", "ollama-local/qwen2.5:7b-instruct"],
                  minimum: null, maximum: 8, value: ["custom/claude/haiku", "ollama-local/qwen2.5:7b-instruct"], source: "set" } as Setting;
    mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/models/chain" ? FELL_BACK : { providers: [] }));
    render(<MemoryRouter><ChainRow row={row} save={vi.fn()} name="chat chain" /></MemoryRouter>);
    expect(await screen.findByText("did not answer last time · 502")).toBeTruthy();
    expect(screen.getAllByText("answers now")).toHaveLength(1);
    expect(await screen.findByText(NOTE)).toBeTruthy();
  });
});

describe("the composer's pick", () => {
  const draw = (chain: ChainHealth) => render(
    <MemoryRouter><ModelPick model={AUTO_MODEL} onModel={() => {}} chain={chain} models={[]} /></MemoryRouter>);

  it("names the model Auto asks first, not the one it falls back to, and says in its title who answers if that one fails again", () => {
    draw(FELL_BACK);
    const pill = screen.getByRole("combobox", { name: "model" });
    expect(pill.textContent).toBe("Auto · claude/haiku");
    expect(pill.getAttribute("title")).toContain(NOTE);
  });

  it("says the last try failed when no member answered, not that nobody can, even of a member that answered before", () => {
    draw({ answers_now: null, chain: [{ model: "custom/claude/haiku", available: true, answers_now: false, last_failed: "failing (502)", last_ok_ms: 1_000 }] });
    expect(screen.getByRole("combobox", { name: "model" }).textContent).toBe("Auto · last try failed");
  });

  it("says the last try failed of a member that has never answered too", () => {
    draw({ answers_now: null, chain: [{ model: "custom/claude/haiku", available: true, answers_now: false, last_failed: "failing (502)", last_ok_ms: null }] });
    expect(screen.getByRole("combobox", { name: "model" }).textContent).toBe("Auto · last try failed");
  });

  it("carries the chain's sentence under Auto in the menu", () => {
    expect(autoWords(FELL_BACK)).toContain(NOTE);
    expect(autoWords({ answers_now: "custom/m", note: "", chain: [{ model: "custom/m", available: true, answers_now: true, last_ok_ms: 1 }] })).toContain("Answering now: m.");
  });
});

describe("the receipt of a turn the chain went past a model for", () => {
  const model = (over: Record<string, unknown>) => ({ kind: "model_call", provider: "ollama-local", model: "qwen2.5:7b-instruct", local: true, cost: 0, status: "ok", ...over });
  const skip = (name: string, status: string) => ({ kind: "model_skip", provider: "custom", model: name, status });

  it("says which model did not answer, and nothing when none was passed over or when no model answered", () => {
    const rows = [skip("claude/haiku", "skipped"), model({})];
    expect(receiptOf(rows, "qwen2.5:7b-instruct", null, false).passedOver).toEqual(["claude/haiku"]);
    render(<MemoryRouter><Receipt facts={receiptOf(rows, "qwen2.5:7b-instruct", null, false)} partial={false} /></MemoryRouter>);
    expect(screen.getByTestId("receipt-passed-over").textContent).toBe("claude/haiku did not answer");
    cleanup();
    expect(receiptOf([model({})], "qwen2.5:7b-instruct", null, false).passedOver).toEqual([]);
    expect(receiptOf([skip("claude/haiku", "failed")], null, null, false).passedOver).toEqual([]);
    render(<MemoryRouter><Receipt facts={receiptOf([model({})], "qwen2.5:7b-instruct", null, false)} partial={false} /></MemoryRouter>);
    expect(screen.queryByTestId("receipt-passed-over")).toBeNull();
  });
});
