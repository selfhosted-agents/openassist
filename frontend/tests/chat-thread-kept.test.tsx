/* A CHAT THIS TAB JUST MADE KEEPS ONE THREAD WHILE ITS READS COME AND GO. Until the stored conversation is read back, the page draws the live turns;
 * once it is, the same thread goes on drawing them. Were the two another element each, every read the run's end starts would put a new thread in
 * place of the one on screen, and the reader's scroll, an open source and an open Details would go with it. */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), stream: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  api: mocks.api,
  stream: mocks.stream,
}));

import Chat from "../src/surfaces/chat/Chat";
import { TurnProvider } from "../src/kernel/lib/TurnStore";

class Watcher { observe() {} disconnect() {} unobserve() {} }

/** The reads of the new conversation, held until the test answers them; once it has, a read is answered at once. */
let held: (() => void)[];
let answered: boolean;
const answer = () => { answered = true; held.splice(0).forEach((go) => go()); };
beforeEach(() => {
  held = [];
  answered = false;
  vi.stubGlobal("ResizeObserver", Watcher);
  mocks.api.mockReset();
  mocks.stream.mockReset();
  const stored = { id: "fresh", title: "fresh", tree: [], head_id: null, cost: {}, updated_ms: Date.now(), mode: "accept_edits",
    messages: [{ id: 1, seq: 1, role: "user", content: "tidy the notes" }, { id: 2, seq: 2, role: "assistant", content: "done", status: "ok" }] };
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path === "/settings") return Promise.resolve({ settings: [] });
    if (path === "/sessions" && init?.method === "POST") return Promise.resolve({ id: "fresh" });
    if (path.startsWith("/sessions?")) return Promise.resolve([]);
    if (path.startsWith("/sessions/fresh")) return answered ? Promise.resolve(stored) : new Promise((resolve) => { held.push(() => resolve(stored)); });
    return Promise.resolve({});
  });
  mocks.stream.mockImplementation((_p: string, _b: unknown, onFrame: (n: string, p: unknown) => void) => {
    onFrame("accepted", { trace_id: "t1", message_id: 1 });
    onFrame("done", { status: "ok", output: "done", cost: 0 });
    return Promise.resolve();
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("a chat made here", () => {
  it("draws its live turns while the stored conversation is read, and keeps the same thread when the read lands", async () => {
    render(
      <TurnProvider>
        <MemoryRouter initialEntries={["/chat/new"]}>
          <Routes><Route path="/chat/*" element={<Chat />} /></Routes>
        </MemoryRouter>
      </TurnProvider>);
    const box = await screen.findByRole("textbox", { name: "message" });
    fireEvent.change(box, { target: { value: "tidy the notes" } });
    fireEvent.keyDown(box, { key: "Enter" });

    const drawn = await screen.findByRole("log", { name: "conversation" });
    await waitFor(() => expect(mocks.api.mock.calls.some(([path]) => String(path).startsWith("/sessions/fresh"))).toBe(true));
    answer();
    await screen.findByRole("heading", { level: 1, name: "fresh" });
    expect(drawn.isConnected).toBe(true);
    expect(screen.getByRole("log", { name: "conversation" })).toBe(drawn);
  });
});
