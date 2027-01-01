import { describe, expect, it } from "vitest";
import {
  BRIEF, capOf, cardDetail, cardTitle, changesLabel, criticalFindings, findingTitle, findingWhen, goalTitle, leftHosts, leftLine, leftNetwork, lede,
  letter, needsToken, nothingConnected, quietFacts, spendLine, waited,
} from "../src/surfaces/today/words";
import { midnight, sinceMidnight } from "../src/kernel/ui/clock";

const MIN = 60_000;

describe("lede", () => {
  it("says nothing until both reads have answered, then counts in words", () => {
    expect(lede(null)).toBe("");
    expect(lede(0)).toBe("Nothing needs you.");
    expect(lede(1)).toBe("One thing needs you.");
    expect(lede(2)).toBe("Two things need you.");
    expect(lede(14)).toBe("14 things need you.");
    // the cards the night parked are a part of what waits, each said by the day it was parked on
    const today = { day: "Today", ago: 0 }, yesterday = { day: "Yesterday", ago: 1 }, monday = { day: "Monday", ago: 3 };
    expect(lede(2, false, 0)).toBe("Two things need you.");
    expect(lede(null, false, 2)).toBe("");
    expect(lede(1, false, 1, [{ ...today, n: 1 }])).toBe("One thing needs you, from today.");
    expect(lede(2, false, 2, [{ ...yesterday, n: 2 }])).toBe("Two things need you, both from yesterday.");
    expect(lede(14, false, 14, [{ ...monday, n: 14 }])).toBe("14 things need you, all waiting since Monday.");
    expect(lede(1, false, 1, [{ ...monday, n: 1 }])).toBe("One thing needs you, waiting since Monday.");
    expect(lede(5, false, 1, [{ ...monday, n: 1 }])).toBe("Five things need you. One is parked, waiting since Monday.");
    expect(lede(3, false, 2, [{ ...today, n: 2 }])).toBe("Three things need you. Two are parked, both from today.");
    expect(lede(3, false, 2)).toBe("Three things need you. Two are parked.");
    expect(lede(2, false, 2, [{ ...yesterday, n: 1 }, { ...today, n: 1 }])).toBe("Two things need you: one from yesterday, one from today.");
    expect(lede(3, false, 3, [{ ...monday, n: 1 }, { ...yesterday, n: 1 }, { ...today, n: 1 }])).toBe("Three things need you: one since Monday, one from yesterday, one from today.");
    expect(lede(5, false, 3, [{ ...yesterday, n: 2 }, { ...today, n: 1 }])).toBe("Five things need you. Three are parked: two from yesterday, one from today.");
  });

  it("with nothing connected says the clean start, unless something waits, and then says the count", () => {
    expect(lede(null, true)).toBe("A clean start. Ask anything below.");
    expect(lede(0, true)).toBe("A clean start. Ask anything below.");
    expect(lede(1, true)).toBe("One thing needs you.");
    expect(lede(3, true, 2, [{ day: "Today", ago: 0, n: 2 }])).toBe("Three things need you. Two are parked, both from today.");
  });
});

describe("waited", () => {
  const now = Date.UTC(2026, 10, 5, 12, 0, 0);
  it("is to the minute, then the hour, then the day, and never negative", () => {
    expect(waited(now + 5 * MIN, now)).toBe("just now");
    expect(waited(now - 30_000, now)).toBe("just now");
    expect(waited(now - 3 * MIN - 59_000, now)).toBe("3m ago");
    expect(waited(now - 125 * MIN, now)).toBe("2h ago");
    expect(waited(now - 47 * 60 * MIN, now)).toBe("47h ago");
    expect(waited(now - 72 * 60 * MIN, now)).toBe("3d ago");
  });
});

describe("a card's title", () => {
  it("is the guard's sentence for the action, else the rule's, else the tool, else a plain line", () => {
    expect(cardTitle({ id: 1, sentence: "Save a draft", plain: "p", tool: "t" })).toBe("Save a draft");
    expect(cardTitle({ id: 1, sentence: "", plain: "A rule's sentence", tool: "t" })).toBe("A rule's sentence");
    expect(cardTitle({ id: 1, tool: "bash" })).toBe("bash");
    expect(cardTitle({ id: 1 })).toBe("A turn waiting for your answer");
  });
  it("names a private-data card by what it is, not by the paragraph the guard words its rule in", () => {
    const paragraph = "This call would send something private of yours, shown above: an ID or account number, words from your notes, or a secret key.";
    expect(cardTitle({ id: 2, kind: "private_data", rule: "private-data", sentence: paragraph, tool: "mcp__github__create_issue" })).toBe("Private data is leaving");
    // a card the guard held for the rule, whose kind this read does not carry, reads the same: the rule decides
    expect(cardTitle({ id: 3, rule: "private-data", sentence: paragraph })).toBe("Private data is leaving");
  });
});

describe("a card's detail", () => {
  const plugins = [{ name: "google-workspace", title: "Google Workspace", state: "installed" }];
  const now = Date.UTC(2026, 10, 5, 12, 0, 0);
  it("names the connector as its page does, and falls back to the slug the card carries", () => {
    expect(cardDetail({ id: 1, plugin: "google-workspace", requested_at: now - 3 * MIN }, now, plugins)).toBe("Google Workspace · 3m ago");
    expect(cardDetail({ id: 1, plugin: "github", requested_at: now - 3 * MIN }, now, plugins)).toBe("github · 3m ago");
    expect(cardDetail({ id: 1 }, now, plugins)).toBe("");
    // A background task's card says so first, so two cards for one file (the task's and the chat's own) read differently in the list.
    expect(cardDetail({ id: 2, plugin: "filesystem", requested_at: now - 3 * MIN, parent_trace_id: "t-parent", run_title: "Write child-note.txt" }, now, plugins))
      .toBe("Background · Write child-note.txt · filesystem · 3m ago");
    expect(cardDetail({ id: 3, plugin: "filesystem", requested_at: now - 3 * MIN, parent_trace_id: null, run_title: null }, now, plugins)).toBe("filesystem · 3m ago");
    // A chat's card names its chat, so the one just raised is told from one a chat left hours ago.
    expect(cardDetail({ id: 4, requested_at: now - 3 * MIN, session_id: "s1", chat_title: "clone itsdangerous" }, now, plugins)).toBe("In “clone itsdangerous” · 3m ago");
    expect(cardDetail({ id: 5, requested_at: now - 3 * MIN, session_id: "s1", chat_title: null }, now, plugins)).toBe("In a chat · 3m ago");
  });
});

describe("the connectors that wait on a token", () => {
  it("are those in state needs_secret, and not an install on its way or one that needs reconnecting", () => {
    const p = (name: string, state: string) => ({ name, title: name, state });
    expect(needsToken([p("a", "needs_secret"), p("b", "installed"), p("c", "needs_reconnect"), p("d", "installing")]).map((x) => x.name))
      .toEqual(["a"]);
  });
  it("wear the first letter of their name", () => {
    expect(letter(" home-assistant")).toBe("H");
  });
});

describe("the quiet line", () => {
  it("counts a call as having left when its recorded host is off the network, by the Activity chip's allowlist", () => {
    const hosts = ["api.github.com", "10.0.0.7", "172.20.1.1", "172.32.1.1", "ha.home.arpa", "nas.local", "nas", "134744072", "[::1]:8080", " ", "host.docker.internal"];
    expect(leftNetwork(hosts.map((host) => ({ host })))).toBe(4);
    expect(leftNetwork(undefined)).toBe(0);
    expect(leftNetwork([{}, { host: null }])).toBe(0);
  });
  it("says none left as nothing, because a call with no recorded host may still have left", () => {
    expect(leftLine(0, false)).toBeNull();
    expect(leftLine(0, true)).toBeNull();
    expect(leftLine(1, false)).toBe("1 call went out today");
    expect(leftLine(3, false)).toBe("3 calls went out today");
    expect(leftLine(3, true)).toBe("3+ calls went out today");
    expect(leftLine(1200, false)).toBe("1,200 calls went out today");
    /* The figure names where the calls went. */
    expect(leftLine(1, false, ["api.example.com"])).toBe("1 call went out today to api.example.com");
    expect(leftLine(3, false, ["a.example", "b.example", "c.example"])).toBe("3 calls went out today (3 sites)");
    expect(leftHosts([{ host: "a.example" }, { host: "a.example" }, { host: null }, { host: "b.example" }])).toEqual(["a.example", "b.example"]);
  });
  it("words the spend with the one cost rule and nothing of the cap on the line", () => {
    expect(spendLine(0.0213)).toBe("$0.02 spent");
    expect(spendLine(7.5)).toBe("$7.50 spent");
    expect(spendLine(0)).toBe("$0.00 spent");
    expect(spendLine(0.004)).toBe("<$0.01 spent");
    expect(spendLine(2)).toBe("$2.00 spent");
  });
  it("reads the cap from the settings only when it is a number", () => {
    const row = (value: unknown) => ({ settings: [{ key: "caps.metered_budget_usd_per_day", value }] });
    expect(capOf(row(5))).toBe(5);
    expect(capOf(row(0))).toBe(0);
    expect(capOf(row("5"))).toBeNull();
    expect(capOf(row(Number.NaN))).toBeNull();
    expect(capOf({ settings: [] })).toBeNull();
    expect(capOf(null)).toBeNull();
  });
  it("leaves out a fact whose read has not answered, and the left clause on a day with no calls or no log", () => {
    expect(quietFacts(null, null, null)).toEqual([]);
    expect(quietFacts({ total: 0 }, 0, 5).map((f) => f.text)).toEqual(["$0.00 spent"]);
    expect(quietFacts({ total: 4, note: "no log", lines: [{ host: "api.github.com" }] }, null, null).map((f) => f.text)).toEqual(["no log"]);
    expect(quietFacts({ total: 4, lines: [{ host: "api.github.com" }] }, null, null).map((f) => f.text))
      .toEqual(["1 call went out today to api.github.com"]);
    expect(quietFacts(null, Number.NaN, 5)).toEqual([]);
  });
  it("never says how many tool calls there were: that count held the product's own background reads, and sat beside a chat's 'Stayed here'", () => {
    const said = quietFacts({ total: 526, lines: Array.from({ length: 13 }, () => ({ host: "api.github.com" })) }, 0, 5);
    expect(said.map((f) => f.text)).toEqual(["13 calls went out today to api.github.com", "$0.00 spent"]);
    expect(said.map((f) => f.text).join(" ")).not.toMatch(/526|tool calls?|your network|of \$5/);
    expect(said[0]!.title).toMatch(/whole day/);
    expect(said[1]!.title).toBe("The day's limit is $5.00.");
    expect(quietFacts({ total: 0 }, 0, null)[0]!.title).toBeUndefined();
  });
  it("spells the log window as the days since local midnight, never zero", () => {
    const noon = new Date(2026, 10, 5, 12, 0).getTime();
    expect(sinceMidnight(noon)).toBe("0.500000");
    expect(sinceMidnight(midnight(noon))).toBe("0.000001");
  });
  it("words the memory changes the database counted", () => {
    const writes = (n: number) => ({ since: 0, changes: n });
    expect([null, writes(0), writes(1), writes(4), writes(1200)].map(changesLabel))
      .toEqual(["Memory changes", "No memory changes", "1 memory change", "4 memory changes", "1,200 memory changes"]);
  });
  it("calls the stack empty only when both lists answered and both are empty", () => {
    const plugin = { name: "files", title: "Files", state: "installed" };
    const space = { name: "work" } as never;
    expect(nothingConnected([], [])).toBe(true);
    expect(nothingConnected([plugin], [])).toBe(false);
    expect(nothingConnected([], [space])).toBe(false);
    expect(nothingConnected(null, [])).toBe(false);
    expect(nothingConnected([], null)).toBe(false);
  });
});

describe("the analyst's finding", () => {
  const found = (over: Record<string, unknown> = {}) => ({ id: 1, rule: "vault-actor", what: "w", tier: "critical", source: "A", page: null, ...over });
  const now = new Date(2026, 10, 5, 13, 0).getTime();

  it("titles a critical by its rule in a few words, and a rule it does not know as a critical finding", () => {
    expect(findingTitle("unknown-principal")).toBe("Analyst: a decision came from an unknown source");
    expect(findingTitle("chain-break")).toBe("Analyst: a log chain does not verify");
    expect(findingTitle("not-a-rule")).toBe("Analyst: a critical finding");
    expect(findingTitle("egress-outside-manifests")).toBe("Analyst: a critical finding");   // a rule retired since: a stored finding still reads
    expect(findingTitle("constructor")).toBe("Analyst: a critical finding");
    expect(findingTitle("__proto__")).toBe("Analyst: a critical finding");
  });
  it("keeps the rule criticals of a run that began in the night, and nothing of a run that has no end, none that began outside it or when the night is not known", () => {
    const night = { from_ms: now - 15 * 3_600_000, to_ms: now - 6 * 3_600_000 };
    const ran = (started: number, finished: number | null) => ({ state: "done", run: { started_ms: started, finished_ms: finished }, findings: [found(), found({ id: 2, tier: "warning" }), found({ id: 3, source: "B" }), found({ id: 4, tier: "note" })] }) as never;
    expect(criticalFindings(ran(night.from_ms + 1000, night.from_ms + 5000), night).map((f) => f.id)).toEqual([1]);
    expect(criticalFindings(ran(night.to_ms, night.to_ms + 600_000), night).map((f) => f.id)).toEqual([1]);
    expect(criticalFindings(ran(night.from_ms - 1000, night.from_ms + 5000), night)).toEqual([]);
    expect(criticalFindings(ran(night.to_ms + 1000, night.to_ms + 5000), night)).toEqual([]);
    expect(criticalFindings(ran(night.from_ms + 1000, null), night)).toEqual([]);
    expect(criticalFindings(ran(night.from_ms + 1000, night.from_ms + 5000), null)).toEqual([]);
    expect(criticalFindings(null, night)).toEqual([]);
  });
  it("words when it ran and what became of the push, saying nothing of a push it did not attempt", () => {
    const at = new Date(2026, 10, 5, 2, 31).getTime();
    expect(findingWhen(at, "sent", now)).toMatch(/^0?2:31.*· pushed to your phone$/);
    expect(findingWhen(at, "unset", now)).toMatch(/not pushed, no phone address is set$/);
    expect(findingWhen(at, "failed: timed out", now)).toMatch(/the push failed$/);
    for (const page of [null, "capped", "repeat", ""]) expect(findingWhen(at, page, now)).not.toMatch(/push/);
    expect(findingWhen(at - 24 * 3_600_000, null, now)).toMatch(/^Yesterday /);
  });
});

describe("a goal card's title", () => {
  it("is the chat's own words, as written", () => {
    expect(goalTitle("Fix backup retention")).toBe("Fix backup retention");
  });
  it("says a tool in words and a path as its file, so the card still says what the chat was about, and never prints a wire name or a path", () => {
    expect(goalTitle("Use read_text_file to read /mnt/docs/notes.md and tell me what it says")).toBe("Use read text file to read notes.md and tell me what it says");
    expect(goalTitle("Use mcp__filesystem__write_file to save the numbers")).toBe("Use write file to save the numbers");
    expect(goalTitle("list_allowed_directories")).toBe("List allowed directories");
    for (const title of ["mcp__github__search", "/mnt/docs/notes.md", "read_text_file /mnt/docs/a/b.txt"]) expect(goalTitle(title)).not.toMatch(/mcp__|\/mnt|_/);
  });
  it("falls back to A chat's request only when nothing readable is left", () => {
    expect(goalTitle("   ")).toBe("   ");
    expect(goalTitle("mcp__x__")).toBe("A chat's request");
  });
});

describe("the morning card's way in", () => {
  it("is Open, not Open brief", () => {
    expect(BRIEF.open).toBe("Open");
  });
});
