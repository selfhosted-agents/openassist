/* The mark's one polite live region: what enters it and when (`lib/markspeech`), through the real store. */
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { feed, resetMark } from "../src/kernel/lib/markfeed";
import { MIN_GAP_MS, speak, type Heard } from "../src/kernel/lib/markspeech";
import { STATES } from "../src/kernel/lib/markstate";
import { nowLine, wordsOf } from "../src/kernel/lib/nowline";
import { useMark } from "../src/kernel/lib/useMark";
import { BACK_ONLINE, MarkLive } from "../src/kernel/shell/MarkLive";

function Live({ onChat = false }: { onChat?: boolean }) {
  const view = useMark();
  return <MarkLive state={view.state} said={wordsOf(nowLine({ view, turns: [], rows: [], cards: [] }))} onChat={onChat} />;
}

const frame = (name: string, payload: Record<string, unknown> = {}) => feed({ on: "frame", name, payload: { trace_id: "t1", ...payload } });

/** Moves the clock on and lets the store's own timer run, as a tab would. */
const later = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });

describe("what the live region says", () => {
  let watch: MutationObserver;
  const said: string[] = [];

  /** Every message put into the region so far: a message is a new element, so the observer counts the ones that carry words. */
  const spoken = (): string[] => {
    for (const record of watch.takeRecords()) record.addedNodes.forEach((node) => { if (node.textContent) said.push(node.textContent); });
    return said;
  };

  function mount(onChat = false) {
    const view = render(<Live onChat={onChat} />);
    watch = new MutationObserver(() => undefined);
    watch.observe(view.container, { childList: true, subtree: true });
    return view;
  }

  beforeEach(() => { vi.useFakeTimers(); resetMark(); said.length = 0; });
  afterEach(() => { watch?.disconnect(); cleanup(); vi.useRealTimers(); });

  it("is one polite region, visually hidden", () => {
    const { getByTestId } = mount();
    const region = getByTestId("mark-live");
    expect(region.getAttribute("role")).toBe("status");
    expect(region.getAttribute("aria-live")).toBe("polite");
    expect(region.className).toContain("sr-only");
  });

  it("says nothing for ten tool frames, a thought, a note and a heard message", async () => {
    mount();
    act(() => { frame("accepted", { message_id: 1 }); frame("routed", { allowed: true }); });
    for (let i = 0; i < 10; i += 1) {
      later(700);
      act(() => frame("tool_started", { tool: "web_fetch", span_id: `s${i}` }));
      later(700);
      act(() => frame("span", { kind: "tool_call", tool: "web_fetch", span_id: `s${i}`, status: "ok" }));
    }
    act(() => { frame("span", { kind: "thinking" }); feed({ on: "noted", text: "Theo starts at the library" }); });
    later(2000);
    expect(spoken()).toEqual([]);
  });

  it("says waiting, done, stopped, offline and back online once each", () => {
    mount();
    act(() => { frame("accepted", { message_id: 1 }); frame("routed", { allowed: true }); });
    later(1000);
    act(() => frame("done", { status: "needs_approval" }));
    expect(spoken()).toEqual(["Waiting for you"]);
    later(MIN_GAP_MS + 1000);
    act(() => { frame("resumed"); });
    later(1000);
    act(() => frame("done", { status: "ok" }));
    expect(spoken()).toEqual(["Waiting for you", "Done"]);
    later(MIN_GAP_MS + 1000);
    act(() => { frame("accepted", { message_id: 2 }); });
    later(1000);
    act(() => frame("done", { status: "cancelled" }));
    expect(spoken()).toEqual(["Waiting for you", "Done", "Stopped"]);
    later(MIN_GAP_MS + 1000);
    act(() => feed({ on: "link", down: true }));
    expect(spoken().at(-1)).toBe("Can't reach your OpenAssist");
    later(1000);
    act(() => feed({ on: "link", down: false }));
    expect(spoken().at(-1)).toBe(BACK_ONLINE);
    expect(spoken()).toHaveLength(5);
  });

  it("holds a done and a stopped within ten seconds of the last message, and never a waiting or an offline", () => {
    mount();
    act(() => { frame("accepted", { message_id: 1 }); });
    later(1000);
    act(() => frame("done", { status: "ok" }));
    later(1000);
    expect(spoken()).toEqual(["Done"]);
    act(() => { frame("accepted", { message_id: 2 }); });
    later(1000);
    act(() => frame("done", { status: "error" }));
    later(1000);
    expect(spoken(), "a stopped inside the ten seconds is held").toEqual(["Done"]);
    later(1000);
    act(() => feed({ on: "link", down: true }));
    expect(spoken().at(-1)).toBe("Can't reach your OpenAssist");
  });

  it("says only waiting and offline on the chat of the turn it watches: the thread has its own line", () => {
    mount(true);
    act(() => { frame("accepted", { message_id: 1 }); });
    later(1000);
    act(() => frame("done", { status: "ok" }));
    later(MIN_GAP_MS + 1000);
    act(() => { frame("accepted", { message_id: 2 }); });
    later(1000);
    act(() => frame("done", { status: "needs_approval" }));
    expect(spoken()).toEqual(["Waiting for you"]);
    later(MIN_GAP_MS + 1000);
    act(() => feed({ on: "link", down: true }));
    expect(spoken().at(-1)).toMatch(/^Can't reach your OpenAssist/);
  });
});

describe("the rule, state by state", () => {
  const at = (state: Heard["state"], spoke = 0): Heard => ({ state, spoke });
  const NOW = 100_000;

  it("speaks on entering exactly four states, and never on the other five", () => {
    const says = STATES.filter((state) => speak(at("rest"), state, NOW, false).say === "line");
    expect(says.sort()).toEqual(["done", "offline", "stopped", "waiting"]);
  });

  it("says nothing when the state has not changed", () => {
    expect(speak(at("waiting"), "waiting", NOW, false).say).toBeNull();
  });

  it("holds done and stopped for ten seconds after a message, and not waiting or offline", () => {
    const recent = at("thinking", NOW - MIN_GAP_MS + 1);
    expect(speak(recent, "done", NOW, false).say).toBeNull();
    expect(speak(recent, "stopped", NOW, false).say).toBeNull();
    expect(speak(recent, "waiting", NOW, false).say).toBe("line");
    expect(speak(recent, "offline", NOW, false).say).toBe("line");
    expect(speak(at("thinking", NOW - MIN_GAP_MS), "done", NOW, false).say).toBe("line");
  });

  it("says Back online on leaving offline for a state that does not speak itself", () => {
    expect(speak(at("offline", NOW - 1), "rest", NOW, false).say).toBe("back");
    expect(speak(at("offline", NOW - 1), "waiting", NOW, false).say).toBe("line");
  });
});
