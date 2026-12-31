/* The mark's store, fed through two streams at once: a frame that names no run belongs to the run its own stream named, never to the one another chat's stream named last. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { current, feed, resetMark } from "../src/kernel/lib/markfeed";

beforeEach(() => { vi.useFakeTimers(); resetMark(); });
afterEach(() => { resetMark(); vi.useRealTimers(); });

const frame = (stream: object, name: string, payload: Record<string, unknown> = {}) => feed({ on: "frame", name, payload }, stream);

describe("two chats going at once", () => {
  it("stops the chat whose own refusal it was, and leaves the other one running", () => {
    const [a, b] = [{}, {}];
    frame(a, "accepted", { trace_id: "tA", message_id: 1 });
    frame(b, "accepted", { trace_id: "tB", message_id: 2 });
    frame(a, "routed", { allowed: false, reason: "no model is allowed" });
    expect(current()).toMatchObject({ state: "stopped", by: "tA", text: "Refused: no model is allowed" });
    vi.advanceTimersByTime(4_100);
    expect(current()).toMatchObject({ state: "thinking", by: "tB", more: 0 });
  });

  it("moves the run of the stream a word came in on", () => {
    const [a, b] = [{}, {}];
    frame(a, "accepted", { trace_id: "tA", message_id: 1 });
    frame(b, "accepted", { trace_id: "tB", message_id: 2 });
    vi.advanceTimersByTime(700);
    frame(a, "tool_started", { trace_id: "tA", tool: "web_fetch" });
    frame(b, "delta", {});
    vi.advanceTimersByTime(700);        // a state shows at least 600 ms before another takes over
    expect(current()).toMatchObject({ state: "working", by: "tA", more: 1 });
  });

  it("ignores a frame that names no run on a stream that has named none", () => {
    frame({}, "routed", { allowed: false, reason: "no model is allowed" });
    expect(current().state).toBe("rest");
  });
});
