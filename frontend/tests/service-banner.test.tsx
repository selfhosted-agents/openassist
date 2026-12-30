/* A part of the product that is not answering is said in the product: `GET /health` names what the console works with (`reachable`), and Today and the
 * chat draw one plain banner from it. Nothing is drawn while everything answers, while the read has not come back, or when it failed (the live-stream mark says a dead console).
 * The agent's own silence is the headline; the runner that is listed beside it is only its consequence and is not a second line. */
import { act, cleanup, render, renderHook, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

import { awayOf, CONFIRM_MS, useAway } from "../src/kernel/lib/services";
import { ServiceBanner } from "../src/kernel/ui/ServiceBanner";

const ALL = { sentinel: true, vault: true, agent: true, runner: true, rooms: true, channels: true };
const health = (reachable: Record<string, boolean>) => ({ status: Object.values(reachable).every(Boolean) ? "ok" : "degraded", ready: true, reachable });
const flush = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

beforeEach(() => { vi.useFakeTimers(); mocks.api.mockReset(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("what is away, from /health's `reachable`", () => {
  it("is nothing when everything answers, and nothing for a deployment that lists less", () => {
    expect(awayOf(ALL)).toEqual([]);
    expect(awayOf({ sentinel: true, vault: true })).toEqual([]);
    expect(awayOf(undefined)).toEqual([]);
    expect(awayOf("down")).toEqual([]);
    expect(awayOf({ agent: "no" })).toEqual([]);
  });

  it("names each part that does not answer, in the order that matters, in plain words", () => {
    const away = awayOf({ ...ALL, sentinel: false, vault: false, agent: false, runner: false, rooms: false, channels: false });
    expect(away.map((a) => a.key)).toEqual(["sentinel", "vault", "agent", "rooms", "channels"]);
    expect(away.map((a) => a.title)).toEqual([
      "The safety check is not answering", "The key holder is not answering", "The assistant is not answering", "Connectors cannot start",
      "Chat channels are offline"]);
  });

  it("says the runner on its own only while the agent answers: with the agent silent the runner is its consequence", () => {
    expect(awayOf({ ...ALL, runner: false }).map((a) => a.title)).toEqual(["Commands cannot run"]);
    expect(awayOf({ ...ALL, agent: false, runner: false }).map((a) => a.key)).toEqual(["agent"]);
  });
});

describe("the banner", () => {
  it("says nothing while everything answers", async () => {
    mocks.api.mockResolvedValue(health(ALL));
    render(<ServiceBanner />);
    await flush(0);
    expect(screen.queryByTestId("service-banner")).toBeNull();
    expect(mocks.api).toHaveBeenCalledWith("/health");
  });

  it("says in one headline and one sentence that the assistant is not answering, and what waits", async () => {
    mocks.api.mockResolvedValue(health({ ...ALL, agent: false, runner: false }));
    render(<ServiceBanner />);
    await flush(0);
    await flush(15_000);           // a second read that agrees: one miss is not said
    const banner = screen.getByTestId("service-banner");
    expect(banner.getAttribute("role")).toBe("status");
    expect(banner.textContent).toContain("The assistant is not answering");
    expect(banner.textContent).toContain("Messages and tasks wait until it is back.");
    expect(banner.textContent).not.toContain("Commands cannot run");
  });

  it("lists every part when several are away", async () => {
    mocks.api.mockResolvedValue(health({ ...ALL, vault: false, rooms: false }));
    render(<ServiceBanner />);
    await flush(0);
    await flush(15_000);           // a second read that agrees: one miss is not said
    const banner = screen.getByTestId("service-banner");
    expect(banner.textContent).toContain("Some parts of OpenAssist are not answering");
    expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      expect.stringContaining("The key holder is not answering"), expect.stringContaining("Connectors cannot start")]);
  });

  it("goes away by itself once the part answers again, on the next read", async () => {
    const away = health({ ...ALL, agent: false, runner: false });
    mocks.api.mockResolvedValueOnce(away).mockResolvedValueOnce(away).mockResolvedValue(health(ALL));
    render(<ServiceBanner />);
    await flush(0);
    await flush(15_000);
    expect(screen.getByTestId("service-banner")).toBeTruthy();
    await flush(15_000);
    expect(screen.queryByTestId("service-banner")).toBeNull();
  });

  it("says nothing when the read itself failed: a console that does not answer is the live mark's to say", async () => {
    mocks.api.mockRejectedValue(new Error("no response within 20s"));
    render(<ServiceBanner />);
    await flush(0);
    expect(screen.queryByTestId("service-banner")).toBeNull();
  });
});

describe("the read", () => {
  it("keeps the last answer's absence honest: a failed re-read draws nothing, never the part that was away before", async () => {
    const away = health({ ...ALL, agent: false, runner: false });
    mocks.api.mockResolvedValueOnce(away).mockResolvedValueOnce(away).mockRejectedValue(new Error("503"));
    const { result } = renderHook(() => useAway());
    await flush(0);
    await flush(15_000);
    expect(result.current.map((a) => a.key)).toEqual(["agent"]);
    await flush(30_000);
    expect(result.current).toEqual([]);
  });
});

describe("one missed probe", () => {
  it("is not said: a part away in one read and back in the next draws no banner", async () => {
    mocks.api.mockResolvedValueOnce(health({ ...ALL, sentinel: false })).mockResolvedValue(health(ALL));
    render(<ServiceBanner />);
    await flush(0);
    expect(screen.queryByTestId("service-banner")).toBeNull();
    await flush(15_000);
    expect(screen.queryByTestId("service-banner")).toBeNull();
  });

  it("but a part still away on the confirming read, CONFIRM_MS later, is said: a real outage is never hidden", async () => {
    mocks.api.mockResolvedValue(health({ ...ALL, sentinel: false }));
    render(<ServiceBanner />);
    await flush(0);
    expect(screen.queryByTestId("service-banner")).toBeNull();
    await flush(CONFIRM_MS);
    expect(screen.getByTestId("service-banner").textContent).toContain("The safety check is not answering");
  });
});
