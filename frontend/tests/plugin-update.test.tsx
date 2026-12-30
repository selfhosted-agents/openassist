/* Update (`docs/specs/plugins.md`, PNP-28): the offer on a plugin's page, the sheet its tap opens with what the update changes, the tap there
 * that starts it, the sentence an update that grew nothing ends with, and the card for one that did. The card is the install card for the new pin
 * with what grew at its top, and the same tap: it asks for no folder, since the owner's are kept. */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { ApiError } from "../src/kernel/lib/api";
import { Button } from "../src/kernel/ui/kit";
import InstallPage from "../src/surfaces/plugins/InstallPage";
import Plugins from "../src/surfaces/plugins/Plugins";
import { FILESYSTEM, serve as serveDetail } from "./plugin-detail-world";
import { card, CARD_ID, JOB, row, serve } from "./fixtures/plugincard";

const GREW = ["reach cdn.example.test", "offer a new write tool, delete_file"];
const update = (over: Record<string, unknown> = {}) => card({ version: "1.1.0", update: { from: "1.0.2", grown: GREW }, ...over });
const waiting = () => row(update(), { rule: "PLUGIN:update", preview: { kind: "grant", tool: "plugin", derived: true, action: "Update connector folder-reader 1.1.0",
  plugin: update(), card_text: "Update folder-reader 1.1.0 from 1.0.2?" } });

const Where = () => <p data-testid="where">{useLocation().pathname}</p>;
const card_ = () => render(
  <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
    <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
  </MemoryRouter>,
);
const page = (path: string) => render(
  <MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/plugins/install/:key" element={<><InstallPage /><Where /></>} />
      <Route path="/plugins/*" element={<><Plugins /><Where /></>} />
    </Routes>
  </MemoryRouter>,
);
const posted = () => mocks.api.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method === "POST").map(([path]) => path);
const PREVIEW = { name: "filesystem", title: "Filesystem", from: { version: "1.0.2", image: { kind: "oci", ref: "mcp/filesystem", digest: `sha256:${"a".repeat(64)}` } },
  to: { version: "1.1.0", image: { kind: "oci", ref: "mcp/filesystem", digest: `sha256:${"b".repeat(64)}` } }, grows: ["reach cdn.example.test"] };
/** The plugin's page, its preview and its update's start, over the detail world: `start` answers the POST. */
const offer = (start: () => Promise<unknown>, preview: () => Promise<unknown> = () => Promise.resolve(PREVIEW)) => {
  serveDetail(mocks.api, { ...FILESYSTEM, update: { to: "1.1.0" } } as never, {});
  const base = mocks.api.getMockImplementation()!;
  mocks.api.mockImplementation((path: string, init?: { method?: string }) =>
    path === "/plugins/filesystem/update" ? (init?.method === "POST" ? start() : preview()) : base(path, init));
};

beforeEach(() => { mocks.api.mockReset(); });

describe("the offer", () => {
  it("is a button on the connector's page that opens what the update changes, and only the sheet's Update starts it and follows the job", async () => {
    offer(() => Promise.resolve({ job: JOB }));
    page("/plugins/filesystem");
    fireEvent.click(await screen.findByRole("button", { name: "Update filesystem" }));
    const sheet = await screen.findByRole("dialog", { name: "Update Filesystem?" });
    expect(await within(sheet).findByText("From v1.0.2 to v1.1.0.")).toBeTruthy();
    expect(within(within(sheet).getByRole("list", { name: "what it would newly do" })).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Reach cdn.example.test"]);
    expect(within(sheet).getByText(`mcp/filesystem · sha256:${"b".repeat(12)}…`)).toBeTruthy();
    expect(within(sheet).getByText(/comes to you as a card first/)).toBeTruthy();
    expect(posted()).toEqual([]);
    fireEvent.click(within(sheet).getByRole("button", { name: "Update filesystem now" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe(`/plugins/install/${JOB}`));
    expect(posted()).toEqual(["/plugins/filesystem/update"]);
  });

  it("says a new build of the same version as one, and that it can reach nothing new, and Cancel starts nothing", async () => {
    offer(() => Promise.resolve({ job: JOB }), () => Promise.resolve({ ...PREVIEW, to: { ...PREVIEW.to, version: "1.0.2" }, grows: [] }));
    page("/plugins/filesystem");
    fireEvent.click(await screen.findByRole("button", { name: "Update filesystem" }));
    const sheet = await screen.findByRole("dialog", { name: "Update Filesystem?" });
    expect(await within(sheet).findByText("Same version, v1.0.2: a new build of it.")).toBeTruthy();
    expect(within(sheet).getByText("Nothing new: no new host, secret, folder or permission.")).toBeTruthy();
    fireEvent.click(within(sheet).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(posted()).toEqual([]);
  });

  it("is plainly an update available, in a quiet chip, with the connector's description kept; the button names the version only when it is another one", async () => {
    serveDetail(mocks.api, { ...FILESYSTEM, version: "0.1.0", blurb: "Reads and writes the folders you gave it.", update: { to: "0.1.0" } } as never, {});
    page("/plugins/filesystem");
    const chip = await screen.findByText("Update ready");
    expect(chip.getAttribute("title")).toContain("Updating shows what the new build can newly do, and nothing changes until you agree.");
    expect(screen.queryByText("Update available")).toBeNull();
    expect(screen.getByText("Reads and writes the folders you gave it.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Update filesystem" }).textContent).toBe("Update");
    expect(document.body.textContent).not.toContain("Update to v0.1.0");
    cleanup();
    serveDetail(mocks.api, { ...FILESYSTEM, version: "1.0.2", update: { to: "1.1.0" } } as never, {});
    page("/plugins/filesystem");
    expect((await screen.findByRole("button", { name: "Update filesystem" })).textContent).toBe("Update to v1.1.0");
    expect(screen.getByText("Update available")).toBeTruthy();
  });

  it("is the quiet button beside its quiet chip, not the page's one loud button", async () => {
    serveDetail(mocks.api, { ...FILESYSTEM, update: { to: "1.1.0" } } as never, {});
    page("/plugins/filesystem");
    const update = await screen.findByRole("button", { name: "Update filesystem" });
    expect(update.hasAttribute("data-primary")).toBe(false);
    render(<Button primary>Commit</Button>);
    expect(screen.getByRole("button", { name: "Commit" }).hasAttribute("data-primary")).toBe(true);     // the kit marks the primary, so the first check can fail
  });

  it("says as much on the list, and names a version only when it is another one", async () => {
    mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/plugins" ? [
      { ...FILESYSTEM, tier: "low", version: "0.1.0", update: { to: "0.1.0" } },
      { ...FILESYSTEM, tier: "low", name: "github", title: "Github", version: "1.0.2", update: { to: "1.1.0" } }] : []));
    page("/plugins");
    const chips = await screen.findAllByTestId("plugin-update");
    expect(chips.map((l) => l.textContent)).toEqual(["update ready", "update to v1.1.0"]);
    // ONE TAB STOP per row for the plugin: the update is words under the title's link, not a second link to the same page.
    const title = screen.getByRole("link", { name: "Github" });
    expect(title.getAttribute("href")).toBe("/plugins/github");
    expect(title.getAttribute("aria-describedby")).toBe(chips[1]!.id);
    expect(screen.queryByRole("link", { name: /^update/ })).toBeNull();
  });

  it("is not there when the connector is at the pin its source names, and nothing is sent without a tap", async () => {
    serveDetail(mocks.api);
    page("/plugins/filesystem");
    await screen.findByRole("button", { name: /^Remove .+…$/ });
    expect(screen.queryByRole("button", { name: /^Update/ })).toBeNull();
    expect(posted()).toEqual([]);
  });

  it("a failed update's page is titled for the update, and its Try again returns to the connector's page, not to the Marketplace", async () => {
    offer(() => Promise.resolve({ job: JOB }));
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => path === `/plugins/install/${JOB}`
      ? Promise.resolve({ state: "failed", step: "pulling", kind: "update", name: "filesystem", title: "Filesystem", error: "the new pin's image digest does not match" })
      : base(path, init));
    page("/plugins/filesystem");
    fireEvent.click(await screen.findByRole("button", { name: "Update filesystem" }));
    fireEvent.click(await screen.findByRole("button", { name: "Update filesystem now" }));
    expect((await screen.findByRole("link", { name: "Try again" })).getAttribute("href")).toBe("/plugins/filesystem");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Couldn't update Filesystem");
    expect(screen.getByRole("link", { name: "back to Filesystem" }).getAttribute("href")).toBe("/plugins/filesystem");
  });

  it("says why in the sheet when the console refuses to start one, and stays on the page", async () => {
    offer(() => Promise.reject(new ApiError(409, "filesystem is already at the pin its source names.", "up_to_date")));
    page("/plugins/filesystem");
    fireEvent.click(await screen.findByRole("button", { name: "Update filesystem" }));
    fireEvent.click(await screen.findByRole("button", { name: "Update filesystem now" }));
    expect((await screen.findByRole("alert")).textContent).toContain("already at the pin its source names");
    expect(screen.getByTestId("where").textContent).toBe("/plugins/filesystem");
  });
});

describe("an update that grew nothing", () => {
  it("ends on the sentence the console wrote, under the update's title, with no card to tap and the way to the connector", async () => {
    const says = "Updated folder-reader from 1.0.2 to 1.1.0: nothing it can reach grew, and each tool kept its position.";
    serve(mocks.api, { job: () => Promise.resolve({ state: "installed", step: "card", kind: "update", name: "folder-reader", title: "Folder Reader", says }) });
    card_();
    expect(await screen.findByText(says)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^(Install|Update)$/ })).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Folder Reader: update done");
    expect(screen.getByRole("link", { name: "Open Folder Reader" }).getAttribute("href")).toBe("/plugins/folder-reader");
  });
});

describe("the update card", () => {
  const open = async () => { serve(mocks.api, { row: () => Promise.resolve(waiting()) }); card_(); await screen.findByRole("heading", { name: "Folder Reader" }); };

  it("heads with what grew over the version it was accepted at, and offers Update, not Install", async () => {
    await open();
    expect(screen.getByText("Update · waiting for you")).toBeTruthy();
    expect(screen.getByText("Wider than v1.0.2")).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "what grew" })).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Reach cdn.example.test", "Offer a new write tool, delete_file"]);
    expect((screen.getByRole("button", { name: "Update" }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
  });

  it("a tap the console answers as failed ends with Try again to the connector's page", async () => {
    serve(mocks.api, { row: () => Promise.resolve(waiting()), decide: () => Promise.resolve({ id: CARD_ID, status: "failed", output: "Approved, and installing it failed: the pin moved." }) });
    card_();
    await screen.findByRole("heading", { name: "Folder Reader" });
    fireEvent.click(screen.getByRole("button", { name: "Update" }));
    expect((await screen.findByRole("link", { name: "Try again" })).getAttribute("href")).toBe("/plugins/folder-reader");
  });

  it("is called Update, not Install, by its card, its button and the page's title", async () => {
    await open();
    expect(screen.getByText("Update · waiting for you")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Updating Folder Reader");
    expect(screen.queryByText(/^Install/)).toBeNull();
  });

  it("asks for no folder: the owner's are kept", async () => {
    await open();
    expect(screen.queryByLabelText(/^Folder for/)).toBeNull();
  });

  it("a tap approves the card by its fingerprint and says it is updated, and never saves a folder", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Update" }));
    expect(await screen.findByRole("heading", { name: "Folder Reader is updated" })).toBeTruthy();
    expect(screen.getByText("Updated · its sandbox starts on the new pin on first use.")).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith(`/approvals/${CARD_ID}/decide`, { method: "POST", action: expect.any(Object), body: { decision: "approve", content_sha256: "c".repeat(64) } });
    expect(mocks.api.mock.calls.some(([path]) => String(path).endsWith("/settings"))).toBe(false);
  });

  it("Cancel writes nothing and says so in the update's words", async () => {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Not updated. Nothing was written.")).toBeTruthy();
  });

  it("an install card has none of this", async () => {
    serve(mocks.api);
    card_();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.queryByText(/^Wider than/)).toBeNull();
    expect(screen.getByRole("button", { name: "Install" })).toBeTruthy();
  });

  it("a decided update reads as a record of an update", async () => {
    const plugin = update();
    serve(mocks.api, { row: () => Promise.resolve({ ...waiting(), pending: false, actionable: false, preview: null, decided_at: 1_700_000_100_000, decision: "approved",
      input_digest: JSON.stringify({ job: JOB, plugin }) }), job: () => Promise.resolve({ state: "installed", step: "card", card_id: CARD_ID }) });
    card_();
    expect(await screen.findByText("Update · updated")).toBeTruthy();
  });
});
