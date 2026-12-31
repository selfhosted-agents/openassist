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
  const said: string[] = [];
  let region: HTMLElement;
  let was = "";

  function mount(onChat = false) {
    const view = render(<Live onChat={onChat} />);
    region = view.getByTestId("mark-live");
    return view;
  }

  /** Moves the clock on in small steps and notes each time words arrive in the region. It is emptied before each message, so words that repeat the last arrive too. */
  const wait = (ms: number) => {
    for (let t = 0; t < ms; t += 10) {
      later(10);
      const now = region.textContent ?? "";
      if (now && !was) said.push(now);
      was = now;
    }
  };

  beforeEach(() => { vi.useFakeTimers(); resetMark(); said.length = 0; was = ""; });
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it("is one polite region, visually hidden", () => {
    const { getByTestId } = mount();
    const live = getByTestId("mark-live");
    expect(live.getAttribute("role")).toBe("status");
    expect(live.getAttribute("aria-live")).toBe("polite");
    expect(live.className).toContain("sr-only");
  });

  it("is the same element for every message, emptied a moment before the words go in, so the same words again are heard again", () => {
    const { getByTestId } = mount();
    act(() => { frame("accepted", { message_id: 1 }); frame("routed", { allowed: true }); });
    wait(1000);
    act(() => frame("done", { status: "needs_approval" }));
    wait(1000);
    act(() => frame("resumed"));
    wait(1000);
    act(() => frame("done", { status: "needs_approval" }));
    wait(1000);
    expect(said).toEqual(["Waiting for you", "Waiting for you"]);
    expect(getByTestId("mark-live")).toBe(region);
    expect(region.isConnected).toBe(true);
  });

  it("says nothing for ten tool frames, a thought, a note and a heard message", () => {
    mount();
    act(() => { frame("accepted", { message_id: 1 }); frame("routed", { allowed: true }); });
    for (let i = 0; i < 10; i += 1) {
      wait(700);
      act(() => frame("tool_started", { tool: "web_fetch", span_id: `s${i}` }));
      wait(700);
      act(() => frame("span", { kind: "tool_call", tool: "web_fetch", span_id: `s${i}`, status: "ok" }));
    }
    act(() => { frame("span", { kind: "thinking" }); feed({ on: "noted", text: "Theo starts at the library" }); });
    wait(2000);
    expect(said).toEqual([]);
    expect(region.textContent, "nothing ever went in").toBe("");
  });

  it("says waiting, done, stopped, offline and back online once each", () => {
    mount();
    act(() => { frame("accepted", { message_id: 1 }); frame("routed", { allowed: true }); });
    wait(1000);
    act(() => frame("done", { status: "needs_approval" }));
    wait(1000);
    expect(said).toEqual(["Waiting for you"]);
    wait(MIN_GAP_MS + 1000);
    act(() => { frame("resumed"); });
    wait(1000);
    act(() => frame("done", { status: "ok" }));
    wait(1000);
    expect(said).toEqual(["Waiting for you", "Done"]);
    wait(MIN_GAP_MS + 1000);
    act(() => { frame("accepted", { message_id: 2 }); });
    wait(1000);
    act(() => frame("done", { status: "cancelled" }));
    wait(1000);
    expect(said).toEqual(["Waiting for you", "Done", "Stopped"]);
    wait(MIN_GAP_MS + 1000);
    act(() => feed({ on: "link", down: true }));
    wait(1000);
    expect(said.at(-1)).toBe("Can't reach your OpenAssist");
    act(() => feed({ on: "link", down: false }));
    wait(1000);
    expect(said.at(-1)).toBe(BACK_ONLINE);
    expect(said).toHaveLength(5);
  });

  it("holds a done and a stopped within ten seconds of the last message, and never a waiting or an offline", () => {
    mount();
    act(() => { frame("accepted", { message_id: 1 }); });
    wait(1000);
    act(() => frame("done", { status: "ok" }));
    wait(1000);
    expect(said).toEqual(["Done"]);
    act(() => { frame("accepted", { message_id: 2 }); });
    wait(1000);
    act(() => frame("done", { status: "error" }));
    wait(1000);
    expect(said, "a stopped inside the ten seconds is held").toEqual(["Done"]);
    act(() => feed({ on: "link", down: true }));
    wait(1000);
    expect(said.at(-1)).toBe("Can't reach your OpenAssist");
  });

  it("says only waiting and offline on the chat of the turn it watches: the thread has its own line", () => {
    mount(true);
    act(() => { frame("accepted", { message_id: 1 }); });
    wait(1000);
    act(() => frame("done", { status: "ok" }));
    wait(MIN_GAP_MS + 1000);
    act(() => { frame("accepted", { message_id: 2 }); });
    wait(1000);
    act(() => frame("done", { status: "needs_approval" }));
    wait(1000);
    expect(said).toEqual(["Waiting for you"]);
    wait(MIN_GAP_MS + 1000);
    act(() => feed({ on: "link", down: true }));
    wait(1000);
    expect(said.at(-1)).toMatch(/^Can't reach your OpenAssist/);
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
