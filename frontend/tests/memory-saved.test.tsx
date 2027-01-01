/* "Saved to memory: “…” · Undo" under a reply: found by the reply's trace id among `GET /memory/changes`, shown whenever that run put something in, saying what, and
 * the tap reverts it. One that can no longer be undone on its own still shows, with the way to Memory's Changes. A reply that saved nothing has no chip, and nothing here
 * says anything was replaced (that is the overnight tidy-up's act). */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useRevision: () => "",
}));

import { ApiError } from "../src/kernel/lib/api";
import { MemorySaved, MemorySavedProvider } from "../src/surfaces/chat/MemorySaved";
import { NoToolRan } from "../src/surfaces/chat/NoToolRan";
import { Thread } from "../src/surfaces/chat/Thread";

import type { MemoryChange } from "../src/contract/wire";
import type { Message, Turn } from "../src/kernel/lib/turntypes";

class Watcher {
  observe() {}
  disconnect() {}
  unobserve() {}
}

function change(extra: Partial<MemoryChange>): MemoryChange {
  return {
    when: 1_000, what: "Kept 1 new thing about you", run: "t-1", status: "ok", decisions: [], by: "assistant",
    removed: [], added: ["Prefers 2026 files"], revertible: true, reverted: false, ...extra,
  };
}

function serve(rows: MemoryChange[], revert: () => Promise<unknown> = () => Promise.resolve({ trace_id: "t-1", undone: [] })) {
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path.startsWith("/memory/changes?")) return Promise.resolve(rows);
    if (path.startsWith("/memory/changes/") && init?.method === "POST") return revert();
    if (path === "/approvals") return Promise.resolve([]);
    if (path.startsWith("/approvals?")) return Promise.resolve({ items: [], total: 0 });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    return Promise.reject(new Error(`unexpected call: ${path}`));
  });
}

function draw(traceId: string) {
  return render(<MemoryRouter><MemorySavedProvider settled={1}><MemorySaved traceId={traceId} /></MemorySavedProvider></MemoryRouter>);
}

beforeEach(() => { vi.stubGlobal("ResizeObserver", Watcher); mocks.api.mockReset(); });

describe("Saved to memory", () => {
  it("shows under the reply whose run put something in, saying what it kept", async () => {
    serve([change({ run: "t-1" }), change({ run: "t-other", added: ["x"] })]);
    draw("t-1");

    const chip = await screen.findByTestId("memory-saved");
    expect(chip.textContent).toBe("Saved to memory: “Prefers 2026 files” · Undo");
    expect(chip.getAttribute("title")).toBe("Prefers 2026 files");
    expect(chip.textContent).not.toMatch(/replace/i);
  });

  it("still says what was kept once it cannot be undone on its own, with the way to Memory, and says a write taken back as that", async () => {
    const long = `Counted the build log: ${"lint passed; ".repeat(12)}`;
    serve([change({ run: "t-stuck", revertible: false, added: [long, "a second claim"] }), change({ run: "t-back", reverted: true })]);
    draw("t-stuck");

    const chip = await screen.findByTestId("memory-saved");
    expect(screen.getByTestId("memory-saved-what").textContent).toMatch(/^“Counted the build log: lint passed; .{40,}…” and 1 more$/);
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    const way = screen.getByRole("link", { name: "Change it in Memory" });
    expect(way.getAttribute("href")).toBe("/memory/changes");
    expect(way.getAttribute("title")).toBe("A later change touched the same note, so this one cannot be taken back on its own.");
    expect(chip.getAttribute("title")).toBe(`${long}\na second claim`);

    cleanup();
    draw("t-back");
    expect((await screen.findByTestId("memory-undone")).textContent).toBe("Saved to memory, then taken back.");
    expect(screen.queryByTestId("memory-saved")).toBeNull();
  });

  it("hides when the reply saved nothing: no row for its run, or a row that changed no claim", async () => {
    serve([change({ run: "t-gone", added: [], removed: [] })]);

    for (const run of ["t-none", "t-gone"]) {
      const { unmount } = draw(run);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/memory/changes?limit=50"));
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });     // the rows have been read and drawn from
      expect(screen.queryByTestId("memory-saved")).toBeNull();
      unmount();
      mocks.api.mockClear();
    }
  });

  it("draws nothing, and does not break the thread, when the read answers something that is not a list", async () => {
    mocks.api.mockImplementation(() => Promise.resolve({ not: "a list" }));
    draw("t-1");

    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(screen.queryByTestId("memory-saved")).toBeNull();
  });

  it("draws no chip, and does not break the thread, for a row whose `added` is not a list", async () => {
    serve([{ ...change({ run: "t-1" }), added: null } as unknown as MemoryChange, { ...change({ run: "t-2" }), added: "one thing" } as unknown as MemoryChange]);

    for (const run of ["t-1", "t-2"]) {
      // The thread is a sibling of the chip: a chip that throws unmounts it (nothing catches), so it must still be there.
      const { unmount } = render(<MemorySavedProvider settled={1}><p data-testid="thread" /><MemorySaved traceId={run} /></MemorySavedProvider>);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/memory/changes?limit=50"));
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
      expect(screen.getByTestId("thread")).toBeTruthy();
      expect(screen.queryByTestId("memory-saved")).toBeNull();
      unmount();
      mocks.api.mockClear();
    }
  });

  it("is undone with one tap on the run's revert, and says it was taken back", async () => {
    const revert = vi.fn(() => Promise.resolve({ trace_id: "t-1", undone: [] }));
    serve([change({ run: "t-1" })], revert);
    draw("t-1");

    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));

    await waitFor(() => expect(screen.getByTestId("memory-undone").textContent).toBe("Taken back out of memory."));
    expect(revert).toHaveBeenCalledTimes(1);
    expect(mocks.api).toHaveBeenCalledWith("/memory/changes/t-1/revert", { method: "POST" });
    expect(screen.queryByTestId("memory-saved")).toBeNull();
  });

  it("says why when a later change touched the same note, and keeps the chip", async () => {
    serve([change({ run: "t-1" })], () => Promise.reject(new ApiError(409, "conflict")));
    draw("t-1");

    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));

    expect((await screen.findByRole("alert")).textContent).toBe("A later change touched the same note, so this one cannot be taken back on its own.");
    expect(screen.getByTestId("memory-saved")).toBeTruthy();
  });

  it("sits under a stored assistant reply in the thread, by the row's trace id, and not under a failed one", async () => {
    serve([change({ run: "t-ok" }), change({ run: "t-bad" })]);
    const messages = [
      { id: 1, seq: 1, role: "user", content: "remember 2026", created_ms: 1 },
      { id: 2, seq: 2, role: "assistant", content: "noted", status: "ok", trace_id: "t-ok", created_ms: 2 },
      { id: 3, seq: 3, role: "assistant", content: "failed", status: "error", trace_id: "t-bad", created_ms: 3 },
    ] as Message[];

    render(
      <MemoryRouter>
        <MemorySavedProvider settled={0}>
          <Thread messages={messages} turns={[]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} />
        </MemorySavedProvider>
      </MemoryRouter>);

    await screen.findByTestId("memory-saved");
    expect(screen.getAllByTestId("memory-saved")).toHaveLength(1);
  });
});

describe("Forgot", () => {
  const forgot = (extra: Partial<MemoryChange> = {}) => change({ added: [], removed: ["I prefer short answers."], forgot: ["I prefer short answers."], by: "you", ...extra });
  const NOTHING = "Nothing matched; nothing was forgotten.";

  it("says what a forget took out, and one tap puts it back", async () => {
    const revert = vi.fn(() => Promise.resolve({ trace_id: "t-1", undone: [] }));
    serve([forgot()], revert);
    draw("t-1");

    expect((await screen.findByTestId("memory-forgot")).textContent).toBe("Forgot: “I prefer short answers.” · Undo");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(screen.getByTestId("memory-undone").textContent).toBe("Put back into memory."));
    expect(revert).toHaveBeenCalledTimes(1);
  });

  it("says a forget already undone as that, and links to Memory when it cannot be undone on its own", async () => {
    serve([forgot({ run: "t-back", reverted: true }), forgot({ run: "t-stuck", revertible: false })]);
    draw("t-back");
    expect((await screen.findByTestId("memory-undone")).textContent).toBe("Forgotten, then put back into memory.");
    cleanup();
    draw("t-stuck");
    await screen.findByTestId("memory-forgot");
    expect(screen.getByRole("link", { name: "Change it in Memory" })).toBeTruthy();
  });

  it("says both when the turn forgot one line and saved another, and the one tap says it takes back both", async () => {
    serve([forgot({ added: ["Prefers 2026 files"] })]);
    draw("t-1");

    expect((await screen.findByTestId("memory-forgot")).textContent).toBe("Forgot: “I prefer short answers.” · Saved to memory: “Prefers 2026 files” · Undo both");
    fireEvent.click(screen.getByRole("button", { name: "Undo both" }));
    await waitFor(() => expect(screen.getByTestId("memory-undone").textContent).toBe("Both taken back: what was forgotten is in memory again, and what was saved is out."));
    cleanup();
    serve([forgot({ added: ["Prefers 2026 files"], reverted: true })]);
    draw("t-1");
    expect((await screen.findByTestId("memory-undone")).textContent).toBe("Forgot one thing and saved another, then both were taken back.");
  });

  it("reads an edit of memory the owner approved as saved, not forgotten, though the row is theirs", async () => {
    serve([change({ by: "you", removed: ["The NAS is called wrenlow"], added: ["The NAS is called robin"], forgot: [] })]);
    draw("t-1");
    expect((await screen.findByTestId("memory-saved")).textContent).toBe("Saved to memory: “The NAS is called robin” · Undo");
    expect(screen.queryByTestId("memory-forgot")).toBeNull();
  });

  const thread = (messages: Partial<Message>[], turns: Partial<Turn>[] = []) => render(
    <MemoryRouter>
      <MemorySavedProvider settled={0}>
        <Thread messages={messages as Message[]} turns={turns as Turn[]} busy={false} onRetry={() => {}} onPinnedChange={() => {}} pinned onSend={() => {}} />
      </MemorySavedProvider>
    </MemoryRouter>);
  const asked = { id: 1, seq: 1, role: "user", content: "Forget the boat", created_ms: 1 } as const;

  it.each(["ok", "cancelled", "error", "needs_approval"])("is drawn on a reload under a turn that ended %s: the strike came before the run", async (status) => {
    serve([forgot()]);
    thread([asked, { id: 2, seq: 2, role: "assistant", content: "Words.", status, trace_id: "t-1", created_ms: 2, did: [NOTHING] }]);
    expect((await screen.findByTestId("memory-forgot")).textContent).toBe("Forgot: “I prefer short answers.” · Undo");
    expect(screen.getByTestId("did").textContent).toBe(NOTHING);
  });

  it.each(["done", "stopped", "failed", "paused"] as const)("is drawn under a live turn that is %s, with what the run's record says", async (state) => {
    serve([forgot()]);
    thread([], [{ key: 1, prompt: "Forget the boat", output: "Words.", state, trace: [], steps: [], approvals: [], spent: 0, traceId: "t-1", did: [NOTHING] }]);
    expect((await screen.findByTestId("memory-forgot")).textContent).toBe("Forgot: “I prefer short answers.” · Undo");
    expect(screen.getByTestId("did").textContent).toBe(NOTHING);
  });

  it("keeps the line that says nothing was changed away from a reply that forgot something", async () => {
    serve([forgot()]);
    render(<MemorySavedProvider settled={1}><NoToolRan answer="I've removed that from memory." rows={[]} traceId="t-1" /><MemorySaved traceId="t-1" /></MemorySavedProvider>);
    await screen.findByTestId("memory-forgot");
    expect(screen.queryByTestId("no-tool-ran")).toBeNull();
  });
});

describe("beside the line that says no tool ran", () => {
  const CLAIM = "I saved that to /notes/plants.md for you.";
  const both = (traceId: string) => render(<MemorySavedProvider settled={1}><NoToolRan answer={CLAIM} rows={[]} traceId={traceId} /><MemorySaved traceId={traceId} /></MemorySavedProvider>);

  it("is not said under a reply that saved to memory, where the chip says it did", async () => {
    serve([change({ run: "t-1" })]);
    both("t-1");
    await screen.findByTestId("memory-saved");
    expect(screen.queryByTestId("no-tool-ran")).toBeNull();
  });

  it("is still said under a reply that saved nothing", async () => {
    serve([change({ run: "t-other" })]);
    both("t-1");
    expect(await screen.findByTestId("no-tool-ran")).toBeTruthy();
    expect(screen.queryByTestId("memory-saved")).toBeNull();
  });

  it("stays unsaid after the save is taken back, since a write did happen", async () => {
    serve([change({ run: "t-1", reverted: true })]);
    both("t-1");
    await waitFor(() => expect(mocks.api).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByTestId("no-tool-ran")).toBeNull());
  });
});
