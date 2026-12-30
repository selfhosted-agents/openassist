/* The Source and Used in cards of a plugin's page: where the plugin came from and what it is pinned at, and the spaces whose manifests list it. */
import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";

vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import Plugins from "../src/surfaces/plugins/Plugins";
import { FILESYSTEM, GOOGLE, serve } from "./plugin-detail-world";

function open(name = "filesystem") {
  return render(
    <MemoryRouter initialEntries={[`/plugins/${name}`]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
    </MemoryRouter>);
}

/** A space as `GET /spaces` writes it: its `plugins` are the sources the manifest lists (`checked:<name>`, `registry:<name>`, `package:<url>#sha256=<pin>`),
 *  never the bare names the plugins are installed under. */
const space = (name: string, plugins: string[]) => ({
  name, title: name.charAt(0).toUpperCase() + name.slice(1), icon: "folder", plugins, asks: [], memory: { area: name }, source: "checked", installed_at: 1,
});
const source = () => within(screen.getByRole("heading", { name: "Source" }).closest("section")!);
const image = (over: Record<string, unknown>) => ({ ...FILESYSTEM.servers[0]!, image: { kind: "pypi", ref: "workspace-mcp==2.2.1", ...over } });

beforeEach(() => {
  mocks.api.mockReset();
});

describe("Source", () => {
  it("says how far it is trusted in one phrase, and keeps the image and its pin under Technical details, with no second trust word", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Source" });
    expect(source().getByTestId("plugin-trust").textContent).toBe("Checked · on the checked list");
    expect(source().getByTestId("technical-details").getAttribute("aria-expanded")).toBe("false");
    expect(source().getByText("mcp/filesystem · v1.0.2 · pinned by digest")).toBeTruthy();
  });

  it("calls a connector whose checked build has a different one on offer checked when installed, never unchecked, in the phrase and the details alike", async () => {
    serve(mocks.api, { ...GOOGLE, publisher: "other", update: { to: "2.2.1" }, servers: [image({})] } as never);
    open("google-workspace");
    await screen.findByRole("heading", { name: "Source" });
    expect(source().getByTestId("plugin-trust").textContent).toBe("Checked when installed · the checked list now has a different build (update ready)");
    expect(document.body.textContent).not.toMatch(/\bunchecked\b/);
  });

  it("says a connector checked at a digest was checked at it, and a pypi image is pinned by lock", async () => {
    serve(mocks.api, { ...GOOGLE, servers: [image({})] } as never);
    open("google-workspace");
    await screen.findByRole("heading", { name: "Source" });
    expect(source().getByText("workspace-mcp==2.2.1 · checked at sha256:0123456789ab · pinned by lock")).toBeTruthy();
  });

  it("says checked at a digest only while the list vouches, and prints the bare digest for a connector it does not vouch for", async () => {
    serve(mocks.api, { ...GOOGLE, publisher: "other", servers: [image({})] } as never);
    open("google-workspace");
    await screen.findByRole("heading", { name: "Source" });
    expect(source().getByText("workspace-mcp==2.2.1 · sha256:0123456789ab · pinned by lock")).toBeTruthy();
    expect(source().getByTestId("plugin-trust").textContent).toBe("No longer checked · the checked list dropped this build");
    expect(document.body.textContent).not.toContain("checked at");
  });

  it("names the registry and the exact name a registry connector was looked up by, as unchecked", async () => {
    serve(mocks.api, { ...FILESYSTEM, source: "registry:io.github.owner/server", publisher: "other", servers: [image({ ref: "owner-server@1.4.0" })] } as never);
    open();
    await screen.findByRole("heading", { name: "Source" });
    expect(source().getByTestId("plugin-trust").textContent).toBe("Not checked · from the MCP registry (io.github.owner/server)");
    expect(source().getByText("owner-server@1.4.0 · v1.0.2 · pinned by lock")).toBeTruthy();
  });

  it("names a package by the host it was read from and the start of the pin the owner typed, as not reviewed", async () => {
    const pin = "4a0b7e1d".repeat(8);
    serve(mocks.api, { ...FILESYSTEM, source: `package:https://example.test/kit.tgz#sha256=${pin}`, publisher: "other", version: "sha256:4a0b7e1d8e9f",
      servers: [image({ kind: "oci", ref: "mcp/kit" })] } as never);
    open();
    await screen.findByRole("heading", { name: "Source" });
    expect(source().getByTestId("plugin-trust").textContent).toBe("Not checked · a package you added by its address");
    expect(source().getByText("mcp/kit · pinned at sha256:4a0b7e1d8e9f · package at example.test · not reviewed · image pinned by digest")).toBeTruthy();
  });

  it("says nothing for a connector whose files are not whole, which has no source to read", async () => {
    serve(mocks.api, { ...FILESYSTEM, source: undefined, version: undefined, servers: [], tools: [] } as never);
    open();
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("heading", { name: "Source" })).toBeNull();
  });
});

describe("Used in", () => {
  it("lists the spaces that name the connector, each a link to its page, and none that do not", async () => {
    serve(mocks.api, FILESYSTEM, { spaces: () => Promise.resolve([space("mac", ["checked:filesystem", "checked:obsidian"]), space("work", ["checked:github"]), space("home", ["checked:filesystem"])]) });
    open();
    const list = await screen.findByRole("list", { name: "spaces that use it" });
    const links = within(list).getAllByRole("link");
    expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([["Mac", "/spaces/mac"], ["Home", "/spaces/home"]]);
    // The prototype's filled tag, not the outlined chip.
    for (const link of links) expect([link.classList.contains("spc"), link.classList.contains("chip")]).toEqual([true, false]);
  });

  it("matches a registry connector by the exact name it was looked up by, and does not take a checked connector of the same name for it", async () => {
    serve(mocks.api, { ...FILESYSTEM, name: "mcp-grafana", title: "Grafana", source: "registry:io.github.grafana/mcp-grafana" } as never, {
      spaces: () => Promise.resolve([space("home", ["registry:io.github.grafana/mcp-grafana"]), space("work", ["checked:mcp-grafana"])]) });
    open("mcp-grafana");
    const list = await screen.findByRole("list", { name: "spaces that use it" });
    expect(within(list).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["/spaces/home"]);
  });

  it("draws no card for a connector no space uses", async () => {
    serve(mocks.api, FILESYSTEM, { spaces: () => Promise.resolve([space("work", ["checked:github"])]) });
    open();
    await screen.findByRole("heading", { name: "Source" });
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/spaces"));
    expect(screen.queryByRole("heading", { name: "Used in" })).toBeNull();
  });

  it("says the spaces could not be read, and never a shorter list", async () => {
    serve(mocks.api, FILESYSTEM, { spaces: () => Promise.reject(new ApiError(503, "the spaces are not readable")) });
    open();
    expect(await screen.findByText("Could not read your spaces: the spaces are not readable")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "spaces that use it" })).toBeNull();
  });

  it("sits after Source and before Remove in the side column", async () => {
    serve(mocks.api, FILESYSTEM, { spaces: () => Promise.resolve([space("mac", ["checked:filesystem"])]) });
    open();
    const used = await screen.findByRole("heading", { name: "Used in" });
    const after = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(after(screen.getByRole("heading", { name: "Source" }), used)).toBe(true);
    expect(after(used, screen.getByRole("button", { name: /^Remove .+…$/ }))).toBe(true);
  });
});
