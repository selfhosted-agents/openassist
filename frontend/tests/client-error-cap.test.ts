/* The client-error beacon is bounded.
 *
 * `POST /client-errors` has no limit of its own on the server, so what `report()` refuses to
 * send is the only thing standing between a render loop that throws thousands of times a second
 * and a database that writes every one of them. This drives the real module with `api` mocked
 * and counts the requests that leave. */
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => vi.fn());
vi.mock("../src/kernel/lib/api", () => ({ api }));

type Report = typeof import("../src/kernel/lib/clientError").report;
let report: Report;
let install: () => void;

beforeEach(async () => {
  api.mockReset();
  api.mockImplementation(() => Promise.resolve({}));
  // The module counts what it has sent for the life of a page, so every test is a fresh page.
  vi.resetModules();
  ({ report, installGlobalHandlers: install } = await import("../src/kernel/lib/clientError"));
});

describe("report()", () => {
  it("sends one repeated error once", () => {
    for (let i = 0; i < 25; i += 1) report({ kind: "render", message: "boom", where: "Thread" });
    expect(api).toHaveBeenCalledTimes(1);
    expect(api.mock.calls[0]![0]).toBe("/client-errors");
    expect((api.mock.calls[0]![1] as { method: string }).method).toBe("POST");
  });

  it("sends at most ten distinct errors per page", () => {
    for (let i = 0; i < 50; i += 1) report({ kind: "render", message: `boom ${i}` });
    expect(api).toHaveBeenCalledTimes(10);
    const sent = api.mock.calls.map((c) => (c[1] as { body: { message: string } }).body.message);
    expect(sent).toEqual(Array.from({ length: 10 }, (_, i) => `boom ${i}`));
  });

  it("tells the same message apart by kind and by place", () => {
    report({ kind: "render", message: "boom", where: "A" });
    report({ kind: "render", message: "boom", where: "B" });
    report({ kind: "window", message: "boom", where: "A" });
    expect(api).toHaveBeenCalledTimes(3);
  });

  it("cuts what it sends to a size", () => {
    report({
      kind: "render", message: "m".repeat(10_000), stack: "s".repeat(10_000),
      where: "w".repeat(10_000), componentStack: "c".repeat(10_000),
    });
    const body = (api.mock.calls[0]![1] as { body: Record<string, string> }).body;
    expect(body.message).toHaveLength(2000);
    expect(body.stack).toHaveLength(4000);
    expect(body.where).toHaveLength(200);
    expect(body.component_stack).toHaveLength(4000);
  });

  it("never throws, and never complains, when the server cannot be reached: the answer is that it was not reported", async () => {
    // The request is fire-and-forget, so what keeps a failed one from becoming an unhandled rejection is that `report()` answers
    // its own promise: false when the server did not take it, true when it did. It never rejects.
    api.mockImplementation(() => Promise.reject(new Error("the server went away")));
    let answer: Promise<boolean> | undefined;
    expect(() => { answer = report({ kind: "stream", message: "dropped" }); }).not.toThrow();
    await expect(answer).resolves.toBe(false);
    api.mockImplementation(() => Promise.resolve({}));
    await expect(report({ kind: "stream", message: "taken" })).resolves.toBe(true);
  });
});

describe("a page being left", () => {
  it("reports no stream error for the request the browser ended itself, and reports again if the page comes back", () => {
    install();
    window.dispatchEvent(new Event("pagehide"));
    report({ kind: "stream", where: "stream.tsx", message: "network error" });
    report({ kind: "render", message: "a real defect on the way out" });
    expect(api).toHaveBeenCalledTimes(1);
    expect((api.mock.calls[0]![1] as { body: { kind: string } }).body.kind).toBe("render");
    window.dispatchEvent(new Event("pageshow"));
    report({ kind: "stream", where: "stream.tsx", message: "network error" });
    expect(api).toHaveBeenCalledTimes(2);
  });
});

describe("the browser's resize note", () => {
  it("is not filed as a defect, and an error that only mentions it still is", () => {
    install();
    window.dispatchEvent(new ErrorEvent("error", { message: "ResizeObserver loop completed with undelivered notifications." }));
    window.dispatchEvent(new ErrorEvent("error", { message: "ResizeObserver loop limit exceeded" }));
    expect(api).not.toHaveBeenCalled();
    window.dispatchEvent(new ErrorEvent("error", { message: "TypeError: ResizeObserver loop handler is undefined" }));
    // An earlier test's page installed its handlers on the same window, so count what was sent, not how many sent it.
    const sent = api.mock.calls.map((c) => (c[1] as { body: { message: string } }).body.message);
    expect(sent.length).toBeGreaterThan(0);
    expect(new Set(sent)).toEqual(new Set(["TypeError: ResizeObserver loop handler is undefined"]));
  });
});
