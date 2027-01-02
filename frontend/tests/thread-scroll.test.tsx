/* Scroll is sacred (checklist item 6), and now it is a contract: the thread follows the
 * bottom only while the reader is pinned there and the content actually grew — a reader
 * who scrolled up is never yanked, not even by a reconnect that rebuilds the same
 * arrays. jsdom lays nothing out, so the scroll box's geometry is scripted here: a
 * getter-backed scrollHeight the test moves, on top of the scrollTop jsdom implements. */
import { fireEvent, render, screen, within, cleanup, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { THREAD_GREW } from "../src/surfaces/chat/scrollAnchor";
import { arrivals, buildTimeline } from "../src/surfaces/chat/threadOrder";
import { Thread } from "../src/surfaces/chat/Thread";
import type { Message, Turn } from "../src/kernel/lib/turntypes";
import { mergeThread } from "../src/surfaces/chat/merge";
import { applyFrame, type FrameSink } from "../src/kernel/lib/chatframes";
import { forgetHistory } from "../src/kernel/shell/decisionRecords";
import { ApprovalSheet } from "../src/surfaces/chat/ApprovalSheet";
import { default as refused } from "./fixtures/wire/refusal.json";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockImplementation((path: string) => {
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
});

const M1: Message = { id: 1, seq: 1, role: "user", content: "first", created_ms: 1_000 };
const M2: Message = { id: 2, seq: 2, role: "user", content: "second", created_ms: 2_000 };

function show(messages: Message[], pinned: boolean) {
  return render(
    <MemoryRouter>
      <Thread messages={messages} turns={[]} busy={false} onRetry={() => {}}
        onPinnedChange={() => {}} pinned={pinned} onSend={() => {}} />
    </MemoryRouter>);
}

describe("the thread's scroll contract", () => {
  it("follows the bottom while pinned and the content grows", () => {
    let height = 1000;
    const { rerender } = show([M1], true);
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    height = 1600;
    rerender(
      <MemoryRouter>
        <Thread messages={[M1, M2]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    expect(box.scrollTop).toBe(1600);
  });

  it("leaves scrollTop alone while pinned when the content did not grow", () => {
    let height = 1000;
    const view = show([M1], true);
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    // Settle the height tracker: a render that brings a row follows to 1000 and records it.
    view.rerender(
      <MemoryRouter>
        <Thread messages={[M1, M2]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    expect(box.scrollTop).toBe(1000);
    box.scrollTop = 400;
    // Same height, new array identity (what a reconnect rebuild looks like): no write.
    view.rerender(
      <MemoryRouter>
        <Thread messages={[{ ...M1 }, { ...M2 }]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    expect(box.scrollTop).toBe(400);
  });

  it("never yanks a reader who scrolled up, even as new turns land", () => {
    let height = 1000;
    const view = show([M1], true);
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    view.rerender(
      <MemoryRouter>
        <Thread messages={[M1]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    box.scrollTop = 400;
    height = 1600;
    view.rerender(
      <MemoryRouter>
        <Thread messages={[M1, M2]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned={false} onSend={() => {}} />
      </MemoryRouter>);
    expect(box.scrollTop).toBe(400);
  });
});

describe("a commit that brought nothing new", () => {
  it("does not carry a pinned reader past what they opened, however the thread was re-rendered", () => {
    let height = 1000;
    const view = show([M1], true);
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    view.rerender(             // a row arrives: the pinned thread follows it
      <MemoryRouter>
        <Thread messages={[M1, M2]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    expect(box.scrollTop).toBe(1000);

    box.scrollTop = 700;       // where the reader's tap on the last turn's receipt left them
    height = 1600;             // the trace they opened is under it now, and no commit said so
    view.rerender(             // a refetch, or a clock in the head: the same rows in new arrays
      <MemoryRouter>
        <Thread messages={[{ ...M1 }, { ...M2 }]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);

    expect(box.scrollTop).toBe(700);
  });

  it("does not move a pinned reader for an arrival that left the column the same height", () => {
    const height = 1000;
    const view = show([M1], true);
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    view.rerender(
      <MemoryRouter>
        <Thread messages={[M1, M2]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    expect(box.scrollTop).toBe(1000);
    box.scrollTop = 400;

    // An arrival (the last row's status flips, which `arrivals` names) that adds no height: the follow runs and finds nothing grew.
    view.rerender(
      <MemoryRouter>
        <Thread messages={[M1, { ...M2, status: "needs_approval" }]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);

    expect(box.scrollTop).toBe(400);
  });

  it("follows a row that lands after the reader closed a trace from its footer without leaving the bottom", () => {
    const seen: (() => void)[] = [];
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: () => void) { seen.push(callback); }
      observe() {}
      disconnect() {}
      unobserve() {}
    });
    let height = 1000;
    const view = show([M1], true);
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: () => height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    const render = (messages: Message[]) => view.rerender(
      <MemoryRouter>
        <Thread messages={messages} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
    const M3: Message = { id: 3, seq: 3, role: "user", content: "third", created_ms: 3_000 };
    const M4: Message = { id: 4, seq: 4, role: "user", content: "fourth", created_ms: 4_000 };

    render([M1, M2]);
    height = 1700;                       // the trace is open under the last turn, and a row arrives while it is
    render([M1, M2, M3]);
    expect(box.scrollTop).toBe(1700);

    height = 1100;                       // the reader closes it from its footer: nothing committed, the column shrank
    box.scrollTop = 600;                 // and they are still at the bottom of what is left
    seen[0]!();
    height = 1180;                       // a background report row lands under them
    render([M1, M2, M3, M4]);

    expect(box.scrollTop).toBe(1180);
  });

  it("names new content by what a reader would call new, and a rebuild of the same rows by nothing", () => {
    const turn = (extra: Partial<Turn> = {}): Turn => ({
      key: 1, prompt: "q", output: "", state: "running", approvals: [], startedMs: 1, ...extra,
    } as Turn);
    const base = arrivals([M1], [turn()]);
    expect(arrivals([{ ...M1 }], [turn()])).toBe(base);
    expect(arrivals([M1, M2], [turn()])).not.toBe(base);
    expect(arrivals([M1], [turn({ output: "an answer arriving word" })])).not.toBe(base);
    expect(arrivals([M1], [turn({ state: "done" })])).not.toBe(base);
    expect(arrivals([M1], [turn({ steps: [{ kind: "tool_call" } as never] })])).not.toBe(base);
  });
});

describe("growth the thread did not commit (a Sources row arriving after its own fetch)", () => {
  function watching() {
    const seen: { column: Element; fire: () => void }[] = [];
    vi.stubGlobal("ResizeObserver", class {
      private callback: () => void;
      constructor(callback: () => void) { this.callback = callback; }
      observe(column: Element) { seen.push({ column, fire: this.callback }); }
      disconnect() {}
      unobserve() {}
    });
    return seen;
  }
  function scripted(height: () => number) {
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    return box;
  }
  const announce = (box: HTMLElement) =>
    box.firstElementChild!.dispatchEvent(new CustomEvent(THREAD_GREW, { bubbles: true }));

  it("turns the browser's own anchoring off, so the hook is the one writer", () => {
    show([M1], true);
    expect(screen.getByRole("log").className).toContain("[overflow-anchor:none]");
  });

  it("follows the bottom when a row announces its growth while the reader is pinned", () => {
    let height = 1000;
    show([M1], true);
    const box = scripted(() => height);

    height = 1090;                       // the Sources row landed, and nothing re-rendered the thread
    announce(box);

    expect(box.scrollTop).toBe(1090);
  });

  it("does not follow growth the reader caused: the column resizing alone leaves a pinned reader where they are", () => {
    const seen = watching();
    let height = 1000;
    show([M1], true);
    const box = scripted(() => height);
    expect(seen).toHaveLength(1);
    expect(seen[0]!.column).toBe(box.firstElementChild);
    box.scrollTop = 700;                 // where a tap on the receipt left them

    height = 1400;                       // the trace opened under it
    seen[0]!.fire();

    expect(box.scrollTop).toBe(700);
  });

  it("leaves a reader who scrolled up where they are, announced or not", () => {
    const seen = watching();
    let height = 1000;
    show([M1], false);
    const box = scripted(() => height);
    box.scrollTop = 300;

    height = 1090;
    seen[0]!.fire();
    announce(box);

    expect(box.scrollTop).toBe(300);
  });
});

describe("what a scroll event says about the pin", () => {
  /** The thread with a spy on the pin, its box scripted: 500 px tall, `height` of content. */
  function pinSpy(height: () => number) {
    const told: boolean[] = [];
    render(
      <MemoryRouter>
        <Thread messages={[M1]} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={(pinned) => told.push(pinned)} pinned onSend={() => {}} />
      </MemoryRouter>);
    const box = screen.getByRole("log");
    Object.defineProperty(box, "scrollHeight", { get: height, configurable: true });
    Object.defineProperty(box, "clientHeight", { get: () => 500, configurable: true });
    return { box, told };
  }
  const scrollTo = (box: HTMLElement, top: number) => { box.scrollTop = top; fireEvent.scroll(box); };

  it("keeps a reader at the bottom pinned when a long chunk lands between the follow's write and its scroll event", () => {
    let height = 1000;
    const { box, told } = pinSpy(() => height);
    scrollTo(box, 500);                       // at the bottom of 1000
    told.length = 0;
    // The follow scrolled down to the new bottom, and a list item of five lines landed before the event was read: 200 px short of the end, and moving down.
    height = 1400;
    scrollTo(box, 700);
    expect(told).not.toContain(false);
  });

  it("lets go when the reader moves up, and takes the pin back when they come within a line or two of the end", () => {
    const height = 1400;
    const { box, told } = pinSpy(() => height);
    scrollTo(box, 900);
    told.length = 0;
    scrollTo(box, 600);
    expect(told).toEqual([false]);
    scrollTo(box, 880);
    expect(told.at(-1)).toBe(true);
  });
});

describe("compaction", () => {
  class Watcher {
    observe() {}
    disconnect() {}
    unobserve() {}
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      if (path === "/providers") return Promise.resolve({ providers: [] });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  function thread(messages: Message[], note?: string | null) {
    return render(
      <MemoryRouter>
        <Thread messages={messages} turns={[]} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} note={note} />
      </MemoryRouter>);
  }

  const ASKED: Message = { id: 1, seq: 1, role: "user", content: "what did we cover?",
                           created_ms: 1_000 };
  const ANSWERED: Message = { id: 2, seq: 2, role: "assistant", content: "Several things.",
                              status: "ok", trace_id: "t-1", created_ms: 1_100 };
  const COMPACTION: Message = {
    id: 3, seq: 3, role: "assistant", kind: "compaction", created_ms: 1_200,
    compaction_boundary_id: 2,
    content: "Checkpoint of earlier conversation, for reference only. Answer the newest user message after it.\n\nThe owner asked about bikes.",
  };
  const AFTER: Message = { id: 4, seq: 4, role: "user", content: "and then?", created_ms: 1_300 };

  describe("a compaction's row in the thread", () => {
    it("is drawn as one thin line, not a bubble, and starts collapsed", () => {
      thread([ASKED, ANSWERED, COMPACTION, AFTER]);
      const divider = screen.getByRole("separator", { name: "earlier messages summarised" });
      expect(divider.textContent).toBe("Earlier messages summarised · view");
      expect(screen.queryByText(/The owner asked about bikes/)).toBeNull();
    });

    it("opens the summary on view, without the line written for the model, and hides it again", () => {
      thread([ASKED, ANSWERED, COMPACTION, AFTER]);
      const toggle = screen.getByRole("button", { name: /Earlier messages summarised · view/ });
      fireEvent.click(toggle);
      expect(screen.getByText(/The owner asked about bikes/)).toBeTruthy();
      expect(screen.queryByText(/for reference only/)).toBeNull();
      expect(toggle.textContent).toBe("Earlier messages summarised · hide");
      fireEvent.click(toggle);
      expect(screen.queryByText(/The owner asked about bikes/)).toBeNull();
    });

    it("offers no regenerate, edit or branch affordance", () => {
      thread([ASKED, ANSWERED, COMPACTION, AFTER]);
      const divider = screen.getByRole("separator", { name: "earlier messages summarised" });
      expect(within(divider).queryByRole("button", { name: "Regenerate" }))
        .toBeNull();
      // The ordinary answer above it keeps its own verb — the divider did not swallow it.
      expect(screen.getAllByRole("button", { name: "Regenerate" })).toHaveLength(1);
    });
  });

  describe("the divider a pass of the turn on screen left", () => {
    /* The loop's divider carries the run's trace, and the tab draws that run from its own turn until it lets go of it: the row was skipped with the turn's question and
       answer, so on a desktop that never reloaded the pass left no mark at all. */
    const LIVE: Turn = { key: 1, startedMs: 1_050, session: "s1", prompt: ASKED.content, output: ANSWERED.content, trace: [], state: "done", approvals: [], spent: 0,
                         steps: [], traceId: "t-1", messageId: ASKED.id };
    const DIVIDER: Message = { ...COMPACTION, trace_id: "t-1" };

    it("is kept by the merge and placed after the turn, while the turn's own rows are its to draw", () => {
      const merged = mergeThread([LIVE], [ASKED, ANSWERED, DIVIDER], "s1", null);
      expect(merged.messages.map((m) => m.id)).toEqual([DIVIDER.id]);
      const timeline = buildTimeline(merged.messages, merged.shown, undefined, null);
      expect(timeline.map((entry) => (entry.turn ? "turn" : `m${entry.message?.id}`))).toEqual(["turn", `m${DIVIDER.id}`]);
    });
  });

  describe("the quiet note for a /compact that found nothing to shrink", () => {
    it("renders in the thread, distinct from an alert", () => {
      thread([ASKED, ANSWERED], "Nothing to summarise yet — this conversation is still short.");
      const note = screen.getByRole("status");
      expect(note.textContent).toBe("Nothing to summarise yet — this conversation is still short.");
    });

    it("renders nothing when there is no note", () => {
      thread([ASKED, ANSWERED], null);
      expect(screen.queryByRole("status")).toBeNull();
    });
  });
});

describe("failed reason", () => {
  class Watcher {
    observe() {}
    disconnect() {}
    unobserve() {}
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      if (path === "/providers") return Promise.resolve({ providers: [] });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  function thread(turns: Turn[]) {
    return render(
      <MemoryRouter>
        <Thread messages={[]} turns={turns} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
  }

  const UNREACHABLE: Turn = {
    key: 1, startedMs: 1_000, session: "s1", prompt: "any recall notice?",
    output: "the room did not take this turn: CellUnavailable: the room is not answering at "
          + "http://cell:8000 (Connection refused)",
    trace: [], state: "failed", approvals: [], spent: 0, steps: [], traceId: "t-unreachable",
    status: "error", reason: "room_unreachable",
  };

  describe("a failed turn's reason line", () => {
    it("reads the frame's word in plain words under the failed turn", () => {
      thread([UNREACHABLE]);
      expect(screen.queryByTestId("failed-reason"), "the reason is behind Why").toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Why" }));
      expect(screen.getByTestId("failed-reason").textContent).toBe("room unreachable");
    });

    it("the control: a turn that ended done draws no reason line, whatever it carries", () => {
      thread([{ ...UNREACHABLE, state: "done", status: "ok", output: "Nothing was found." }]);
      expect(screen.queryByTestId("failed-reason")).toBeNull();
    });

    it("the control: a failed turn with no reason draws no empty line", () => {
      thread([{ ...UNREACHABLE, reason: undefined }]);
      expect(screen.queryByTestId("failed-reason")).toBeNull();
    });
  });

  describe("a turn the budget stopped", () => {
    const SENTENCE = "This run reached its limit; start a new thread to continue.";
    const CAPPED: Turn = { ...UNREACHABLE, output: SENTENCE, status: "budget_exceeded",
                           reason: undefined };

    it("shows its sentence and Retry, and no raise card", () => {
      thread([CAPPED]);
      expect(screen.getByText(SENTENCE)).toBeTruthy();
      expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
      expect(screen.queryByText(/reached your ceiling|Raise to/)).toBeNull();
    });
  });
});

describe("failed rows", () => {
  class Watcher { observe() {} disconnect() {} unobserve() {} }

  const Q = (id: number, seq: number, content = "what is the bike called"): Message => ({ id, seq, role: "user", content, created_ms: seq });
  const A = (id: number, seq: number, over: Partial<Message> = {}): Message => ({
    id, seq, role: "assistant", content: "The bike is Nimbus.", status: "ok", trace_id: `t${id}`, created_ms: seq,
    work: [{ kind: "model_call", span_id: `m${id}`, provider: "custom", model: "stub", tokens_in: 1, tokens_out: 1, cost: 0, ts: 1 }] as never, ...over });
  const FAILED = "This model is busy right now.\n\nno model in the chain answered — qwen: slow";

  const Where = () => <p data-testid="where">{useLocation().pathname}</p>;
  function thread(messages: Message[], turns: Turn[] = [], extra: Partial<React.ComponentProps<typeof Thread>> = {}) {
    const onSend = vi.fn();
    render(
      <MemoryRouter initialEntries={["/chat/s1"]}>
        <Thread messages={messages} turns={turns} busy={false} onRetry={vi.fn()} onPinnedChange={() => {}} pinned onSend={onSend} session="s1" {...extra} />
        <Routes><Route path="*" element={<Where />} /></Routes>
      </MemoryRouter>);
    return onSend;
  }
  const NOW = Date.now();

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => {
      if (path === "/sessions/s1/children") return Promise.resolve({ forks: [], tasks: [] });
      if (path.endsWith("/fork")) return Promise.resolve({ id: "s2" });
      if (path === "/providers") return Promise.resolve({ providers: [] });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  describe("a reloaded row gates as a live one does", () => {
    it("offers no Copy, Regenerate or Fork beside a failed answer's Retry", () => {
      thread([Q(1, 1), A(2, 2, { status: "error", content: FAILED })]);
      const bar = screen.getByTestId("answer-bar");
      expect(within(bar).queryByRole("button", { name: "Copy answer" })).toBeNull();
      expect(within(bar).queryByRole("button", { name: "Regenerate" })).toBeNull();
      expect(within(bar).queryByRole("button", { name: "Fork from here" })).toBeNull();
      expect(screen.getByRole("button", { name: /^Retry/ })).toBeTruthy();
    });

    it("draws a model that spent the whole turn thinking as a failed turn with a Retry, as a reload reads it back (status `thinking_only`)", () => {
      const SAID = "The model spent the whole turn thinking and never wrote an answer, even when it was asked again without thinking. Try again, or pick another model.";
      const onSend = thread([Q(1, 1), A(2, 2, { status: "thinking_only", content: SAID })]);
      expect(screen.getByTestId("failed-turn").textContent).toContain("never wrote an answer");
      expect(screen.getByTestId("failed-turn").closest(".turn")!.className).toContain("border-l-stop");
      const bar = screen.getByTestId("answer-bar");
      expect(within(bar).queryByRole("button", { name: "Copy answer" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: /^Retry/ }));
      expect(onSend).toHaveBeenCalledWith("what is the bike called", { replaces: 1 });
    });

    it("draws a refused row, as a reload reads it back, as a failed turn with its way out: the connector's page and Retry, in the server's words", () => {
      /* THE STORED ROW THE DOOR REALLY SENDS (`tests/api/test_refused_tools.py` holds the file to a fresh run), not one typed by hand. */
      const onSend = thread([Q(1, 1), A(2, 2, refused.message as Partial<Message>)]);

      expect(screen.getByRole("alert").textContent).toBe("GitHub's tools fill this model's window, so nothing was sent.");
      expect(screen.getByTestId("failed-turn").closest(".turn")!.className).toContain("border-l-stop");
      expect(screen.getByRole("link", { name: /Open GitHub.s tools/ }).getAttribute("href")).toBe("/plugins/github");
      expect(within(screen.getByTestId("answer-bar")).queryByRole("button", { name: "Copy answer" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: /^Retry/ }));
      expect(onSend).toHaveBeenCalledWith("what is the bike called", { replaces: 1 });
    });

    it("offers no Regenerate on an answer still waiting on its card, which would fork past the held turn", () => {
      thread([Q(1, 1), A(2, 2, { status: "needs_approval", content: "Paused: waiting for you." })]);
      expect(screen.queryByRole("button", { name: "Regenerate" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Copy answer" })).toBeNull();
    });

    it("keeps all three on a settled answer", () => {
      thread([Q(1, 1), A(2, 2)]);
      for (const name of ["Copy answer", "Regenerate", "Fork from here"]) expect(screen.getByRole("button", { name })).toBeTruthy();
    });

    it("tones a failed row as failed, as the live one is, and a settled row as nothing", () => {
      thread([Q(1, 1), A(2, 2, { status: "error", content: FAILED })]);
      expect(screen.getByTestId("failed-turn").closest(".turn")!.className).toContain("border-l-stop");
      cleanup();
      thread([Q(1, 1), A(2, 2)]);
      expect(screen.getByText("The bike is Nimbus.").closest(".turn")!.className).not.toContain("border-l-stop");
    });
  });

  describe("the countdown and the retry", () => {
    it("counts down only the newest failure: an old failed answer's Retry is open", () => {
      const old = A(2, 2, { status: "error", content: FAILED });
      const fresh = A(4, 4, { status: "error", content: FAILED });
      thread([Q(1, 1), old, Q(3, 3), fresh], [], { modelBackAt: NOW + 30_000 });
      const [first, second] = screen.getAllByRole("button", { name: /^Retry/ });
      expect(first!.textContent).toBe("Retry");
      expect((first as HTMLButtonElement).disabled).toBe(false);
      expect(second!.textContent).toMatch(/^Retry in \d+ s$/);
    });

    it("replaces the question when a live turn is retried, so it is asked once and the failed card goes", () => {
      const turn = { key: 1, startedMs: 1, session: "s1", prompt: "what is the bike called", output: FAILED, trace: [], state: "failed", approvals: [],
                     spent: 0, steps: [], traceId: "t9", status: "error", messageId: 5 } as unknown as Turn;
      const onSend = thread([], [turn]);
      fireEvent.click(screen.getByRole("button", { name: /^Retry/ }));
      expect(onSend).toHaveBeenCalledWith("what is the bike called", { replaces: 5 });
    });
  });

  describe("fork from here", () => {
    it("forks the conversation at this answer and opens the new one", async () => {
      thread([Q(1, 1), A(2, 2), Q(3, 3, "and the pump?"), A(4, 4, { content: "Three." })]);
      fireEvent.click(screen.getAllByRole("button", { name: "Fork from here" })[0]!);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/fork", { method: "POST", body: { message_id: 2 } }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/s2"));
    });

    it("says why it was not forked, and stays where it was", async () => {
      mocks.api.mockImplementation((path: string) => (path.endsWith("/fork") ? Promise.reject(new Error("the sentinel did not carry this conversation's posture"))
        : path === "/sessions/s1/children" ? Promise.resolve({ forks: [] }) : Promise.resolve({ providers: [] })));
      thread([Q(1, 1), A(2, 2)]);
      fireEvent.click(screen.getByRole("button", { name: "Fork from here" }));
      expect((await screen.findByTestId("answer-toast")).textContent).toMatch(/^It was not forked: the sentinel did not carry/);
      expect(screen.getByTestId("where").textContent).toBe("/chat/s1");
    });

    it("is not drawn without a conversation to fork", () => {
      thread([Q(1, 1), A(2, 2)], [], { session: undefined });
      expect(screen.queryByRole("button", { name: "Fork from here" })).toBeNull();
    });
  });
});

describe("notes line", () => {
  class Watcher {
    observe() {}
    disconnect() {}
    unobserve() {}
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockImplementation((path: string) => (path === "/approvals" ? Promise.resolve([]) : Promise.reject(new Error(`offline: ${path}`))));
  });

  const FIRST = "The meadow is 12°C and clear. Saving that for next time.";
  const FINAL = "The meadow is 12°C and clear today, with light wind from the west.";

  function doneTurn(): Turn {
    return {
      key: 1, startedMs: 1_000, session: "s1", prompt: "weather at the meadow?", output: FINAL, earlier: [FIRST],
      trace: [], state: "done", approvals: [], spent: 0, steps: [],
    };
  }

  function thread(pinned: boolean) {
    return render(
      <MemoryRouter>
        <Thread messages={[]} turns={[doneTurn()]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned={pinned} runState="done" />
      </MemoryRouter>);
  }

  describe("what the run wrote before its last call", () => {
    it("is a notes line that opens on a tap, and the answer is drawn once", () => {
      thread(true);
      expect(screen.getByText(FINAL)).toBeTruthy();
      expect(screen.queryByText(FIRST)).toBeNull();
      const notes = screen.getByTestId("narration");
      fireEvent.click(within(notes).getByRole("button", { name: /Notes while working/ }));
      expect(within(notes).getByText(FIRST)).toBeTruthy();
    });
  });

  describe("where the run stands", () => {
    it("is the thread's last line at the bottom, and not there once the reader has left it", () => {
      thread(true);
      expect(within(screen.getByTestId("thread-end")).getByTestId("run-state").textContent).toContain("Done");
      thread(false);
      expect(within(screen.getAllByTestId("thread-end")[1]!).queryByTestId("run-state")).toBeNull();
    });
  });
});

describe("paused", () => {
  class Watcher {
    observe() {}
    disconnect() {}
    unobserve() {}
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      if (path === "/providers") return Promise.resolve({ providers: [] });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  function thread(messages: Message[], turns: Turn[] = []) {
    return render(
      <MemoryRouter>
        <Thread messages={messages} turns={turns} busy={false} onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
  }

  const CARD = {
    id: 472, trace_id: "t-pause", ns: "work", tool: "web_search", rule: "web-search-asks",
    reason: "It wants to send this search query to the search host shown above.",
    requested_at: Date.now(), input_digest: "today's weather",
    preview: { kind: "tool_call", tool: "web_search",
              action: 'search html.duckduckgo.com for "today\'s weather"' },
    risk: "leaves-box", actionable: true, decided_at: null, decision: null,
    content_sha256: "d".repeat(64),
  } as never;

  function pausedTurn(extra: Partial<Turn> = {}): Turn {
    return {
      key: 1, startedMs: 1_000, session: "s1", prompt: "what's the weather",
      output: "Paused: web_search needs your approval before it can run.",
      trace: [], state: "paused", approvals: [CARD], spent: 0, steps: [],
      traceId: "t-pause", ...extra,
    };
  }

  describe("a paused turn's tone", () => {
    it("wears the one amber, never the red a failed turn wears", () => {
      const { container } = thread([], [pausedTurn()]);
      const bubble = container.querySelector(".border-l-2");
      expect(bubble).toBeTruthy();
      expect(bubble!.className).toContain("border-l-signal");
      expect(bubble!.className).not.toContain("border-l-stop");
    });

    it("offers no Retry — and carries no card; the decide card lives in the approval sheet", () => {
      thread([], [pausedTurn()]);
      expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
      expect(screen.queryByTestId("approval-card")).toBeNull();
    });
  });

  /* A TURN AFTER A PAUSED ONE. The card it waited on is not in the thread at all, it lives in the approval sheet below, and a message sent while a card waits closes the
   * card and goes out at once (nothing queues), so the thread proves the simple half: the paused turn renders, the turn after it renders after it, and nothing says it waits. */
  describe("a turn sent after a paused one", () => {
    it("renders the paused turn and the next after it, with no card between them and no word about a line", () => {
      const next: Turn = {
        key: 2, startedMs: 2_000, session: "s1", prompt: "next question",
        output: "", trace: [], state: "running", approvals: [], spent: 0, steps: [],
      };
      thread([], [pausedTurn(), next]);

      // The two questions render in the order they were asked.
      const asked = screen.getAllByTestId("asked").map((el) => el.textContent);
      expect(asked).toEqual(["what's the weather", "next question"]);
      // No decide card anywhere in the transcript — that lives in the sheet.
      expect(screen.queryByTestId("approval-card")).toBeNull();
      expect(document.body.textContent).not.toMatch(/goes after you answer|waiting — this goes next/);
    });
  });
});

describe("subagent", () => {
  class Watcher {
    observe() {}
    disconnect() {}
    unobserve() {}
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockImplementation((path: string) => {
      if (path === "/approvals") return Promise.resolve([]);
      if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
      if (path === "/providers") return Promise.resolve({ providers: [] });
      return Promise.reject(new Error(`unexpected call: ${path}`));
    });
  });

  function thread(messages: Message[], turns: Turn[] = []) {
    return render(
      <MemoryRouter>
        <Thread messages={messages} turns={turns} busy={false} session="c1" onRetry={() => {}}
          onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemoryRouter>);
  }

  const ASKED: Message = { id: 1, seq: 1, role: "user", content: "look into bikes",
                           created_ms: 1_000 };
  const ANSWER: Message = {
    id: 2, seq: 2, role: "assistant", content: "I started a background task.", status: "ok",
    trace_id: "t-parent", created_ms: 1_100,
    work: [{ kind: "tool_call", tool: "spawn", span_id: "call-a", ts: 1_050 }] as never,
  };
  const REPORT: Message = {
    id: 3, seq: 3, role: "assistant", kind: "subagent", status: "ok", trace_id: "t-child",
    created_ms: 1_200, content: "Background · bike name · ok\n\nThe bike is **Nimbus**.",
  };

  describe("a helper's rows and a follow-up turn in the thread", () => {
    it("draws neither a helper's report nor its card's row; the follow-up's question is a system line and its answer re-sends nothing", () => {
      const sent = vi.fn();
      const FOLLOWUP: Message = { id: 5, seq: 5, role: "user", kind: "followup", content: "(System: the background tasks you started have finished.)", created_ms: 1_300 };
      const COMBINED: Message = { id: 6, seq: 6, role: "assistant", content: "Both are in: the bike is Nimbus.", status: "ok", trace_id: "t-followup", created_ms: 1_400 };
      render(
        <MemoryRouter>
          <Thread messages={[ASKED, ANSWER, REPORT, { ...REPORT, id: 4, status: "needs_approval", content: "Background · bike name · needs_approval" }, FOLLOWUP, COMBINED]}
            turns={[]} busy={false} session="c1" onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={sent} />
        </MemoryRouter>);
      const log = screen.getByRole("log");
      expect(log.textContent).not.toContain("Nimbus**");
      expect(log.textContent).not.toContain("Background ·");
      expect(log.textContent).not.toContain("(System:");
      expect(screen.getByTestId("followup-line").textContent).toBe("Background tasks finished: answering");
      expect(screen.queryByText("not verified as yours", { exact: false })).toBeNull();
      expect(log.textContent).toContain("Both are in: the bike is Nimbus.");
      expect(screen.queryByTestId("report")).toBeNull();
      // The parent's own answer keeps Regenerate; the follow-up's answer has no question of the owner's to send again.
      expect(screen.getAllByRole("button", { name: "Regenerate" })).toHaveLength(1);
    });

    it("offers Continue under the newest answer of a turn that reached its step limit, and Continue is the owner's next message", () => {
      const sent = vi.fn();
      const CAPPED: Message = { ...ANSWER, id: 7, trace_id: "t-capped", work: [], capped: 80, content: "Two of three done; the third is left." };
      render(
        <MemoryRouter>
          <Thread messages={[ASKED, CAPPED]} turns={[]} busy={false} session="c1" onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={sent} />
        </MemoryRouter>);
      expect(screen.getByTestId("continue-line").textContent).toContain("80 tool calls");
      fireEvent.click(screen.getByTestId("continue"));
      expect(sent).toHaveBeenCalledWith("Continue from where you stopped.");
    });
  });

  describe("the helper rows on a turn", () => {
    it("is on a reopened answer whose work started a helper, and on no other", () => {
      thread([ASKED, ANSWER, REPORT,
              { id: 5, seq: 5, role: "user", content: "and a plain one", created_ms: 1_400 },
              { id: 6, seq: 6, role: "assistant", content: "Plain.", status: "ok",
                trace_id: "t-plain", created_ms: 1_500 }]);
      const blocks = screen.getAllByTestId("helpers");
      expect(blocks).toHaveLength(1);
      // No Watch link: the helpers are rows of the conversation itself.
      expect(screen.queryByTestId("watch-toggle")).toBeNull();
      expect(screen.queryByRole("link", { name: "Watch" })).toBeNull();
    });

    it("is on a live turn once its first subagent frame lands", () => {
      const turn = { key: 1, startedMs: 2_000, session: "c1", prompt: "look into bikes",
                     output: "", trace: [], state: "running", approvals: [], traceId: "t-live",
                     steps: [] } as unknown as Turn;
      const sink = {
        patch: () => {}, trace: () => {}, addThinking: () => {}, addCost: () => {},
        rememberTrace: () => {}, addStream: () => {}, addUse: () => {}, addStep: () => {},
        addSubagent: (frame) => { turn.subagents = [...(turn.subagents || []), frame]; },
      } as FrameSink;
      applyFrame("subagent", { subagent: "t-kid", title: "bike name", status: "queued",
                               model: "stub-small", why: "effort=light → background models" }, sink);
      expect(turn.subagents).toEqual([{ subagent: "t-kid", title: "bike name", status: "queued",
                                        model: "stub-small",
                                        why: "effort=light → background models" }]);
      thread([], [turn]);
      expect(screen.getByTestId("helpers")).toBeTruthy();
      expect(screen.queryByTestId("watch-toggle")).toBeNull();
    });
  });

  describe("a spawn step in a reopened trace", () => {
    it("lists each task it started as a row of its own nested under it, which opens that task's run page", async () => {
      const { default: TimelineBody } = await import("../src/surfaces/chat/TimelineBody");
      const task = (trace_id: string, title: string, status: string) => ({ trace_id, title, status, effort: "light", model: "stub-small", why: null });
      render(
        <MemoryRouter>
          <TimelineBody traceId="t-parent" live={false} steps={[
            { seq: 0, kind: "prompt", ts: 1, text: "look into bikes" },
            { seq: 1, kind: "tool_call", ts: 2, span_id: "call-a", parent_id: null, tool: "spawn",
              input: null, says: "", outcome: "ran", allowed: null, status: "ok", latency_ms: 3, step: 1,
              subagents: [task("t-kid", "bike name", "running"), task("t-kid2", "tyre prices", "ok")] },
            { seq: 2, kind: "answer", ts: 3, status: "ok" },
          ]} />
        </MemoryRouter>);
      const spawn = document.querySelector('[data-kind="tool_call"]')!;
      const nested = screen.getByTestId("step-children");
      expect(spawn.nextElementSibling, "the tasks come right under their spawn, before the steps after it").toBe(nested);
      const rows = within(nested).getAllByRole("link");
      expect(rows.map((row) => [row.textContent, row.getAttribute("href")])).toEqual([
        ["task ·bike nameworkingits run →", "/chat/run/t-kid"],
        ["task ·tyre pricesdoneits run →", "/chat/run/t-kid2"],
      ]);
      expect(within(spawn as HTMLElement).queryByRole("link"), "the spawn's own row only names the call").toBeNull();
    });
  });
});
