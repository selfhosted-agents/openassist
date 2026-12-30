/* One number for "things need you": the rail, the phone's tab, the tab title and Today's line all say the same sum, from one rule. */
import { describe, expect, it } from "vitest";
import { needsYou } from "../src/kernel/lib/needsyou";
import type { Approval } from "../src/kernel/lib/approvaltypes";
import type { ParkedRead } from "../src/contract/wire";
import { needsFolder, needsToken } from "../src/surfaces/today/words";
import type { Plugin } from "../src/surfaces/today/types";

const card = (id: number, over: Record<string, unknown> = {}) => ({ id, ...over }) as unknown as Approval;
/* A parked card counts once it has its row in the queue (`approval_id`), as the badge does. */
const NIGHT = { readable: true, cards: [{ approval_id: 9 }, { approval_id: 10 }] } as unknown as ParkedRead;

describe("the one number", () => {
  it("is the cards waiting, the night's parked cards (once, not as queue rows too), the denied-but-paused runs and the connectors waiting on a token", () => {
    expect(needsYou({ approvals: [card(1), card(2), card(9, { parked: true })], paused: [card(3)], parked: NIGHT, parkedFailed: false,
                      plugins: [{ state: "installed" }, { state: "needs_secret" }] })).toBe(2 + 2 + 1 + 1);
  });

  it("counts a connector that needs a folder, once, so Today's lede and its list agree; one that also needs a token is counted for the token alone", () => {
    const plugins = [{ state: "installed", needs_folder: true }, { state: "needs_secret", needs_folder: true }, { state: "installed", needs_folder: false }, { state: "installed" }];
    expect(needsYou({ approvals: [], paused: [], parked: NIGHT, parkedFailed: false, plugins })).toBe(2 + 2);
    expect(needsYou({ approvals: [], paused: [], parked: NIGHT, parkedFailed: false, plugins })).toBe(2 + needsFolder(plugins as Plugin[]).length + needsToken(plugins as Plugin[]).length);
  });

  it("counts a plan held for the owner's yes, which files no card, and a plans read that failed counts none", () => {
    const plan = { kind: "plan", trace_id: "t1", session_id: "s1", title: "Backup retention fix", since_ms: 1, card: true };
    expect(needsYou({ approvals: [card(1)], paused: [], plans: [plan, { ...plan, trace_id: "t2", card: false }], parked: NIGHT, parkedFailed: false, plugins: [] })).toBe(1 + 2 + 2);
    expect(needsYou({ approvals: [card(1)], paused: [], plans: null, parked: NIGHT, parkedFailed: false, plugins: [] })).toBe(1 + 2);
    expect(needsYou({ approvals: [card(1)], paused: [], parked: NIGHT, parkedFailed: false, plugins: [] })).toBe(1 + 2);
  });

  it("is nothing drawn, never a guess, until every read has answered", () => {
    expect(needsYou({ approvals: null, paused: [], parked: NIGHT, parkedFailed: false, plugins: [] })).toBeNull();
    expect(needsYou({ approvals: [], paused: [], parked: NIGHT, parkedFailed: false, plugins: null })).toBeNull();
    expect(needsYou({ approvals: [], paused: [], parked: null, parkedFailed: false, plugins: [] })).toBeNull();
  });

  it("counts no connector when the connectors read failed, so the number is still read and the tray never falls back to a count of its own", () => {
    expect(needsYou({ approvals: [card(1)], paused: [], plans: [{ kind: "plan" }], parked: NIGHT, parkedFailed: false, plugins: null, pluginsFailed: true })).toBe(1 + 1 + 2);
  });

  it("keeps the night's cards in the queue's count when the parked read failed, so none vanishes and none is counted twice", () => {
    expect(needsYou({ approvals: [card(1), card(9, { parked: true })], paused: [], parked: null, parkedFailed: true, plugins: [] })).toBe(2);
  });
});

describe("held", () => {
  const parked = { readable: true, cards: [] } as never;
  const read = (held?: Set<number>) => needsYou({ approvals: [{ id: 1 }, { id: 2 }, { id: 3 }] as never, paused: [], parked, parkedFailed: false, plugins: [{ state: "needs_secret" }], held });

  describe("the one number", () => {
    it("counts every card waiting and every connector that waits on a token", () => {
      expect(read()).toBe(4);
    });

    it("does not count a card whose decide is held", () => {
      expect(read(new Set([2]))).toBe(3);
      expect(read(new Set([1, 2, 3]))).toBe(1);
    });

    it("counts it again when the hold is gone", () => {
      expect(read(new Set())).toBe(4);
    });
  });
});
