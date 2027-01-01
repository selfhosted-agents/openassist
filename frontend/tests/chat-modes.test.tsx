/* Manual, Accept edits, Plan and Auto in the app (`chat.modes`): the Mode control under the composer's text, the chip on the
 * running line, the toast, the plan card with its three verbs, the Ask card's "Allow for this
 * task", and the mode riding with the turn. Each wall has its control: the plan card draws only
 * in Plan, the Ask words only on an Ask card, and only a host that has a mode sends one. */
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { PermissionMode } from "../src/contract/wire";
import { TurnProvider, useTurnStore } from "../src/kernel/lib/TurnStore";
import type { Turn } from "../src/kernel/lib/turntypes";
import { useChatTurn } from "../src/kernel/lib/useChatTurn";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import Chat from "../src/surfaces/chat/Chat";
import { Composer } from "../src/surfaces/chat/Composer";
import { ModeToast } from "../src/surfaces/chat/ModeToast";
import { ChatModeContext, MODE_HINT, MODE_TOAST, modeChip } from "../src/surfaces/chat/modes";
import { planSteps, toolsTag, PlanCard } from "../src/surfaces/chat/PlanCard";
import { WorkingLine } from "../src/surfaces/chat/TurnParts";
import { ModeSeg } from "../src/surfaces/chat/ModeSeg";

const mocks = vi.hoisted(() => ({ stream: vi.fn(), follow: vi.fn(), api: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  stream: mocks.stream,
  follow: mocks.follow,
  api: mocks.api,
}));

afterEach(() => { vi.useRealTimers(); mocks.stream.mockReset(); mocks.api.mockReset(); });

function wrapper({ children }: { children: React.ReactNode }) {
  return <TurnProvider>{children}</TurnProvider>;
}

// ------------------------------------------------------------------ the Mode control

describe("the Mode control in the composer", () => {
  function draw(mode: PermissionMode, onMode = vi.fn()) {
    render(<ModeSeg mode={mode} onMode={onMode} />);
    return onMode;
  }
  const seg = () => screen.getByRole("group", { name: "Mode" });

  it("is one button that names the mode when the message box has no room for four, and the four again when it does", async () => {
    let width = 453;
    let resized = () => {};
    vi.stubGlobal("ResizeObserver", class { constructor(read: () => void) { resized = read; } observe() {} disconnect() {} });
    const wide = vi.spyOn(HTMLFormElement.prototype, "clientWidth", "get").mockImplementation(() => width);
    try {
      const onMode = vi.fn();
      render(<form><ModeSeg mode="accept_edits" onMode={onMode} /></form>);
      expect(screen.queryByRole("group", { name: "Mode" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Mode: Accept edits" }));
      fireEvent.click(await screen.findByRole("button", { name: /^Plan/ }));
      expect(onMode).toHaveBeenCalledWith("plan");
      width = 800;
      act(() => resized());
      expect(seg()).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Mode: Accept edits" })).toBeNull();
    } finally {
      wide.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it("is Manual · Accept edits · Plan · Auto under the name Mode, the chosen one pressed", () => {
    draw("plan");
    const buttons = within(seg()).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual(["Manual", "Accept edits", "Plan", "Auto"]);
    expect(buttons.map((b) => b.getAttribute("aria-pressed"))).toEqual(["false", "false", "true", "false"]);
  });

  it("draws a glyph and the word on each segment at every width: the words are never screen-reader-only", () => {
    draw("manual");
    for (const b of within(seg()).getAllByRole("button")) {
      expect(b.querySelector("svg")).toBeTruthy();
      expect(b.querySelector("[data-mode]")?.className ?? "").not.toContain("sr-only");
    }
    expect(within(seg()).getByRole("button", { name: "Plan" })).toBeTruthy();
  });

  it("marks each segment with its mode, so Auto's brand blue and the touch target are CSS's to draw", () => {
    draw("auto");
    expect(Array.from(seg().querySelectorAll("[data-mode]")).map((el) => el.getAttribute("data-mode")))
      .toEqual(["manual", "accept_edits", "plan", "auto"]);
    expect(seg().closest(".mode-seg")).toBeTruthy();
  });

  it("carries the page's data-spec id on the one region root", () => {
    draw("accept_edits");
    expect(seg().parentElement!.getAttribute("data-spec")).toBe("chat.modes");
    expect(document.querySelectorAll('[data-spec="chat.modes"]')).toHaveLength(1);
  });

  it("says the four hover lines", () => {
    draw("accept_edits");
    expect(within(seg()).getAllByRole("button").map((b) => b.title)).toEqual([
      "asks before every edit and command; read-only commands run", "edits in the sandbox run; anything else asks",
      "a plan card first, then Accept edits inside it", "also runs the sandbox's deletes and fetched code"]);
    expect(MODE_HINT.manual).toBe("asks before every edit and command; read-only commands run");
  });

  it("tells its owner the chosen mode when pressed", () => {
    const onMode = draw("accept_edits");
    fireEvent.click(within(seg()).getByRole("button", { name: "Auto" }));
    expect(onMode).toHaveBeenCalledWith("auto");
  });
});

describe("the toast and the chip", () => {
  it("the toast is a status that says what the switch means, and goes after its time", () => {
    vi.useFakeTimers();
    const gone = vi.fn();
    render(<ModeToast message={MODE_TOAST.plan} onGone={gone} />);
    expect(screen.getByRole("status").textContent).toBe("Plan: a plan card first, then Accept edits inside it.");
    act(() => { vi.advanceTimersByTime(3500); });
    expect(gone).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(200); });
    expect(gone).toHaveBeenCalledTimes(1);
    expect(MODE_TOAST.manual).toBe("Manual: asks before every edit and command; read-only commands run. Anything that leaves still asks.");
    expect(MODE_TOAST.auto).toBe("Auto: the sandbox's deletes and fetched code run too. Anything that leaves still asks.");
  });

  it("the chip reads '<Mode> mode'", () => {
    expect(["manual", "accept_edits", "plan", "auto"].map((m) => modeChip(m as PermissionMode)))
      .toEqual(["Manual mode", "Accept edits mode", "Plan mode", "Auto mode"]);
  });

  it("the running line names a turn's own mode only when it is not the conversation's (the composer says that one)", () => {
    const turn = { key: 1, session: "s", prompt: "p", output: "", trace: [], state: "running",
                   approvals: [], spent: 0, startedMs: Date.now(), thinking: [], steps: [],
                   mode: "plan" } as unknown as Turn;
    const { unmount } = render(<WorkingLine turn={turn} />);      // the conversation is in Accept edits
    expect(screen.getByText("Plan mode")).toBeTruthy();
    unmount();
    render(
      <ChatModeContext.Provider value={{ mode: "plan" }}>
        <WorkingLine turn={turn} />
      </ChatModeContext.Provider>);
    expect(screen.queryByText("Plan mode")).toBeNull();
  });
});

// ----------------------------------------------------------------------- the plan card

const SPEC = { goal: "1) search the web\n2. read the PDF\n- write the answer" };

function drawCard(mode: PermissionMode, handlers: Partial<{
  onSend: () => void; onChangePlan: () => void; onRejectPlan: () => void }> = {}) {
  const onSend = handlers.onSend ?? vi.fn();
  render(
    <MemoryRouter>
      <ChatModeContext.Provider value={{ mode, onChangePlan: handlers.onChangePlan,
                                         onRejectPlan: handlers.onRejectPlan }}>
        <PlanCard spec={SPEC} prompt="the approved words" replaces={7} onSend={onSend} />
      </ChatModeContext.Provider>
    </MemoryRouter>);
  return onSend;
}

describe("the plan card (Plan mode, held, no step has run)", () => {
  it("is the prototype's plan: a titled card waiting for you, numbered steps, Accept plan, Edit, Reject and the hint", () => {
    drawCard("plan");
    const card = screen.getByRole("article", { name: "Plan" });
    expect(within(card).getByText("Plan: 1) search the web")).toBeTruthy();
    expect(within(card).getByText("Waiting for you")).toBeTruthy();
    expect(screen.getAllByTestId("step-text").map((el) => el.textContent))
      .toEqual(["search the web", "read the PDF", "write the answer"]);
    expect(screen.getAllByRole("listitem").map((li) => li.firstElementChild!.textContent)).toEqual(["1", "2", "3"]);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["Accept plan", "Edit", "Reject"]);
    expect(screen.getByText("Writes still ask, one by one.")).toBeTruthy();
    // The old frame's extras are gone: no "why" paragraph, no rule link, no key caps on the buttons.
    expect(screen.queryByText(/Why a plan/)).toBeNull();
    expect(screen.queryByText("MODE:plan")).toBeNull();
  });

  it("Accept plan sends the approved words, replacing the held question, plan approved", () => {
    const onSend = drawCard("plan");
    fireEvent.click(screen.getByRole("button", { name: "Accept plan" }));
    expect(onSend).toHaveBeenCalledWith("the approved words",
      { replaces: 7, planApproved: true });
  });

  it("Edit and Reject send nothing; Reject ends the held run and says nothing ran", async () => {
    const onChangePlan = vi.fn(), onRejectPlan = vi.fn().mockResolvedValue(true);
    const onSend = drawCard("plan", { onChangePlan, onRejectPlan });
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(onChangePlan).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: /Reject/ }));
    expect(onRejectPlan).toHaveBeenCalledTimes(1);
    expect((await screen.findByTestId("plan-rejected")).textContent).toBe("Nothing ran.");
    // The card stays, as the prototype draws it: its steps, a Rejected tag, and no buttons that could still decide it.
    expect(screen.getByRole("article", { name: "Plan" })).toBeTruthy();
    expect(screen.getByText("Rejected")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept plan" })).toBeNull();
    expect(screen.getAllByTestId("step-text").length).toBeGreaterThan(0);
    expect(onSend).not.toHaveBeenCalled();
  });

  it("a cancel that fails keeps the card and never shows the rejected line", async () => {
    const onRejectPlan = vi.fn().mockResolvedValue(false);
    drawCard("plan", { onRejectPlan });
    fireEvent.click(screen.getByRole("button", { name: /Reject/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/not rejected/);
    expect(screen.queryByTestId("plan-rejected")).toBeNull();
    expect(screen.getByTestId("plan-card")).toBeTruthy();
  });

  it("no cancel wired, or one that returns nothing, is a refusal: nothing reached the server", async () => {
    for (const handlers of [{}, { onRejectPlan: vi.fn() }]) {
      const { unmount } = render(
        <MemoryRouter>
          <ChatModeContext.Provider value={{ mode: "plan", ...handlers }}>
            <PlanCard spec={SPEC} prompt="p" onSend={vi.fn()} />
          </ChatModeContext.Provider>
        </MemoryRouter>);
      fireEvent.click(screen.getByRole("button", { name: /Reject/ }));
      expect((await screen.findByRole("alert")).textContent).toMatch(/not rejected/);
      expect(screen.queryByTestId("plan-rejected")).toBeNull();
      unmount();
    }
  });

  it("a cancel that throws is a refusal too: the card stays and says it was not rejected", async () => {
    const onRejectPlan = vi.fn().mockRejectedValue(new Error("boom"));
    drawCard("plan", { onRejectPlan });
    fireEvent.click(screen.getByRole("button", { name: /Reject/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/not rejected/);
    expect(screen.queryByTestId("plan-rejected")).toBeNull();
    expect(screen.getByTestId("plan-card")).toBeTruthy();
  });

  it("is decided by its buttons alone: y and n typed anywhere decide nothing", () => {
    const onSend = vi.fn(), onRejectPlan = vi.fn();
    render(
      <MemoryRouter>
        <ChatModeContext.Provider value={{ mode: "plan", onRejectPlan }}>
          <PlanCard spec={SPEC} prompt="p" onSend={onSend} />
          <textarea aria-label="message" />
        </ChatModeContext.Provider>
      </MemoryRouter>);
    // The caret on the page, as after selecting some text in the thread, and typing "can you change step 2 yes".
    for (const key of ["y", "n", "Y", "N"]) fireEvent.keyDown(document.body, { key });
    fireEvent.keyDown(screen.getByRole("article", { name: "Plan" }), { key: "y" });
    expect(onSend).not.toHaveBeenCalled();
    expect(onRejectPlan).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Accept plan" }).getAttribute("aria-keyshortcuts")).toBeNull();
  });

  it("draws the steps the model wrote with the tools each would call, and a step that will ask saying why", () => {
    render(
      <MemoryRouter>
        <ChatModeContext.Provider value={{ mode: "plan" }}>
          <PlanCard spec={{ goal: "tidy my notes", steps: [
            { text: "list the unfiled notes", asks: "", tools: ["memory_search"] },
            { text: "read the vm status", asks: "", tools: ["mcp__proxmox__list_tasks", "mcp__proxmox__get_storage"] },
            { text: "move each group", asks: "writes to your notes", tools: ["memory_write"] },
            { text: "say what was done" }] }}
            prompt="tidy my notes" onSend={() => {}} />
        </ChatModeContext.Provider>
      </MemoryRouter>);
    expect(screen.getAllByTestId("step-text").map((el) => el.textContent)).toEqual([
      "list the unfiled notes", "read the vm status", "move each group", "say what was done"]);
    expect(screen.getAllByTestId("step-tools").map((el) => el.textContent)).toEqual([
      "memory_search", "proxmox.list_tasks, get_storage", "memory_write"]);
    expect(screen.getAllByTestId("step-asks").map((el) => el.textContent)).toEqual(["asks you · writes to your notes"]);
    expect(screen.queryByText(/could not be written/)).toBeNull();
  });

  it("names tools as the page draws them: a connector once per run of its tools, a built-in as itself", () => {
    expect(toolsTag(["mcp__proxmox__list_tasks", "mcp__proxmox__get_storage", "memory_search", "mcp__grafana__query"]))
      .toBe("proxmox.list_tasks, get_storage, memory_search, grafana.query");
    expect(toolsTag(["mcp__google-workspace__search_gmail_messages"])).toBe("google-workspace.search_gmail_messages");
    expect(toolsTag([])).toBe("");
  });

  it("draws no tag on a step that names no tool and asks nothing, nor on the goal's own lines", () => {
    drawCard("plan");
    expect(screen.queryByTestId("step-tools")).toBeNull();
    expect(screen.queryByTestId("step-asks")).toBeNull();
  });

  it("a spec with no steps draws the goal and says in one line that it is the goal", () => {
    drawCard("plan");
    expect(screen.getAllByTestId("step-text").map((el) => el.textContent))
      .toEqual(["search the web", "read the PDF", "write the answer"]);
    expect(screen.getByText("The plan could not be written, so this shows your request.")).toBeTruthy();
  });

  it("a one-line goal is a one-step plan", () => {
    expect(planSteps({ goal: "tidy my notes" }, "x")).toEqual(["tidy my notes"]);
    expect(planSteps({}, "from the prompt")).toEqual(["from the prompt"]);
  });
});

// ------------------------------------------------------------------------- Ask's card

function heldRow(rule: string, reason: string) {
  return {
    id: 77, trace_id: "t-ask", span_id: "c1", ns: "memory", tool: "web_search", rule, reason,
    requested_at: Date.now(), input_digest: "q", preview: { kind: "tool_call", tool: "web_search",
      action: 'search html.duckduckgo.com for "q"' },
    risk: "leaves-box", actionable: true, decided_at: null, decision: null,
    content_sha256: "a".repeat(64), run_title: null, parent_trace_id: null,
  } as never;
}

describe("the card Ask and Plan hold a call under", () => {
  const ASK = "Ask mode: every action asks before it runs. 'Allow for this task' lets the rest of this turn run.";

  it("MODE:ask says why, names the mode, and 'Allow for this task' says how far it reaches", () => {
    render(<ApprovalCard row={heldRow("MODE:ask", ASK)} />);
    expect(screen.getByTestId("approval-reason").textContent).toBe(ASK);
    expect(screen.getByText(/Ask mode/, { selector: "span" })).toBeTruthy();
    const run = screen.getByRole("button", { name: /Allow for this task/ });
    expect(run.textContent).toContain("until the turn ends");
  });

  it("a card held by policy claims no reach: its tap lasts to the run's release, not the turn", () => {
    render(<ApprovalCard row={heldRow("web-search-asks", "It wants to send this search query.")} />);
    expect(screen.getByRole("button", { name: /Allow for this task/ }).textContent)
      .toBe("Allow for this task T");
  });

  it("a background task's Ask card does not claim its grant ends with the turn", () => {
    const row = { ...(heldRow("MODE:ask", ASK) as object), parent_trace_id: "t-parent" } as never;
    render(<ApprovalCard row={row} />);
    expect(screen.getByRole("button", { name: /Allow for this task/ }).textContent)
      .toBe("Allow for this task T");
  });

  it("Y, T and N decide while the card has focus: once, this task, deny", () => {
    const sent = () => mocks.api.mock.calls.map((c) => [c[0], c[1]?.body?.decision, c[1]?.body?.scope]);
    // Each key on its own card: a decided card is remembered by its trace and id.
    for (const [id, key, want] of [[91, "y", ["approve", "once"]], [92, "T", ["approve", "run"]],
                                   [93, "n", ["deny", undefined]]] as const) {
      mocks.api.mockReset();
      mocks.api.mockReturnValue(new Promise(() => {}));
      const row = { ...(heldRow("MODE:ask", ASK) as object), id, trace_id: `t-key-${id}` } as never;
      const { unmount } = render(<ApprovalCard row={row} />);
      fireEvent.keyDown(screen.getByRole("button", { name: /^Allow once/ }), { key });
      expect(sent()).toEqual([[`/approvals/${id}/decide`, ...want]]);
      unmount();
    }
  });

  it("a handled key does not also reach a pending plan card's Y and N", () => {
    mocks.api.mockReset();
    mocks.api.mockReturnValue(new Promise(() => {}));
    const onSend = vi.fn(), onRejectPlan = vi.fn();
    const row = { ...(heldRow("MODE:ask", ASK) as object), id: 95, trace_id: "t-key-95" } as never;
    render(
      <MemoryRouter>
        <ChatModeContext.Provider value={{ mode: "plan", onRejectPlan }}>
          <PlanCard spec={SPEC} prompt="p" onSend={onSend} />
          <ApprovalCard row={row} />
        </ChatModeContext.Provider>
      </MemoryRouter>);
    const once = screen.getByRole("button", { name: /^Allow once/ });
    fireEvent.keyDown(once, { key: "y" });
    expect(mocks.api).toHaveBeenCalledTimes(1);
    expect(onSend).not.toHaveBeenCalled();
    cleanup();
    mocks.api.mockClear();
    const row2 = { ...(row as object), id: 96, trace_id: "t-key-96" } as never;
    render(
      <MemoryRouter>
        <ChatModeContext.Provider value={{ mode: "plan", onRejectPlan }}>
          <PlanCard spec={SPEC} prompt="p" onSend={onSend} />
          <ApprovalCard row={row2} />
        </ChatModeContext.Provider>
      </MemoryRouter>);
    fireEvent.keyDown(screen.getByRole("button", { name: /^Allow once/ }), { key: "n" });
    expect(mocks.api).toHaveBeenCalledTimes(1);
    expect(onRejectPlan).not.toHaveBeenCalled();
  });

  it("a key does nothing with a modifier held, off the card, or for a verb the card lacks", () => {
    mocks.api.mockReset();
    const row = { ...(heldRow("MODE:plan", "Plan mode: the plan is not approved yet, so this write waits for you.") as object),
                  id: 94, trace_id: "t-key-94" } as never;
    render(<ApprovalCard row={row} />);
    const card = screen.getByTestId("approval-card");
    fireEvent.keyDown(card, { key: "y", metaKey: true });
    fireEvent.keyDown(card, { key: "t" });
    fireEvent.keyDown(document.body, { key: "n" });
    expect(mocks.api).not.toHaveBeenCalled();
  });

  it("a write held by an unapproved plan offers no task-wide tap: approving the plan is that", () => {
    render(<ApprovalCard row={heldRow("MODE:plan", "Plan mode: the plan is not approved yet, so this write waits for you.")} />);
    expect(screen.queryByRole("button", { name: /Allow for this task/ })).toBeNull();
    expect(screen.getByRole("button", { name: /^Approve plan/ })).toBeTruthy();
  });
});

// ----------------------------------------------------------------- the mode with the turn

describe("the mode rides with the turn and the new session", () => {
  const bodyOf = () => mocks.stream.mock.calls[0]?.[1] as Record<string, unknown>;

  it("a host in Plan sends mode: plan, and says plan_approved only when told", async () => {
    mocks.stream.mockResolvedValue(undefined);
    const { result } = renderHook(() => useChatTurn("m", "s1", "plan"), { wrapper });
    await act(async () => { await result.current.send("go", "s1", async () => "s1"); });
    expect(bodyOf().mode).toBe("plan");
    expect(bodyOf()).not.toHaveProperty("plan_approved");

    mocks.stream.mockClear();
    await act(async () => {
      await result.current.send("go", "s1", async () => "s1", { planApproved: true });
    });
    expect(bodyOf()).toMatchObject({ mode: "plan", plan_approved: true });
  });

  it("a send without a connector says so on this turn's body and on no other", async () => {
    mocks.stream.mockResolvedValue(undefined);
    const { result } = renderHook(() => useChatTurn("m", "s1"), { wrapper });
    await act(async () => { await result.current.send("go", "s1", async () => "s1", { replaces: 4, without: "github" }); });
    expect(bodyOf()).toMatchObject({ tools: "without:github", replaces: 4 });

    mocks.stream.mockClear();
    await act(async () => { await result.current.send("again", "s1", async () => "s1"); });
    expect(bodyOf()).not.toHaveProperty("tools");
  });

  it("a host with no mode sends none: the server's conversation mode stands", async () => {
    mocks.stream.mockResolvedValue(undefined);
    const { result } = renderHook(() => useChatTurn("m", "s1"), { wrapper });
    await act(async () => { await result.current.send("go", "s1", async () => "s1"); });
    expect(bodyOf()).not.toHaveProperty("mode");
  });

  it("the turn it makes remembers the mode it was sent under", async () => {
    mocks.stream.mockResolvedValue(undefined);
    const { result } = renderHook(() => useChatTurn("m", "s1", "auto"), { wrapper });
    await act(async () => { await result.current.send("go", "s1", async () => "s1"); });
    expect(result.current.turns[0]?.mode).toBe("auto");
  });

  it("approving a held plan is not held behind the very turn it approves", async () => {
    mocks.stream.mockResolvedValue(undefined);
    const { result } = renderHook(
      () => ({ chat: useChatTurn("m", "s1", "plan"), store: useTurnStore() }), { wrapper });
    mocks.stream.mockImplementationOnce(async (_p: string, _b: unknown,
      onFrame: (n: string, p: unknown) => void) => {
      onFrame("accepted", { trace_id: "t1", message_id: 5 });
      onFrame("done", { trace_id: "t1", status: "needs_spec", spec: { goal: "g" },
                        spec_prompt: "g", asked_id: 5 });
    });
    await act(async () => { await result.current.chat.send("go", "s1", async () => "s1"); });
    expect(result.current.chat.turns[0]?.state).toBe("paused");
    expect(result.current.store.busyIn("s1")).toBe(true);

    mocks.stream.mockClear();
    mocks.stream.mockResolvedValue(undefined);
    await act(async () => {
      await result.current.chat.send("g", "s1", async () => "s1",
        { replaces: 5, planApproved: true });
    });
    expect(mocks.stream).toHaveBeenCalledTimes(1);
    expect(bodyOf()).toMatchObject({ plan_approved: true, replaces: 5 });
    expect(result.current.chat.turns.find((t) => t.key === 1)?.spec).toBeUndefined();
  });

  it("a send that is not a plan approval closes the held plan and goes out at once, not queued behind it", async () => {
    mocks.stream.mockImplementationOnce(async (_p: string, _b: unknown,
      onFrame: (n: string, p: unknown) => void) => {
      onFrame("done", { trace_id: "t1", status: "needs_spec", spec: { goal: "g" }, spec_prompt: "g" });
    });
    const { result } = renderHook(() => useChatTurn("m", "s1", "plan"), { wrapper });
    await act(async () => { await result.current.send("go", "s1", async () => "s1"); });
    mocks.stream.mockClear();
    mocks.stream.mockResolvedValue(undefined);
    await act(async () => { await result.current.send("another", "s1", async () => "s1"); });
    expect(mocks.stream).toHaveBeenCalledTimes(1);
    expect(bodyOf()).toMatchObject({ content: "another" });
    expect(result.current.turns[0]?.spec).toBeUndefined();
  });
});

// ----------------------------------------------------------------- the pick is the owner's PATCH

describe("a mode pick in a conversation is a PATCH the next send waits for", () => {
  /* The server takes a turn's own mode only when it is no wider than the chat's recorded one, so the PATCH is what widens. */
  let patched: (() => void) | null = null;
  let refused: ((e: Error) => void) | null = null;
  function open() {
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
    mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
      onFrame("done", { status: "ok", output: "done", cost: 0 });
      return Promise.resolve();
    });
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/sessions/s1" && init?.method === "PATCH") {
        return new Promise<unknown>((resolve, reject) => { patched = () => resolve({}); refused = reject; });
      }
      if (path === "/sessions/s1") return Promise.resolve({ id: "s1", messages: [], title: "x", tree: [], head_id: null, mode: "manual" });
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      if (path === "/approvals" || path.startsWith("/sessions?")) return Promise.resolve([]);
      return Promise.resolve({});
    });
    render(<TurnProvider><MemoryRouter initialEntries={["/chat/s1"]}><Routes><Route path="/chat/*" element={<Chat />} /></Routes></MemoryRouter></TurnProvider>);
  }
  const segment = async (name: string) => within(await screen.findByRole("group", { name: "Mode" })).getByRole("button", { name });
  const pressed = async (name: string) => (await segment(name)).getAttribute("aria-pressed") === "true";

  it("PATCHes the pick and sends the turn only once the server has it", async () => {
    open();
    await waitFor(async () => expect(await pressed("Manual")).toBe(true));
    fireEvent.click(await segment("Auto"));
    const box = await screen.findByRole("textbox", { name: "message" });
    fireEvent.change(box, { target: { value: "hello" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { mode: "auto" } });
    await act(async () => { await Promise.resolve(); });
    expect(mocks.stream).not.toHaveBeenCalled();
    await act(async () => { patched!(); });
    await waitFor(() => expect(mocks.stream).toHaveBeenCalledTimes(1));
    expect(mocks.stream.mock.calls[0]![1]).toMatchObject({ content: "hello", mode: "auto" });
  });

  it("puts the mode back and says so when the server refuses the pick", async () => {
    open();
    await waitFor(async () => expect(await pressed("Manual")).toBe(true));
    fireEvent.click(await segment("Auto"));
    expect(await pressed("Auto")).toBe(true);
    await act(async () => { refused!(new Error("no such session")); });
    await waitFor(async () => expect(await pressed("Manual")).toBe(true));
    expect(await screen.findByText(/the mode was not kept — no such session/)).toBeTruthy();
  });
});

