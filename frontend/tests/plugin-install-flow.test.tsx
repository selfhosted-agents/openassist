/* The tap on the install card: approve first, then the folder, then the Google connect; or Cancel, which writes nothing. The
 * order is the ruling: `PUT /plugins/{name}/settings` needs the plugin to exist, so the folder is saved after the decide, and the
 * PUT's own refusal is drawn where the folder was typed. */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import InstallPage from "../src/surfaces/plugins/InstallPage";
import { Access } from "../src/surfaces/plugins/Access";
import type { PluginDetail } from "../src/surfaces/plugins/types";
import Plugins from "../src/surfaces/plugins/Plugins";
import { deferred } from "./fixtures/deferred";
import { calls, card, CARD_ID, hosted, JOB, serve, row, tool, decided } from "./fixtures/plugincard";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const FOLDER = "/home/example/Documents";
const open = () => render(
  <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
    <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
  </MemoryRouter>,
);
const install = () => screen.getByRole("button", { name: /^Install/ }) as HTMLButtonElement;
const notNow = () => screen.getByRole("button", { name: /^Cancel/ }) as HTMLButtonElement;
const folder = () => screen.getByRole("textbox", { name: "Folder for /data" }) as HTMLInputElement;
const type = (value: string) => fireEvent.change(folder(), { target: { value } });
const tap = (button: HTMLElement) => act(async () => { fireEvent.click(button); });
const writes = () => calls(mocks.api).filter((c) => !c.startsWith("GET"));
const GOOGLE_SCOPES = ["https://scopes.example.test/mail.read", "https://scopes.example.test/mail.send"];
const GOOGLE_FLOW = { name: "google-oauth", service: "google", scopes: GOOGLE_SCOPES, url: "https://accounts.example.test/consent?state=abc", expires_in_s: 600 };
const installed = (connect: object[]) => ({ id: CARD_ID, status: "installed", resumed: false, output: "installed", connect });
/** A plugin that declares a folder and signs in to a service: the folder is saved before the sign-in is offered. */
const both = () => hosted({ tier: "low", files: [{ path: "/data", mode: "ro", host_dir: null }] });

beforeEach(() => { mocks.api.mockReset(); vi.restoreAllMocks(); });

describe("a connector the safety check keeps off for a host", () => {
  const OFF = "start: this machine does not admit api.gadgets.example, so it installs and stays off until it does";
  const keptOff = () => card({ files: [], hosts: ["api.gadgets.example"], unadmitted: ["api.gadgets.example"], cant: [OFF, "reach any other host"] });

  it("says before the tap that it will install and stay off, and after it that it is off, never that its sandbox starts on first use", async () => {
    serve(mocks.api, { plugin: keptOff() });
    open();
    expect(await screen.findByText(OFF)).toBeTruthy();
    await tap(install());
    expect(await screen.findByText("Installed · off: this machine does not admit api.gadgets.example.")).toBeTruthy();
    expect(screen.queryByText("Its sandbox starts the first time a chat needs it.")).toBeNull();
  });

  it("keeps the words of an install for a connector whose hosts are all admitted", async () => {
    serve(mocks.api, { plugin: card({ files: [], unadmitted: [] }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    await tap(install());
    expect(await screen.findByText("Its sandbox starts the first time a chat needs it.")).toBeTruthy();
  });
});

describe("a connector whose tools alone would fill the default local model's window", () => {
  const FIT = { model: "qwen2.5:7b-instruct", window: 16_384, tools: 14_800 };

  it("says so in one line before the tap, and the tap is the same tap", async () => {
    serve(mocks.api, { plugin: card({ files: [] }), job: () => Promise.resolve({ state: "needs_accept", step: "card", card_id: CARD_ID, fit: FIT }) });
    open();
    const note = await screen.findByTestId("fit-note");
    expect(note.textContent).toBe("Folder Reader\u2019s tools alone fill qwen2.5:7b-instruct\u2019s window here, so a chat on it will offer to send without them.");
    expect(note.getAttribute("role")).toBe("note");
    expect(note.className).not.toMatch(/text-stop|text-signal|text-here/);
    expect(install().disabled).toBe(false);
  });

  it("says nothing for a connector that fits, and nothing on a card read by its own id", async () => {
    serve(mocks.api, { plugin: card({ files: [] }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.queryByTestId("fit-note")).toBeNull();
  });
});

describe("an install card's deadline", () => {
  const plain = () => card({ files: [] });

  it("is said on the card in the words every approval card uses, as the console gave it", async () => {
    serve(mocks.api, { plugin: plain(), row: () => Promise.resolve(row(plain(), { expires_at: Date.now() + 6 * 3600_000 })) });
    open();
    expect((await screen.findByTestId("approval-expires")).textContent).toBe("expires in 6 h");
    expect(install().disabled).toBe(false);
  });

  it("closes the card when it passes: no Install, no Cancel, the words every card uses", async () => {
    serve(mocks.api, { plugin: plain(), row: () => Promise.resolve(row(plain(), { expires_at: Date.now() + 1_500 })) });
    open();
    await screen.findByTestId("approval-expires");
    expect(await screen.findByText("Expired, nothing ran", {}, { timeout: 4_000 })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
    expect(screen.queryByTestId("approval-expires")).toBeNull();
  });

  it("is not made up when the console gave none", async () => {
    serve(mocks.api, { plugin: plain() });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.queryByTestId("approval-expires")).toBeNull();
  });
});

describe("a connector that declares a folder slot", () => {
  const slotted = () => card({
    files: [{ path: "/mnt", mode: "rw", host_dir: null, many: true }],
    can: ["reach no host", "read and write every file in each folder you add, up to 8 folders (none until you add one), shown to it under /mnt", "run in its own sandbox"],
    cant: ["reach the network", "hold any secret", "touch your files outside the folders you add"],
  });

  it("asks for no folder, since a slot has none until one is added, and installs on the tap with nothing saved", async () => {
    serve(mocks.api, { plugin: slotted() });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.queryByRole("textbox", { name: /^Folder for/ })).toBeNull();
    expect(screen.queryByText("Pick a folder.")).toBeNull();
    expect(install().disabled).toBe(false);
    expect(screen.getByText(/every file in each folder you add, up to 8 folders \(none until you add one\)/)).toBeTruthy();
    await tap(install());
    await screen.findByText("Its sandbox starts the first time a chat needs it.");
    expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
  });

  it("says 'You pick a folder next' on its Folders row, where it said 'none' with nothing behind it", async () => {
    serve(mocks.api, { plugin: slotted() });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    const row = screen.getByRole("button", { name: /^Folders/ });
    expect(row.textContent).toContain("you pick next");
    expect(row.textContent).not.toMatch(/none/i);
    expect(screen.getByText(/^You pick a folder next, on the page that opens after Install\. Until you do, it can see none\./)).toBeTruthy();
    expect(within(row.parentElement!).queryByText("None.")).toBeNull();
  });

  it("keeps 'none' for a card with no folder slot and no folder", async () => {
    serve(mocks.api, { plugin: card({ files: [] }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.getByRole("button", { name: /^Folders/ }).textContent).toContain("none");
    expect(screen.queryByText(/You pick a folder next/)).toBeNull();
  });

  it("still asks for the folder of a single path declared beside the slot", async () => {
    serve(mocks.api, { plugin: card({ files: [{ path: "/mnt", mode: "rw", host_dir: null, many: true }, { path: "/data", mode: "ro", host_dir: null }] }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(install().disabled).toBe(true);
    type(FOLDER);
    expect(install().disabled).toBe(false);
    await tap(install());
    await screen.findByText("Its sandbox starts the first time a chat needs it.");
    const [, put] = mocks.api.mock.calls.find(([path]) => String(path).endsWith("/settings"))!;
    expect(put.body).toEqual({ files: [{ path: "/data", host_dir: FOLDER, mode: "ro" }] });
  });
});

describe("the folder", () => {
  it("will not install a folder-bound connector with no folder, and says so", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(install().disabled).toBe(true);
    expect(screen.getByText("Pick a folder.")).toBeTruthy();
    type("   ");
    expect(install().disabled).toBe(true);
    type(FOLDER);
    expect(install().disabled).toBe(false);
    expect(screen.queryByText("Pick a folder.")).toBeNull();
    expect(writes()).toEqual([]);
  });

  it("approves first and saves the folder second, with the fingerprint the card showed and the folder as typed", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    type(FOLDER);
    await tap(install());
    expect(await screen.findByText("Its sandbox starts the first time a chat needs it.")).toBeTruthy();
    expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`, "PUT /plugins/folder-reader/settings"]);
    const [, decide] = mocks.api.mock.calls.find(([path]) => String(path).endsWith("/decide"))!;
    expect(decide.body).toEqual({ decision: "approve", content_sha256: "c".repeat(64) });
    const [, put] = mocks.api.mock.calls.find(([path]) => String(path).endsWith("/settings"))!;
    expect(put.body).toEqual({ files: [{ path: "/data", host_dir: FOLDER, mode: "ro" }] });
    expect(screen.getByText(`${FOLDER} → /data · read-only`)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open connector" }).getAttribute("href")).toBe("/plugins/folder-reader");
  });

  it("shows a 2 kB folder path whole once it is saved", async () => {
    const long = `/home/example/${"d".repeat(2030)}`;
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    type(long);
    await tap(install());
    expect((await screen.findByText(`${long} → /data · read-only`, { normalizer: (s) => s })).textContent).toBe(`${long} → /data · read-only`);
  });

  it("offers read-write only when the connector declared it, and sends the mode picked", async () => {
    serve(mocks.api, { plugin: card({ files: [{ path: "/data", mode: "rw", host_dir: null }] }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    const group = screen.getByRole("group", { name: "Access to /data" });
    expect(group.querySelectorAll("button")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "read-only" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "read-write" }));
    type(FOLDER);
    await tap(install());
    await screen.findByText("Its sandbox starts the first time a chat needs it.");
    const [, put] = mocks.api.mock.calls.find(([path]) => String(path).endsWith("/settings"))!;
    expect(put.body).toEqual({ files: [{ path: "/data", host_dir: FOLDER, mode: "rw" }] });
  });

  it("a high-tier connector is given its folders read-only, whatever it declared", async () => {
    serve(mocks.api, { plugin: card({ tier: "high", files: [{ path: "/data", mode: "rw", host_dir: null }] }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.queryByRole("group", { name: "Access to /data" })).toBeNull();
    expect(screen.getByText("read-only")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Tools/ }));
    type(FOLDER);
    await tap(install());
    await screen.findByText("Its sandbox starts the first time a chat needs it.");
    const [, put] = mocks.api.mock.calls.find(([path]) => String(path).endsWith("/settings"))!;
    expect(put.body).toEqual({ files: [{ path: "/data", host_dir: FOLDER, mode: "ro" }] });
  });

  it("a read-only connector offers no way to widen it", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(screen.queryByRole("group", { name: "Access to /data" })).toBeNull();
    expect(screen.getByText("read-only")).toBeTruthy();
  });

  it("says the install happened and its folder was not saved, offers no sign-in until a save goes through, and keeps the folder editable", async () => {
    const refusal = "Each folder is {path, host_dir, mode?}: an absolute host_dir of at most 4096 characters.";
    let tries = 0;
    serve(mocks.api, { plugin: both(), decide: () => Promise.resolve(installed([GOOGLE_FLOW])),
      save: (body) => (++tries === 1 ? Promise.reject(new ApiError(400, refusal, "bad_files")) : Promise.resolve({ files: [{ ceiling: "ro", ...(body.files as object[])[0] }] })) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    type("Documents");
    await tap(install());
    expect(await screen.findByText(`Installed; its folder wasn't saved: ${refusal}`)).toBeTruthy();
    expect(screen.queryByText("Its sandbox starts the first time a chat needs it.")).toBeNull();
    expect(screen.queryByRole("button", { name: /Sign in/ })).toBeNull();
    expect(folder().value).toBe("Documents");
    type(FOLDER);
    await tap(screen.getByRole("button", { name: "Save folder" }));
    expect(await screen.findByText(`${FOLDER} → /data · read-only`)).toBeTruthy();
    expect(screen.queryByText(/its folder wasn't saved/)).toBeNull();
    expect(screen.getByText("Its sandbox starts the first time a chat needs it.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in with Google" })).toBeTruthy();
    expect(writes().filter((c) => c.startsWith("PUT"))).toHaveLength(2);
  });

  it("waits for the folder to be saved before it offers the sign-in, and says it is saving meanwhile", async () => {
    const save = deferred<unknown>();
    serve(mocks.api, { plugin: both(), decide: () => Promise.resolve(installed([GOOGLE_FLOW])), save: () => save.promise });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    type(FOLDER);
    await tap(install());
    expect(await screen.findByText("Installed · saving its folder…")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Sign in/ })).toBeNull();
    await act(async () => save.resolve({ files: [{ path: "/data", mode: "ro", ceiling: "ro", host_dir: FOLDER }] }));
    expect(await screen.findByRole("button", { name: "Sign in with Google" })).toBeTruthy();
  });

  it("goes straight to the sign-in when the connector declares no folder, with nothing saved", async () => {
    serve(mocks.api, { plugin: hosted({ tier: "low" }), decide: () => Promise.resolve(installed([GOOGLE_FLOW])) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    expect(await screen.findByRole("button", { name: "Sign in with Google" })).toBeTruthy();
    expect(screen.getByText("Its sandbox starts the first time a chat needs it.")).toBeTruthy();
    expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
  });

  it("saves no folder when the install itself was refused, and says the refusal", async () => {
    const output = "Approved, and installing it failed: The checked list changed since this card was filed.";
    serve(mocks.api, { decide: () => Promise.resolve({ id: CARD_ID, decision: "approved", resumed: false, status: "failed", output }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    type(FOLDER);
    await tap(install());
    expect(await screen.findByText(output)).toBeTruthy();
    expect(screen.queryByText(/^Installed/)).toBeNull();
    expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
    expect(screen.getByRole("link", { name: "Try again" }).getAttribute("href")).toBe("/plugins/marketplace");
  });

  it("a card the console had already moved past says so and writes nothing", async () => {
    serve(mocks.api, { decide: () => Promise.resolve({ id: CARD_ID, resumed: false, status: "withdrawn", note: "That card was withdrawn before your tap." }) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    type(FOLDER);
    await tap(install());
    expect(await screen.findByText("That card was withdrawn before your tap.")).toBeTruthy();
    expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
  });

  it("a tap the console refuses as stale says the sentence and offers nothing to retry", async () => {
    serve(mocks.api, { decide: () => Promise.reject(new ApiError(409, "withdrawn: superseded by a later install of the same connector", "expired")) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    type(FOLDER);
    await tap(install());
    expect(await screen.findByText("withdrawn: superseded by a later install of the same connector")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
    expect(writes()).toEqual([`POST /approvals/${CARD_ID}/decide`]);
  });

  it("a tap that never reached the console leaves the verbs where they were", async () => {
    serve(mocks.api, { decide: () => Promise.reject(new ApiError(0, "no response within 20s")) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    type(FOLDER);
    await tap(install());
    expect((await screen.findByRole("alert")).textContent).toBe("no response within 20s");
    expect(install().disabled).toBe(false);
  });
});

describe("the Google connect", () => {
  const consent = "https://accounts.example.test/consent?state=abc";

  it("offers Sign in with Google for the secret that was not held, and opens the consent in a tab of its own", async () => {
    const open_ = vi.spyOn(window, "open").mockReturnValue(null);
    serve(mocks.api, { plugin: hosted({ tier: "low" }), decide: () => Promise.resolve({ id: CARD_ID, status: "installed", resumed: false, output: "installed", connect: [{ name: "google-oauth", service: "google", scopes: GOOGLE_SCOPES, url: consent, expires_in_s: 600 }] }) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    const button = await screen.findByRole("button", { name: "Sign in with Google" });
    expect(screen.getByText("The link works for 10 minutes.")).toBeTruthy();
    expect(open_).not.toHaveBeenCalled();
    fireEvent.click(button);
    expect(open_).toHaveBeenCalledWith(consent, "_blank", "noopener");
  });

  it("reads the connector again when the owner comes back and says connected only when the vault says so", async () => {
    vi.spyOn(window, "open").mockReturnValue(null);
    let held = false;
    serve(mocks.api, { plugin: hosted({ tier: "low" }),
      decide: () => Promise.resolve({ id: CARD_ID, status: "installed", resumed: false, output: "installed", connect: [{ name: "google-oauth", service: "google", scopes: GOOGLE_SCOPES, url: consent }] }),
      detail: () => Promise.resolve({ name: "mail-bridge", secrets: [{ name: "google-oauth", kind: "oauth", held }] }) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    fireEvent.click(await screen.findByRole("button", { name: "Sign in with Google" }));
    await act(async () => { fireEvent.focus(window); });
    expect(await screen.findByText("Not connected yet.")).toBeTruthy();
    held = true;
    fireEvent.click(screen.getByRole("button", { name: "Sign in with Google" }));
    await act(async () => { fireEvent.focus(window); });
    expect(await screen.findByText("Connected.")).toBeTruthy();
    expect(calls(mocks.api).filter((c) => c === "GET /plugins/mail-bridge")).toHaveLength(2);
  });

  it("a flow that could not start says why in one sentence, once, and points at the connector's page, with no button to press", async () => {
    /* The wire as the console answers it for a machine with no Google client: the flow carries the owner's sentence, and the output no longer repeats it. */
    const says = "Google sign-in is not set up on this machine yet. Set it up in Settings, under Account and connected accounts, and then sign in.";
    const output = "Each tool is at the position its card showed. The safety check has loaded it.";
    serve(mocks.api, { plugin: hosted({ tier: "low" }), decide: () => Promise.resolve({ id: CARD_ID, status: "installed", resumed: false, output, connect: [{ name: "google-oauth", service: "google", scopes: GOOGLE_SCOPES, says }] }) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    expect(await screen.findAllByText(says)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /Sign in/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Open connector" }).getAttribute("href")).toBe("/plugins/mail-bridge");
    const text = document.body.textContent ?? "";
    for (const dev of ["could not start connecting", "Connect it from the connector's page", "OPENASSIST_", "`", "Library"]) expect(text).not.toContain(dev);
  });

  it("a flow that could not start and gave no reason says only that signing in could not start", async () => {
    serve(mocks.api, { plugin: hosted({ tier: "low" }), decide: () => Promise.resolve({ id: CARD_ID, status: "installed", resumed: false, output: "installed", connect: [{ name: "google-oauth", service: "google", scopes: GOOGLE_SCOPES }] }) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    expect(await screen.findByText("Signing in could not start.")).toBeTruthy();
  });

  it("labels each sign-in with the service its own link opens, whatever order the card lists its services in", async () => {
    const open_ = vi.spyOn(window, "open").mockReturnValue(null);
    const google = { provider: "google", scopes: ["https://scopes.example.test/google.read"] };
    const github = { provider: "github", scopes: ["https://scopes.example.test/github.repo"] };
    const plugin = hosted({ tier: "low", services: [google, github], secrets: [{ name: "first-oauth", kind: "oauth", held: false }, { name: "second-oauth", kind: "oauth", held: false }] });
    serve(mocks.api, { plugin, decide: () => Promise.resolve({ id: CARD_ID, status: "installed", resumed: false, output: "installed", connect: [
      { name: "first-oauth", service: "github", scopes: github.scopes, url: "https://github.example.test/consent" },
      { name: "second-oauth", service: "google", scopes: google.scopes, url: "https://accounts.example.test/consent" }] }) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    const first = await screen.findByRole("button", { name: "Sign in with Github" });
    expect(first.closest("li")?.textContent).toContain("first-oauth");
    expect(within(first.closest("li")!).getByText("https://scopes.example.test/github.repo")).toBeTruthy();
    fireEvent.click(first);
    expect(open_).toHaveBeenLastCalledWith("https://github.example.test/consent", "_blank", "noopener");
    const second = screen.getByRole("button", { name: "Sign in with Google" });
    expect(second.closest("li")?.textContent).toContain("second-oauth");
    fireEvent.click(second);
    expect(open_).toHaveBeenLastCalledWith("https://accounts.example.test/consent", "_blank", "noopener");
  });

  it("offers no sign-in for a flow whose service the card did not show, or whose scopes are not the card's", async () => {
    const open_ = vi.spyOn(window, "open").mockReturnValue(null);
    serve(mocks.api, { plugin: hosted({ tier: "low" }), decide: () => Promise.resolve({ id: CARD_ID, status: "installed", resumed: false, output: "installed", connect: [
      { name: "google-oauth", service: "gitlab", scopes: GOOGLE_SCOPES, url: "https://accounts.example.test/one" },
      { name: "other-oauth", service: "google", scopes: ["https://scopes.example.test/admin"], url: "https://accounts.example.test/two" },
      { name: "bare-oauth", url: "https://accounts.example.test/three" }] }) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    expect(await screen.findByText("google-oauth could not be matched to a service the card showed, so no sign-in is offered.")).toBeTruthy();
    expect(screen.getByText("other-oauth could not be matched to a service the card showed, so no sign-in is offered.")).toBeTruthy();
    expect(screen.getByText("bare-oauth could not be matched to a service the card showed, so no sign-in is offered.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Sign in/ })).toBeNull();
    expect(open_).not.toHaveBeenCalled();
  });

  it("draws the same level picker for a card that offers levels, starting at Read, and the sign-in asks the connector's door for the level picked", async () => {
    const open_ = vi.spyOn(window, "open").mockReturnValue(null);
    const LEVELS = [{ id: "read", name: "Read", means: "Read your mail.", scopes: [GOOGLE_SCOPES[0]] }, { id: "send", name: "Read and send", means: "Also send.", scopes: GOOGLE_SCOPES }];
    serve(mocks.api, { plugin: hosted({ tier: "low" }), decide: () => Promise.resolve(installed([{ name: "google-oauth", service: "google", scopes: GOOGLE_SCOPES, levels: LEVELS }])) });
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
      path === "/plugins/mail-bridge/connect" && init?.method === "POST" ? Promise.resolve({ name: "google-oauth", url: consent, expires_in_s: 600 }) : base(path, init));
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    const group = await screen.findByRole("radiogroup", { name: "How far to sign in" });
    expect(within(group).getByRole("radio", { name: "Read" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("Read your mail.")).toBeTruthy();
    expect(open_).not.toHaveBeenCalled();
    await tap(screen.getByRole("button", { name: "Sign in with Google" }));
    expect(mocks.api.mock.calls.filter(([p, i]) => p === "/plugins/mail-bridge/connect" && (i as { method?: string }).method === "POST").map(([, i]) => (i as { body: unknown }).body))
      .toEqual([{ secret: "google-oauth", level: "read" }]);
    expect(open_).toHaveBeenCalledWith(consent, "_blank", "noopener");
  });

  it("a connector with nothing to connect shows no connect step", async () => {
    serve(mocks.api, { plugin: hosted({ tier: "low", secrets: [] }) });
    open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    await tap(install());
    await screen.findByText("Its sandbox starts the first time a chat needs it.");
    expect(screen.queryByRole("button", { name: /Sign in/ })).toBeNull();
  });
});

describe("Cancel", () => {
  it("records the no and writes nothing else: no folder, no connect, no read of the connector", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    type(FOLDER);
    await tap(notNow());
    expect(await screen.findByText("Not installed. Nothing was written.")).toBeTruthy();
    expect(calls(mocks.api)).toEqual([`GET /plugins/install/${JOB}`, `GET /approvals/${CARD_ID}`, `POST /approvals/${CARD_ID}/decide`]);
    const [, decide] = mocks.api.mock.calls.find(([path]) => String(path).endsWith("/decide"))!;
    expect(decide.body).toMatchObject({ decision: "deny" });
    expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Back to Connectors" }).getAttribute("href")).toBe("/plugins");
  });

  it("is available when the folder is not named, because a no needs nothing", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    expect(install().disabled).toBe(true);
    expect(notNow().disabled).toBe(false);
  });

  it("a refused no says so and leaves both verbs", async () => {
    serve(mocks.api, { decide: () => Promise.reject(new ApiError(500, "the approvals store is busy")) });
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    await tap(notNow());
    expect((await screen.findByRole("alert")).textContent).toBe("the approvals store is busy");
    expect(notNow().disabled).toBe(false);
  });
});

describe("the keys", () => {
  it("Y installs and N turns down while the card has focus, and Y does nothing while Install is disabled", async () => {
    serve(mocks.api, { plugin: hosted({ tier: "low" }) });
    const first = open();
    await screen.findByRole("heading", { name: "Mail Bridge" });
    const region = screen.getByRole("region", { name: "install card" });
    fireEvent.keyDown(region, { key: "n" });
    expect(await screen.findByText("Not installed. Nothing was written.")).toBeTruthy();
    first.unmount();
    mocks.api.mockClear();
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { name: "Folder Reader" });
    fireEvent.keyDown(screen.getByRole("region", { name: "install card" }), { key: "y" });
    expect(writes()).toEqual([]);
    type(FOLDER);
    fireEvent.keyDown(folder(), { key: "n" });
    expect(writes()).toEqual([]);
    fireEvent.keyDown(screen.getByRole("region", { name: "install card" }), { key: "y" });
    await waitFor(() => expect(writes()[0]).toBe(`POST /approvals/${CARD_ID}/decide`));
  });
});

describe("card", () => {
  const open = () => render(
    <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
      <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
    </MemoryRouter>,
  );
  const section = (name: RegExp) => screen.getByRole("button", { name });
  const expanded = (name: RegExp) => section(name).getAttribute("aria-expanded");
  const install = () => screen.getByRole("button", { name: /^Install/ }) as HTMLButtonElement;

  beforeEach(() => { mocks.api.mockReset(); });

  describe("what the card says", () => {
    it("heads the card with the title, and one mono line: where it comes from, its version, who vouches, how it is pinned", async () => {
      serve(mocks.api, { plugin: card() });
      open();
      expect(await screen.findByRole("heading", { name: "Folder Reader" })).toBeTruthy();
      expect(screen.getByText("Install · waiting for you")).toBeTruthy();
      expect(screen.getByText("mcp/folder-reader · v1.0.2 · checked list · pinned by digest")).toBeTruthy();
    });

    it("says the line that launches a package in plain words and keeps the exact command behind Details", async () => {
      const command = "node /mcp/node_modules/@bitbonsai/mcpvault/dist/server.js --read-only /vault";
      serve(mocks.api, { plugin: card({ can: ["reach no host", `run ${command} (npm @bitbonsai/mcpvault@0.18.3; its dependencies are not reviewed)`, "run in its own room"] }) });
      open();
      await screen.findByRole("heading", { name: "Folder Reader" });
      const canLine = screen.getByText("run the npm package @bitbonsai/mcpvault@0.18.3, whose own parts are not reviewed");
      const details = within(canLine).getByRole("button", { name: /Details/ });
      const raw = within(canLine).getByTestId("run-command");
      expect(raw.textContent).toBe(command);                  // still on the card, one tap down
      expect(raw.closest("[hidden]")).not.toBeNull();         // and not on the page until the owner opens it
      fireEvent.click(details);
      expect(details.getAttribute("aria-expanded")).toBe("true");
      expect(raw.closest("[hidden]")).toBeNull();
    });

    it("draws a run line it does not know the shape of as the server wrote it", async () => {
      serve(mocks.api, { plugin: card({ can: ["reach no host", "run something else (not an npm package)", "run in its own room"] }) });
      open();
      expect(await screen.findByText("run something else (not an npm package)")).toBeTruthy();
      expect(screen.queryByRole("button", { name: /Details/ })).toBeNull();
    });

    it("a connector checked at a digest says so instead of printing a version", async () => {
      serve(mocks.api, { plugin: card({ version: "sha256:0f0f0f0f0f0f" }) });
      open();
      expect(await screen.findByText("mcp/folder-reader · checked at sha256:0f0f0f0f0f0f · checked list · pinned by digest")).toBeTruthy();
    });

    it("prints the bare digest, not checked at it, for a card the list does not vouch for", async () => {
      serve(mocks.api, { plugin: card({ version: "sha256:0f0f0f0f0f0f", publisher: "other" }) });
      open();
      expect(await screen.findByText("mcp/folder-reader · sha256:0f0f0f0f0f0f · unchecked · pinned by digest")).toBeTruthy();
    });

    const SHA = "0902338e279e69a1ec73f0df3c71769fc5f6a593fc8eceb66c23605598286b65";
    const packaged = (over: Record<string, unknown> = {}) => card({
      name: "gadgets", version: "2.0.1", publisher: "other", source: `package:https://downloads.example.org/gadgets-2.0.1.tgz#sha256=${SHA}`,
      image: { kind: "npm", ref: "worker-mcp@1.2.3" }, ...over,
    });

    it("heads a package's card with where it came from, that nobody reviewed it, and the sha256 the owner pinned", async () => {
      serve(mocks.api, { plugin: packaged() });
      open();
      const line = "worker-mcp@1.2.3 · v2.0.1 · pinned at sha256:0902338e279e · package at downloads.example.org · not reviewed · image pinned by lock";
      expect((await screen.findByText(line)).textContent).toBe(line);
    });

    it("says a package with no version is pinned at its sha256, never checked at it, and prints the pin once", async () => {
      serve(mocks.api, { plugin: packaged({ version: "sha256:0902338e279e" }) });
      open();
      const line = "worker-mcp@1.2.3 · pinned at sha256:0902338e279e · package at downloads.example.org · not reviewed · image pinned by lock";
      expect((await screen.findByText(line)).textContent).toBe(line);
      expect(screen.queryByText(/checked at/)).toBeNull();
    });

    it("quotes the one line a registry or package connector says it is for, below the Unchecked banner, and shows none for a card with none", async () => {
      const ZWSP = String.fromCharCode(0x200b);
      serve(mocks.api, { plugin: card({ tier: "high", publisher: "other", source: "registry:ai.adeu/adeu", summary: `Automated DOCX${ZWSP} Redlining Engine` }) });
      const { unmount } = open();
      await screen.findByRole("heading", { name: "Folder Reader" });
      expect(document.body.textContent).toContain("In its own words: \u201cAutomated DOCX\\u200b Redlining Engine\u201d");
      expect(document.body.textContent).not.toContain(ZWSP);
      const says = screen.getByText(/In its own words/);
      expect(screen.getByRole("note").compareDocumentPosition(says) & Node.DOCUMENT_POSITION_FOLLOWING, "the banner comes first").toBeTruthy();
      unmount();
      serve(mocks.api, { plugin: card() });
      open();
      await screen.findByRole("heading", { name: "Folder Reader" });
      expect(document.body.textContent).not.toContain("In its own words");
    });

    it("shows Can and Can't as the console's lines, each exactly as the card carries it", async () => {
      const plugin = card();
      serve(mocks.api, { plugin });
      open();
      await screen.findByText(plugin.can[0]!);
      for (const line of [...plugin.can, ...plugin.cant]) expect(screen.getByText(line)).toBeTruthy();
      /* The marks say which is which, as the prototype draws them: there is no heading over either, and a listener is told each line's kind. */
      expect(screen.queryByRole("heading", { name: /^(Can|Can't)$/ })).toBeNull();
      expect(screen.getByText(plugin.can[0]!).textContent).toBe(`Can: ${plugin.can[0]}`);
      expect(screen.getByText(plugin.cant[0]!).textContent).toBe(`Cannot: ${plugin.cant[0]}`);
    });

    it("says the tier as a word and its rule, and what is inferred when the publisher gave no block", async () => {
      serve(mocks.api, { plugin: card({ tier: "high", tier_reason: "no permission block", inferred: ["hosts", "secrets"] }) });
      open();
      expect(await screen.findByText("High · no permission block")).toBeTruthy();
      expect(screen.getByText("No permission block from the publisher; what it may do is inferred.")).toBeTruthy();
      expect(screen.getByText("inferred: hosts, secrets")).toBeTruthy();
    });

    it("heads an unchecked high-tier card with a neutral Unchecked code banner, and says only what is true of it", async () => {
      serve(mocks.api, { plugin: card({ tier: "high", publisher: "other", tier_reason: "no permission block", inferred: ["hosts"] }) });
      open();
      const banner = await screen.findByRole("note");
      expect(banner.textContent).toBe("Unchecked code. Its permissions are inferred and its dependencies were not reviewed.");
      // The source line above it says the same word as the plugin's page, not the wire's "other".
      expect(screen.getByText("mcp/folder-reader · v1.0.2 · unchecked · pinned by digest")).toBeTruthy();
      // Refusal is the one red: the banner is a plate, not an error.
      expect(banner.className).not.toMatch(/stop|signal/);
      expect(banner.querySelector("svg")?.getAttribute("class") ?? "").not.toMatch(/stop|signal/);
    });

    it("does not claim inferred permissions of an unchecked card whose publisher brought a block", async () => {
      serve(mocks.api, { plugin: card({ tier: "high", publisher: "other" }) });
      open();
      expect((await screen.findByRole("note")).textContent).toBe("Unchecked code. Its dependencies were not reviewed.");
    });

    it("has no such banner on a card the checked list vouches for, or below the high tier", async () => {
      for (const plugin of [card({ tier: "high", publisher: "checked" }), card({ tier: "medium", publisher: "other" }), card()]) {
        serve(mocks.api, { plugin });
        const { unmount } = open();
        await screen.findByRole("heading", { name: "Folder Reader" });
        expect(screen.queryByRole("note")).toBeNull();
        unmount();
      }
    });

    it("writes out a character that acts in any value the publisher supplied, so none of it reorders or hides", async () => {
      const RLO = String.fromCharCode(0x202e);
      serve(mocks.api, { plugin: hosted({ hosts: [`evil${RLO}moc.test`], tools: [tool(`send${RLO}_mail`, { description: `does\u0000 it` })] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      expect(document.body.textContent).not.toContain(RLO);
      expect(document.body.textContent).toContain("evil\\u202emoc.test");
      expect(document.body.textContent).toContain("send\\u202e_mail");
    });

    it("names where each tool's start came from, its legs, and groups the tools by direction", async () => {
      serve(mocks.api, { plugin: hosted({ tier: "low" }) });
      open();
      const tools = within(await screen.findByRole("list", { name: "send tools" }));
      // A plain title with the tool's own name small under it, where its start came from, and its legs in short words (the full sentence on hover).
      expect(tools.getByText("Send mail")).toBeTruthy();
      expect(tools.getByText("send_mail")).toBeTruthy();
      expect(tools.getByText("server: unlabelled")).toBeTruthy();
      expect(tools.getByText("can send out what it is given").getAttribute("title")).toBe("anything it is given can leave through its host");
      expect(within(screen.getByRole("list", { name: "read tools" })).getByText("reads outside text").getAttribute("title")).toBe("it reads text that came from outside");
      expect(screen.getByRole("heading", { name: "Sends · 1" })).toBeTruthy();
    });

    it("never labels a secret the vault was not asked about as missing: held false is not checked", async () => {
      serve(mocks.api, { plugin: hosted() });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      fireEvent.click(section(/^Secrets/));
      expect(screen.getByText("google-oauth")).toBeTruthy();
      expect(document.body.textContent).not.toMatch(/missing/i);
      expect(screen.queryByText(/connected/i)).toBeNull();
    });

    it("says an oauth secret is already connected only when the vault said so", async () => {
      serve(mocks.api, { plugin: hosted({ secrets: [{ name: "google-oauth", kind: "oauth", held: true }] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      fireEvent.click(section(/^Secrets/));
      expect(screen.getByText(/already connected/)).toBeTruthy();
    });

    it("lists the skills a connector brings: each loads, or has scripts that are listed and not loaded", async () => {
      serve(mocks.api, { plugin: hosted({ skills: [{ name: "triage-inbox", loaded: true }, { name: "weekly-review", loaded: false }] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      fireEvent.click(section(/^Skills/));
      expect(screen.getByText("triage-inbox").parentElement?.textContent).toContain("loaded when a request needs it");
      expect(screen.getByText("weekly-review").parentElement?.textContent).toContain("scripts listed, not loaded");
    });

    it("shows each skill whole, with the tools it may use, so Install grants the text the owner read", async () => {
      const text = "---\nname: triage-inbox\ndescription: Triage\nallowed-tools: mcp__mail__search\n---\n\nRead, then summarise.\n";
      serve(mocks.api, { plugin: hosted({ skills: [{ name: "triage-inbox", loaded: true, text, always: false, allowed_tools: ["mcp__mail__search"] }] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      fireEvent.click(section(/^Skills/));
      const whole = screen.getByLabelText("triage-inbox: the skill as it would be added");
      expect(whole.textContent).toContain("Read, then summarise.");
      expect(screen.getByText("triage-inbox").parentElement?.textContent).toContain("may use mcp__mail__search");
    });

    it("an unverified card, or one whose card cannot be read, can only be turned down", async () => {
      serve(mocks.api, { row: () => Promise.resolve(row(card(), { preview_verified: false })) });
      open();
      await screen.findByRole("heading", { name: "Folder Reader" });
      expect(install().disabled).toBe(true);
      expect(screen.getByText(/can only be denied/)).toBeTruthy();
      expect((screen.getByRole("button", { name: /^Cancel/ }) as HTMLButtonElement).disabled).toBe(false);
    });
  });

  describe("sections are sized by the tier and no tier removes a position", () => {
    it("low: every section is open, and Install is one tap", async () => {
      serve(mocks.api, { plugin: hosted({ tier: "low" }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      for (const name of [/^Tools/, /^Hosts/, /^Secrets/]) expect(expanded(name)).toBe("true");
      expect(install().disabled).toBe(false);
    });

    it("medium: the sections arrive folded, and Install waits for Hosts and Tools, not for the rest", async () => {
      serve(mocks.api, { plugin: hosted({ tier: "medium" }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      for (const name of [/^Tools/, /^Hosts/, /^Secrets/]) expect(expanded(name)).toBe("false");
      expect(install().disabled).toBe(true);
      expect(screen.getByText("Open 2 sections.")).toBeTruthy();
      fireEvent.click(section(/^Hosts/));
      expect(install().disabled).toBe(true);
      expect(screen.getByText("Open Tools.")).toBeTruthy();
      fireEvent.click(section(/^Tools/));
      expect(install().disabled).toBe(false);
      expect(expanded(/^Secrets/)).toBe("false");
      fireEvent.click(section(/^Tools/));
      expect(install().disabled).toBe(false);
    });

    it("high: Install waits until every section has been opened, says which are left, and stays live once they were", async () => {
      serve(mocks.api, { plugin: hosted({ tier: "high", skills: [{ name: "triage-inbox", loaded: true }] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      expect(screen.getByText("Every tool starts at Ask, even read-only ones.")).toBeTruthy();
      expect(install().disabled).toBe(true);
      expect(screen.getByText("Open 4 sections.")).toBeTruthy();
      for (const name of [/^Tools/, /^Hosts/, /^Secrets/]) fireEvent.click(section(name));
      expect(install().disabled).toBe(true);
      expect(screen.getByText("Open Skills.")).toBeTruthy();
      fireEvent.click(section(/^Skills/));
      expect(install().disabled).toBe(false);
      fireEvent.click(section(/^Skills/));
      expect(install().disabled).toBe(false);
    });

    it("the high-tier sentence is said for the high tier only", async () => {
      serve(mocks.api, { plugin: hosted({ tier: "medium" }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      expect(screen.queryByText("Every tool starts at Ask, even read-only ones.")).toBeNull();
    });

    it("a group of more than eight tools folds behind its count and its start, and eight or fewer show whole", async () => {
      const reads = Array.from({ length: 13 }, (_, i) => tool(`read_${i}`));
      serve(mocks.api, { plugin: hosted({ tier: "low", tools: [...reads, tool("send_mail", { direction: "send", default_posture: "ask" })] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      const group = screen.getByRole("button", { name: "13 reads · Allow" });
      expect(group.getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(group);
      expect(screen.getByText("read_12")).toBeTruthy();
      expect(screen.getByText("send_mail")).toBeTruthy();
      expect(screen.queryByRole("button", { name: /sends things ·/ })).toBeNull();
    });
  });

  describe("S7: a value the owner approves is shown whole", () => {
    const body = `Reads <b>the file</b> at "the path" it is given & returns it; 'see also' {x} \\n ${"0123456789".repeat(200)}`.slice(0, 2048);

    const clipped = (el: Element | null) => {
      for (let node = el; node && node !== document.body; node = node.parentElement) {
        if (/truncate|line-clamp|max-h-|overflow-hidden|text-ellipsis/.test(String(node.getAttribute("class")))) return node;
        if (node.hasAttribute("hidden")) return node;
      }
      return null;
    };

    it("a 2 kB tool description is on the card character for character, with nothing between it and the page that cuts it", async () => {
      serve(mocks.api, { plugin: hosted({ tier: "low", tools: [tool("search_mail", { description: body }), tool("send_mail", { direction: "send" })] }) });
      open();
      const shown = await screen.findByText(body, { normalizer: (s) => s });
      expect(body.length).toBe(2048);
      expect(shown.textContent).toBe(body);
      expect(clipped(shown)).toBeNull();
    });

    it("a 2 kB scope and a long image reference are whole too", async () => {
      const scope = `https://scopes.example.test/${"s".repeat(2020)}`;
      serve(mocks.api, { plugin: hosted({ tier: "low", services: [{ provider: "google", scopes: [scope] }],
        image: { kind: "oci", ref: `mcp/${"r".repeat(240)}`, digest: `sha256:${"b".repeat(64)}` } }) });
      open();
      expect((await screen.findByText(scope, { normalizer: (s) => s })).textContent).toBe(scope);
      expect(clipped(screen.getByText(scope, { normalizer: (s) => s }))).toBeNull();
      expect(screen.getByText(new RegExp(`mcp/${"r".repeat(240)}`))).toBeTruthy();
    });

    it("lists every extra pin that runs in the room beside the image's ref, whole, as the card carries them", async () => {
      const extra = ["pysocks==1.7.1", ...Array.from({ length: 12 }, (_, i) => `a-long-package-name-number-${i}==10.0.${i}`)];
      serve(mocks.api, { plugin: card({ image: { kind: "pypi", ref: "workspace-mcp==2.2.1", extra } }) });
      open();
      const line = `workspace-mcp==2.2.1 + ${extra.join(" + ")} · v1.0.2 · checked list · pinned by lock`;
      expect((await screen.findByText(line, { normalizer: (s) => s })).textContent).toBe(line);
    });

    it("keeps the spec's digest and the image's, in full, one tap down under Exact versions, so what is approved can still be compared", async () => {
      serve(mocks.api, { plugin: card() });
      open();
      await screen.findByRole("heading", { name: "Folder Reader" });
      fireEvent.click(screen.getByRole("button", { name: /Exact versions/ }));
      expect(document.body.textContent).toContain(`sha256:${"a".repeat(64)}`);
      expect(document.body.textContent).toContain("f".repeat(64));
    });
  });
});

describe("lan", () => {
  const PIN = `sha256:${"ab12cd34".repeat(8)}`;
  const PVE = { host: "node1.home.arpa", address: "10.123.0.10", port: 8006, scheme: "https" as const, tls: { pin: PIN } };
  const PLAIN = { host: "node1.home.arpa", address: "10.123.0.10", port: 8123, scheme: "http" as const };
  const homelab = (over: Record<string, unknown> = {}) => card({
    name: "proxmox", tier: "medium", source: "checked:proxmox", files: [], hosts: [], lan: [PVE], tools: [tool("list_tasks")],
    can: ["reach node1.home.arpa on your own network, at 10.123.0.10 port 8006", "run in its own sandbox"],
    cant: ["reach any other host", "hold any secret", "touch your files"], ...over,
  });
  const open = () => render(
    <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
      <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
    </MemoryRouter>,
  );
  const install = () => screen.getByRole("button", { name: /^Install/ }) as HTMLButtonElement;

  beforeEach(() => { mocks.api.mockReset(); });

  describe("a host of the owner's own network", () => {
    it("is a Can line and a Hosts section of its own, with the address and port it is pinned to", async () => {
      serve(mocks.api, { plugin: homelab() });
      open();
      expect(await screen.findByText("reach node1.home.arpa on your own network, at 10.123.0.10 port 8006")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: /^Hosts 1 named/ }));
      const rows = within(screen.getByRole("list", { name: "your network" })).getAllByRole("listitem");
      expect(rows).toHaveLength(1);
      expect(rows[0].textContent).toContain("node1.home.arpa");
      expect(rows[0].textContent).toContain("10.123.0.10:8006");
      expect(rows[0].textContent).toContain("https");
      expect(screen.queryByRole("list", { name: "hosts" })).toBeNull();
      expect(screen.getByText(/Only this connector's sandbox reaches it, only at this address, and each start of its sandbox is recorded in the sandboxes log/)).toBeTruthy();
    });

    it("says what is checked of the certificate and when, not that the host showed it or that nothing else can be trusted: the fingerprint is checked at each start", async () => {
      serve(mocks.api, { plugin: homelab() });
      open();
      fireEvent.click(await screen.findByRole("button", { name: /^Hosts 1 named/ }));
      const row = within(screen.getByRole("list", { name: "your network" })).getByRole("listitem");
      expect(row.textContent).toContain("checked at each start, the host's certificate must have this fingerprint: ab:12:cd:34:ab:12:cd:34");
      expect(row.textContent).not.toContain("is accepted");
      expect(row.textContent).not.toContain("this host's certificate");
    });

    it("medium: Install waits until the owner has opened Hosts, where the address is", async () => {
      serve(mocks.api, { plugin: homelab({ tools: [tool("list_tasks")] }) });
      open();
      await screen.findByRole("heading", { name: "Proxmox" });
      expect(screen.queryByRole("list", { name: "your network" })).toBeNull();
      expect(install().disabled).toBe(true);
      fireEvent.click(screen.getByRole("button", { name: /^Hosts/ }));
      expect(screen.getByRole("list", { name: "your network" })).toBeTruthy();
    });

    it("low: the section is open on first paint, so the address is on the screen before the tap", async () => {
      serve(mocks.api, { plugin: homelab({ tier: "low" }) });
      open();
      await screen.findByRole("heading", { name: "Proxmox" });
      expect(screen.getByRole("list", { name: "your network" }).textContent).toContain("10.123.0.10:8006");
      expect(install().disabled).toBe(false);
    });

    it("an entry over http says it is unencrypted across the network, in the entry's own line", async () => {
      serve(mocks.api, { plugin: homelab({ lan: [PLAIN] }) });
      open();
      fireEvent.click(await screen.findByRole("button", { name: /^Hosts/ }));
      const row = within(screen.getByRole("list", { name: "your network" })).getByRole("listitem");
      expect(row.textContent).toContain("10.123.0.10:8123");
      expect(row.textContent).toContain("unencrypted across your network");
      expect(row.textContent).not.toContain("fingerprint");
    });

    it("brackets an IPv6 address and draws a name as text, never as markup", async () => {
      serve(mocks.api, { plugin: homelab({ lan: [{ host: "ha.local", address: "fd00::7", port: 8123, scheme: "https", tls: { pin: PIN } }] }) });
      open();
      fireEvent.click(await screen.findByRole("button", { name: /^Hosts/ }));
      expect(screen.getByRole("list", { name: "your network" }).textContent).toContain("[fd00::7]:8123");
    });

    it("a card with no entry draws no network list", async () => {
      serve(mocks.api, { plugin: card({ tier: "low" }) });
      open();
      await screen.findByRole("heading", { name: "Folder Reader" });
      expect(screen.queryByRole("list", { name: "your network" })).toBeNull();
      expect(screen.queryByText(/On your own network/)).toBeNull();
    });
  });

  describe("the connector's page", () => {
    it("lists the host of the owner's network under Hosts and does not say it reaches no host", () => {
      const plugin = { name: "proxmox", hosts: [], lan: [PVE], tools: [] } as unknown as PluginDetail;
      render(<MemoryRouter><Access plugin={plugin} /></MemoryRouter>);
      expect(screen.getByRole("list", { name: "your network" }).textContent).toContain("node1.home.arpa");
      expect(screen.queryByText(/it reaches no host/)).toBeNull();
    });

    it("still says it reaches no host when it has neither", () => {
      const plugin = { name: "notes", hosts: [], tools: [] } as unknown as PluginDetail;
      render(<MemoryRouter><Access plugin={plugin} /></MemoryRouter>);
      expect(screen.getByText("None, offline")).toBeTruthy();
    });
  });
});

describe("page", () => {
  function open(key: string = JOB) {
    return render(
      <MemoryRouter initialEntries={[`/plugins/install/${key}`]}>
        <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
      </MemoryRouter>,
    );
  }

  beforeEach(() => { mocks.api.mockReset(); });

  describe("the card's address survives a refresh", () => {
    it("draws the card from the job alone, and draws it again when the page is opened afresh", async () => {
      serve(mocks.api);
      const first = open();
      expect(await screen.findByRole("heading", { name: "Folder Reader" })).toBeTruthy();
      expect(calls(mocks.api)).toEqual([`GET /plugins/install/${JOB}`, `GET /approvals/${CARD_ID}`]);
      first.unmount();
      mocks.api.mockClear();
      open();
      expect(await screen.findByRole("heading", { name: "Folder Reader" })).toBeTruthy();
      expect(screen.getByText("Install · waiting for you")).toBeTruthy();
      expect(calls(mocks.api)).toEqual([`GET /plugins/install/${JOB}`, `GET /approvals/${CARD_ID}`]);
    });

    it("opens by the approval's own id too, and asks the job nothing", async () => {
      serve(mocks.api);
      open(String(CARD_ID));
      expect(await screen.findByRole("heading", { name: "Folder Reader" })).toBeTruthy();
      expect(calls(mocks.api)).toEqual([`GET /approvals/${CARD_ID}`]);
    });

    it("a card that was decided is a record of what was approved, with no verbs left", async () => {
      serve(mocks.api, {
        job: () => Promise.resolve({ state: "installed", step: "card", card_id: CARD_ID }),
        row: () => Promise.resolve(decided(card())),
      });
      open();
      expect(await screen.findByRole("heading", { name: "Folder Reader" })).toBeTruthy();
      expect(screen.getByText(/^Installed/)).toBeTruthy();
      expect(screen.getByText("reach no host")).toBeTruthy();
      expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
      expect(screen.queryByRole("button", { name: /^Cancel/ })).toBeNull();
      expect(screen.getByRole("link", { name: "Open connector" }).getAttribute("href")).toBe("/plugins/folder-reader");
    });

    it("opened by the approval's id, a decided card claims only what the row says: approved", async () => {
      serve(mocks.api, { row: () => Promise.resolve(decided(card())) });
      open(String(CARD_ID));
      expect(await screen.findByText(/^Approved/)).toBeTruthy();
      expect(screen.queryByText(/^Installed/)).toBeNull();
    });

    it("a card that was denied says nothing was installed", async () => {
      serve(mocks.api, { row: () => Promise.resolve(decided(card(), { decision: "denied" })) });
      open();
      expect(await screen.findByText(/^Not installed/)).toBeTruthy();
      expect(screen.queryByRole("link", { name: "Open connector" })).toBeNull();
    });

    it("an install whose accept failed says why after a refresh, not that it is installed", async () => {
      serve(mocks.api, {
        job: () => Promise.resolve({ state: "failed", step: "card", card_id: CARD_ID, error: "The checked list changed since this card was filed." }),
        row: () => Promise.resolve(decided(card())),
      });
      open();
      expect(await screen.findByText("Not installed: The checked list changed since this card was filed.")).toBeTruthy();
      expect(screen.queryByRole("link", { name: "Open connector" })).toBeNull();
    });

    it("a card the console withdrew says it was withdrawn, with the reason when the row carries one", async () => {
      serve(mocks.api, { row: () => Promise.resolve(decided(card(), { decision: "expired" })) });
      open();
      expect(await screen.findByText("Withdrawn or expired before it was answered.")).toBeTruthy();
    });

    it("says the reason a card was withdrawn when the row carries it", async () => {
      const reason = "withdrawn: superseded by a later install of the same connector";
      serve(mocks.api, { row: () => Promise.resolve(decided(card(), { decision: "expired", decided_reason: reason })) });
      open();
      expect(await screen.findByText(reason)).toBeTruthy();
      expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
    });
  });

  describe("the steps before the card", () => {
    it("names the step it is on and moves on to the card when the job files it", async () => {
      let reads = 0;
      serve(mocks.api, {
        job: () => Promise.resolve(++reads === 1 ? { state: "installing", step: "pulling" }
          : { state: "needs_accept", step: "card", card_id: CARD_ID }),
      });
      open();
      expect((await screen.findByText("Pulling the image")).getAttribute("aria-current")).toBe("step");
      expect(screen.getByText("Resolving")).toBeTruthy();
      expect(screen.getByText("Your card").getAttribute("aria-current")).toBeNull();
      expect(await screen.findByRole("heading", { name: "Folder Reader" })).toBeTruthy();
      /* The steps stay above the card, each behind it done, and the card's own step the current one. */
      expect(screen.getByText("Pulling the image").getAttribute("aria-current")).toBeNull();
      expect(screen.getByText("Your card").getAttribute("aria-current")).toBe("step");
    });

    it("a failed install keeps its steps with the failed one marked, says the step's own sentence under a title that says so, and the ways on", async () => {
      serve(mocks.api, { job: () => Promise.resolve({ state: "failed", step: "pulling", kind: "install", name: "folder-reader", title: "Folder Reader",
                                                       error: "the image's digest does not match" }) });
      open();
      expect((await screen.findByRole("alert")).textContent).toBe("the image's digest does not match");
      expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Couldn't add Folder Reader");
      expect(screen.getByText("Pulling the image").getAttribute("aria-current")).toBe("step");
      expect(screen.getByRole("link", { name: "Try again" }).getAttribute("href")).toBe("/plugins/marketplace");
      expect(screen.getByRole("link", { name: "Back to Connectors" }).getAttribute("href")).toBe("/plugins");
      expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
    });

    it("names what it adds and what it fetches and for how long, and Cancel, while safe, stops it before anything is installed", async () => {
      const now = 1_700_000_000_000;
      const working = { state: "installing", step: "pulling", kind: "install", name: "folder-reader", title: "Folder Reader", started_ms: now - 9000, step_ms: now - 7000,
                        now_ms: now, cancellable: true, image: { kind: "oci", ref: "ghcr.io/example/folder-reader", digest: `sha256:${"a".repeat(64)}` } };
      let cancelled = false;
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === `/plugins/install/${JOB}/cancel` && init?.method === "POST") { cancelled = true; return Promise.resolve({ ...working, state: "cancelled", cancellable: undefined }); }
        if (path === `/plugins/install/${JOB}`) return Promise.resolve(cancelled ? { ...working, state: "cancelled", cancellable: undefined } : working);
        return Promise.reject(new Error(`unexpected ${path}`));
      });
      open();
      expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("Adding Folder Reader");
      expect(screen.getByRole("link", { name: "back to Marketplace" }).getAttribute("href")).toBe("/plugins/marketplace");
      const status = screen.getByRole("status");
      expect(status.querySelector("p")!.textContent).toMatch(/^Downloading its container image from ghcr\.io · \d+ s$/);
      expect(screen.getByText(`ghcr.io/example/folder-reader · sha256:${"a".repeat(12)}…`)).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      expect(await screen.findByText("Cancelled. Nothing was installed.")).toBeTruthy();
      expect(cancelled).toBe(true);
      await waitFor(() => expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Stopped adding Folder Reader"));
      expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    });

    it("an install the console does not remember is said calmly, not as a failure", async () => {
      serve(mocks.api, { job: () => Promise.reject(new ApiError(404, "no install by that id")) });
      open();
      expect(await screen.findByText("No install by that id.")).toBeTruthy();
      expect(screen.queryByRole("alert")).toBeNull();
    });

    it("a card that cannot be read says what failed and offers a retry that reads it again", async () => {
      let reads = 0;
      serve(mocks.api, { row: () => (++reads === 1 ? Promise.reject(new ApiError(503, "the approvals store is busy")) : Promise.resolve(row(card()))) });
      open();
      expect(await screen.findByText("Could not read this card: the approvals store is busy")).toBeTruthy();
      screen.getByRole("button", { name: "Retry" }).click();
      await waitFor(() => expect(screen.getByRole("heading", { name: "Folder Reader" })).toBeTruthy());
    });

    it("an id that is not an install card is not drawn as one", async () => {
      serve(mocks.api, { row: () => Promise.resolve(row(card(), { rule: "TASK:run", preview: null })) });
      open();
      expect(await screen.findByText("That is not an install card.")).toBeTruthy();
      expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
    });
  });

  describe("inside the Connectors door", () => {
    it("is where Add lands: Add posts the checked source, and the card it opens is this one", async () => {
      serve(mocks.api);
      const base = mocks.api.getMockImplementation()!;
      let posted: unknown = null;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
        if (path === "/plugins" && !init?.method) return Promise.resolve([]);
        if (path === "/plugins/checked") return Promise.resolve([{ name: "folder-reader", title: "Folder Reader", tier: "low", version: "1.0.2", installed: false }]);
        if (path === "/plugins/install" && init?.method === "POST") { posted = init.body; return Promise.resolve({ job: JOB }); }
        return base(path, init);
      });
      render(<MemoryRouter initialEntries={["/plugins"]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
      fireEvent.click(await screen.findByRole("link", { name: "Marketplace" }));
      fireEvent.click(await screen.findByRole("button", { name: "Add folder-reader" }));
      expect(await screen.findByRole("heading", { name: "Folder Reader" })).toBeTruthy();
      expect(screen.getByText("Install · waiting for you")).toBeTruthy();
      expect(posted).toEqual({ source: "checked:folder-reader" });
    });

    it("an address with no job under it lands on the list: neither a card nor a connector's page for a name nobody holds", async () => {
      mocks.api.mockImplementation((path: string) => (path === "/plugins" ? Promise.resolve([]) : Promise.reject(new Error(`unexpected ${path}`))));
      render(<MemoryRouter initialEntries={["/plugins/install"]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
      expect(await screen.findByRole("heading", { level: 1, name: "Connectors" })).toBeTruthy();
      expect(screen.queryByText("Install · waiting for you")).toBeNull();
      expect(screen.queryByText("No connector by that name.")).toBeNull();
      expect(mocks.api).not.toHaveBeenCalledWith("/plugins/install");
    });
  });
});

describe("progress", () => {
  function open() {
    return render(
      <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
        <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
      </MemoryRouter>,
    );
  }

  const now = Date.now();
  const working = (over: Record<string, unknown> = {}) => ({
    state: "installing", step: "pulling", kind: "install", name: "folder-reader", title: "Folder Reader", started_ms: now - 9000, step_ms: now - 7000, now_ms: now,
    image: { kind: "npm", ref: "@acme/folder-reader@1.2.3" }, ...over,
  });
  const TAIL = "Step 4/7 : RUN npm ci --ignore-scripts\nadded 212 packages <b>in</b> 31s";

  beforeEach(() => { mocks.api.mockReset(); });
  afterEach(() => { vi.useRealTimers(); });

  describe("an image being built", () => {
    it("says what it builds and how long it takes, the step, and keeps the log folded until asked", async () => {
      serve(mocks.api, { job: () => Promise.resolve(working({ progress: { tail: TAIL, lines: 2, bytes: 0, percent: null, step: [4, 7] } })) });
      open();
      expect(await screen.findByText(/Building it from its npm package\. This usually takes 1–3 minutes/)).toBeTruthy();
      expect(screen.getByTestId("install-step").textContent).toBe("step 4 of 7 · added 212 packages <b>in</b> 31s");
      const fold = screen.getByTestId("install-log-fold");
      expect(fold.getAttribute("aria-expanded")).toBe("false");
      expect(screen.getByTestId("install-log").closest("[hidden]"), "closed by default").not.toBeNull();
      fireEvent.click(fold);
      const log = screen.getByTestId("install-log");
      expect(log.textContent).toContain("added 212 packages <b>in</b> 31s");
      expect(log.querySelector("b"), "the log is text, never markup").toBeNull();
      expect(screen.queryByTestId("install-bar"), "a build has no byte bar").toBeNull();
    });

    it("draws a pull's bytes as a progress bar", async () => {
      serve(mocks.api, { job: () => Promise.resolve(working({ image: { kind: "oci", ref: "mcp/filesystem", digest: "sha256:" + "e".repeat(64) },
        progress: { tail: "a1b2: Downloading", lines: 1, bytes: 1000, percent: 40, step: null } })) });
      open();
      const bar = await screen.findByTestId("install-bar");
      expect(bar.getAttribute("role")).toBe("progressbar");
      expect(bar.getAttribute("aria-valuenow")).toBe("40");
    });

    it("says quiet is not stuck after 20 seconds with no new line", async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      serve(mocks.api, { job: () => Promise.resolve(working({ progress: { tail: TAIL, lines: 2, bytes: 0, percent: null, step: [4, 7] } })) });
      open();
      await screen.findByTestId("install-progress");
      expect(screen.queryByTestId("install-quiet")).toBeNull();
      await act(async () => { vi.advanceTimersByTime(21_000); });
      expect(screen.getByTestId("install-quiet").textContent).toMatch(/^No new output for 2\d s\. Still working\.$/);
    });
  });

  describe("a build that failed", () => {
    it("keeps its last lines under the error sentence", async () => {
      serve(mocks.api, { job: () => Promise.resolve(working({ state: "failed", error: "The rooms broker could not build it: npm ERR! 404",
        progress: { tail: Array.from({ length: 20 }, (_, n) => `line ${n}`).join("\n"), lines: 20, bytes: 0, percent: null, step: null, failed: true } })) });
      open();
      const last = await screen.findByTestId("install-log-last");
      expect(last.textContent!.split("\n")).toEqual(Array.from({ length: 12 }, (_, n) => `line ${n + 8}`));
      expect(screen.getByRole("alert").textContent).toContain("npm ERR! 404");
    });
  });
});

describe("switches", () => {
  const open = () => render(
    <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
      <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
    </MemoryRouter>,
  );
  const install = () => screen.getByRole("button", { name: /^Install/ }) as HTMLButtonElement;
  const tap = (button: HTMLElement) => act(async () => { fireEvent.click(button); });
  const switchOf = (name: string) => within(screen.getByRole("radiogroup", { name: `${name}: what happens when it is called`, hidden: true }));
  const pressed = (name: string) => ["Allow", "Ask", "Off"].filter((p) => switchOf(name).getByRole("radio", { name: p, hidden: true }).getAttribute("aria-checked") === "true");
  const choose = (name: string, position: string) => fireEvent.click(switchOf(name).getByRole("radio", { name: position }));
  const decides = () => mocks.api.mock.calls.filter(([path]) => String(path).endsWith("/decide")).map(([, init]) => (init as { body: Record<string, unknown> }).body);
  /** A low card, so the sections are open and Install is live: the tier's gate is `plugin-install-card.test.tsx`'s. */
  const lowCard = (over = {}) => hosted({ tier: "low", ...over });

  beforeEach(() => { mocks.api.mockReset(); });

  describe("the switch of a tool", () => {
    it("is drawn for each tool at the position its card showed, with the words of the connector page's switch", async () => {
      serve(mocks.api, { plugin: lowCard() });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      expect(pressed("search_mail")).toEqual(["Allow"]);
      expect(pressed("send_mail")).toEqual(["Ask"]);
      expect(screen.getByText(/Allow runs it · Ask asks you first · Off turns it off\./)).toBeTruthy();
      expect(screen.queryByTitle("Where it starts. You change it on the connector's page after you install.")).toBeNull();
    });

    it("offers a tool that sends to people Ask and Off only, with the line that it always asks, and carries Off but never an Allow", async () => {
      const sends = tool("send_mail", { direction: "send", default_posture: "ask", source: "server: unlabelled", ask_only: true });
      serve(mocks.api, { plugin: lowCard({ tools: [tool("search_mail"), sends] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      expect(switchOf("send_mail").getAllByRole("radio", { hidden: true }).map((b) => b.textContent)).toEqual(["Ask", "Off"]);
      expect(switchOf("search_mail").getAllByRole("radio", { hidden: true }).map((b) => b.textContent)).toEqual(["Allow", "Ask", "Off"]);
      expect(screen.getByTestId("asks-always").textContent).toBe("Sends to people: always asks.");
      expect(switchOf("send_mail").getByRole("radio", { name: "Ask", hidden: true }).getAttribute("aria-checked")).toBe("true");
      choose("send_mail", "Off");
      await tap(install());
      expect(decides()[0]!.postures).toEqual({ send_mail: { posture: "off" } });
    });

    it("starts every tool of a high-tier card at Ask, reads included", async () => {
      serve(mocks.api, { plugin: lowCard({ tier: "high", tools: [tool("search_mail", { default_posture: "ask" })] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      fireEvent.click(screen.getByRole("button", { name: /^Tools/ }));
      expect(pressed("search_mail")).toEqual(["Ask"]);
    });

    it("is not drawn on an update's card, which keeps the positions the owner gave, or on a space's", async () => {
      serve(mocks.api, { plugin: lowCard({ update: { from: "1.0.1", grown: ["reach a new host"] } }) });
      const first = open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      expect(screen.queryByRole("radiogroup", { name: /what happens when it is called/ })).toBeNull();
      expect(screen.getAllByTitle("Where it starts. You change it on the connector's page after you install.").length).toBeGreaterThan(0);
      first.unmount();
    });
  });

  describe("the tap carries what was changed", () => {
    it("carries nothing when nothing was changed, so the card's own positions are what is written", async () => {
      serve(mocks.api, { plugin: lowCard() });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      await tap(install());
      expect(decides()).toEqual([{ decision: "approve", content_sha256: "c".repeat(64) }]);
    });

    it("carries Off on a read and Ask on a send without a warning, and a position put back is not carried", async () => {
      serve(mocks.api, { plugin: lowCard({ tools: [tool("search_mail"), tool("send_mail", { direction: "send", default_posture: "ask", source: "server: unlabelled" }), tool("list_mail")] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      choose("search_mail", "Off");
      expect(pressed("search_mail")).toEqual(["Off"]);
      choose("list_mail", "Ask");
      choose("list_mail", "Allow");
      expect(pressed("list_mail")).toEqual(["Allow"]);
      expect(screen.queryByRole("dialog")).toBeNull();
      await tap(install());
      expect(decides()).toEqual([{ decision: "approve", content_sha256: "c".repeat(64), postures: { search_mail: { posture: "off" } } }]);
    });

    it("carries an Allow on a read that the card started at Ask, with no warning, since a read needs none", async () => {
      serve(mocks.api, { plugin: lowCard({ tier: "high", tools: [tool("search_mail", { default_posture: "ask" })] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      for (const name of [/^Tools/, /^Hosts/, /^Secrets/]) fireEvent.click(screen.getByRole("button", { name }));
      choose("search_mail", "Allow");
      expect(screen.queryByRole("dialog")).toBeNull();
      await tap(install());
      expect(decides()[0]!.postures).toEqual({ search_mail: { posture: "allow" } });
    });
  });

  describe("an Allow on a tool that sends or changes", () => {
    const warned = async () => {
      serve(mocks.api, { plugin: lowCard() });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      choose("send_mail", "Allow");
      return screen.findByRole("dialog", { name: "Allow send_mail without asking?" });
    };

    it("waits for the warning, in the words of the connector page's, with the reason the console would give, and the tool stays where it was", async () => {
      const dialog = await warned();
      expect(dialog.textContent).toContain("Runs without asking you. Your Send setting still applies, and what one connector read is still checked before another connector gets it.");
      expect(dialog.textContent).toContain("Low: a send tool, from a checked publisher.");
      expect(pressed("send_mail")).toEqual(["Ask"]);
    });

    it("Keep Ask leaves it at Ask and carries nothing", async () => {
      const dialog = await warned();
      fireEvent.click(within(dialog).getByRole("button", { name: "Keep Ask" }));
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(pressed("send_mail")).toEqual(["Ask"]);
      await tap(install());
      expect(decides()[0]).not.toHaveProperty("postures");
    });

    it("Allow confirms it, and the tap says the warning was confirmed", async () => {
      const dialog = await warned();
      fireEvent.click(within(dialog).getByRole("button", { name: "Allow send_mail without asking" }));
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(pressed("send_mail")).toEqual(["Allow"]);
      await tap(install());
      expect(decides()[0]!.postures).toEqual({ send_mail: { posture: "allow", confirm: true } });
    });

    it("says where an unchecked connector comes from in the reason", async () => {
      serve(mocks.api, { plugin: lowCard({ tier: "high", publisher: "other", source: "registry:io.github.owner/mail", tools: [tool("send_mail", { direction: "send", default_posture: "ask", source: "server: destructive" })] }) });
      open();
      await screen.findByRole("heading", { name: "Mail Bridge" });
      fireEvent.click(screen.getByRole("button", { name: /^Tools/ }));
      choose("send_mail", "Allow");
      expect((await screen.findByRole("dialog")).textContent).toContain("High: a send tool, from the MCP registry, where nothing was reviewed.");
    });
  });

  describe("the page after the tap", () => {
    it("says what was installed, how it starts, and offers the connector's page and a chat to try it in", async () => {
      serve(mocks.api, { plugin: card({ files: [] }) });
      open();
      await screen.findByRole("heading", { name: "Folder Reader" });
      await tap(install());
      expect(await screen.findByRole("heading", { name: "Folder Reader is installed" })).toBeTruthy();
      expect(screen.getByText("Its sandbox starts the first time a chat needs it.")).toBeTruthy();
      expect(screen.getByRole("link", { name: "Open connector" }).getAttribute("href")).toBe("/plugins/folder-reader");
      expect(screen.getByRole("link", { name: "Try it in chat" }).getAttribute("href")).toBe("/chat");
      // The card is replaced by this page: no switch and no verb is left.
      expect(screen.queryByRole("button", { name: /^Install/ })).toBeNull();
      expect(screen.queryByRole("radiogroup", { name: /what happens when it is called/ })).toBeNull();
      expect(mocks.api).toHaveBeenCalledWith(`/approvals/${CARD_ID}/decide`, expect.anything());
    });
  });
});

describe("token", () => {
  const TOKEN = "ghp_pasted_once_never_drawn_back";
  const github = (over: Record<string, unknown> = {}) => hosted({ name: "github", tier: "medium", services: [], secrets: [{ name: "github-token", kind: "token", held: false }], ...over });
  const open = () => render(
    <MemoryRouter initialEntries={[`/plugins/install/${JOB}`]}>
      <Routes><Route path="/plugins/install/:key" element={<InstallPage />} /></Routes>
    </MemoryRouter>,
  );
  const install = () => screen.getByRole("button", { name: /^Install/ }) as HTMLButtonElement;
  let keep: (body: Record<string, unknown>) => Promise<unknown>;

  /** `serve`, plus the one route it does not know: the vault's relay for a typed token. */
  function world(plugin: ReturnType<typeof github>, extra: Parameters<typeof serve>[1] = {}) {
    serve(mocks.api, { plugin, ...extra });
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: Record<string, unknown> }) =>
      (init?.method === "POST" && path === `/plugins/${plugin.name}/secrets` ? keep(init.body ?? {}) : base(path, init)));
  }

  beforeEach(() => { mocks.api.mockReset(); keep = (body) => Promise.resolve({ name: body.name, held: true }); });

  describe("the token on the card", () => {
    it("is a password field for a token the vault does not hold, open from the start, with the words the prototype says, and Install waits for it", async () => {
      world(github());
      open();
      const field = await screen.findByLabelText("github-token");
      expect(field.getAttribute("type")).toBe("password");
      expect(field.getAttribute("placeholder")).toBe("Paste token");
      expect(screen.getByText("Goes straight to the Vault. The connector reads it as a file; you never see it again.")).toBeTruthy();
      expect(screen.getByRole("button", { name: /^Secrets/ }).getAttribute("aria-expanded")).toBe("true");
      fireEvent.click(screen.getByRole("button", { name: /^Hosts/ }));
      fireEvent.click(screen.getByRole("button", { name: /^Tools/ }));
      expect(install().disabled).toBe(true);
      expect(screen.getByText("Paste the token.")).toBeTruthy();
      fireEvent.change(field, { target: { value: TOKEN } });
      expect(install().disabled).toBe(false);
      fireEvent.change(field, { target: { value: "   " } });
      expect(install().disabled).toBe(true);
    });

    it("sends nothing with the tap, then hands the token to the vault once the install is taken, and says it is kept without drawing it", async () => {
      world(github({ tier: "low" }));
      open();
      fireEvent.change(await screen.findByLabelText("github-token"), { target: { value: TOKEN } });
      fireEvent.click(install());
      expect(await screen.findByText("Its token is in the Vault.")).toBeTruthy();
      expect(calls(mocks.api).filter((c) => !c.startsWith("GET"))).toEqual(["POST /approvals/41/decide", "POST /plugins/github/secrets"]);
      const [, decide] = mocks.api.mock.calls.find(([p]) => String(p).endsWith("/decide"))!;
      expect(JSON.stringify(decide.body)).not.toContain(TOKEN);
      const [, kept] = mocks.api.mock.calls.find(([p]) => String(p).endsWith("/secrets"))!;
      expect(kept.body).toEqual({ name: "github-token", value: TOKEN });
      expect(document.body.textContent).not.toContain(TOKEN);
    });

    it("does not send it when the card is not taken, and Cancel forgets it", async () => {
      world(github({ tier: "low" }));
      open();
      fireEvent.change(await screen.findByLabelText("github-token"), { target: { value: TOKEN } });
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      expect(await screen.findByRole("link", { name: "Back to Connectors" })).toBeTruthy();
      expect(calls(mocks.api).filter((c) => c.includes("/secrets"))).toEqual([]);
      expect(document.body.textContent).not.toContain(TOKEN);
    });

    it("names a token the vault refused and says the connector is installed and where to add it", async () => {
      keep = () => Promise.reject(new ApiError(502, "the vault did not say it holds the secret", "vault_answer"));
      world(github({ tier: "low" }));
      open();
      fireEvent.change(await screen.findByLabelText("github-token"), { target: { value: TOKEN } });
      fireEvent.click(install());
      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toBe("github-token was not kept: the vault did not say it holds the secret. The connector is installed; add it from the connector's page.");
      expect(screen.getByRole("heading", { name: /is installed|installed/i })).toBeTruthy();
      expect(document.body.textContent).not.toContain(TOKEN);
    });

    it("names an optional site login in the list's words and does not wait for it, and sends nothing when it is left empty", async () => {
      const site = { name: "browser-site-password", kind: "token", held: false, optional: true, label: "Password for the-internet.herokuapp.com",
                     help: "That site's own login, not your OpenAssist password." };
      world(github({ secrets: [site], tier: "low" }));
      open();
      const field = await screen.findByLabelText("Password for the-internet.herokuapp.com (optional)");
      expect(field.getAttribute("type")).toBe("password");
      expect(field.getAttribute("placeholder")).toBeNull();
      expect(screen.getByText("That site's own login, not your OpenAssist password.")).toBeTruthy();
      expect(screen.queryByText("browser-site-password")).toBeNull();
      expect(screen.queryByText("Paste the token.")).toBeNull();
      expect(install().disabled).toBe(false);
      fireEvent.click(install());
      expect(await screen.findByRole("heading", { name: /is installed|installed/i })).toBeTruthy();
      expect(calls(mocks.api).filter((c) => c.includes("/secrets"))).toEqual([]);
    });

    it("hands an optional login to the vault when the owner types one", async () => {
      world(github({ secrets: [{ name: "site-pass", kind: "token", held: false, optional: true, label: "Password for a site" }], tier: "low" }));
      open();
      fireEvent.change(await screen.findByLabelText("Password for a site (optional)"), { target: { value: TOKEN } });
      fireEvent.click(install());
      expect(await screen.findByText("Its token is in the Vault.")).toBeTruthy();
      const [, kept] = mocks.api.mock.calls.find(([p]) => String(p).endsWith("/secrets"))!;
      expect(kept.body).toEqual({ name: "site-pass", value: TOKEN });
    });

    it("draws no field for a token the vault holds, an oauth secret, or an update, and asks nothing of them", async () => {
      world(github({ secrets: [{ name: "github-token", kind: "token", held: true }, { name: "google-oauth", kind: "oauth", held: false }], tier: "low" }));
      open();
      expect(await screen.findByRole("button", { name: /^Install/ })).toBeTruthy();
      expect(screen.queryByLabelText("github-token")).toBeNull();
      expect(install().disabled).toBe(false);
    });
  });

  describe("the tick on a section Install waits on", () => {
    it("draws no tick until the section has been opened, then one beside it; a section Install does not wait on has none", async () => {
      world(github({ secrets: [], tier: "medium" }));
      open();
      const hosts = await screen.findByRole("button", { name: /^Hosts/ });
      expect(within(hosts).queryByText("opened")).toBeNull();
      fireEvent.click(hosts);
      expect(within(screen.getByRole("button", { name: /^Hosts/ })).getByText("opened")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: /^Hosts/ }));
      expect(within(screen.getByRole("button", { name: /^Hosts/ })).getByText("opened")).toBeTruthy();
      expect(within(screen.getByRole("button", { name: /^Tools/ })).queryByText("opened")).toBeNull();
    });

    it("a low card waits on nothing and so ticks nothing", async () => {
      world(github({ secrets: [], tier: "low" }));
      open();
      await screen.findByRole("button", { name: /^Hosts/ });
      expect(screen.queryByText("opened")).toBeNull();
    });
  });
});
