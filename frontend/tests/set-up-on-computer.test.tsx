/* The phone's one row for work that wants a computer (`docs/specs/phone.md`, "Phone scope"): drawn below the product's phone line and nowhere else, it names the console's
 * address and still opens the screen. Nothing is hidden or refused: the screens it sits on are drawn as ever. The line is a media query (`useNarrow`), never a device. */
import { cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useStream: () => ({ counts: {}, identity: null, revisions: {} }),
  useRevision: () => 0,
}));

import { SetUpOnComputer } from "../src/kernel/ui/SetUpOnComputer";
import Advanced from "../src/surfaces/advanced/Advanced";
import Plugins from "../src/surfaces/plugins/Plugins";

const width = (narrow: boolean) => vi.stubGlobal("matchMedia", (query: string) => ({
  matches: narrow && query.includes("47.5rem"), media: query, addEventListener: () => {}, removeEventListener: () => {},
}));
const ROW = "set-up-on-a-computer";

beforeEach(() => { mocks.api.mockReset(); mocks.api.mockImplementation(() => Promise.resolve([])); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("the Set up on a computer row", () => {
  it("below the phone line says so, gives the console's address, and is a link to the screen it stands for", () => {
    width(true);
    render(<MemoryRouter><SetUpOnComputer to="/models" what="Model setup is a long form." /></MemoryRouter>);
    const row = screen.getByTestId(ROW);
    expect(within(row).getByText("Set up on a computer")).toBeTruthy();
    expect(within(row).getByText("Model setup is a long form.")).toBeTruthy();
    expect(within(row).getByText(window.location.origin)).toBeTruthy();
    expect(row.getAttribute("href"), "following it still opens the screen").toBe("/models");
  });

  it("is not drawn at the product's width, where there is no row to follow", () => {
    width(false);
    render(<MemoryRouter><SetUpOnComputer to="/models" what="Model setup is a long form." /></MemoryRouter>);
    expect(screen.queryByTestId(ROW)).toBeNull();
    expect(screen.queryByText("Set up on a computer")).toBeNull();
  });

  it("is not drawn where the width cannot be asked (a test with no matchMedia): the desktop shape", () => {
    vi.stubGlobal("matchMedia", undefined);
    render(<MemoryRouter><SetUpOnComputer to="/models" what="x" /></MemoryRouter>);
    expect(screen.queryByTestId(ROW)).toBeNull();
  });

  it("is a plain row, not a link, on the screen it stands for", () => {
    width(true);
    render(<MemoryRouter><SetUpOnComputer what="Uploading a folder is done there." /></MemoryRouter>);
    const row = screen.getByTestId(ROW);
    expect(row.getAttribute("href")).toBeNull();
    expect(row.textContent).toContain(window.location.origin);
  });
});

describe("where the row stands", () => {
  const advanced = () => render(<MemoryRouter><Advanced /></MemoryRouter>);

  it("is at the head of Advanced on a phone, and every card is still there", async () => {
    width(true);
    advanced();
    expect(screen.getByTestId(ROW).getAttribute("href")).toBe("/overview");
    expect((await screen.findAllByTestId("advanced-card")).map((c) => c.querySelector("b")!.textContent)).toEqual(["System view", "Map", "Activity", "Trace", "How it works"]);
  });

  it("is not on Advanced at the product's width", async () => {
    width(false);
    advanced();
    await screen.findAllByTestId("advanced-card");
    expect(screen.queryByTestId(ROW)).toBeNull();
  });

  it("is on the connector list on a phone, leading to the Marketplace, and not at the product's width", async () => {
    const list = () => render(<MemoryRouter initialEntries={["/plugins"]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
    width(true);
    list();
    expect((await screen.findByTestId(ROW)).getAttribute("href")).toBe("/plugins/marketplace");
    cleanup();
    width(false);
    list();
    await screen.findByRole("heading", { level: 1, name: "Connectors" });
    expect(screen.queryByTestId(ROW)).toBeNull();
  });
});
