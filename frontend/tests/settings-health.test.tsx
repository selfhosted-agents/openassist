/* `/settings/health`: every row the server computed, its state in words and its one fix; an unknown row never reads as ok. */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import Settings from "../src/surfaces/settings/Settings";
import { quiet } from "./fixtures/settingsWorld";

const ROWS = [
  { id: "service:vault", name: "Vault", state: "fail", sentence: "is not answering", fix: "docker compose up -d --wait vault" },
  { id: "embedder", name: "Memory search", state: "unknown", sentence: "not known until its models are listed" },
  { id: "scheduler", name: "Scheduler", state: "ok", sentence: "the scheduler checked in 3s ago" },
];

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/health/checks" ? { rows: ROWS } : quiet(path)));
});

it("lists each row with its state in words and its fix, and checks again on demand", async () => {
  render(<MemoryRouter initialEntries={["/settings/health"]}><Settings /></MemoryRouter>);
  const vault = await screen.findByTestId("health-service:vault");
  expect(within(vault).getByText("Not working")).toBeTruthy();
  expect(within(vault).getByText("Fix: docker compose up -d --wait vault")).toBeTruthy();
  expect(within(screen.getByTestId("health-embedder")).getByText("Not known")).toBeTruthy();
  expect(within(screen.getByTestId("health-scheduler")).queryByText(/^Fix:/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  expect(mocks.api.mock.calls.filter(([p]) => p === "/health/checks").length).toBe(2);
});

it("draws a fix that says where it is made as a link to that page, and a plain fix as words", async () => {
  mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/health/checks"
    ? { rows: [{ id: "embedder", name: "Memory search", state: "warn", sentence: "its last pass failed: the provider answered 502: ollama-local could not be reached.", fix: "Settings › Models › Memory search", to: "/models#memory-search" }, ROWS[0]] }
    : quiet(path)));
  render(<MemoryRouter initialEntries={["/settings/health"]}><Settings /></MemoryRouter>);
  const row = await screen.findByTestId("health-embedder");
  const link = within(row).getByRole("link", { name: "Settings › Models › Memory search" });
  expect(link.getAttribute("href")).toBe("/models#memory-search");
  expect(row.textContent).not.toContain("{");
  expect(within(screen.getByTestId("health-service:vault")).queryByRole("link")).toBeNull();
});

it("draws a choice nobody made as Not set, grey and with its way to choose, never as a failure", async () => {
  mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/health/checks"
    ? { rows: [{ id: "model:unset", name: "Job models", state: "unset", sentence: "no model is chosen for utility", fix: "Settings › Models: choose one, if you want a job to have its own" }] }
    : quiet(path)));
  render(<MemoryRouter initialEntries={["/settings/health"]}><Settings /></MemoryRouter>);
  const word = within(await screen.findByTestId("health-model:unset")).getByText("Not set");
  expect(word.className).toContain("text-fg-dim");
  expect(word.className).not.toMatch(/text-stop|text-signal/);
});
