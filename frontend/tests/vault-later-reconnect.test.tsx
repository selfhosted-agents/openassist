/* The Vault draws nothing that is not built, and Reconnect on a plugin's sign-in starts the same consent flow the plugin's own page starts. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ api: vi.fn(), consent: vi.fn() }));
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<Record<string, unknown>>()), api: mocks.api }));
vi.mock("../src/kernel/lib/consent", () => ({ openConsent: mocks.consent }));

import { ApiError } from "../src/kernel/lib/api";
import Vault from "../src/surfaces/vault/Vault";

type Init = { method?: string; body?: unknown };
const GOOGLE = { name: "google-workspace", title: "Google Workspace", state: "installed" };
let held = true;
let connect: () => Promise<unknown>;

beforeEach(() => {
  held = true;
  connect = () => Promise.resolve({ name: "google-token", url: "https://accounts.example.test/consent?state=abc", expires_in_s: 600 });
  mocks.api.mockReset();
  mocks.consent.mockReset();
  mocks.api.mockImplementation((path: string, init?: Init) => {
    if (init?.method === "POST" && path === "/plugins/google-workspace/connect") return connect();
    if (path.startsWith("/vault/audit")) return Promise.resolve({ name: null, rows: [], chain: { state: "verified", rows: 0, break_at: null, anchor: "anchored", findings: [], checked_ms: 1 } });
    if (path === "/vault") return Promise.resolve({ entries: [] });
    if (path === "/providers") return Promise.resolve({ providers: [] });
    if (path === "/plugins") return Promise.resolve([GOOGLE]);
    if (path === "/plugins/google-workspace") return Promise.resolve({ ...GOOGLE, secrets: [{ name: "google-token", kind: "oauth", held }] });
    return Promise.reject(new Error(`unexpected ${path}`));
  });
});

const open = () => render(<MemoryRouter><Vault /></MemoryRouter>);

describe("what is not built is not drawn", () => {
  it("has no Touch ID unlock, no import and no other backend: the page is the list of secrets and an Add button", async () => {
    open();
    await screen.findByRole("heading", { name: "Vault" });
    expect(screen.queryByText(/Touch ID/)).toBeNull();
    expect(screen.queryByRole("heading", { name: /^Import/ })).toBeNull();
    expect(screen.queryByRole("list", { name: "where secrets live" })).toBeNull();
    expect(screen.queryByText("Later")).toBeNull();
    expect(screen.getByRole("button", { name: "Add secret" })).toBeTruthy();
  });
});

describe("Reconnect", () => {
  const row = async () => (await screen.findByText("google-token")).closest("li")!;

  it("starts the connector's own consent flow for that grant and opens it in a tab, then reads the list again when the owner comes back", async () => {
    open();
    fireEvent.click(within(await row()).getByRole("button", { name: "Reconnect google-token" }));
    await waitFor(() => expect(mocks.consent).toHaveBeenCalledTimes(1));
    expect(mocks.api).toHaveBeenCalledWith("/plugins/google-workspace/connect", { method: "POST", body: { secret: "google-token" } });
    expect(mocks.consent.mock.calls[0]![0]).toBe("https://accounts.example.test/consent?state=abc");
    const reads = () => mocks.api.mock.calls.filter(([p, i]) => p === "/vault" && !i).length;
    const before = reads();
    mocks.consent.mock.calls[0]![1]();
    await waitFor(() => expect(reads()).toBe(before + 1));
  });

  it("says Connect, in the primary button, for a grant the vault does not hold, and has no Replace or Forget", async () => {
    held = false;
    open();
    const li = await row();
    expect(within(li).getByText("Missing")).toBeTruthy();
    expect(within(li).getByRole("button", { name: "Connect google-token" })).toBeTruthy();
    expect(within(li).queryByRole("button", { name: /Replace|Forget|Reconnect/ })).toBeNull();
  });

  it("says why it could not start, and opens nothing", async () => {
    connect = () => Promise.reject(new ApiError(503, "hostd is not reachable"));
    open();
    fireEvent.click(within(await row()).getByRole("button", { name: "Reconnect google-token" }));
    expect(await screen.findByText("Not started: hostd is not reachable")).toBeTruthy();
    expect(mocks.consent).not.toHaveBeenCalled();
  });
});
