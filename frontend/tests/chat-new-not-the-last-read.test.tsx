/* A NEW CHAT IS NOT THE CONVERSATION JUST LEFT. The page keeps its last read while the next one is on its way, and a blank chat took that read as
 * its own: a run still going in the conversation left was adopted onto the chat not yet made, which held its box, so the first message typed
 * there went back into the box unsent. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), follow: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));
vi.mock("../src/kernel/lib/runfollow", async (real) => ({ ...(await real<Record<string, unknown>>()), followRun: mocks.follow }));

import { TurnProvider } from "../src/kernel/lib/TurnStore";
import Chat from "../src/surfaces/chat/Chat";

class Watcher { observe() {} disconnect() {} unobserve() {} }

const RUNNING = { id: "s1", title: "Fridge", tree: [], head_id: 1, cost: {}, updated_ms: Date.now(),
  messages: [{ id: 1, seq: 1, role: "user", content: "Explain how a refrigerator works" }], live: { state: "running", trace_id: "t-run" } };

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", Watcher);
  localStorage.clear();
  mocks.api.mockReset();
  mocks.follow.mockReset();
  // The run could not be rejoined: the page lets go of it, and a later read that still names it may adopt it again.
  mocks.follow.mockResolvedValue(false);
  mocks.api.mockImplementation((path: string) => {
    if (path === "/sessions/s1") return Promise.resolve(RUNNING);
    if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: "stub-large" });
    if (path.startsWith("/sessions?") || path.startsWith("/approvals")) return Promise.resolve([]);
    return Promise.resolve({});
  });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function NewChat() {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate("/chat/new")}>go to a new chat</button>;
}

describe("a new chat opened from a conversation whose run is going", () => {
  it("adopts no run of the conversation left, and its box sends", async () => {
    render(
      <TurnProvider>
        <MemoryRouter initialEntries={["/chat/s1"]}>
          <Routes><Route path="/chat/*" element={<><Chat /><NewChat /></>} /></Routes>
        </MemoryRouter>
      </TurnProvider>);
    await waitFor(() => expect(mocks.follow).toHaveBeenCalledTimes(1));
    await screen.findByRole("button", { name: "send" });

    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "go to a new chat" })); });
    await screen.findByText("Nothing said yet.");
    expect(mocks.follow).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "stop this run" })).toBeNull();
    expect(screen.getByRole("button", { name: "send" })).toBeTruthy();
  });
});
