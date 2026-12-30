/* A space of the checked list on the install card (`docs/specs/spaces.md`): the card's Space section lists its blocks, watch rules and suggested plugins,
 * the tap writes nothing but the decide, and a space has no plugin page, no folder and no sign-in to follow. Every identifier is synthetic
 * except the LLD's own Homelab example. */
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import type { PluginCard, SpaceCard } from "../src/contract/wire";
import InstallPage from "../src/surfaces/plugins/InstallPage";
import { calls, card, CARD_ID, JOB, serve } from "./fixtures/plugincard";

const HOMELAB: SpaceCard = {
  name: "homelab", title: "Homelab", icon: "server", memory: { area: "homelab" },
  plugins: ["checked:proxmox", "registry:io.github.grafana/mcp-grafana"], asks: ["Did every backup finish?"],
  watch: [{ id: "hosts", plugin: "proxmox", tool: "list_nodes", args: { limit: 20 }, every: "15m" }],
  blocks: [{ id: "hosts", kind: "table", from: "hosts", columns: ["node", "status", "cpu", "mem"], today: true }],
};
const space = (over: Partial<SpaceCard> = {}): PluginCard => card({
  name: "homelab", version: "", source: "checked:homelab", image: { kind: "none", ref: "" }, tier_reason: "a space brings no host, secret, folder or code of its own, so nothing is scored",
  files: [], tools: [], space: { ...HOMELAB, ...over },
  can: ["keep its notes in an area of memory of its own", "show 1 widget on a page of its own"],
  cant: ["install or change a connector", "write or send through a connector, or call anything but a read at Allow", "hold a secret, or reach a host of its own", "run code"],
});
const open = () => render(
  <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
    <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
  </MemoryRouter>,
);
const section = () => screen.getByRole("button", { name: /^Space/ });
/** What the page shows: the text of the card with every closed fold's content (`hidden`) left out. */
const visibleText = (): string => {
  const copy = document.body.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("[hidden]").forEach((el) => el.remove());
  return copy.textContent ?? "";
};

beforeEach(() => { mocks.api.mockReset(); });

describe("the Space section", () => {
  it("heads the card with the space's title and a source line that says it is a space, not an image", async () => {
    serve(mocks.api, { plugin: space() });
    open();
    expect(await screen.findByRole("heading", { name: "Homelab" })).toBeTruthy();
    expect(screen.getByText("A space from a built-in template")).toBeTruthy();
    expect(screen.getByText("Low · a space brings no host, secret, folder or code of its own, so nothing is scored")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/pinned by|image /);
  });

  it("starts open and says the widgets by their names and where each comes from, the connectors it suggests by name, and the quick asks, with no block id, source string or tool in sight", async () => {
    serve(mocks.api, { plugin: space() });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    expect(section().getAttribute("aria-expanded")).toBe("true");
    expect(section().textContent).toMatch(/^Space 1 widget$/);
    const widgets = within(screen.getByRole("list", { name: "widgets" }));
    expect(widgets.getByText("Hosts")).toBeTruthy();
    expect(widgets.getByText(/from Proxmox · also on Today/)).toBeTruthy();
    expect(screen.getByText("It reads from Proxmox, each on its own clock.")).toBeTruthy();
    expect(screen.getAllByText(/a read runs only when its tool is a read set to Allow, and never writes or sends/)).toHaveLength(1);
    const plugins = within(screen.getByRole("list", { name: "suggested connectors" }));
    expect(plugins.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Proxmox", "Grafana"]);
    expect(within(screen.getByRole("list", { name: "quick asks" })).getByText("Did every backup finish?")).toBeTruthy();
    expect(visibleText()).not.toMatch(/checked:|registry:|list_nodes|table of|node, status|every 15m/);
  });

  it("keeps the exact reads, each rule's connector, tool and arguments, one tap down in a fold that starts closed", async () => {
    serve(mocks.api, { plugin: space() });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    const fold = screen.getByRole("button", { name: /^The exact read · 1/ });
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(fold);
    const rules = within(screen.getByRole("list", { name: "exact reads" }));
    expect(rules.getByText('proxmox list_nodes {"limit":20}')).toBeTruthy();
    expect(rules.getByText(/every 15m$/)).toBeTruthy();
  });

  it("draws no empty argument list for a rule that takes none", async () => {
    serve(mocks.api, { plugin: space({ watch: [{ ...HOMELAB.watch[0]!, args: {} }] }) });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    fireEvent.click(screen.getByRole("button", { name: /^The exact read · 1/ }));
    const rules = within(screen.getByRole("list", { name: "exact reads" }));
    expect(rules.getByText("proxmox list_nodes")).toBeTruthy();
    expect(document.body.textContent).not.toContain("list_nodes {}");
  });

  it("writes out a character that acts, in an argument, a key, a title and a quick ask, and draws none of them as the character", async () => {
    const hidden = space({
      title: "Home\u202elab", asks: ["Did every\u200b backup finish?"],
      watch: [{ ...HOMELAB.watch[0]!, args: { "k\u202e": "/mnt/ok\u202edwssap/cte\u200b" } }],
    });
    serve(mocks.api, { plugin: hidden });
    open();
    await screen.findByRole("button", { name: /^Space/ });
    fireEvent.click(screen.getByRole("button", { name: /^The exact read · 1/ }));
    const plates = (list: string) => within(screen.getByRole("list", { name: list })).queryAllByTitle("a character that acts, written out as what it is").map((p) => p.textContent);
    expect(plates("exact reads")).toEqual(["\\u202e", "\\u202e", "\\u200b"]);
    expect(plates("quick asks")).toEqual(["\\u200b"]);
    expect(within(screen.getByRole("heading", { level: 2 })).getByTitle("a character that acts, written out as what it is").textContent).toBe("\\u202e");
    expect(document.body.textContent).not.toMatch(/[\u202e\u200b]/);
  });

  it("draws a space with nothing to draw as its one sentence alone, with no empty group or fold", async () => {
    serve(mocks.api, { plugin: space({ blocks: [], watch: [], plugins: [], asks: [] }) });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    expect(screen.getByText(/It keeps its notes in an area of memory of its own/)).toBeTruthy();
    for (const label of ["widgets", "exact reads", "suggested connectors", "quick asks"]) expect(screen.queryByRole("list", { name: label })).toBeNull();
    expect(screen.queryByRole("button", { name: /^The exact read/ })).toBeNull();
  });

  it("shows no Tools, Hosts, Secrets or Skills section on a space's card", async () => {
    serve(mocks.api, { plugin: space() });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    for (const name of [/^Tools/, /^Hosts/, /^Secrets/, /^Skills/]) expect(screen.queryByRole("button", { name })).toBeNull();
  });

  it("a connector's card has no Space section", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.queryByRole("button", { name: /^Space/ })).toBeNull();
  });
});

describe("the page a new space lands on", () => {
  it("is titled for the space, and says nothing is created until the card is accepted", async () => {
    serve(mocks.api, { plugin: space() });
    open();
    expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("Set up Homelab");
    expect(screen.getByText("Nothing is created until you accept this card.")).toBeTruthy();
  });

  it("titles a connector's card for what it does, not as a space's set-up", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Adding Folder Reader");
    expect(screen.queryByText(/^Set up/)).toBeNull();
  });
});

describe("the steps above the card", () => {
  it("draws none for a space, which pulled no image and checked no tools", async () => {
    serve(mocks.api, { plugin: space() });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    expect(screen.queryByRole("list", { name: "install steps" })).toBeNull();
    expect(document.body.textContent).not.toMatch(/Pulling the image|Checking its tools/);
  });

  it("still draws them for a connector, whose install did both", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(within(screen.getByRole("list", { name: "install steps" })).getByText("Pulling the image")).toBeTruthy();
  });
});

describe("the tap on a space's card", () => {
  it("installs with one decide, asks for no folder, says nothing was started, and opens the space and not a connector page", async () => {
    serve(mocks.api, { plugin: space(), decide: () => Promise.resolve({
      id: CARD_ID, decision: "approved", resumed: false, status: "installed", connect: [],
      output: "The space homelab is installed. It runs no code and installed no connector." }) });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    const install = screen.getByRole("button", { name: /^Create space/ }) as HTMLButtonElement;
    expect(install.disabled).toBe(false);
    await act(async () => { fireEvent.click(install); });
    expect(await screen.findByText("Created. Each connector it suggests asks you on its own card.")).toBeTruthy();
    expect(screen.getByText("The space homelab is installed. It runs no code and installed no connector.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open space" }).getAttribute("href")).toBe("/spaces/homelab");
    expect(screen.queryByRole("link", { name: "Open connector" })).toBeNull();
    expect(calls(mocks.api).filter((c) => !c.startsWith("GET"))).toEqual([`POST /approvals/${CARD_ID}/decide`]);
  });

  it("says a taken name in the console's words and writes nothing else", async () => {
    serve(mocks.api, { plugin: space(), decide: () => Promise.resolve({
      id: CARD_ID, decision: "approved", resumed: false, status: "failed", connect: [],
      output: "Approved, and installing it failed: The space homelab is already installed, so this card changed nothing." }) });
    open();
    await screen.findByRole("heading", { name: "Homelab" });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Create space/ })); });
    expect(await screen.findByText(/already installed, so this card changed nothing/)).toBeTruthy();
    expect(calls(mocks.api).filter((c) => !c.startsWith("GET"))).toEqual([`POST /approvals/${CARD_ID}/decide`]);
  });
});
