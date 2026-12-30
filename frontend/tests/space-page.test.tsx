/* The space page and its index (`surfaces/spaces`): a space opened by name draws its header and its blocks from the live routes, a space that is gone
 * is told from one that could not be read, and `/spaces` draws the spaces and the templates, or says there are none. Its quick asks open a chat with the words in
 * the composer; Customize hides a block and renames the space, kept by the server beside the space (`PUT /spaces/{name}/layout`) and read back with its row; its
 * five tabs say what the routes say of its chats, sources, plugins and memory. The routes are answered here; the spaces are synthetic except the LLD's Homelab example. */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { act } from "react";
import { beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import type { SpaceBlocks, SpaceRow, SpaceTemplate, SpaceOffers, SpaceRule, SpaceBlockDef, FileSearch, SpaceFiles, PluginCard } from "../src/contract/wire";
import Spaces from "../src/surfaces/spaces/Spaces";
import { timeOf } from "../src/kernel/ui/spaceData";
import { SpaceBody } from "../src/surfaces/plugins/Space";
import { when } from "../src/kernel/lib/format";
import { clock } from "../src/kernel/ui/clock";
import { SpaceBlock, titleOf } from "../src/kernel/ui/SpaceBlock";
import "../src/kernel/ui/Spark";
import InstallPage from "../src/surfaces/plugins/InstallPage";
import { LinkedApp } from "../src/surfaces/spaces/LinkedApp";
import { installedOf, setupSentence } from "../src/kernel/lib/spaces";
import { OpenedNote } from "../src/surfaces/spaces/OpenedNote";
import { SourcesTab, useSources } from "../src/surfaces/spaces/Sources";
import cards from "./fixtures/wire/space-cards.json";
import { calls, CARD_ID, JOB, row } from "./fixtures/plugincard";
import served from "./fixtures/wire/space-templates.json";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const ROW: SpaceRow = { name: "homelab", title: "Homelab", manifest_title: "Homelab", icon: "server", hue: "c2", template: "homelab", plugins: ["checked:proxmox"],
  asks: ["Did every backup finish?"], files: null, memory: { area: "homelab", sealed: false }, layout: { hide: [], title: null }, chats: 2, source: "checked:homelab", installed_at: 1 };
const TEMPLATE = { id: "homelab", name: "Homelab", icon: "server", blurb: "Servers, backups and what is running.", widgets: "", picks: [{ name: "Proxmox", kind: "checked", source: "checked:proxmox" }],
  reads: { label: "Proxmox host URL", value: "node1.home.arpa:8006", folders: false }, space: {} } as unknown as SpaceTemplate;
const SUB = /^2 widgets · 1 read · 1 off/;
const BLOCKS: SpaceBlocks = {
  name: "homelab",
  blocks: [{ id: "hosts", kind: "table", from: "hosts", columns: ["node", "status"], today: true },
           { id: "listing", kind: "list", from: "files", columns: ["text"], today: false }],
  watch: [
    { id: "hosts", plugin: "proxmox", tool: "list_nodes", every: "15m", state: "ready", says: "", at: Date.now() - 120_000, tried: Date.now() - 120_000,
      data: { nodes: [{ node: "node1", status: "online" }] } },
    { id: "files", plugin: "filesystem", tool: "list_directory", every: "5m", state: "off", says: "list_directory is set to Ask.", at: null, tried: null, data: null },
  ],
  /* What the server counted of it (`core/spaces/app/summary.py`): the line under the name is said from this. */
  summary: { widgets: 2, states: { ready: 1, off: 1 }, alerts: 0, says: null, unfed: [] },
};

/** The plugins the blocks read, installed: a widget of a plugin that is not installed is that plugin's one "Needs setup" widget (`spaces/needs.ts`). */
const INSTALLED = [{ name: "proxmox", title: "Proxmox", state: "installed", source: "checked:proxmox" }, { name: "filesystem", title: "Filesystem", state: "installed", source: "checked:filesystem" }];

/** Answers by path; a call that is not listed gets the quiet answer (empty lists of plugins, the one template). A save of a layout is answered as the server does: the
 *  patch is applied to the row, the name is the manifest's where it is cleared, and the row comes back. */
function serve(answers: Record<string, unknown>) {
  const all: Record<string, unknown> = { "/plugins/checked": [], "/plugins": INSTALLED, "/spaces/templates": [TEMPLATE], "/spaces/summary": [], ...answers };
  mocks.api.mockImplementation((path: string, opts?: { method?: string; body?: { hide?: string[]; title?: string; sealed?: boolean } }) => {
    if (opts?.method === "PUT" && path.endsWith("/layout")) {
      const at = path.slice(0, -"/layout".length);
      const now = all[at] as SpaceRow;
      const { hide, title, sealed } = opts.body ?? {};
      const layout = { hide: hide ?? now.layout.hide, title: title === undefined ? now.layout.title : title === "" || title === now.manifest_title ? null : title };
      all[at] = { ...now, layout, title: layout.title ?? now.manifest_title, memory: { ...now.memory, sealed: sealed ?? now.memory.sealed } };
      return Promise.resolve(all[at]);
    }
    const answer = all[path];
    return answer instanceof Error ? Promise.reject(answer) : answer === undefined ? Promise.reject(new Error(`unmocked ${path}`)) : Promise.resolve(answer);
  });
}
function Where() {
  const here = useLocation();
  return <><p data-testid="where">{here.pathname}{here.search}</p><p data-testid="state">{JSON.stringify(here.state)}</p></>;
}
const open = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes><Route path="/spaces/*" element={<Spaces />} /></Routes><Where />
  </MemoryRouter>,
);

beforeEach(() => { mocks.api.mockReset(); });

describe("a space", () => {
  it("draws its name, a line of what its rules are in and a block for each rule it reads, the table across the row", async () => {
    serve({ "/spaces/homelab": ROW, "/spaces/homelab/blocks": BLOCKS });
    open("/spaces/homelab");
    expect(await screen.findByRole("heading", { level: 1, name: "Homelab" })).toBeTruthy();
    await waitFor(() => expect(screen.getByText(SUB).textContent).toBe("2 widgets · 1 read · 1 off · from the Homelab template"));
    const hosts = screen.getByRole("region", { name: "Hosts" });
    expect(within(hosts).getByText("node1")).toBeTruthy();
    expect(hosts.parentElement!.className).toContain("nav:col-span-6");
    const listing = screen.getByRole("region", { name: "Listing" });
    expect(within(listing).getByText("Off")).toBeTruthy();
    expect(within(listing).getByText("list_directory is set to Ask.")).toBeTruthy();
    expect(listing.parentElement!.className).toContain("nav:col-span-3");
  });

  it("asks the console for the space by its name, escaped, and its blocks", async () => {
    serve({ "/spaces/a%20b": { ...ROW, name: "a b" }, "/spaces/a%20b/blocks": { ...BLOCKS, name: "a b" } });
    open("/spaces/a%20b");
    await screen.findByRole("heading", { level: 1, name: "Homelab" });
    expect(mocks.api.mock.calls.map((c) => c[0]).filter((path) => path.startsWith("/spaces/a")).sort()).toEqual(["/spaces/a%20b", "/spaces/a%20b/blocks"]);
  });

  it("never draws the space that was open under the address of the next while that one loads", async () => {
    let release: (answer: unknown) => void = () => {};
    mocks.api.mockImplementation((path: string) => path === "/spaces/work" ? new Promise((resolve) => { release = resolve; })
      : path === "/spaces/work/blocks" ? Promise.resolve({ name: "work", blocks: [], watch: [] })
      : path === "/spaces/templates" || path === "/plugins" ? Promise.resolve([])
      : Promise.resolve(path === "/spaces/homelab" ? ROW : BLOCKS));
    const Go = () => { const go = useNavigate(); return <button type="button" onClick={() => go("/spaces/work")}>go</button>; };
    render(<MemoryRouter initialEntries={["/spaces/homelab"]}><Routes><Route path="/spaces/*" element={<Spaces />} /></Routes><Go /></MemoryRouter>);
    await screen.findByRole("heading", { level: 1, name: "Homelab" });
    fireEvent.click(screen.getByRole("button", { name: "go" }));
    await waitFor(() => expect(screen.queryByRole("heading", { level: 1, name: "Homelab" })).toBeNull());
    expect(screen.queryByRole("region", { name: "Hosts" })).toBeNull();
    release({ ...ROW, name: "work", title: "Work", manifest_title: "Work" });
    expect(await screen.findByRole("heading", { level: 1, name: "Work" })).toBeTruthy();
  });

  it("says a block-less space draws no blocks, calmly", async () => {
    serve({ "/spaces/homelab": ROW, "/spaces/homelab/blocks": { name: "homelab", blocks: [], watch: [] } });
    open("/spaces/homelab");
    expect(await screen.findByText("This space has no widgets yet.")).toBeTruthy();
  });

  it("says a space that is gone is gone, with no retry, and one it could not read as a failure with one", async () => {
    serve({ "/spaces/gone": new ApiError(404, "No space by that name."), "/spaces/gone/blocks": new ApiError(404, "No space by that name.") });
    const { unmount } = open("/spaces/gone");
    expect(await screen.findByText("No space by that name.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open Spaces" }).getAttribute("href")).toBe("/spaces");
    expect(screen.queryByRole("alert")).toBeNull();
    unmount();
    serve({ "/spaces/homelab": new ApiError(503, "the space homelab is not whole"), "/spaces/homelab/blocks": new ApiError(503, "x") });
    open("/spaces/homelab");
    expect((await screen.findByRole("alert")).textContent).toContain("Could not read this space: the space homelab is not whole");
  });

  it("tells a space removed while the page is open that it is gone, when the tab is shown again, and not that it draws no blocks", async () => {
    serve({ "/spaces/homelab": ROW, "/spaces/homelab/blocks": BLOCKS });
    open("/spaces/homelab");
    expect(await screen.findByText(SUB)).toBeTruthy();
    // Removed elsewhere (`DELETE /spaces/homelab`): both reads now say no such space.
    serve({ "/spaces/homelab": new ApiError(404, "No space by that name."), "/spaces/homelab/blocks": new ApiError(404, "No space by that name.") });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(await screen.findByText("No space by that name.")).toBeTruthy();
    expect(screen.queryByText("This space has no widgets yet.")).toBeNull();
    expect(screen.queryByText(SUB)).toBeNull();
    expect(screen.queryByRole("region", { name: "Hosts" })).toBeNull();
  });

  it("tells it when only the blocks' read finds the space gone, under no old subtitle", async () => {
    serve({ "/spaces/homelab": ROW, "/spaces/homelab/blocks": BLOCKS });
    open("/spaces/homelab");
    expect(await screen.findByText(SUB)).toBeTruthy();
    serve({ "/spaces/homelab": ROW, "/spaces/homelab/blocks": new ApiError(404, "No space by that name.") });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(await screen.findByText("No space by that name.")).toBeTruthy();
    expect(screen.queryByText("This space has no widgets yet.")).toBeNull();
    expect(screen.queryByText(SUB)).toBeNull();
  });

  it("reads again once a minute while it is open, so the age it says stays true", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      serve({ "/spaces/homelab": ROW, "/spaces/homelab/blocks": BLOCKS });
      open("/spaces/homelab");
      await act(async () => { await vi.advanceTimersByTimeAsync(10); });
      const reads = () => mocks.api.mock.calls.filter((c) => c[0] === "/spaces/homelab/blocks").length;
      expect(reads()).toBe(1);
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(reads()).toBe(2);
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
      expect(reads()).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("says its blocks could not be read while the header still draws", async () => {
    serve({ "/spaces/homelab": ROW, "/spaces/homelab/blocks": new ApiError(503, "the spaces could not be read") });
    open("/spaces/homelab");
    expect(await screen.findByRole("heading", { level: 1, name: "Homelab" })).toBeTruthy();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not read this space's widgets: the spaces could not be read");
  });
});

describe("the Spaces index", () => {
  it("draws the spaces as cards that open them, with what each is made from, and the templates a new one starts from", async () => {
    serve({ "/spaces": [ROW, { ...ROW, name: "work", title: "Work", template: null, plugins: [], chats: 0 }], "/memory/areas": { areas: [{ name: "homelab", count: 7 }] } });
    open("/spaces");
    expect(await screen.findByRole("heading", { level: 1, name: "Spaces" })).toBeTruthy();
    const yours = within(await screen.findByRole("region", { name: "Your spaces" }));
    const card = await yours.findByRole("link", { name: /Homelab/ });
    expect(card.getAttribute("href")).toBe("/spaces/homelab");
    await waitFor(() => expect(card.textContent).toContain("From the Homelab template"));
    expect(card.textContent).toContain("2 chats");
    expect(card.textContent).not.toContain("claims");
    expect(yours.getByRole("link", { name: /Work/ }).textContent).toContain("A space of the checked list");
    expect(screen.getByRole("link", { name: "New space" }).getAttribute("href")).toBe("/spaces/new");
    expect(within(screen.getByRole("region", { name: "Templates" })).getByRole("link", { name: /Homelab/ }).getAttribute("href")).toBe("/spaces/new?t=homelab");
  });

  it("reads each card's line under its name from the server's count of the space as it is now, and keeps the template's line where the space could not be read", async () => {
    serve({ "/spaces": [ROW, { ...ROW, name: "work", title: "Work", template: null, plugins: [], chats: 0 }], "/memory/areas": { areas: [] },
             "/spaces/summary": [{ name: "homelab", summary: BLOCKS.summary }, { name: "work", summary: null }] });
    open("/spaces");
    const yours = within(await screen.findByRole("region", { name: "Your spaces" }));
    await waitFor(() => expect(yours.getByRole("link", { name: /Homelab/ }).textContent).toContain("2 widgets · 1 read · 1 off"));
    expect(yours.getByRole("link", { name: /Work/ }).textContent).toContain("A space of the checked list");
  });

  it("says there are none, and that chat works without one", async () => {
    serve({ "/spaces": [], "/memory/areas": { areas: [] } });
    open("/spaces");
    expect(await screen.findByText("No spaces yet. Chat works without one.")).toBeTruthy();
  });

  it("says when the spaces could not be read, and never that there are none", async () => {
    serve({ "/spaces": new ApiError(503, "the spaces could not be read"), "/memory/areas": { areas: [] } });
    open("/spaces");
    expect((await screen.findByRole("alert")).textContent).toContain("the spaces could not be read");
    expect(screen.queryByText("No spaces yet. Chat works without one.")).toBeNull();
  });
});

const OPEN = { "/spaces/homelab": ROW, "/spaces/homelab/blocks": BLOCKS };
const writes = () => mocks.api.mock.calls.filter((c) => ["PUT", "POST"].includes((c[1] as { method?: string } | undefined)?.method ?? ""));
const sent = (path: string) => mocks.api.mock.calls.filter((c) => c[0] === path && (c[1] as { method?: string } | undefined)?.method === "POST");
const LAYOUT = "/spaces/homelab/layout";

describe("the header and the tabs", () => {
  it("draws Customize and New chat, and the five tabs with the chats and connectors counted", async () => {
    serve(OPEN);
    open("/spaces/homelab");
    await screen.findByRole("region", { name: "Hosts" });
    expect(screen.getByRole("button", { name: "Customize" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "New chat" })).toBeTruthy();
    const tabs = within(screen.getByRole("navigation", { name: "this space" }));
    expect(tabs.getAllByRole("link").map((a) => a.textContent)).toEqual(["Dashboard", "Chats2", "Sources", "Connectors1", "Memory"]);
    expect(tabs.getByRole("link", { name: "Dashboard" }).getAttribute("aria-current")).toBe("page");
    expect(tabs.getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(
      ["/spaces/homelab", "/spaces/homelab/chats", "/spaces/homelab/sources", "/spaces/homelab/plugins", "/spaces/homelab/memory"]);
  });

  it("opens a new chat in this space from New chat, and stores nothing until its first message", async () => {
    serve(OPEN);
    open("/spaces/homelab");
    fireEvent.click(await screen.findByRole("button", { name: "New chat" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/new?space=homelab"));
    expect(sent("/sessions")).toHaveLength(0);
    expect(screen.getByTestId("state").textContent).toBe("null");
  });

  it("draws a tab at its own address, with Customize gone, and sends an unknown tab to the dashboard", async () => {
    serve(OPEN);
    const first = open("/spaces/homelab/plugins");
    expect(await screen.findByRole("region", { name: "Connectors" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Customize" })).toBeNull();
    expect(screen.getByRole("link", { name: /Connectors/ }).getAttribute("aria-current")).toBe("page");
    first.unmount();
    open("/spaces/homelab/nonsense");
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/spaces/homelab"));
  });

  it("wears the space's hue on its tile and says where it came from", async () => {
    serve(OPEN);
    open("/spaces/homelab");
    await screen.findByRole("region", { name: "Hosts" });
    const tile = screen.getByRole("heading", { level: 1 }).parentElement!.previousElementSibling as HTMLElement;
    expect(tile.getAttribute("style")).toContain("var(--c2)");
  });
});

describe("the quick asks", () => {
  it("are pills under the tabs, and a tap opens a new chat with the words in its composer and sends nothing", async () => {
    serve(OPEN);
    open("/spaces/homelab");
    fireEvent.click(within(await screen.findByRole("group", { name: "quick asks" })).getByRole("button", { name: "Did every backup finish?" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/new?space=homelab"));
    expect(JSON.parse(screen.getByTestId("state").textContent!)).toEqual({ draft: "Did every backup finish?" });
    expect(writes()).toEqual([]);                                             // no session, and no message
  });

  it("are not drawn for a space that offers none", async () => {
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, asks: [] } });
    open("/spaces/homelab");
    await screen.findByRole("region", { name: "Hosts" });
    expect(screen.queryByRole("group", { name: "quick asks" })).toBeNull();
  });
});

describe("Customize", () => {
  it("hides a block with a patch of the hide list, which the page reads back after a reload", async () => {
    serve(OPEN);
    const first = open("/spaces/homelab");
    await screen.findByRole("region", { name: "Hosts" });
    fireEvent.click(screen.getByRole("button", { name: "Customize" }));
    const sheet = await screen.findByTestId("sheet");
    expect(within(sheet).getByText("What this space shows. Each widget says where it reads from. Turn one off, move it, or add another.")).toBeTruthy();
    fireEvent.click(within(sheet).getByRole("switch", { name: "Hosts" }));
    expect(writes()).toEqual([[LAYOUT, { method: "PUT", body: { hide: ["hosts"] } }]]);
    expect(within(sheet).getByRole("switch", { name: "Hosts" }).getAttribute("aria-checked")).toBe("false");
    fireEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Hosts" })).toBeNull());
    expect(screen.getByRole("region", { name: "Listing" })).toBeTruthy();
    first.unmount();

    // A reload: the layout comes with the space's row, so the same block is not drawn, and is never drawn and then taken away.
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, layout: { hide: ["hosts"], title: null } } });
    open("/spaces/homelab");
    expect(await screen.findByRole("region", { name: "Listing" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Hosts" })).toBeNull();
  });

  it("lists the quick asks and each block with where it reads from, and turns a block and the asks back on", async () => {
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, layout: { hide: ["hosts", "asks:"], title: null } } });
    open("/spaces/homelab");
    await screen.findByRole("region", { name: "Listing" });
    expect(screen.queryByRole("group", { name: "quick asks" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Customize" }));
    const sheet = await screen.findByTestId("sheet");
    const rows = within(within(sheet).getByRole("list", { name: "widgets" })).getAllByRole("listitem");
    expect(rows.map((li) => li.textContent)).toEqual(["Quick asksShortcuts to a new chatQuick asks", "HostsFrom ProxmoxHosts", "ListingFrom FilesystemListing"]);   // each ends in its switch's name
    expect(within(sheet).getAllByRole("switch").map((el) => el.getAttribute("aria-checked"))).toEqual(["false", "false", "true"]);
    // Done sits in a foot that sticks to the sheet's bottom while the rows scroll, so a short window still reaches it (e2e/space.spec.ts SP3 measures it).
    const foot = within(sheet).getByTestId("customize-foot");
    expect(foot.className.split(/\s+/)).toEqual(expect.arrayContaining(["sticky", "bottom-0"]));
    expect(within(foot).getByRole("button", { name: "Done" })).toBeTruthy();
    fireEvent.click(within(sheet).getByRole("switch", { name: "Hosts" }));
    await waitFor(() => expect(within(sheet).getByRole("switch", { name: "Hosts" }).getAttribute("aria-checked")).toBe("true"));
    fireEvent.click(within(sheet).getByRole("switch", { name: "Quick asks" }));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes().map((c) => (c[1] as { body: unknown }).body)).toEqual([{ hide: ["asks:"] }, { hide: [] }]);
    fireEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    expect(await screen.findByRole("region", { name: "Hosts" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "quick asks" })).toBeTruthy();
  });

  it("names the space: the name is a patch of the title, is the page's title, and clearing it gives the manifest's back", async () => {
    serve(OPEN);
    open("/spaces/homelab");
    await screen.findByRole("region", { name: "Hosts" });
    fireEvent.click(screen.getByRole("button", { name: "Customize" }));
    const sheet = await screen.findByTestId("sheet");
    const box = within(sheet).getByRole("textbox", { name: "Space name" }) as HTMLInputElement;
    expect(box.value).toBe("Homelab");
    expect(box.maxLength).toBe(40);
    fireEvent.change(box, { target: { value: "  Rack  " } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    expect(writes()).toEqual([[LAYOUT, { method: "PUT", body: { title: "Rack" } }]]);
    expect(await screen.findByRole("heading", { level: 1, name: "Rack" })).toBeTruthy();
    // Put back to the manifest's own name, it is no name at all.
    fireEvent.click(screen.getByRole("button", { name: "Customize" }));
    const again = within(await screen.findByTestId("sheet"));
    expect(again.getByRole("heading", { name: "Customize Rack" })).toBeTruthy();
    fireEvent.change(again.getByRole("textbox", { name: "Space name" }), { target: { value: "Homelab" } });
    fireEvent.click(again.getByRole("button", { name: "Done" }));
    expect(writes().at(-1)).toEqual([LAYOUT, { method: "PUT", body: { title: "Homelab" } }]);
    expect(await screen.findByRole("heading", { level: 1, name: "Homelab" })).toBeTruthy();
  });

  it("tells the shell a layout changed, so the rail names the space as the owner did", async () => {
    serve(OPEN);
    const heard = vi.fn();
    window.addEventListener("oa-spaces-changed", heard);
    try {
      open("/spaces/homelab");
      await screen.findByRole("region", { name: "Hosts" });
      fireEvent.click(screen.getByRole("button", { name: "Customize" }));
      fireEvent.click(within(await screen.findByTestId("sheet")).getByRole("switch", { name: "Hosts" }));
      await waitFor(() => expect(heard).toHaveBeenCalled());
    } finally {
      window.removeEventListener("oa-spaces-changed", heard);
    }
  });

  it("puts the switch back and says so when a save fails", async () => {
    mocks.api.mockImplementation((path: string, opts?: { method?: string }) => opts?.method === "PUT" ? Promise.reject(new ApiError(503, "the layout could not be written"))
      : Promise.resolve(({ "/plugins/checked": [], "/plugins": [], "/spaces/templates": [], ...OPEN } as Record<string, unknown>)[path]));
    open("/spaces/homelab");
    await screen.findByRole("region", { name: "Hosts" });
    fireEvent.click(screen.getByRole("button", { name: "Customize" }));
    const sheet = await screen.findByTestId("sheet");
    fireEvent.click(within(sheet).getByRole("switch", { name: "Hosts" }));
    expect((await within(sheet).findByRole("alert")).textContent).toBe("Not saved: the layout could not be written");
    expect(within(sheet).getByRole("switch", { name: "Hosts" }).getAttribute("aria-checked")).toBe("true");
  });

  it("says so when every block is turned off, and not nothing", async () => {
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, layout: { hide: ["hosts", "listing"], title: null } } });
    open("/spaces/homelab");
    expect(await screen.findByText("Every widget is turned off.")).toBeTruthy();
    expect(screen.getByText("Customize turns them back on.")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Hosts" })).toBeNull();
  });

  it("never saves over a layout it did not read: a switch sends the hide list it read, with the change, and a name sends only the name", async () => {
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, layout: { hide: ["listing"], title: "Rack" } } });
    open("/spaces/homelab");
    fireEvent.click(await screen.findByRole("button", { name: "Customize" }));
    const sheet = await screen.findByTestId("sheet");
    expect((within(sheet).getByRole("textbox", { name: "Space name" }) as HTMLInputElement).value).toBe("Rack");
    fireEvent.click(within(sheet).getByRole("switch", { name: "Hosts" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes().map((c) => (c[1] as { body: unknown }).body)).toEqual([{ hide: ["listing", "hosts"] }]);   // the title it read is not sent, so it cannot be overwritten
  });

  it("writes nothing for a Done with the name box left as it was", async () => {
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, layout: { hide: ["listing"], title: "Rack" } } });
    open("/spaces/homelab");
    fireEvent.click(await screen.findByRole("button", { name: "Customize" }));
    const sheet = await screen.findByTestId("sheet");
    fireEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    expect(writes()).toEqual([]);
  });
});

describe("the Chats tab", () => {
  const LIST = "/sessions?spoken_in=true&overhead=false&space=homelab";
  it("lists the chats filed under the space, each a way into it, and a New chat in the space at the end", async () => {
    serve({ ...OPEN, [LIST]: [{ id: "a1", title: "Backups", messages: 4, updated_ms: Date.now() }, { id: "a2", title: "", messages: 1, updated_ms: 0 }], });
    open("/spaces/homelab/chats");
    const list = within(await screen.findByRole("list", { name: "chats" }));
    expect(list.getByRole("link", { name: "Backups" }).getAttribute("href")).toBe("/chat/a1");
    expect(list.getByRole("link", { name: "New chat" }).getAttribute("href")).toBe("/chat/a2");
    expect(list.getByText("4 turns")).toBeTruthy();
    expect(list.getByText("1 turn")).toBeTruthy();
    fireEvent.click(list.getByRole("button", { name: "New chat in Homelab" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/new?space=homelab"));
    expect(sent("/sessions")).toHaveLength(0);
  });

  it("says there are none yet, and still offers the new chat", async () => {
    serve({ ...OPEN, [LIST]: [] });
    open("/spaces/homelab/chats");
    expect(await screen.findByText("No chats in this space yet.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "New chat in Homelab" })).toBeTruthy();
  });

  it("says when the chats could not be read", async () => {
    serve({ ...OPEN, [LIST]: new ApiError(503, "the chats could not be read") });
    open("/spaces/homelab/chats");
    expect((await screen.findByRole("alert")).textContent).toContain("the chats could not be read");
  });
});

describe("the Sources tab", () => {
  const DETAIL = { name: "proxmox", title: "Proxmox", state: "installed", hosts: ["node1.home.arpa"], tools: [],
    files: [{ path: "/mnt", mode: "ro", ceiling: "rw", host_dir: "/Users/me/Documents" }, { path: "/srv", mode: "rw", ceiling: "rw", host_dir: null }],
    secrets: [{ name: "PVE_TOKEN", kind: "token", held: false }, { name: "GOOGLE", kind: "oauth", held: true }] };
  const world = { ...OPEN, "/plugins": [{ name: "proxmox", title: "Proxmox", state: "installed", source: "checked:proxmox" }], "/plugins/proxmox": DETAIL };

  it("lists what the space's connectors read, each from the connector that declares it, connected or waiting on the owner", async () => {
    serve(world);
    open("/spaces/homelab/sources");
    const list = within(await screen.findByRole("list", { name: "sources" }));
    const rows = await list.findAllByRole("listitem");
    expect(rows.map((li) => li.textContent)).toEqual([
      "/Users/me/DocumentsProxmox · read-onlyConnected",
      "/srvProxmox · read and writeNeeds folder",
      "node1.home.arpaProxmox · host it talks toConnected",
      "PVE_TOKENProxmox · tokenNeeds token",
      "GOOGLEProxmox · accountConnected"]);
    expect(list.getByText("Needs token").className).toMatch(/text-signal/);
    // Each row opens the plugin that declares it, where the folder is changed and the token is given.
    expect(within(rows[3]!).getByRole("link", { name: "PVE_TOKEN" }).getAttribute("href")).toBe("/plugins/proxmox");
    expect(list.getAllByText("Connected")[0]!.className).not.toMatch(/signal|stop|here/);
    expect(screen.getByRole("button", { name: "Add a source" })).toBeTruthy();       // adds a plugin to this space: a source is what a plugin reads
  });

  it("counts them on the tab once read, and says none when the connectors read nothing", async () => {
    serve(world);
    open("/spaces/homelab");
    await waitFor(() => expect(screen.getByRole("link", { name: /Sources/ }).textContent).toBe("Sources5"));
    cleanup();
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, plugins: [] } });
    open("/spaces/homelab/sources");
    expect(await screen.findByText("This space's connectors read no folders, hosts or accounts.")).toBeTruthy();
  });

  it("says when a connector could not be read, and draws no source it does not know", async () => {
    serve({ ...world, "/plugins/proxmox": new ApiError(503, "the connector could not be read") });
    open("/spaces/homelab/sources");
    expect((await screen.findByRole("alert")).textContent).toContain("the connector could not be read");
    expect(screen.queryByRole("list", { name: "sources" })).toBeNull();
  });
});

describe("the Memory tab", () => {
  const CLAIMS = "/memory/claims?view=area%3Ahomelab&limit=100";
  const claim = (id: string, text: string, more: object = {}) => ({ id, text, source: "you, chat 1a2b3c4d", label: "own", day: null, kind: "area", area: "homelab", person: null, pinned: false,
    state: "live", tainted: false, sha256: `sha-${id}`, parent: null, derived: 0, pin: null, chat: null, space: "homelab", ...more });
  const two = { claims: [claim("c1", "node1 is the primary node", { day: "2026-11-01", pinned: true }), claim("c2", "VM 203 is stopped on purpose")], next: null };

  it("names the area and what a chat here reads, lists the facts filed under it with a way to all of memory, and draws Open pressed", async () => {
    serve({ ...OPEN, [CLAIMS]: two });
    open("/spaces/homelab/memory");
    const list = within(await screen.findByRole("list", { name: "facts in this area" }));
    expect(list.getAllByRole("listitem")).toHaveLength(2);
    expect(list.getByText("node1 is the primary node")).toBeTruthy();
    expect(screen.getByText(/homelab area · chats here look in this area first, then in everything else you have told it/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "All of memory" }).getAttribute("href")).toBe("/memory");
    const group = screen.getByRole("group", { name: "Who reads this area" });
    expect(within(group).getByRole("button", { name: "Open" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(group).getByRole("button", { name: "Sealed" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByText(/If this area holds health or money, seal it/)).toBeTruthy();
  });

  it("seals the area when Sealed is pressed: the choice is saved on the server and the row comes back with it", async () => {
    serve({ ...OPEN, [CLAIMS]: two });
    open("/spaces/homelab/memory");
    const group = await screen.findByRole("group", { name: "Who reads this area" });
    fireEvent.click(within(group).getByRole("button", { name: "Sealed" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/spaces/homelab/layout", { method: "PUT", body: { sealed: true } }));
    await waitFor(() => expect(within(screen.getByRole("group", { name: "Who reads this area" })).getByRole("button", { name: "Sealed" }).getAttribute("aria-pressed")).toBe("true"));
    expect(screen.queryByText(/If this area holds health or money, seal it/)).toBeNull();
    // The scope line describes Sealed now, not Open: who reads the area, and that no other chat sees it listed.
    expect(screen.getByText("homelab area · sealed: only chats started in this space read it, and no other chat sees it listed")).toBeTruthy();
    expect(screen.queryByText(/look in this area first, then in everything else/)).toBeNull();
  });

  it("says why when the choice was not saved, and leaves the switch where it was", async () => {
    serve({ ...OPEN, [CLAIMS]: two });
    open("/spaces/homelab/memory");
    const group = await screen.findByRole("group", { name: "Who reads this area" });
    const real = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, opts?: { method?: string }) => (opts?.method === "PUT" ? Promise.reject(new ApiError(503, "the spaces could not be read")) : real(path, opts)));
    fireEvent.click(within(group).getByRole("button", { name: "Sealed" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/^Not saved: /);
    expect(within(screen.getByRole("group", { name: "Who reads this area" })).getByRole("button", { name: "Open" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("lets the owner pin, reword and forget a fact, as Memory's own page does", async () => {
    serve({ ...OPEN, [CLAIMS]: two });
    open("/spaces/homelab/memory");
    await screen.findByRole("list", { name: "facts in this area" });
    expect(screen.getByRole("button", { name: "Pin “VM 203 is stopped on purpose”" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Unpin “node1 is the primary node”" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Edit “VM 203 is stopped on purpose”" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Forget “VM 203 is stopped on purpose”" })).toBeTruthy();
    const real = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, opts?: { method?: string }) => (path.endsWith("/pin") ? Promise.resolve({ claim: {}, trace_id: "tr1", also: [] }) : real(path, opts)));
    fireEvent.click(screen.getByRole("button", { name: "Pin “VM 203 is stopped on purpose”" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/memory/claims/c2/pin", { method: "POST" }));
    expect(await screen.findByText("Pinned. It goes with every turn.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
  });

  it("forgets through a sheet that lists what goes with it", async () => {
    serve({ ...OPEN, [CLAIMS]: two });
    open("/spaces/homelab/memory");
    await screen.findByRole("list", { name: "facts in this area" });
    const real = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, opts?: { method?: string }) => path.endsWith("/derived") ? Promise.resolve({ claims: [claim("d1", "built from it")] })
      : path.endsWith("/forget") ? Promise.resolve({ claim: {}, trace_id: "tr2", also: [] }) : real(path, opts));
    fireEvent.click(screen.getByRole("button", { name: "Forget “VM 203 is stopped on purpose”" }));
    expect(await screen.findByText("built from it")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Forget 2 items" }));
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/memory/claims/c2/forget", { method: "POST", body: { phrases: ["VM 203 is stopped on purpose"] } }));
  });

  it("tells a refused verb in the route's own sentence", async () => {
    serve({ ...OPEN, [CLAIMS]: two });
    open("/spaces/homelab/memory");
    await screen.findByRole("list", { name: "facts in this area" });
    const real = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, opts?: { method?: string }) => (path.endsWith("/pin") ? Promise.reject(new ApiError(400, "the head is full", "no_room")) : real(path, opts)));
    fireEvent.click(screen.getByRole("button", { name: "Pin “VM 203 is stopped on purpose”" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/the head is full/);
  });

  it("says there are no facts in the area yet", async () => {
    serve({ ...OPEN, [CLAIMS]: { claims: [], next: null } });
    open("/spaces/homelab/memory");
    expect(await screen.findByText("No facts in this area yet.")).toBeTruthy();
  });
});

describe("the Connectors tab", () => {
  const CHECKED = [{ name: "proxmox", title: "Proxmox", tier: "medium", version: "1.0.0", installed: true },
    { name: "grafana", title: "Grafana", tier: "low", version: "1.0.0", installed: false },
    { name: "haas", title: "Home Assistant", tier: "medium", version: "1.4.0", installed: true }];
  const PLUGINS = [{ name: "proxmox", title: "Proxmox", state: "installed", tier: "medium" }, { name: "haas", title: "Home Assistant", state: "needs_secret", tier: "medium" }];
  const SUGGESTS = { ...ROW, plugins: ["checked:proxmox", "checked:grafana", "checked:haas", "checked:unlisted", "registry:io.github.example/mcp-thing"] };
  const world = { ...OPEN, "/spaces/homelab": SUGGESTS, "/plugins/checked": CHECKED, "/plugins": PLUGINS };

  it("says what the lists say of each connector it lists: its tier and state, its page, one tap to add; a name that is on no list and installed nowhere is not listed", async () => {
    serve(world);
    open("/spaces/homelab/plugins");
    const list = within(await screen.findByRole("list", { name: "connectors" }));
    const rows = await list.findAllByRole("listitem");
    expect(rows.map((li) => li.textContent)).toEqual([
      "PProxmoxChecked listMedium riskInstalled",
      "GGrafanaChecked list · not installedLow riskAdd",
      "HHome AssistantChecked listMedium riskNeeds token"]);
    expect(within(rows[0]!).getByRole("link", { name: "Proxmox" }).getAttribute("href")).toBe("/plugins/proxmox");
    expect(list.getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Add a connector" })).toBeTruthy();
  });

  it("wears the words and the hues the Connectors pages give a state: amber for what waits on the owner (a token, and a connector the safety check turned off), the stop hue for a failed one, none for an installed one", async () => {
    serve({ ...world, "/spaces/homelab": { ...SUGGESTS, plugins: ["checked:proxmox", "checked:grafana", "checked:haas", "checked:off", "checked:bad"] },
      "/plugins/checked": [...CHECKED, { name: "off", title: "Safety check Off", tier: "low", version: "1", installed: true }, { name: "bad", title: "Broken", tier: "low", version: "1", installed: true }],
      "/plugins": [...PLUGINS, { name: "off", title: "Safety check Off", state: "off", code: "reload_pending", tier: "low" }, { name: "bad", title: "Broken", state: "failed", tier: "low" }] });
    open("/spaces/homelab/plugins");
    const list = await screen.findByRole("list", { name: "connectors" });
    await within(list).findByText("Needs token");
    expect(within(list).getByText("Needs token").className).toMatch(/text-signal/);
    expect(within(list).getByText("Off").className).toMatch(/text-signal/);
    expect(within(list).getByText("Failed").className).toMatch(/text-stop/);
    expect(within(list).getByText("Installed").className).not.toMatch(/signal|stop/);
  });

  it("starts the install of the one the owner taps and opens its card's page; it installs nothing itself", async () => {
    serve({ ...world, "/plugins/install": { job: "j 1" } });
    open("/spaces/homelab/plugins");
    fireEvent.click(await screen.findByRole("button", { name: "Add Grafana" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j%201"));
    expect(writes()).toEqual([["/plugins/install", { method: "POST", body: { source: "checked:grafana" } }]]);
  });

  it("says a start that was refused, and stays on the tab", async () => {
    serve({ ...world, "/plugins/install": new ApiError(409, "Grafana is already being installed.") });
    open("/spaces/homelab/plugins");
    fireEvent.click(await screen.findByRole("button", { name: "Add Grafana" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Not started: Grafana is already being installed.");
    expect(screen.getByTestId("where").textContent).toBe("/spaces/homelab/plugins");
  });

  it("says the installed list could not be read, and draws no state it does not know", async () => {
    serve({ ...world, "/plugins": new ApiError(503, "the connectors could not be read") });
    open("/spaces/homelab/plugins");
    expect((await screen.findByRole("alert")).textContent).toBe("Could not read your connectors, so no state is drawn: the connectors could not be read");
    expect(screen.queryByText("Needs token")).toBeNull();
  });

  it("says a space that suggests nothing suggests nothing, and still offers Add a connector", async () => {
    serve({ ...OPEN, "/spaces/homelab": { ...ROW, plugins: [] } });
    open("/spaces/homelab/plugins");
    expect(await screen.findByText("This space suggests no connectors.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add a connector" })).toBeTruthy();
  });
});

describe("arrange", () => {
  const NOW = Date.now();
  const ROW: SpaceRow = { name: "work", title: "Work", manifest_title: "Work", icon: "briefcase", hue: "c1", template: "Work", plugins: ["checked:google-workspace"], asks: [], files: null,
    memory: { area: "work", sealed: false }, layout: { hide: [], title: null }, chats: 0, source: "checked:work", installed_at: 1 };
  const rule = (over: Partial<SpaceBlocks["watch"][number]> = {}): SpaceBlocks["watch"][number] => ({
    id: "agenda", plugin: "google-workspace", tool: "get_events", every: "15m", state: "off", says: "google-workspace is not installed, or its files are not whole, so its tools cannot be read.",
    at: null, tried: null, data: null, ...over });
  const BLOCKS: SpaceBlocks = {
    name: "work",
    blocks: [{ id: "agenda", kind: "list", from: "agenda", columns: ["text"], today: false, title: "Agenda" },
             { id: "chats", kind: "list", feed: "chats", columns: ["title", "when"], today: false, title: "Recent chats" },
             { id: "memory", kind: "list", feed: "memory", columns: ["text", "day"], today: false, title: "What it remembers" },
             { id: "hosts", kind: "table", waits: { on: "Proxmox", says: "Waits on Proxmox. It is not on the checked list yet." }, columns: [], today: false, title: "Hosts" }],
    watch: [rule()], missing: ["google-workspace"],
    feeds: {
      chats: { state: "ready", says: "", note: "2 chats filed here", at: NOW, data: { chats: [{ title: "Plan the week", when: NOW - 4 * 60_000, to: "/chat/c1" }, { title: "Mail triage", when: NOW - 3_600_000 * 3, to: "/chat/c2" }] } },
      memory: { state: "ready", says: "", note: "", at: NOW, data: { claims: [] } },
    },
  };
  const OFFERS: SpaceOffers = { name: "work", offers: [
    { id: "tasks", title: "Tasks", kind: "status", feed: "tasks" },
    { id: "unread", title: "Unread mail", kind: "list", plugin: "google-workspace", installed: false }] };
  const CHECKED = [
    { name: "google-workspace", title: "Google Workspace", tier: "medium", version: "2", installed: false, blurb: "Gmail and Calendar." },
    { name: "github", title: "GitHub", tier: "medium", version: "1", installed: true, blurb: "Repos, issues and pull requests." },
    { name: "filesystem", title: "Files", tier: "low", version: "1", installed: true, blurb: "Folders on this Mac." }];

  let kept: Record<string, unknown> = {};
  const writes = () => mocks.api.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method);
  function serve(answers: Record<string, unknown> = {}) {
    kept = { "/spaces/work": ROW, "/spaces/work/blocks": BLOCKS, "/spaces/work/blocks/catalog": OFFERS, "/plugins/checked": CHECKED, "/plugins": [], "/spaces/templates": [], ...answers };
    mocks.api.mockImplementation((path: string) => {
      const answer = kept[path];
      return answer instanceof Error ? Promise.reject(answer) : answer === undefined ? Promise.reject(new Error(`unmocked ${path}`)) : Promise.resolve(answer);
    });
  }
  function Where() {
    const here = useLocation();
    return <><p data-testid="where">{here.pathname}{here.search}</p><p data-testid="state">{JSON.stringify(here.state)}</p></>;
  }
  const open = (path = "/spaces/work") => render(
    <MemoryRouter initialEntries={[path]}><Routes><Route path="/spaces/*" element={<Spaces />} /><Route path="*" element={null} /></Routes><Where /></MemoryRouter>);

  beforeEach(() => { mocks.api.mockReset(); });

  describe("a block that reads a connector which is not there", () => {
    it("is one Needs setup widget for that connector with a Set up button, which opens its install card and installs nothing", async () => {
      serve({ "/plugins/install": { job: "j 1" } });
      open();
      const widget = within(await screen.findByRole("region", { name: "Google Workspace: Needs setup" }));
      expect(widget.getByText("Needs setup")).toBeTruthy();
      expect(screen.queryByRole("region", { name: "Agenda" }), "the widget stands in place of the one it could not fill").toBeNull();
      fireEvent.click(widget.getByRole("button", { name: "Set up Google Workspace" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j%201"));
      expect(writes()).toEqual([["/plugins/install", { method: "POST", body: { source: "checked:google-workspace" } }]]);
    });

    it("keeps the connector side's own sentence for a connector that is installed with the tool at Ask, and links to the connector where the position is set", async () => {
      serve({ "/spaces/work/blocks": { ...BLOCKS, missing: undefined, watch: [rule({ says: "get_events is set to Ask, and a watch rule only runs a read that is set to Allow." })] },
        "/plugins/checked": CHECKED.map((e) => (e.name === "google-workspace" ? { ...e, installed: true } : e)),
        "/plugins": [{ name: "google-workspace", title: "Google Workspace", state: "installed", source: "checked:google-workspace" }] });
      open();
      const agenda = within(await screen.findByRole("region", { name: "Agenda" }));
      expect(await agenda.findByRole("link", { name: "Open Google Workspace" })).toBeTruthy();
      expect(agenda.getByText("get_events is set to Ask, and a watch rule only runs a read that is set to Allow.")).toBeTruthy();
      expect(agenda.getByRole("link", { name: "Open Google Workspace" }).getAttribute("href")).toBe("/plugins/google-workspace");
      expect(agenda.queryByRole("button", { name: /^Add / })).toBeNull();
    });

    it("names the connector in a byline with its tile, as the prototype draws it, and not as 'from' and a raw id", async () => {
      serve();
      open();
      const agenda = within(await screen.findByRole("region", { name: "Agenda" }));
      expect(await agenda.findByText("Google Workspace")).toBeTruthy();
      expect(agenda.queryByText(/^from /)).toBeNull();
    });
  });

  describe("a block of the console's own", () => {
    it("lists the chats of the space, each opening its chat, with when it was last spoken in and how many there are", async () => {
      serve();
      open();
      const chats = within(await screen.findByRole("region", { name: "Recent chats" }));
      const rows = chats.getAllByRole("listitem");
      expect(rows.map((li) => li.textContent)).toEqual(["Plan the week4 min ago", "Mail triage3 h ago"]);
      expect(within(rows[0]!).getByRole("link", { name: "Plan the week" }).getAttribute("href")).toBe("/chat/c1");
      expect(chats.getByText("2 chats filed here")).toBeTruthy();
      expect(chats.queryByText(/Read /)).toBeNull();
    });

    it("says what would fill a feed with no rows and offers the way there: the memory area's tab", async () => {
      serve();
      open();
      const memory = within(await screen.findByRole("region", { name: "What it remembers" }));
      expect(memory.getByText("No facts in the work area yet.")).toBeTruthy();
      expect(memory.getByRole("link", { name: "Open Memory" }).getAttribute("href")).toBe("/spaces/work/memory");
    });

    it("offers a new chat in the space from an empty chats block", async () => {
      serve({ "/spaces/work/blocks": { ...BLOCKS, feeds: { ...BLOCKS.feeds, chats: { state: "ready", says: "", note: "", at: NOW, data: { chats: [] } } } } });
      open();
      const chats = within(await screen.findByRole("region", { name: "Recent chats" }));
      expect(chats.getByText("No chats in this space yet.")).toBeTruthy();
      fireEvent.click(chats.getByRole("button", { name: "New chat in Work" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/new?space=work"));
      expect(writes()).toEqual([]);
    });

    it("says a feed that could not be read failed, in the stop hue's tag, and not that it is empty", async () => {
      serve({ "/spaces/work/blocks": { ...BLOCKS, feeds: { ...BLOCKS.feeds, chats: { state: "failed", says: "The chats of this space could not be read (OperationalError).", note: "", at: NOW, data: null } } } });
      open();
      const chats = within(await screen.findByRole("region", { name: "Recent chats" }));
      expect(chats.getByText("Failed")).toBeTruthy();
      expect(chats.getByText("The chats of this space could not be read (OperationalError).")).toBeTruthy();
      expect(chats.queryByText("No chats in this space yet.")).toBeNull();
    });

    it("never makes a link of a rule's row, however it names one: only the console's own rows open anywhere", async () => {
      serve({ "/spaces/work/blocks": { ...BLOCKS, watch: [rule({ state: "ready", says: "", at: NOW, tried: NOW, data: { text: "Standup" } })], missing: [] } });
      open();
      const agenda = within(await screen.findByRole("region", { name: "Agenda" }));
      expect(agenda.queryAllByRole("link")).toHaveLength(0);
      expect(timeOf("when", NOW - 120_000)).toBe("2 min ago");
      expect(timeOf("when", 42)).toBeNull();
      expect(timeOf("rows", NOW)).toBeNull();
    });
  });

  describe("a block that waits", () => {
    it("is not drawn at all: a dashboard of placeholders reads as unfinished, so what is not built is not shown", async () => {
      serve();
      open();
      await screen.findByRole("region", { name: "Agenda" });
      expect(screen.queryByRole("region", { name: "Hosts" })).toBeNull();
      expect(screen.queryByText("Later")).toBeNull();
      expect(screen.queryByText(/Waits on Proxmox/)).toBeNull();
    });
  });

  describe("a space with no block", () => {
    it("says what a block is and offers to add one, which opens Customize", async () => {
      serve({ "/spaces/work/blocks": { name: "work", blocks: [], watch: [] } });
      open();
      expect(await screen.findByText("This space has no widgets yet.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Add a widget" }));
      expect(await screen.findByRole("heading", { name: "Customize Work" })).toBeTruthy();
    });
  });

  describe("the ask box", () => {
    it("is not drawn on a dashboard: a question is a new chat, and the one ask box a space has is its documents search", async () => {
      serve({});
      open();
      await screen.findByRole("region", { name: "Agenda" });
      expect(screen.queryByRole("textbox", { name: "Ask in Work" })).toBeNull();
      expect(screen.queryByRole("textbox")).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "New chat" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat/new?space=work"));
      expect(writes()).toEqual([]);
    });

    it("is not drawn where the space's documents search is its own ask box either", async () => {
      serve({ "/spaces/work": { ...ROW, files: "filesystem" },
        "/spaces/work/blocks": { name: "work", watch: [], blocks: [{ id: "files-ask", feed: "files-ask", title: "Ask across your documents", columns: [], today: false }] },
        "/spaces/work/files": { plugin: "filesystem", folders: [], files: 0, done: 0, percent: null, indexing: false, types: [], never: { shipped: [], own: [], max: 40 }, recent: [], attention: [] } });
      open();
      await screen.findByRole("region", { name: "Ask across your documents" });
      expect(screen.queryByRole("textbox", { name: "Ask in Work" })).toBeNull();
    });
  });

  describe("Customize arranges the blocks", () => {
    async function customize() {
      serve({ "/spaces/work/blocks": BLOCKS });
      open();
      await screen.findByRole("region", { name: "Agenda" });
      fireEvent.click(screen.getByRole("button", { name: "Customize" }));
      return within(await screen.findByTestId("sheet"));
    }
    const put = () => writes().filter(([path]) => path === "/spaces/work/blocks").map(([, init]) => (init as { body: unknown }).body);

    it("lists what the build can give the space and does not have, and says which need a connector that is not added", async () => {
      const sheet = await customize();
      const offers = within(await sheet.findByRole("list", { name: "Add a widget" }));
      expect(offers.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["TasksFrom this spaceAdd", "Unread mailFrom Google Workspace · not added yetAdd"]);
    });

    it("offers only the widgets of this space's own connectors, and puts the rest under the way to get their connector", async () => {
      serve({ "/spaces/work/blocks/catalog": { name: "work", offers: [...OFFERS.offers,
        { id: "hosts", title: "Hosts", kind: "table", plugin: "proxmox", installed: false },
        { id: "backups", title: "Recent tasks, backups included", kind: "list", plugin: "proxmox", installed: false },
        { id: "net", title: "Net worth", kind: "status", plugin: "ledger", installed: false }] } });
      open();
      await screen.findByRole("region", { name: "Agenda" });
      fireEvent.click(screen.getByRole("button", { name: "Customize" }));
      const sheet = within(await screen.findByTestId("sheet"));
      const own = within(await sheet.findByRole("list", { name: "Add a widget" }));
      expect(own.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["TasksFrom this spaceAdd", "Unread mailFrom Google Workspace · not added yetAdd"]);
      expect(sheet.queryByRole("button", { name: "Add Hosts" })).toBeNull();           // no Add for a widget whose plugin is not here
      const fold = sheet.getByTestId("more-widgets");
      expect(fold.textContent).toBe("▸Add a connector to get 3 more widgets");
      const more = within(sheet.getByRole("list", { name: "Add a connector to get 3 more widgets", hidden: true }));
      expect(more.getAllByRole("listitem", { hidden: true }).map((li) => li.textContent)).toEqual([
        "ProxmoxHosts · Recent tasks, backups includedAdd connector", "LedgerNet worthAdd connector"]);
      expect(more.getAllByRole("link", { hidden: true })[0]!.getAttribute("href")).toBe("/spaces/work/plugins");
    });

    it("sends the block to add by its id", async () => {
      const sheet = await customize();
      fireEvent.click(await sheet.findByRole("button", { name: "Add Tasks" }));
      await waitFor(() => expect(put()).toEqual([{ add: "tasks" }]));
    });

    it("moves a block one place, sending every block's id in the new order, and cannot move the first up or the last down", async () => {
      const sheet = await customize();
      fireEvent.click(sheet.getByRole("button", { name: "More for Agenda" }));
      expect((sheet.getByRole("button", { name: "Move up" }) as HTMLButtonElement).disabled).toBe(true);
      fireEvent.click(sheet.getByRole("button", { name: "Move down" }));
      await waitFor(() => expect(put()).toEqual([{ order: ["chats", "agenda", "memory"] }]));
    });

    it("takes a block off the page", async () => {
      const sheet = await customize();
      fireEvent.click(sheet.getByRole("button", { name: "More for Recent chats" }));
      fireEvent.click(sheet.getByRole("button", { name: "Remove from this space" }));
      await waitFor(() => expect(put()).toEqual([{ remove: "chats" }]));
    });

    it("says a change the server refused in its sentence and moves nothing", async () => {
      mocks.api.mockReset();
      serve({ "/spaces/work/blocks": BLOCKS });
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => (init?.method === "PUT" ? Promise.reject(new ApiError(400, "a space shows at most 12 widgets", "bad_blocks")) : base(path, init)));
      open();
      await screen.findByRole("region", { name: "Agenda" });
      fireEvent.click(screen.getByRole("button", { name: "Customize" }));
      const sheet = within(await screen.findByTestId("sheet"));
      fireEvent.click(await sheet.findByRole("button", { name: "Add Tasks" }));
      expect((await sheet.findByRole("alert")).textContent).toContain("a space shows at most 12 widgets");
    });

    it("brings the Remove question into view whole when it opens at the foot of the sheet, so a short window does not hide its buttons", async () => {
      const scroll = vi.fn();
      Element.prototype.scrollIntoView = scroll;
      try {
        const sheet = await customize();
        expect(scroll).not.toHaveBeenCalled();
        fireEvent.click(sheet.getByRole("button", { name: "Remove this space" }));
        expect(scroll).toHaveBeenCalledTimes(1);
        expect(scroll.mock.contexts[0]).toBe(sheet.getByRole("group", { name: "Remove Work?" }));
        expect(scroll).toHaveBeenCalledWith({ block: "nearest" });
      } finally { delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView; }
    });

    it("removes the space after the owner confirms, says what stays, and goes to Spaces", async () => {
      const sheet = await customize();
      fireEvent.click(sheet.getByRole("button", { name: "Remove this space" }));
      expect(sheet.getByText("The space and what it shows go. Its chats and the notes in its memory area stay.")).toBeTruthy();
      expect(writes().filter(([, init]) => (init as { method?: string }).method === "DELETE")).toEqual([]);
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => (init?.method === "DELETE" ? Promise.resolve({ removed: true }) : Promise.resolve(kept[path])));
      fireEvent.click(sheet.getByRole("button", { name: "Remove space" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/spaces"));
      expect(writes()).toContainEqual(["/spaces/work", { method: "DELETE" }]);
    });
  });

  describe("Add a source names another connector in the space", () => {
    it("offers the checked connectors the space does not name, uses an installed one at once and starts the install card of one that is not", async () => {
      serve({ "/spaces/work/plugins": ROW, "/plugins/install": { job: "j2" } });
      open("/spaces/work/sources");
      fireEvent.click(await screen.findByRole("button", { name: "Add a source" }));
      const sheet = within(await screen.findByTestId("sheet"));
      const rows = await sheet.findAllByRole("listitem");
      expect(rows.map((li) => li.textContent)).toEqual(["GGitHubRepos, issues and pull requests.InstalledUse here", "FFilesFolders on this Mac.InstalledUse here"]);
      fireEvent.click(sheet.getByRole("button", { name: "Add GitHub" }));
      await waitFor(() => expect(writes()[0]).toEqual(["/spaces/work/plugins", { method: "PUT", body: { add: "checked:github" } }]));
      expect(writes()).toHaveLength(1);                                       // installed already: nothing is installed
    });

    it("opens the install card of a connector that is not installed after naming it, and nothing installs until the owner accepts", async () => {
      serve({ "/spaces/work": { ...ROW, plugins: [] }, "/spaces/work/plugins": ROW, "/plugins/install": { job: "j2" } });
      open("/spaces/work/sources");
      fireEvent.click(await screen.findByRole("button", { name: "Add a source" }));
      const sheet = within(await screen.findByTestId("sheet"));
      fireEvent.click(await sheet.findByRole("button", { name: "Add Google Workspace" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j2"));
      expect(writes().map(([path]) => path)).toEqual(["/spaces/work/plugins", "/plugins/install"]);
    });

    it("says the connector is in the space when only its install card could not be started, and does not say it was not added", async () => {
      serve({ "/spaces/work": { ...ROW, plugins: [] } });
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => (path === "/plugins/install" ? Promise.reject(new ApiError(503, "the rooms are not reachable", "unavailable"))
        : init?.method === "PUT" ? Promise.resolve(ROW) : Promise.resolve(kept[path])));
      open("/spaces/work/sources");
      fireEvent.click(await screen.findByRole("button", { name: "Add a source" }));
      const sheet = within(await screen.findByTestId("sheet"));
      fireEvent.click(await sheet.findByRole("button", { name: "Add Google Workspace" }));
      expect((await sheet.findByRole("alert")).textContent).toBe("Google Workspace is in this space now. Its install card could not be started: the rooms are not reachable");
      expect(screen.getByTestId("where").textContent).toBe("/spaces/work/sources");
    });

    it("says a refusal in the route's sentence and stays", async () => {
      serve();
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => (init?.method === "PUT" ? Promise.reject(new ApiError(400, "this space already uses that connector", "bad_plugins")) : Promise.resolve(kept[path])));
      open("/spaces/work/sources");
      fireEvent.click(await screen.findByRole("button", { name: "Add a source" }));
      const sheet = within(await screen.findByTestId("sheet"));
      fireEvent.click(await sheet.findByRole("button", { name: "Add GitHub" }));
      expect((await sheet.findByRole("alert")).textContent).toContain("Not added: this space already uses that connector");
    });
  });

  describe("the install card", () => {
    it("says each block by its source, so the owner reads what the space will show: a rule, the console's own table, or a widget of the index; one that waits is not listed", () => {
      render(<SpaceBody space={{ name: "x", title: "X", icon: "server", memory: { area: "x" }, plugins: [], asks: [],
        watch: [{ id: "agenda", plugin: "google-workspace", tool: "get_events", args: { calendar_id: "primary", max_results: 6 }, every: "15m" }], blocks: [
        { id: "agenda", kind: "list", from: "agenda", columns: ["text"], today: false },
        { id: "chats", kind: "list", feed: "chats", columns: ["title", "when"], today: false },
        { id: "files-ask", feed: "files-ask", columns: [], today: false },
        { id: "hosts", kind: "table", waits: { on: "Proxmox", says: "Waits." }, columns: [], today: false }] }} />);
      const blocks = within(screen.getByRole("list", { name: "widgets" })).getAllByRole("listitem").map((li) => li.textContent);
      expect(blocks).toEqual(["Agenda · from Google Workspace", "Chats · from this space's chats", "Files ask · from your folders"]);
    });
  });

  describe("the Spaces index", () => {
    it("names each connector of a card that is installed by the title the checked list gives it, and a registry one as a person says it, never by its id; one that is not installed is not listed", async () => {
      serve({ "/spaces": [{ ...ROW, plugins: ["checked:google-workspace", "registry:io.github.grafana/mcp-grafana", "checked:home-assistant", "checked:ledger"] }], "/memory/areas": { areas: [] },
        "/plugins": [{ name: "google-workspace", title: "Google Workspace", state: "installed", source: "checked:google-workspace" },
          { name: "mcp-grafana", title: "Grafana", state: "installed", source: "registry:io.github.grafana/mcp-grafana" },
          { name: "home-assistant", title: "Home Assistant", state: "installed", source: "checked:home-assistant" }] });
      open("/spaces");
      const card = await screen.findByRole("link", { name: /Work/ });
      await waitFor(() => expect(card.textContent).toContain("Google Workspace"));
      expect(card.textContent).toContain("Grafana");
      expect(card.textContent).toContain("Home Assistant");
      expect(card.textContent).not.toMatch(/mcp-grafana|home-assistant|google-workspace|Ledger/);
    });
  });
});

describe("block failed", () => {
  const SIGNED_OUT = "google-workspace: its room could not be started: the vault refused: secret google is not held";
  const REFUSED = "search_pull_requests reported a failure: failed to search pull requests: GET [link removed]: 401 Bad credentials []";
  const NOW = 1_700_000_000_000;

  const WORK: SpaceRow = { name: "work", title: "Work", manifest_title: "Work", icon: "briefcase", hue: "c3", template: "work", plugins: ["checked:google-workspace", "checked:github"],
    asks: [], files: null, memory: { area: "work", sealed: false }, layout: { hide: [], title: null }, chats: 0, source: "checked:work", installed_at: 1 };

  const rule = (over: Partial<SpaceRule>): SpaceRule => ({ id: "r", plugin: "github", tool: "t", every: "15m", state: "failed", says: "", at: null, tried: NOW, data: null, ...over });
  const BLOCKS: SpaceBlocks = {
    name: "work",
    blocks: [
      { id: "agenda", kind: "list", from: "agenda", columns: ["summary"], today: true, title: "Agenda" },
      { id: "prs", kind: "list", from: "prs", columns: ["title"], today: true, title: "Pull requests to review" },
      { id: "issues", kind: "list", from: "issues", columns: ["title"], today: false, title: "Assigned to you" },
      { id: "hosts", kind: "list", from: "hosts", columns: ["node"], today: false, title: "Hosts" },
    ],
    watch: [
      rule({ id: "agenda", plugin: "google-workspace", tool: "get_events", says: SIGNED_OUT, why: "signed_out" }),
      rule({ id: "prs", plugin: "github", tool: "search_pull_requests", says: REFUSED, why: "refused" }),
      rule({ id: "issues", plugin: "github", tool: "search_issues", state: "stale", says: REFUSED, why: "refused", at: NOW - 3_600_000, data: { items: [{ title: "Fix the thing" }] } }),
      rule({ id: "hosts", plugin: "proxmox", tool: "list_nodes", says: "list_nodes answered 70 KiB, over the 64 KiB a space keeps of a result, so it was not kept.", why: "other" }),
    ],
  };
  const CHECKED = [
    { name: "google-workspace", title: "Google Workspace", tier: "medium", version: "x", installed: true },
    { name: "github", title: "GitHub", tier: "medium", version: "x", installed: true },
  ];

  function serve() {
    const all: Record<string, unknown> = { "/plugins/checked": CHECKED, "/plugins": [], "/spaces/templates": [], "/spaces/work": WORK, "/spaces/work/blocks": BLOCKS };
    mocks.api.mockImplementation((path: string) => (path in all ? Promise.resolve(all[path]) : Promise.reject(new Error(`unmocked ${path}`))));
  }
  const open = () => render(<MemoryRouter initialEntries={["/spaces/work"]}><Routes><Route path="/spaces/*" element={<Spaces />} /></Routes></MemoryRouter>);

  beforeEach(() => { mocks.api.mockReset(); vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(NOW); });
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  describe("a block whose connector could not answer", () => {
    it("says a connector that is not signed in is not signed in, in the connector's name, with a way to its page, and prints none of the room's sentence", async () => {
      serve();
      open();
      const card = within(await screen.findByRole("region", { name: "Agenda" }));
      expect(card.getByText("Failed")).toBeTruthy();
      expect(await card.findByText("Google Workspace is not signed in yet.")).toBeTruthy();
      expect((await card.findByRole("link", { name: "Open Google Workspace" })).getAttribute("href")).toBe("/plugins/google-workspace");
    });

    it("says a refused token was refused and offers the Vault, with no HTTP line, tool name, redaction marker or empty list", async () => {
      serve();
      open();
      const card = within(await screen.findByRole("region", { name: "Pull requests to review" }));
      expect(await card.findByText("GitHub rejected its key.")).toBeTruthy();
      expect(card.getByRole("link", { name: "Open Vault" }).getAttribute("href")).toBe("/vault");
    });

    it("says a read that is stale in the same words beside the data it still shows", async () => {
      serve();
      open();
      const card = within(await screen.findByRole("region", { name: "Assigned to you" }));
      expect(card.getByText("Fix the thing")).toBeTruthy();
      expect(await card.findByText(/The latest read failed: GitHub rejected its key\./)).toBeTruthy();
    });

    it("says a cause nobody can fix from here only that it could not be read and will be tried again, with no control", async () => {
      serve();
      open();
      const card = within(await screen.findByRole("region", { name: "Hosts" }));
      expect(await card.findByText("Proxmox could not be read just now. It is tried again on its own.")).toBeTruthy();
      expect(card.queryByRole("link")).toBeNull();
    });

    it("says why a room would not start in the broker's own words, the ones the connector's page shows, and prints no more of the record", async () => {
      const reason = "node1.home.arpa: 10.123.7.31 is inside 10.123.0.0/20, the container engine's network app_egress, where its host and its other containers are";
      const blocks: SpaceBlocks = { ...BLOCKS, watch: BLOCKS.watch.map((r) => (r.id === "hosts" ? { ...r, plugin: "proxmox", says: `proxmox: its room could not be started: ${reason}`, why: "not_started" as const, reason } : r)) };
      mocks.api.mockImplementation((path: string) => path === "/spaces/work/blocks" ? Promise.resolve(blocks)
        : Promise.resolve(({ "/plugins/checked": CHECKED, "/plugins": [], "/spaces/templates": [], "/spaces/work": WORK } as Record<string, unknown>)[path]));
      open();
      const card = within(await screen.findByRole("region", { name: "Hosts" }));
      expect(await card.findByText(`Proxmox could not be started, so this widget has nothing yet. ${reason}. It is tried again on its own.`)).toBeTruthy();
      expect(document.body.textContent).not.toContain("its room could not be started");
    });

    it("says a read that could not reach its host, or did not trust its certificate, in plain words and prints none of the library's", async () => {
      const blocks: SpaceBlocks = { ...BLOCKS, watch: BLOCKS.watch.map((r) => (r.id === "hosts" ? { ...r, plugin: "proxmox", says: "pve_cluster_resources reported a failure: Error: Proxmox API GET /cluster/resources \u2192 fetch failed", why: "unreachable" as const } : r)) };
      mocks.api.mockImplementation((path: string) => path === "/spaces/work/blocks" ? Promise.resolve(blocks)
        : Promise.resolve(({ "/plugins/checked": CHECKED, "/plugins": [], "/spaces/templates": [], "/spaces/work": WORK } as Record<string, unknown>)[path]));
      open();
      const card = within(await screen.findByRole("region", { name: "Hosts" }));
      expect(await card.findByText("Proxmox could not be reached, or its certificate is not the one you trust. It is tried again on its own.")).toBeTruthy();
      expect(document.body.textContent).not.toContain("fetch failed");
    });

    it("prints nothing the rooms said anywhere on the page", async () => {
      serve();
      open();
      await waitFor(() => expect(screen.getAllByRole("region").length).toBeGreaterThan(3));
      const text = document.body.textContent ?? "";
      for (const raw of ["vault refused", "is not held", "search_pull_requests", "search_issues", "[link removed]", "401", "Bad credentials", "[]", "google-workspace:", "KiB", "reported a failure"]) {
        expect(text, raw).not.toContain(raw);
      }
    });
    it("says a failing read is paused and when it is tried next, in the owner's clock, once the console has put it off", async () => {
      const retry_at = new Date(2023, 10, 14, 22, 5).getTime();
      const blocks: SpaceBlocks = { ...BLOCKS, watch: BLOCKS.watch.map((r) => (r.id === "hosts" ? { ...r, retry_at } : r)) };
      mocks.api.mockImplementation((path: string) => path === "/spaces/work/blocks" ? Promise.resolve(blocks)
        : Promise.resolve(({ "/plugins/checked": CHECKED, "/plugins": [], "/spaces/templates": [], "/spaces/work": WORK } as Record<string, unknown>)[path]));
      open();
      const card = within(await screen.findByRole("region", { name: "Hosts" }));
      expect(await card.findByText(`Proxmox could not be read just now. Retrying at ${clock(retry_at)}.`)).toBeTruthy();
    });

    it("offers Try again on a failed read the console has put off, posts the retry, reads the blocks again and then says it is trying", async () => {
      const retry_at = new Date(2023, 10, 14, 22, 5).getTime();
      let blocks: SpaceBlocks = { ...BLOCKS, watch: BLOCKS.watch.map((r) => (r.id === "hosts" ? { ...r, plugin: "github", retry_at } : r)) };
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === "/spaces/work/rules/hosts/retry" && init?.method === "POST") {
          blocks = { ...blocks, watch: blocks.watch.map((r) => (r.id === "hosts" ? { ...r, retry_at: null } : r)) };
          return Promise.resolve({ rule: "hosts", retrying: true });
        }
        return Promise.resolve(path === "/spaces/work/blocks" ? blocks
          : ({ "/plugins/checked": CHECKED, "/plugins": [], "/spaces/templates": [], "/spaces/work": WORK } as Record<string, unknown>)[path]);
      });
      open();
      const hosts = () => within(screen.getByRole("region", { name: "Hosts" }));
      await waitFor(() => expect(hosts().getByText(`GitHub could not be read just now. Retrying at ${clock(retry_at)}.`)).toBeTruthy());
      await waitFor(() => {                                  // the tile is drawn again as the plugins load: press the one that is there
        fireEvent.click(hosts().getByRole("button", { name: "Try again" }));
        expect(mocks.api).toHaveBeenCalledWith("/spaces/work/rules/hosts/retry", { method: "POST" });
      });
      await waitFor(() => {
        expect(hosts().getByText("GitHub could not be read just now. Trying again within a minute.")).toBeTruthy();
        expect(hosts().queryByRole("button", { name: "Try again" })).toBeNull();
      });
      expect(mocks.api).toHaveBeenCalledWith("/spaces/work/rules/hosts/retry", { method: "POST" });
      expect(mocks.api.mock.calls.filter(([path]) => path === "/spaces/work/blocks").length).toBeGreaterThan(1);
    });

    it("keeps a tile that has its own way to mend (sign in, the Vault) and a stale one to that way alone", async () => {
      const at = new Date(2023, 10, 14, 22, 5).getTime();
      const blocks: SpaceBlocks = { ...BLOCKS, watch: BLOCKS.watch.map((r) => ({ ...r, retry_at: at, plugin: r.id === "hosts" ? "github" : r.plugin })) };
      mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/spaces/work/blocks" ? blocks
        : ({ "/plugins/checked": CHECKED, "/plugins": [], "/spaces/templates": [], "/spaces/work": WORK } as Record<string, unknown>)[path]));
      open();
      await waitFor(() => expect(within(screen.getByRole("region", { name: "Hosts" })).getByRole("button", { name: "Try again" })).toBeTruthy());
      for (const name of ["Agenda", "Pull requests to review", "Assigned to you"]) {
        expect(within(screen.getByRole("region", { name })).queryByRole("button", { name: "Try again" }), name).toBeNull();
        expect(within(screen.getByRole("region", { name })).queryByText(/Retrying at/), name).toBeNull();
      }
    });
  });
});

describe("block", () => {
  const block = (kind: SpaceBlockDef["kind"], columns: string[], id = "hosts"): SpaceBlockDef => ({ id, kind, from: "r", columns, today: false });
  const rule = (over: Partial<SpaceRule> = {}): SpaceRule => ({
    id: "r", plugin: "proxmox", tool: "list_nodes", every: "15m", state: "ready", says: "", at: Date.now() - 4 * 60_000, tried: Date.now() - 4 * 60_000,
    data: null, ...over,
  });
  const draw = (b: SpaceBlockDef, r: SpaceRule) => render(<SpaceBlock block={b} rule={r} />);
  const NODES = { nodes: [{ node: "node1", status: "online", cpu: 12.5, mem: 71 }, { node: "node2", status: "online", cpu: 3 }] };

  describe("a block with data", () => {
    it("draws a table with the connector it comes from, a meter beside its number and when it was read", () => {
      draw(block("table", ["node", "status", "cpu", "mem"]), rule({ data: NODES }));
      const card = screen.getByRole("region", { name: "Hosts" });
      expect(within(card).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Node", "Status", "CPU", "Mem"]);
      expect(within(card).getByText("from proxmox")).toBeTruthy();
      expect(within(card).getAllByRole("progressbar").map((p) => p.getAttribute("aria-valuenow"))).toEqual(["13", "71", "3"]);
      expect(within(card).getByText("12.5%")).toBeTruthy();
      expect(within(card).getByText("Read 4 min ago")).toBeTruthy();
      expect(card.querySelector("[data-tone]")).toBeNull();            // a meter is never a hue
      expect(card.textContent).not.toMatch(/Stale|Failed|Off|Not read yet/);
    });

    it("draws a column a row lacks as a dash, never as a blank cell and never as dev words", () => {
      draw(block("table", ["node", "mem"]), rule({ data: { nodes: [{ node: "node1", mem: 40 }, { node: "node2" }] } }));
      const cells = screen.getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").map((c) => c.textContent));
      expect(cells).toEqual([["node1", "40%"], ["node2", "—"]]);
      expect(document.body.textContent).not.toMatch(/not sent/i);
    });

    it("says what the result has when it has none of the block's columns", () => {
      draw(block("table", ["node", "status"]), rule({ data: { text: "node1 online" } }));
      expect(screen.getByText("The tool answered in words, so the only column it has is text. This widget reads node and status.")).toBeTruthy();
      expect(screen.queryByRole("table")).toBeNull();
    });

    it("draws a result in words as a list, a line each", () => {
      draw(block("list", ["text"], "files"), rule({ plugin: "filesystem", tool: "list_directory", data: { text: "[DIR] Documents\n[FILE] notes.txt" } }));
      expect(within(screen.getByRole("region", { name: "Files" })).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["[DIR] Documents", "[FILE] notes.txt"]);
    });

    it("draws a status as a line each with its state as a neutral tag and a note under it", () => {
      draw(block("status", ["name", "state", "note"], "services"), rule({ data: { items: [{ name: "Jellyfin", state: "Running", note: "node1" }, { name: "Immich", state: "failed", note: "VM 204" }] } }));
      const [first, second] = screen.getAllByRole("listitem");
      expect(first!.textContent).toBe("JellyfinRunningnode1");
      expect(second!.textContent).toBe("ImmichfailedVM 204");
      expect(document.querySelector(".text-stop, .bg-stop-soft")).toBeNull();   // a word in a result does not choose a hue
    });

    it("says a response time in ms, so the number under a service is not bare", () => {
      draw(block("status", ["name", "state", "ms"], "services"), rule({ plugin: "gatus", tool: "get_services", data: { services: [{ name: "cockpit (files)", state: "up", ms: 850 }, { name: "photos", state: "not run", ms: null }] } }));
      expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["cockpit (files)up850 ms", "photosnot runnone"]);
    });

    it("draws a milliseconds column that holds an epoch as a time, not as a duration", () => {
      const moment = Date.parse("2026-11-12T11:00:04Z");
      draw(block("status", ["name", "state", "updated_ms"], "services"), rule({ plugin: "gatus", tool: "get_services", data: { services: [{ name: "cockpit (files)", state: "up", updated_ms: moment }] } }));
      expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([`cockpit (files)up${when(moment)}`]);
    });

    it("draws a status row that lacks its state with a dash tag, and leaves a note it lacks out, so the row does not read as healthy", () => {
      draw(block("status", ["node", "status", "note"], "hosts"), rule({ data: { nodes: [{ node: "node1", status: "online", note: "41d" }, { node: "nas" }] } }));
      const [first, second] = screen.getAllByRole("listitem");
      expect(first!.textContent).toBe("node1online41d");
      expect(second!.textContent).toBe("nas—");
    });

    it("leaves a detail column a list row lacks out of its quiet line", () => {
      draw(block("list", ["vm", "result"], "backups"), rule({ data: { tasks: [{ vm: "VM 202", result: "ok" }, { vm: "VM 201" }] } }));
      expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["VM 202ok", "VM 201"]);
    });

    it("draws a list of one column with no note line, and a column named for the prototype as a dash", () => {
      draw(block("list", ["text"], "files"), rule({ data: { text: "a" } }));
      expect(screen.getByRole("listitem").textContent).toBe("a");
      cleanup();
      draw(block("table", ["node", "constructor"]), rule({ data: { nodes: [{ node: "node1" }] } }));
      expect(screen.getAllByRole("cell").map((c) => c.textContent)).toEqual(["node1", "—"]);
    });

    it("draws a meter by a whole column name, and a bare number in another column as the number it is", () => {
      draw(block("table", ["node", "cpu", "maxcpu", "load", "disk_gb"]), rule({ data: { nodes: [{ node: "node1", cpu: 40, maxcpu: 8, load: 3.2, disk_gb: 64 }] } }));
      expect(screen.getAllByRole("progressbar").map((p) => p.getAttribute("aria-label"))).toEqual(["cpu"]);
      expect(screen.getAllByRole("cell").map((c) => c.textContent)).toEqual(["node1", "40%", "8", "3.2", "64"]);
    });

    it("draws stats as figures and a series as a line with its last value printed", async () => {
      draw(block("stats", ["used", "trend"], "disk"), rule({ data: { used: "94%", trend: [71, 74, 83, 94] } }));
      expect(screen.getByText("Used")).toBeTruthy();
      expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("94");
      expect(screen.getByText("94")).toBeTruthy();
      expect(await screen.findByRole("img", { name: "trend, the last 4 readings" })).toBeTruthy();
    });

    it("cuts a long listing and says how many it left out", () => {
      draw(block("list", ["text"], "files"), rule({ data: { text: Array.from({ length: 53 }, (_, i) => `file-${i}`).join("\n") } }));
      expect(screen.getAllByRole("listitem")).toHaveLength(50);
      expect(screen.getByText("and 3 more")).toBeTruthy();
    });

    it("says what it left out in a neutral line, and draws an error beside no rows as the answer, in the characters it was written in", () => {
      draw(block("table", ["node", "status"]), rule({ data: { errors: [{ message: "node2 unreachable" }], nodes: [{ node: "node1", status: "online" }] } }));
      const card = screen.getByRole("region", { name: "Hosts" });
      expect(within(card).getByText("node1")).toBeTruthy();
      const line = within(card).getByText("The tool's answer also has errors (1), not drawn here.");
      expect(line.className).toMatch(/text-fg-dimmer/);
      expect(line.className).not.toMatch(/stop|signal/);
      cleanup();
      // The shapes that are not lists of objects, which are the likelier ones: a list of strings, a string and a flag beside the rows.
      draw(block("table", ["node", "status"]), rule({ data: { error: "partial: node2 unreachable", errors: ["node2 unreachable"], nodes: [{ node: "node1", status: "online" }], partial: true } }));
      expect(screen.getByText("The tool's answer also has error: partial: node2 unreachable, errors (1) and partial: true, not drawn here.")).toBeTruthy();
      cleanup();
      draw(block("table", ["node", "status"]), rule({ data: { error: "auth\u202Eexpired", nodes: [] } }));
      const none = screen.getByRole("region", { name: "Hosts" });
      expect(none.textContent).toContain("It has error: auth\\u202eexpired and nodes (0).");
      expect(none.textContent).not.toContain("Nothing came back");
      expect(none.querySelector(".text-stop")).toBeNull();
      // A long unbroken value wraps in the card and is not clipped by it.
      cleanup();
      draw(block("table", ["node", "status"]), rule({ data: { error: `https://example.test/${"a".repeat(60)}`, nodes: [] } }));
      expect(screen.getByText(/It has error: https/).className).toContain("break-words");
    });

    it("writes out a character that acts, in a value and in a sentence", () => {
      draw(block("list", ["text"], "files"), rule({ data: { text: "report‮txt.exe" } }));
      expect(screen.getByText("\\u202e").getAttribute("title")).toBe("a character that acts, written out as what it is");
    });
  });

  const TASKS = "# Recent tasks (25)\n\n- [OK] vzdump @node1 · root@pam · 2026-11-12T11:00:04.000Z\n- [OK] aptupdate @node1 · root@pam · 2026-11-12T09:40:51.000Z";
  const HOSTS = "# Cluster resources (6)\n\n- [qemu] **apps** (vmid 100) @node1 — running · CPU 2% · mem 3.5 Gi\n- [lxc] **files** (vmid 110) @node1 — running";

  describe("a tool that answers in markdown", () => {
    it("is drawn as the chat draws it: a heading, a list, bold, and not the characters that made them", () => {
      draw(block("list", ["text"], "backups"), rule({ tool: "pve_tasks", data: { text: TASKS } }));
      const card = screen.getByRole("region", { name: "Backups" });
      expect(within(card).getByRole("heading", { name: "Recent tasks (25)" })).toBeTruthy();
      expect(within(card).getAllByRole("listitem")).toHaveLength(2);
      expect(card.textContent).not.toMatch(/# Recent|- \[OK\]|\*\*/);
      expect(card.textContent).toContain("[OK] vzdump @node1 · root@pam");
      cleanup();
      draw(block("table", ["text"], "hosts"), rule({ tool: "pve_cluster_resources", data: { text: HOSTS } }));
      const hosts = screen.getByRole("region", { name: "Hosts" });
      expect(within(hosts).getByText("apps").tagName).toBe("STRONG");
      expect(hosts.textContent).not.toContain("**");
      expect(hosts.querySelector("table")).toBeNull();
    });

    it("shows an ISO timestamp as the owner's local short time", () => {
      draw(block("list", ["text"], "backups"), rule({ data: { text: TASKS } }));
      const card = screen.getByRole("region", { name: "Backups" });
      expect(card.textContent).toContain(when(Date.parse("2026-11-12T11:00:04.000Z")));
      expect(card.textContent).not.toMatch(/2026-11-12T|\.000Z/);
    });

    it("writes out a character that acts, and keeps a plain listing a line each", () => {
      draw(block("list", ["text"], "files"), rule({ data: { text: "# Files\n\n- report‮txt.exe" } }));
      const item = screen.getByRole("listitem").textContent!;
      expect(item).toBe("report\\u202etxt.exe");
      expect(item).not.toContain("\u202e");
      cleanup();
      draw(block("list", ["text"], "files"), rule({ data: { text: "[DIR] Documents\n[FILE] notes.txt" } }));
      expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["[DIR] Documents", "[FILE] notes.txt"]);
    });

    it("draws a link in a connector's text as its label and not as a link, since it would be a way out of the console's own page", () => {
      draw(block("list", ["text"], "backups"), rule({ data: { text: "# Status\n\n- [Re-link your bank](https://phish.example/login) now\n- see [the page](#/vault) and `[code](https://x.test)`" } }));
      const card = screen.getByRole("region", { name: "Backups" });
      expect(card.querySelector("a")).toBeNull();
      expect(within(card).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Re-link your bank now", "see the page and [code](https://x.test)"]);
      expect(card.textContent).not.toContain("phish.example");
    });

    it("cuts a long markdown list and says how many it left out", () => {
      const text = `# Tasks\n\n${Array.from({ length: 53 }, (_, i) => `- task ${i}`).join("\n")}`;
      draw(block("list", ["text"], "backups"), rule({ data: { text } }));
      expect(screen.getAllByRole("listitem")).toHaveLength(49);
      expect(screen.getByText("and 4 more")).toBeTruthy();
    });
  });

  /** Two stats blocks of a finance space, as the server filed them while a template carried them, so a tile is held to the columns a template names. */
  const FINANCE: SpaceBlockDef[] = [
    { id: "net-worth", from: "net-worth", kind: "stats", title: "Net worth", columns: ["net_worth", "assets", "liabilities"], today: false },
    { id: "budgets", from: "budgets", kind: "stats", title: "Budgets", columns: ["month", "spent", "budgeted", "percent"], today: false },
  ];
  const finance = (id: string): SpaceBlockDef => FINANCE.find((b) => b.id === id)!;

  describe("the Finance tiles, as the Ledger tools answer them", () => {
    const read = Date.parse("2026-11-13T02:06:08Z");                  // 6:06 pm on Nov 12 in Los Angeles
    const SAVED_TZ = process.env.TZ;
    beforeEach(() => { process.env.TZ = "America/Los_Angeles"; });
    afterEach(() => { if (SAVED_TZ === undefined) delete process.env.TZ; else process.env.TZ = SAVED_TZ; });

    it("heads net worth with words, and draws the three figures the tool sent", () => {
      draw(finance("net-worth"), rule({ plugin: "ledger", tool: "tile_net_worth", at: read, data: { as_of: "2026-11-13", assets: "$0.00", liabilities: "$0.00", net_worth: "$0.00" } }));
      const card = screen.getByRole("region", { name: "Net worth" });
      expect(within(card).getAllByRole("term").map((t) => t.textContent)).toEqual(["Net worth", "Assets", "Liabilities"]);
      expect(within(card).getAllByRole("definition").map((t) => t.textContent)).toEqual(["$0.00", "$0.00", "$0.00"]);
      expect(card.textContent).not.toMatch(/net_worth|As of/);
      expect(card.textContent).toContain("Read ");           // how fresh the figures are is the footer's line, not a date the tool stamped in its own zone
    });

    it("draws a date a tool names exactly as given, tomorrow's and yesterday's too, whatever the hour it was read at", () => {
      const day = (d: number) => new Date(2026, 10, d).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
      draw(block("list", ["date", "name"], "recent"), rule({ plugin: "ledger", at: read, data: { transactions: [
        { date: "2026-11-14", name: "Rent, due" }, { date: "2026-11-13", name: "Payroll" }, { date: "2026-11-12", name: "Coffee" }, { date: "2026-11-11", name: "Groceries" }] } }));
      const items = screen.getAllByRole("listitem").map((li) => li.textContent);
      expect(items).toEqual([`${day(14)}Rent, due`, `${day(13)}Payroll`, `${day(12)}Coffee`, `${day(11)}Groceries`]);
    });

    it("draws the budget the tool sent, with no dev words and nothing 'not sent'", () => {
      draw(finance("budgets"), rule({ plugin: "ledger", tool: "tile_budgets", at: read, data: { budgeted: "$0.00", categories: [], month: "nov-2026", percent: "0.0%", spent: "$0.00" } }));
      const card = screen.getByRole("region", { name: "Budgets" });
      expect(within(card).getAllByRole("term").map((t) => t.textContent)).toEqual(["Month", "Spent", "Budgeted", "Percent"]);
      expect(card.textContent).toContain("Nov 2026");
      expect(card.textContent).not.toMatch(/not sent|not drawn here|nov-2026|The tool's answer/i);
    });
  });

  describe("what a block leaves out of its drawing", () => {
    it("is one tap behind a plain label, and in no owner-facing sentence about 'the tool' until it is opened", () => {
      draw(block("table", ["node", "status"]), rule({ data: { errors: [{ message: "node2 unreachable" }], nodes: [{ node: "node1", status: "online" }] } }));
      const card = screen.getByRole("region", { name: "Hosts" });
      const more = within(card).getByText("More in the answer").closest("details")!;
      expect(more.open).toBe(false);
      expect(more.textContent).toContain("errors (1)");
      expect(card.querySelector("details")).toBe(more);
    });
  });

  describe("a block without data", () => {
    it("says it has not been read, in no hue", () => {
      draw(block("table", ["node"]), rule({ state: "waiting", says: "It has not been read yet.", at: null, tried: null }));
      const card = screen.getByRole("region", { name: "Hosts" });
      expect(within(card).getByText("Not read yet")).toBeTruthy();
      expect(card.querySelector(".bg-signal-soft, .text-signal")).toBeNull();     // nothing here is waiting on the owner
      expect(within(card).getByText("It has not been read yet.")).toBeTruthy();
    });

    it("says the read was taken back, with the reason, and draws no data", () => {
      draw(block("table", ["node"]), rule({ state: "off", says: "list_nodes is set to Ask, so the space does not read it.", data: null, at: null }));
      const card = screen.getByRole("region", { name: "Hosts" });
      expect(within(card).getByText("Off")).toBeTruthy();
      expect(within(card).getByText("list_nodes is set to Ask, so the space does not read it.")).toBeTruthy();
      expect(card.querySelector("table")).toBeNull();
    });

    it("says a failed read failed, in the stop hue, with the sentence for why", () => {
      draw(block("table", ["node"]), rule({ state: "failed", says: "The room did not start.", at: null }));
      const card = screen.getByRole("region", { name: "Hosts" });
      expect(within(card).getByText("Failed").className).toMatch(/text-stop/);
      expect(within(card).getByText("The room did not start.")).toBeTruthy();
    });
  });

  describe("a stale block", () => {
    it("keeps its last data and says when it was read and why the latest read failed", () => {
      const at = Date.now() - 3 * 3_600_000 - 60_000;
      draw(block("table", ["node", "status"]), rule({ state: "stale", says: "The room did not answer.", at, tried: at + 3_600_000, data: NODES }));
      const card = screen.getByRole("region", { name: "Hosts" });
      expect(within(card).getByText("Stale").className).toMatch(/text-stop/);
      expect(card.textContent).toContain("Last read ");
      expect(card.textContent).toMatch(/Last read [^,]+, [^,]+, 3 h ago\. The latest read failed: The room did not answer\./);
      expect(within(card).getAllByRole("row")).toHaveLength(3);
    });
  });
});

describe("documents", () => {
  const ROW: SpaceRow = { name: "mac", title: "My Mac", manifest_title: "My Mac", icon: "laptop", hue: "c6", template: "Documents / My Mac", plugins: ["checked:filesystem"], asks: [], files: "filesystem",
    memory: { area: "mac", sealed: false }, layout: { hide: [], title: null }, chats: 0, source: "checked:mac", installed_at: 1 };
  const EMPTY_BLOCKS: SpaceBlocks = { name: "mac", blocks: [], watch: [] };
  /* The blocks the Documents template names (`config/spaces/templates/documents.json`): each widget of the index is a block of the space. */
  const widget = (feed: SpaceBlockDef["feed"], title: string): SpaceBlockDef => ({ id: feed!, feed, title, columns: [], today: false });
  const BLOCKS: SpaceBlocks = { name: "mac", watch: [], blocks: [
    widget("files-ask", "Ask across your documents"), widget("files-folders", "Folders"), widget("files-types", "File types"), widget("files-never", "Never indexed"),
    widget("files-attention", "Needs attention"), widget("files-recent", "Recently changed")] };
  const FILES: SpaceFiles = {
    plugin: "filesystem", files: 5, done: 3, percent: 60, indexing: true,
    folders: [{ path: "/Users/me/Documents", mode: "ro", files: 5, done: 3, percent: 60, state: "indexing", says: "" }],
    types: [{ kind: "pdf", label: "PDF", count: 2 }, { kind: "markdown", label: "Markdown", count: 3 }],
    never: { shipped: [".git", "node_modules", "*.key"], own: ["*.bak"], max: 40 },
    recent: [{ path: "/Users/me/Documents/manual.md", what: "new", at: Date.now() - 60_000 }],
    attention: [{ kind: "file", title: "/Users/me/Documents/odd.md", says: "The file could not be read.", cause: "unreadable" },
      ...["a.md", "b.md", "c.md"].map((f) => ({ kind: "file" as const, title: `/Users/me/Documents/${f}`, says: "This file was too large to read.", cause: "too_large" as const }))],
  };
  const FOUND: FileSearch = { words: ["warranty"], partial: true, hits: [
    { path: "/Users/me/Documents/warranty-notes.md", name: "warranty-notes.md", kind: "markdown", excerpt: "The warranty expires in March 2027" },
    { path: "/Users/me/Documents/scan.pdf", name: "scan.pdf", kind: "pdf", excerpt: "" }] };

  function serve(answers: Record<string, unknown>) {
    const all: Record<string, unknown> = { "/spaces/mac": ROW, "/spaces/mac/blocks": BLOCKS, "/spaces/mac/files": FILES, "/plugins/checked": [], "/plugins": [], "/spaces/templates": [], ...answers };
    mocks.api.mockImplementation((path: string) => {
      const answer = all[path];
      return answer instanceof Error ? Promise.reject(answer) : answer === undefined ? Promise.reject(new Error(`unmocked ${path}`)) : Promise.resolve(answer);
    });
  }
  const open = () => render(<MemoryRouter initialEntries={["/spaces/mac"]}><Routes><Route path="/spaces/*" element={<Spaces />} /></Routes></MemoryRouter>);

  beforeEach(() => { mocks.api.mockReset(); });

  describe("a space that reads folders", () => {
    it("draws the banner while the index fills, with how far it is and that a search can be made now", async () => {
      serve({});
      open();
      const banner = await screen.findByRole("status");
      expect(banner.textContent).toContain("Indexing your folders · 60% (3 of 5 files)");
      expect(banner.textContent).toContain("You can search now. Answers include what is indexed so far.");
    });

    it("draws no banner and no 'no blocks' line once the index is full", async () => {
      serve({ "/spaces/mac/files": { ...FILES, indexing: false, percent: 100, done: 5 } });
      open();
      await screen.findByRole("region", { name: "Folders" });
      expect(screen.queryByRole("status")).toBeNull();
      expect(screen.queryByText("This space has no widgets yet.")).toBeNull();
    });

    it("lists each folder with its mode, its files and how far it is", async () => {
      serve({});
      open();
      const folders = within(await screen.findByRole("region", { name: "Folders" }));
      expect(folders.getByText("/Users/me/Documents")).toBeTruthy();
      expect(folders.getByText("read-only")).toBeTruthy();
      expect(folders.getByText(/5 files · indexing 60%/)).toBeTruthy();
    });

    it("counts the kinds of file, and says a PDF is listed by name, with no Later tag", async () => {
      serve({});
      open();
      const types = within(await screen.findByRole("region", { name: "File types" }));
      expect(types.getByText("PDF")).toBeTruthy();
      expect(types.getByText("Markdown")).toBeTruthy();
      expect(types.getByText(/listed by name/)).toBeTruthy();
      expect(types.queryByText("Later")).toBeNull();
    });

    it("says what is never indexed, the owner's own among it, and secret lines skipped", async () => {
      serve({});
      open();
      const never = within(await screen.findByRole("region", { name: "Never indexed" }));
      expect(never.getByText("node_modules")).toBeTruthy();
      expect(never.getByText("*.bak").title).toBe("Added by you");
      expect(never.getByText(/Secret-looking lines are skipped/)).toBeTruthy();
    });

    it("says what needs the owner and what changed since the first listing", async () => {
      serve({});
      open();
      const needs = within(await screen.findByRole("region", { name: "Needs attention" }));
      expect(needs.getByRole("button", { name: /1 file could not be read — skipped/ })).toBeTruthy();
      expect(needs.getByText("/Users/me/Documents/odd.md").closest("[hidden]")).toBeTruthy();
      const recent = within(screen.getByRole("region", { name: "Recently changed" }));
      expect(recent.getByText("/Users/me/Documents/manual.md")).toBeTruthy();
      expect(recent.getByText("new")).toBeTruthy();
    });

    it("groups what one failure skipped into one line per cause, with the files under a fold", async () => {
      serve({});
      open();
      const needs = within(await screen.findByRole("region", { name: "Needs attention" }));
      const fold = needs.getByRole("button", { name: /3 files were too large to read — skipped/ });
      expect(fold.getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(fold);
      expect(needs.getByText("/Users/me/Documents/a.md").closest("[hidden]")).toBeNull();
      expect(needs.queryByText(/This file was too large to read/)).toBeNull();
      expect(needs.queryByText(/room/)).toBeNull();
    });

    it("says when nothing needs the owner and nothing has changed", async () => {
      serve({ "/spaces/mac/files": { ...FILES, attention: [], recent: [] } });
      open();
      expect(await screen.findByText("Nothing needs you.")).toBeTruthy();
      expect(screen.getByText("Nothing has changed since the first listing.")).toBeTruthy();
    });

    it("searches the index with the words typed and draws each file with the text around the match, as text", async () => {
      serve({ "/spaces/mac/files/search?q=when+does+my+warranty+expire": FOUND });
      open();
      fireEvent.change(await screen.findByLabelText("Ask about your documents"), { target: { value: "when does my warranty expire" } });
      fireEvent.click(screen.getByRole("button", { name: "Search" }));
      const hits = within(await screen.findByRole("region", { name: "Matches for when does my warranty expire" }));
      expect(hits.getByText("/Users/me/Documents/warranty-notes.md")).toBeTruthy();
      expect(hits.getByText("The warranty expires in March 2027")).toBeTruthy();
      expect(hits.getByText("Matched by name. Its text is not read.")).toBeTruthy();
      expect(hits.getByText("Still indexing: this covers what is indexed so far.")).toBeTruthy();
    });

    it("draws a stranger's markup as text and never as a tag", async () => {
      serve({ "/spaces/mac/files/search?q=x": { ...FOUND, hits: [{ path: "/a/<img src=x onerror=alert(1)>.md", name: "a", kind: "markdown", excerpt: "<script>alert(1)</script> pwned" }] } });
      const { container } = open();
      fireEvent.change(await screen.findByLabelText("Ask about your documents"), { target: { value: "x" } });
      fireEvent.click(screen.getByRole("button", { name: "Search" }));
      await screen.findByRole("region", { name: "Matches for x" });
      expect(container.querySelector("script, img")).toBeNull();
    });

    it("says no file says that, and tells a search that failed", async () => {
      serve({ "/spaces/mac/files/search?q=zebra": { words: ["zebra"], partial: false, hits: [] }, "/spaces/mac/files/search?q=boom": new ApiError(503, "the file index could not be read") });
      open();
      const box = await screen.findByLabelText("Ask about your documents");
      fireEvent.change(box, { target: { value: "zebra" } });
      fireEvent.click(screen.getByRole("button", { name: "Search" }));
      expect(await screen.findByText("No file says that.")).toBeTruthy();
      fireEvent.change(box, { target: { value: "boom" } });
      fireEvent.click(screen.getByRole("button", { name: "Search" }));
      expect((await screen.findByRole("alert")).textContent).toContain("the file index could not be read");
    });

    it("edits the owner's own patterns: shipped ones stay, an added one is saved with the route, and a refusal is told in its sentence", async () => {
      serve({});
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Edit exclusions" }));
      const sheet = await screen.findByRole("dialog");
      expect(within(sheet).getByText("*.bak")).toBeTruthy();
      fireEvent.change(within(sheet).getByLabelText("A name or a path to leave out"), { target: { value: "Documents/Old" } });
      fireEvent.click(within(sheet).getByRole("button", { name: "Add" }));
      const real = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, opts?: { method?: string }) => (opts?.method === "PUT" ? Promise.reject(new ApiError(400, "a pattern is a name or a path", "bad_pattern")) : real(path, opts)));
      fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
      expect((await within(sheet).findByRole("alert")).textContent).toContain("Not saved: a pattern is a name or a path");
      mocks.api.mockImplementation((path: string, opts?: { method?: string }) => (opts?.method === "PUT" ? Promise.resolve(FILES) : real(path, opts)));
      fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/spaces/mac/files/exclusions", { method: "PUT", body: { patterns: ["*.bak", "Documents/Old"] } }));
    });

    it("says when the index could not be read and offers to try again", async () => {
      serve({ "/spaces/mac/files": new ApiError(503, "the file index could not be read") });
      open();
      expect((await screen.findByRole("alert")).textContent).toContain("the file index could not be read");
    });
  });

  describe("the Spaces index", () => {
    it("says on a card what the index of a space that reads folders holds, and nothing of an index on a space that reads none", async () => {
      serve({ "/spaces": [ROW, { ...ROW, name: "work", title: "Work", files: null }], "/memory/areas": { areas: [] }, "/spaces/work/blocks": EMPTY_BLOCKS });
      render(<MemoryRouter initialEntries={["/spaces"]}><Routes><Route path="/spaces/*" element={<Spaces />} /></Routes></MemoryRouter>);
      const yours = within(await screen.findByRole("region", { name: "Your spaces" }));
      await waitFor(() => expect(yours.getAllByRole("link", { name: /My Mac/ })[0]!.textContent).toContain("1 folder · 5 files"));
      expect(mocks.api.mock.calls.some((c) => c[0] === "/spaces/work/files")).toBe(false);
    });
  });

  describe("a space that reads no folders", () => {
    it("shows no documents section and never asks for an index", async () => {
      serve({ "/spaces/mac": { ...ROW, files: null }, "/spaces/mac/blocks": { ...EMPTY_BLOCKS } });
      open();
      expect(await screen.findByText("This space has no widgets yet.")).toBeTruthy();
      expect(mocks.api.mock.calls.some((c) => String(c[0]).includes("/files"))).toBe(false);
    });
  });
});

describe("install real card", () => {
  const REAL = cards as unknown as Record<string, PluginCard>;
  const TEMPLATES = Object.keys(REAL);

  /** Every call the install page and the New space page make, answered with the real card of `id`; a write is recorded and a stray one rejects. */
  function serve(id: string, over: { decide?: () => Promise<unknown> } = {}) {
    const plugin = REAL[id]!;
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: { source?: string } }) => {
      const method = init?.method ?? "GET";
      if (path === "/spaces/templates") return Promise.resolve(TEMPLATES.map((t) => ({
        id: t, name: REAL[t]!.space!.title, icon: "server", blurb: "", widgets: "", picks: [], reads: { label: "Reads", value: "its own", folders: false }, space: REAL[t]!.space,
      } satisfies SpaceTemplate)));
      if (path === "/plugins/checked") return Promise.resolve([]);
      if (method === "POST" && path === "/spaces") return Promise.resolve({ name: plugin.name, title: plugin.space!.title, template: id, source: `checked:${plugin.name}` });
      if (method === "POST" && path === "/plugins/install") return Promise.resolve({ job: JOB });
      if (method === "GET" && path === `/plugins/install/${JOB}`) return Promise.resolve({ state: "needs_accept", step: "card", card_id: CARD_ID });
      if (method === "GET" && path === `/approvals/${CARD_ID}`) return Promise.resolve(row(plugin));
      if (method === "POST" && path === `/approvals/${CARD_ID}/decide`) {
        return over.decide ? over.decide() : Promise.resolve({ id: CARD_ID, decision: "approved", resumed: false, status: "installed", connect: [], output: `The space ${plugin.name} is installed. It runs no code and installed no connector.` });
      }
      return Promise.reject(new Error(`unexpected ${method} ${path}`));
    });
  }
  const app = (path: string) => render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/spaces/*" element={<Spaces />} />
        <Route path="/plugins/install/:key" element={<InstallPage />} />
      </Routes>
    </MemoryRouter>,
  );
  const writes = () => calls(mocks.api).filter((c) => !c.startsWith("GET"));

  beforeEach(() => { mocks.api.mockReset(); });

  describe("the real card of a space", () => {
    it("has a block with no columns for the page to meet, or this test is no longer about the shape that crashed it", () => {
      const blocks = Object.values(REAL).flatMap((c) => c.space!.blocks);
      expect(blocks.some((b) => b.columns === undefined)).toBe(true);
    });

    for (const id of TEMPLATES) {
      it(`draws the ${id} template's card with every widget, and can be answered both ways`, async () => {
        serve(id);
        render(<MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}><Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes></MemoryRouter>);
        expect(await screen.findByRole("heading", { name: REAL[id]!.space!.title })).toBeTruthy();
        expect(document.body.textContent).not.toMatch(/stopped rendering|Cannot read properties/);
        const blocks = REAL[id]!.space!.blocks.filter((b) => !b.waits);
        if (blocks.length) {
          const listed = within(screen.getByRole("list", { name: "widgets" })).getAllByRole("listitem");
          expect(listed.map((li) => li.textContent?.split(" · ")[0])).toEqual(blocks.map((b) => b.title ?? titleOf(b.id)));
        }
        expect((screen.getByRole("button", { name: /^Create space/ }) as HTMLButtonElement).disabled).toBe(false);
        expect((screen.getByRole("button", { name: "Cancel" }) as HTMLButtonElement).disabled).toBe(false);
      });
    }

    it("is installed by Install and declined by Cancel, each with the one decide it carries", async () => {
      serve("work");
      app(`/plugins/install/${JOB}`);
      fireEvent.click(await screen.findByRole("button", { name: /^Create space/ }));
      expect(await screen.findByRole("link", { name: "Open space" })).toBeTruthy();
      expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
      expect((mocks.api.mock.calls.find((c) => (c[1] as { method?: string } | undefined)?.method === "POST")![1] as { body: { decision: string } }).body.decision).toBe("approve");
      cleanup();
      mocks.api.mockReset();
      serve("work", { decide: () => Promise.resolve({ id: CARD_ID, decision: "denied", resumed: false, status: null }) });
      app(`/plugins/install/${JOB}`);
      fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      expect(await screen.findByText("Not created. Nothing was written.")).toBeTruthy();
      expect((mocks.api.mock.calls.find((c) => (c[1] as { method?: string } | undefined)?.method === "POST")![1] as { body: { decision: string } }).body.decision).toBe("deny");
      expect(screen.getByRole("link", { name: "Back to Spaces" }).getAttribute("href")).toBe("/spaces");
    });
  });

  describe("Cancel on a new space's card", () => {
    const OTHER_JOB = "a".repeat(32);
    const OTHER_CARD = 77;
    /* The work space suggests `checked:github`; Filesystem is a plugin it does not suggest. */
    const HOME = { ...REAL.work!, name: "github", source: "checked:github", space: undefined } as unknown as PluginCard;
    const GOOGLE = { ...HOME, name: "filesystem", source: "checked:filesystem" } as PluginCard;

    function world(other: { decided_at?: number | null } = {}, companion: PluginCard = HOME) {
      serve("work", { decide: () => Promise.resolve({ id: CARD_ID, decision: "denied", resumed: false, status: null }) });
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
        const method = init?.method ?? "GET";
        if (method === "GET" && path === `/plugins/install/${OTHER_JOB}`) return Promise.resolve({ state: "needs_accept", step: "card", card_id: OTHER_CARD });
        if (method === "GET" && path === `/approvals/${OTHER_CARD}`) return Promise.resolve({ ...row(companion, { id: OTHER_CARD }), ...other });
        if (method === "POST" && path === `/approvals/${OTHER_CARD}/decide`) return Promise.resolve({ id: OTHER_CARD, decision: "denied", resumed: false, status: null });
        return base(path, init);
      });
    }

    it("cancels the connector cards the same Create started, and says so", async () => {
      world();
      app(`/plugins/install/${JOB}?with=${OTHER_JOB}`);
      fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      expect((await screen.findByTestId("cancelled-alongside")).textContent).toBe("The card it started for GitHub was cancelled too.");
      expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`, `POST /approvals/${OTHER_CARD}/decide`]);
      const sent = mocks.api.mock.calls.find((c) => c[0] === `/approvals/${OTHER_CARD}/decide`)![1] as { body: { decision: string } };
      expect(sent.body.decision).toBe("deny");
    });

    it("waits for a companion whose card is not filed yet and cancels it the moment it is, so it does not turn up after the space was declined", async () => {
      world();
      let reads = 0;
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
        if (path === `/plugins/install/${OTHER_JOB}` && (init?.method ?? "GET") === "GET") { reads += 1; return Promise.resolve(reads < 3 ? { state: "installing", step: "image" } : { state: "needs_accept", step: "card", card_id: OTHER_CARD }); }
        return base(path, init);
      });
      app(`/plugins/install/${JOB}?with=${OTHER_JOB}`);
      fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      expect(await screen.findByText("Not created. Nothing was written."), "the space's card is answered at once").toBeTruthy();
      expect((await screen.findByTestId("cancelled-alongside", {}, { timeout: 5000 })).textContent).toBe("The card it started for GitHub was cancelled too.");
      expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`, `POST /approvals/${OTHER_CARD}/decide`]);
      expect(reads).toBe(3);
    });

    it("leaves a companion card that was decided since, and cancels nothing it was not told about", async () => {
      world({ decided_at: 1_700_000_100_000 });
      app(`/plugins/install/${JOB}?with=${OTHER_JOB},not-a-job,${"b".repeat(32)}`);
      fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      expect(await screen.findByText("Not created. Nothing was written.")).toBeTruthy();
      expect(screen.queryByTestId("cancelled-alongside")).toBeNull();
      expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
    });

    it("leaves a card for a connector the space does not suggest, however the address names it", async () => {
      world({}, GOOGLE);
      app(`/plugins/install/${JOB}?with=${OTHER_JOB}`);
      fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      expect(await screen.findByText("Not created. Nothing was written.")).toBeTruthy();
      await waitFor(() => expect(mocks.api.mock.calls.some((c) => c[0] === `/approvals/${OTHER_CARD}`)).toBe(true));
      expect(screen.queryByTestId("cancelled-alongside")).toBeNull();
      expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
    });

    it("Install keeps the companion cards waiting", async () => {
      world();
      app(`/plugins/install/${JOB}?with=${OTHER_JOB}`);
      fireEvent.click(await screen.findByRole("button", { name: /^Create space/ }));
      expect(await screen.findByRole("link", { name: "Open space" })).toBeTruthy();
      expect(writes().filter((w) => w.includes(String(OTHER_CARD)))).toEqual([]);
    });
  });

  describe("Create space", () => {
    it("lands on the card of the space it asked for, drawn from the real wire, and the card can still be answered", async () => {
      serve("work");
      app("/spaces/new?t=work");
      fireEvent.click(await screen.findByRole("button", { name: "Create space" }));
      expect(await screen.findByRole("button", { name: /^Create space/ })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
      expect(document.body.textContent).not.toMatch(/stopped rendering|Cannot read properties/);
      await waitFor(() => expect(writes()).toEqual(["POST /spaces", "POST /plugins/install"]));
    });
  });
});

describe("linked app", () => {
  const ledger: SpaceBlockDef = {
    id: "ledger", title: "Ledger", columns: [], today: false,
    app: { name: "Ledger", open: "https://finance.home.arpa", says: "Opens in a new tab. Ledger does not allow being shown inside another app, and your accounts stay in Ledger." },
  };

  describe("a linked app", () => {
    it("names the app and where it opens, and says why it is a link and not a window", () => {
      render(<LinkedApp app={ledger.app!} title="Ledger" />);
      const card = screen.getByRole("region", { name: "Ledger" });
      expect(within(card).getByRole("heading", { name: "Ledger" })).toBeTruthy();
      expect(within(card).getByText("finance.home.arpa")).toBeTruthy();
      expect(within(card).getByText(/does not allow being shown inside another app/)).toBeTruthy();
    });

    it("opens the app in a new tab with no opener and no frame", () => {
      const { container } = render(<LinkedApp app={ledger.app!} title="Ledger" />);
      const link = screen.getByRole("link", { name: "Open Ledger" });
      expect(link.getAttribute("href")).toBe("https://finance.home.arpa");
      expect(link.getAttribute("target")).toBe("_blank");
      expect(link.getAttribute("rel")).toBe("noopener noreferrer");
      expect(container.querySelector("iframe")).toBeNull();
    });

    it("writes out a character that acts in the name instead of drawing it", () => {
      render(<LinkedApp app={{ name: "Su‮re", open: "https://x.test", says: "ok" }} title="x" />);
      expect(document.querySelector("[title='a character that acts, written out as what it is']")).toBeTruthy();
    });
  });
});

describe("needs setup", () => {
  const SETUP_SAYS = "Needs setup: add your address for node1 to your lab file.";
  const CHECKED = [
    { name: "proxmox", title: "Proxmox", tier: "medium", version: "1", installed: false, blurb: `${SETUP_SAYS} Reads node1.` },
    { name: "gatus", title: "Gatus", tier: "low", version: "1", installed: false, blurb: "Reads what Gatus says is up." },
    { name: "home-assistant", title: "Home Assistant", tier: "medium", version: "1", installed: true },
  ];
  const ROW: SpaceRow = { name: "homelab", title: "Homelab", manifest_title: "Homelab", icon: "server", hue: "c2", template: "homelab",
    plugins: ["checked:proxmox", "checked:gatus", "checked:home-assistant", "registry:io.github.grafana/mcp-grafana", "checked:uptime-kuma"],
    asks: [], files: null, memory: { area: "homelab", sealed: false }, layout: { hide: [], title: null }, chats: 0, source: "checked:homelab", installed_at: 1 };
  const rule = (id: string, plugin: string) => ({ id, plugin, tool: "t", every: "15m", state: "off" as const, says: "set to Ask", at: null, tried: null, data: null });
  const BLOCKS: SpaceBlocks = {
    name: "homelab",
    blocks: [{ id: "chats", feed: "chats", kind: "list", columns: ["title"], today: false, title: "Recent chats" },
      { id: "hosts", from: "hosts", kind: "table", columns: ["node"], today: false, title: "Hosts" },
      { id: "backups", from: "backups", kind: "list", columns: ["text"], today: false, title: "Backups" },
      { id: "services", from: "services", kind: "status", columns: ["name"], today: false, title: "Services" }],
    watch: [rule("hosts", "proxmox"), rule("backups", "proxmox"), rule("services", "gatus")],
    feeds: { chats: { state: "ready", says: "", note: "", at: 1, data: { chats: [] } } },
    /* Counted on the server: only the chats widget is fed, and the two plugins that are not installed are named for the page to set up. */
    summary: { widgets: 1, states: { ready: 1 }, alerts: 0, says: null, unfed: ["proxmox", "gatus"] },
  } as unknown as SpaceBlocks;
  const INSTALLED = [{ name: "home-assistant", title: "Home Assistant", state: "installed", source: "checked:home-assistant" }];

  function Where() { return <p data-testid="where">{useLocation().pathname}</p>; }
  function serve(answers: Record<string, unknown> = {}) {
    const all: Record<string, unknown> = { "/spaces": [ROW], "/spaces/homelab": ROW, "/spaces/homelab/blocks": BLOCKS, "/plugins/checked": CHECKED, "/plugins": INSTALLED, "/spaces/templates": [], "/memory/areas": { areas: [] },
      "/plugins/install": { job: "j1" }, "/spaces/summary": [{ name: "homelab", summary: BLOCKS.summary }], ...answers };
    mocks.api.mockImplementation((path: string) => (all[path] === undefined ? Promise.reject(new Error(`unmocked ${path}`)) : Promise.resolve(all[path])));
  }
  const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/spaces/*" element={<Spaces />} /><Route path="/plugins/*" element={<p>plugins</p>} /></Routes><Where /></MemoryRouter>);
  beforeEach(() => { mocks.api.mockReset(); });

  describe("a space whose connectors are not installed", () => {
    it("draws one Needs setup widget for each connector in place of every widget that reads it, and the header counts what is drawn", async () => {
      serve();
      open("/spaces/homelab");
      const proxmox = within(await screen.findByRole("region", { name: "Proxmox: Needs setup" }));
      expect(proxmox.getByText("Needs setup")).toBeTruthy();
      expect(proxmox.getByText("Add your address for node1 to your lab file.")).toBeTruthy();
      expect(screen.getAllByTestId("needs-setup").map((el) => el.getAttribute("data-plugin"))).toEqual(["proxmox", "gatus"]);
      expect(screen.queryByRole("region", { name: "Hosts" }), "Proxmox's two widgets are its one Needs setup").toBeNull();
      expect(screen.queryByRole("region", { name: "Backups" })).toBeNull();
      expect(screen.queryByRole("region", { name: "Services" })).toBeNull();
      expect(await screen.findByText("3 widgets · 1 read · 2 need setup · from the homelab template")).toBeTruthy();
    });

    it("sets a connector that only waits for its card up from the widget, and explains one that needs an address on the Marketplace", async () => {
      serve();
      open("/spaces/homelab");
      expect(within(await screen.findByRole("region", { name: "Proxmox: Needs setup" })).getByRole("link", { name: "Set up Proxmox" }).getAttribute("href")).toBe("/plugins/marketplace");
      fireEvent.click(within(screen.getByRole("region", { name: "Gatus: Needs setup" })).getByRole("button", { name: "Set up Gatus" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
      expect(mocks.api.mock.calls.filter((c) => (c[1] as { method?: string } | undefined)?.method === "POST").map((c) => (c[1] as { body: unknown }).body)).toEqual([{ source: "checked:gatus" }]);
    });

    it("counts the Connectors tab by the rule Today's line uses, and lists no connector that is not installed and cannot be added", async () => {
      serve();
      open("/spaces/homelab/plugins");
      const list = within(await screen.findByRole("list", { name: "connectors" }));
      await waitFor(() => expect(list.getAllByRole("listitem").map((li) => li.textContent?.slice(0, 14))).toEqual(["PProxmoxNeeds ", "GGatusChecked l", "HHome Assistant"].map((t) => t.slice(0, 14))));
      expect(list.queryByText(/grafana|uptime/i), "Grafana and Uptime Kuma are in no list and installed nowhere").toBeNull();
      const tab = screen.getByRole("link", { name: /^Connectors/ });
      expect(tab.textContent).toBe("Connectors1");
      expect(installedOf(ROW.plugins, INSTALLED)).toHaveLength(1);
    });

    it("names on its card in the Spaces list only the connectors that are installed", async () => {
      serve();
      open("/spaces");
      const card = await screen.findByRole("link", { name: /Homelab/ });
      await waitFor(() => expect(card.textContent).toContain("Home Assistant"));
      expect(card.textContent).not.toMatch(/Proxmox|Gatus|Grafana|Uptime/);
    });
  });

  describe("the template's picks", () => {
    const TEMPLATE = { id: "homelab", name: "Homelab", icon: "server", blurb: "b", widgets: "", reads: { label: "l", value: "v", folders: false }, space: { title: "Homelab" },
      picks: [{ name: "Proxmox", kind: "checked", source: "checked:proxmox" }, { name: "Gatus", kind: "checked", source: "checked:gatus" }, { name: "Home Assistant", kind: "checked", source: "checked:home-assistant" }] } as unknown as SpaceTemplate;

    it("says Needs setup, and what is missing, for a pick that cannot be installed yet, and keeps Install card next for one that only waits for its card", async () => {
      serve({ "/spaces/templates": [TEMPLATE] });
      open("/spaces/new");
      const picks = within(await screen.findByRole("region", { name: "2 · What Homelab pre-picks" }));
      await waitFor(() => expect(picks.getAllByRole("listitem")).toHaveLength(3));
      const [proxmox, gatus, assistant] = picks.getAllByRole("listitem");
      expect(within(proxmox!).getByTestId("pick-setup").textContent).toBe("Needs setup");
      expect(within(proxmox!).getByTestId("pick-setup-says").textContent).toBe("Add your address for node1 to your lab file.");
      expect(proxmox!.textContent).not.toContain("Install card next");
      expect(gatus!.textContent).toContain("Install card next");
      expect(assistant!.textContent).toContain("Installed");
    });
  });

  describe("the checked list's own sentence", () => {
    it("is the first sentence of a blurb that begins with Needs setup, and nothing for any other", () => {
      expect(setupSentence(`${SETUP_SAYS} Reads node1.`)).toBe(SETUP_SAYS);
      expect(setupSentence("Needs setup: your lab file's row for ledger is not right (lan.address: not a private address: a home network is 10/8, 172.16/12). Reads Ledger.")).toMatch(/^Needs setup: your lab file's row for ledger is not right \(lan\.address:.*\)\.$/);
      expect(setupSentence("Reads what Gatus says is up.")).toBeNull();
      expect(setupSentence(undefined)).toBeNull();
    });
  });
});

describe("new", () => {
  const space = (title: string) => ({ title });
  const T = (id: string, name: string, picks: SpaceTemplate["picks"], title: string): SpaceTemplate => ({
    id, name, icon: "server", blurb: `${name} blurb`, widgets: "", picks, reads: { label: `${name} sources`, value: `${id} value`, folders: false }, space: space(title) as never,
  });
  const TEMPLATES = [
    T("homelab", "Homelab", [{ name: "Proxmox", kind: "package", source: "" }, { name: "Uptime Kuma", kind: "checked", source: "checked:uptime-kuma" }, { name: "Home Assistant", kind: "checked", source: "checked:haas" }], "Homelab"),
    T("custom", "Custom", [], "My space"),
  ];
  const CHECKED = [{ name: "uptime-kuma", title: "Uptime Kuma", tier: "low", version: "1", installed: false }, { name: "haas", title: "Home Assistant", tier: "medium", version: "1", installed: true }];

  function Where() { const at = useLocation(); return <><p data-testid="where">{at.pathname}</p><p data-testid="where-search">{at.search}</p></>; }
  function serve(answers: Record<string, unknown>) {
    const all: Record<string, unknown> = { "/spaces/templates": TEMPLATES, "/plugins/checked": CHECKED, ...answers };
    mocks.api.mockImplementation((path: string) => {
      const answer = all[path];
      return answer instanceof Error ? Promise.reject(answer) : answer === undefined ? Promise.reject(new Error(`unmocked ${path}`)) : Promise.resolve(answer);
    });
  }
  const open = (path = "/spaces/new") => render(
    <MemoryRouter initialEntries={[path]}><Routes><Route path="/spaces/*" element={<Spaces />} /><Route path="/plugins/*" element={<p>plugins</p>} /></Routes><Where /></MemoryRouter>,
  );
  const posts = () => mocks.api.mock.calls.filter((c) => (c[1] as { method?: string } | undefined)?.method === "POST").map((c) => [c[0], (c[1] as { body: unknown }).body]);

  beforeEach(() => { mocks.api.mockReset(); });

  describe("New space", () => {
    it("draws the three sections: the templates, what the lit one pre-picks (each with where it comes from), and the name with the sources and memory", async () => {
      serve({});
      open();
      expect(await screen.findByRole("heading", { level: 1, name: "New space" })).toBeTruthy();
      const radios = within(await screen.findByRole("radiogroup", { name: "Template" })).getAllByRole("radio");
      expect(radios.map((r) => [r.querySelector("h3")!.textContent, r.getAttribute("aria-checked")])).toEqual([["Homelab", "true"], ["Custom", "false"]]);
      const picks = within(await screen.findByRole("region", { name: "2 · What Homelab pre-picks" }));
      await waitFor(() => expect(picks.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
        "Proxmox" + "Agent Plugin" + "Add it from Connectors", "Uptime Kuma" + "Checked list" + "Install card next", "Home Assistant" + "Checked list" + "Installed"]));
      expect((screen.getByRole("textbox", { name: "Name" }) as HTMLInputElement).value).toBe("Homelab");
      expect(screen.getByText("Own area")).toBeTruthy();
    });

    it("opens on Documents when the address names no template, as the console serves them, with the name it gives that space", async () => {
      serve({ "/spaces/templates": served });
      open();
      const radios = within(await screen.findByRole("radiogroup", { name: "Template" })).getAllByRole("radio");
      expect(radios.filter((r) => r.getAttribute("aria-checked") === "true").map((r) => r.querySelector("h3")!.textContent)).toEqual(["Documents / My Mac"]);
      expect(await screen.findByRole("heading", { level: 2, name: "2 · What Documents / My Mac pre-picks" })).toBeTruthy();
      expect((screen.getByRole("textbox", { name: "Name" }) as HTMLInputElement).value).toBe("My Mac");
    });

    it("opens on the template a link names, and the name follows the template until the owner types one", async () => {
      serve({});
      open("/spaces/new?t=custom");
      const box = (await screen.findByRole("textbox", { name: "Name" })) as HTMLInputElement;
      expect(box.value).toBe("My space");
      expect(await screen.findByText("Add connectors from the Connectors page after you create it.")).toBeTruthy();
      fireEvent.click(screen.getByRole("radio", { name: /Homelab/ }));
      expect((screen.getByRole("textbox", { name: "Name" }) as HTMLInputElement).value).toBe("Homelab");
      fireEvent.change(screen.getByRole("textbox", { name: "Name" }), { target: { value: "Rack" } });
      fireEvent.click(screen.getByRole("radio", { name: /Custom/ }));
      expect((screen.getByRole("textbox", { name: "Name" }) as HTMLInputElement).value).toBe("Rack");
    });

    it("asks for the space, starts its card and the cards of the picks it can start, and opens the space's card; nothing is installed by it", async () => {
      let jobs = 0;
      mocks.api.mockImplementation((path: string, opts?: { method?: string; body?: { source?: string } }) => {
        if (path === "/spaces/templates") return Promise.resolve(TEMPLATES);
        if (path === "/plugins/checked") return Promise.resolve(CHECKED);
        if (path === "/spaces" && opts?.method === "POST") return Promise.resolve({ name: "rack", title: "Rack", template: "homelab", source: "checked:rack" });
        if (path === "/plugins/install") { jobs += 1; return Promise.resolve({ job: `job ${jobs}` }); }
        return Promise.reject(new Error(`unmocked ${path}`));
      });
      open();
      fireEvent.change(await screen.findByRole("textbox", { name: "Name" }), { target: { value: "Rack" } });
      await screen.findByText("Install card next");
      fireEvent.click(screen.getByRole("button", { name: "Create space" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/job%201"));
      expect(posts()).toEqual([
        ["/spaces", { template: "homelab", title: "Rack" }],
        ["/plugins/install", { source: "checked:rack" }],
        ["/plugins/install", { source: "checked:uptime-kuma" }],        // not Home Assistant, which is installed, and not Proxmox, which the checked list does not hold
      ]);
    });

    it("names the cards it started beside the space's in the card's address, so Cancel there can cancel them too", async () => {
      const HEX = (n: number) => String(n).repeat(32);
      let jobs = 0;
      mocks.api.mockImplementation((path: string, opts?: { method?: string; body?: { source?: string } }) => {
        if (path === "/spaces/templates") return Promise.resolve(TEMPLATES);
        if (path === "/plugins/checked") return Promise.resolve(CHECKED);
        if (path === "/spaces" && opts?.method === "POST") return Promise.resolve({ name: "rack", title: "Rack", template: "homelab", source: "checked:rack" });
        if (path === "/plugins/install") { jobs += 1; return Promise.resolve({ job: HEX(jobs) }); }
        return Promise.reject(new Error(`unmocked ${path}`));
      });
      render(<MemoryRouter initialEntries={["/spaces/new"]}><Routes><Route path="/spaces/*" element={<Spaces />} /><Route path="/plugins/*" element={<Where />} /></Routes></MemoryRouter>);
      await screen.findByText("Install card next");
      fireEvent.click(screen.getByRole("button", { name: "Create space" }));
      await waitFor(() => expect(document.querySelector("[data-testid=where-search]")?.textContent).toBe(`?space&with=${HEX(2)}`));
    });

    it("says a space that could not be asked for, and stays", async () => {
      mocks.api.mockImplementation((path: string) => path === "/spaces/templates" ? Promise.resolve(TEMPLATES) : path === "/plugins/checked" ? Promise.resolve(CHECKED)
        : Promise.reject(new ApiError(409, "a space called that is already installed")));
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Create space" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not created: a space called that is already installed");
      expect(screen.getByTestId("where").textContent).toBe("/spaces/new");
      expect((screen.getByRole("button", { name: "Create space" }) as HTMLButtonElement).disabled).toBe(false);
    });

    it("says a pick whose card could not be started, and still opens the space's card", async () => {
      mocks.api.mockImplementation((path: string, opts?: { method?: string; body?: { source?: string } }) => {
        if (path === "/spaces/templates") return Promise.resolve(TEMPLATES);
        if (path === "/plugins/checked") return Promise.resolve(CHECKED);
        if (path === "/spaces" && opts?.method === "POST") return Promise.resolve({ name: "homelab", title: "Homelab", template: "homelab", source: "checked:homelab" });
        if (opts?.body?.source === "checked:uptime-kuma") return Promise.reject(new ApiError(409, "already being installed"));
        return Promise.resolve({ job: "j1" });
      });
      open();
      await screen.findByText("Install card next");
      fireEvent.click(screen.getByRole("button", { name: "Create space" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/plugins/install/j1"));
      expect(document.querySelector("[data-testid=where-search]")?.textContent, "the card's page is told it is a space's").toBe("?space");
    });

    it("says when the templates could not be read, and draws no form", async () => {
      serve({ "/spaces/templates": new ApiError(503, "the templates could not be read") });
      open();
      expect((await screen.findByRole("alert")).textContent).toContain("the templates could not be read");
      expect(screen.queryByRole("button", { name: "Create space" })).toBeNull();
    });

    it("will not create a space with no name", async () => {
      serve({});
      open();
      fireEvent.change(await screen.findByRole("textbox", { name: "Name" }), { target: { value: "   " } });
      expect((screen.getByRole("button", { name: "Create space" }) as HTMLButtonElement).disabled).toBe(true);
    });

    describe("what each pick says of itself, as the console really serves the Documents template", () => {
      const FILES_ONLY = [{ name: "filesystem", title: "Files", tier: "low", version: "1", installed: true }];
      const rows = async () => {
        const picks = within(await screen.findByRole("region", { name: "2 · What Documents / My Mac pre-picks" }));
        await waitFor(() => expect(picks.getAllByRole("listitem")[0]!.textContent).not.toMatch(/Add it from/));
        return picks.getAllByRole("listitem").map((li) => li.textContent);
      };

      it("says one the list holds and the owner has installed is installed, and leaves out the ones the list does not hold: a template offers only what installs", async () => {
        serve({ "/spaces/templates": served, "/plugins/checked": FILES_ONLY, "/plugins": [], "/plugins/filesystem": {} });
        open();
        expect(await rows()).toEqual(["Files (filesystem)" + "Checked list" + "Installed"]);
        expect(document.body.textContent).not.toMatch(/Later|Not on the checked list/);
      });

      it("says one the list holds that is not installed comes as the next card", async () => {
        serve({ "/spaces/templates": served, "/plugins/checked": [{ ...FILES_ONLY[0]!, installed: false }], "/plugins": [] });
        open();
        expect((await rows())[0]).toBe("Files (filesystem)" + "Checked list" + "Install card next");
      });
    });

    describe("step 3 of a template that reads folders", () => {
      const FILES = [{ name: "filesystem", title: "Files", tier: "low", version: "1", installed: true }];
      const LISTED = [{ name: "filesystem", title: "Files", state: "installed", source: "checked:filesystem" }];
      const SLOT = { path: "/mnt", mode: "rw", ceiling: "rw", host_dir: null, many: true, max: 8 };
      const held = { path: "/mnt/documents", mode: "ro", ceiling: "rw", host_dir: "/Users/example/Documents", slot: "/mnt" };
      const detail = (files: unknown[]) => ({ name: "filesystem", title: "Files", state: "installed", hosts: [], secrets: [], tools: [], files, tier: { computed: "low", override: null, in_force: "low", reason: "" } });

      it("draws the folders Files already holds and a Choose folders button that opens the folder sheet", async () => {
        serve({ "/spaces/templates": served, "/plugins/checked": FILES, "/plugins": LISTED, "/plugins/filesystem": detail([SLOT, held]) });
        open();
        const button = await screen.findByRole("button", { name: "Choose folders" });
        expect(screen.getByText("/Users/example/Documents")).toBeTruthy();
        fireEvent.click(button);
        expect(await screen.findByRole("heading", { name: "Add a folder" })).toBeTruthy();
      });

      it("says the folders are chosen with the Files connector, and draws no button, while Files is not installed", async () => {
        serve({ "/spaces/templates": served, "/plugins/checked": [{ ...FILES[0]!, installed: false }], "/plugins": [] });
        open();
        expect(await screen.findByText(/You choose them with the Files connector: on its install card/)).toBeTruthy();
        expect(screen.queryByRole("button", { name: "Choose folders" })).toBeNull();
      });

      it("draws no Choose folders on a template that reads no folders", async () => {
        serve({});
        open();
        await screen.findByRole("textbox", { name: "Name" });
        expect(screen.queryByRole("button", { name: "Choose folders" })).toBeNull();
        expect(screen.getByText("homelab value")).toBeTruthy();
      });
    });
  });
});

describe("opened note", () => {
  const row = (name: string): SpaceRow => ({
    name, title: name, manifest_title: name, icon: "server", hue: null, template: null, plugins: [], asks: [], files: null, memory: { area: name, sealed: false },
    layout: { hide: [], title: null }, chats: 0, source: `checked:${name}`, installed_at: 1,
  } as unknown as SpaceRow);

  const draw = (rows: SpaceRow[]) => render(<MemoryRouter><OpenedNote rows={rows} /></MemoryRouter>);

  beforeEach(() => window.localStorage.clear());

  describe("the note about open and sealed areas", () => {
    it("says it once, plainly, with a way to seal an area", () => {
      draw([row("homelab"), row("work")]);
      const note = screen.getByRole("complementary", { name: "About memory areas" }).textContent!;
      expect(note).toBe("Every chat can find a space's memory unless you seal it; areas that were private stay sealed. Seal an areaGot it");
      expect(screen.getByRole("link", { name: "Seal an area" }).getAttribute("href")).toBe("/spaces/homelab/memory");
    });

    it("is gone for good once dismissed, and stays gone on the next visit", () => {
      draw([row("homelab")]);
      fireEvent.click(screen.getByRole("button", { name: "Got it" }));
      expect(screen.queryByRole("complementary")).toBeNull();
      cleanup();
      draw([row("homelab")]);
      expect(screen.queryByRole("complementary")).toBeNull();
    });

    it("is gone too once the link is followed", () => {
      draw([row("homelab")]);
      fireEvent.click(screen.getByRole("link", { name: "Seal an area" }));
      cleanup();
      draw([row("homelab")]);
      expect(screen.queryByRole("complementary")).toBeNull();
    });

    it("is not drawn for an owner with no space, who has no area to seal", () => {
      draw([]);
      expect(screen.queryByRole("complementary")).toBeNull();
    });

    it("shows again, rather than failing, where the browser keeps nothing", () => {
      const real = Object.getOwnPropertyDescriptor(window, "localStorage")!;
      Object.defineProperty(window, "localStorage", { configurable: true, get() { throw new Error("blocked"); } });
      try {
        draw([row("homelab")]);
        fireEvent.click(screen.getByRole("button", { name: "Got it" }));
        expect(screen.queryByRole("complementary")).toBeNull();
      } finally {
        Object.defineProperty(window, "localStorage", real);
      }
    });
  });
});

describe("sources folders", () => {
  type Init = { method?: string; body?: Record<string, unknown> };
  type File = Record<string, unknown>;
  const ROOT = "/Users/example";
  const HOST: Record<string, string[]> = { [ROOT]: ["Documents", "Notes"], [`${ROOT}/Documents`]: [], [`${ROOT}/Notes`]: [] };

  const SLOT = { path: "/mnt", mode: "rw", ceiling: "rw", host_dir: null, many: true, max: 8 };
  const folder = (name: string, host: string, mode = "rw") => ({ path: `/mnt/${name}`, mode, ceiling: "rw", host_dir: host, slot: "/mnt" });
  const detail = (files: File[], over: object = {}) => ({ name: "filesystem", title: "Filesystem", state: "installed", hosts: [], secrets: [], tools: [], files,
    tier: { computed: "low", override: null, in_force: "low", reason: "" }, ...over });
  const LISTED = [{ name: "filesystem", title: "Filesystem", state: "installed", source: "checked:filesystem" }];

  /** The world: the plugin's page as it stands, changed by the add and the take-back as the routes change it. */
  function world(start: object, over: { post?: (body: Record<string, unknown>) => Promise<unknown>; del?: (path: string) => Promise<unknown> } = {}) {
    const now = structuredClone(start) as ReturnType<typeof detail>;
    mocks.api.mockImplementation((path: string, init?: Init) => {
      if (init?.method === "POST") {
        if (over.post) return over.post(init.body ?? {});
        const body = init.body ?? {};
        const name = String(body.host_dir).split("/").pop()!.toLowerCase();
        now.files = [...now.files, folder(name, String(body.host_dir), String(body.mode ?? "rw"))];
        return Promise.resolve({ files: now.files });
      }
      if (init?.method === "DELETE") {
        const gone = decodeURIComponent(path.split("?path=")[1] ?? "");
        if (over.del) return over.del(gone);
        now.files = now.files.filter((f) => f.path !== gone);
        return Promise.resolve({ files: now.files });
      }
      if (path === "/plugins") return Promise.resolve(LISTED);
      if (path === "/plugins/filesystem") return Promise.resolve(structuredClone(now));
      const asked = decodeURIComponent(path.split("?path=")[1] ?? ROOT);
      return asked in HOST ? Promise.resolve({ path: asked, root: ROOT, folders: HOST[asked], truncated: false, pickable: asked !== ROOT, home: true })
        : Promise.reject(new ApiError(400, "not offered", "mount_system"));
    });
    return now;
  }
  const calls = (method: string) => mocks.api.mock.calls.filter(([, init]) => (init as Init | undefined)?.method === method) as [string, Init][];

  function Tab({ sources = ["checked:filesystem"] }: { sources?: string[] }) {
    const read = useSources(sources);
    const space = { name: "mac", title: "My Mac", plugins: sources } as unknown as SpaceRow;
    return <SourcesTab sources={read} space={space} onNamed={() => undefined} />;
  }
  const open = () => render(<MemoryRouter><Tab /></MemoryRouter>);
  const list = async () => within(await screen.findByRole("list", { name: "sources" }));

  beforeEach(() => { mocks.api.mockReset(); });

  describe("a connector with a folder slot", () => {
    const TWO = detail([SLOT, folder("documents", "/Users/example/Documents", "ro"), folder("notes", "/Users/example/Notes")]);

    it("draws a row for each folder in it and none for the slot, says how many of how many, and offers Add a folder in place of the link to Connectors", async () => {
      world(TWO);
      open();
      const rows = (await (await list()).findAllByRole("listitem")).map((li) => li.textContent);
      expect(rows).toEqual(["/Users/example/DocumentsFilesystem · read-onlyConnectedTake back", "/Users/example/NotesFilesystem · read and writeConnectedTake back"]);
      expect(screen.getByRole("button", { name: "Add a folder" })).toBeTruthy();
      expect(screen.getByText("2 of 8 folders added")).toBeTruthy();
      expect(screen.queryByRole("link", { name: "Add a source" })).toBeNull();
    });

    it("with no folder yet is an empty list that can still be added to", async () => {
      world(detail([SLOT]));
      open();
      expect(await screen.findByText("This space's connectors read no folders, hosts or accounts.")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Add a folder" })).toBeTruthy();
      expect(screen.getByText("0 of 8 folders added")).toBeTruthy();
    });

    it("adds a folder from the sheet and reads the list again, so the new row is there", async () => {
      world(TWO);
      open();
      await list();
      fireEvent.click(screen.getByRole("button", { name: "Add a folder" }));
      const sheet = within(await screen.findByRole("dialog", { name: "Add a folder" }));
      fireEvent.click(await sheet.findByRole("button", { name: "Documents" }));
      await waitFor(() => expect((sheet.getByRole("button", { name: "Add Documents" }) as HTMLButtonElement).disabled).toBe(false));
      fireEvent.click(sheet.getByRole("button", { name: "Add Documents" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(calls("POST")).toEqual([["/plugins/filesystem/folders", { method: "POST", body: { host_dir: "/Users/example/Documents", mode: "ro" } }]]);
      await waitFor(async () => expect((await list()).getAllByRole("listitem")).toHaveLength(3));
      expect(screen.getByText("3 of 8 folders added")).toBeTruthy();
    });

    it("keeps the sheet open with the route's sentence when the add is refused, and the list as it was", async () => {
      world(TWO, { post: () => Promise.reject(new ApiError(409, "filesystem has changed its folders; try again", "conflict")) });
      open();
      await list();
      fireEvent.click(screen.getByRole("button", { name: "Add a folder" }));
      const sheet = within(await screen.findByRole("dialog", { name: "Add a folder" }));
      fireEvent.click(await sheet.findByRole("button", { name: "Notes" }));
      await waitFor(() => expect((sheet.getByRole("button", { name: "Add Notes" }) as HTMLButtonElement).disabled).toBe(false));
      fireEvent.click(sheet.getByRole("button", { name: "Add Notes" }));
      expect((await sheet.findByRole("alert")).textContent).toBe("Not added: filesystem has changed its folders; try again");
      /* The list behind the open sheet is hidden from the accessibility tree, so it is asked for as hidden. */
      expect(within(screen.getByRole("list", { name: "sources", hidden: true })).getAllByRole("listitem", { hidden: true })).toHaveLength(2);
    });

    it("takes a folder back from its row without opening the connector, and reads the list again", async () => {
      world(TWO);
      open();
      const rows = await (await list()).findAllByRole("listitem");
      const back = within(rows[0]!).getByRole("button", { name: "Take back /Users/example/Documents" });
      expect(back.closest("a")).toBeNull();
      fireEvent.click(back);
      await waitFor(async () => expect((await list()).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["/Users/example/NotesFilesystem · read and writeConnectedTake back"]));
      expect(calls("DELETE")).toEqual([["/plugins/filesystem/folders?path=%2Fmnt%2Fdocuments", { method: "DELETE" }]]);
      expect(screen.getByText("1 of 8 folders added")).toBeTruthy();
    });

    it("says why a folder was not taken back, in the route's words", async () => {
      world(TWO, { del: () => Promise.reject(new ApiError(404, "filesystem has no folder at that place in /mnt.", "no_such_folder")) });
      open();
      const rows = await (await list()).findAllByRole("listitem");
      fireEvent.click(within(rows[1]!).getByRole("button", { name: "Take back /Users/example/Notes" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not taken back: filesystem has no folder at that place in /mnt.");
      expect((await list()).getAllByRole("listitem")).toHaveLength(2);
    });

    it("at the cap disables the button and says the slot is full", async () => {
      const full = Array.from({ length: 8 }, (_, n) => folder(`f${n}`, `/Users/example/f${n}`));
      world(detail([SLOT, ...full]));
      open();
      await list();
      const button = screen.getByRole("button", { name: "Add a folder" }) as HTMLButtonElement;
      expect(button.disabled).toBe(true);
      expect(screen.getAllByText("Filesystem takes at most 8 folders. Take one back to add another.").length).toBeGreaterThan(0);
    });

    it("holds a high tier's read-write off in the sheet", async () => {
      world(detail([SLOT], { tier: { computed: "high", override: null, in_force: "high", reason: "" } }));
      open();
      await screen.findByRole("button", { name: "Add a folder" });
      fireEvent.click(screen.getByRole("button", { name: "Add a folder" }));
      const sheet = within(await screen.findByRole("dialog", { name: "Add a folder" }));
      expect((sheet.getByRole("button", { name: "Read-write" }) as HTMLButtonElement).disabled).toBe(true);
    });
  });

  describe("a connector installed before it could take more than one folder", () => {
    const OLD = detail([{ path: "/mnt", mode: "ro", ceiling: "rw", host_dir: "/Users/example/Documents" }], { slot_on_offer: true, update: { to: "sha256:abcdef012345" } });

    it("sends the owner to update it, and says why in plain words, with no way to add a folder that would be refused", async () => {
      world(OLD);
      open();
      expect((await list()).getAllByRole("listitem")).toHaveLength(1);
      const update = screen.getByRole("link", { name: "Update Filesystem" });
      expect(update.getAttribute("href")).toBe("/plugins/filesystem");
      expect(screen.getByText("Filesystem was installed before it could take more than one folder. Update it, then add folders here.")).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Add a folder" })).toBeNull();
      expect(screen.queryByRole("link", { name: "Add a source" })).toBeNull();
      expect(screen.queryByRole("button", { name: /Take back/ })).toBeNull();
    });
  });

  describe("a space whose connectors take no folder slot", () => {
    it("keeps Add a source, which names another connector in the space", async () => {
      world(detail([{ path: "/data", mode: "rw", ceiling: "rw", host_dir: "/Users/example/Documents" }]));
      open();
      await list();
      expect(screen.getByRole("button", { name: "Add a source" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Add a folder" })).toBeNull();
    });

    it("keeps it while the connectors are still being read, and when they cannot be", async () => {
      mocks.api.mockImplementation(() => Promise.reject(new ApiError(503, "the connectors could not be read")));
      open();
      expect(screen.getByRole("button", { name: "Add a source" })).toBeTruthy();
      expect((await screen.findByRole("alert")).textContent).toContain("the connectors could not be read");
      expect(screen.getByRole("button", { name: "Add a source" })).toBeTruthy();
    });
  });
});

describe("tasks block", () => {
  const tasksBlock = (template: string): SpaceBlockDef => {
    const space = served.find((t) => t.id === template)!.space as { blocks: (SpaceBlockDef & { feed?: string })[] };
    return space.blocks.find((b) => b.feed === "tasks")!;
  };

  const ROWS = { tasks: [
    { name: "Morning brief", state: "On", when: "Every day at 07:00", last_said: "Three PRs wait on you.", to: "/tasks/morning_brief" },
    { name: "Nightly backup", state: "Last run failed", when: "Every day at 03:00", last_said: "", to: "/tasks/nightly_backup" },
  ] };

  describe.each(["work"])("the %s template's Tasks block", (template) => {
    it("draws what the task last said under its name, under the words Last said", () => {
      render(<MemoryRouter><SpaceBlock block={tasksBlock(template)} rule={{ state: "ready", says: "", at: 1, data: ROWS }} linked /></MemoryRouter>);
      const [brief, backup] = screen.getAllByRole("listitem");
      expect(within(brief!).getByText(/Last said: Three PRs wait on you\./)).toBeTruthy();
      expect(within(brief!).getByText(/Every day at 07:00/)).toBeTruthy();
      expect(backup!.textContent).not.toMatch(/Last said/);
      expect(backup!.textContent).not.toMatch(/·\s*$/);
    });
  });
});
