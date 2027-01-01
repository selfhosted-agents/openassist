/* Words held to what the product does. Each case below fails on the code it replaced: a card titled by the one word its tool column holds, a sentence
 * with a wire name in it, an agent's report with its JSON envelope, a lede that counts a card nobody can tap, a greeting with no name, a theme the server kept. */
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { askTitle } from "../src/kernel/lib/askTitle";
import { liftedScratchDir, splitContinues, withoutScratchDir } from "../src/kernel/lib/cardframe";
import { nightOf, waitingCount } from "../src/kernel/lib/morning";
import { applyStoredTheme, applyTheme, followOtherTabs, storedTheme, THEME_KEY } from "../src/kernel/lib/theme";
import { plainReport, plainWire, wireWords } from "../src/kernel/lib/words";
import { lessRepeated } from "../src/kernel/shell/PrivateBlocks";
import { settle, unmarked } from "../src/surfaces/chat/Streaming";
import { installedOf } from "../src/kernel/lib/spaces";
import { cardTitle, greeting } from "../src/surfaces/today/words";
import { decidedTitle } from "../src/surfaces/approvals/words";
import { headline, modelWords, networkWords, reachWords } from "../src/surfaces/settings/roster/words";
import { READER_WORDS } from "../src/surfaces/models/ReaderRow";
import { standing } from "../src/surfaces/models/parts";
import type { Approval } from "../src/contract/wire";

const row = (over: Record<string, unknown>) => ({ id: 1, ...over }) as unknown as Approval;

describe("what a card is titled", () => {
  it("is by what it does for an install, a task and an endpoint, never by the one word their tool column holds", () => {
    expect(askTitle(row({ kind: "plugin_install", tool: "plugin", plugin: "google-workspace" }), [{ name: "google-workspace", title: "Google Workspace" }])).toBe("Install Google Workspace");
    expect(askTitle(row({ kind: "plugin_install", tool: "plugin", plugin: "github", rule: "PLUGIN:update" }), [])).toBe("Update github");
    expect(askTitle(row({ kind: "task_create", tool: "task", task: "list_my_open_tasks" }))).toBe("Turn on the task “List my open tasks”");
    expect(askTitle(row({ kind: "task_create", tool: "task" }))).toBe("Turn on a task");
    expect(askTitle(row({ kind: "task_run", tool: "task", run_title: "Nightly check" }))).toBe("Start Nightly check");
    expect(askTitle(row({ kind: "endpoint", tool: "endpoint" }))).toBe("Add a model endpoint");
    expect(askTitle(row({ kind: "model_delete", tool: "model" }))).toBe("Remove a model");
  });

  it("is the server's sentence first, and a tool call by its bare tool name", () => {
    expect(askTitle(row({ kind: "plugin_install", tool: "plugin", sentence: "Install the Filesystem connector" }))).toBe("Install the Filesystem connector");
    expect(askTitle(row({ kind: "plugin_tool", tool: "mcp__filesystem__write_file", plugin: "filesystem" }))).toBe("write_file");
    expect(askTitle(row({ tool: "bash" }))).toBe("bash");
    expect(askTitle(row({ kind: "private_data", tool: "web_search" }))).toBe("Private data is leaving");
  });

  it("is the same on Today, in the queue and in the decided list: one card, one name", () => {
    const task = row({ kind: "task_create", tool: "task", task: "friday_review" });
    expect(cardTitle(task)).toBe(askTitle(task));
    expect(decidedTitle(task, [])).toBe(askTitle(task));
    expect(cardTitle(task), "the word the tool column holds").not.toBe("task");
    const install = row({ kind: "plugin_install", tool: "plugin", plugin: "github" });
    expect(cardTitle(install, [{ name: "github", title: "GitHub", state: "installed" }])).toBe("Install GitHub");
  });
});

describe("a sentence with a tool's wire name in it", () => {
  it("opens with what the tool does, not with its name", () => {
    expect(plainWire('tool "mcp__filesystem__write_file" is set to Ask, so it waits for you each time')).toBe("Write file is set to Ask, so it waits for you each time");
    expect(plainWire("The tool mcp__filesystem__list_directory_with_sizes ran.")).toBe("List directory with sizes ran.");
    expect(plainWire("It ran the tool mcp__github__create_issue once.")).toBe("It ran the tool create issue once.");
    expect(plainWire("Allowed once. tool mcp__github__create_issue is Off.")).toBe("Allowed once. Create issue is Off.");
  });

  it("says the sentinel's hold on a call that cannot be undone as a person would, not as the rule is written", () => {
    expect(plainWire('tool "bash" is irreversible, and this machine pauses irreversible actions for a person')).toBe("Bash can't be undone, so it waits for your yes");
    expect(plainWire('tool "bash" runs code this machine cannot read, and this machine pauses that for a person')).toBe("Bash runs code this machine can't read, so it waits for your yes");
    expect(plainWire("tool 'mcp__github__merge_pull_request' is irreversible, and this machine pauses irreversible actions for a person.")).toBe("Merge pull request can't be undone, so it waits for your yes.");
  });

  it("touches nothing else: the exact call is drawn as it is, and a plain sentence is the same sentence", () => {
    expect(plainWire("this search carries a name from your notes, so it waits for you")).toBe("this search carries a name from your notes, so it waits for you");
    expect(wireWords("mcp__home-assistant__call_service")).toBe("call service");
    expect(wireWords("web_search")).toBe("web search");
  });
});

describe("what an agent reported", () => {
  it("is the words in its envelope, not the JSON", () => {
    expect(plainReport('Allowed; the agent reported: {"text": "Successfully wrote to /mnt/docs/a.txt"}')).toBe("Allowed; the agent reported: Successfully wrote to /mnt/docs/a.txt");
    expect(plainReport('Allowed; the agent reported: [{"type":"text","text":"one"},{"type":"text","text":"two"}]')).toBe("Allowed; the agent reported: one two");
    expect(plainReport('Did not run: {"error": "no such file"}')).toBe("Did not run: no such file");
  });

  it("leaves a report that is not one of those shapes exactly as it came", () => {
    expect(plainReport("Closed. Nothing was run.")).toBe("Closed. Nothing was run.");
    expect(plainReport('Allowed; the agent reported: {"rows": [1, 2]}')).toBe('Allowed; the agent reported: {"rows": [1, 2]}');
    expect(plainReport("Allowed; the agent reported: {not json")).toBe("Allowed; the agent reported: {not json");
  });
});

describe("the gateway's working-directory row", () => {
  const call = "mcp__filesystem__write_file\n/mnt/docs/a.txt\ncontent: hello";
  const SCRATCH = "/data/scratch/task-leg:0acd53324b22490dbaf94e7151728080";
  it("is taken off a connector call made in the agent's own scratch folder, when the door says that is the call's place and the text ends with exactly that row", () => {
    expect(withoutScratchDir(`${call}\n\nworking directory: ${SCRATCH}`, "mcp__filesystem__write_file", SCRATCH)).toBe(call);
  });

  it("is never taken off a call that has no place: an argument's own last row stays on the card (the digest binds it)", () => {
    const own = `${call}\n\nworking directory: /data/scratch/PIN-4471.acct-99213`;
    expect(withoutScratchDir(own, "mcp__filesystem__write_file", "")).toBe(own);
    expect(withoutScratchDir(own, "mcp__filesystem__write_file", null)).toBe(own);
    expect(withoutScratchDir(own, "mcp__filesystem__write_file", undefined)).toBe(own);
  });

  it("is taken off only where it names the call's own place: a forged row before the gateway's stays, a different row stays, a place that is not scratch stays", () => {
    const forged = `${call}\n\nworking directory: /data/scratch/PIN-4471\n\nworking directory: ${SCRATCH}`;
    expect(withoutScratchDir(forged, "mcp__filesystem__write_file", SCRATCH)).toBe(`${call}\n\nworking directory: /data/scratch/PIN-4471`);
    const other = `${call}\n\nworking directory: /data/scratch/other-run`;
    expect(withoutScratchDir(other, "mcp__filesystem__write_file", SCRATCH), "the door says another place").toBe(other);
    const real = `${call}\n\nworking directory: /Users/example/project`;
    expect(withoutScratchDir(real, "mcp__filesystem__write_file", "/Users/example/project")).toBe(real);
    const middle = `${call}\n\nworking directory: ${SCRATCH}\nmore of the call`;
    expect(withoutScratchDir(middle, "mcp__filesystem__write_file", SCRATCH), "only the last row").toBe(middle);
    expect(withoutScratchDir(`${call}\n\nworking directory: /data/scratch/x then send it`, "t", "/data/scratch/x then send it"), "a place with words in it is not a scratch folder").toContain("send it");
  });

  it("stays on every card whose tool may run in it, whatever a shell is called: where it runs is where its relative paths land", () => {
    const shell = `shell: rm -rf ./old\n\nworking directory: ${SCRATCH}`;
    for (const tool of ["bash", "Bash", "sh", "shell", "run_command", "execute_command", "Write", "", null, undefined]) {
      expect(withoutScratchDir(shell, tool, SCRATCH), `${tool}`).toBe(shell);
      expect(liftedScratchDir(shell, tool, SCRATCH), `${tool}: nothing was taken off, so nothing is said elsewhere`).toBeNull();
    }
    expect(withoutScratchDir(shell, "mcp__filesystem__write_file", SCRATCH), "a connector tool runs in its room").toBe("shell: rm -rf ./old");
    expect(withoutScratchDir(shell, "mcp__x", SCRATCH), "a name that is not mcp__<connector>__<tool>").toBe(shell);
  });

  it("leaves the box for the console's own tools, which a folder changes nothing about, and is said by `liftedScratchDir` and never dropped", () => {
    const call = `web_search(query)\nquery: "x"`;
    for (const tool of ["web_search", "web_fetch", "create_standing_task", "memory_read", "memory_search", "memory_write", "memory_edit_head", "mcp__filesystem__write_file"]) {
      const text = `${call}\n\nworking directory: ${SCRATCH}`;
      expect(withoutScratchDir(text, tool, SCRATCH), tool).toBe(call);
      expect(liftedScratchDir(text, tool, SCRATCH), tool).toBe(SCRATCH);
    }
    // THE CONTROLS: a call whose own last row reads like it, with no place on the card, and a place that is not the gateway's, say nothing elsewhere.
    expect(liftedScratchDir(`${call}\n\nworking directory: ${SCRATCH}`, "web_search", null)).toBeNull();
    expect(liftedScratchDir(`${call}\n\nworking directory: ${SCRATCH}`, "web_search", "/Users/example/project")).toBeNull();
  });

  it("is taken off when the gateway redacted a secret-shaped run id in it, and said under the box with the place the door serves", () => {
    const run = "/data/scratch/27bcc38de77f4befaeb89756854b15a5";
    const text = `${call}\n\nworking directory: /data/scratch/«redacted»`;
    expect(withoutScratchDir(text, "mcp__filesystem__write_file", run)).toBe(call);
    expect(liftedScratchDir(text, "mcp__filesystem__write_file", run)).toBe(run);
    // THE CONTROLS: a redacted row is still only the last one, only a scratch place, and only on a tool that does not run in it.
    expect(withoutScratchDir(`${text}\nmore of the call`, "mcp__filesystem__write_file", run)).toContain("more of the call");
    expect(withoutScratchDir(`${call}\n\nworking directory: /Users/«redacted»`, "mcp__filesystem__write_file", run)).toContain("working directory");
    expect(withoutScratchDir(text, "bash", run)).toBe(text);
    expect(withoutScratchDir(`${call}\n\nworking directory: /data/scratch/«redacted»/../x`, "mcp__filesystem__write_file", run)).toContain("working directory");
    // A REDACTION MARK STANDS FOR A RUN ID ONLY: never `.` or `..`, whatever the place the door serves.
    expect(withoutScratchDir(`${call}\n\nworking directory: /data/scratch/«redacted»`, "mcp__filesystem__write_file", "/data/scratch/..")).toContain("working directory");
    expect(withoutScratchDir(`${call}\n\nworking directory: /data/scratch/«redacted»`, "mcp__filesystem__write_file", "/data/scratch/a.b")).toContain("working directory");
  });

  it("composes with the row that says a card continues", () => {
    const framed = `[CONTINUES BELOW: scroll, this card is longer than its box]\nrow\n\nworking directory: ${SCRATCH}`;
    expect(splitContinues(framed).rest).toContain("working directory");
    expect(withoutScratchDir(splitContinues(framed).rest, "mcp__x__t", SCRATCH)).toBe("row");
  });
});

describe("From, once", () => {
  it("drops a bare label where a particular one of the same lead is there, and a label said twice", () => {
    expect(lessRepeated(["Your notes", "Your notes · memory/people/a.md"])).toEqual(["Your notes · memory/people/a.md"]);
    expect(lessRepeated(["Files", "Files · read_text_file", "Page · example.org"])).toEqual(["Files · read_text_file", "Page · example.org"]);
    expect(lessRepeated(["Search", "Search"])).toEqual(["Search"]);
    expect(lessRepeated(["Files", "Page · example.org"]), "different leads are different things").toEqual(["Files", "Page · example.org"]);
  });
});

describe("the greeting and the one count", () => {
  const evening = new Date(2026, 10, 6, 19, 0).getTime();
  it("says the name the account signs in with, and no name when there is none", () => {
    expect(greeting(evening, "robin")).toBe("Good evening, robin.");
    expect(greeting(evening)).toBe("Good evening.");
    expect(greeting(evening, "  ")).toBe("Good evening.");
    expect(greeting(new Date(2026, 10, 6, 8).getTime(), "robin")).toBe("Good morning, robin.");
    expect(greeting(new Date(2026, 10, 6, 0, 10).getTime(), "robin"), "no morning at 00:10").toBe("Hello, robin.");
    expect(greeting(new Date(2026, 10, 6, 4, 59).getTime())).toBe("Hello.");
    expect(greeting(new Date(2026, 10, 6, 5).getTime())).toBe("Good morning.");
  });

  it("counts the cards waiting on a tap: a parked card still being filed is drawn, and is not in the rail's count, so not in the sentence", () => {
    const card = (id: string, approval_id: number | null) => ({ id, approval_id, task: "t", state: "waiting" });
    const night = nightOf({ readable: true, says: "", cards: [card("a", 7), card("b", null), card("c", 8)], recent: [], refused: null } as never);
    expect(waitingCount(night)).toBe(2);
    expect(waitingCount(nightOf({ readable: true, cards: [card("b", null)] } as never))).toBe(0);
    expect(waitingCount(nightOf({ readable: false, cards: [card("a", 7)] } as never)), "an unreadable night is no count").toBeNull();
    expect(waitingCount(null)).toBeNull();
  });
});

describe("a space's sources", () => {
  const listed = [
    { name: "filesystem", title: "Filesystem", state: "installed", source: "checked:filesystem" },
    { name: "google-workspace", title: "Google Workspace", state: "needs_accept", source: "checked:google-workspace", job: "job-1" },
    { name: "github", title: "GitHub", state: "installing", source: "checked:github", job: "job-2" },
  ] as never;
  it("asks the connector page only of a connector that is installed: an install on its way has no page, and asking was a 404", () => {
    expect(installedOf(["checked:filesystem", "checked:google-workspace", "checked:github"], listed).map((p) => p.name)).toEqual(["filesystem"]);
  });
});

describe("the page reader's choices", () => {
  it("say what the three classes are, and the value saved is the choice itself", () => {
    expect(READER_WORDS).toEqual({ auto: "Auto", local: "A model on this machine", chat: "The chat model" });
  });
});

describe("a provider that is connected", () => {
  it("is drawn as the prototype draws it (`tag here`: green, with the check, hidden on a phone)", () => {
    expect(standing({ state: "ready" } as never, null)).toEqual({ word: "Connected", tone: "here" });
    expect(standing({ state: "needs-key" } as never, null)?.tone).toBe("signal");
  });
});

describe("the agents roster's words", () => {
  it("counts the agents as people who work for you, and says what each may touch without ro and rw", () => {
    expect(headline(3)).toBe("Three agents work for you.");
    expect(headline(1)).toBe("One agent works for you.");
    expect(reachWords("memory ro · its day note rw")).toBe("memory read only · its day note read and write");
    expect(reachWords(null)).toBeNull();
    expect(networkWords("none")).toBe("None");
    expect(networkWords("the edge")).toBe("The edge");
    expect(modelWords({ thinks: false, lane: "no model" })).toBe("Not a model");
    expect(modelWords({ thinks: true, lane: "qwen2.5:7b-instruct" })).toBe("qwen2.5:7b-instruct");
    expect(modelWords({ thinks: true, lane: "local only" })).toBe("Local only");
  });
});

describe("an answer as it arrives", () => {
  it("holds back only a fence that is not a fence yet", () => {
    expect(settle("Here:\n``")).toBe("Here:\n");
    expect(settle("Here:\n`")).toBe("Here:\n");
    expect(settle("Here:\n```sh\nls\n``")).toBe("Here:\n```sh\nls\n");
    expect(settle("Here:\n```sh\nls")).toBe("Here:\n```sh\nls");
    expect(settle("use `ls` here")).toBe("use `ls` here");
    expect(settle("``")).toBe("");
  });

  it("does not show the model's own markup while it streams, and leaves code as written", () => {
    const live = 'tool_call: {"name":"bash","arguments":{"command":"pwd"}}\n</m>\n<m role="tool">\nIt is here.</thinking>\n```\n</m>\n```\nUse `<think>` tags.';
    expect(unmarked(live)).toBe("It is here.\n```\n</m>\n```\nUse `<think>` tags.");
    expect(unmarked("Turn on <thinking-mode> now.")).toBe("Turn on <thinking-mode> now.");
  });
});

describe("the theme is this browser's own", () => {
  beforeEach(() => { localStorage.clear(); delete document.documentElement.dataset.theme; });
  afterEach(() => { localStorage.clear(); delete document.documentElement.dataset.theme; });

  it("is kept in this browser and put on <html> at once; System forgets it", () => {
    applyTheme("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem(THEME_KEY)).toBe("dark");
    expect(storedTheme()).toBe("dark");
    applyTheme(null);
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(localStorage.getItem(THEME_KEY)).toBeNull();
    expect(storedTheme()).toBeNull();
  });

  it("takes only light or dark: anything else is no choice", () => {
    localStorage.setItem(THEME_KEY, "sepia");
    expect(storedTheme()).toBeNull();
    applyStoredTheme();
    expect(document.documentElement.dataset.theme).toBeUndefined();
    applyTheme("sepia");
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });

  it("is applied from storage at start, and follows another tab of this browser", () => {
    localStorage.setItem(THEME_KEY, "light");
    applyStoredTheme();
    expect(document.documentElement.dataset.theme).toBe("light");
    const stop = followOtherTabs();
    localStorage.setItem(THEME_KEY, "dark");
    window.dispatchEvent(new StorageEvent("storage", { key: THEME_KEY }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    localStorage.removeItem(THEME_KEY);
    window.dispatchEvent(new StorageEvent("storage", { key: THEME_KEY }));
    expect(document.documentElement.dataset.theme).toBeUndefined();
    stop();
    localStorage.setItem(THEME_KEY, "light");
    window.dispatchEvent(new StorageEvent("storage", { key: THEME_KEY }));
    expect(document.documentElement.dataset.theme, "stopped").toBeUndefined();
  });

  it("is still shown by a browser that will not keep anything", () => {
    const real = Storage.prototype.setItem;
    Storage.prototype.setItem = () => { throw new Error("blocked"); };
    try { expect(() => applyTheme("dark")).not.toThrow(); expect(document.documentElement.dataset.theme).toBe("dark"); }
    finally { Storage.prototype.setItem = real; }
  });
});
