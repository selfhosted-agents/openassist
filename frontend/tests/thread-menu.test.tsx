/* THE HEAD'S ⋯ AND THE THREAD MENU IT OPENS: pin, move to a folder or a space, fork, rename and delete one conversation, each a real
 * route. The walls: a verb with nothing to act on is not drawn (no Fork before an answer); a failed write says so and leaves the sheet
 * open; delete is two steps; a space is said to be a label; the head shows the pin and the space beside the time.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ChatHead } from "../src/surfaces/chat/ChatHead";
import { STARTED_CLEAN } from "../src/kernel/lib/startClean";
import type { Thread } from "../src/surfaces/chat/ThreadMenu";
import { SaidToast } from "../src/kernel/shell/SaidToast";
import { unsay } from "../src/kernel/lib/said";

const THREAD: Thread = { id: "s1", title: "Backup retention fix", pinned: false, space: null, folder: null, forkAt: 7 };
const changed = vi.fn();

const Where = () => <p data-testid="where">{useLocation().pathname}</p>;
function head(thread: Thread | null = THREAD, extra: { spaceTitle?: string | null } = {}) {
  return render(
    <MemoryRouter initialEntries={["/chat/s1"]}>
      <ChatHead title={thread?.title || "Chat with OpenAssist"} time="Today, 09:58" trace="/chat/s1/trace" thread={thread}
        spaceTitle={extra.spaceTitle} onChanged={changed} />
      <Routes><Route path="*" element={<Where />} /></Routes>
      <SaidToast />
    </MemoryRouter>);
}
const open = async () => {
  fireEvent.click(screen.getByRole("button", { name: "More for this conversation" }));
  return screen.findByRole("dialog");
};

beforeEach(() => {
  changed.mockReset();
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/chat-folders" && !init?.method) return Promise.resolve([{ id: 4, name: "Home", conversations: 2 }]);
    if (path === "/chat-folders") return Promise.resolve({ id: 9, name: "Jobs", conversations: 0 });
    if (path === "/spaces") return Promise.resolve([{ name: "homelab", title: "Homelab", icon: "server", plugins: [], asks: [], memory: { area: "homelab" }, source: "x", installed_at: 1 }]);
    if (path === "/ui/layout") return Promise.resolve({});
    if (path.endsWith("/fork")) return Promise.resolve({ id: "s2", title: "Fork of Backup retention fix" });
    return Promise.resolve({});
  });
});
afterEach(() => { cleanup(); unsay(); });

describe("the head has no Watch and no Trace link", () => {
  it("draws neither, for a chat with children or without: the helpers are rows in the conversation, and the trace is Advanced's", () => {
    render(<MemoryRouter initialEntries={["/chat/s1"]}><ChatHead title="Backup retention fix" time="Today, 09:58" thread={THREAD} /></MemoryRouter>);
    expect(screen.queryByTestId("head-watch")).toBeNull();
    expect(screen.queryByRole("link", { name: /Watch|Trace/ })).toBeNull();
  });
});

describe("the head", () => {
  it("offers a chat in no space a way into one, straight to the list of spaces", async () => {
    head();
    fireEvent.click(screen.getByRole("button", { name: "Add to a space" }));
    fireEvent.click(await screen.findByRole("button", { name: "Homelab" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { space: "homelab" } }));
    cleanup();
    head({ ...THREAD, space: "homelab" }, { spaceTitle: "Homelab" });
    expect(screen.queryByRole("button", { name: "Add to a space" }), "a chat in a space says its space").toBeNull();
  });

  it("says the space before the time, marks a pinned conversation, and offers ⋯ only for one that exists", () => {
    head({ ...THREAD, pinned: true }, { spaceTitle: "Homelab" });
    expect(screen.getByText("Homelab · Today, 09:58")).toBeTruthy();
    expect(screen.getByTitle("Pinned")).toBeTruthy();
    cleanup();
    head(null);
    expect(screen.queryByRole("button", { name: "More for this conversation" })).toBeNull();
  });
});

describe("the thread menu", () => {
  it("lists the verbs the prototype draws, Fork only once there is an answer to fork at", async () => {
    head();
    const menu = await open();
    expect(within(menu).getAllByRole("button").map((b) => b.textContent).filter((t) => !/^(Close|Back)/.test(t ?? ""))).toEqual([
      "Pin", "Move to folder", "Add to a space", "Fork from the last answer", "Track as a goal on Today", "Rename", "Start clean drops what it read", "Delete"]);
    cleanup();
    head({ ...THREAD, forkAt: null });
    expect(within(await open()).queryByText("Fork")).toBeNull();
  });

  it("starts the chat clean with one POST, tells the head to read again, and says memory is untouched", async () => {
    head();
    mocks.api.mockResolvedValue({ session: "s1", clean: true });
    fireEvent.click(within(await open()).getByRole("button", { name: /^Start clean/ }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/start-clean", { method: "POST" }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(await screen.findByRole("status")).toBeTruthy();
    expect(document.body.textContent).toContain("memory is untouched");
    expect(screen.getByRole("status").textContent).toBe(STARTED_CLEAN);          // the words Advanced's row says when it is done: one act is not two wordings
  });

  it("pins and unpins with one PATCH, then tells the head to read again and closes", async () => {
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: "Pin" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { pinned: true } }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    cleanup();
    head({ ...THREAD, pinned: true });
    fireEvent.click(within(await open()).getByRole("button", { name: "Unpin" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { pinned: false } }));
  });

  it("moves to a folder, takes it out of one, and makes a new folder and moves it there", async () => {
    head({ ...THREAD, folder: 3 });
    fireEvent.click(within(await open()).getByRole("button", { name: "Move to folder" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Home/ }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { folder_id: 4 } }));
    cleanup();
    head({ ...THREAD, folder: 4 });
    fireEvent.click(within(await open()).getByRole("button", { name: "Move to folder" }));
    fireEvent.click(await screen.findByRole("button", { name: "No folder" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { folder_id: null } }));
    cleanup();
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: "Move to folder" }));
    fireEvent.change(await screen.findByRole("textbox", { name: "a new folder's name" }), { target: { value: "Jobs" } });
    fireEvent.click(screen.getByRole("button", { name: "Make and move" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/chat-folders", { method: "POST", body: { name: "Jobs" } }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { folder_id: 9 } }));
  });

  it("adds a chat to a space, says what a space changes, moves it, and takes it out of one", async () => {
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: "Add to a space" }));
    expect(await screen.findByText(/uses its space's connectors without asking; another space's connector asks first/)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Homelab" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { space: "homelab" } }));
    cleanup();
    head({ ...THREAD, space: "homelab" });
    fireEvent.click(within(await open()).getByRole("button", { name: "Move to space" }));
    fireEvent.click(await screen.findByRole("button", { name: "No space" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { space: null } }));
  });

  it("makes a goal of the conversation on one tap, and says where it is", async () => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/goals" ? { id: "g1", title: "Backup retention fix" } : {}));
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: /Track as a goal/ }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/goals", { method: "POST", body: { title: "Backup retention fix", session_id: "s1" } }));
    expect(await screen.findByText("It is a goal now, on Today.")).toBeTruthy();
    expect(changed).toHaveBeenCalled();
  });

  it("offers to finish or drop the goal a conversation already is, and not to make a second", async () => {
    head({ ...THREAD, goal: { id: "g1", title: "Fix backup retention" } });
    const menu = await open();
    expect(within(menu).queryByRole("button", { name: /Track as a goal/ })).toBeNull();
    fireEvent.click(within(menu).getByRole("button", { name: /Mark the goal done/ }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/goals/g1/finish", { method: "POST", body: { how: "done" } }));
    expect(await screen.findByText("Marked done. It is off Today.")).toBeTruthy();
  });

  it("says a goal that could not be made", async () => {
    mocks.api.mockImplementation((path: string) => (path === "/goals" ? Promise.reject(new Error("the goals could not be written")) : Promise.resolve({})));
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: /Track as a goal/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("It was not made a goal: the goals could not be written");
  });

  it("forks at the last answer and opens the new conversation", async () => {
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: /^Fork/ }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1/fork", { method: "POST", body: { message_id: 7 } }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/s2"));
  });

  it("says why a fork was not made and stays open", async () => {
    mocks.api.mockImplementation((path: string) => (path.endsWith("/fork") ? Promise.reject(new Error("the sentinel did not carry this conversation's posture")) : Promise.resolve([])));
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: /^Fork/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/It was not forked: the sentinel did not carry/);
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/chat/s1");
  });

  it("deletes in two steps and goes back to the list", async () => {
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: "Delete" }));
    expect(mocks.api).not.toHaveBeenCalledWith("/sessions/s1", expect.objectContaining({ method: "DELETE" }));
    expect(await screen.findByText(/Delete “Backup retention fix”\?/)).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]!);
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "DELETE" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat"));
    /* The toast belongs to the shell, so it survives the page the press left. */
    expect((await screen.findByTestId("said-toast")).textContent).toBe("Chat deleted.");
  });

  it("does not say Chat deleted. when the delete failed", async () => {
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => (init?.method === "DELETE" ? Promise.reject(new Error("the sentinel did not carry it")) : Promise.resolve({})));
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]!);
    expect((await screen.findByRole("alert")).textContent).toMatch(/It was not deleted/);
    expect(screen.queryByTestId("said-toast")).toBeNull();
  });

  it("renames in the head: Rename closes the sheet and turns the title into a field", async () => {
    head();
    fireEvent.click(within(await open()).getByRole("button", { name: "Rename" }));
    const field = await screen.findByRole("textbox", { name: "conversation title" });
    fireEvent.change(field, { target: { value: "Retention" } });
    fireEvent.keyDown(field, { key: "Enter" });
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/sessions/s1", { method: "PATCH", body: { title: "Retention" } }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
  });
});
