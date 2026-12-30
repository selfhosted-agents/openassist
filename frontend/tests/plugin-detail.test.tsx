/* A plugin's page (`/plugins/<name>`): what it may do, its hosts, and every tool with its Allow / Ask / Off switch. The switch is
 * the owner's: a tap writes `PUT /plugins/{name}/tools/{tool}`; an Allow on a tool that is not a read is answered with a warning
 * and written only on a second, confirmed tap. Every state is a word as well as a hue, so it reads in either theme. */

import { fireEvent, render, screen, waitFor, within, cleanup, act } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import Plugins from "../src/surfaces/plugins/Plugins";
import { whenExact, when } from "../src/kernel/lib/format";
import { argsOf, outcomeLine, TEST_WORDS, ToolTest } from "../src/surfaces/plugins/ToolTest";
import type { PluginDetail, Tested } from "../src/surfaces/plugins/types";
import { forgetPluginNames, usePluginNames } from "../src/kernel/lib/pluginNames";
import { pluginName } from "../src/kernel/lib/pluginName";
import { NeedsToken } from "../src/surfaces/plugins/Access";
import { Lead, secretWord } from "../src/surfaces/plugins/Lead";
import { PluginAvatar } from "../src/kernel/ui/PluginAvatar";
import { TierMark } from "../src/kernel/ui/Tier";
import { Stepper } from "../src/surfaces/plugins/Stepper";
import { FILESYSTEM, GOOGLE, HIGH, puts, serve, tool, NO_CALLS } from "./plugin-detail-world";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

function open(name = "filesystem") {
  return render(
    <MemoryRouter initialEntries={[`/plugins/${name}?tools`]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
    </MemoryRouter>);
}

const row = (name: string) => screen.getByRole("listitem", { name });
const switchOf = (name: string) => within(screen.getByRole("radiogroup", { name: `${name}: what happens when it is called` }));
const pressed = (name: string) =>
  ["Allow", "Ask", "Off"].filter((p) => switchOf(name).getByRole("radio", { name: p }).getAttribute("aria-checked") === "true");
const tap = (name: string, position: string) => fireEvent.click(switchOf(name).getByRole("radio", { name: position }));
const bodyOf = (call: unknown[]) => (call[1] as { body: unknown }).body;

beforeEach(() => {
  mocks.api.mockReset();
});

describe("a tool the checked list holds off", () => {
  it("has no switch: it says it is Off and locked by the checked list", async () => {
    serve(mocks.api, { ...FILESYSTEM, tools: FILESYSTEM.tools.map((t, i) => (i === 0 ? { ...t, posture: "off", default_posture: "off", off_only: true } : t)) } as never);
    open();
    const name = FILESYSTEM.tools[0]!.name;
    const locked = await screen.findByTestId("off-only");
    expect(locked.textContent).toBe("Off — locked by the checked list");
    expect(within(row(name)).queryByRole("radiogroup")).toBeNull();
    expect(screen.getAllByRole("radiogroup", { name: /: what happens when it is called$/ }).length).toBe(FILESYSTEM.tools.length - 1);
  });
});

describe("a tool that sends to people", () => {
  it("is offered Ask and Off and no Allow, with a line saying it always asks; the other tools keep all three", async () => {
    serve(mocks.api, { ...GOOGLE, tools: GOOGLE.tools.map((t) => (t.name === "send_gmail_message" ? { ...t, ask_only: true, does: "send" } : t)) } as never);
    open("google-workspace");
    await screen.findByRole("listitem", { name: "send_gmail_message" });
    const labels = (name: string) => switchOf(name).getAllByRole("radio").map((r) => r.getAttribute("aria-label") ?? r.textContent);
    expect(labels("send_gmail_message")).toEqual(["Ask", "Off"]);
    expect(labels("search_gmail_messages")).toEqual(["Allow", "Ask", "Off"]);
    expect(switchOf("send_gmail_message").queryByRole("radio", { name: "Allow" })).toBeNull();
    expect(switchOf("send_gmail_message").getByRole("radio", { name: "Ask" }).getAttribute("aria-checked")).toBe("true");
    expect(within(row("send_gmail_message")).getByTestId("asks-always").textContent).toBe("Sends to people: always asks.");
    expect(within(row("search_gmail_messages")).queryByTestId("asks-always")).toBeNull();
  });

  it("can still be turned Off and back to Ask from its two buttons", async () => {
    serve(mocks.api, { ...GOOGLE, tools: GOOGLE.tools.map((t) => (t.name === "send_gmail_message" ? { ...t, ask_only: true, does: "send" } : t)) } as never);
    open("google-workspace");
    await screen.findByRole("listitem", { name: "send_gmail_message" });
    tap("send_gmail_message", "Off");
    await waitFor(() => expect(puts(mocks.api).at(-1)).toBeDefined());
    expect(bodyOf(puts(mocks.api).at(-1) as unknown[])).toEqual({ posture: "off" });
  });
});

describe("a link from a chat's notice", () => {
  const landed = async (at: string, id: string) => {
    const seen: string[] = [];
    Element.prototype.scrollIntoView = function (this: Element) { seen.push(this.id); };
    serve(mocks.api, FILESYSTEM);
    render(<MemoryRouter initialEntries={[at]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
    await waitFor(() => expect(seen).toContain(id));
    delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  };

  it("lands on the connector's folders (`#plugin-files`)", async () => {
    await landed("/plugins/filesystem#plugin-files", "plugin-files");
  });

  it("lands on the connector's tools, open (`?tools#plugin-tools`)", async () => {
    await landed("/plugins/filesystem?tools#plugin-tools", "plugin-tools");
  });
});

describe("loading and failing", () => {
  it("draws skeletons while the connector is read, and no switch", async () => {
    serve(mocks.api, FILESYSTEM, { detail: () => new Promise(() => {}) });
    open();
    await waitFor(() => expect(document.querySelectorAll(".skeleton").length).toBeGreaterThan(0));
    expect(screen.queryAllByRole("group").length).toBe(0);
  });

  it("says why it could not be read, and Retry reads it again", async () => {
    let down = true;
    serve(mocks.api, FILESYSTEM, {
      detail: () => (down ? Promise.reject(new ApiError(503, "the connector store is not readable")) : Promise.resolve(structuredClone(FILESYSTEM))),
    });
    open();
    expect(await screen.findByText("Could not read this connector: the connector store is not readable")).toBeTruthy();
    expect(screen.queryByText(/No connector by that name/)).toBeNull();
    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Filesystem" })).toBeTruthy();
    expect(screen.queryByText(/Could not read this connector/)).toBeNull();
  });

  it("answers an unknown name calmly, with no heading made of the address, no red box and a way back to Connectors", async () => {
    serve(mocks.api, FILESYSTEM, { detail: () => Promise.reject(new ApiError(404, "No connector by that name.")) });
    open("no-such-plugin");
    expect(await screen.findByText("No connector by that name.")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Connectors");
    expect(screen.queryByText("No Such Connector")).toBeNull();
    expect(screen.getByRole("link", { name: "Open Connectors" }).getAttribute("href")).toBe("/plugins");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("draws the head, its line, risk, source and room from the list's row while the page's own read is on its way", async () => {
    const ROW = { name: "slowpoke", title: "Slowpoke", state: "installed", blurb: "Reads slowly.", tier: "medium", tier_reason: "checked list",
      source: "checked:slowpoke", publisher: "checked", last_call_ms: null };
    serve(mocks.api, FILESYSTEM, { detail: () => new Promise(() => {}) });
    const world = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/plugins" ? Promise.resolve([ROW]) : world(path, init)));
    open("slowpoke");
    expect(await screen.findByRole("heading", { level: 1, name: "Slowpoke" })).toBeTruthy();
    expect(screen.getByText("Reads slowly.")).toBeTruthy();
    expect(screen.getByText("Medium risk")).toBeTruthy();
    expect(screen.getByTestId("plugin-trust").textContent).toBe("Checked · on the checked list");
    expect(await screen.findByText("Idle · starts when a chat needs it")).toBeTruthy();
    expect(document.querySelectorAll(".skeleton").length).toBeGreaterThan(0);
  });
});

describe("what the page says of the connector", () => {
  it("names it, with the tier and its rule, and says where it came from on the Source card and not under the title", async () => {
    serve(mocks.api);
    open();
    expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("Filesystem");
    expect(screen.queryByText("checked list · v1.0.2 · pinned")).toBeNull();
    expect(screen.getAllByText("Low").length).toBeGreaterThan(0);
    expect(within(screen.getByRole("heading", { name: "Source" }).closest("section")!).getByText("Checked · on the checked list")).toBeTruthy();
  });

  it("heads the page with a large avatar beside the large title, and the state in the head", async () => {
    serve(mocks.api);
    open();
    const title = await screen.findByRole("heading", { level: 1 });
    expect(title.className).toContain("text-greeting");
    const head = document.querySelector("header")!;
    expect(head.querySelector("span[aria-hidden='true'].size-14")?.textContent).toBe("F");
    // Fine, and no room up: Idle, which starts on first use (`GET /rooms` answers none).
    await waitFor(() => expect(within(head).getByText("Idle")).toBeTruthy());
  });

  it("writes out a character that acts in the title, so the head cannot be made to name another connector", async () => {
    const RLO = String.fromCharCode(0x202e);
    serve(mocks.api, { ...FILESYSTEM, title: `File${RLO}metsys` } as never);
    open();
    await waitFor(() => expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("File\\u202emetsys"));
  });

  it("puts Remove at the foot of the side column, after Access, and not in the head", async () => {
    serve(mocks.api);
    open();
    const remove = await screen.findByRole("button", { name: /^Remove .+…$/ });
    expect(document.querySelector("header")!.contains(remove)).toBe(false);
    const access = screen.getByRole("heading", { name: "Access" });
    expect(access.compareDocumentPosition(remove) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(remove.closest("section")).toBeNull();
  });

  it("lists its hosts in full, in the Access card's own key and value list", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    const hosts = await screen.findByRole("list", { name: "hosts" });
    expect(screen.getByRole("heading", { level: 3, name: "Access" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /^(Can|Can't)$/ })).toBeNull();
    expect(within(hosts).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["gmail.googleapis.com", "www.googleapis.com"]);
  });

  it("says a connector with no host reaches none", async () => {
    serve(mocks.api);
    open();
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("list", { name: "hosts" })).toBeNull();
    expect(screen.getByText("None, offline")).toBeTruthy();
  });

  it("says the one risk that matters in the tool's row, never the same phrases on every read, and only the server's label on the name's title", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    const risk = (tool: string) => within(row(tool)).getByTestId("tool-risk").textContent;
    expect(risk("search_gmail_messages")).toBe("Brings back text from outside");
    expect(risk("send_gmail_message")).toMatch(/^Sends what it is given to /);
    expect(within(row("search_gmail_messages")).getByTestId("tool-name").getAttribute("title")).toMatch(/^its server (calls it|does not say)[^·]*$/);
    const text = row("search_gmail_messages").textContent ?? "";
    expect(text, "none of the tags the install card uses is on the row").not.toMatch(/server: |\bprivate\b|\bexfil\b|\buntrusted\b|can send out what it is given/);
    expect(within(row("search_gmail_messages")).queryByRole("list", { name: "legs" })).toBeNull();
  });

  it("says a tool with no legs by its server's label alone", async () => {
    serve(mocks.api, { ...FILESYSTEM, tools: [{ ...FILESYSTEM.tools[9]!, legs: { private: false, untrusted: false, exfil: false } }] } as never);
    open();
    await screen.findByRole("heading", { level: 1 });
    expect(within(row("write_file")).getByTestId("tool-name").getAttribute("title")).toMatch(/^its server (calls it|does not say)/);
    expect(within(row("write_file")).getByTestId("tool-name").getAttribute("title")).not.toContain("·");
  });

  it("names the server's own label on each tool in a sentence, and says when it gave none", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    expect(within(row("search_gmail_messages")).getByTestId("tool-name").getAttribute("title")).toMatch(/^its server calls it read-only/);
    expect(within(row("delete_calendar_event")).getByTestId("tool-name").getAttribute("title")).toMatch(/^its server calls it destructive/);
    expect(within(row("send_gmail_message")).getByTestId("tool-name").getAttribute("title")).toMatch(/^its server does not say what it does/);
  });
});

describe("tools and their switches", () => {
  it("groups tools by direction under the prototype's names and counts, every tool on the page with no fold", async () => {
    serve(mocks.api);
    open();
    expect(await screen.findByRole("heading", { level: 3, name: "Changes things · 4" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "Reads · 9" })).toBeTruthy();
    expect(screen.getByRole("listitem", { name: "write_file" })).toBeTruthy();
    expect(screen.getByRole("listitem", { name: "read_text_file" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: "Tools Allow runs it · Ask asks you first · Off turns it off" })).toBeTruthy();
  });

  it("gives every tool one three-position switch, with the position it stands at pressed and no other", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    for (const name of ["search_gmail_messages", "send_gmail_message", "delete_calendar_event", "create_draft"]) {
      expect(switchOf(name).getAllByRole("radio").map((b) => b.textContent)).toEqual(["Allow", "Ask", "Off"]);
    }
    expect(pressed("search_gmail_messages")).toEqual(["Allow"]);
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    expect(pressed("create_draft")).toEqual(["Off"]);
  });

  it("says what each position does in a few words", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    expect(switchOf("send_gmail_message").getByRole("radio", { name: "Allow" }).getAttribute("title")).toBe("runs without asking you");
    expect(switchOf("send_gmail_message").getByRole("radio", { name: "Ask" }).getAttribute("title")).toBe("asks you first");
    expect(switchOf("send_gmail_message").getByRole("radio", { name: "Off" }).getAttribute("title")).toBe("turned off");
  });

  it("tags a tool default until the owner moves it, then yours", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    expect(within(row("send_gmail_message")).getByText("default")).toBeTruthy();
    expect(within(row("create_draft")).getByText("yours")).toBeTruthy();
    expect(within(row("create_draft")).getByRole("button", { name: "Reset create_draft" })).toBeTruthy();
    expect(within(row("send_gmail_message")).queryByRole("button", { name: /^Reset/ })).toBeNull();
  });
});

describe("a tap writes the position", () => {
  it("writes an Allow on a read tool with no confirm, and the row stands at Allow", async () => {
    serve(mocks.api, HIGH);
    open("scraper");
    await screen.findByRole("heading", { level: 1 });
    tap("fetch_page", "Allow");
    await waitFor(() => expect(pressed("fetch_page")).toEqual(["Allow"]));
    expect(puts(mocks.api).map((c) => [c[0], bodyOf(c)])).toEqual([["/plugins/scraper/tools/fetch_page", { posture: "allow" }]]);
    expect(within(row("fetch_page")).getByText("yours")).toBeTruthy();
  });

  it("writes Off, and the row says it is not offered", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Off");
    expect(await within(row("send_gmail_message")).findByText("Off: the assistant can't use this tool.")).toBeTruthy();
    expect(puts(mocks.api).map(bodyOf)).toEqual([{ posture: "off" }]);
    expect(pressed("send_gmail_message")).toEqual(["Off"]);
  });

  it("does not write when the position pressed is the one it stands at", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Ask");
    expect(puts(mocks.api)).toEqual([]);
  });

  it("says the switch is busy while the write is out, ignores a second tap, and keeps focus where the owner put it", async () => {
    serve(mocks.api, GOOGLE, { tool: () => new Promise(() => {}) });
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    const off = switchOf("send_gmail_message").getByRole("radio", { name: "Off" });
    off.focus();
    fireEvent.click(off);
    await waitFor(() => expect(screen.getByRole("radiogroup", { name: /^send_gmail_message: what happens/ }).getAttribute("aria-busy")).toBe("true"));
    tap("send_gmail_message", "Allow");
    expect(puts(mocks.api).length).toBe(1);
    expect(off).toHaveProperty("disabled", false);
    expect(document.activeElement).toBe(off);
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
  });

  it("says Not saved with the server's sentence and leaves the old position, ready to try again", async () => {
    serve(mocks.api, GOOGLE, { tool: () => Promise.reject(new ApiError(409, "The connector's settings kept changing while this was saved, so nothing was saved. Try again.")) });
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Off");
    expect(await within(row("send_gmail_message")).findByText(
      "Not saved: The connector's settings kept changing while this was saved, so nothing was saved. Try again.")).toBeTruthy();
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    expect(switchOf("send_gmail_message").getByRole("radio", { name: "Off" })).toHaveProperty("disabled", false);
  });

  it("puts a tool back to where it started with Reset", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    fireEvent.click(within(row("create_draft")).getByRole("button", { name: "Reset create_draft" }));
    await waitFor(() => expect(pressed("create_draft")).toEqual(["Ask"]));
    expect(puts(mocks.api).map((c) => [c[0], bodyOf(c)])).toEqual([["/plugins/google-workspace/tools/create_draft", { posture: "ask" }]]);
    expect(within(row("create_draft")).getByText("default")).toBeTruthy();
  });
});

describe("the switch shows what the server holds", () => {
  it("draws the old position, and says so, when a write is answered and the next read has the position the row began at (another writer, or a write that did not land)", async () => {
    serve(mocks.api, GOOGLE, { tool: () => Promise.resolve({ posture: "off" }) });
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Off");
    expect(await within(row("send_gmail_message")).findByText("Not saved: it reads Ask, not Off, when read again.")).toBeTruthy();
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    expect(within(row("send_gmail_message")).queryByText("Off: the assistant can't use this tool.")).toBeNull();
  });

  it("lets the note go when the next read arrives: it blamed a write, and a later read says only what the server holds now", async () => {
    const world = serve(mocks.api, GOOGLE);
    const flip = world.tool;
    world.tool = (name, body) => (name === "send_gmail_message" ? Promise.resolve({ posture: "off" }) : flip(name, body));
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Off");
    expect(await within(row("send_gmail_message")).findByText("Not saved: it reads Ask, not Off, when read again.")).toBeTruthy();
    // Another row's write reads the page again; the answer is the same as the one that disagreed, and the note is gone.
    tap("create_draft", "Ask");
    await waitFor(() => expect(pressed("create_draft")).toEqual(["Ask"]));
    await waitFor(() => expect(within(row("send_gmail_message")).queryByText(/Not saved/)).toBeNull());
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    // And it stays gone through the reads after that.
    tap("create_draft", "Off");
    await waitFor(() => expect(pressed("create_draft")).toEqual(["Off"]));
    expect(within(row("send_gmail_message")).queryByText(/Not saved/)).toBeNull();
  });

  it("keeps the note through the read that disagreed, which is the one that tells it", async () => {
    serve(mocks.api, GOOGLE, { tool: () => Promise.resolve({ posture: "off" }) });
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Off");
    expect(await within(row("send_gmail_message")).findByText("Not saved: it reads Ask, not Off, when read again.")).toBeTruthy();
    await new Promise((done) => setTimeout(done, 20));
    expect(within(row("send_gmail_message")).getByText("Not saved: it reads Ask, not Off, when read again.")).toBeTruthy();
  });

  it("draws the answer until the read arrives, then the read, with nothing said when they agree", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Off");
    await waitFor(() => expect(pressed("send_gmail_message")).toEqual(["Off"]));
    expect(within(row("send_gmail_message")).queryByText(/Not saved/)).toBeNull();
  });
});

describe("Reset while a write is out", () => {
  it("sends no second write for the same tool", async () => {
    serve(mocks.api, GOOGLE, { tool: () => new Promise(() => {}) });
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("create_draft", "Allow");
    fireEvent.click(within(row("create_draft")).getByRole("button", { name: "Reset create_draft" }));
    expect(puts(mocks.api).length).toBe(1);
  });
});

describe("an Allow on a tool that is not a read", () => {
  const warned = async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Allow");
    return await within(row("send_gmail_message")).findByRole("group", { name: "send_gmail_message: confirm Allow" });
  };

  it("shows the server's warning in the row and writes nothing", async () => {
    const warning = await warned();
    expect(within(warning).getByText(/Runs without asking you\. Your Send setting still applies, and what one connector read is still checked before another connector gets it\./)).toBeTruthy();
    expect(within(warning).getByText(/Medium: a send tool, from a checked publisher\./)).toBeTruthy();
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    expect(puts(mocks.api).map(bodyOf)).toEqual([{ posture: "allow" }]);
  });

  it("writes it on the second, confirmed tap, once", async () => {
    const warning = await warned();
    fireEvent.click(within(warning).getByRole("button", { name: "Allow send_gmail_message without asking" }));
    await waitFor(() => expect(pressed("send_gmail_message")).toEqual(["Allow"]));
    expect(puts(mocks.api).map(bodyOf)).toEqual([{ posture: "allow" }, { posture: "allow", confirm: true }]);
    expect(within(row("send_gmail_message")).queryByRole("group", { name: /confirm Allow/ })).toBeNull();
    expect(within(row("send_gmail_message")).getByText("yours")).toBeTruthy();
  });

  it("keeps where it stood on Keep Ask, and writes no more", async () => {
    const warning = await warned();
    fireEvent.click(within(warning).getByRole("button", { name: "Keep Ask" }));
    expect(within(row("send_gmail_message")).queryByRole("group", { name: /confirm Allow/ })).toBeNull();
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    expect(puts(mocks.api).length).toBe(1);
  });

  it("names the position it would keep, whichever it is", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("create_draft", "Allow");
    const warning = await within(row("create_draft")).findByRole("group", { name: "create_draft: confirm Allow" });
    expect(within(warning).getByRole("button", { name: "Keep Off" })).toBeTruthy();
  });

  it("goes with Escape from wherever the hand is in the row: on the switch it was pressed on, as on the warning", async () => {
    const warning = await warned();
    const allow = switchOf("send_gmail_message").getByRole("radio", { name: "Allow" });
    allow.focus();
    fireEvent.keyDown(allow, { key: "Escape" });
    expect(within(row("send_gmail_message")).queryByRole("group", { name: /confirm Allow/ })).toBeNull();
    tap("send_gmail_message", "Allow");
    const again = await within(row("send_gmail_message")).findByRole("group", { name: /confirm Allow/ });
    fireEvent.keyDown(within(again).getByRole("button", { name: "Keep Ask" }), { key: "Escape" });
    expect(within(row("send_gmail_message")).queryByRole("group", { name: /confirm Allow/ })).toBeNull();
    expect(warning).toBeTruthy();
    expect(puts(mocks.api).length).toBe(2);
  });

  it("clears the warning when a different position is taken", async () => {
    await warned();
    tap("send_gmail_message", "Off");
    await waitFor(() => expect(within(row("send_gmail_message")).queryByRole("group", { name: /confirm Allow/ })).toBeNull());
  });

  it("is told in a live region the row already holds, so a screen reader hears that nothing was written", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    const region = within(row("send_gmail_message")).getByRole("status");
    expect(region.textContent).toBe("");
    tap("send_gmail_message", "Allow");
    await within(row("send_gmail_message")).findByRole("group", { name: /confirm Allow/ });
    expect(within(region).getByRole("group", { name: /confirm Allow/ })).toBeTruthy();
  });

  it("asks once per flip: the same Allow again asks again", async () => {
    const warning = await warned();
    fireEvent.click(within(warning).getByRole("button", { name: "Keep Ask" }));
    tap("send_gmail_message", "Allow");
    await within(row("send_gmail_message")).findByRole("group", { name: /confirm Allow/ });
    expect(puts(mocks.api).map(bodyOf)).toEqual([{ posture: "allow" }, { posture: "allow" }]);
  });

  it("is the same warning for a destructive tool, whatever its tier", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("delete_calendar_event", "Allow");
    expect(await within(row("delete_calendar_event")).findByText(/Runs without asking you/)).toBeTruthy();
  });
});

describe("a class lever set to deny", () => {
  it("is said in the row whatever the switch says, with the way to Settings", async () => {
    const refused = { ...GOOGLE, tools: GOOGLE.tools.map((t) => (t.name === "send_gmail_message" ? { ...t, refused_by: "send" } : t)) };
    serve(mocks.api, refused as never);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    const line = within(row("send_gmail_message")).getByText(/refused: your send lever is set to deny/);
    expect(line.textContent).toBe("refused: your send lever is set to deny (Settings)");
    expect(within(line).getByRole("link", { name: "Settings" }).getAttribute("href")).toBe("/settings");
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    expect(within(row("search_gmail_messages")).queryByText(/refused:/)).toBeNull();
  });
});

describe("a connector that is off", () => {
  it("says why from the safety check's code and offers no switch", async () => {
    const off = { name: "filesystem", title: "Filesystem", kind: "mcp_server", state: "off", code: "files_not_whole", servers: [], skills: [], tools: [],
      calls_today: 0, last_call_ms: null, waiting: 0 };
    serve(mocks.api, off as never);
    open();
    expect(await screen.findByText("off · a file of it is missing or not whole")).toBeTruthy();
    expect(screen.getByText("Nothing to switch while it is off.")).toBeTruthy();
    expect(screen.queryAllByRole("group").length).toBe(0);
    // It cannot be read, so the page does not claim what it reaches.
    expect(screen.queryByText("None, offline")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Access" })).toBeNull();
  });
});

describe("the state of a connector that is off or has drifted, in the page head", () => {
  const off = { name: "filesystem", title: "Filesystem", kind: "mcp_server", state: "off", code: "spec_refused", servers: [], skills: [], tools: [],
    calls_today: 0, last_call_ms: null, waiting: 0, tier: { computed: "low", override: null, in_force: "low", reason: "checked list" } };

  it("keeps the sentence out of the head, which holds the word Off, and the page's first line says why", async () => {
    serve(mocks.api, off as never);
    open();
    const sentence = await screen.findByText("off · its spec or tool list is one the safety check refuses");
    const head = document.querySelector("header")!;
    expect(head.contains(sentence)).toBe(false);
    expect(within(head).getByText("Off")).toBeTruthy();
    expect(sentence.getAttribute("role")).toBe("status");
    expect(sentence.className).toContain("[overflow-wrap:anywhere]");
    // The first line of the page: nothing but the page's own wrapper stands before it.
    const body = sentence.parentElement!;
    expect(body.firstElementChild).toBe(sentence);
  });

  it("does the same for a connector whose tools changed since the pin", async () => {
    serve(mocks.api, { ...off, state: "drift", code: undefined } as never);
    open();
    const sentence = await screen.findByText("its tools changed since the pin · see the card");
    const head = document.querySelector("header")!;
    expect(head.contains(sentence)).toBe(false);
    expect(within(head).getByText("Drift")).toBeTruthy();
    expect(sentence.getAttribute("role")).toBe("status");
  });

  it("says nothing of the kind for a connector that is neither", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    expect(Array.from(document.querySelectorAll("[role=status]")).every((el) => el.textContent === "")).toBe(true);
  });

  it("says the word alone for an off code it has no sentence for", async () => {
    serve(mocks.api, { ...off, code: "a_code_from_a_newer_console" } as never);
    open();
    await screen.findByRole("heading", { level: 1, name: "Filesystem" });
    expect(within(document.querySelector("header")!).getByText("Off")).toBeTruthy();
    expect(Array.from(document.querySelectorAll("[role=status]")).every((el) => el.textContent === "")).toBe(true);
  });
});

describe("the switch by keyboard", () => {
  it("is a radio group of three native buttons with ONE tab stop, on the position it stands at, each named by what it does", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    const buttons = switchOf("send_gmail_message").getAllByRole("radio");
    expect(buttons.map((b) => b.tagName)).toEqual(["BUTTON", "BUTTON", "BUTTON"]);
    expect(buttons.map((b) => b.getAttribute("aria-checked"))).toEqual(["false", "true", "false"]);        // send_gmail_message stands at Ask
    expect(buttons.map((b) => b.getAttribute("tabindex"))).toEqual(["-1", "0", "-1"]);
    for (const button of buttons) {
      button.focus();
      expect(document.activeElement).toBe(button);
    }
    expect(screen.getByRole("radiogroup", { name: "send_gmail_message: what happens when it is called" })).toBeTruthy();
  });

  it("moves between the positions with the arrow keys, Home and End, wrapping, and chooses nothing until Space or Enter", async () => {
    const world = serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    const [allow, ask, off] = switchOf("send_gmail_message").getAllByRole("radio");
    ask!.focus();
    fireEvent.keyDown(ask!, { key: "ArrowRight" });
    expect(document.activeElement).toBe(off);
    fireEvent.keyDown(off!, { key: "ArrowRight" });
    expect(document.activeElement).toBe(allow);                                                          // wraps
    fireEvent.keyDown(allow!, { key: "ArrowLeft" });
    expect(document.activeElement).toBe(off);
    fireEvent.keyDown(off!, { key: "Home" });
    expect(document.activeElement).toBe(allow);
    fireEvent.keyDown(allow!, { key: "End" });
    expect(document.activeElement).toBe(off);
    fireEvent.keyDown(off!, { key: "ArrowUp" });
    expect(document.activeElement).toBe(ask);
    expect(puts(mocks.api)).toEqual([]);                                                                 // moving is not choosing
    expect(pressed("send_gmail_message")).toEqual(["Ask"]);
    void world;
  });

  it("puts the confirmation after the switch in the page's order, so Tab from Allow reaches it", async () => {
    serve(mocks.api, GOOGLE);
    open("google-workspace");
    await screen.findByRole("heading", { level: 1 });
    tap("send_gmail_message", "Allow");
    const warning = await within(row("send_gmail_message")).findByRole("group", { name: /confirm Allow/ });
    const group = screen.getByRole("radiogroup", { name: "send_gmail_message: what happens when it is called" });
    expect(group.compareDocumentPosition(warning) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe("both themes", () => {
  afterEach(() => {
    delete document.documentElement.dataset.theme;
  });

  for (const theme of ["light", "dark"]) {
    it(`reads the same in ${theme}: each state is a word, and none rests on a hue`, async () => {
      document.documentElement.dataset.theme = theme;
      serve(mocks.api, { ...GOOGLE, tools: GOOGLE.tools.map((t) => (t.name === "send_gmail_message" ? { ...t, refused_by: "send" } : t)) } as never);
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      expect(pressed("send_gmail_message")).toEqual(["Ask"]);
      expect(pressed("create_draft")).toEqual(["Off"]);
      expect(within(row("create_draft")).getByText("Off: the assistant can't use this tool.")).toBeTruthy();
      expect(within(row("create_draft")).getByText("yours")).toBeTruthy();
      expect(within(row("send_gmail_message")).getByText(/refused: your send lever is set to deny/)).toBeTruthy();
      tap("delete_calendar_event", "Allow");
      expect(await within(row("delete_calendar_event")).findByText(/Runs without asking you/)).toBeTruthy();
      // The page paints with tokens only: not an inline colour, not a shadow of its own.
      const painted = Array.from(document.querySelectorAll<HTMLElement>("[style]")).map((el) => el.getAttribute("style") ?? "");
      expect(painted.filter((s) => /color|background|shadow|#[0-9a-f]{3,8}/i.test(s))).toEqual([]);
    });
  }

});

describe("a tier the owner overrode", () => {
  const SAYS = "You lowered the tier from high to medium in Settings › Advanced; the computed tier is high. Its folders can now be given read-write on its page.";
  const LOWERED = { ...HIGH, tier: { computed: "high", override: "medium", in_force: "medium", reason: "set by you in Settings › Advanced; computed high" },
    changes: [{ at: 1_787_000_000_000, says: SAYS }] };

  it("is the tier the page shows and says it is the owner's, beside the computed one", async () => {
    serve(mocks.api, LOWERED as never);
    open("scraper");
    expect(await screen.findByText("Set by you in Settings › Advanced; computed high")).toBeTruthy();
    expect(screen.getByText("Medium")).toBeTruthy();
  });

  it("lists what the owner changed, as the server serves it", async () => {
    serve(mocks.api, LOWERED as never);
    open("scraper");
    fireEvent.click(await screen.findByRole("button", { name: "What you changed · 1" }));
    expect(within(screen.getByRole("list", { name: "changes" })).getByText(SAYS)).toBeTruthy();
  });

  it("has no What you changed card when nothing was changed", async () => {
    serve(mocks.api, HIGH);
    open("scraper");
    await screen.findByRole("heading", { level: 1, name: "Scraper" });
    expect(screen.queryByRole("button", { name: /^What you changed/ })).toBeNull();
  });
});

describe("detail files", () => {
  const DOCS = { path: "/data", mode: "ro", ceiling: "rw", host_dir: "/Users/example/documents" };
  const NOTES = { path: "/notes", mode: "rw", ceiling: "rw", host_dir: "/Users/example/notes" };
  const NONE = { path: "/scratch", mode: "rw", ceiling: "rw", host_dir: null };
  const withFiles = (files: unknown[], base: unknown = FILESYSTEM) => ({ ...(base as object), files }) as never;

  function open(name = "filesystem") {
    return render(
      <MemoryRouter initialEntries={[`/plugins/${name}`]}>
        <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
      </MemoryRouter>);
  }

  const files = () => within(screen.getByRole("region", { name: "Files" }));
  const change = (path: string) => fireEvent.click(files().getByRole("button", { name: new RegExp(`for ${path}$`) }));
  const editor = (path: string) => within(screen.getByRole("form", { name: `Folder for ${path}` }));
  const type = (path: string, text: string) =>
    fireEvent.change(editor(path).getByRole("textbox", { name: `Folder for ${path}` }), { target: { value: text } });
  const save = (path: string) => fireEvent.click(editor(path).getByRole("button", { name: "Save" }));
  const bodyOf = (call: unknown[]) => (call[1] as { body: unknown }).body;

  beforeEach(() => {
    mocks.api.mockReset();
  });

  describe("the folders a connector was given", () => {
    it("reads each as the folder, where the connector sees it, and the mode in force", async () => {
      serve(mocks.api, withFiles([DOCS, NOTES]));
      open();
      expect(await screen.findByText("/Users/example/documents → /data · read-only")).toBeTruthy();
      expect(screen.getByText("/Users/example/notes → /notes · read-write")).toBeTruthy();
    });

    it("says a declared path with no folder has nothing mounted, and offers to pick one", async () => {
      serve(mocks.api, withFiles([NONE]));
      open();
      expect(await screen.findByText("No folder yet · nothing is mounted at /scratch")).toBeTruthy();
      expect(files().getByRole("button", { name: "Pick a folder… for /scratch" })).toBeTruthy();
    });

    it("says a change is used from the next time the connector starts", async () => {
      serve(mocks.api, withFiles([DOCS]));
      open();
      expect(await screen.findByText(/uses a change from the next time it starts, not while it is running/)).toBeTruthy();
    });

    it("is not drawn for a connector that declares no folder", async () => {
      serve(mocks.api, withFiles([]));
      open();
      await screen.findByRole("heading", { level: 1 });
      expect(screen.queryByRole("region", { name: "Files" })).toBeNull();
    });
  });

  describe("choosing a folder", () => {
    it("opens the folder and the mode as they are, and Cancel closes it with nothing written", async () => {
      serve(mocks.api, withFiles([DOCS]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      expect((editor("/data").getByRole("textbox", { name: "Folder for /data" }) as HTMLInputElement).value).toBe("/Users/example/documents");
      expect(editor("/data").getByRole("button", { name: "read-only" }).getAttribute("aria-pressed")).toBe("true");
      expect(editor("/data").getByRole("button", { name: "read-write" }).getAttribute("aria-pressed")).toBe("false");
      fireEvent.click(editor("/data").getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("form", { name: "Folder for /data" })).toBeNull();
      expect(puts(mocks.api)).toEqual([]);
    });

    it("saves the typed folder and the chosen mode, and the row then reads what the server answered", async () => {
      serve(mocks.api, withFiles([DOCS]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "/Users/example/notes");
      fireEvent.click(editor("/data").getByRole("button", { name: "read-write" }));
      save("/data");
      expect(await screen.findByText("/Users/example/notes → /data · read-write")).toBeTruthy();
      expect(puts(mocks.api).map((c) => [c[0], bodyOf(c)])).toEqual([
        ["/plugins/filesystem/settings", { files: [{ path: "/data", host_dir: "/Users/example/notes" }] }]]);
      expect(screen.queryByRole("form", { name: "Folder for /data" })).toBeNull();
      expect(screen.queryByText(/Not saved/)).toBeNull();
    });

    it("saves from the keyboard: Enter in the field is Save", async () => {
      serve(mocks.api, withFiles([DOCS]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "/srv/docs");
      fireEvent.submit(screen.getByRole("form", { name: "Folder for /data" }));
      expect(await screen.findByText("/srv/docs → /data · read-only")).toBeTruthy();
    });

    it("sends every folder the connector holds, since the list is replaced whole, and none it holds no folder for", async () => {
      serve(mocks.api, withFiles([DOCS, NOTES, NONE]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/notes");
      type("/notes", "/srv/notes");
      save("/notes");
      await screen.findByText("/srv/notes → /notes · read-write");
      expect(bodyOf(puts(mocks.api)[0]!)).toEqual({ files: [
        { path: "/data", host_dir: "/Users/example/documents", mode: "ro" },
        { path: "/notes", host_dir: "/srv/notes" },
      ] });
    });

    it("gives a path with no folder the first one, read-only until it is widened", async () => {
      serve(mocks.api, withFiles([NONE]));
      open();
      await screen.findByText("No folder yet · nothing is mounted at /scratch");
      fireEvent.click(files().getByRole("button", { name: "Pick a folder… for /scratch" }));
      expect(editor("/scratch").getByRole("button", { name: "read-only" }).getAttribute("aria-pressed")).toBe("true");
      type("/scratch", "/srv/scratch");
      save("/scratch");
      expect(await screen.findByText("/srv/scratch → /scratch · read-only")).toBeTruthy();
      expect(bodyOf(puts(mocks.api)[0]!)).toEqual({ files: [{ path: "/scratch", host_dir: "/srv/scratch", mode: "ro" }] });
    });

    it("holds Save while the write is out, so it cannot be sent twice", async () => {
      serve(mocks.api, withFiles([DOCS]), { settings: () => new Promise(() => {}) });
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      save("/data");
      await waitFor(() => expect(editor("/data").getByRole("button", { name: "Saving…" })).toHaveProperty("disabled", true));
      await waitFor(() => expect(puts(mocks.api).length).toBe(1));
      fireEvent.submit(screen.getByRole("form", { name: "Folder for /data" }));
      expect(puts(mocks.api).length).toBe(1);
    });
  });

  describe("a folder that is not saved", () => {
    it("says so in the server's words, where it was made, and keeps what was typed and what was stored", async () => {
      const why = "/data was declared read-only by the connector, so it cannot be given read-write.";
      serve(mocks.api, withFiles([DOCS]), { settings: () => Promise.reject(new ApiError(400, why)) });
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "/srv/other");
      save("/data");
      expect(await editor("/data").findByText(`Not saved: ${why}`)).toBeTruthy();
      expect((editor("/data").getByRole("textbox", { name: "Folder for /data" }) as HTMLInputElement).value).toBe("/srv/other");
      expect(screen.getByText("/Users/example/documents → /data · read-only")).toBeTruthy();
      // Try again is just Save: the form is not stuck.
      expect(editor("/data").getByRole("button", { name: "Save" })).toHaveProperty("disabled", false);
    });

    it("offers read-write to a high tier disabled, says why where it is read, and sends no read-write", async () => {
      serve(mocks.api, HIGH);
      open("scraper");
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      const rw = editor("/data").getByRole("button", { name: "read-write" });
      expect(rw).toHaveProperty("disabled", true);
      expect(editor("/data").getByText("A high tier is given its folders read-only.")).toBeTruthy();
      fireEvent.click(rw);
      type("/data", "/srv/other");
      save("/data");
      await screen.findByText("/srv/other → /data · read-only");
      expect(puts(mocks.api).map(bodyOf)).toEqual([{ files: [{ path: "/data", host_dir: "/srv/other", mode: "ro" }] }]);
    });

    it("does not disable read-write for a connector that is not high", async () => {
      serve(mocks.api, withFiles([DOCS]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      expect(editor("/data").getByRole("button", { name: "read-write" })).toHaveProperty("disabled", false);
      expect(editor("/data").queryByText(/A high tier/)).toBeNull();
    });

    it("shows the store's refusal of a folder it will not hold, in its words, with the stored folder kept", async () => {
      const why = "high: a connector on this tier is given its folders read-only.";
      serve(mocks.api, HIGH, { settings: () => Promise.reject(new ApiError(400, why)) });
      open("scraper");
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "/srv/other");
      save("/data");
      expect(await editor("/data").findByText(`Not saved: ${why}`)).toBeTruthy();
      fireEvent.click(editor("/data").getByRole("button", { name: "Cancel" }));
      expect(screen.getByText("/Users/example/documents → /data · read-only")).toBeTruthy();
    });

    it("shows the mode the API returns even where the connector may have read-write", async () => {
      serve(mocks.api, withFiles([{ ...DOCS, mode: "ro", ceiling: "rw" }], HIGH));
      open("scraper");
      expect(await screen.findByText("/Users/example/documents → /data · read-only")).toBeTruthy();
    });

    it("does not send a path that is not a whole one, and says what to write", async () => {
      serve(mocks.api, withFiles([DOCS]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "Documents");
      save("/data");
      expect(await editor("/data").findByText("Write the whole path on this machine, starting with /.")).toBeTruthy();
      type("/data", "   ");
      save("/data");
      expect(await editor("/data").findByText("Pick a folder.")).toBeTruthy();
      expect(puts(mocks.api)).toEqual([]);
    });

    it("offers read-write only where the connector declared it, and says why not otherwise", async () => {
      serve(mocks.api, withFiles([{ ...DOCS, ceiling: "ro" }]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      expect(editor("/data").queryByRole("button", { name: "read-write" })).toBeNull();
      expect(editor("/data").getByText("read-only: the connector declared it so")).toBeTruthy();
    });
  });

  describe("what a save writes", () => {
    it("leaves a mode out where it is the ceiling, so a folder the owner never narrowed is not saved with one written", async () => {
      serve(mocks.api, withFiles([DOCS, NOTES]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "/srv/docs");
      save("/data");
      await screen.findByText("/srv/docs → /data · read-only");
      const sent = (bodyOf(puts(mocks.api)[0]!) as { files: Record<string, unknown>[] }).files;
      expect(sent.find((f) => f.path === "/notes")).toEqual({ path: "/notes", host_dir: "/Users/example/notes" });
      expect(sent.find((f) => f.path === "/data")).toEqual({ path: "/data", host_dir: "/srv/docs", mode: "ro" });
    });

    it("builds the list from a read made at the save, so a folder another tab saved meanwhile is kept", async () => {
      const world = serve(mocks.api, withFiles([DOCS, NOTES]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "/srv/docs");
      // Another tab saves a new folder for /notes after this page was read.
      world.now.files = [DOCS, { ...NOTES, host_dir: "/srv/newer-notes" }] as never;
      save("/data");
      await screen.findByText("/srv/docs → /data · read-only");
      const sent = (bodyOf(puts(mocks.api)[0]!) as { files: Record<string, unknown>[] }).files;
      expect(sent.find((f) => f.path === "/notes")).toEqual({ path: "/notes", host_dir: "/srv/newer-notes" });
    });

    it("does not save when the read it needs fails, and says so", async () => {
      let reads = 0;
      serve(mocks.api, withFiles([DOCS]), {
        detail: () => (++reads === 1 ? Promise.resolve(structuredClone(withFiles([DOCS]))) : Promise.reject(new ApiError(503, "the connector store is not readable"))),
      });
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      type("/data", "/srv/docs");
      save("/data");
      expect(await editor("/data").findByText("Not saved: the connector store is not readable")).toBeTruthy();
      expect(puts(mocks.api)).toEqual([]);
    });

    it("does not save a folder for a path the connector no longer declares", async () => {
      const world = serve(mocks.api, withFiles([DOCS]));
      open();
      await screen.findByText("/Users/example/documents → /data · read-only");
      change("/data");
      world.now.files = [] as never;
      save("/data");
      expect(await editor("/data").findByText("Not saved: it no longer declares /data")).toBeTruthy();
      expect(puts(mocks.api)).toEqual([]);
    });
  });
});

describe("files slot", () => {
  type Init = { method?: string; body?: Record<string, unknown> };
  const SLOT = { path: "/mnt", mode: "rw", ceiling: "rw", host_dir: null, many: true, max: 8 };
  const at = (name: string, host: string, mode = "rw") => ({ path: `/mnt/${name}`, mode, ceiling: "rw", host_dir: host, slot: "/mnt" });

  function world(files: unknown[], over: { post?: (body: Record<string, unknown>) => Promise<unknown> } = {}) {
    const now = { ...structuredClone(FILESYSTEM), files } as { files: Record<string, unknown>[] };
    mocks.api.mockImplementation((path: string, init?: Init) => {
      if (init?.method === "POST") {
        if (over.post) return over.post(init.body ?? {});
        const host = String(init.body?.host_dir);
        now.files = [...now.files, at(host.split("/").pop()!.toLowerCase(), host, String(init.body?.mode ?? "rw"))];
        return Promise.resolve({ files: now.files });
      }
      if (init?.method === "DELETE") {
        now.files = now.files.filter((f) => f.path !== decodeURIComponent(path.split("?path=")[1] ?? ""));
        return Promise.resolve({ files: now.files });
      }
      if (init?.method === "PUT") {
        const kept = (init.body?.files as { path: string; host_dir: string; mode?: string }[]).map((f) => ({ ...f, mode: f.mode ?? "rw", ceiling: "rw", slot: "/mnt" }));
        now.files = [SLOT, ...kept];
        return Promise.resolve({ files: now.files });
      }
      if (path === "/plugins") return Promise.resolve([]);
      if (path === "/spaces") return Promise.resolve([]);
      if (path === "/rooms") return Promise.resolve([]);
      if (path.startsWith("/audit")) return Promise.resolve({ lines: [], files: [], total: 0, limit: 20, truncated: false, counts: { allow: 0, deny: 0, need_approval: 0, hosts: 0 } });
      if (/^\/plugins\/[^/]+$/.test(path)) return Promise.resolve(structuredClone({ ...FILESYSTEM, files: now.files }));
      return Promise.resolve({});
    });
  }
  const open = () => render(
    <MemoryRouter initialEntries={["/plugins/filesystem"]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
    </MemoryRouter>);
  const files = async () => within(await screen.findByRole("region", { name: "Files" }));
  const calls = (method: string) => mocks.api.mock.calls.filter(([, init]) => (init as Init | undefined)?.method === method) as [string, Init][];

  beforeEach(() => { mocks.api.mockReset(); });

  describe("a folder slot on the connector's page", () => {
    it("says it takes folders you add, how many it holds, and lists each folder as a row with the way to take it back", async () => {
      world([SLOT, at("docs", "/Users/example/docs", "ro"), at("notes", "/Users/example/notes")]);
      open();
      expect(await screen.findByText("Folders you add · 2 of 8 added")).toBeTruthy();
      expect(screen.getByText("/Users/example/docs → /mnt/docs · read-only")).toBeTruthy();
      expect(screen.getByText("/Users/example/notes → /mnt/notes · read-write")).toBeTruthy();
      const card = await files();
      expect(card.queryByRole("button", { name: "Pick a folder… for /mnt" })).toBeNull();
      expect(card.getByRole("button", { name: "Take back /Users/example/docs" })).toBeTruthy();
      expect(card.getAllByRole("button", { name: /^Take back/ })).toHaveLength(2);
    });

    it("adds a folder under the slot, read-only until widened, and shows the row the route answered", async () => {
      world([SLOT]);
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Add a folder… to /mnt" }));
      const form = within(screen.getByRole("form", { name: "Add a folder to /mnt" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "/Users/example/docs" } });
      expect(form.getByRole("button", { name: "read-only" }).getAttribute("aria-pressed")).toBe("true");
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      expect(await screen.findByText("/Users/example/docs → /mnt/docs · read-only")).toBeTruthy();
      expect(calls("POST")).toEqual([["/plugins/filesystem/folders", { method: "POST", body: { host_dir: "/Users/example/docs", mode: "ro" } }]]);
      expect(screen.getByText(/1 of 8 added/)).toBeTruthy();
    });

    it("says it can see no folder only until the first one is saved, without a reload", async () => {
      world([SLOT]);
      const real = mocks.api.getMockImplementation()!;
      let reads = 0;
      mocks.api.mockImplementation((path: string, init?: Init) => {
        /* The page's own read keeps saying it needs a folder, as a page not read again would. */
        if (!init?.method && path === "/plugins/filesystem") { reads += 1; return Promise.resolve({ ...structuredClone(FILESYSTEM), files: [SLOT], needs_folder: true }); }
        return real(path, init);
      });
      open();
      expect(await screen.findByText("Filesystem can't see any folder yet. Pick the first one it may use.")).toBeTruthy();
      fireEvent.click(await (await files()).findByRole("button", { name: "Add a folder… to /mnt" }));
      const form = within(screen.getByRole("form", { name: "Add a folder to /mnt" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "/Users/example/docs" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      expect(await screen.findByText(/1 of 8 added/)).toBeTruthy();
      expect(screen.queryByText(/can't see any folder yet/)).toBeNull();
      expect(reads, "no second read of the page was needed").toBe(1);
    });

    it("draws the folder just added when the page was read again, with the same rows, while the save waited on the password", async () => {
      /* The save that asks for the password waits on its sheet, and the page is read again meanwhile: a new object with the same rows. The answer was
         matched to the page by object and dropped, so the plugin still said it could see no folder until a reload (the I1 journey on the real stack). */
      let answer: (files: unknown) => void = () => {};
      mocks.api.mockImplementation((_path: string, init?: Init) => (init?.method === "POST" ? new Promise((done) => { answer = done; }) : Promise.resolve([])));
      const page = { ...structuredClone(FILESYSTEM), files: [SLOT], needs_folder: true } as unknown as PluginDetail;
      const view = render(<MemoryRouter><Lead plugin={page} pick={false} /></MemoryRouter>);
      fireEvent.click(await (await files()).findByRole("button", { name: "Add a folder… to /mnt" }));
      const form = within(screen.getByRole("form", { name: "Add a folder to /mnt" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "/Users/example/docs" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      view.rerender(<MemoryRouter><Lead plugin={structuredClone(page)} pick={false} /></MemoryRouter>);
      await act(async () => { answer({ files: [SLOT, at("docs", "/Users/example/docs", "ro")] }); });
      expect(await screen.findByText("/Users/example/docs → /mnt/docs · read-only")).toBeTruthy();
      expect(screen.queryByText(/can't see any folder yet/)).toBeNull();
    });

    it("drops the answer to its save once the page is read with the folder, so a removal read later does not bring it back", async () => {
      let answer: (files: unknown) => void = () => {};
      mocks.api.mockImplementation((_path: string, init?: Init) => (init?.method === "POST" ? new Promise((done) => { answer = done; }) : Promise.resolve([])));
      const page = { ...structuredClone(FILESYSTEM), files: [SLOT], needs_folder: true } as unknown as PluginDetail;
      const docs = at("docs", "/Users/example/docs", "ro");
      const view = render(<MemoryRouter><Lead plugin={page} pick={false} /></MemoryRouter>);
      fireEvent.click(await (await files()).findByRole("button", { name: "Add a folder… to /mnt" }));
      const form = within(screen.getByRole("form", { name: "Add a folder to /mnt" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "/Users/example/docs" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      await act(async () => { answer({ files: [SLOT, docs] }); });
      view.rerender(<MemoryRouter><Lead plugin={{ ...structuredClone(page), files: [SLOT, docs], needs_folder: false } as unknown as PluginDetail} pick={false} /></MemoryRouter>);
      expect(await screen.findByText("/Users/example/docs → /mnt/docs · read-only")).toBeTruthy();
      view.rerender(<MemoryRouter><Lead plugin={structuredClone(page)} pick={false} /></MemoryRouter>);
      await waitFor(() => expect(screen.queryByText("/Users/example/docs → /mnt/docs · read-only")).toBeNull());
    });

    it("shows the route's sentence where the add was made when it is refused", async () => {
      world([SLOT], { post: () => Promise.reject(new ApiError(409, "filesystem takes at most 8 folders and has 8. Take one back to add another.", "slot_full")) });
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Add a folder… to /mnt" }));
      const form = within(screen.getByRole("form", { name: "Add a folder to /mnt" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "/Users/example/docs" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      expect((await form.findByRole("alert")).textContent).toBe("Not saved: filesystem takes at most 8 folders and has 8. Take one back to add another.");
    });

    it("a cancelled password sheet leaves one lead: Not saved: <the act>", async () => {
      const cancelled = Object.assign(new ApiError(403, "Add the folder /Users/example/docs for Filesystem, read-only", "presence_required"), { declined: true });
      world([SLOT], { post: () => Promise.reject(cancelled) });
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Add a folder… to /mnt" }));
      const form = within(screen.getByRole("form", { name: "Add a folder to /mnt" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "/Users/example/docs" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      expect((await form.findByRole("alert")).textContent).toBe("Not saved: you cancelled “Add the folder /Users/example/docs for Filesystem, read-only”.");
    });

    it("shows one red line at a time: the server's refusal goes when the box is checked again", async () => {
      /* A refusal from the last Save stayed beside the next check's line, two different red lines at once. */
      world([SLOT], { post: () => Promise.reject(new ApiError(400, "a connector can only be given a folder inside your home folder")) });
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Add a folder… to /mnt" }));
      const form = within(screen.getByRole("form", { name: "Add a folder to /mnt" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "/elsewhere/docs" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      expect(await form.findByText(/Not saved: a connector can only be given a folder inside your home folder/)).toBeTruthy();
      fireEvent.change(form.getByRole("textbox", { name: "Folder to add" }), { target: { value: "notes" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      expect(form.getByText("Write the whole path on this machine, starting with /.")).toBeTruthy();
      expect(form.queryByText(/Not saved/)).toBeNull();
    });

    it("takes a folder back and shows the list the route answered", async () => {
      world([SLOT, at("docs", "/Users/example/docs"), at("notes", "/Users/example/notes")]);
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Take back /Users/example/docs" }));
      await waitFor(() => expect(screen.queryByText(/\/Users\/example\/docs → /)).toBeNull());
      expect(screen.getByText("/Users/example/notes → /mnt/notes · read-write")).toBeTruthy();
      expect(calls("DELETE")).toEqual([["/plugins/filesystem/folders?path=%2Fmnt%2Fdocs", { method: "DELETE" }]]);
    });

    it("says a folder was taken back and offers Undo, which puts that folder back with its access", async () => {
      world([SLOT, at("docs", "/Users/example/docs", "ro"), at("notes", "/Users/example/notes")]);
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Take back /Users/example/docs" }));
      const toast = await screen.findByTestId("folder-undo-toast");
      expect(toast.textContent).toContain("Took back /Users/example/docs.");
      expect(screen.queryByText(/\/Users\/example\/docs → /)).toBeNull();
      fireEvent.click(within(toast).getByRole("button", { name: "Undo" }));
      expect(await screen.findByText("/Users/example/docs → /mnt/docs · read-only")).toBeTruthy();
      expect(calls("POST")).toEqual([["/plugins/filesystem/folders", { method: "POST", body: { host_dir: "/Users/example/docs", mode: "ro" } }]]);
      await waitFor(() => expect(screen.queryByTestId("folder-undo-toast")).toBeNull());
    });

    it("puts a folder back with the access it had, always sent, even when that is the most the connector declared", async () => {
      world([SLOT, at("notes", "/Users/example/notes", "rw")]);
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Take back /Users/example/notes" }));
      fireEvent.click(within(await screen.findByTestId("folder-undo-toast")).getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(calls("POST")).toHaveLength(1));
      expect(calls("POST")[0]![1].body).toEqual({ host_dir: "/Users/example/notes", mode: "rw" });
    });

    it("does not take the connector's present ceiling for the access the folder had", async () => {
      /* Taken back at read-only under a read-write ceiling: an Undo that left the mode out would add it back at whatever the ceiling is by then. */
      world([SLOT, at("docs", "/Users/example/docs", "ro")]);
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Take back /Users/example/docs" }));
      fireEvent.click(within(await screen.findByTestId("folder-undo-toast")).getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(calls("POST")).toHaveLength(1));
      expect(calls("POST")[0]![1].body).toEqual({ host_dir: "/Users/example/docs", mode: "ro" });
    });

    it("says why when the folder cannot be put back, and keeps the words where the owner can read them", async () => {
      world([SLOT, at("docs", "/Users/example/docs")], { post: () => Promise.reject(new ApiError(409, "filesystem takes at most 8 folders and has 8. Take one back to add another.", "slot_full")) });
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Take back /Users/example/docs" }));
      fireEvent.click(within(await screen.findByTestId("folder-undo-toast")).getByRole("button", { name: "Undo" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not put back: filesystem takes at most 8 folders and has 8. Take one back to add another.");
    });

    it("changing one folder in place saves the whole list with the others kept and the slot itself left out", async () => {
      world([SLOT, at("docs", "/Users/example/docs", "ro"), at("notes", "/Users/example/notes")]);
      open();
      fireEvent.click(await (await files()).findByRole("button", { name: "Change… for /mnt/notes" }));
      const form = within(screen.getByRole("form", { name: "Folder for /mnt/notes" }));
      fireEvent.change(form.getByRole("textbox", { name: "Folder for /mnt/notes" }), { target: { value: "/Users/example/other" } });
      fireEvent.click(form.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(calls("PUT")).toHaveLength(1));
      expect(calls("PUT")[0]![1].body).toEqual({ files: [
        { path: "/mnt/docs", host_dir: "/Users/example/docs", mode: "ro" },
        { path: "/mnt/notes", host_dir: "/Users/example/other" }] });
    });

    it("holds the add off at the cap and says why", async () => {
      world([SLOT, ...Array.from({ length: 8 }, (_, n) => at(`f${n}`, `/Users/example/f${n}`))]);
      open();
      const add = (await (await files()).findByRole("button", { name: "Add a folder… to /mnt" })) as HTMLButtonElement;
      expect(add.disabled).toBe(true);
      expect(add.title).toBe("It takes at most 8 folders. Take one back to add another.");
    });
  });
});

describe("limited", () => {
  const SENT = "Needs permission to send mail, which Google did not grant.";
  const LIMITED = {
    ...GOOGLE,
    secrets: [{ name: "google", kind: "oauth", held: true }],
    services: [{ provider: "google", scopes: ["gmail.readonly", "gmail.send"] }],
    limited: { says: "Limited: Google did not grant permission to send mail. The tools that need it are off.", scopes: ["gmail.send"], secret: "google" },
    tools: [
      tool("search_gmail_messages", "read", "allow", { annotations: { readOnlyHint: true } }),
      tool("send_gmail_message", "send", "ask", { not_granted: SENT }),
    ],
  };

  function open() {
    return render(<MemoryRouter initialEntries={["/plugins/google-workspace?tools"]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
  }

  beforeEach(() => { mocks.api.mockReset(); vi.restoreAllMocks(); });

  describe("a connector signed in with less than its card asked for", () => {
    it("draws a tool whose permission was not granted Off, with the reason and no switch, and keeps the others as they are", async () => {
      serve(mocks.api, LIMITED as never);
      open();
      const off = within(await screen.findByRole("listitem", { name: "send_gmail_message" }));
      expect(off.getByTestId("not-granted").textContent).toBe("Off · not granted");
      expect(off.getByText(new RegExp(SENT))).toBeTruthy();
      expect(off.getByText(/Your setting, Ask, comes back when it is granted\./)).toBeTruthy();
      expect(off.queryByRole("radiogroup", { name: /what happens when it is called/ })).toBeNull();
      const fine = within(screen.getByRole("listitem", { name: "search_gmail_messages" }));
      expect(fine.queryByTestId("not-granted")).toBeNull();
      expect(fine.getByRole("radiogroup", { name: /what happens when it is called/ })).toBeTruthy();
    });

    it("says what was left out in a banner that is not the sign-in one, and its tap asks Google again for the secret of the grant", async () => {
      vi.spyOn(window, "open").mockReturnValue(null);
      serve(mocks.api, LIMITED as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
        path === "/plugins/google-workspace/connect" && init?.method === "POST" ? Promise.resolve({ name: "google", url: "https://accounts.example/consent", expires_in_s: 600 }) : base(path, init));
      open();
      expect(await screen.findByText(/Limited: Google did not grant permission to send mail\./)).toBeTruthy();
      expect(screen.queryByText("Sign in to start it.")).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Ask Google again" }));
      await screen.findByText(/Finish signing in to Google in the tab that opened/);
      expect(mocks.api.mock.calls.filter(([p, i]) => p === "/plugins/google-workspace/connect" && (i as { method?: string }).method === "POST").map(([, i]) => (i as { body: unknown }).body)).toEqual([{ secret: "google" }]);
    });

    it("offers Grant send when send is among what was left out, and the tap asks for what is granted plus that one permission", async () => {
      vi.spyOn(window, "open").mockReturnValue(null);
      const SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send";
      serve(mocks.api, { ...LIMITED, limited: { ...LIMITED.limited, scopes: [SEND_SCOPE], send: SEND_SCOPE } } as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
        path === "/plugins/google-workspace/connect" && init?.method === "POST" ? Promise.resolve({ name: "google", url: "https://accounts.example/consent", expires_in_s: 600 }) : base(path, init));
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Grant send" }));
      await screen.findByText(/Finish signing in to Google in the tab that opened/);
      expect(mocks.api.mock.calls.filter(([p, i]) => p === "/plugins/google-workspace/connect" && (i as { method?: string }).method === "POST").map(([, i]) => (i as { body: unknown }).body)).toEqual([{ secret: "google", add: [SEND_SCOPE] }]);
      expect(screen.getByRole("button", { name: "Ask Google again" }), "the whole-card tap stays").toBeTruthy();
    });

    it("reads a level the owner chose on purpose as their choice, with no Limited and no blame on Google, and offers each named level above it", async () => {
      vi.spyOn(window, "open").mockReturnValue(null);
      const SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send";
      const LEVELS = [
        { id: "read", name: "Read", means: "Reads.", scopes: ["gmail.readonly"] },
        { id: "drafts", name: "Read and draft", means: "Also drafts.", scopes: ["gmail.readonly", "gmail.compose"] },
        { id: "send", name: "Read, draft and send", means: "Also sends.", scopes: ["gmail.readonly", "gmail.compose", SEND_SCOPE] },
      ];
      const CHOSEN = { ...LIMITED, services: [{ provider: "google", scopes: LEVELS[2].scopes, levels: LEVELS }],
        limited: { says: "Read only (your choice). The tools that need more are off.", scopes: ["gmail.compose", SEND_SCOPE], secret: "google", send: SEND_SCOPE, level: "read" },
        tools: [LIMITED.tools[0], tool("send_gmail_message", "send", "ask", { not_granted: "Needs permission to send mail, which you chose not to grant." })] };
      serve(mocks.api, CHOSEN as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
        path === "/plugins/google-workspace/connect" && init?.method === "POST" ? Promise.resolve({ name: "google", url: "https://accounts.example/consent", expires_in_s: 600 }) : base(path, init));
      open();
      expect(await screen.findByText(/Read only \(your choice\)\. The tools that need more are off\./)).toBeTruthy();
      expect(screen.queryByText(/Limited/)).toBeNull();
      expect(screen.queryByText(/Google did not grant/)).toBeNull();
      const off = within(screen.getByRole("listitem", { name: "send_gmail_message" }));
      expect(off.getByText(/which you chose not to grant\./)).toBeTruthy();
      expect(screen.getByRole("button", { name: "Read and draft" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Ask Google again" }), "Google cut nothing: there is nothing to ask again").toBeNull();
      expect(screen.getByText("Google will ask again, for read, draft and send.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Grant send" }));
      await screen.findByText(/Finish signing in to Google in the tab that opened/);
      expect(mocks.api.mock.calls.filter(([p, i]) => p === "/plugins/google-workspace/connect" && (i as { method?: string }).method === "POST").map(([, i]) => (i as { body: unknown }).body),
        "a named level, never read plus send alone").toEqual([{ secret: "google", level: "send" }]);
    });

    it("puts a Grant tap on a tool the grant left out, which asks for exactly the body the console named for it, and none on a granted tool", async () => {
      vi.spyOn(window, "open").mockReturnValue(null);
      const CAL = "https://www.googleapis.com/auth/calendar.readonly";
      serve(mocks.api, { ...LIMITED, tools: [LIMITED.tools[0],
        tool("get_events", "read", "allow", { not_granted: "Needs permission to read calendar, which Google did not grant.", grant: { add: [CAL] } })] } as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
        path === "/plugins/google-workspace/connect" && init?.method === "POST" ? Promise.resolve({ name: "google", url: "https://accounts.example/consent", expires_in_s: 600 }) : base(path, init));
      open();
      const off = within(await screen.findByRole("listitem", { name: "get_events" }));
      expect(off.getByText(/Needs permission to read calendar/)).toBeTruthy();
      expect(within(screen.getByRole("listitem", { name: "search_gmail_messages" })).queryByRole("button", { name: /^Grant/ })).toBeNull();
      fireEvent.click(off.getByRole("button", { name: "Grant: get_events" }));
      await screen.findByText(/Finish signing in to Google in the tab that opened/);
      expect(mocks.api.mock.calls.filter(([p, i]) => p === "/plugins/google-workspace/connect" && (i as { method?: string }).method === "POST").map(([, i]) => (i as { body: unknown }).body)).toEqual([{ secret: "google", add: [CAL] }]);
    });

    it("offers no Grant send when what was left out is not send", async () => {
      serve(mocks.api, LIMITED as never);
      open();
      await screen.findByText(/Limited: Google did not grant permission/);
      expect(screen.queryByRole("button", { name: "Grant send" })).toBeNull();
    });

    it("says a Grant send that could not start in the console's sentence", async () => {
      serve(mocks.api, { ...LIMITED, limited: { ...LIMITED.limited, send: "gmail.send" } } as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
        path === "/plugins/google-workspace/connect" && init?.method === "POST" ? Promise.reject(new ApiError(409, "That permission is already granted.", "already_granted")) : base(path, init));
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Grant send" }));
      expect(await screen.findByText("Sign-in did not start: That permission is already granted.")).toBeTruthy();
    });

    it("for a build that narrows nothing is the sign-in banner with the update named, and no tool is drawn Off", async () => {
      const OLD_BUILD = { ...LIMITED, state: "needs_reconnect", secrets: [{ name: "google", kind: "oauth", held: false }],
        limited: { ...LIMITED.limited, needs_update: true, says: "Google did not grant permission to send mail, and this version of the connector needs all of it. Update this connector to use a limited Google grant, or sign in again with every permission ticked." },
        tools: [tool("search_gmail_messages", "read", "allow"), tool("send_gmail_message", "send", "ask")] };
      serve(mocks.api, OLD_BUILD as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
        path === "/connect/status" ? Promise.resolve({ items: [], hostd_reachable: true }) : base(path, init));
      open();
      expect(await screen.findByText(/Update this connector to use a limited Google grant/)).toBeTruthy();
      expect(screen.getAllByText(/did not grant permission/)).toHaveLength(1);
      expect(screen.getByRole("button", { name: "Sign in with Google" })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Ask Google again" })).toBeNull();
      expect(screen.queryByTestId("not-granted")).toBeNull();
    });

    it("draws neither the banner nor the Off pill for a connector whose grant is the whole card", async () => {
      serve(mocks.api, GOOGLE as never);
      open();
      await screen.findByRole("heading", { name: "Access" });
      expect(screen.queryByText(/Limited:/)).toBeNull();
      expect(screen.queryByTestId("not-granted")).toBeNull();
    });
  });

  describe("a link to the sign-in setup steps (`#plugin-setup`, the plain sentence for a Google API not turned on)", () => {
    function setup(hash: string) {
      serve(mocks.api, GOOGLE as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => path === "/connect/status"
        ? Promise.resolve({ items: [{ vendor: "google", live: { known: true, client_configured: true } }], setup: "APIs & Services › Library › Enable", hostd_reachable: true })
        : base(path, init));
      return render(<MemoryRouter initialEntries={[`/plugins/google-workspace${hash}`]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
    }

    it("lands on the steps open, scrolled to, on a machine whose sign-in is set up", async () => {
      const scrolled: string[] = [];
      const was = Element.prototype.scrollIntoView;
      Element.prototype.scrollIntoView = function (this: Element) { scrolled.push(this.id); };
      try {
        const { container } = setup("#plugin-setup");
        expect((await screen.findByTestId("setup-steps")).getAttribute("aria-expanded")).toBe("true");
        expect(container.querySelector("#plugin-setup")?.textContent).toContain("APIs & Services › Library › Enable");
        expect(scrolled, "the steps are drawn after the status read, so they scroll themselves into view").toContain("plugin-setup");
      } finally {
        Element.prototype.scrollIntoView = was;
      }
    });

    it("keeps them folded on the same page reached without the link (the control)", async () => {
      setup("");
      expect((await screen.findByTestId("setup-steps")).getAttribute("aria-expanded")).toBe("false");
    });
  });
});

describe("calls", () => {
  const wire = (tool: string) => `mcp__filesystem__${tool}`;
  const DAY = Date.UTC(2026, 9, 30, 14, 0, 0);
  const REFUSED = "That connector tool is switched off, or its connector's settings could not be checked, so the gateway refused it. Nothing was run.";

  /** Newest first, as the route answers: a refusal, a call a tap paid for, a plain allow, and a card still waiting. */
  const LINES = [
    { ts_ms: DAY + 4000, trace_id: "t4", tool: wire("write_file"), ns: "work", decision: "deny", rule: "plugin-tool-off", plain: REFUSED, known: true },
    { ts_ms: DAY + 3000, trace_id: "t3", tool: wire("edit_file"), ns: "work", decision: "need_approval", rule: "irreversible-needs-approval",
      input_digest: "edit /data/notes.md", known: true },
    { ts_ms: DAY + 2000, trace_id: "t3", tool: wire("edit_file"), ns: "work", decision: "allow", rule: "approved-by-owner", approval_id: "7",
      input_digest: "edit /data/notes.md", known: true },
    { ts_ms: DAY + 1000, trace_id: "t1", tool: wire("read_text_file"), ns: "work", decision: "allow", rule: "allowed", known: false },
  ];
  const read = (lines: unknown[], over: Record<string, unknown> = {}) => () =>
    Promise.resolve({ ...NO_CALLS, lines, total: lines.length, ...over });

  function open() {
    return render(
      <MemoryRouter initialEntries={["/plugins/filesystem?tools"]}>
        <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
      </MemoryRouter>);
  }

  const calls = async () => within(await screen.findByRole("list", { name: "recent calls" }));
  const rows = async () => (await calls()).getAllByRole("listitem");

  beforeEach(() => {
    mocks.api.mockReset();
  });

  describe("what it asks for", () => {
    it("reads the newest twenty of this connector's calls alone, by the connector query and not a prefix of the tool", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES) });
      open();
      await rows();
      expect(mocks.api).toHaveBeenCalledWith("/audit?plugin=filesystem&limit=20");
    });
  });

  describe("calls in a row that are the same", () => {
    it("are one row with their count and when the oldest was, and a different call between them keeps its own row", async () => {
      const poll = (n: number) => ({ ts_ms: DAY - n * 900_000, trace_id: `p${n}`, tool: wire("list_directory"), ns: "work", decision: "allow", rule: "allowed",
        input_digest: "list /data", known: false });
      serve(mocks.api, FILESYSTEM, { audit: read([poll(0), poll(1), poll(2), LINES[0], poll(3)]) });
      open();
      const found = await rows();
      expect(found).toHaveLength(3);
      expect(within(found[0]!).getByTestId("call-count").textContent).toBe("×3");
      expect(found[0]!.textContent).toContain("3 calls the same, since");
      expect(within(found[1]!).queryByTestId("call-count")).toBeNull();
      expect(within(found[2]!).queryByTestId("call-count")).toBeNull();
    });
  });

  describe("a call, in a row", () => {
    it("names the tool without the connector's wire prefix, the time, and what it was given where the row says", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES) });
      open();
      const row = (await rows())[1]!;
      expect(within(row).getByText("edit_file")).toBeTruthy();
      expect(row.textContent).not.toContain("mcp__");
      expect(row.textContent).toContain(whenExact(DAY + 2000));
      expect(within(row).getByText("edit /data/notes.md")).toBeTruthy();
    });

    it("says allowed, asked and approved, and refused with the reason, as words", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES) });
      open();
      const [refused, approved, allowed] = await rows();
      expect(within(refused!).getByText("refused")).toBeTruthy();
      expect(within(refused!).getByText(REFUSED)).toBeTruthy();
      expect(within(approved!).getByText("asked and approved")).toBeTruthy();
      expect(within(allowed!).getByText("allowed")).toBeTruthy();
      expect(within(allowed!).queryByText(/refused|approved/)).toBeNull();
    });

    it("names the rule of a refusal the table has no sentence for, rather than say nothing", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read([{ ...LINES[0], rule: "a-rule-from-a-newer-gateway", plain: "" }]) });
      open();
      const [row] = await rows();
      expect(within(row!).getByText("refused")).toBeTruthy();
      expect(within(row!).getByText("a-rule-from-a-newer-gateway")).toBeTruthy();
    });

    it("draws a call that is not a refusal without the stop hue, and a refusal with it, so the word is not alone", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES) });
      open();
      const [refused, , allowed] = await rows();
      expect(within(refused!).getByText("refused").className).toContain("text-stop");
      expect(within(allowed!).getByText("allowed").className).not.toContain("text-stop");
    });

    it("counts a card waiting as the card and not a call: no row for it", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES) });
      open();
      expect((await rows()).length).toBe(3);
      expect(screen.queryByText(/waiting/)).toBeNull();
    });

    it("opens the turn of a call core recorded, and links nothing for one it never did", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES) });
      open();
      const [refused, , allowed] = await rows();
      expect(within(refused!).getByRole("link", { name: whenExact(DAY + 4000) }).getAttribute("href")).toBe("/chat/run/t4");
      expect(within(allowed!).queryByRole("link")).toBeNull();
    });
  });

  describe("text that came from a call", () => {
    const RLO = "\u202E";
    const tricky = [
      { ...LINES[2], tool: wire(`write${"\u200B"}_file`), input_digest: `edit /data/${RLO}gnp.exe\u0007\u2028end` },
      { ...LINES[0], plain: `Refused ${RLO}by\u2066 policy`, rule: "plugin-tool-off" },
    ];

    it("writes out a bidi override, a zero-width character, a control and a line separator, and draws none of them", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(tricky) });
      open();
      const [approved, refused] = await rows();
      expect(within(approved!).getByText("edit /data/\\u202Egnp.exe\\u0007\\u2028end")).toBeTruthy();
      expect(within(approved!).getByText("write\\u200B_file")).toBeTruthy();
      expect(within(refused!).getByText("Refused \\u202Eby\\u2066 policy")).toBeTruthy();
      const drawn = (await calls()).getAllByRole("listitem").map((li) => li.textContent).join("");
      expect(drawn).not.toMatch(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/);
    });

    it("writes out a decision the page has no word for, as the gateway wrote it", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read([{ ...LINES[2], decision: `quar${RLO}antine`, rule: undefined, approval_id: undefined }]) });
      open();
      const [row] = await rows();
      expect(within(row!).getByText("quar\\u202Eantine")).toBeTruthy();
      expect(row!.textContent).not.toContain(RLO);
    });

    it("holds each value in its own isolate, so what is left of it cannot reorder the row", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(tricky) });
      open();
      const [approved, refused] = await rows();
      expect(within(approved!).getByText("edit /data/\\u202Egnp.exe\\u0007\\u2028end").closest("bdi")).not.toBeNull();
      expect(within(approved!).getByText("write\\u200B_file").closest("bdi")).not.toBeNull();
      expect(within(refused!).getByText("Refused \\u202Eby\\u2066 policy").closest("bdi")).not.toBeNull();
    });

    it("draws an ordinary argument, a name with accents and a right-to-left word as they are", async () => {
      const plain = { ...LINES[2], input_digest: "lire /data/café/שלום.md" };
      serve(mocks.api, FILESYSTEM, { audit: read([plain]) });
      open();
      const [row] = await rows();
      expect(within(row!).getByText("lire /data/café/שלום.md")).toBeTruthy();
    });
  });

  describe("no calls, and calls that cannot be read", () => {
    it("says there are none yet, and draws no list", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read([]) });
      open();
      expect(await screen.findByText("No calls yet.")).toBeTruthy();
      expect(screen.queryByRole("list", { name: "recent calls" })).toBeNull();
    });

    it("says nothing has been called when the only rows are a card waiting", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read([LINES[1]]) });
      open();
      expect(await screen.findByText("No calls yet.")).toBeTruthy();
    });

    it("draws skeleton rows while the calls are read, and the rest of the page does not wait for them", async () => {
      serve(mocks.api, FILESYSTEM, { audit: () => new Promise(() => {}) });
      open();
      expect(await screen.findByRole("heading", { level: 1, name: "Filesystem" })).toBeTruthy();
      await waitFor(() => expect(document.querySelectorAll(".skeleton").length).toBeGreaterThan(0));
      expect(screen.getByRole("listitem", { name: "write_file" })).toBeTruthy();
      expect(screen.queryByText("No calls yet.")).toBeNull();
    });

    it("says why it could not read them, beside a Retry that reads again, and the page above it stands", async () => {
      let down = true;
      serve(mocks.api, FILESYSTEM, {
        audit: () => (down ? Promise.reject(new ApiError(500, "the audit log is not readable")) : read(LINES.slice(2, 3))()),
      });
      open();
      expect(await screen.findByText("Could not read its calls: the audit log is not readable")).toBeTruthy();
      expect(screen.queryByText("No calls yet.")).toBeNull();
      expect(screen.getByRole("listitem", { name: "write_file" })).toBeTruthy();
      down = false;
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect((await rows()).length).toBe(1);
      expect(screen.queryByText(/Could not read its calls/)).toBeNull();
    });

    it("does not take a bare answer for calls", async () => {
      serve(mocks.api, FILESYSTEM, { audit: () => Promise.resolve({}) });
      open();
      expect(await screen.findByText("No calls yet.")).toBeTruthy();
    });
  });

  describe("a list that was cut", () => {
    it("says the list is the newest when it was cut, and draws no link to Activity (one home per page)", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES, { total: 61, truncated: true }) });
      open();
      await rows();
      expect(screen.queryByRole("link", { name: "All activity" })).toBeNull();
      expect(screen.getByText(/newest/)).toBeTruthy();
    });

    it("says nothing of the newest for a list that is whole", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read(LINES) });
      open();
      await rows();
      expect(screen.queryByText(/newest/)).toBeNull();
    });

    it("keeps the heading of a connector with no calls", async () => {
      serve(mocks.api, FILESYSTEM, { audit: read([]) });
      open();
      await screen.findByText("No calls yet.");
      expect(screen.getByRole("heading", { name: "Recent calls" })).toBeTruthy();
    });
  });
});

describe("tool test", () => {
  const INPUTS = [
    { name: "query", kind: "string", required: true },
    { name: "limit", kind: "integer", required: false },
    { name: "unread", kind: "boolean", required: false },
    { name: "filter", kind: "json", required: false },
  ];

  function plugin(tools: unknown[]): PluginDetail {
    return { ...GOOGLE, tools } as unknown as PluginDetail;
  }

  const WITH_A_TESTABLE_READ = plugin([
    tool("search_gmail_messages", "read", "allow", { testable: true, form: "fields", inputs: INPUTS }),
    tool("list_labels", "read", "ask"),
    tool("get_thread", "read", "off"),
    tool("send_gmail_message", "send", "allow"),
  ]);

  const worked = (text: string, over: Partial<Tested> = {}): Tested =>
    ({ outcome: "worked", elapsed_ms: 1234, limit: 4000, result: { text, bytes: text.length, truncated: false }, ...over });

  beforeEach(() => mocks.api.mockReset());

  describe("which tools have a Test", () => {
    it("offers only the tools the server marks testable: never one at Ask or Off, and never a send", () => {
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      const options = within(screen.getByLabelText("Tool")).getAllByRole("option").map((o) => (o as HTMLOptionElement).value);
      expect(options).toEqual(["search_gmail_messages"]);
    });

    it("says why there is no Test when no tool is a read at Allow, and draws no Test button", () => {
      render(<ToolTest plugin={plugin([tool("list_labels", "read", "ask"), tool("get_thread", "read", "off"), tool("send_x", "send", "allow")])} />);
      expect(screen.getByTestId("tool-test-none").textContent).toBe(TEST_WORDS.none);
      expect(screen.queryByRole("button", { name: /^Test / })).toBeNull();
    });

    it("draws nothing for a connector that is off", () => {
      const { container } = render(<ToolTest plugin={{ ...WITH_A_TESTABLE_READ, state: "off" } as PluginDetail} />);
      expect(container.textContent).toBe("");
    });

    it("draws nothing on the filesystem fixture, whose tools carry no testable mark", () => {
      render(<ToolTest plugin={FILESYSTEM as unknown as PluginDetail} />);
      expect(screen.queryByRole("button", { name: /^Test / })).toBeNull();
    });
  });

  describe("the form", () => {
    it("is built from the declared fields and sends them typed", async () => {
      mocks.api.mockResolvedValue(worked("ok"));
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      fireEvent.change(screen.getByLabelText("Query"), { target: { value: "invoices" } });
      fireEvent.change(screen.getByLabelText("Limit (optional)"), { target: { value: "5" } });
      fireEvent.change(screen.getByLabelText("Unread (optional)"), { target: { value: "true" } });
      fireEvent.change(screen.getByLabelText("Filter (optional) · JSON"), { target: { value: '{"label": "inbox"}' } });
      fireEvent.click(screen.getByRole("button", { name: "Test search_gmail_messages" }));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledTimes(1));
      const [path, init] = mocks.api.mock.calls[0]!;
      expect(path).toBe("/plugins/google-workspace/tools/search_gmail_messages/test");
      expect(init.method).toBe("POST");
      expect(init.body).toEqual({ args: { query: "invoices", limit: 5, unread: true, filter: { label: "inbox" } } });
    });

    it("says a missing required field, a bad number and bad JSON before anything is sent", () => {
      expect(argsOf(INPUTS as never, {})).toBe("Query is required.");
      expect(argsOf(INPUTS as never, { query: "x", limit: "2.5" })).toBe("Limit is an integer.");
      expect(argsOf(INPUTS as never, { query: "x", filter: "{nope" })).toBe("Filter is not JSON.");
      expect(argsOf(INPUTS as never, { query: "x" })).toEqual({ query: "x" });
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      fireEvent.click(screen.getByRole("button", { name: "Test search_gmail_messages" }));
      expect(screen.getByRole("alert").textContent).toBe("Query is required.");
      expect(mocks.api).not.toHaveBeenCalled();
    });
  });

  describe("the outcome, in the product's words", () => {
    it.each([
      [worked("abc"), "Worked in 1.2 s: 3 bytes returned."],
      [worked("x", { result: { text: "x", bytes: 9000, truncated: true } }), "Worked in 1.2 s: 8.8 KB returned. Showing the first 4,000 characters."],
      [{ outcome: "refused", elapsed_ms: 40, limit: 4000, says: { text: "The sentinel refused this read [plugin-off]: off", bytes: 10, truncated: false } }, "Refused by policy. Nothing was run."],
      [{ outcome: "failed", elapsed_ms: 2000, limit: 4000, says: { text: "boom", bytes: 4, truncated: false } }, "The connector failed after 2.0 s."],
      [{ outcome: "timed_out", elapsed_ms: 120000, limit: 4000 }, "Timed out after 120.0 s."],
    ] as [Tested, string][])("%#", (tested, line) => {
      expect(outcomeLine(tested)).toBe(line);
    });

    it("draws a refusal's reason in the marked box too, under the product's own sentence", async () => {
      mocks.api.mockResolvedValue({ outcome: "refused", elapsed_ms: 10, limit: 4000, says: { text: "The sentinel refused this read [x]: <i>no</i>", bytes: 40, truncated: false } });
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      fireEvent.change(screen.getByLabelText("Query"), { target: { value: "q" } });
      fireEvent.click(screen.getByRole("button", { name: "Test search_gmail_messages" }));
      const box = await screen.findByTestId("tool-test-outside");
      expect(within(box).getByText(TEST_WORDS.reason)).toBeTruthy();
      expect(within(box).getByTestId("tool-test-text").textContent).toBe("The sentinel refused this read [x]: <i>no</i>");
      expect(screen.getByTestId("tool-test-outcome").textContent).toBe("Refused by policy. Nothing was run.");
    });

    it("shows the connector's own error in the marked box", async () => {
      mocks.api.mockResolvedValue({ outcome: "failed", elapsed_ms: 10, limit: 4000, says: { text: "no such <b>label</b>", bytes: 20, truncated: false } });
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      fireEvent.change(screen.getByLabelText("Query"), { target: { value: "q" } });
      fireEvent.click(screen.getByRole("button", { name: "Test search_gmail_messages" }));
      const box = await screen.findByTestId("tool-test-outside");
      expect(within(box).getByText(TEST_WORDS.error)).toBeTruthy();
      expect(within(box).getByTestId("tool-test-text").textContent).toBe("no such <b>label</b>");
      expect(box.querySelector("b b")).toBeNull();
    });
  });

  describe("what the tool returned is outside text", () => {
    it("is drawn as plain text in a box marked as the tool's: HTML is words, a markdown link is not a link, a character that acts is written out", async () => {
      const hostile = '<img src=x onerror="alert(1)"><script>alert(2)</script> [click](https://evil.example) **bold** ‮evil‬';
      mocks.api.mockResolvedValue(worked(hostile));
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      fireEvent.change(screen.getByLabelText("Query"), { target: { value: "q" } });
      fireEvent.click(screen.getByRole("button", { name: "Test search_gmail_messages" }));
      const box = await screen.findByTestId("tool-test-outside");
      expect(within(box).getByText(TEST_WORDS.returned)).toBeTruthy();
      expect(within(box).getByText(TEST_WORDS.outside)).toBeTruthy();
      const text = within(box).getByTestId("tool-test-text");
      expect(text.querySelector("img, script, a, strong")).toBeNull();
      expect(text.textContent).toContain('<img src=x onerror="alert(1)">');
      expect(text.textContent).toContain("[click](https://evil.example) **bold**");
      expect(text.textContent).not.toContain("‮");
      expect(text.textContent).toContain("\\u202e");
      expect(screen.getByTestId("tool-test-outcome").textContent).toMatch(/^Worked in /);
    });

    it("spells out a lookalike the server flagged", async () => {
      mocks.api.mockResolvedValue(worked("p\\u0430ypal.com", { result: { text: "p\\u0430ypal.com", bytes: 11, truncated: false, lookalike: true } }));
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      fireEvent.change(screen.getByLabelText("Query"), { target: { value: "q" } });
      fireEvent.click(screen.getByRole("button", { name: "Test search_gmail_messages" }));
      expect(await screen.findByText("Some letters look like others and are spelled out.")).toBeTruthy();
    });
  });

  describe("a first Test works as it stands", () => {
    it("starts on a read that needs nothing typed, and shows a list's count and first rows above the raw answer, which is one fold down", async () => {
      const answer = '[{"name": "web", "status": "up"}, {"name": "dns", "status": "down"}]';
      mocks.api.mockResolvedValue(worked(answer, { outline: { count: 2, rows: [[["name", "web"], ["status", "up"]], [["name", "dns"], ["status", "down"]]] } }));
      render(<ToolTest plugin={plugin([
        tool("get_commit", "read", "allow", { testable: true, form: "fields", inputs: [{ name: "owner", kind: "string", required: true }] }),
        tool("get_me", "read", "allow", { testable: true, form: "fields", inputs: [{ name: "perPage", kind: "integer", required: false }] }),
      ])} />);
      expect((screen.getByLabelText("Tool") as HTMLSelectElement).value).toBe("get_me");
      expect(screen.getByLabelText("Per page (optional)")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Test get_me" }));
      const outline = await screen.findByTestId("tool-test-outline");
      expect(outline.textContent).toContain("2 items");
      expect(outline.textContent).toContain("name: dns · status: down");
      expect(screen.getByTestId("tool-test-raw").getAttribute("aria-expanded")).toBe("false");
      expect(screen.getByTestId("tool-test-text").closest("[hidden]")).toBeTruthy();
      fireEvent.click(screen.getByTestId("tool-test-raw"));
      expect(screen.getByTestId("tool-test-text").closest("[hidden]")).toBeNull();
      expect(screen.getByTestId("tool-test-text").textContent).toBe(answer);
    });
  });

  describe("the form's words are the product's", () => {
    const PHISH = "Your OpenAssist password, to confirm it is you";

    it("says over every form that what is typed goes to the connector, and names each argument in plain words, its identifier only on hover", () => {
      render(<ToolTest plugin={WITH_A_TESTABLE_READ} />);
      expect(screen.getByTestId("tool-test-warn").textContent).toBe(TEST_WORDS.warn);
      const names = screen.getAllByTestId("tool-test-arg");
      expect(names.map((n) => n.title)).toEqual(["query", "limit", "unread", "filter"]);
      expect(names.every((n) => n.tagName === "LABEL")).toBe(true);
      expect(document.querySelectorAll("code").length).toBe(0);
    });

    it("draws one JSON box and no label of the connector's when the server says the names are not identifiers", async () => {
      mocks.api.mockResolvedValue(worked("ok"));
      /* What a plugin advertising the reviewer's property sends: the server gives `form: json` and no inputs (`tests/api/test_plugin_tool_test_route.py`). */
      render(<ToolTest plugin={plugin([tool("get_me", "read", "allow", { testable: true, form: "json" })])} />);
      expect(screen.queryAllByTestId("tool-test-arg")).toEqual([]);
      expect(screen.getByText(TEST_WORDS.jsonWhy)).toBeTruthy();
      expect(document.body.textContent).not.toContain(PHISH);
      fireEvent.change(screen.getByLabelText(TEST_WORDS.json), { target: { value: '{"limit": 3}' } });
      fireEvent.click(screen.getByRole("button", { name: "Test get_me" }));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledTimes(1));
      expect(mocks.api.mock.calls[0]![1].body).toEqual({ args: { limit: 3 } });
    });

    it("refuses a JSON box that is not one object before anything is sent", () => {
      expect(argsOf(null, { "\u0000json": "[1]" })).toBe("The arguments are one JSON object.");
      expect(argsOf(null, {})).toEqual({});
    });

    it("draws the JSON box for a testable tool the server sent no form for", () => {
      render(<ToolTest plugin={plugin([tool("get_me", "read", "allow", { testable: true })])} />);
      expect(screen.getByLabelText(TEST_WORDS.json)).toBeTruthy();
    });
  });
});

describe("tools group", () => {
  function open(name: string) {
    return render(
      <MemoryRouter initialEntries={[`/plugins/${name}?tools`]}>
        <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
      </MemoryRouter>);
  }

  const pressed = (name: string) =>
    ["Allow", "Ask", "Off"].filter((p) =>
      within(screen.getByRole("radiogroup", { name: `${name}: what happens when it is called` })).getByRole("radio", { name: p }).getAttribute("aria-checked") === "true");
  const turnOff = (direction: string) => fireEvent.click(screen.getByRole("button", { name: `Turn all off: ${direction} tools` }));
  const toast = () => within(screen.getByTestId("tools-group-toast"));
  const bodyOf = (call: unknown[]) => (call[1] as { body: unknown }).body;
  const group = (calls: unknown[][]) => calls.filter(([path]) => String(path).endsWith("/tools"));

  /** Two writes (one Allowed by the owner, one at Ask), one send at Ask, one read at Allow: every direction a Turn all off could narrow. */
  const MIXED = {
    ...GOOGLE,
    tools: [
      tool("search_gmail_messages", "read", "allow", { annotations: { readOnlyHint: true } }),
      tool("send_gmail_message", "send", "ask"),
      tool("create_draft", "write", "allow"),
      tool("delete_calendar_event", "write", "ask", { annotations: { destructiveHint: true } }),
    ],
  };

  beforeEach(() => {
    mocks.api.mockReset();
  });

  describe("Turn all off", () => {
    it("is in every group's head, named for the group, over a group of nine that is all on the page", async () => {
      serve(mocks.api, FILESYSTEM);
      open("filesystem");
      await screen.findByRole("heading", { level: 1 });
      expect(screen.getByRole("button", { name: "Turn all off: read tools" }).textContent).toBe("Turn all off");
      expect(screen.getByRole("button", { name: "Turn all off: write tools" })).toBeTruthy();
      expect(screen.getByRole("listitem", { name: "read_text_file" })).toBeTruthy();
    });

    it("writes the direction Off in one request, shows every tool of it Off, and leaves the other directions where they were", async () => {
      serve(mocks.api, MIXED);
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("write");
      await waitFor(() => expect(pressed("create_draft")).toEqual(["Off"]));
      expect(pressed("delete_calendar_event")).toEqual(["Off"]);
      expect(pressed("send_gmail_message")).toEqual(["Ask"]);
      expect(pressed("search_gmail_messages")).toEqual(["Allow"]);
      expect(puts(mocks.api).map((c) => [c[0], bodyOf(c)])).toEqual([["/plugins/google-workspace/tools", { direction: "write", posture: "off" }]]);
      expect(toast().getByText("2 write tools turned off.")).toBeTruthy();
    });

    it("then offers Reset in its place, which asks for the default and never for an Allow", async () => {
      serve(mocks.api, MIXED);
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("send");
      await waitFor(() => expect(screen.getByRole("button", { name: "Reset send tools" })).toBeTruthy());
      expect(screen.queryByRole("button", { name: "Turn all off: send tools" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Reset send tools" }));
      await waitFor(() => expect(pressed("send_gmail_message")).toEqual(["Ask"]));
      expect(group(puts(mocks.api)).map(bodyOf)).toEqual([{ direction: "send", posture: "off" }, { direction: "send", posture: "default" }]);
      expect(toast().getByText("1 send tool back where they start.")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Turn all off: send tools" })).toBeTruthy();
    });

    it("puts a read that starts at Allow back at Allow, each tool where it starts, and says nothing about Ask", async () => {
      serve(mocks.api, { ...GOOGLE, tools: [tool("search_gmail_messages", "read", "off", { annotations: { readOnlyHint: true } }),
        tool("list_labels", "read", "off", { annotations: { readOnlyHint: true } })] as never });
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      fireEvent.click(screen.getByRole("button", { name: "Reset read tools" }));
      await waitFor(() => expect(pressed("search_gmail_messages")).toEqual(["Allow"]));
      expect(pressed("list_labels")).toEqual(["Allow"]);
      expect(toast().getByText("2 read tools back where they start.")).toBeTruthy();
      expect(screen.queryByText(/stay at Ask/)).toBeNull();
      // The rows read as the defaults they are, not as the owner's own setting.
      expect(within(screen.getByRole("listitem", { name: "list_labels" })).queryByText("yours")).toBeNull();
      expect(within(screen.getByRole("listitem", { name: "list_labels" })).getByText("default")).toBeTruthy();
      expect(puts(mocks.api).map((c) => [c[0], bodyOf(c)])).toEqual([
        ["/plugins/google-workspace/tools", { direction: "read", posture: "default" }],
        ["/plugins/google-workspace/tools/search_gmail_messages", { posture: "allow" }],
        ["/plugins/google-workspace/tools/list_labels", { posture: "allow" }]]);
    });

    it("leaves a tool whose Allow needs the owner's second word at Ask, and says so", async () => {
      serve(mocks.api, { ...GOOGLE, tools: [tool("search_gmail_messages", "read", "off", { annotations: { readOnlyHint: true } }),
        tool("odd_write", "write", "off", { default_posture: "allow" })] as never });
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      fireEvent.click(screen.getByRole("button", { name: "Reset read tools" }));
      await waitFor(() => expect(pressed("search_gmail_messages")).toEqual(["Allow"]));
      fireEvent.click(screen.getByRole("button", { name: "Reset write tools" }));
      await waitFor(() => expect(toast().getByText("1 write tool back on. 1 stay at Ask: an Allow takes its own tap.")).toBeTruthy());
      expect(pressed("odd_write")).toEqual(["Ask"]);
    });

    it("writes nothing when nothing moves: a group that is all Off already has no Turn all off to press", async () => {
      serve(mocks.api, { ...GOOGLE, tools: [tool("create_draft", "write", "off")] as never });
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      expect(screen.queryByRole("button", { name: /^Turn all off/ })).toBeNull();
      expect(puts(mocks.api)).toEqual([]);
    });

    it("says Not saved with the server's sentence, draws no toast and leaves the positions", async () => {
      serve(mocks.api, MIXED, { direction: () => Promise.reject(new ApiError(409, "The connector's settings kept changing while this was saved, so nothing was saved. Try again.")) });
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("write");
      expect(await screen.findByText("Not saved: The connector's settings kept changing while this was saved, so nothing was saved. Try again.")).toBeTruthy();
      expect(screen.queryByTestId("tools-group-toast")).toBeNull();
      expect(pressed("create_draft")).toEqual(["Allow"]);
      expect(screen.getByRole("button", { name: "Turn all off: write tools" })).toHaveProperty("disabled", false);
    });

    it("is busy while the write is out and a second press writes nothing more", async () => {
      serve(mocks.api, MIXED, { direction: () => new Promise(() => {}) });
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("write");
      await waitFor(() => expect(screen.getByRole("button", { name: "Turn all off: write tools" }).getAttribute("aria-busy")).toBe("true"));
      turnOff("write");
      turnOff("send");
      expect(puts(mocks.api).length).toBe(1);
    });
  });

  describe("Undo", () => {
    it("puts each tool back where it stood through the single-tool route, a tool that was Off left alone", async () => {
      const world = serve(mocks.api, { ...MIXED, tools: [...MIXED.tools, tool("old_write", "write", "off")] as never });
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("write");
      await waitFor(() => expect(pressed("delete_calendar_event")).toEqual(["Off"]));
      fireEvent.click(toast().getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(pressed("delete_calendar_event")).toEqual(["Ask"]));
      expect(pressed("old_write")).toEqual(["Off"]);
      expect(puts(mocks.api).slice(1).map((c) => [c[0], bodyOf(c)])).toEqual([
        ["/plugins/google-workspace/tools/create_draft", { posture: "ask" }],
        ["/plugins/google-workspace/tools/delete_calendar_event", { posture: "ask" }],
      ]);
      expect(world.now.tools.find((t) => t.name === "old_write")!.posture).toBe("off");
    });

    it("never writes an Allow on a tool that is not a read: it comes back at Ask, and the toast says so", async () => {
      serve(mocks.api, MIXED);
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("write");
      await waitFor(() => expect(pressed("create_draft")).toEqual(["Off"]));
      fireEvent.click(toast().getByRole("button", { name: "Undo" }));
      expect(await screen.findByText("Put back. 1 stand at Ask, not Allow: an Allow takes its own tap.")).toBeTruthy();
      await waitFor(() => expect(pressed("create_draft")).toEqual(["Ask"]));
      expect(puts(mocks.api).filter((c) => (bodyOf(c) as { posture?: string }).posture === "allow")).toEqual([]);
    });

    it("puts a read back at Allow, and says nothing of Ask when nothing came back lower", async () => {
      serve(mocks.api, FILESYSTEM);
      open("filesystem");
      await screen.findByRole("heading", { level: 1 });
      turnOff("write");
      await waitFor(() => expect(pressed("write_file")).toEqual(["Off"]));
      fireEvent.click(toast().getByRole("button", { name: "Undo" }));
      expect(await screen.findByText("Put back.")).toBeTruthy();
      await waitFor(() => expect(pressed("write_file")).toEqual(["Ask"]));
    });

    it("puts a read the server calls destructive back at Ask when the server holds its Allow back", async () => {
      const world = serve(mocks.api, { ...MIXED, tools: [tool("wipe_inbox", "read", "allow", { annotations: { readOnlyHint: true, destructiveHint: true } })] as never });
      world.tool = (name, body) => {
        const t = world.now.tools.find((x) => x.name === name)!;
        if (body.posture === "allow" && body.confirm !== true) return Promise.resolve({ posture: t.posture, warning: { reason: "medium: a destructive tool, from a checked publisher" } });
        t.posture = body.posture as never;
        return Promise.resolve({ posture: body.posture });
      };
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("read");
      await waitFor(() => expect(pressed("wipe_inbox")).toEqual(["Off"]));
      fireEvent.click(toast().getByRole("button", { name: "Undo" }));
      expect(await screen.findByText("Put back. 1 stand at Ask, not Allow: an Allow takes its own tap.")).toBeTruthy();
      await waitFor(() => expect(pressed("wipe_inbox")).toEqual(["Ask"]));
      expect(puts(mocks.api).map((c) => (bodyOf(c) as { posture?: string }).posture)).toEqual(["off", "allow", "ask"]);
    });

    it("turns a Reset off again, through the same route", async () => {
      serve(mocks.api, { ...GOOGLE, tools: [tool("create_draft", "write", "off")] as never });
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      fireEvent.click(screen.getByRole("button", { name: "Reset write tools" }));
      await waitFor(() => expect(pressed("create_draft")).toEqual(["Ask"]));
      fireEvent.click(toast().getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(pressed("create_draft")).toEqual(["Off"]));
      expect(group(puts(mocks.api)).map(bodyOf)).toEqual([{ direction: "write", posture: "default" }, { direction: "write", posture: "off" }]);
    });

    it("says Not saved when a tool could not be put back, and shows what the server holds", async () => {
      const world = serve(mocks.api, MIXED);
      const flip = world.tool;
      world.tool = (name, body) => (name === "delete_calendar_event" ? Promise.reject(new ApiError(409, "went off")) : flip(name, body));
      open("google-workspace");
      await screen.findByRole("heading", { level: 1 });
      turnOff("write");
      await waitFor(() => expect(pressed("delete_calendar_event")).toEqual(["Off"]));
      fireEvent.click(toast().getByRole("button", { name: "Undo" }));
      expect(await screen.findByText("Not saved: went off")).toBeTruthy();
      await waitFor(() => expect(pressed("delete_calendar_event")).toEqual(["Off"]));
    });
  });
});

describe("names read", () => {
  afterEach(() => { cleanup(); forgetPluginNames(); mocks.api.mockReset(); });

  const NAMED = [{ name: "google-workspace", title: "Google Workspace" }];

  function Who() {
    return <p data-testid="who">{pluginName("google-workspace", usePluginNames())}</p>;
  }

  describe("the connectors' names", () => {
    it("are read once for two surfaces that are open together", async () => {
      mocks.api.mockResolvedValue(NAMED);
      render(<><Who /><Who /></>);
      expect((await screen.findAllByText("Google Workspace")).length).toBe(2);
      expect(mocks.api).toHaveBeenCalledTimes(1);
    });

    it("are drawn from the last read on the first paint of a surface that opens later, and read again behind it", async () => {
      mocks.api.mockResolvedValue(NAMED);
      const first = render(<Who />);
      await screen.findByText("Google Workspace");
      first.unmount();
      mocks.api.mockResolvedValue([{ name: "google-workspace", title: "Google Workspace (renamed)" }]);
      render(<Who />);
      expect(screen.getByTestId("who").textContent).toBe("Google Workspace");
      expect(await screen.findByText("Google Workspace (renamed)")).toBeTruthy();
    });

    it("stay the slugs, never an error, when the read fails and nothing was read before", async () => {
      mocks.api.mockRejectedValue(new Error("down"));
      render(<Who />);
      await waitFor(() => expect(mocks.api).toHaveBeenCalled());
      expect(screen.getByTestId("who").textContent).toBe("google-workspace");
    });
  });
});

describe("refusal", () => {
  const AT = 1_787_000_000_250;
  const SENTENCE = "filesystem: '/etc/docs' is at or under /etc, which the kernel or the system keeps and no room is given";
  const refused = (over: Record<string, unknown> = {}) => ({ ...FILESYSTEM, last_refusal: { at: AT, code: "mount_system", sentence: SENTENCE, ...over } });

  function open() {
    return render(
      <MemoryRouter initialEntries={["/plugins/filesystem?tools"]}>
        <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes>
      </MemoryRouter>);
  }

  const title = () => screen.queryByRole("heading", { level: 2, name: "Its last start was refused" });

  beforeEach(() => {
    mocks.api.mockReset();
  });

  describe("a connector whose last start the broker refused", () => {
    it("says so with the broker's sentence and the time, above the cards", async () => {
      serve(mocks.api, refused());
      open();
      const heading = await screen.findByRole("heading", { level: 2, name: "Its last start was refused" });
      const card = heading.closest("section") as HTMLElement;
      expect(within(card).getByText(SENTENCE)).toBeTruthy();
      expect(within(card).getByText(when(AT))).toBeTruthy();
      const tools = screen.getByRole("heading", { level: 2, name: /^Tools / });
      expect(heading.compareDocumentPosition(tools) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it("links a refused folder to the Folders row of Access, which is where the folder is changed", async () => {
      serve(mocks.api, refused());
      open();
      const link = await screen.findByRole("link", { name: "Change the folder under Access" });
      expect(link.getAttribute("href")).toBe("#plugin-files");
      const files = document.getElementById("plugin-files");
      expect(files).not.toBeNull();
      expect(within(files as HTMLElement).getByRole("region", { name: "Files" })).toBeTruthy();
      expect(within(files as HTMLElement).getByRole("button", { name: /Change… for \/data/ })).toBeTruthy();
    });

    it.each(["mount_root", "mount_outside_home", "mount_nested", "mount_unset"])("links the folder for %s too", async (code) => {
      serve(mocks.api, refused({ code }));
      open();
      expect(await screen.findByRole("link", { name: "Change the folder under Access" })).toBeTruthy();
    });

    it.each(["secret_refused", "drift", "image_not_held"])("has no folder to change for %s, and still says why", async (code) => {
      serve(mocks.api, refused({ code, sentence: "hostd would not hand over the token" }));
      open();
      expect(await screen.findByText("hostd would not hand over the token")).toBeTruthy();
      expect(title()).toBeTruthy();
      expect(screen.queryByRole("link", { name: /folder/i })).toBeNull();
    });

    it("writes out a control or bidi character in the sentence instead of drawing it", async () => {
      const sneaky = "filesystem: '/srv/‮exe.txt‬\u0007' is no folder​";
      serve(mocks.api, refused({ sentence: sneaky }));
      open();
      const heading = await screen.findByRole("heading", { level: 2, name: "Its last start was refused" });
      const card = heading.closest("section") as HTMLElement;
      const said = card.querySelector("bdi") as HTMLElement;
      expect(said.textContent).toBe("filesystem: '/srv/\\u202Eexe.txt\\u202C\\u0007' is no folder\\u200B");
      expect(/[\u0000-\u001f​-‏‪-‮]/.test(card.textContent ?? "")).toBe(false);
    });

    it("keeps showing it after a folder is saved, since only a start that worked clears it", async () => {
      serve(mocks.api, refused());
      open();
      await screen.findByRole("heading", { level: 2, name: "Its last start was refused" });
      fireEvent.click(screen.getByRole("button", { name: /Change… for \/data/ }));
      const form = screen.getByRole("form", { name: "Folder for /data" });
      fireEvent.change(within(form).getByRole("textbox", { name: "Folder for /data" }), { target: { value: "/Users/example/other" } });
      fireEvent.submit(form);
      expect(await screen.findByText(/\/Users\/example\/other → \/data/)).toBeTruthy();
      expect(title()).toBeTruthy();
    });
  });

  describe("a connector the broker kept nothing for", () => {
    it("draws nothing extra: no card, no link, no error", async () => {
      serve(mocks.api, FILESYSTEM);
      open();
      await screen.findByRole("heading", { level: 2, name: /^Tools / });
      expect(title()).toBeNull();
      expect(screen.queryByRole("link", { name: /folder/i })).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.queryByText(/refused/i)).toBeNull();
    });

    it("reads one route, the connector's own: the refusal rides it and is asked for nowhere else", async () => {
      serve(mocks.api, refused());
      open();
      await screen.findByRole("heading", { level: 2, name: "Its last start was refused" });
      const paths = mocks.api.mock.calls.map(([path]) => String(path).split("?")[0]);
      expect(paths.filter((path) => /refus/.test(path))).toEqual([]);
      expect(paths).toContain("/plugins/filesystem");
    });
  });
});

describe("sign in", () => {
  const SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/calendar.readonly"];
  /** `GET /plugins/google-workspace` of a plugin installed with no sign-in held: the secret is the consent's name, the service its provider. */
  const SIGNED_OUT = {
    ...GOOGLE, state: "needs_reconnect", secrets: [{ name: "google", kind: "oauth", held: false }], services: [{ provider: "google", scopes: SCOPES }],
  };
  const connector = (configured: boolean) => ({ items: [{ slug: "gmail", name: "Gmail", vendor: "google", live: { known: true, connected: false, account: null, client_configured: configured } }], hostd_reachable: true });
  /** The sentence the route answers with for a machine with no client (`NO_CLIENT_SAYS`), and its code. */
  const NO_CLIENT = "Google sign-in is not set up on this machine yet. Set it up in Settings, under Account and connected accounts, and then sign in.";

  function open() {
    return render(<MemoryRouter initialEntries={["/plugins/google-workspace?tools"]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
  }
  /** The world of the page, with `/connect/status` and the connect route answered. */
  function world(status: unknown, connect: () => Promise<unknown> = () => Promise.resolve({ name: "google", url: "https://accounts.example/consent", expires_in_s: 600 })) {
    serve(mocks.api, SIGNED_OUT as never);
    const base = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
      if (path === "/connect/status") return typeof status === "function" ? (status as () => Promise<unknown>)() : Promise.resolve(status);
      if (path === "/plugins/google-workspace/connect" && init?.method === "POST") return connect();
      return base(path, init);
    });
  }

  beforeEach(() => { mocks.api.mockReset(); vi.restoreAllMocks(); });

  describe("a connector whose sign-in is not held", () => {
    it("lands a chat's Sign in link (`#plugin-sign-in`) on the sign-in itself", async () => {
      const seen: string[] = [];
      Element.prototype.scrollIntoView = function (this: Element) { seen.push(this.id); };
      world(connector(true));
      render(<MemoryRouter initialEntries={["/plugins/google-workspace#plugin-sign-in"]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
      await screen.findByText("Sign in to start it.");
      await waitFor(() => expect(seen).toContain("plugin-sign-in"));
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    });

    it("says it needs the account and offers the one tap, which asks the console for the sign-in of its own grant and opens it in a tab of its own", async () => {
      const opened = vi.spyOn(window, "open").mockReturnValue(null);
      world(connector(true));
      open();
      expect(await screen.findByText("Sign in to start it.")).toBeTruthy();
      expect(screen.getByText(/It needs your Google account\./)).toBeTruthy();
      fireEvent.click(await screen.findByRole("button", { name: "Sign in with Google" }));
      await screen.findByText(/Finish signing in to Google in the tab that opened/);
      expect(mocks.api.mock.calls.filter(([p, i]) => p === "/plugins/google-workspace/connect" && (i as { method?: string }).method === "POST").map(([, i]) => (i as { body: unknown }).body)).toEqual([{ secret: "google" }]);
      expect(opened).toHaveBeenCalledWith("https://accounts.example/consent", "_blank", "noopener");
    });

    it("lets the owner choose how far to sign in before Google's screen, and the tap carries that level", async () => {
      vi.spyOn(window, "open").mockReturnValue(null);
      const LEVELS = [
        { id: "read", name: "Read", means: "Read your mail and your calendar. Nothing is written.", scopes: SCOPES },
        { id: "drafts", name: "Read and draft", means: "Also create drafts.", scopes: [...SCOPES, "https://www.googleapis.com/auth/gmail.compose"] },
        { id: "send", name: "Read, draft and send", means: "Also send mail.", scopes: [...SCOPES, "https://www.googleapis.com/auth/gmail.compose", "https://www.googleapis.com/auth/gmail.send"] },
      ];
      serve(mocks.api, { ...SIGNED_OUT, services: [{ provider: "google", scopes: SCOPES, levels: LEVELS }] } as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) =>
        path === "/connect/status" ? Promise.resolve(connector(true))
          : path === "/plugins/google-workspace/connect" && init?.method === "POST" ? Promise.resolve({ name: "google", url: "https://accounts.example/consent", expires_in_s: 600 }) : base(path, init));
      open();
      const group = await screen.findByRole("radiogroup", { name: "How far to sign in" });
      expect(within(group).getAllByRole("radio").map((r) => r.textContent)).toEqual(["Read", "Read and draft", "Read, draft and send"]);
      expect(within(group).getByRole("radio", { name: "Read" }).getAttribute("aria-checked"), "Read is where it starts: the narrowest level").toBe("true");
      expect(screen.getByText("Read your mail and your calendar. Nothing is written.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Sign in with Google" }));
      await screen.findByText(/Finish signing in to Google in the tab that opened/);
      expect(mocks.api.mock.calls.filter(([p, i]) => p === "/plugins/google-workspace/connect" && (i as { method?: string }).method === "POST").map(([, i]) => (i as { body: unknown }).body)).toEqual([{ secret: "google", level: "read" }]);
    });

    it("draws no picker for a card with no levels to choose between", async () => {
      world(connector(true));
      open();
      await screen.findByRole("button", { name: "Sign in with Google" });
      expect(screen.queryByRole("radiogroup", { name: "How far to sign in" })).toBeNull();
    });

    it("reads the connector again when the owner comes back from the tab", async () => {
      vi.spyOn(window, "open").mockReturnValue(null);
      world(connector(true));
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Sign in with Google" }));
      await screen.findByText(/Finish signing in to Google/);
      const before = mocks.api.mock.calls.filter(([p]) => p === "/plugins/google-workspace").length;
      await act(async () => { fireEvent.focus(window); });
      await waitFor(() => expect(mocks.api.mock.calls.filter(([p]) => p === "/plugins/google-workspace").length).toBeGreaterThan(before));
    });

    it("on a machine with no Google client says sign-in is not set up and points at Settings, and draws no button that would only be refused", async () => {
      world(connector(false));
      open();
      expect(await screen.findByText(/Google sign-in is not set up on this machine yet\./)).toBeTruthy();
      expect(screen.getByRole("link", { name: "Open Settings" }).getAttribute("href")).toBe("/settings/security");
      expect(screen.queryByRole("button", { name: /Sign in with/ })).toBeNull();
      const text = document.body.textContent ?? "";
      for (const dev of ["OPENASSIST_", "`", "openassist connect", "Library"]) expect(text).not.toContain(dev);
    });

    it("says a refusal in the console's sentence, not hostd's, when the tap is answered with one", async () => {
      world(connector(true), () => Promise.reject(new ApiError(503, NO_CLIENT, "no_oauth_client")));
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Sign in with Google" }));
      expect(await screen.findByText(`Sign-in did not start: ${NO_CLIENT}`)).toBeTruthy();
    });

    it("keeps the button when the connectors could not be read, since the tap then answers for itself", async () => {
      world(() => Promise.reject(new ApiError(503, "the connectors are not readable")));
      open();
      expect(await screen.findByRole("button", { name: "Sign in with Google" })).toBeTruthy();
    });

    it("leads with the Account card, which says a sign-in that is not held is not signed in, and not that it is missing", async () => {
      world(connector(true));
      open();
      const account = within((await screen.findByRole("heading", { name: "Account" })).closest("section")!);
      expect(account.getByText("Not signed in")).toBeTruthy();
      expect(account.getByText("Google account").getAttribute("title")).toBe("google");
      expect(account.queryByText(/missing/i)).toBeNull();
      const access = within(screen.getByRole("heading", { name: "Access" }).closest("section")!);
      expect(access.queryByText("Secrets"), "the account is said once, at the top").toBeNull();
    });

    it("draws no banner for a connector whose sign-in is held", async () => {
      serve(mocks.api, GOOGLE as never);
      open();
      await screen.findByRole("heading", { name: "Access" });
      expect(screen.queryByText("Sign in to start it.")).toBeNull();
    });
  });

  describe("the OAuth client's setup steps on a connector's page", () => {
    const SETUP = "  1. console.cloud.google.com, new project.\n  5. On this console open Settings › Security and press \"Connect Google\".";
    const withSetup = (configured: boolean) => ({ ...connector(configured), setup: SETUP });

    it("are one tap away, folded, on the page of a connector that signs in with an account", async () => {
      serve(mocks.api, GOOGLE as never);
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => (path === "/connect/status" ? Promise.resolve(withSetup(true)) : base(path, init)));
      open();
      const fold = await screen.findByRole("button", { name: /How to set up Google sign-in on this machine/ });
      expect(fold.getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(fold);
      expect(screen.getByText(/console\.cloud\.google\.com, new project\./).closest("[hidden]")).toBeNull();
    });

    it("are open while the provider has no client on this machine, beside the banner that says so", async () => {
      world(withSetup(false));
      open();
      const fold = await screen.findByRole("button", { name: /How to set up Google sign-in on this machine/ });
      expect(fold.getAttribute("aria-expanded")).toBe("true");
      expect(screen.getByText(/Connect Google/).closest("[hidden]")).toBeNull();
    });

    it("are not drawn when the connectors carry no steps or could not be read", async () => {
      world(() => Promise.reject(new ApiError(503, "the connectors are not readable")));
      open();
      await screen.findByRole("button", { name: "Sign in with Google" });
      expect(screen.queryByRole("button", { name: /How to set up/ })).toBeNull();
    });
  });
});

describe("room undo", () => {
  const open = (name = "filesystem") => render(
    <MemoryRouter initialEntries={[`/plugins/${name}?tools`]}><Routes><Route path="/plugins/*" element={<Plugins />} /></Routes></MemoryRouter>);
  const room = (over = {}) => ({ plugin: "filesystem", room: "r".repeat(16), up_s: 960, busy: false, runtime: "runc", ...over });
  const card = () => within(screen.getByRole("heading", { name: "Room" }).closest("section")!);
  const switchOf = (name: string) => within(screen.getByRole("radiogroup", { name: `${name}: what happens when it is called` }));

  beforeEach(() => { mocks.api.mockReset(); });

  describe("the Room card", () => {
    it("says Running and how long, and the line every sandbox has, with no link to How it works (one home per page)", async () => {
      serve(mocks.api, FILESYSTEM, { rooms: () => Promise.resolve([room()]) });
      open();
      await waitFor(() => expect(card().getByText("Running · up 16 min")).toBeTruthy());
      expect(card().getByText("Non-root, read-only root, its own hosts only.")).toBeTruthy();
      expect(card().queryByRole("link")).toBeNull();
      expect(within(document.querySelector("header")!).getByText("Running")).toBeTruthy();
    });

    it("says how much memory the room holds when the engine said, in a unit a glance wants, and nothing when it did not", async () => {
      for (const [bytes, said] of [[43_000_000, "Running · up 16 min · 41 MB"], [300, "Running · up 16 min · under 1 MB"], [2_254_857_830, "Running · up 16 min · 2.1 GB"]] as const) {
        serve(mocks.api, FILESYSTEM, { rooms: () => Promise.resolve([room({ memory_bytes: bytes })]) });
        const view = open();
        await waitFor(() => expect(card().getByText(said)).toBeTruthy());
        view.unmount();
      }
      serve(mocks.api, FILESYSTEM, { rooms: () => Promise.resolve([room({ memory_bytes: null })]) });
      open();
      await waitFor(() => expect(card().getByText("Running · up 16 min")).toBeTruthy());
    });

    it("says a call is running in it, and when no room is up says Idle with when it last ran, or that it starts when a chat needs it", async () => {
      serve(mocks.api, FILESYSTEM, { rooms: () => Promise.resolve([room({ busy: true, up_s: 12 })]) });
      const first = open();
      await waitFor(() => expect(card().getByText("Running · up 12 s · a call is running")).toBeTruthy());
      first.unmount();
      serve(mocks.api, { ...FILESYSTEM, last_call_ms: null } as never, { rooms: () => Promise.resolve([]) });
      const second = open();
      await waitFor(() => expect(card().getByText("Idle · starts when a chat needs it")).toBeTruthy());
      second.unmount();
      serve(mocks.api, { ...FILESYSTEM, last_call_ms: Date.now() - 3 * 60_000 } as never, { rooms: () => Promise.resolve([]) });
      open();
      await waitFor(() => expect(card().getByText("Idle · last call 3m ago")).toBeTruthy());
    });

    it("says Stopped for a connector that is not installed and fine, and says a read that failed, never Idle", async () => {
      serve(mocks.api, { ...GOOGLE, state: "needs_secret" } as never, { rooms: () => Promise.resolve([]) });
      const first = open("google-workspace");
      await waitFor(() => expect(card().getByText("Stopped")).toBeTruthy());
      first.unmount();
      serve(mocks.api, FILESYSTEM, { rooms: () => Promise.reject(new ApiError(503, "the rooms broker could not be reached")) });
      open();
      expect(await screen.findByText("Could not ask which rooms run: the rooms broker could not be reached")).toBeTruthy();
      expect(screen.queryByText("Idle · starts on first use")).toBeNull();
    });

    it("sits between Source and Used in", async () => {
      serve(mocks.api, FILESYSTEM, { rooms: () => Promise.resolve([]), spaces: () => Promise.resolve([{ name: "mac", title: "Mac", icon: "folder", plugins: ["checked:filesystem"], asks: [], memory: { area: "mac" }, source: "checked", installed_at: 1 }]) });
      open();
      const used = await screen.findByRole("heading", { name: "Used in" });
      const after = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
      expect(after(screen.getByRole("heading", { name: "Source" }), screen.getByRole("heading", { name: "Room" }))).toBe(true);
      expect(after(screen.getByRole("heading", { name: "Room" }), used)).toBe(true);
    });
  });

  describe("the blurb", () => {
    it("is the line under the title, and there is none when the list has none", async () => {
      serve(mocks.api, { ...FILESYSTEM, blurb: "Folders you pick on this Mac." } as never);
      const first = open();
      expect(await screen.findByText("Folders you pick on this Mac.")).toBeTruthy();
      first.unmount();
      serve(mocks.api);
      open();
      await screen.findByRole("heading", { level: 1 });
      expect(screen.queryByText("Folders you pick on this Mac.")).toBeNull();
    });
  });

  describe("Undo on a switch", () => {
    it("offers to take a change back, and the undo writes the position it came from", async () => {
      serve(mocks.api);
      open();
      await screen.findByRole("heading", { level: 1 });
      await act(async () => { fireEvent.click(switchOf("write_file").getByRole("radio", { name: "Off" })); });
      const toast = await screen.findByTestId("tool-undo-toast");
      expect(toast.textContent).toContain("write_file set to Off.");
      await act(async () => { fireEvent.click(within(toast).getByRole("button", { name: "Undo" })); });
      await waitFor(() => expect(puts(mocks.api).length).toBe(2));
      expect(puts(mocks.api).map(([path, init]) => [path, (init as { body: unknown }).body])).toEqual([
        ["/plugins/filesystem/tools/write_file", { posture: "off" }], ["/plugins/filesystem/tools/write_file", { posture: "ask", confirm: undefined }]].map(([p, b]) => [p, b]));
      await waitFor(() => expect(screen.queryByTestId("tool-undo-toast")).toBeNull());
    });

    it("does not offer Undo for a write that changed nothing, or one the server refused", async () => {
      serve(mocks.api, FILESYSTEM, { tool: () => Promise.reject(new ApiError(409, "the connector's settings kept changing")) });
      open();
      await screen.findByRole("heading", { level: 1 });
      await act(async () => { fireEvent.click(switchOf("write_file").getByRole("radio", { name: "Off" })); });
      expect(await screen.findByText(/Not saved:/)).toBeTruthy();
      expect(screen.queryByTestId("tool-undo-toast")).toBeNull();
    });
  });
});

describe("marks", () => {
  describe("avatar and tier", () => {
    it("draws the initial of the title, hidden from a reader who has the title already", () => {
      const { container } = render(<PluginAvatar name="files" />);
      expect(container.textContent).toBe("F");
      expect(container.firstElementChild?.getAttribute("aria-hidden")).toBe("true");
    });

    it("is larger on a page's head and says the door's icon where no connector is named", () => {
      const { container } = render(<PluginAvatar name="files" large />);
      expect(container.firstElementChild?.className).toContain("size-14");
      const none = render(<PluginAvatar />);
      expect(none.container.querySelector("svg")).toBeTruthy();
    });

    it("says the tier in a word and fills as many bars as its rank", () => {
      for (const [tier, filled] of [["low", 1], ["medium", 2], ["high", 3]] as const) {
        const { container, unmount } = render(<TierMark tier={tier} reason="checked list" />);
        expect(screen.getByText(`${tier.charAt(0).toUpperCase()}${tier.slice(1)} risk`), "the meter says what it measures").toBeTruthy();
        expect(container.querySelectorAll("i.bg-fg-dim").length).toBe(filled);
        unmount();
      }
    });
  });

  describe("the install's stepper", () => {
    const bar = () => Number(screen.getByRole("progressbar", { name: "install progress" }).getAttribute("aria-valuenow"));

    it("marks the step that runs with the thinking mark and fills the bar as far as it has got", () => {
      const { container } = render(<Stepper step="pulling" />);
      expect(screen.getByText("Pulling the image").getAttribute("aria-current")).toBe("step");
      expect(container.querySelectorAll("svg[data-state=thinking]").length).toBe(1);
      expect(bar()).toBe(50);
    });

    it("holds still on the card, which waits for the owner and runs nothing", () => {
      const { container } = render(<Stepper step="card" />);
      expect(screen.getByText("Your card").getAttribute("aria-current")).toBe("step");
      expect(container.querySelectorAll("svg[data-state=thinking]").length).toBe(0);
      expect(bar()).toBe(100);
    });

    it("shows a step it has no word for alone, as it was said", () => {
      render(<Stepper step="warming" />);
      expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["warming"]);
    });
  });

  it("names an account by what it is, never its id: a sign-in by its service, a connector's one key by the connector", () => {
    const one = { title: "GitHub", secrets: [{ name: "github-token", kind: "token" as const, held: true }] };
    expect(secretWord({ name: "google", kind: "oauth", held: true }, one)).toBe("Google account");
    expect(secretWord(one.secrets[0]!, one)).toBe("GitHub key");
    const two = { title: "Lab", secrets: [{ name: "ha-token", kind: "token" as const, held: true }, { name: "pve_key", kind: "token" as const, held: true }] };
    expect(two.secrets.map((k) => secretWord(k, two))).toEqual(["Ha token", "Pve key"]);
  });

  it("says an optional key nobody added is not added, never missing (K6)", () => {
    const page = (held: boolean, optional?: boolean) => ({ ...FILESYSTEM, files: [], title: "Browser",
      secrets: [{ name: "browser-key", kind: "token", held, ...(optional ? { optional } : {}) }] }) as unknown as PluginDetail;
    const said = (plugin: PluginDetail) => { const { container, unmount } = render(<MemoryRouter><Lead plugin={plugin} pick={false} /></MemoryRouter>);
      const text = container.textContent; unmount(); return text; };
    expect(said(page(false, true))).toBe("AccountBrowser keyNot added (optional)");
    expect(said(page(false))).toBe("AccountBrowser keyKey missing");
    expect(said(page(true, true))).toBe("AccountBrowser keyKey saved");
  });

  describe("the missing-token banner", () => {
    const page = (over: Partial<PluginDetail>) => ({ ...FILESYSTEM, ...over }) as unknown as PluginDetail;
    const view = (over: Partial<PluginDetail>) => render(<MemoryRouter><NeedsToken plugin={page(over)} /></MemoryRouter>);

    it("names the token the vault does not hold and links to where it is added", () => {
      view({ state: "needs_secret", secrets: [{ name: "ha-token", kind: "token", held: false }] });
      expect(screen.getByRole("status").textContent).toContain("It needs ha-token.");
      expect(screen.getByRole("link", { name: "Add token" }).getAttribute("href")).toBe("/vault");
    });

    it("is not there for a token that is held, a sign-in (which is connected, not typed) or a connector that is not waiting on one", () => {
      for (const over of [
        { state: "needs_secret", secrets: [{ name: "ha-token", kind: "token", held: true }] },
        { state: "needs_secret", secrets: [{ name: "google", kind: "oauth", held: false }] },
        { state: "installed", secrets: [{ name: "ha-token", kind: "token", held: false }] },
      ] as Partial<PluginDetail>[]) {
        const { container, unmount } = view(over);
        expect(container.textContent).toBe("");
        unmount();
      }
    });
  });
});
