/* Cards that read wrong, in the component that draws each: a morning card with a wire name in its why line, a mid-word break, the gateway's scratch
 * folder and an agent's JSON in its report, and a dimmed Allow with the reason in a tooltip; a private-data card whose exact call was squeezed to a sliver and whose From
 * said one thing twice. jsdom lays nothing out, so the layout cases hold the classes that do it and the measured ones set the metrics a browser would report. */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useRef, useState } from "react";
import { CONTINUES_WORDS, COVERED_TITLE, COVERED_WORDS, UNSEEN_WORDS, useBoxSeen, type BoxSeen } from "../src/kernel/lib/boxseen";
import { DecidedCard, MorningCard } from "../src/kernel/ui/MorningCard";
import { ApprovalCard } from "../src/kernel/shell/ApprovalCard";
import { MORNING } from "../src/kernel/lib/morning";
import { dropHolds, setHoldMs, undoHold } from "../src/kernel/lib/decidehold";
import { Page } from "../src/kernel/ui/kit";
import { EARLIER_TABS, MORE_TABS, ScrollNav } from "../src/kernel/ui/ScrollNav";
import { SubNav } from "../src/kernel/ui/SubNav";
import { Streaming } from "../src/surfaces/chat/Streaming";
import { Tabs } from "../src/surfaces/spaces/Tabs";
import { ApiError } from "../src/kernel/lib/api";
import type { Approval } from "../src/kernel/lib/approvaltypes";
import { errorText, failedAs, notSaved, saidOf } from "../src/kernel/ui/feedback";
import { PASSWORD_ASKS, PasswordStep } from "../src/kernel/ui/PasswordStep";
import PresenceSheet from "../src/kernel/ui/PresenceSheet";
import { noticesOf, SystemNotices } from "../src/surfaces/chat/SystemNotice";
import served from "./fixtures/wire/ask-act-cards.json";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const SCRATCH = "\n\nworking directory: /data/scratch/task-leg:c7a7365daaff40d78a6b965d00da9761";
const NOW = Date.now();
const PARK = (over: Record<string, unknown> = {}) => ({
  id: "park-1", approval_id: 28, task: "use_the_filesystem_write_file_tool", run_trace: "t1", plugin: "filesystem", tool: "write_file", wire_tool: "mcp__filesystem__write_file",
  action: `/mnt/docs/a.txt\ncontent: parked${SCRATCH}`, why: 'tool "mcp__filesystem__write_file" is set to Ask, so it waits for you each time', rule: "irreversible-needs-approval",
  sources: [], read_something: false, parked_ms: NOW - 60_000, expires_ms: NOW + 3_600_000, age_ms: 60_000, state: "waiting", off_now: false, runnable: true, report: null, ...over,
}) as never;
const ROW = { id: 28, content_sha256: "a".repeat(64), preview_verified: true, preview: { cwd: "/data/scratch/task-leg:c7a7365daaff40d78a6b965d00da9761" } } as never;
const PLUGINS = [{ name: "filesystem", title: "Filesystem" }];

beforeEach(() => { mocks.api.mockReset(); });
afterEach(() => { cleanup(); delete (HTMLElement.prototype as unknown as Record<string, unknown>).getBoundingClientRect; });

function morning(card = PARK(), row: unknown = ROW) {
  return render(<MemoryRouter><MorningCard card={card} row={row as never} plugins={PLUGINS} now={NOW} onTapped={() => {}} /></MemoryRouter>);
}

describe("a morning card", () => {
  it("says why it asked without the tool's wire name, and shows the call without the agent's scratch folder", () => {
    morning();
    expect(screen.getByTestId("morning-why").textContent).toBe("Write file is set to Ask, so it waits for you each time");
    const call = screen.getByTestId("morning-action");
    expect(call.textContent).toBe("/mnt/docs/a.txt\ncontent: parked");
    expect(call.textContent).not.toContain("working directory");
  });

  it("keeps the working-directory row while the card has no row of its own to say what the call's place is (a card still being filed)", () => {
    morning(PARK({ approval_id: null }), null);
    expect(screen.getByTestId("morning-action").textContent).toContain("working directory: /data/scratch/");
  });

  it("does not break a word anywhere: a folder or a name breaks where it has a hyphen or a slash first", () => {
    morning();
    const classes = screen.getByTestId("morning-action").className;
    expect(classes).not.toContain("break-all");
    expect(classes).toContain("[overflow-wrap:anywhere]");
  });

  it("says in words, under the call, why Allow is off, where a phone with no hover reads it", () => {
    morning(PARK({ approval_id: null }), null);
    expect(screen.getByTestId("morning-whynot").textContent).toBe(MORNING.noRow);
    const allow = screen.getByRole("button", { name: "Allow once" }) as HTMLButtonElement;
    expect(allow.disabled).toBe(true);
    expect(allow.title).toBe(MORNING.noRow);
  });

  /* A box a browser would report as holding more than it shows: 400px of call in a 128px box, the reader at its top. */
  const overflowing = () => {
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get() { return this.getAttribute("data-testid") === "morning-action" ? 400 : 0; } });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get() { return this.getAttribute("data-testid") === "morning-action" ? 128 : 0; } });
  };
  const fitting = () => {
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientHeight;
  };

  it("holds Allow back when the call holds more than its box shows, and says to scroll it to the end", () => {
    overflowing();
    try {
      morning();
      expect(screen.getByTestId("morning-continues").textContent).toBe(CONTINUES_WORDS);
      expect((screen.getByRole("button", { name: "Allow once" }) as HTMLButtonElement).disabled).toBe(true);
    } finally { fitting(); }
  });

  it("has no gate on a call that fits its box, even one that sits below the fold of the page: all of it is on the card", () => {
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      const t = this.getAttribute("data-testid");
      return { top: t === "morning-action" ? 900 : 0, bottom: t === "morning-action" ? 960 : 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;
    };
    morning();
    expect(screen.queryByTestId("morning-whynot")).toBeNull();
    expect(screen.queryByTestId("morning-continues")).toBeNull();
    expect((screen.getByRole("button", { name: "Allow once" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("says nothing under the call when Allow is on, and the off-now words only once", () => {
    morning();
    expect(screen.queryByTestId("morning-whynot")).toBeNull();
    cleanup();
    morning(PARK({ off_now: true }));
    expect(screen.queryByTestId("morning-whynot")).toBeNull();
    expect(screen.getAllByText(MORNING.offNow)).toHaveLength(1);
  });

  it("says what the step reported in words, not in the JSON it came in", () => {
    morning(PARK({ report: 'Did not run: {"error": "no such file /mnt/docs/a.txt"}' }));
    expect(screen.getByTestId("morning-report").textContent).toBe("Did not run: no such file /mnt/docs/a.txt");
  });

  it("is a decided card that says what the agent said, not its JSON envelope", () => {
    render(<MemoryRouter><DecidedCard now={NOW} plugins={PLUGINS} item={{ approval_id: 28, run_trace: "t1", plugin: "filesystem", tool: "write_file", state: "allowed", decided_ms: NOW - 1000,
      says: 'Allowed; the agent reported: {"text": "Successfully wrote to /mnt/docs/a.txt"}', action: `/mnt/docs/a.txt${SCRATCH}` } as never} /></MemoryRouter>);
    expect(screen.getByTestId("morning-said").textContent).toBe("Allowed; the agent reported: Successfully wrote to /mnt/docs/a.txt");
    expect(screen.getByTestId("morning-action").textContent, "a decided card has no place to compare with, so nothing is hidden").toBe(`/mnt/docs/a.txt${SCRATCH}`);
  });
});

describe("a decided card whose step failed", () => {
  const FAILED = { approval_id: 28, run_trace: "t1", plugin: "filesystem", tool: "write_file", state: "failed", decided_ms: NOW - 1000, action: "/workspace/parity-park.txt",
    says: "Allowed, but it failed: write_file reported a failure: Error: Access denied - path outside allowed directories: /workspace/parity-park.txt not in /mnt" } as never;

  it("is tagged Failed, not Allowed, and says in words that it was allowed and then failed", () => {
    render(<MemoryRouter><DecidedCard now={NOW} plugins={PLUGINS} item={FAILED} /></MemoryRouter>);
    expect(screen.getByText(MORNING.tag.failed, { selector: "span, b, i, em" })).toBeTruthy();
    expect(screen.queryByText("Allowed")).toBeNull();
    const said = screen.getByTestId("morning-said");
    expect(said.textContent).toBe("You allowed this once, but it failed: /workspace/parity-park.txt is outside the folders this connector can reach.");
    expect(said.className, "the failure is --stop").toContain("text-stop");
    expect(said.textContent).not.toMatch(/reported a failure|Error:|not in \/mnt/);
  });

  it("keeps an unknown failure in the tool's own words after the plain lead", () => {
    render(<MemoryRouter><DecidedCard now={NOW} plugins={PLUGINS} item={{ ...(FAILED as object), says: "Allowed, but it failed: create_issue reported a failure: Error: Not Found" } as never} /></MemoryRouter>);
    expect(screen.getByTestId("morning-said").textContent).toBe("You allowed this once, but it failed: Not Found");
  });
});

let ids = 800;
const PRIVATE = (over: Record<string, unknown> = {}) => ({
  id: ++ids, trace_id: `t-c8b-${ids}`, ns: "work", tool: "web_search", kind: "private_data", rule: "private-data", reason: "held", requested_at: Date.now(),
  input_digest: "web_search(query)", risk: "leaves-box", actionable: true, decided_at: null, decision: null, content_sha256: "e".repeat(64), preview_verified: true, scopes: ["once", "mark"],
  preview: { kind: "tool_call", tool: "web_search", action: `web_search(query)\nquery: "Thaddeus Bluefinch neighbour"${SCRATCH}`, cwd: SCRATCH.replace("\n\nworking directory: ", ""),
    private: { match: { class: "read", source: "memory", would: "need_approval", masked: "a name" }, leaves: ["A name from your notes"], sources: ["memory_read memory/people/thaddeus-bluefinch.md"], host: "html.duckduckgo.com" } },
  ...over,
}) as never;

function card(row: never, flat = false) {
  return render(<MemoryRouter><ApprovalCard row={row} flat={flat} plugins={[]} /></MemoryRouter>);
}

describe("a private-data card", () => {
  it("names where the words came from once: 'Your notes' and the note's own line said one thing twice", () => {
    card(PRIVATE());
    expect(screen.getByTestId("private-from").textContent).toBe("FromYour notes · memory/people/thaddeus-bluefinch.md");
  });

  it("never gives up its exact call to make room: the box keeps its height and the body of the card is what scrolls, under a head and over the verbs", () => {
    card(PRIVATE());
    const box = screen.getByTestId("approval-action");
    expect(box.className).toContain("shrink-0");
    expect(box.className).not.toMatch(/flex-\[1_1_auto\]|shrink(?!-0)/);
    expect(box.className).toContain("max-h-[12.5rem]");
    const body = screen.getByTestId("approval-body");
    expect(body.className).toContain("overflow-y-auto");
    expect(body.contains(box)).toBe(true);
    expect(body.contains(screen.getByTestId("approval-verbs")), "the verbs are the foot, outside the scroller").toBe(false);
  });

  it("hides nothing the digest binds: with no place on the card, a call's own last row that reads like the gateway's stays", () => {
    card(PRIVATE({ preview: { kind: "tool_call", tool: "web_search", action: `web_search(query)\nquery: "x"${SCRATCH}`, private: null } }));
    expect(screen.getByTestId("approval-action").textContent).toContain("working directory: /data/scratch/task-leg");
  });

  it("shows a connector tool's call without the scratch folder row, and the reason without the wire name", () => {
    card(PRIVATE({ tool: "mcp__github__create_issue", plugin: "github", reason: 'tool "mcp__github__create_issue" is set to Ask',
      preview: { ...(PRIVATE() as unknown as { preview: object }).preview, tool: "mcp__github__create_issue" } }));
    expect(screen.getByTestId("approval-action").textContent).toBe('web_search(query)\nquery: "Thaddeus Bluefinch neighbour"');
    expect(screen.getByTestId("approval-reason").textContent).toBe("Create issue is set to Ask");
  });

  it("takes the row off a console tool's box too (web_search here), which the folder changes nothing about, and keeps the folder one tap away, since the fingerprint binds it", () => {
    card(PRIVATE());
    expect(screen.getByTestId("approval-action").textContent).toBe('web_search(query)\nquery: "Thaddeus Bluefinch neighbour"');
    const fold = screen.getByTestId("working-folder");
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByTestId("working-folder-path").textContent).toBe("/data/scratch/task-leg:c7a7365daaff40d78a6b965d00da9761");
    fireEvent.click(fold);
    expect(fold.getAttribute("aria-expanded")).toBe("true");
  });

  it("keeps the folder available on a connector tool's card too, instead of dropping it", () => {
    card(PRIVATE({ tool: "mcp__github__create_issue", plugin: "github", reason: "held",
      preview: { ...(PRIVATE() as unknown as { preview: object }).preview, tool: "mcp__github__create_issue" } }));
    expect(screen.getByTestId("approval-action").textContent).not.toContain("working directory");
    expect(screen.getByTestId("working-folder-path").textContent).toContain("/data/scratch/task-leg:");
  });

  it("draws no folder where the box still says it: a shell's card, or a card with no place of its own", () => {
    card(PRIVATE({ tool: "bash", kind: "other", rule: "irreversible-needs-approval", preview: { kind: "tool_call", tool: "bash", action: `shell: rm -rf ./old${SCRATCH}`, cwd: SCRATCH.replace("\n\nworking directory: ", "") } }));
    expect(screen.queryByTestId("working-folder")).toBeNull();
    cleanup();
    card(PRIVATE({ preview: { kind: "tool_call", tool: "web_search", action: `web_search(query)\nquery: "x"${SCRATCH}`, private: null } }));
    expect(screen.queryByTestId("working-folder")).toBeNull();
  });

  it("keeps the working-directory row on a shell command's card, where the command runs being part of what is allowed", () => {
    card(PRIVATE({ tool: "bash", kind: "other", rule: "irreversible-needs-approval", preview: { kind: "tool_call", tool: "bash", action: `shell: rm -rf ./old${SCRATCH}` } }));
    expect(screen.getByTestId("approval-action").textContent).toContain("working directory: /data/scratch/");
  });

  it("says in the foot, where Allow is, why it is dimmed when part of the call is out of sight, and Allow waits until it is read", () => {
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      const t = this.getAttribute("data-testid");
      return { top: t === "approval-verbs" ? 600 : 0, bottom: t === "approval-action" ? 700 : 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;
    };
    card(PRIVATE());
    const note = screen.getByTestId("approval-covered");
    expect(note.textContent).toBe(COVERED_WORDS);
    expect(within(screen.getByTestId("approval-verbs")).getByTestId("approval-covered")).toBe(note);
    expect((screen.getByRole("button", { name: /^Allow once/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: /^Don't allow/ }) as HTMLButtonElement).disabled, "a card can always be denied").toBe(false);
    expect(screen.getByTestId("approval-body").getAttribute("tabindex"), "the part that scrolls can be reached by key").toBe("0");
  });

  it("never says 'longer than its box' of a box that does not scroll: the tooltip on a dimmed Allow is the out-of-sight words", () => {
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      const t = this.getAttribute("data-testid");
      return { top: t === "approval-verbs" ? 600 : 0, bottom: t === "approval-action" ? 700 : 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;
    };
    card(PRIVATE());
    const allow = screen.getByRole("button", { name: /^Allow once/ }) as HTMLButtonElement;
    expect(allow.disabled).toBe(true);
    expect(allow.title).toBe(COVERED_TITLE);
    expect(allow.title).not.toContain("longer than its box");
    expect(screen.queryByTestId("approval-continues"), "and the foot does not say it either").toBeNull();
  });

  it("keeps 'longer than its box' for a box that is", () => {
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get() { return this.getAttribute("data-testid") === "approval-action" ? 620 : 0; } });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get() { return this.getAttribute("data-testid") === "approval-action" ? 200 : 0; } });
    try {
      card(PRIVATE());
      const allow = screen.getByRole("button", { name: /^Allow once/ }) as HTMLButtonElement;
      expect(allow.disabled).toBe(true);
      expect(allow.title).toBe(UNSEEN_WORDS);
      expect(screen.getByTestId("approval-continues").textContent).toBe(CONTINUES_WORDS);
    } finally {
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientHeight;
    }
  });

  it("says nothing of it when the call is in sight", () => {
    card(PRIVATE());
    expect(screen.queryByTestId("approval-covered")).toBeNull();
    expect((screen.getByRole("button", { name: /^Allow once/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("keeps its Never-Always line in the verbs row on a wide screen, so the foot is one row and the call has the room", () => {
    card(PRIVATE());
    expect(screen.getByTestId("private-never-always").className).toContain("flex-1");
    expect(screen.getByTestId("private-never-always").className).not.toMatch(/(^|\s)basis-full/);
  });
});

describe("a card for something that is not a call", () => {
  const INSTALL = { id: ++ids, kind: "plugin_install", tool: "plugin", plugin: "google-workspace", rule: "PLUGIN:install", requested_at: Date.now(), input_digest: "Install Google Workspace",
    preview: { kind: "grant", tool: "plugin", action: "Install Google Workspace" }, actionable: true, decided_at: null, decision: null, content_sha256: "f".repeat(64), preview_verified: true } as never;
  const TASK = { id: ++ids, kind: "task_create", tool: "task", task: "list_my_open_tasks", rule: "TASK:create", requested_at: Date.now(), input_digest: "Turn on the standing task",
    preview: { kind: "grant", tool: "task", action: "Turn on the standing task 'list_my_open_tasks'?" }, actionable: true, decided_at: null, decision: null, content_sha256: "9".repeat(64), preview_verified: true, scopes: ["once"] } as never;

  it("is titled by what it asks, not by the word its tool column holds", () => {
    card(TASK);
    expect(screen.getByRole("heading", { name: /Turn on the task/ }).textContent).toBe("Turn on the task “List my open tasks”");
    expect(screen.queryByRole("heading", { name: "task" })).toBeNull();
    cleanup();
    render(<MemoryRouter><ApprovalCard row={INSTALL} plugins={[{ name: "google-workspace", title: "Google Workspace" }]} /></MemoryRouter>);
    expect(screen.getByTestId("approval-install").textContent).not.toBe("plugin");
  });
});

describe("a tap on a card that is covered", () => {
  it("does not decide it (Allow is disabled), and Deny does", async () => {
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      const t = this.getAttribute("data-testid");
      return { top: t === "approval-verbs" ? 600 : 0, bottom: t === "approval-action" ? 700 : 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;
    };
    mocks.api.mockResolvedValue({});
    card(PRIVATE());
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Allow once/ })); });
    expect(mocks.api.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method === "POST")).toEqual([]);
  });
});

describe("a card that draws its box again is not read on the strength of the last one", () => {
  const covered = () => {
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      const t = this.getAttribute("data-testid");
      if (!this.isConnected) return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;   // a browser measures a detached element at nothing
      return { top: t === "approval-verbs" ? 600 : 0, bottom: t === "approval-action" ? 700 : 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON() {} } as DOMRect;
    };
  };
  const allow = () => screen.getByRole("button", { name: /^Allow once/ }) as HTMLButtonElement;
  afterEach(() => { dropHolds(); setHoldMs(4000); });

  it("Deny then Undo: the new box was never shown, so Allow stays off (the held view unmounts the box, and a detached one measured at no height was 'seen')", async () => {
    covered();
    setHoldMs(60_000);
    card(PRIVATE());
    expect(allow().disabled).toBe(true);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ })); });
    expect(screen.getByTestId("approval-record"), "the card is a record line while the tap is held").toBeTruthy();
    await act(async () => { window.dispatchEvent(new Event("scroll")); });     // anything that measures while the box is gone
    await act(async () => { undoHold(); });
    expect(allow().disabled, "Allow is off for a call that was never shown").toBe(true);
    expect(screen.getByTestId("approval-covered")).toBeTruthy();
  });

  it("a Deny that did not land: the card comes back with its verbs, and Allow is still off for a call never shown", async () => {
    covered();
    setHoldMs(0);
    mocks.api.mockRejectedValue(new Error("the door is down"));
    card(PRIVATE());
    expect(allow().disabled).toBe(true);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Don't allow/ })); });
    await screen.findByRole("alert");
    await act(async () => { window.dispatchEvent(new Event("scroll")); });
    expect(allow().disabled).toBe(true);
  });

  it("a morning card after a tap is held keeps its box and its answer: the box is the same element, still not read", async () => {
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get() { return this.getAttribute("data-testid") === "morning-action" ? 400 : 0; } });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get() { return this.getAttribute("data-testid") === "morning-action" ? 128 : 0; } });
    try {
      setHoldMs(60_000);
      mocks.api.mockResolvedValue({});
      morning();
      expect((screen.getByRole("button", { name: "Allow once" }) as HTMLButtonElement).disabled).toBe(true);
      await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Deny" })); });
      await act(async () => { undoHold(); });
      expect((screen.getByRole("button", { name: "Allow once" }) as HTMLButtonElement).disabled).toBe(true);
      expect(screen.getByTestId("morning-continues").textContent).toBe(CONTINUES_WORDS);
    } finally {
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
      delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientHeight;
    }
  });

});

describe("the card's layout", () => {
  beforeEach(() => mocks.api.mockReset());

  describe("a page's head", () => {
    it("asks for a width for its title, so actions that do not fit beside it wrap under it (the name was one letter a line beside two buttons at 390)", () => {
      const { container } = render(<MemoryRouter><Page title="Homelab" lead={<span>icon</span>} actions={<button type="button">Customize</button>}>x</Page></MemoryRouter>);
      const header = container.querySelector("header")!;
      expect(header.className).toContain("flex-wrap");
      expect(header.firstElementChild!.className, "the block holding the title").toContain("flex-[1_1_16rem]");
      expect(header.firstElementChild!.className).not.toMatch(/(^|\s)flex-1(\s|$)/);
    });

    it("does the same for a head with no mark before the title", () => {
      const { container } = render(<MemoryRouter><Page title="Models" actions={<button type="button">Export</button>}>x</Page></MemoryRouter>);
      expect(container.querySelector("header")!.firstElementChild!.className).toContain("flex-[1_1_16rem]");
    });
  });

  /** The metrics a browser reports for a strip wider than its box: `clientWidth` 300 of `scrollWidth` 520, and each tab's place in it. */
  function strip(metrics: { scrollWidth: number; clientWidth: number }) {
    Object.defineProperty(HTMLElement.prototype, "scrollWidth", { configurable: true, get: () => metrics.scrollWidth });
    Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => metrics.clientWidth });
  }
  afterEach(() => {
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollWidth;
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientWidth;
  });

  const ITEMS = [
    { id: "stored", label: "Stored", to: "/memory" }, { id: "held", label: "Held", to: "/memory/held" }, { id: "persona", label: "Persona", to: "/memory/persona" },
    { id: "import", label: "Import", to: "/memory/import" }];

  describe("a row of tabs wider than the screen", () => {
    it("says which edge has more tabs, so 'Persona' off the edge is not a tab nobody knows is there", () => {
      strip({ scrollWidth: 520, clientWidth: 300 });
      render(<MemoryRouter initialEntries={["/memory"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
      const nav = screen.getByRole("navigation", { name: "memory" });
      expect(nav.getAttribute("data-cut"), "cut on the right at the start of the strip, nothing cut on the left").toBe("after");
    });

    it("says the other edge once it has been scrolled, and no edge at the end of it", () => {
      strip({ scrollWidth: 520, clientWidth: 300 });
      render(<MemoryRouter initialEntries={["/memory"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
      const nav = screen.getByRole("navigation", { name: "memory" });
      act(() => { nav.scrollLeft = 100; fireEvent.scroll(nav); });
      expect(nav.getAttribute("data-cut")).toBe("both");
      act(() => { nav.scrollLeft = 220; fireEvent.scroll(nav); });
      expect(nav.getAttribute("data-cut"), "at the end, nothing more is hidden on the right").toBe("before");
    });

    it("draws no chevron and no cut-off tab for a strip that fits", () => {
      strip({ scrollWidth: 300, clientWidth: 300 });
      render(<MemoryRouter initialEntries={["/memory"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
      const nav = screen.getByRole("navigation", { name: "memory" });
      expect(nav.hasAttribute("data-cut")).toBe(false);
      expect(screen.queryByRole("button", { name: MORE_TABS })).toBeNull();
      expect(nav.querySelector("[data-cut-off]")).toBeNull();
    });

    it("keeps every tab reachable: it scrolls, one line, and is the same strip for a space's tabs", () => {
      strip({ scrollWidth: 520, clientWidth: 300 });
      render(<MemoryRouter><Tabs name="homelab" tab="dashboard" counts={{}} /></MemoryRouter>);
      const nav = screen.getByRole("navigation", { name: "this space" });
      expect(nav.className).toContain("overflow-x-auto");
      expect(nav.className).toContain("flex");
      expect(nav.className).not.toContain("flex-wrap");
      expect(nav.getAttribute("data-cut")).toBe("after");
    });

    /* AT 390 PX A TAB ROW NEVER CUTS A LABEL MID-WORD ("Pers…" read as a bug): a tab that does not fit whole between the chevrons is drawn clear, and a chevron at the edge
       steps to it. The tabs below are laid out as a browser would, each `[x, width]` in the strip, the strip 300 wide and scrolled by `nav.scrollLeft`. */
    const LAID = { Stored: [0, 70], Held: [74, 60], Persona: [138, 80], Import: [222, 70] } as Record<string, [number, number]>;
    function lay(width: () => number = () => 300): void {
      const rect = (left: number, width: number) => ({ left, right: left + width, top: 0, bottom: 44, width, height: 44, x: left, y: 0, toJSON() {} }) as DOMRect;
      HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
        if (this.tagName === "NAV") return rect(0, width());
        const at = LAID[this.textContent ?? ""];
        return at ? rect(at[0] - (this.closest("nav")?.scrollLeft ?? 0), at[1]) : rect(0, 0);
      };
    }
    const cutOff = () => Object.keys(LAID).filter((name) => screen.getByRole("link", { name }).hasAttribute("data-cut-off"));

    it("shows whole tabs only: the tab that does not fit before the right chevron is drawn clear, and the chevron says there are more", () => {
      strip({ scrollWidth: 360, clientWidth: 300 });
      lay();
      render(<MemoryRouter initialEntries={["/memory"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
      expect(cutOff(), "Import ends at 292, past the 264 the chevron leaves").toEqual(["Import"]);
      expect(screen.getByRole("button", { name: MORE_TABS })).toBeTruthy();
      expect(screen.queryByRole("button", { name: EARLIER_TABS })).toBeNull();
      expect(screen.getByRole("navigation", { name: "memory" }).className).toContain("[&>[data-cut-off]]:opacity-0");
    });

    it("steps with the chevron to the hidden tab, whole, first after the left chevron; and the left chevron steps back", () => {
      strip({ scrollWidth: 360, clientWidth: 300 });
      lay();
      render(<MemoryRouter initialEntries={["/memory"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
      const nav = screen.getByRole("navigation", { name: "memory" });
      fireEvent.click(screen.getByRole("button", { name: MORE_TABS }));
      expect(nav.scrollLeft, "Import's left edge (222) lands 36px in, where the left chevron ends").toBe(222 - 36);
      expect(cutOff(), "the tabs before it are drawn clear, none cut").toEqual(["Stored", "Held", "Persona"]);
      expect(screen.queryByRole("button", { name: MORE_TABS }), "it is the end of the strip").toBeNull();
      fireEvent.click(screen.getByRole("button", { name: EARLIER_TABS }));
      expect(nav.scrollLeft, "back to the start").toBe(0);
      expect(cutOff()).toEqual(["Import"]);
      expect(screen.queryByRole("button", { name: EARLIER_TABS })).toBeNull();
    });

    it("brings the lit tab into view whole at start, so the tab you are on is never the one off screen", () => {
      strip({ scrollWidth: 360, clientWidth: 300 });
      lay();
      render(<MemoryRouter initialEntries={["/memory/import"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
      const nav = screen.getByRole("navigation", { name: "memory" });
      expect(nav.scrollLeft, "scrolled until the lit tab is first after the left chevron").toBe(222 - 36);
      expect(screen.getByRole("link", { name: "Import" }).hasAttribute("data-cut-off")).toBe(false);
    });

    describe("a row narrowed under its lit tab (a window turned, a sidebar opened)", () => {
      /** The metrics move with the test: `width` is the strip's, and the tabs run 360 wide whatever it is. */
      const metrics = { scrollWidth: 360, clientWidth: 400 };
      const watchers: Array<() => void> = [];
      beforeEach(() => {
        watchers.length = 0;
        vi.stubGlobal("ResizeObserver", class { constructor(cb: () => void) { watchers.push(cb); } observe() {} disconnect() {} });
      });
      afterEach(() => { vi.unstubAllGlobals(); });
      const narrow = (to: number) => act(() => { metrics.clientWidth = to; watchers.forEach((measure) => measure()); });

      it("brings the lit tab back when the strip is narrowed until it would be drawn clear and could not be tapped", () => {
        metrics.clientWidth = 400;
        strip(metrics);
        lay(() => metrics.clientWidth);
        render(<MemoryRouter initialEntries={["/memory/import"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
        const nav = screen.getByRole("navigation", { name: "memory" });
        const lit = screen.getByRole("link", { name: "Import" });
        expect(nav.scrollLeft, "it fits at 400: nothing moved").toBe(0);
        expect(lit.hasAttribute("data-cut-off")).toBe(false);
        narrow(300);                                      // Import ends at 292, past the 264 the right chevron leaves
        expect(lit.hasAttribute("data-cut-off"), "the lit tab is whole again").toBe(false);
        expect(nav.scrollLeft, "first after the left chevron").toBe(222 - 36);
        expect(screen.getByRole("button", { name: EARLIER_TABS })).toBeTruthy();
      });

      it("leaves the strip where the reader put it when the lit tab was already scrolled away before the resize", () => {
        metrics.clientWidth = 300;
        strip(metrics);
        lay(() => metrics.clientWidth);
        render(<MemoryRouter initialEntries={["/memory"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
        const nav = screen.getByRole("navigation", { name: "memory" });
        act(() => { nav.scrollLeft = 186; fireEvent.scroll(nav); });          // the reader swiped to the end: Stored, the lit tab, is off to the left
        expect(screen.getByRole("link", { name: "Stored" }).hasAttribute("data-cut-off")).toBe(true);
        narrow(280);
        expect(nav.scrollLeft, "a resize does not pull the strip back to a tab the reader left").toBe(186);
      });
    });

    it("leaves a lit tab that is already whole where it is", () => {
      strip({ scrollWidth: 360, clientWidth: 300 });
      lay();
      render(<MemoryRouter initialEntries={["/memory/held"]}><SubNav items={ITEMS} label="memory" /></MemoryRouter>);
      expect(screen.getByRole("navigation", { name: "memory" }).scrollLeft).toBe(0);
    });

    it("is a nav of any layout: the caller's classes are kept (Settings' sidebar is a column on a desktop)", () => {
      render(<MemoryRouter><ScrollNav label="settings sections" className="grid gap-px"><a href="/a" aria-current="true">A</a></ScrollNav></MemoryRouter>);
      const nav = screen.getByRole("navigation", { name: "settings sections" });
      expect(nav.className).toContain("grid");
      expect(nav.className).not.toContain("border-b");
    });
  });

  describe("an answer as it arrives", () => {
    it("draws a fenced block as a code block from its opening line, with no literal fence in the text", () => {
      const { container } = render(<Streaming text={"Here is a loop:\n\n```sh\nfor f in *.md; do\n  echo \"$f\"\n"} live />);
      expect(container.querySelector("pre code")!.textContent).toContain('for f in *.md; do\n  echo "$f"');
      expect(container.textContent).not.toContain("```");
    });

    it("holds back a fence that is still being typed, and bold is bold as it arrives", () => {
      const { container, rerender } = render(<Streaming text={"Done.\n\n``"} live />);
      expect(container.textContent).toBe("Done.");
      rerender(<Streaming text={"A **loop** you can paste"} live />);
      expect(container.querySelector("strong")!.textContent).toBe("loop");
    });

    it("carries the caret class only while it is live, on the answer that is the turn's own", () => {
      const { container, rerender } = render(<Streaming text="Reading" live />);
      expect(container.firstElementChild!.getAttribute("data-testid")).toBe("answering");
      expect(container.firstElementChild!.className).toContain("writing-md");
      rerender(<Streaming text="Reading" live={false} />);
      expect(container.firstElementChild!.className).not.toContain("writing-md");
    });
  });
});

describe("Allow waits until the whole box was on screen", () => {
  let seen: BoxSeen;
  /** The box is 64px tall, inside a scroller whose visible slot is `slot` tall (two open cards squeeze each body to 24px), and `boxTop` is where the box's top edge is. */
  const world = { boxTop: 100, slotTop: 0, slot: 24, height: 64, foot: null as number | null, bar: null as number | null };

  let swap: (next: { key?: number; drawn?: boolean }) => void = () => {};
  function Probe() {
    const box = useRef<HTMLPreElement | null>(null);
    const cover = useRef<HTMLDivElement | null>(null);
    const [shown, setShown] = useState({ key: 0, drawn: true });
    swap = (next) => setShown((was) => ({ ...was, ...next }));
    seen = useBoxSeen(box, "call", cover);
    return (
      <>
        <div data-testid="scroller" style={{ overflowY: "auto" }}>
          {shown.drawn ? <pre key={shown.key} ref={(el) => { box.current = el; }} data-testid="box">the exact call</pre> : null}
          <div ref={cover} data-testid="foot" />
        </div>
        {world.bar === null ? null : <nav data-tabbar="" data-testid="tabbar" />}
      </>
    );
  }

  const rect = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 0, width: 0, height: bottom - top, x: 0, y: top, toJSON() {} }) as DOMRect;
  const real = { rect: HTMLElement.prototype.getBoundingClientRect, style: window.getComputedStyle };

  beforeEach(() => {
    Object.assign(world, { boxTop: 100, slotTop: 0, slot: 24, height: 64, foot: null, bar: null });
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      const id = this.getAttribute("data-testid");
      if (!this.isConnected) return rect(0, 0);          // a browser measures an element that has left the page at nothing
      if (id === "box") return rect(world.boxTop, world.boxTop + world.height);
      if (id === "scroller") return rect(world.slotTop, world.slotTop + world.slot);
      if (id === "tabbar") return rect(world.bar ?? 0, (world.bar ?? 0) + 61);
      if (id === "foot") return rect(world.foot ?? world.slotTop + world.slot, (world.foot ?? world.slotTop + world.slot) + 80);
      return rect(0, 0);
    };
    Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get() { return this.getAttribute?.("data-testid") === "scroller" ? world.slot : 0; } });
    window.getComputedStyle = ((el: Element) => ({ overflowY: el.getAttribute("data-testid") === "scroller" ? "auto" : "visible",
      position: el.getAttribute("data-testid") === "tabbar" ? "fixed" : "static" })) as never;
  });
  afterEach(() => {
    cleanup();
    HTMLElement.prototype.getBoundingClientRect = real.rect;
    window.getComputedStyle = real.style;
    delete (HTMLElement.prototype as unknown as Record<string, unknown>).clientHeight;
  });

  /** The box is drawn with its top edge at `top`, and a scroll event says a frame was drawn. */
  const frame = (top: number) => act(() => { world.boxTop = top; window.dispatchEvent(new Event("scroll")); });

  describe("the box has to have been on screen, whole", () => {
    it("is not read at first when it is below the band, and a jump past it (End) shows none of it", () => {
      render(<Probe />);
      expect(seen).toMatchObject({ atEnd: false, covered: true });
      frame(-300);                                      // End: the box is above the band
      expect(seen).toMatchObject({ atEnd: false, covered: true });
    });

    it("is not read by a wheel notch longer than the band: 12 of 64px shown (and then none) never made Allow", () => {
      render(<Probe />);
      for (const top of [90, -10, -110, -210]) {        // 100px a notch, a 24px slot
        frame(top);
        expect(seen.atEnd, `box top at ${top}`).toBe(false);
      }
    });

    it("is read once every pixel of it has been in the band, in as many steps as it takes, and stays read when the reader goes on", () => {
      render(<Probe />);
      for (const top of [24, 0, -20, -40]) frame(top);   // 24px slot: [0,24], [20,44], [40,64]
      expect(seen).toMatchObject({ atEnd: true, covered: false });
      frame(-400);                                      // reading what is below the box does not take it back
      expect(seen).toMatchObject({ atEnd: true, covered: false });
    });

    it("is not read while a piece of it was never in the band: steps that leave a gap count only what they showed", () => {
      render(<Probe />);
      for (const top of [0, -45]) frame(top);            // [0,24] then local [45,64]∩[0,24]: [45,69] clipped to [45,64]; 24..45 never shown
      expect(seen.atEnd).toBe(false);
      frame(-20);                                       // local [20,44]: still not [44,45]… the whole is in at last
      expect(seen.atEnd).toBe(true);
    });

    it("is read at first when the whole box is in the band (a box that fits, in a card that shows it)", () => {
      world.boxTop = 0; world.slot = 200;
      render(<Probe />);
      expect(seen).toMatchObject({ atEnd: true, covered: false });
    });

    it("cuts the verbs laid over the foot out of the band, so a box under them is not seen", () => {
      world.boxTop = 0; world.slot = 200; world.foot = 40;       // the foot starts 40px down: only [0,40] of the 64px box is on screen
      render(<Probe />);
      expect(seen).toMatchObject({ atEnd: false, covered: true });
      frame(-30);                                       // the box has moved up: local [30,64]∩[0,40-(-30)...] = the rest, now clear of the foot
      expect(seen).toMatchObject({ atEnd: true, covered: false });
    });

    it("cuts a phone's fixed tab bar out of the band, so a row scrolled behind it is not seen", () => {
      world.boxTop = 300; world.slot = 400; world.bar = 330;     // the whole 64px box is inside the scroller, but the bar covers it from 330 down: only [0,30] is on screen
      render(<Probe />);
      expect(seen).toMatchObject({ atEnd: false, covered: true });
      frame(266);                                       // scrolled clear of the bar
      expect(seen).toMatchObject({ atEnd: true, covered: false });
    });

    it("asks nothing of a box with no layout: there is nothing on screen to read", () => {
      world.height = 0;
      render(<Probe />);
      expect(seen).toMatchObject({ atEnd: true, covered: false });
    });

    it("starts again for a new call: what was seen of the old one is not seen of this", () => {
      const view = render(<Probe />);
      for (const top of [0, -20, -40]) frame(top);
      expect(seen.atEnd).toBe(true);
      view.unmount();
      world.boxTop = 100;
      render(<Probe />);
      expect(seen.atEnd).toBe(false);
    });

    it("is not read on the strength of the box that was drawn before: a card that draws its box again (Deny then Undo, a Deny that did not land) has a new box, and nothing of it was seen", () => {
      render(<Probe />);
      for (const top of [0, -20, -40]) frame(top);
      expect(seen.atEnd).toBe(true);
      act(() => swap({ drawn: false }));                  // the held view of a tapped card unmounts the box
      expect(seen, "while there is no box, nothing is read").toMatchObject({ atEnd: false, covered: true });
      world.boxTop = 100;                                 // and it comes back below the band, where nobody has looked
      act(() => swap({ drawn: true, key: 1 }));
      expect(seen).toMatchObject({ atEnd: false, covered: true });
      for (const top of [0, -20, -40]) frame(top);
      expect(seen.atEnd, "and is read again by the same steps").toBe(true);
    });

    it("is not read by an element that has left the page: a detached box, measured at no height, was 'no layout' and so seen", () => {
      render(<Probe />);
      const detached = document.querySelector('[data-testid="box"]') as HTMLElement;
      detached.remove();                                  // gone from the page while the ref still holds it
      act(() => { window.dispatchEvent(new Event("scroll")); });
      expect(seen).toMatchObject({ atEnd: false, covered: true });
    });

    it("starts again when the box becomes another size: pixels seen of a taller box are not rows of a shorter one (a window turned)", () => {
      render(<Probe />);
      frame(0);                                           // [0,24] of 64 seen
      frame(100);                                         // and the box is out of the band again
      expect(seen.atEnd).toBe(false);
      act(() => { world.height = 24; world.boxTop = 100; window.dispatchEvent(new Event("resize")); });   // turned: now 24px tall, out of view
      expect(seen, "the 24px that were seen are not this box").toMatchObject({ atEnd: false, covered: true });
      frame(0);
      expect(seen.atEnd, "it is read when its whole is in view").toBe(true);
    });

    it("keeps a box that is the same size read: a measure that finds nothing new changes nothing", () => {
      render(<Probe />);
      for (const top of [0, -20, -40]) frame(top);
      expect(seen.atEnd).toBe(true);
      for (let k = 0; k < 5; k++) frame(-400 - k);
      expect(seen.atEnd).toBe(true);
    });

    describe("a box that moves with no scroll and no resize (a card that slides in, a page that lays out under it)", () => {
      /** An `IntersectionObserver` that says nothing until the test says the box moved. */
      class Watcher {
        static all: Watcher[] = [];
        seen: Element[] = [];
        constructor(public tell: () => void, public options?: IntersectionObserverInit) { Watcher.all.push(this); }
        observe(el: Element) { this.seen.push(el); }
        disconnect = vi.fn();
        unobserve() {}
        takeRecords() { return []; }
        moved() { act(() => this.tell()); }
      }
      beforeEach(() => { Watcher.all = []; vi.stubGlobal("IntersectionObserver", Watcher); });
      afterEach(() => { vi.unstubAllGlobals(); });

      it("is read once the observer says it came into view whole, with no scroll event: a card fully in view on load is allowable without a scroll", () => {
        world.boxTop = 600; world.slot = 500;             // laid out below the slot on the first draw
        render(<Probe />);
        expect(seen).toMatchObject({ atEnd: false, covered: true });
        world.boxTop = 100;                               // the page settled: the box is in view, and nothing scrolled
        Watcher.all[0]!.moved();
        expect(seen).toMatchObject({ atEnd: true, covered: false });
      });

      it("watches the box itself, at steps of how much of it is in view, and lets go of it when the card goes", () => {
        const view = render(<Probe />);
        const box = document.querySelector('[data-testid="box"]');
        expect(Watcher.all).toHaveLength(1);
        expect(Watcher.all[0]!.seen).toEqual([box]);
        expect(Watcher.all[0]!.options?.threshold).toEqual([0, 0.25, 0.5, 0.75, 1]);
        view.unmount();
        expect(Watcher.all[0]!.disconnect).toHaveBeenCalled();
      });

      it("hands the observer the readable window as its root: the viewport less the phone's tab bar, and less a pinch zoom's hidden part", () => {
        world.bar = 330;
        render(<Probe />);
        expect(Watcher.all.at(-1)!.options?.rootMargin, "768 - 330 of the window is under the bar").toBe("0px 0px -438px 0px");
      });

      it("makes the observer again when the window's edge moves (a bar that changes height), and only then", () => {
        world.bar = 330; world.slot = 700;
        render(<Probe />);
        const first = Watcher.all.length;
        act(() => { window.dispatchEvent(new Event("scroll")); });
        expect(Watcher.all, "a scroll that moves no edge keeps the observer").toHaveLength(first);
        world.bar = 400;
        act(() => { window.dispatchEvent(new Event("resize")); });
        expect(Watcher.all.length).toBe(first + 1);
        expect(Watcher.all.at(-1)!.options?.rootMargin).toBe("0px 0px -368px 0px");
        expect(Watcher.all[first - 1]!.disconnect, "the old one is let go").toHaveBeenCalled();
      });

      it("does not read a box that moved but is still partly out of view", () => {
        world.boxTop = 600; world.slot = 500;
        render(<Probe />);
        world.boxTop = 470;                               // 30px of the 64 are inside the slot
        Watcher.all[0]!.moved();
        expect(seen).toMatchObject({ atEnd: false, covered: true });
      });
    });

    describe("an observer that speaks only when a threshold is crossed, as a browser's does", () => {
      /** The box's share of the observer's root: the viewport (768 tall in jsdom) cut by `rootMargin`, the box measured as the page lays it out. A frame is `frame()`: nothing is said
       *  unless the share has moved to another side of a threshold, so a box that stays whole inside the root says nothing. */
      class Crossing {
        static all: Crossing[] = [];
        target: Element | null = null;
        step = -1;
        constructor(public tell: () => void, public options: IntersectionObserverInit = {}) { Crossing.all.push(this); }
        observe(el: Element) { this.target = el; this.step = this.stepNow(); this.tell(); }     // a browser notifies once when it starts to watch
        disconnect() { this.target = null; }
        unobserve() {}
        takeRecords() { return []; }
        private share() {
          const at = this.target!.getBoundingClientRect();
          const [top, , bottom] = (this.options.rootMargin ?? "0px 0px 0px 0px").split(" ").map((m) => parseFloat(m));
          const root = [-top!, window.innerHeight + bottom!];
          const shown = Math.max(0, Math.min(at.bottom, root[1]!) - Math.max(at.top, root[0]!));
          return shown / (at.bottom - at.top);
        }
        private stepNow() { const share = this.share(); return (this.options.threshold as number[]).filter((t) => share >= t).length; }
        frame() { if (!this.target) return; const now = this.stepNow(); if (now !== this.step) { this.step = now; this.tell(); } }
      }
      beforeEach(() => { Crossing.all = []; vi.stubGlobal("IntersectionObserver", Crossing); });
      afterEach(() => { vi.unstubAllGlobals(); });
      const frames = () => act(() => { Crossing.all.forEach((one) => one.frame()); });

      it("reads a box that moves clear of the fixed phone bar while it stays whole inside the viewport: Allow does not stay dimmed with no scroll", () => {
        world.slot = 700; world.bar = 330; world.boxTop = 300;     // 30 of its 64px are over the bar, and all of it is inside the 768px viewport
        render(<Probe />);
        expect(seen).toMatchObject({ atEnd: false, covered: true });
        world.boxTop = 250;                                       // the page laid out above it: clear of the bar, no scroll and no resize
        frames();
        expect(seen, "its share of the readable window went from under a half to all of it").toMatchObject({ atEnd: true, covered: false });
      });

      it("still needs the whole exact call: a move that clears only part of it reads none of the rest", () => {
        world.slot = 700; world.bar = 330; world.boxTop = 310;     // 20 of 64px visible
        render(<Probe />);
        world.boxTop = 290;                                       // 40 visible: the share moved, the call is still not all seen
        frames();
        expect(seen).toMatchObject({ atEnd: false, covered: true });
      });
    });

    it("is limited to what a pinch zoom shows: only the visual viewport is on screen", () => {
      Object.defineProperty(window, "visualViewport", { configurable: true, value: { offsetTop: 0, height: 16, addEventListener() {}, removeEventListener() {} } });
      try {
        world.boxTop = 0; world.slot = 200;
        render(<Probe />);
        expect(seen, "16px of the 64px box are in the visual viewport").toMatchObject({ atEnd: false, covered: true });
      } finally { delete (window as unknown as Record<string, unknown>).visualViewport; }
    });
  });
});

describe("one card for the file, the Ask card and the password sheet", () => {
  const FS = [{ name: "filesystem", title: "Filesystem" }];
  const ARGS = { content: "hello", path: "/mnt/docs/g3.txt" };
  const row = (over: Partial<Approval>): Approval => ({
    id: 9, trace_id: "t-g3", span_id: "s", ns: "work", tool: "mcp__filesystem__write_file", plugin: "filesystem", kind: "plugin_tool", effect: "write",
    destructive: false, rule: "irreversible-needs-approval", reason: "", sentence: "", requested_at: Date.now(), input_digest: "",
    preview: { kind: "tool_call", tool: "mcp__filesystem__write_file", action: "/mnt/docs/g3.txt\ncontent: hello", arguments: JSON.stringify(ARGS) },
    risk: "irreversible", actionable: true, decided_at: null, decision: null, scopes: ["once", "run", "always"], content_sha256: "a".repeat(64), ...over,
  } as Approval);
  /* The Ask card for the same call, as the console serves it now: the door's own rendering, its arguments with it, the risk off the sentinel's verdict. */
  const ASK = row({ rule: "MODE:ask", preview: { kind: "tool_call", tool: "mcp__filesystem__write_file", derived: true, action: JSON.stringify(ARGS),
    arguments: JSON.stringify(ARGS) } as Approval["preview"] });

  const drawn = () => ({
    title: screen.getByTestId("approval-title").textContent,
    fields: screen.queryAllByTestId(/^approval-field-/).map((f) => f.getAttribute("data-testid")),
    risk: screen.queryByTestId("approval-risk")?.textContent ?? null,
  });

  describe("the card", () => {
    it("says the file and its content once: the box shows them, so only what the box does not say is a field (defect 12)", () => {
      render(<MemoryRouter><ApprovalCard row={row({})} plugins={FS} /></MemoryRouter>);
      expect(drawn().fields).toEqual(["approval-field-if it exists"]);
      expect(screen.getByTestId("approval-action").textContent).toContain("/mnt/docs/g3.txt\ncontent: hello");
    });

    it("in Ask mode says the same headline, fields and risk as in Act (defect 6)", () => {
      render(<MemoryRouter><ApprovalCard row={row({})} plugins={FS} /></MemoryRouter>);
      const act = drawn();
      cleanup();
      render(<MemoryRouter><ApprovalCard row={ASK} plugins={FS} /></MemoryRouter>);
      expect(drawn()).toEqual(act);
      expect(act).toEqual({ title: "Filesystem: write g3.txt in /mnt/docs? write_file", fields: ["approval-field-if it exists"], risk: "Can't be undone" });
    });

    it("names the act and its object over its password field, in the server's words (defect 7)", () => {
      const acts = { once: "Allow write_file of Filesystem once on /mnt/docs/g3.txt", always: "Set write_file of Filesystem to Always allow, and allow it now on /mnt/docs/g3.txt" };
      render(<MemoryRouter><ApprovalCard row={row({ password_for: ["once", "always"], password_acts: acts })} plugins={FS} /></MemoryRouter>);
      fireEvent.click(within(screen.getByTestId("approval-verbs")).getByRole("button", { name: /^Allow once/ }));
      expect(screen.getByTestId("approval-password-act").textContent).toBe(acts.once);
      expect(screen.getByLabelText(PASSWORD_ASKS)).toBeTruthy();
    });
  });

  describe("a card whose sheet the owner cancelled", () => {
    it("says Not saved: <the act> and does not open the password field again", async () => {
      setHoldMs(0);
      mocks.api.mockRejectedValueOnce(Object.assign(new ApiError(403, "Allow write_file of Filesystem once on /mnt/docs/g3.txt", "presence_required"), { declined: true }));
      render(<MemoryRouter><ApprovalCard row={row({ id: 19, trace_id: "t-g3-cancel" })} plugins={FS} /></MemoryRouter>);
      fireEvent.click(within(screen.getByTestId("approval-verbs")).getByRole("button", { name: /^Allow once/ }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not saved: you cancelled “Allow write_file of Filesystem once on /mnt/docs/g3.txt”.");
      expect(screen.queryByTestId("approval-password")).toBeNull();
      setHoldMs(4000);
    });
  });

  describe("the password sheet", () => {
    it("says its sentence once, to the eye and to a reader, and the field is labelled Password (defect 10)", () => {
      render(<PresenceSheet action="Turn on the task refresh_cache" said={null} onAnswer={() => {}} />);
      expect(screen.getAllByText(PASSWORD_ASKS)).toHaveLength(1);
      expect(document.body.textContent!.split(PASSWORD_ASKS).length - 1).toBe(1);
      expect(screen.getByLabelText("Password")).toBeTruthy();
    });

    it("keeps the card's own field labelled with the sentence, as the card draws it", () => {
      render(<PasswordStep verbLabel="Allow once" busy={false} onSubmit={() => {}} onCancel={() => {}} />);
      expect(screen.getAllByText(PASSWORD_ASKS)).toHaveLength(1);
      expect(screen.getByLabelText(PASSWORD_ASKS)).toBeTruthy();
    });

    it("cancelled, leaves the same words on every page: Not saved: <the act> (defect 11)", () => {
      const cancelled = Object.assign(new ApiError(403, "Use claude/sonnet as your chat model", "presence_required"), { declined: true });
      expect(errorText(cancelled)).toBe("Use claude/sonnet as your chat model");
      expect(`Not changed: ${errorText(cancelled)}`, "a page with its own lead says one lead").toBe("Not changed: Use claude/sonnet as your chat model");
      expect(saidOf(cancelled)).toBe("Not saved: you cancelled “Use claude/sonnet as your chat model”.");
      expect(notSaved(cancelled)).toBe("Not saved: you cancelled “Use claude/sonnet as your chat model”.");
      expect(failedAs("refresh_cache was not switched on", cancelled)).toBe("Not saved: you cancelled “Use claude/sonnet as your chat model”.");
      const other = new ApiError(500, "the store is busy");
      expect([notSaved(other), failedAs("refresh_cache was not switched on", other)]).toEqual(["Not saved: the store is busy", "refresh_cache was not switched on — the store is busy"]);
    });
  });

  describe("a write in no folder the connector was given (defect 9)", () => {
    it("is drawn as the product's notice, refused before any card, with the way to Folders", () => {
      const notice = { kind: "folder", code: "folder_not_given", plugin: "filesystem", tool: "write_file",
        what: "That folder is not one filesystem was given, so nothing was written and no approval was asked.",
        fix: { label: "Open folders", href: "/plugins/filesystem" }, tried: { tool: "write_file", file: "/mnt/not-given/a.txt" } };
      const rows = [{ outcome: "refused", kind: "tool_call", tool: "mcp__filesystem__write_file", allowed: 0, status: "denied", reason: "folder_not_given", says: "Denied by policy", notice }];
      expect(noticesOf(rows as never)).toHaveLength(1);
      render(<MemoryRouter><SystemNotices rows={rows as never} /></MemoryRouter>);
      expect(screen.getByTestId("system-notice").textContent).toContain(notice.what);
      expect(screen.getByRole("link", { name: "Open folders" }).getAttribute("href")).toBe("/plugins/filesystem");
    });
  });
});

describe("an Ask chat's card is the Act card", () => {
  const FS = [{ name: "filesystem", title: "Filesystem" }];
  const card = (row: Record<string, unknown>, id: number): Approval => ({ ...row, id, trace_id: `t-${id}`, span_id: `s-${id}`, requested_at: 0,
    content_sha256: "a".repeat(64) } as unknown as Approval);

  const drawn = (row: Approval) => {
    const { container } = render(<MemoryRouter><ApprovalCard row={row} plugins={FS} /></MemoryRouter>);
    const seen = {
      said: (container.textContent ?? "").includes(served.act.sentence),
      title: screen.getByTestId("approval-title").textContent,
      fields: screen.queryAllByTestId(/^approval-field-/).map((f) => f.textContent),
      risk: screen.queryByTestId("approval-risk")?.textContent ?? null,
      box: screen.getByTestId("approval-action").textContent,
    };
    cleanup();
    return seen;
  };

  describe("an Ask chat's card", () => {
    it("draws the same headline, object, box and Can't be undone as the same call in Act", () => {
      const act = drawn(card(served.act, 1));
      expect(drawn(card(served.ask, 2))).toEqual(act);
      expect(act.box).toContain("/mnt/docs/g4.txt\ncontent: hello");
      expect(act.box).not.toContain("{");
      expect(act.risk, "the server's Risk line").toBe("It can't be undone.");
      expect(act.said).toBe(true);
    });
  });
});
