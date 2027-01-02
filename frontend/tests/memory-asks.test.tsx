/* Under an answer, what the owner's question asked of memory that is theirs to do: "tidy my memory" gets Tidy memory now right
 * there, which says in a line what it changed and takes it all back with one Undo; a fact saved when the question named MEMORY.md says MEMORY.md is the
 * owner's to edit and offers Add to MEMORY.md, which pins the saved line on the tap. Neither shows for words that ask neither. */
import { cleanup, fireEvent, render, screen, waitFor, act, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { asksToTidy, MemoryAsks, namesMemoryMd } from "../src/surfaces/chat/MemoryAsks";
import { MemorySavedProvider } from "../src/surfaces/chat/MemorySaved";
import type { MemoryChange } from "../src/contract/wire";
import { ApiError } from "../src/kernel/lib/api";
import { POLL_MS, TidyNow, took } from "../src/kernel/ui/TidyNow";
import Memory from "../src/surfaces/memory/Memory";

const mocks = vi.hoisted(() => ({ api: vi.fn(), rev: { n: 0 } }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({ ...(await real<Record<string, unknown>>()), useRevision: () => String(mocks.rev.n) }));

type Init = { method?: string; body?: unknown };

const row = (extra: Partial<MemoryChange>): MemoryChange => ({
  when: 5_000, what: "Kept 1 new thing about you", run: "t-1", status: "ok", decisions: [], by: "assistant",
  removed: [], added: ["Quokkas are known for their smiling faces."], revertible: true, reverted: false, ...extra,
});

function serve(answers: (path: string, init?: Init) => unknown) {
  mocks.api.mockImplementation((path: string, init?: Init) => {
    const got = answers(path, init);
    return got === undefined ? Promise.reject(new Error(`unexpected call: ${init?.method ?? "GET"} ${path}`)) : Promise.resolve(got);
  });
}
const draw = (asked: string, traceId = "t-1") =>
  render(<MemoryRouter><MemorySavedProvider settled={1}><MemoryAsks asked={asked} traceId={traceId} /></MemorySavedProvider></MemoryRouter>);
afterEach(() => { cleanup(); mocks.api.mockReset(); mocks.rev.n = 0; });

describe("the words", () => {
  it("are read as the console reads them", () => {
    expect(asksToTidy("My memory feels messy, there are lots of duplicates in there. Can you tidy up my memory?")).toBe(true);
    expect(asksToTidy("dedupe my memories")).toBe(true);
    expect(asksToTidy("clean up my memory card")).toBe(false);
    expect(namesMemoryMd("Read the page and save one interesting fact from it to my MEMORY.md.")).toBe(true);
    expect(namesMemoryMd("What is in my MEMORY.md?")).toBe(false);
  });
});

describe("tidy my memory", () => {
  it("offers Tidy memory now under the answer, shows the plan, makes it on Tidy up, says what changed and takes it back with one Undo", async () => {
    const reverted: string[] = [];
    serve((path, init) => {
      if (path.startsWith("/memory/changes?")) return [row({ run: "c-9", by: "curator", what: "Merged 2 claims into one", when: 9_000, removed: ["a", "a again"], added: ["a"] })];
      if (path === "/memory/curate" && init?.method === "POST") {
        return (init.body as { plan?: string })?.plan === "p-7" ? { ran: true, trace_id: "c-9", at: 8_000, status: "ok" }
          : { preview: true, plan: "p-7", status: "ok", decisions: [{ claim: "a", decision: "consolidated" }] };
      }
      if (path.startsWith("/memory/changes/summary?since=8000")) return { changes: 1 };
      if (path.startsWith("/memory/changes/") && init?.method === "POST") { reverted.push(path); return { undone: [] }; }
      return undefined;
    });
    draw("Can you tidy up my memory?");
    expect(screen.getByTestId("tidy-here").textContent).toMatch(/Tidying memory is yours to start, here or on the Memory page/);
    fireEvent.click(screen.getByRole("button", { name: "Tidy memory now" }));
    expect((await screen.findByTestId("tidy-line")).textContent).toBe("Merge: a");
    fireEvent.click(screen.getByRole("button", { name: "Tidy up" }));
    expect((await screen.findByTestId("tidy-what")).textContent).toBe(" Merged 2 claims into one.");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await screen.findByText("Taken back.");
    expect(reverted).toEqual(["/memory/changes/c-9/revert"]);
  });

  it("is not offered for words that ask no tidy-up", () => {
    serve((path) => (path.startsWith("/memory/changes?") ? [] : undefined));
    draw("clean up my memory card please");
    expect(screen.queryByTestId("tidy-here")).toBeNull();
  });
});

describe("save it to MEMORY.md", () => {
  const ASKED = "Read the page and save one interesting fact from it to my MEMORY.md.";
  const SAVED = "Quokkas are known for their smiling faces.";

  it("says MEMORY.md is the owner's, and Add to MEMORY.md pins the saved line on the tap, with an Undo", async () => {
    const calls: string[] = [];
    serve((path, init) => {
      calls.push(`${init?.method ?? "GET"} ${path}`);
      if (path.startsWith("/memory/changes?")) return [row({ run: "t-1" })];
      if (path.startsWith("/memory/claims?")) return { claims: [{ id: "d4", text: SAVED, kind: "day" }, { id: "x1", text: "Quokkas live on Rottnest.", kind: "day" }], next: null };
      if (path === "/memory/claims/d4/pin" && init?.method === "POST") return { claim: { id: "p1" }, trace_id: "pin-1" };
      if (path === "/memory/changes/pin-1/revert" && init?.method === "POST") return { undone: [] };
      return undefined;
    });
    draw(ASKED);
    const line = await screen.findByTestId("memory-head");
    expect(line.textContent).toMatch(/^MEMORY\.md is yours to edit on the Memory page, so this was saved to your notes\. Add to MEMORY\.md$/);
    fireEvent.click(screen.getByRole("button", { name: "Add to MEMORY.md" }));
    await waitFor(() => expect(screen.getByTestId("memory-head").textContent).toMatch(/Added to MEMORY\.md\. Undo$/));
    expect(calls).toContain("POST /memory/claims/d4/pin");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await screen.findByText("Taken back out of MEMORY.md.");
  });

  it("is not offered when the question did not name MEMORY.md, or nothing was saved", async () => {
    serve((path) => (path.startsWith("/memory/changes?") ? [row({ run: "t-1" })] : undefined));
    draw("Read the page and save one interesting fact from it.");
    await waitFor(() => expect(mocks.api).toHaveBeenCalled());
    expect(screen.queryByTestId("memory-head")).toBeNull();
    cleanup();
    draw(ASKED, "t-none");
    await waitFor(() => expect(mocks.api).toHaveBeenCalled());
    expect(screen.queryByTestId("memory-head")).toBeNull();
  });
});

describe("new controls", () => {
  type Init = { method?: string; body?: unknown };
  type Answer = unknown | ((init?: Init) => unknown);

  function world(answers: Record<string, Answer>) {
    mocks.api.mockImplementation((p: string, init?: Init) => {
      const key = `${init?.method ?? "GET"} ${p}`;
      const got = key in answers ? answers[key] : key === "GET /memory/totals" ? { claims: 0, held: 0 } : key === "GET /memory/areas" ? { areas: [] } : undefined;
      if (got === undefined) return Promise.reject(new Error(`unexpected call ${key}`));
      const value = typeof got === "function" ? (got as (i?: Init) => unknown)(init) : got;
      return value instanceof Error ? Promise.reject(value) : Promise.resolve(value);
    });
  }
  const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/memory/*" element={<Memory />} /></Routes></MemoryRouter>);
  afterEach(() => { cleanup(); mocks.api.mockReset(); mocks.rev.n = 0; });

  const PERSONA = { name: "Ada", you: "", tone: "", rules: "", text: "", tokens: 1, sha256: "s", assembled: "You are Ada.", bytes_used: 1, bytes_budget: 1500, cut: false };

  describe("Tidy memory now", () => {
    it("shows what it would do and changes nothing until Tidy up, then says what changed with History one tap away", async () => {
      const posts: unknown[] = [];
      const PLAN = { preview: true, plan: "p-1", status: "ok", what: "preview", decisions: [
        { claim: "I keep a diary", decision: "promoted" }, { claim: "Replies stay short.", decision: "struck" },
        { claim: "My warranty number is X7731904", decision: "pending-head" },
        { claim: "The lake opens in May", decision: "pending-head", outside: true }, { claim: "said already", decision: "echo" }] };
      world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] },
              "POST /memory/curate": (i?: Init) => { posts.push(i?.body); return (i?.body as { plan?: string })?.plan
                ? { ran: true, trace_id: "c-1", at: 5, status: "ok" } : PLAN; },
              "GET /memory/changes/summary?since=5": { changes: 3 }, "GET /memory/changes?limit=20": [] });
      at("/memory/persona");
      fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
      expect((await screen.findByTestId("tidy-plan")).textContent).toMatch(/^The tidy-up would keep 1, forget 1, hold 1 for you and leave out 1 read from outside\./);
      expect(screen.getAllByTestId("tidy-line").map((l) => l.textContent)).toEqual(
        ["Keep: I keep a diary", "Forget: Replies stay short.", "Hold for you: My warranty number is X7731904", "Leave out: The lake opens in May"]);
      expect(posts).toEqual([{ preview: true }]);
      expect((screen.getByRole("button", { name: "Tidy memory now" }) as HTMLButtonElement).disabled).toBe(true);
      fireEvent.click(screen.getByRole("button", { name: "Tidy up" }));
      await waitFor(() => expect(screen.getByText(/Tidy-up finished\. 3 changes\./)).toBeTruthy());
      expect(posts).toEqual([{ preview: true }, { plan: "p-1" }]);
      expect(screen.getByRole("link", { name: "See what changed" }).getAttribute("href")).toBe("/memory/changes");
      expect((screen.getByRole("button", { name: "Tidy memory now" }) as HTMLButtonElement).disabled).toBe(false);
    });

    it("keeps its status out of the row while it has nothing to say, so the gap does not push the button in from a phone's edge", () => {
      render(<MemoryRouter><TidyNow changed={() => undefined} /></MemoryRouter>);
      const status = screen.getByRole("status");
      expect(status.textContent).toBe("");
      expect(status.className).toContain("empty:absolute");
    });

    it("says which notes it read when nothing needs tidying, so nothing is read as nothing anywhere", async () => {
      const now = new Date();
      const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
      let answer: unknown = { preview: true, plan: "p-0", day: today, status: "ok", decisions: [] };
      world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] }, "POST /memory/curate": () => answer });
      at("/memory/persona");
      fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
      expect((await screen.findByRole("status")).textContent).toBe("Nothing needs tidying in today's notes.");
      cleanup();
      answer = { preview: true, plan: "p-0", day: "", status: "ok", decisions: [] };
      at("/memory/persona");
      fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
      expect((await screen.findByRole("status")).textContent).toBe("Nothing needs tidying in the notes.");
    });

    it("lists every line, calls a reworded one reworded, and tells a fact kept in two places once", async () => {
      const decisions = [...Array.from({ length: 9 }, (_, i) => ({ claim: `Fact ${i}`, decision: "area-file" })),
        { claim: "Wren comes in April", decision: "area-rewrite" }, { claim: "Ana has a bike", decision: "promoted" }, { claim: "Ana has a bike", decision: "person-file" }];
      world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] }, "POST /memory/curate": { preview: true, plan: "p-1", status: "ok", decisions } });
      at("/memory/persona");
      fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
      expect((await screen.findByTestId("tidy-plan")).textContent).toMatch(/^The tidy-up would keep 10 and reword 1\./);
      const lines = screen.getAllByTestId("tidy-line").map((l) => l.textContent);
      expect(lines).toHaveLength(11);
      expect(lines).toContain("Reword: Wren comes in April");
    });

    it("says how many facts are left for the next tidy-up, before and after", async () => {
      const decisions = [{ claim: "I keep a diary", decision: "promoted" }, { claim: "I row on Sundays", decision: "dropped-beyond-cap" }, { claim: "I own a kayak", decision: "dropped-beyond-cap" }];
      world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] },
              "POST /memory/curate": (i?: Init) => ((i?.body as { plan?: string })?.plan ? { ran: true, trace_id: "c-1", at: 5, status: "ok" } : { preview: true, plan: "p-1", status: "ok", decisions }),
              "GET /memory/changes/summary?since=5": { changes: 1 }, "GET /memory/changes?limit=20": [] });
      at("/memory/persona");
      fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
      expect((await screen.findByTestId("tidy-plan")).textContent).toContain("2 more facts are left for the next tidy-up.");
      fireEvent.click(screen.getByRole("button", { name: "Tidy up" }));
      await waitFor(() => expect(screen.getByText(/Tidy-up finished\. 1 change\. 2 more facts are left for the next tidy-up\./)).toBeTruthy());
    });

    it("Not now leaves memory as it was", async () => {
      const posts: unknown[] = [];
      world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] },
              "POST /memory/curate": (i?: Init) => { posts.push(i?.body); return { preview: true, plan: "p-2", status: "ok", decisions: [{ claim: "x", decision: "promoted" }] }; } });
      at("/memory/persona");
      fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
      fireEvent.click(await screen.findByRole("button", { name: "Not now" }));
      expect(screen.queryByTestId("tidy-plan")).toBeNull();
      expect(posts).toEqual([{ preview: true }]);
    });

    it("answers at once while the model reads for minutes, says for how long, and shows the plan when the job is done", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        let reads = 0;
        world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] },
                "POST /memory/curate": { job: "j-1", kind: "preview", running: true, elapsed_ms: 70_000 },
                "GET /memory/curate/jobs/j-1": () => (++reads < 2 ? { job: "j-1", running: true, elapsed_ms: 72_000 }
                  : { job: "j-1", running: false, preview: true, plan: "p-3", status: "ok", decisions: [{ claim: "I keep a diary", decision: "promoted" }] }) });
        at("/memory/persona");
        fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
        expect((await screen.findByText(/^Reading your notes… 1m 10s\./)).textContent).toMatch(/This can take a few minutes\.$/);
        await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
        expect(screen.queryByTestId("tidy-plan")).toBeNull();
        await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
        expect((await screen.findByTestId("tidy-line")).textContent).toBe("Keep: I keep a diary");
        expect(reads).toBe(2);
      } finally {
        vi.useRealTimers();
      }
    });

    it("waits out a preview still running when Tidy up is tapped, then makes the plan", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        const posts: unknown[] = [];
        let busy = 2;
        world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] },
                "POST /memory/curate": (i?: Init) => { posts.push(i?.body);
                  if (!(i?.body as { plan?: string })?.plan) return { preview: true, plan: "p-4", status: "ok", decisions: [{ claim: "I keep a diary", decision: "promoted" }] };
                  return busy-- > 0 ? new ApiError(409, "a tidy preview is still running: wait for it to finish.", "busy") : { ran: true, trace_id: "c-4", at: 7, status: "ok" }; },
                "GET /memory/changes/summary?since=7": { changes: 1 }, "GET /memory/changes?limit=20": [] });
        at("/memory/persona");
        fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
        fireEvent.click(await screen.findByRole("button", { name: "Tidy up" }));
        await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
        expect(screen.queryByText(/Tidy-up finished/)).toBeNull();
        expect(screen.queryByRole("alert")).toBeNull();
        await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
        await waitFor(() => expect(screen.getByText(/Tidy-up finished\. 1 change\./)).toBeTruthy());
        expect(posts).toEqual([{ preview: true }, { plan: "p-4" }, { plan: "p-4" }, { plan: "p-4" }]);
      } finally {
        vi.useRealTimers();
      }
    });

    it("says how long a step has run", () => {
      expect([took(0), took(12_400), took(70_000), took(3_600_000)]).toEqual(["0s", "12s", "1m 10s", "60m 0s"]);
    });

    it("says why it did not start", async () => {
      world({ "GET /memory/persona": PERSONA, "GET /settings": { settings: [] }, "POST /memory/curate": new ApiError(409, "curate is already running") });
      at("/memory/persona");
      fireEvent.click(await screen.findByRole("button", { name: "Tidy memory now" }));
      expect((await screen.findByText(/It did not start/)).textContent).toBe("It did not start: curate is already running");
    });
  });

  describe("the Notes tab", () => {
    const TREE = { root: "/m", notes: [{ path: "MEMORY.md", bytes: 10, modified_ms: 1 }, { path: "memory/2026-11-15.md", bytes: 5, modified_ms: 1 },
      { path: "memory/areas/health.md", bytes: 5, modified_ms: 1 }] };
    const NOTE = { path: "memory/2026-11-15.md", text: "- watered the ferns", sha256: "abc", claims: [] };

    it("lists the notes grouped as the folder is, marks a sealed area, and opens one read-only", async () => {
      world({ "GET /memory/notes": TREE, "GET /memory/areas": { areas: [{ name: "health", count: 1, sealed: true }] }, "GET /memory/notes/memory/2026-11-15.md": NOTE });
      at("/memory/notes");
      expect(await screen.findByRole("link", { name: "Notes" })).toBeTruthy();
      const areas = await screen.findByRole("region", { name: "Areas" });
      await waitFor(() => expect(within(areas).getByText("Sealed")).toBeTruthy());
      expect(screen.getByRole("region", { name: "Days" })).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: /memory\/2026-11-15\.md/ }));
      expect(await screen.findByText("- watered the ferns")).toBeTruthy();
      expect(screen.queryByRole("textbox", { name: /Edit/ })).toBeNull();
    });

    it("edits a note with the sha it was read at, and says a note that moved since", async () => {
      world({ "GET /memory/notes": TREE, "GET /memory/notes/memory/2026-11-15.md": NOTE, "PUT /memory/notes/memory/2026-11-15.md": new ApiError(409, "changed") });
      at("/memory/notes");
      fireEvent.click(await screen.findByRole("button", { name: /memory\/2026-11-15\.md/ }));
      fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
      fireEvent.change(screen.getByRole("textbox", { name: "Edit memory/2026-11-15.md" }), { target: { value: "- watered the herbs" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toContain("changed since you opened it");
      expect(mocks.api).toHaveBeenCalledWith("/memory/notes/memory/2026-11-15.md", { method: "PUT", body: { text: "- watered the herbs", expected_sha256: "abc" } });
    });

    it("deletes only after the confirm, naming the sha", async () => {
      world({ "GET /memory/notes": TREE, "GET /memory/notes/memory/2026-11-15.md": NOTE, "DELETE /memory/notes/memory/2026-11-15.md?sha=abc": { deleted: true } });
      at("/memory/notes");
      fireEvent.click(await screen.findByRole("button", { name: /memory\/2026-11-15\.md/ }));
      fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
      expect(mocks.api.mock.calls.some(([, i]) => i?.method === "DELETE")).toBe(false);
      fireEvent.click(screen.getByRole("button", { name: "Delete it" }));
      await act(async () => {});
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/memory/notes/memory/2026-11-15.md?sha=abc", { method: "DELETE" }));
    });
  });
});
