/* The Chats pane beside the thread, as the prototype draws it: a head with New chat, a search and Recent | Spaces; the conversations
 * grouped Pinned, Folders and by age, each group foldable and the fold kept; the last line of each answer under its name; a fork under
 * its parent; the open one marked. There is no Topics segment.
 * The view declares the pane and the shell draws it (`kernel/shell/App.tsx`). */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import { VIEWS } from "../src/surfaces";
import { newFolderName } from "../src/surfaces/chat/ChatFolders";
import { SessionRail } from "../src/surfaces/chat/SessionRail";

const NOW = Date.now();
const DAY = 86_400_000;
let rows: Record<string, unknown>[];
let folders: { id: number; name: string; conversations: number }[];
let spaces: Record<string, unknown>[];

beforeEach(() => {
  localStorage.clear();
  rows = [
    { id: "a", title: "Morning triage", messages: 4, updated_ms: NOW, snippet: "Three mails need a reply." },
    { id: "b", title: "Backup retention fix", messages: 1, updated_ms: NOW - 30 * DAY, snippet: "Want the 7 daily version?" },
    { id: "c", title: "Empty one", messages: 0, updated_ms: NOW },
  ];
  folders = [];
  spaces = [];
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
    if (path === "/chat-folders" && init?.method === "POST") {
      const made = { id: 9, name: (init.body as { name: string }).name, conversations: 0 };
      folders = [...folders, made];
      return Promise.resolve(made);
    }
    if (path.startsWith("/chat-folders/") && init?.method === "PATCH") {
      const id = Number(path.split("/")[2]);
      folders = folders.map((f) => (f.id === id ? { ...f, name: (init.body as { name: string }).name } : f));
      return Promise.resolve({});
    }
    if (path === "/chat-folders") return Promise.resolve(folders);
    if (path.startsWith("/sessions?folder=")) return Promise.resolve(rows.filter((r) => r.folder_id === Number(/folder=(\d+)/.exec(path)![1])));
    if (path.startsWith("/sessions")) return Promise.resolve(rows);
    if (path === "/spaces") return Promise.resolve(spaces);
    return Promise.resolve({});
  });
});

const drawn = (path = "/chat/a") => render(<MemoryRouter initialEntries={[path]}><SessionRail /></MemoryRouter>);

describe("the open chat's row", () => {
  const scrolled = vi.fn();
  beforeEach(() => { scrolled.mockReset(); Element.prototype.scrollIntoView = scrolled; });
  afterEach(() => { delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView; });

  it("is brought into view in the list when the chat was opened by a link, so the list is not left at the old chats", async () => {
    drawn("/chat/b");
    await screen.findByRole("link", { name: /Backup retention fix/ });
    await waitFor(() => expect(scrolled).toHaveBeenCalledTimes(1));
    const [row] = scrolled.mock.contexts as HTMLElement[];
    expect(row!.getAttribute("aria-current")).toBe("page");
    expect(scrolled).toHaveBeenCalledWith({ block: "nearest" });
  });

  it("is not scrolled again when the list is read again, which would undo where the owner scrolled to", async () => {
    const view = drawn("/chat/b");
    await waitFor(() => expect(scrolled).toHaveBeenCalledTimes(1));
    view.rerender(<MemoryRouter initialEntries={["/chat/b"]}><SessionRail /></MemoryRouter>);
    await new Promise((r) => setTimeout(r, 30));
    expect(scrolled).toHaveBeenCalledTimes(1);
  });

  it("moves again to the next chat that is opened", async () => {
    const { Link, MemoryRouter: Router } = await import("react-router-dom");
    render(<Router initialEntries={["/chat/a"]}><Link to="/chat/b">go</Link><SessionRail /></Router>);
    await waitFor(() => expect(scrolled).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("link", { name: "go" }));
    await waitFor(() => expect(scrolled).toHaveBeenCalledTimes(2));
  });
});

describe("the Chats pane", () => {
  it("is the chat view's pane, held by the shell, and not drawn on a turn's trace or on Watch", () => {
    const pane = VIEWS.find((view) => view.id === "chat")?.pane;
    expect(pane).toEqual({ label: "Chats", list: "sessions", hideOn: ["^/chat/run(/|$)", "^/chat/[^/]+/(trace|watch)(/|$)"] });
    const hidden = (path: string) => pane!.hideOn!.some((source) => new RegExp(source).test(path));
    for (const path of ["/chat/run/t1", "/chat/s1/trace", "/chat/s1/watch", "/chat/s1/watch/k1"]) expect(hidden(path), path).toBe(true);
    for (const path of ["/chat", "/chat/s1", "/chat/running", "/chat/tracer/x"]) expect(hidden(path), path).toBe(false);
  });

  it("heads the list with Chats, New chat, a search and Recent | Spaces (no Topics)", async () => {
    drawn();
    expect(await screen.findByRole("heading", { level: 2, name: "Chats" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "New chat" })).toBeTruthy();
    expect((screen.getByRole("searchbox", { name: "Search chats" }) as HTMLInputElement).placeholder).toBe("Search all chats");
    const seg = screen.getByRole("group", { name: "Organize by" });
    expect(within(seg).getAllByRole("button").map((b) => b.textContent)).toEqual(["Recent", "Spaces"]);
    expect(within(seg).getByRole("button", { name: "Recent" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("lists each spoken conversation once with the last line of its answer, marks the open one, leaves out an empty one", async () => {
    drawn();
    const open = await screen.findByRole("link", { name: /Morning triage/ });
    expect(open.getAttribute("href")).toBe("/chat/a");
    expect(open.getAttribute("aria-current")).toBe("page");
    expect(within(open).getByText("Three mails need a reply.")).toBeTruthy();
    expect(within(open).queryByText(/turn/), "the snippet replaces the count of turns").toBeNull();
    const older = screen.getByRole("link", { name: /Backup retention fix/ });
    expect(older.getAttribute("aria-current")).toBeNull();
    expect(screen.queryByRole("link", { name: /Empty one/ })).toBeNull();
  });

  it("groups by age as the prototype names them, with no count on the heading, and a fold stays after the pane is drawn again", async () => {
    const first = drawn();
    const today = await screen.findByRole("button", { name: /^Today/ });
    expect(today.getAttribute("aria-expanded")).toBe("true");
    expect(today.textContent).toBe("Today");
    expect(screen.getByRole("button", { name: /^Older/ })).toBeTruthy();
    fireEvent.click(today);
    expect(screen.queryByRole("link", { name: /Morning triage/ })).toBeNull();
    first.unmount();
    drawn();
    expect((await screen.findByRole("button", { name: /^Today/ })).getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("link", { name: /Morning triage/ })).toBeNull();
  });

  it("puts a pinned conversation in its own group first, and out of the age groups", async () => {
    rows = [...rows, { id: "p", title: "Pinned one", messages: 2, updated_ms: NOW - 9 * DAY, pinned_at: NOW - DAY }];
    drawn();
    const headings = (await screen.findAllByRole("button", { expanded: true })).map((b) => b.textContent);
    expect(headings[0]).toMatch(/^Pinned/);
    expect(within(screen.getByRole("button", { name: /^Pinned/ }).closest("section")!).getByRole("link", { name: /Pinned one/ })).toBeTruthy();
    expect(screen.getAllByRole("link", { name: /Pinned one/ })).toHaveLength(1);
  });

  it("keeps a pinned chat that 51 newer chats push off the page, read on its own", async () => {
    const old = { id: "p", title: "Railway plans", messages: 2, updated_ms: NOW - 40 * DAY, pinned_at: NOW - 40 * DAY };
    const newer = Array.from({ length: 51 }, (_, n) => ({ id: `n${n}`, title: `Newer ${n}`, messages: 2, updated_ms: NOW - n }));
    mocks.api.mockImplementation((path: string) => {
      if (path.includes("pinned=true")) return Promise.resolve([old]);
      if (path.startsWith("/sessions")) return Promise.resolve(newer.slice(0, 50));
      return Promise.resolve([]);
    });
    drawn("/chat/n0");
    const group = (await screen.findByRole("button", { name: /^Pinned/ })).closest("section")!;
    expect(within(group).getByRole("link", { name: /Railway plans/ })).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/sessions?spoken_in=true&overhead=false&pinned=true&limit=500");
  });

  it("lists every pinned chat, not only the fifty most recently updated, and the default page of them where a lower most refuses the limit", async () => {
    const pins = Array.from({ length: 51 }, (_, n) => ({ id: `p${n}`, title: `Pin ${n}`, messages: 2, updated_ms: NOW - 40 * DAY - n, pinned_at: NOW - n }));
    mocks.api.mockImplementation((path: string) => {
      if (path.includes("pinned=true")) return Promise.resolve(path.includes("limit=500") ? pins : pins.slice(0, 50));
      if (path.startsWith("/sessions")) return Promise.resolve([]);
      return Promise.resolve([]);
    });
    const first = drawn("/chat/p0");
    const group = (await screen.findByRole("button", { name: /^Pinned/ })).closest("section")!;
    await waitFor(() => expect(within(group).getByRole("link", { name: /^Pin 50/ })).toBeTruthy());
    first.unmount();
    mocks.api.mockImplementation((path: string) => {
      if (path.includes("pinned=true")) return path.includes("limit=") ? Promise.reject(new ApiError(422, "limit 500 is over agent.sessions_list_max (100)")) : Promise.resolve(pins.slice(0, 1));
      return Promise.resolve([]);
    });
    drawn("/chat/p0");
    const kept = (await screen.findByRole("button", { name: /^Pinned/ })).closest("section")!;
    expect(within(kept).getByRole("link", { name: /^Pin 0/ })).toBeTruthy();
  });

  it("sets a fork under its parent, and alone when its parent is not listed", async () => {
    rows = [...rows, { id: "k", title: "Fork of Morning triage", messages: 2, updated_ms: NOW, forked_from: "a", snippet: "A branch." },
            { id: "o", title: "Orphan fork", messages: 2, updated_ms: NOW, forked_from: "gone" }];
    drawn();
    const kid = await screen.findByRole("link", { name: /Fork of Morning triage/ });
    expect(kid.className).toContain("border-l");
    expect(screen.getByRole("link", { name: /Orphan fork/ }).className).not.toContain("border-l");
  });

  it("folds a conversation's forks behind a count, keeps the one at work in view, and opens the rest on a tap", async () => {
    const fork = (id: string, over: Record<string, unknown> = {}) => ({ id, title: "Fork of Morning triage", messages: 2, updated_ms: NOW - 60_000, forked_from: "a", snippet: "I am ready.", ...over });
    rows = [...rows, fork("k1"), fork("k2"), fork("k3", { live: "local" })];
    drawn();
    const fold = await screen.findByTestId("chat-forks");
    expect(fold.textContent).toBe("2 forks");
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getAllByTestId("chat-fork").map((k) => k.getAttribute("href"))).toEqual(["/chat/k3"]);
    fireEvent.click(fold);
    expect(screen.getAllByTestId("chat-fork")).toHaveLength(3);
    expect(screen.getByTestId("chat-forks").getAttribute("aria-expanded")).toBe("true");
  });

  it("opens the fork as the conversation it is, and says what it is doing", async () => {
    rows = [...rows, { id: "k", title: "Fork of Morning triage", messages: 2, updated_ms: NOW, forked_from: "a", snippet: "A branch.", live: "local" }];
    drawn();
    const kid = await screen.findByTestId("chat-fork");
    expect(kid.getAttribute("href")).toBe("/chat/k");
    expect(within(kid).getByRole("img", { name: "Running" })).toBeTruthy();
    expect(kid.textContent).toContain("A branch.");
  });

  it("sets the helpers a chat started under it, each with where it stands, opening the parent chat with that helper expanded", async () => {
    const task = (over: Record<string, unknown>) => ({ trace_id: "t1", title: "Dry-run prune on node1", status: "running", parent_trace_id: "p", waiting: false,
                                                     started: NOW - 60_000, ended: null, model: "m", cost: 0.004, ...over });
    rows = [{ ...rows[0], tasks: [task({}), task({ trace_id: "t2", title: "Start VM 201", status: "needs_approval", waiting: true, cost: 0 }),
                                  task({ trace_id: "t3", title: "Size disks", status: "ok", ended: NOW - 30_000, cost: 0.002 })] }, ...rows.slice(1)];
    drawn();
    const kids = await screen.findAllByTestId("chat-task");
    expect(kids.map((k) => k.getAttribute("href"))).toEqual(["/chat/a?helper=t1", "/chat/a?helper=t2", "/chat/a?helper=t3"]);
    expect(within(kids[0]).getByRole("img", { name: "Running" })).toBeTruthy();
    expect(kids[0].textContent).toContain("Running · $0.004");
    expect(kids[1].textContent).toContain("Waiting");
    expect(kids[2].textContent).toContain("Done");
    expect(kids[0].className).toContain("border-l");
  });

  it("sets the nights of the standing tasks a chat made under it, parked while a card they left waits, opening that night's run", async () => {
    const night = (over: Record<string, unknown>) => ({ trace_id: "task-leg:n1", task: "nightly_backup_check", status: "ok", started: NOW - 3_600_000,
                                                      ended: NOW - 3_500_000, cost: 0, waiting: false, parked: { open: 0, total: 0 }, ...over });
    rows = [{ ...rows[0], task_runs: [night({ parked: { open: 1, total: 1 }, waiting: true }),
                                      night({ trace_id: "task-leg:n2", task: "receipts", parked: { open: 0, total: 2 } }),
                                      night({ trace_id: "task-leg:n3", task: "weekly", status: "running", ended: null }),
                                      night({ trace_id: "task-leg:n4", task: "broken", status: "error" })] }, ...rows.slice(1)];
    drawn();
    const kids = await screen.findAllByTestId("chat-run");
    expect(kids.map((k) => k.getAttribute("href"))).toEqual(["/chat/run/task-leg%3An1", "/chat/run/task-leg%3An2", "/chat/run/task-leg%3An3", "/chat/run/task-leg%3An4"]);
    expect(kids[0].textContent).toContain("Task run: Nightly backup check");
    expect(kids[0].textContent).toContain("1 card parked for morning");
    const tag = within(kids[0]).getByText("Parked");
    expect(tag.className).toContain("text-signal");
    expect(within(kids[1]).queryByText("Parked")).toBeNull();
    expect(kids[1].textContent).toContain("2 cards parked");
    expect(within(kids[2]).getByRole("img", { name: "Running" })).toBeTruthy();
    expect(within(kids[3]).getByText("Failed").className).toContain("text-stop");
  });

  it("draws no task rows under a chat that started none, nor in a search's flat results", async () => {
    rows = [{ ...rows[0], tasks: [{ trace_id: "t1", title: "x", status: "running", parent_trace_id: "p", waiting: false, started: 1, ended: null, model: null, cost: 0 }] }];
    drawn();
    fireEvent.change(await screen.findByRole("searchbox", { name: "Search chats" }), { target: { value: "morning" } });
    await screen.findByText(/1 result/);
    expect(screen.queryByTestId("chat-task")).toBeNull();
  });

  it("makes a folder at once from the +, named New folder, says so in a toast, and opens it on its own conversations", async () => {
    drawn();
    await screen.findByRole("link", { name: /Morning triage/ });
    expect(screen.getByRole("button", { name: /^Folders/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "New folder" }));
    expect(screen.queryByRole("textbox", { name: "name the new folder" }), "no prompt: the folder is made first").toBeNull();
    const folder = await screen.findByTestId("chat-folder");
    expect(folder.textContent).toContain("New folder");
    expect(mocks.api).toHaveBeenCalledWith("/chat-folders", { method: "POST", body: { name: "New folder" } });
    expect((await screen.findByTestId("folder-toast")).textContent).toBe("Folder “New folder” added. Press and hold it, or right-click, to rename it.");
    expect(folder.getAttribute("aria-expanded")).toBe("false");
    rows = [...rows, { id: "f1", title: "Lease", messages: 3, updated_ms: NOW, folder_id: 9 }];
    fireEvent.click(folder);
    expect(await screen.findByRole("link", { name: /Lease/ })).toBeTruthy();
  });

  it("names a second new folder New folder 2, since a name that exists would hand back the first and say nothing", async () => {
    folders = [{ id: 4, name: "New folder", conversations: 0 }, { id: 5, name: "new folder 2", conversations: 0 }];
    drawn();
    await screen.findByRole("button", { name: /^Folders/ });
    fireEvent.click(screen.getByRole("button", { name: "New folder" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/chat-folders", { method: "POST", body: { name: "New folder 3" } }));
    expect(newFolderName([])).toBe("New folder");
    expect(newFolderName(["New folder"])).toBe("New folder 2");
  });

  it("leaves out an empty folder still called what a new one is called, and keeps one the owner named or one that holds a chat", async () => {
    folders = [{ id: 1, name: "New folder", conversations: 0 }, { id: 2, name: "New folder 2", conversations: 0 }, { id: 3, name: "Taxes", conversations: 0 },
      { id: 4, name: "New folder 3", conversations: 2 }];
    drawn();
    const names = (await screen.findAllByTestId("chat-folder")).map((f) => f.textContent);
    expect(names).toEqual(["Taxes0", "New folder 32"]);      // each name, then the count of the chats it holds
  });

  it("opens the Folders group when a folder is made into a shut one, so the new folder is there to see", async () => {
    localStorage.setItem("openassist.chats.folded", JSON.stringify({ folders: true }));
    drawn();
    const heading = await screen.findByRole("button", { name: /^Folders/ });
    expect(heading.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: "New folder" }));
    expect((await screen.findByTestId("chat-folder")).textContent).toContain("New folder");
    expect(screen.getByRole("button", { name: /^Folders/ }).getAttribute("aria-expanded")).toBe("true");
  });

  it("draws no menu button on a folder row", async () => {
    folders = [{ id: 4, name: "Taxes", conversations: 0 }];
    drawn();
    await screen.findByTestId("chat-folder");
    expect(screen.queryByRole("button", { name: /actions for the folder/ })).toBeNull();
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("renames a folder from a right-click on its row", async () => {
    folders = [{ id: 4, name: "Taxes", conversations: 0 }];
    drawn();
    fireEvent.contextMenu(await screen.findByTestId("chat-folder"));
    expect(await screen.findByRole("menu", { name: "actions for the folder Taxes" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("menuitem", { name: "rename" }));
    const field = screen.getByRole("textbox", { name: "rename Taxes" });
    fireEvent.change(field, { target: { value: "Taxes 2025" } });
    fireEvent.keyDown(field, { key: "Enter" });
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/chat-folders/4", { method: "PATCH", body: { name: "Taxes 2025" } }));
  });

  it("removes a folder on the second tap of its menu, and the first tap only asks", async () => {
    folders = [{ id: 4, name: "Taxes", conversations: 0 }];
    drawn();
    fireEvent.contextMenu(await screen.findByTestId("chat-folder"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "remove" }));
    expect(mocks.api.mock.calls.some(([path, init]) => String(path).startsWith("/chat-folders/") && (init as { method?: string } | undefined)?.method === "DELETE")).toBe(false);
    fireEvent.click(await screen.findByRole("menuitem", { name: "remove “Taxes”? its chats stay" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/chat-folders/4", { method: "DELETE" }));
  });

  /* Real time: the hold is 500ms, and the finder's own waits do not run on a test clock. */
  const wait = (ms: number) => act(() => new Promise<void>((done) => { setTimeout(done, ms); }));

  it("opens the same menu on a long press of a finger, and the click that ends the hold does not open the folder", async () => {
    folders = [{ id: 4, name: "Taxes", conversations: 0 }];
    drawn();
    const row = await screen.findByTestId("chat-folder");
    fireEvent.pointerDown(row, { pointerType: "touch", clientX: 10, clientY: 10 });
    await wait(300);
    expect(screen.queryByRole("menu"), "a short touch is a tap, not a hold").toBeNull();
    await wait(300);
    expect(await screen.findByRole("menu", { name: "actions for the folder Taxes" })).toBeTruthy();
    fireEvent.pointerUp(row, { pointerType: "touch" });
    fireEvent.click(row);
    expect(row.getAttribute("aria-expanded"), "the hold's own click is swallowed").toBe("false");
  });

  it("does not open the menu for a finger that moves (a scroll) or lifts early", async () => {
    folders = [{ id: 4, name: "Taxes", conversations: 0 }];
    drawn();
    const row = await screen.findByTestId("chat-folder");
    fireEvent.pointerDown(row, { pointerType: "touch", clientX: 10, clientY: 10 });
    fireEvent.pointerMove(row, { pointerType: "touch", clientX: 10, clientY: 60 });
    await wait(650);
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.pointerDown(row, { pointerType: "touch", clientX: 10, clientY: 10 });
    await wait(200);
    fireEvent.pointerUp(row, { pointerType: "touch" });
    await wait(450);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("leaves a mouse to the context menu: a held mouse button does nothing", async () => {
    folders = [{ id: 4, name: "Taxes", conversations: 0 }];
    drawn();
    const row = await screen.findByTestId("chat-folder");
    fireEvent.pointerDown(row, { pointerType: "mouse", clientX: 10, clientY: 10 });
    await wait(650);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("says plainly when the folders cannot be read, and still lists the conversations", async () => {
    mocks.api.mockImplementation((path: string) => (path === "/chat-folders" ? Promise.reject(new Error("boom")) : path === "/spaces" ? Promise.resolve([]) : Promise.resolve(rows)));
    drawn();
    expect(await screen.findByText("The folders could not be read.")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Morning triage/ })).toBeTruthy();
  });

  it("groups by space in the Spaces view, naming each space by its title and the rest No space", async () => {
    spaces = [{ name: "homelab", title: "Homelab", icon: "server", plugins: [], asks: [], memory: { area: "homelab" }, source: "x", installed_at: 1 },
              { name: "work", title: "Work", icon: "folder", plugins: [], asks: [], memory: { area: "work" }, source: "x", installed_at: 1 }];
    rows = [{ ...rows[0]!, space: "homelab" }, rows[1]!];
    drawn();
    await screen.findByRole("link", { name: /Morning triage/ });
    fireEvent.click(screen.getByRole("button", { name: "Spaces" }));
    const names = await screen.findAllByRole("button", { expanded: true });
    expect(names.map((b) => b.textContent?.replace(/\d+$/, ""))).toEqual(["Homelab", "Work", "No space"]);
    expect(within(screen.getByRole("button", { name: /^Homelab/ }).closest("section")!).getByRole("link", { name: /Morning triage/ })).toBeTruthy();
    expect(within(screen.getByRole("button", { name: /^No space/ }).closest("section")!).getByRole("link", { name: /Backup retention fix/ })).toBeTruthy();
  });

  it("is a labelled list landmark, and draws no horizontal padding of its own as the page", async () => {
    const { container, rerender } = drawn();
    expect(await screen.findByRole("navigation", { name: "Chat list" })).toBeTruthy();
    const padded = container.querySelector("nav")!.className;
    expect(padded).toContain("px-2");
    rerender(<MemoryRouter initialEntries={["/chat/a"]}><SessionRail page /></MemoryRouter>);
    expect(container.querySelector("nav")!.className).not.toContain("px-2");
  });

  it("searches titles and messages through the server, and says how many matched", async () => {
    drawn();
    await screen.findByRole("link", { name: /Morning triage/ });
    fireEvent.change(screen.getByRole("searchbox", { name: "Search chats" }), { target: { value: "retention" } });
    await screen.findByRole("link", { name: /Backup retention fix/ });
    expect(mocks.api.mock.calls.some(([path]) => String(path).includes("q=retention"))).toBe(true);
    expect((await screen.findByRole("status")).textContent).toMatch(/^\d+ results?$/);
    expect(screen.queryByTestId("search-capped")).toBeNull();
  });

  it("quotes the words a search found under a chat, and the chat's last line when it found none", async () => {
    rows = [{ id: "a", title: "Morning triage", messages: 4, updated_ms: NOW, snippet: "Three mails need a reply.", match: "…the retention window is 30 days…" },
      { id: "b", title: "Backup retention fix", messages: 1, updated_ms: NOW, snippet: "Want the 7 daily version?", match: null }];
    drawn();
    await screen.findByRole("link", { name: /Morning triage/ });
    fireEvent.change(screen.getByRole("searchbox", { name: "Search chats" }), { target: { value: "retention" } });
    await waitFor(() => expect(screen.getByRole("link", { name: /Morning triage/ }).textContent).toContain("the retention window is 30 days"));
    expect(screen.getByRole("link", { name: /Morning triage/ }).textContent).not.toContain("Three mails need a reply.");
    expect(screen.getByRole("link", { name: /Backup retention fix/ }).textContent).toContain("Want the 7 daily version?");
  });

  it("says when a search was cut at the most the server brings back, and says nothing when it was not", async () => {
    rows = Array.from({ length: 50 }, (_, i) => ({ id: `r${i}`, title: `Retention ${i}`, messages: 2, updated_ms: NOW - i * 60_000 }));
    drawn("/chat/r0");
    await screen.findByText("Retention 1");
    fireEvent.change(screen.getByRole("searchbox", { name: "Search chats" }), { target: { value: "retention" } });
    expect((await screen.findByTestId("search-capped")).textContent).toBe("Showing the newest 50. Type more to narrow it.");
    rows = rows.slice(0, 49);
    fireEvent.change(screen.getByRole("searchbox", { name: "Search chats" }), { target: { value: "retention 4" } });
    await waitFor(() => expect(screen.queryByTestId("search-capped")).toBeNull());
  });
});

/* a tester drove the app with headless Chromium, sent three chats and found the list empty. A driven browser declares itself
 * a machine (`kernel/lib/attribution.ts`, `test_poke`), and the list leaves the machine's own conversations out (`overhead=false`) on
 * purpose. The rule stays; the empty list may not claim there are none, and it says where they are. */
describe("an empty list while machine-started chats exist", () => {
  /* Each test's own copy, so no test sees what another left in it. */
  let machine: Record<string, unknown>[];
  let lookup: () => Promise<Record<string, unknown>[]>;
  beforeEach(() => {
    machine = [{ id: "m1", title: "hi", messages: 2, updated_ms: NOW, overhead: true }];
    lookup = () => Promise.resolve(machine);
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/sessions") && path.includes("overhead=true")) return lookup();
      if (path.startsWith("/sessions")) return Promise.resolve([]);
      if (path === "/chat-folders" || path === "/spaces") return Promise.resolve([]);
      return Promise.resolve({});
    });
  });

  it("does not say there are no conversations, says why they are not listed, and links to Activity", async () => {
    drawn("/chat");
    const link = await screen.findByRole("link", { name: "Open Activity" });
    expect(link.getAttribute("href")).toBe("/activity/runs");
    expect(screen.queryByText("No conversations yet.")).toBeNull();
    expect(screen.getByText(/started by an automated browser or a test/)).toBeTruthy();
    expect(screen.getByText(/Activity lists every turn that ran/)).toBeTruthy();
  });

  it("never says No conversations yet while the lookup has not answered", async () => {
    let answer: (found: Record<string, unknown>[]) => void = () => {};
    lookup = () => new Promise((resolve) => { answer = resolve; });
    drawn("/chat");
    await waitFor(() => expect(mocks.api.mock.calls.some(([path]) => String(path).includes("overhead=true"))).toBe(true));
    expect(screen.queryByText("No conversations yet.")).toBeNull();
    answer(machine);
    expect(await screen.findByRole("link", { name: "Open Activity" })).toBeTruthy();
    expect(screen.queryByText("No conversations yet.")).toBeNull();
  });

  it("still says No conversations yet when there are none of either kind", async () => {
    machine = [];
    drawn("/chat");
    expect(await screen.findByText("No conversations yet.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Open Activity" })).toBeNull();
  });
});

describe("the lookup behind the machine-started hint", () => {
  it("is not asked while the list has conversations", async () => {
    drawn("/chat/a");
    expect(await screen.findByText("Morning triage")).toBeTruthy();
    expect(mocks.api.mock.calls.some(([path]) => String(path).includes("overhead=true"))).toBe(false);
  });
});
