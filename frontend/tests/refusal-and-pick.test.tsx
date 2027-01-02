/* A TURN REFUSED FOR ITS TOOLS, THE PICKER'S TRUTH ABOUT WHO ANSWERS, AND A TURN'S TASKS IN ITS RECEIPT.
 *
 * The refusal is a failed turn, drawn in `--stop`: the sentence names the plugin whose tools filled the window, the line under it gives the numbers, and the
 * owner's ways out are buttons that go somewhere (that plugin's page, the model picker) with Retry after. The rows are the SERVER's, as the done frame and the
 * stored thread send them (`tests/api/test_refused_tools.py` pins that shape on the Python side). The picker believes the router's own word on what it can
 * serve, says which models did not answer, and puts the ones that have answered first. A turn's receipt counts where its background tasks went.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import type { Refusal } from "../src/contract/wire";
import { clock } from "../src/kernel/ui/clock";
import { applyFrame, type FrameSink } from "../src/kernel/lib/chatframes";
import { FailedTurn } from "../src/surfaces/chat/FailedTurn";
import { failedStatus } from "../src/surfaces/chat/failed";
import { PickAnotherModel } from "../src/surfaces/chat/pickAnother";
import { SayWithUndoContext } from "../src/surfaces/chat/sayWithUndo";
import { ModelPick, healthWords, type Listed } from "../src/surfaces/chat/ModelPick";
import { receiptOf } from "../src/surfaces/chat/receiptFacts";
import fixture from "./fixtures/wire/refusal.json";
import reach from "./fixtures/wire/child-reach.json";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

/* WHAT THE DOOR REALLY SENDS for a refused turn, both ways it arrives: the live `done` frame and the stored row (`tests/api/test_refused_tools.py` holds the file to a
 * fresh run). Three paragraphs: the sentence, the numbers, and the account behind Why. */
const TEXT = fixture.done.output;
const REFUSAL = fixture.done.refusal as Refusal;

function card(props: Partial<React.ComponentProps<typeof FailedTurn>> = {}, pick: (() => void) | null = null) {
  return render(
    <MemoryRouter>
      <PickAnotherModel.Provider value={pick}>
        <FailedTurn text={TEXT} reason="tools_fill_window" refusal={REFUSAL} onRetry={() => {}} {...props} />
      </PickAnotherModel.Provider>
    </MemoryRouter>);
}

describe("a refusal for the tools is a failed turn that says what to do", () => {
  it("is a failed turn whenever the server stored it refused, so a reload draws what the live turn drew", () => {
    expect(failedStatus("refused")).toBe(true);
    expect(["ok", "needs_approval", "needs_spec", null, undefined].map(failedStatus)).toEqual([false, false, false, false, false]);
  });

  it("names the connector in the sentence, gives the numbers under it, and keeps the account behind Why", () => {
    card();
    expect(screen.getByRole("alert").textContent).toBe("GitHub's tools fill this model's window, so nothing was sent.");
    expect(screen.getByTestId("failed-numbers").textContent).toContain("holds 8,192 tokens. Tools offered take about 10,000, and GitHub is the biggest.");
    expect(screen.queryByText(/no message could fit/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Why" }));
    expect(screen.getByText(/no message could fit/)).toBeTruthy();
    expect(screen.getByTestId("failed-reason").textContent).toBe("tools fill window");
  });

  it("is drawn in --stop, because it is a refusal", () => {
    card();
    expect(screen.getByRole("alert").className).toContain("text-stop");
    expect(screen.getByTestId("failed-turn").className).toContain("border-stop");
  });

  it("opens that connector's page, asks for the picker, and retries, each a button that does its thing", () => {
    const pick = vi.fn();
    const retry = vi.fn();
    card({ onRetry: retry }, pick);

    const link = screen.getByRole("link", { name: /Open GitHub.s tools/ });
    expect(link.getAttribute("href")).toBe("/plugins/github");
    fireEvent.click(screen.getByRole("button", { name: "Pick another model" }));
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(pick).toHaveBeenCalledTimes(1);
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("draws no Pick another model where there is no picker to open, and no link where no connector is named", () => {
    card({ refusal: { ...REFUSAL, plugin: null } }, null);
    expect(screen.queryByRole("button", { name: "Pick another model" })).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("builds the link from the slug the server validated, spelt for a path", () => {
    card({ refusal: { ...REFUSAL, plugin: "google-workspace" } });
    expect(screen.getByRole("link", { name: /Open Google Workspace.s tools/ }).getAttribute("href")).toBe("/plugins/google-workspace");
  });

  it("is untouched for any other failed turn: neutral, Retry and Why beside the sentence", () => {
    render(<MemoryRouter><FailedTurn text={"This model is busy.\n\nThe account."} reason="model_unavailable" onRetry={() => {}} /></MemoryRouter>);
    expect(screen.getByRole("alert").className).not.toContain("text-stop");
    expect(screen.queryByTestId("failed-numbers")).toBeNull();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Why" })).toBeTruthy();
  });

  it("is carried by the done frame onto the turn, whole", () => {
    const turn: Record<string, unknown> = {};
    const sink: FrameSink = { patch: (fields) => { Object.assign(turn, fields); }, trace: () => {}, addThinking: () => {}, addCost: () => {},
      rememberTrace: () => {}, addStream: () => {}, addUse: () => {}, addStep: () => {} };
    applyFrame("done", { trace_id: "t1", ...fixture.done }, sink);
    expect(turn).toMatchObject({ state: "failed", reason: "tools_fill_window", refusal: REFUSAL, output: TEXT });
  });
});

/* ---------------------------------------------------------------------------------- the two ways out that need no thinking */

const TOOLS = [
  { name: "get_me", direction: "read", posture: "allow" },
  { name: "create_issue", direction: "write", posture: "ask" },
  { name: "merge_pull_request", direction: "write", posture: "ask" },
  { name: "add_comment", direction: "send", posture: "ask" },
];

/** The plugin page as the server sends it (only the fields the way out reads), and the group route answering with what it moved. */
function plugin(tools = TOOLS) {
  mocks.api.mockReset();
  mocks.api.mockImplementation(async (path: string, init?: { method?: string; body?: { direction?: string; posture?: string } }) => {
    if (init?.method === "PUT" && path.endsWith("/tools")) {
      const moved = tools.filter((t) => t.direction === init.body?.direction && t.posture !== "off");
      return { direction: init.body?.direction, tools: Object.fromEntries(moved.map((t) => [t.name, "off"])) };
    }
    if (init?.method === "PUT") return { posture: init.body?.posture };
    return { name: "github", tools };
  });
}
const puts = () => mocks.api.mock.calls.filter(([, init]) => init?.method === "PUT").map(([path, init]) => [path, init.body]);

describe("a refusal for the tools offers two ways out that stay on this machine", () => {
  it("sends the question again without that connector's tools, from a brand-blue primary button, and changes no setting", async () => {
    plugin();
    const without = vi.fn();
    card({ onSendWithout: without });

    const button = screen.getByRole("button", { name: /Send without GitHub.s tools/ });
    expect(button.className).toContain("bg-brand");
    fireEvent.click(button);

    expect(without).toHaveBeenCalledWith("github");
    expect(puts()).toEqual([]);
  });

  it("draws neither where no connector is named", () => {
    plugin();
    card({ refusal: { ...REFUSAL, plugin: null }, onSendWithout: vi.fn() });
    expect(screen.queryByRole("button", { name: /Send without/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Turn off/ })).toBeNull();
  });

  it("turns the write and send tools Off in one tap, asks again, and says so with a way back", async () => {
    plugin();
    const retry = vi.fn();
    const said = vi.fn();
    render(
      <MemoryRouter>
        <SayWithUndoContext.Provider value={said}>
          <FailedTurn text={TEXT} reason="tools_fill_window" refusal={REFUSAL} onRetry={retry} />
        </SayWithUndoContext.Provider>
      </MemoryRouter>);

    fireEvent.click(await screen.findByRole("button", { name: /Turn off GitHub.s write and send tools/ }));
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));

    expect(puts()).toEqual([
      ["/plugins/github/tools", { direction: "write", posture: "off" }],
      ["/plugins/github/tools", { direction: "send", posture: "off" }]]);
    expect(said).toHaveBeenCalledTimes(1);
    expect(said.mock.calls[0]![0]).toMatch(/GitHub.s write and send tools are off/);

    said.mock.calls[0]![1]();
    await waitFor(() => expect(puts().length).toBe(5));
    expect(puts().slice(2)).toEqual([
      ["/plugins/github/tools/create_issue", { posture: "ask" }],
      ["/plugins/github/tools/merge_pull_request", { posture: "ask" }],
      ["/plugins/github/tools/add_comment", { posture: "ask" }]]);
  });

  it("offers its Turn-off again on the card that replaced this one, once an Undo has put the tools back", async () => {
    const stood = TOOLS.map((t) => ({ ...t }));
    mocks.api.mockReset();
    mocks.api.mockImplementation(async (path: string, init?: { method?: string; body?: { direction?: string; posture?: string } }) => {
      const one = /\/tools\/([^/]+)$/.exec(path)?.[1];
      if (init?.method === "PUT" && one) stood.filter((t) => t.name === one).forEach((t) => { t.posture = init.body!.posture!; });
      else if (init?.method === "PUT") stood.filter((t) => t.direction === init.body?.direction).forEach((t) => { t.posture = "off"; });
      return init?.method === "PUT" ? { tools: Object.fromEntries(stood.filter((t) => t.posture === "off").map((t) => [t.name, "off"])) } : { name: "github", tools: stood.map((t) => ({ ...t })) };
    });
    const said = vi.fn();
    const refused = () => (
      <MemoryRouter>
        <SayWithUndoContext.Provider value={said}>
          <FailedTurn text={TEXT} reason="tools_fill_window" refusal={REFUSAL} onRetry={() => {}} />
        </SayWithUndoContext.Provider>
      </MemoryRouter>);
    const first = render(refused());
    fireEvent.click(await screen.findByRole("button", { name: /Turn off GitHub.s write and send tools/ }));
    await waitFor(() => expect(said).toHaveBeenCalledTimes(1));
    first.unmount();
    render(refused());                              // the re-ask was refused again: a new card, drawn while the tools are Off
    await waitFor(() => expect(mocks.api.mock.calls.filter(([, init]) => !init).length).toBeGreaterThan(2));
    expect(screen.queryByRole("button", { name: /Turn off/ })).toBeNull();
    said.mock.calls[0]![1]();
    expect(await screen.findByRole("button", { name: /Turn off GitHub.s write and send tools/ })).toBeTruthy();
  });

  it("is not offered once the write and send tools are already Off, so the tap always has something to do", async () => {
    plugin(TOOLS.map((t) => (t.direction === "read" ? t : { ...t, posture: "off" })));
    card({ onSendWithout: vi.fn() });
    await screen.findByRole("button", { name: /Send without/ });
    await waitFor(() => expect(mocks.api).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: /Turn off/ })).toBeNull();
  });

  it("says what went wrong and asks nothing again when the switch is refused", async () => {
    plugin();
    mocks.api.mockImplementation(async (_path: string, init?: { method?: string }) => {
      if (init?.method === "PUT") throw new Error("the connector store is locked");
      return { name: "github", tools: TOOLS };
    });
    const retry = vi.fn();
    card({ onRetry: retry });

    fireEvent.click(await screen.findByRole("button", { name: /Turn off GitHub.s write and send tools/ }));

    expect((await screen.findByText(/Not turned off: the connector store is locked/)).getAttribute("role")).toBe("alert");
    expect(retry).not.toHaveBeenCalled();
  });
});

/* ----------------------------------------------------------------------------------------- the picker */

const row = (id: string, over: Partial<Listed> = {}): Listed => ({
  id, provider: id.split("/")[0], label: id.split("/")[1], tags: [], available: true, kind: "provider", ...over });
const CHAIN = { answers_now: null, chain: [] };

async function picker(models: Listed[]) {
  render(<MemoryRouter><ModelPick model="openassist-auto" onModel={() => {}} chain={CHAIN} models={models} /></MemoryRouter>);
  fireEvent.click(screen.getByRole("combobox", { name: "model" }));
  return within(await screen.findByRole("dialog", { name: "Choose a model" }));
}

const NOON = new Date(2026, 10, 7, 12, 0).getTime();

describe("the picker believes the router, then remembers what failed", () => {
  it("leaves out a model the router says it cannot serve, and a search does not find it either: unavailable models are not offered at all", async () => {
    const sheet = await picker([
      row("custom/llama-3.3-70b"), row("custom/m1"), row("custom/m2"), row("custom/m3"), row("custom/m4"), row("custom/m5"), row("custom/m6"), row("custom/m7"), row("custom/m8"),
      row("custom/agnes-1", { available: false, unavailable_why: "the router holds no key for it" })]);
    expect(sheet.queryByRole("option", { name: "custom/agnes-1" })).toBeNull();
    expect(await sheet.findByRole("option", { name: "custom/llama-3.3-70b" })).toBeTruthy();
    fireEvent.change(sheet.getByRole("searchbox", { name: "Search models" }), { target: { value: "agnes" } });
    expect(sheet.queryByRole("option", { name: "custom/agnes-1" })).toBeNull();
    expect(sheet.getByText("No model matches that.")).toBeTruthy();
    expect(sheet.queryByRole("button", { name: /unavailable/i })).toBeNull();
  });

  it("says a model that gave a 503 did not answer and does not offer it; one the router answered 404 for is not on the list at all", async () => {
    const sheet = await picker([
      row("custom/flaky", { health: { available: false, reason: "failing (503)", unavailable_until_ms: NOON + 60_000, last_ok_ms: null } }),
      row("custom/gone", { health: { available: false, reason: "dead (404)", unavailable_until_ms: NOON + 3_600_000, last_ok_ms: null } })]);
    const flaky = sheet.getByRole("option", { name: "custom/flaky" }) as HTMLButtonElement;
    expect(flaky.textContent).toContain("did not answer · 503");
    expect(flaky.disabled, "a model that is only cooling stays on the list, disabled").toBe(true);
    expect(sheet.queryByRole("option", { name: "custom/gone" })).toBeNull();
  });

  it("shows a group's first few and says how many more a search narrows to, however many the provider lists", async () => {
    const usable = Array.from({ length: 12 }, (_, i) => row(`custom/ok-${i}`));
    const sheet = await picker([...usable, row("custom/agnes-1", { available: false, unavailable_why: "the router holds no key for it" })]);
    expect(sheet.getAllByRole("option").filter((o) => o.getAttribute("aria-label")?.startsWith("custom/ok-"))).toHaveLength(6);
    expect(sheet.getByText("6 more: type to search them.")).toBeTruthy();
  });

  it("puts the models that have answered first, the newest answer at the top, and leaves the rest in the server's order", async () => {
    const answered = (at: number) => ({ available: true, reason: null, unavailable_until_ms: null, last_ok_ms: at });
    const sheet = await picker([row("custom/a"), row("custom/b", { health: answered(100) }), row("custom/c"), row("custom/d", { health: answered(200) })]);
    expect(sheet.getAllByRole("option").slice(1).map((o) => o.getAttribute("aria-label"))).toEqual(["custom/d", "custom/b", "custom/a", "custom/c"]);
  });

  it("says a rate limit with when it is back, and a plain 503 as no answer, in one place for both kinds of row", () => {
    const at = new Date(2026, 10, 7, 14, 30).getTime();
    expect(healthWords({ available: false, reason: "rate-limited", unavailable_until_ms: at })).toBe(`rate-limited until ${clock(at)}`);
    expect(healthWords({ available: false, reason: "failing (503)", unavailable_until_ms: at })).toBe("did not answer · 503");
    expect(healthWords({ available: false, reason: "dead (404)", unavailable_until_ms: at })).toBe("did not answer · 404");
    expect(healthWords({ available: true, answers_now: true, reason: null, unavailable_until_ms: null })).toBe("answers now");
  });

  it("opens from outside with no pill, so a card in the thread can ask for it, as the sheet, on a desk or a phone", async () => {
    const closed = vi.fn();
    render(<MemoryRouter><ModelPick sheetOnly open model="openassist-auto" onModel={() => {}} onOpenChange={closed} chain={CHAIN} models={[row("custom/a")]} /></MemoryRouter>);
    expect(screen.queryByRole("combobox", { name: "model" })).toBeNull();
    const sheet = within(await screen.findByRole("dialog", { name: "Model" }));
    fireEvent.click(sheet.getByRole("option", { name: "custom/a" }));
    expect(closed).toHaveBeenCalledWith(false);
  });
});

/* ------------------------------------------------------------------------ a turn's tasks in its receipt */

const spawn = (reach: object[]) => ({ outcome: "ran", kind: "tool_call", tool: "spawn", span_id: "s", status: "ok", allowed: 1, reach });
const parentModel = { kind: "model_call", provider: "ollama-local", local: true, cost: 0 };

describe("a turn's receipt counts where its background tasks went", () => {
  it("reads the spawn step the server really sends, and the stored line the thread really reloads, to the same facts", () => {
    const step = receiptOf([parentModel, reach.spawn_step], "qwen", null, false);
    const line = receiptOf([parentModel, reach.work_line], "qwen", null, false);
    expect(line).toEqual(step);
    expect(step.endpoints).toEqual([{ slug: "ollama-local", left: false }, { slug: "openai", left: true }]);
    expect(step.left).toEqual(["api.github.com", "web"]);
    expect(step.stayed).toEqual(["files"]);
    expect(step).toMatchObject({ calls: 1, unrecorded: 0 });
  });

  it("names a cloud task's endpoint under Left over a parent that stayed home, with its cost", () => {
    const facts = receiptOf([parentModel, spawn([{ kind: "model_call", provider: "openai", model: "gpt-5", cost: 0.012, local: false }])], "qwen", null, false);
    expect(facts.endpoints).toEqual([{ slug: "ollama-local", left: false }, { slug: "openai", left: true }]);
    expect(facts.cost).toBeCloseTo(0.012);
  });

  it("names the hosts and the web a task's calls could reach, by the rules the turn's own follow", () => {
    const facts = receiptOf([parentModel, spawn([
      { kind: "tool_call", tool: "mcp__github__get_file", status: "ok", hosts: ["api.github.com"] },
      { kind: "tool_call", tool: "web_fetch", status: "ok" },
      { kind: "tool_call", tool: "mcp__files__read_file", status: "ok", hosts: [] },
      { kind: "tool_call", tool: "mcp__mail__send_mail", status: "ok" },
      { outcome: "held", kind: "tool_call", tool: "mcp__github__push", status: "needs_approval", allowed: 0, hosts: ["api.github.com", "x.example"] },
      { outcome: "refused", kind: "tool_call", tool: "web_search", status: "denied", allowed: 0 }])], "qwen", null, false);
    expect(facts.left).toEqual(["api.github.com", "web"]);
    expect(facts.stayed).toEqual(["files"]);
    expect(facts.unrecorded).toBe(1);
  });

  it("does not make a task's calls the turn's own: calls, cards and refusals stay the turn's", () => {
    const facts = receiptOf([parentModel, spawn([{ kind: "tool_call", tool: "web_fetch", status: "ok" },
      { outcome: "held", kind: "tool_call", tool: "mcp__a__b", status: "needs_approval", allowed: 0 }])], "qwen", null, true);
    expect(facts).toMatchObject({ calls: 1, asked: 0, waiting: 0, refused: 0 });
  });

  it("is unchanged for a turn that started nothing", () => {
    expect(receiptOf([parentModel, spawn([])], "qwen", null, false).endpoints).toEqual([{ slug: "ollama-local", left: false }]);
    expect(receiptOf([parentModel, { kind: "tool_call", tool: "spawn", status: "ok" }], "qwen", null, false).left).toEqual([]);
  });
});
