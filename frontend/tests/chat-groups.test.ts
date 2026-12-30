/* How the Chats pane groups its conversations: by age on calendar days (not 24 hours back), pinned first and out of the age groups,
 * a fork under its parent only while the parent is listed, spaces in the order given with the rest under No space, and every shape
 * the list can take (none, one, a thousand) without a throw.
 */
import { describe, expect, it } from "vitest";
import { ageOf, bySpace, flat, recent, withKids } from "../src/surfaces/chat/chatGroups";
import type { SessionRow } from "../src/kernel/lib/turntypes";
import type { Approval } from "../src/contract/wire";
import { named, pluginsLine, type ChatPlugins } from "../src/kernel/lib/chatPlugins";
import { heldBy, riskWords } from "../src/kernel/shell/cardWords";
import { chatName, UNNAMED_CHAT } from "../src/kernel/lib/chatName";

const NOW = new Date(2026, 10, 6, 14, 30);          // Fri 6 Nov 2026, 14:30
const at = (daysBack: number, hour = 9) => new Date(2026, 10, 6 - daysBack, hour).getTime();
const row = (id: string, over: Partial<SessionRow> = {}): SessionRow => ({ id, title: id, messages: 1, updated_ms: at(0), ...over });

describe("ageOf", () => {
  it.each([[0, "Today"], [1, "Yesterday"], [2, "This week"], [6, "This week"], [7, "Older"], [90, "Older"]])(
    "%i days back is %s", (back, label) => expect(ageOf(at(back), NOW)).toBe(label));

  it("counts calendar days, so the night the clocks move files nothing under the wrong heading", () => {
    expect(ageOf(new Date(2026, 10, 5, 0, 5).getTime(), NOW)).toBe("Yesterday");
    expect(ageOf(new Date(2026, 10, 5, 23, 55).getTime(), NOW)).toBe("Yesterday");
    expect(ageOf(new Date(2026, 10, 6, 0, 1).getTime(), NOW)).toBe("Today");
  });

  it("files a row with no time as Older rather than throwing", () => {
    expect(ageOf(null, NOW)).toBe("Older");
    expect(ageOf(undefined, NOW)).toBe("Older");
  });
});

describe("withKids", () => {
  it("sets a fork under its parent, and a fork whose parent is not listed stands alone", () => {
    const rows = withKids([row("p"), row("k", { forked_from: "p" }), row("o", { forked_from: "gone" })]);
    expect(rows.map((r) => [r.session.id, r.kids.map((k) => k.id)])).toEqual([["p", ["k"]], ["o", []]]);
  });

  it("sets a fork of a fork under the conversation they descend from, so no row is lost to nesting", () => {
    const rows = withKids([row("a"), row("b", { forked_from: "a" }), row("c", { forked_from: "b" })]);
    expect(rows.map((r) => r.session.id)).toEqual(["a"]);
    expect(rows[0]!.kids.map((k) => k.id)).toEqual(["b", "c"]);
  });

  it("folds the unpinned forks of one parent off the page under the newest of them, and a pinned one keeps its own place", () => {
    const rows = withKids([row("f1", { forked_from: "gone", updated_ms: at(2) }), row("f2", { forked_from: "gone", updated_ms: at(0) }),
                           row("f3", { forked_from: "gone", updated_ms: at(1) }), row("fp", { forked_from: "gone", pinned_at: 1 })]);
    expect(rows.map((r) => [r.session.id, r.kids.map((k) => k.id)])).toEqual([["f2", ["f3", "f1"]], ["fp", []]]);
  });

  it("ends a parent cycle instead of looping", () => {
    const rows = withKids([row("a", { forked_from: "b" }), row("b", { forked_from: "a" }), row("c")]);
    expect(rows.map((r) => r.session.id)).toEqual(["c"]);
  });
});

describe("recent", () => {
  it("puts pinned first by pin time, newest pin first, and keeps them out of the age groups", () => {
    const got = recent([row("old", { pinned_at: 10 }), row("new", { pinned_at: 20 }), row("plain")], NOW);
    expect(got.pinned!.rows.map((r) => r.session.id)).toEqual(["new", "old"]);
    expect(got.ages.flatMap((g) => g.rows.map((r) => r.session.id))).toEqual(["plain"]);
  });

  it("leaves a conversation in a folder to its folder, and a pinned one in a folder pinned", () => {
    const got = recent([row("filed", { folder_id: 3 }), row("both", { folder_id: 3, pinned_at: 5 }), row("loose")], NOW);
    expect(got.pinned!.rows.map((r) => r.session.id)).toEqual(["both"]);
    expect(got.ages.flatMap((g) => g.rows.map((r) => r.session.id))).toEqual(["loose"]);
  });

  it("drops empty groups, counts a conversation's forks in its group's count, and orders Today before Older", () => {
    const got = recent([row("o", { updated_ms: at(40) }), row("t"), row("k", { forked_from: "t" })], NOW);
    expect(got.pinned).toBeNull();
    expect(got.ages.map((g) => [g.label, g.count])).toEqual([["Today", 2], ["Older", 1]]);
  });

  it("files and orders a conversation by the newest of it and its forks, and lists the forks newest first", () => {
    const got = recent([row("today"), row("old", { updated_ms: at(30) }), row("f1", { forked_from: "old", updated_ms: at(30, 8) }),
                        row("f2", { forked_from: "old", updated_ms: at(0, 13) }), row("quiet", { updated_ms: at(3) })], NOW);
    expect(got.ages.map((g) => [g.label, g.rows.map((r) => r.session.id)])).toEqual([["Today", ["old", "today"]], ["This week", ["quiet"]]]);
    expect(got.ages[0]!.rows[0]!.kids.map((k) => k.id)).toEqual(["f2", "f1"]);
  });

  it("is empty for no conversations and holds a thousand without trouble", () => {
    expect(recent([], NOW)).toEqual({ pinned: null, ages: [] });
    const many = Array.from({ length: 1000 }, (_, i) => row(`r${i}`, { updated_ms: at(i % 20) }));
    expect(recent(many, NOW).ages.reduce((n, g) => n + g.count, 0)).toBe(1000);
  });
});

describe("bySpace", () => {
  it("draws every installed space in the order given, even an empty one, then the conversations in no space", () => {
    const got = bySpace([row("a", { space: "work" }), row("b"), row("c", { space: "removed" })], ["homelab", "work"]);
    expect(got.map((g) => [g.label, g.rows.map((r) => r.session.id)])).toEqual([
      ["homelab", []], ["work", ["a"]], ["No space", ["b", "c"]]]);
  });

  it("has no No space group when every conversation is in one", () => {
    expect(bySpace([row("a", { space: "work" })], ["work"]).map((g) => g.label)).toEqual(["work"]);
  });
});

describe("flat", () => {
  it("lists search results one row each, with no kids", () => {
    expect(flat([row("a"), row("b", { forked_from: "a" })]).map((r) => [r.session.id, r.kids.length])).toEqual([["a", 0], ["b", 0]]);
  });
});

describe("plugins", () => {
  const FINANCE: ChatPlugins = {
    space: "finance", title: "Finance",
    here: [{ name: "ledger", title: "Ledger", own: true, every_chat: false, set: false }],
    away: [{ name: "gatus", title: "Gatus", spaces: ["Homelab"] }],
  };

  it("says which connectors a chat uses, and that another space's asks first", () => {
    expect(pluginsLine(FINANCE)).toBe("Connectors here: Ledger. Another space's connector asks you first.");
    expect(pluginsLine({ ...FINANCE, away: [] })).toBe("Connectors here: Ledger.");
    expect(pluginsLine({ ...FINANCE, here: [] })).toMatch(/^No connectors here\. /);
    expect(pluginsLine({ ...FINANCE, here: [], away: [] })).toBeNull();
    expect(named(["A", "B", "C", "D", "E"])).toBe("A, B, C and 2 more");
  });

  it("says connectors are off when the spaces cannot be read, never a blank", () => {
    expect(pluginsLine({ ...FINANCE, unread: "the Finance space's manifest does not parse" }))
      .toBe("Connectors are off in every chat until this is fixed: the Finance space's manifest does not parse.");
  });

  it("draws a card for another space's connector with the space named in sight", () => {
    const row = { id: 7, rule: "SPACE:elsewhere", risk: "contained", tool: "mcp__ledger__get_recurring_transactions",
      reason: "Ledger is a connector of your Finance space, and this chat is in Personal. A yes lets this turn read it; a change or a send asks again." } as Approval;
    // THE REASON IS THE AGENT'S CONTAINER'S TO REWRITE: the face says whose plugin in the console's words, and the space is named in the card's lines.
    expect(riskWords(row)).toBe("Another space's connector");
    expect(heldBy(row)).toBe("stays in the sandbox · another space's connector");
  });
});

describe("name", () => {
  describe("the name of a conversation", () => {
    it("is its title, and New chat while it has none", () => {
      expect(UNNAMED_CHAT).toBe("New chat");
      expect([chatName("Plan the week"), chatName(""), chatName("   "), chatName(null), chatName(undefined)]).toEqual(["Plan the week", "New chat", "New chat", "New chat", "New chat"]);
    });
  });
});
