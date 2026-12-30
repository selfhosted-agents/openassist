/* The plugin and space fixes for a new user: the homelab pack folded away, a plugin that leads with the one thing it needs, an image made ready
 * again, and a plain space made from a name and a button. The routes are answered here; every name is synthetic or the shipped catalog's own. */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import type { SpaceTemplate } from "../src/contract/wire";
import { App } from "../src/kernel/shell/App";
import InstallPage from "../src/surfaces/plugins/InstallPage";
import { toolsLine } from "../src/surfaces/plugins/Lead";
import { PluginRow } from "../src/surfaces/plugins/PluginRow";
import Plugins from "../src/surfaces/plugins/Plugins";
import type { Plugin, Tool } from "../src/surfaces/plugins/types";
import Spaces from "../src/surfaces/spaces/Spaces";
import { Needs } from "../src/surfaces/today/Needs";
import { card, serve as serveCard } from "./fixtures/plugincard";
import { FILESYSTEM, serve as serveDetail } from "./plugin-detail-world";
import { JOB } from "./fixtures/plugincard";

beforeEach(() => { mocks.api.mockReset(); });

function Where() { const at = useLocation(); return <p data-testid="where">{`${at.pathname}${at.search}`}</p>; }

describe("the Marketplace's default catalog", () => {
  const CHECKED = [
    { name: "filesystem", title: "Filesystem", tier: "low", version: "1", installed: false, blurb: "Folders you pick.", pack: null },
    { name: "github", title: "GitHub", tier: "medium", version: "1", installed: false, pack: null },
    { name: "proxmox", title: "Proxmox", tier: "low", version: "1", installed: false, blurb: "A read-only view of your Proxmox server.", pack: "homelab" },
    { name: "gatus", title: "Gatus", tier: "low", version: "1", installed: false, pack: "homelab" },
  ];
  const visit = () => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/plugins/checked" ? CHECKED
      : path === "/plugins" || path.startsWith("/approvals") || path === "/spaces" ? [] : path === "/settings" ? { settings: [] } : {}));
    render(<MemoryRouter initialEntries={["/plugins/marketplace"]}><App /></MemoryRouter>);
  };

  it("lists what anyone can run, and folds the homelab pack under one group that says what it needs", async () => {
    visit();
    const main = within(await screen.findByRole("list", { name: "the checked list" }));
    expect(main.getByText("Filesystem")).toBeTruthy();
    expect(main.getByText("GitHub")).toBeTruthy();
    expect(main.queryByText("Proxmox")).toBeNull();
    const pack = within(screen.getByRole("region", { name: "Homelab pack" }));
    const fold = pack.getByTestId("homelab-pack");
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(fold.textContent).toContain("Homelab pack · 2 connectors");
    expect(pack.getByText(/running on your own network/)).toBeTruthy();
    expect(pack.queryByRole("list", { name: "Homelab pack" })).toBeNull();
    fireEvent.click(fold);
    expect(within(pack.getByRole("list", { name: "Homelab pack" })).getByText("Proxmox")).toBeTruthy();
  });

  it("opens the group when a search finds only a pack connector", async () => {
    visit();
    await screen.findByRole("list", { name: "the checked list" });
    fireEvent.change(screen.getByRole("searchbox", { name: "Search connectors" }), { target: { value: "proxmox" } });
    await waitFor(() => expect(screen.getByTestId("homelab-pack").getAttribute("aria-expanded")).toBe("true"));
    expect(screen.getByText("Proxmox")).toBeTruthy();
  });
});

describe("spaces", () => {
  const T = (id: string, name: string, picks: SpaceTemplate["picks"], pack: string | null = null): SpaceTemplate => ({
    id, name, icon: "server", blurb: `${name} blurb`, widgets: "", picks, pack, reads: { label: "Sources", value: "-", folders: false }, space: { title: name } as never,
  });
  const TEMPLATES = [
    T("documents", "Documents", [{ name: "Filesystem", kind: "checked", source: "checked:filesystem" }]),
    T("custom", "Custom", []),
    T("homelab", "Homelab", [{ name: "Proxmox", kind: "checked", source: "checked:proxmox" }], "homelab"),
  ];
  const serve = (asked: Record<string, unknown>) => mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/spaces/templates") return Promise.resolve(TEMPLATES);
    if (path === "/plugins/checked") return Promise.resolve([]);
    if (path === "/spaces" && init?.method === "POST") return Promise.resolve(asked);
    if (path === "/plugins/install" && init?.method === "POST") return Promise.resolve({ job: JOB });
    return Promise.reject(new Error(`unmocked ${path}`));
  });
  const open = (path = "/spaces/new?t=custom") => render(
    <MemoryRouter initialEntries={[path]}><Routes><Route path="/spaces/*" element={<Spaces />} /><Route path="/plugins/*" element={<p>plugins</p>} /></Routes><Where /></MemoryRouter>);

  it("makes a plain space from a name and a button, and opens it with no install card", async () => {
    serve({ name: "railway", title: "Railway", template: "custom", source: "", made: true });
    open();
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Railway" } });
    fireEvent.click(screen.getByRole("button", { name: "Create space" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/spaces/railway"));
    const posted = mocks.api.mock.calls.filter((c) => (c[1] as { method?: string } | undefined)?.method === "POST").map((c) => c[0]);
    expect(posted).toEqual(["/spaces"]);
  });

  it("still starts the card of a template that installs connectors", async () => {
    serve({ name: "papers", title: "Papers", template: "documents", source: "checked:papers", made: false });
    open("/spaces/new?t=documents");
    fireEvent.click(await screen.findByRole("button", { name: "Create space" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toMatch(/^\/plugins\/install\//));
  });

  it("folds the homelab template under the pack, and opens it when the address names it", async () => {
    serve({});
    open("/spaces/new");
    const group = within(await screen.findByRole("radiogroup", { name: "Template" }));
    expect(screen.getByTestId("templates-homelab-pack").getAttribute("aria-expanded")).toBe("false");
    expect(group.getAllByRole("radio").map((r) => r.querySelector("h3")!.textContent)).toEqual(["Documents", "Custom"]);
    cleanup();
    open("/spaces/new?t=homelab");
    await waitFor(() => expect(screen.getByTestId("templates-homelab-pack").getAttribute("aria-expanded")).toBe("true"));
  });
});

describe("after Install, the one step the connector needs", () => {
  it("goes to Pick a folder for a connector that takes its folders one by one", async () => {
    const plugin = card({ name: "filesystem", files: [{ path: "/mnt", mode: "rw", host_dir: null, many: true }] as never });
    serveCard(mocks.api, { plugin });
    render(<MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}><Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: /^Install/ }));
    const next = within(await screen.findByTestId("next-pick-folder"));
    expect(next.getByText("Filesystem can't see any folder yet. Pick the first one it may use.")).toBeTruthy();
    expect(next.getByRole("link", { name: "Pick a folder" }).getAttribute("href")).toBe("/plugins/filesystem?pick=folder");
  });
});

describe("a connector's page leads with what it needs", () => {
  const SLOT = { ...FILESYSTEM, needs_folder: true, files: [{ path: "/mnt", mode: "rw", ceiling: "rw", host_dir: null, many: true, max: 8 }] };
  const open = (path: string) => render(
    <MemoryRouter initialEntries={[path]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);

  it("puts Folders first, says where the tools stand in one line, and folds the list behind Change", async () => {
    serveDetail(mocks.api, FILESYSTEM as never);
    open("/plugins/filesystem");
    expect(await screen.findByRole("heading", { name: "Folders" })).toBeTruthy();
    expect(screen.getByTestId("tools-line").textContent).toBe(toolsLine(FILESYSTEM.tools as Tool[]));
    expect(screen.queryByRole("radiogroup", { name: /what happens when it is called/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    expect((await screen.findAllByRole("radiogroup", { name: /what happens when it is called/ })).length).toBe(FILESYSTEM.tools.length);
  });

  it("opens on the folder picker when Install sent it there, and says it can see no folder yet", async () => {
    serveDetail(mocks.api, SLOT as never);
    open("/plugins/filesystem?pick=folder");
    expect(await screen.findByText("Filesystem can't see any folder yet. Pick the first one it may use.")).toBeTruthy();
    expect(screen.getByRole("form", { name: "Add a folder to /mnt" })).toBeTruthy();
  });

  it("says Preparing while its image comes back, and a failure plainly with Try again", async () => {
    let image: unknown = { state: "preparing" };
    const world = serveDetail(mocks.api, FILESYSTEM as never);
    const real = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
      if (path === "/plugins/filesystem/prepare") { image = { state: "preparing" }; return Promise.resolve({ image }); }
      if (path === "/plugins/filesystem") return world.detail().then((d) => ({ ...(d as object), image }));
      return real(path, init);
    });
    open("/plugins/filesystem");
    expect((await screen.findByTestId("plugin-image")).textContent).toMatch(/^Preparing: getting this connector ready/);
    cleanup();
    image = { state: "failed", says: "Filesystem could not be made ready again: offline. Check that this computer is online and press Try again." };
    open("/plugins/filesystem");
    expect(await screen.findByText(/could not be made ready again/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(mocks.api.mock.calls.some(([p, i]) => p === "/plugins/filesystem/prepare" && (i as { method?: string }).method === "POST")).toBe(true));
  });
});

describe("toolsLine", () => {
  const t = (direction: string, posture: string) => ({ name: `${direction}-${posture}-${Math.random()}`, direction, posture }) as unknown as Tool;
  it("counts reads allowed and changes that ask first, and what else stands where", () => {
    expect(toolsLine([...Array(10)].map(() => t("read", "allow")).concat([...Array(4)].map(() => t("write", "ask"))))).toBe("10 reads allowed, 4 changes ask first");
    expect(toolsLine([t("read", "allow"), t("send", "ask"), t("read", "off")])).toBe("1 read allowed, 1 change asks first, 1 tool off");
    expect(toolsLine([])).toBe("No tools");
  });
});

describe("Needs a folder", () => {
  const NEEDY: Plugin = { name: "filesystem", title: "Filesystem", state: "installed", needs_folder: true };

  it("is said on the connector's row, as a link to its picker", () => {
    render(<MemoryRouter><ul><PluginRow plugin={NEEDY} spaces={[]} room={{ live: false } as never} /></ul></MemoryRouter>);
    expect(screen.getByTestId("needs-folder").getAttribute("href")).toBe("/plugins/filesystem?pick=folder");
    expect(screen.getByTestId("needs-folder").textContent).toBe("Needs a folder");
  });

  it("is a row on Today's needs-you list that opens the picker", () => {
    const answered = <T,>(data: T) => ({ data, error: null, loading: false, first: false, reload: () => {} }) as never;
    render(<MemoryRouter><Needs approvals={answered([])} plugins={answered([NEEDY])} now={0} /></MemoryRouter>);
    const list = within(screen.getByRole("list", { name: "Needs you" }));
    expect(list.getByText("Filesystem needs a folder")).toBeTruthy();
    expect(list.getByRole("link").getAttribute("href")).toBe("/plugins/filesystem?pick=folder");
  });
});
