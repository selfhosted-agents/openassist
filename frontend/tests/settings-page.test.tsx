/* Settings is one page: six sections, a side link to each and to the three pages behind them (Privacy and asking, Data, Use from other apps), an address that opens scrolled to one, the old panels' addresses landing on what holds what they
 * showed, and a theme row that follows whoever changed the theme. The account, the password and the agents are `/settings/security`'s, drawn alone. */
import { act, fireEvent, render, screen, waitFor, within, cleanup } from "@testing-library/react";
import { MemoryRouter, useLocation, useNavigate, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import Settings from "../src/surfaces/settings/Settings";
import { setSingleKeys } from "../src/kernel/lib/singlekeys";
import { endsChip, usedChip } from "../src/surfaces/settings/Safety";
import type { Setting, Connector } from "../src/surfaces/settings/parts";
import { ApiError } from "../src/kernel/lib/api";
import { restoreCommand } from "../src/surfaces/settings/Backup";
import { type Available, Channels, type ChannelsRead, CODE_EXPIRED } from "../src/surfaces/settings/Channels";
import { ConnectRow } from "../src/surfaces/settings/Security";
import { DefaultModeItem, SlotsItem } from "../src/surfaces/settings/AssistantLevers";
import { ReauthItem } from "../src/surfaces/settings/Reauth";
import { SignOutItem, TimezoneItem } from "../src/surfaces/settings/You";
import { guardRestoredPages } from "../src/kernel/lib/signout";
import { LogRetentionRow, RetentionRow } from "../src/surfaces/settings/Retention";
import { SaidToast } from "../src/kernel/shell/SaidToast";
import { unsay } from "../src/kernel/lib/said";
import { reviewerPlace, reviewerWords } from "../src/kernel/lib/words";
import { endpointOf } from "../src/surfaces/settings/Apps";
import { quiet } from "./fixtures/settingsWorld";
import { FILESYSTEM, HIGH, puts } from "./plugin-detail-world";
import { deferred } from "./fixtures/deferred";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const scrolled: string[] = [];
let go: (to: string) => void = () => {};
const Place = () => { go = useNavigate(); return <output data-testid="place">{useLocation().pathname}</output>; };
const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><Settings /><Place /></MemoryRouter>);
const SECTIONS = ["You", "Appearance", "Assistant", "Safety", "Notifications", "Setup and data"];

beforeEach(() => {
  scrolled.length = 0;
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string) => Promise.resolve(quiet(path)));
  Element.prototype.scrollIntoView = function scrollIntoView(this: Element) { scrolled.push(this.id); };
  delete document.documentElement.dataset.theme;
});

describe("Settings, one page", () => {
  it("opens at the top with no section named, with the prototype's sections and a side link to each and to the three pages behind them", async () => {
    at("/settings");
    await screen.findByRole("heading", { level: 2, name: "You" });
    expect(scrolled).toEqual([]);
    const nav = screen.getByRole("navigation", { name: "settings sections" });
    expect([...nav.querySelectorAll("a")].map((a) => a.textContent)).toEqual([...SECTIONS, "Privacy and asking", "Data", "Use from other apps", "Health"]);
    expect(["Privacy and asking", "Data", "Use from other apps"].map((name) => screen.getByRole("link", { name }).getAttribute("href"))).toEqual(["/settings/privacy", "/settings/data", "/settings/apps"]);
    expect(screen.queryByRole("link", { name: "More" })).toBeNull();
  });

  it("opens scrolled to the section in the address", async () => {
    at("/settings/appearance");
    await waitFor(() => expect(scrolled).toEqual(["set-appearance"]));
  });

  it("sends an old panel to what holds what it showed", async () => {
    for (const [old, now] of [["keyboard", "/settings/safety"], ["approvals", "/settings/safety"], ["proactivity", "/settings/assistant"], ["channels", "/settings/notifications"], ["use-case", "/settings"], ["access", "/settings/security"]]) {
      const { unmount } = at(`/settings/${old}`);
      await waitFor(() => expect(screen.getByTestId("place").textContent).toBe(now));
      unmount();
    }
  });

  it("marks the link of the section in the address, and none at the top", async () => {
    const current = () => screen.getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "true").map((a) => a.textContent);
    const { unmount } = at("/settings/safety");
    await screen.findByRole("heading", { level: 2, name: "Safety" });
    expect(current()).toEqual(["Safety"]);
    fireEvent.click(screen.getByRole("link", { name: "Appearance" }));
    expect(current()).toEqual(["Appearance"]);
    unmount();
    at("/settings");
    await screen.findByRole("heading", { level: 2, name: "You" });
    expect(current()).toEqual([]);
  });

  it("a side link moves focus to its section so Tab goes on from there, and opening an address leaves focus alone", async () => {
    at("/settings/safety");
    await waitFor(() => expect(scrolled).toEqual(["set-safety"]));
    expect(document.activeElement).toBe(document.body);
    fireEvent.click(screen.getByRole("link", { name: "Appearance" }));
    expect(document.activeElement?.id).toBe("set-appearance");
  });

  it("a side link jumps there at once and puts the section in the address", async () => {
    at("/settings");
    fireEvent.click(await screen.findByRole("link", { name: "Notifications" }));
    expect(scrolled).toContain("set-notifications");
    expect(screen.getByTestId("place").textContent).toBe("/settings/notifications");
  });

  it("an old address of an agent's page, under Security, lands on Advanced's Agents page", async () => {
    render(<MemoryRouter initialEntries={["/settings/security/session"]}><Settings /><Place /></MemoryRouter>);
    await waitFor(() => expect(screen.getByTestId("place").textContent).toBe("/advanced/agents/session"));
  });

  it("the theme row shows the document's theme, and follows a change made elsewhere", async () => {
    document.documentElement.dataset.theme = "dark";
    at("/settings/appearance");
    const theme = await screen.findByRole("group", { name: "Theme" });
    const on = () => theme.querySelector('[aria-pressed="true"]')?.textContent;
    expect(on()).toBe("Dark");
    document.documentElement.dataset.theme = "light";
    await waitFor(() => expect(on()).toBe("Light"));
    fireEvent.click(screen.getByRole("button", { name: "System" }));
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(localStorage.getItem("oa.theme"), "System forgets this browser's choice").toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Dark" }));
    expect(localStorage.getItem("oa.theme")).toBe("dark");
    await new Promise((r) => setTimeout(r, 20));
    expect(mocks.api.mock.calls.filter(([path, init]) => path === "/ui/layout" && (init as { method?: string } | undefined)?.method === "PUT"), "the theme is not sent to the server").toEqual([]);
  });
});

describe("account", () => {
  const answer = (path: string): Promise<unknown> => Promise.resolve(quiet(path));

  describe("the Settings account row", () => {
    it("draws the real username from /account", async () => {
      mocks.api.mockImplementation(answer);
      render(<MemoryRouter><Settings /></MemoryRouter>);
      await waitFor(() => expect(screen.getByText("robin")).toBeTruthy());
      expect(mocks.api).toHaveBeenCalledWith("/account");
    });

    it("says honestly that there are no email or profile fields", async () => {
      mocks.api.mockImplementation(answer);
      render(<MemoryRouter><Settings /></MemoryRouter>);
      await waitFor(() =>
        expect(screen.getByText(/no email or profile on file/i)).toBeTruthy());
    });

    it("does not invent profile fields the wire does not carry", async () => {
      mocks.api.mockImplementation(answer);
      render(<MemoryRouter><Settings /></MemoryRouter>);
      await waitFor(() => expect(screen.getByText("robin")).toBeTruthy());
      const body = document.body.textContent || "";
      expect(body).not.toMatch(/@example\.com|@\w+\.\w+/);
    });
  });
});

describe("advanced connectors", () => {
  type Detail = typeof HIGH;
  type Init = { method?: string; body?: Record<string, unknown> };
  const NOT_INSTALLED = { name: "gmail", title: "Gmail", state: "needs_accept", job: "j-1" };
  const LINE = "You lowered the tier from high to medium in Settings › Advanced; the computed tier is high. Its folders can now be given read-write on its page.";
  const SET_BY_YOU = "set by you in Settings › Advanced; computed high";
  /** The tier as the server serves it: the sentence and the tier in force come from it, and the page works out neither. */
  const tierOf = (override: string | null) => ({ computed: "high", override, in_force: override ?? "high", reason: override ? SET_BY_YOU : "checked list" });

  /** The API as it answers: a PUT that lands changes the plugin and adds the line the console writes. */
  function serve(base: Detail, over: { put?: (body: Record<string, unknown>) => Promise<unknown>; listed?: string[] | null } = {}) {
    const now = structuredClone(base) as Detail & { changes: { at: number; says: string }[] };
    const listed = over.listed === undefined ? ["runc"] : over.listed;
    now.runtime = { wanted: "runc", effective: listed === null ? null : "runc", listed } as never;
    mocks.api.mockImplementation((path: string, init?: Init) => {
      if (path === "/plugins") return Promise.resolve([{ ...now, tier: now.tier!.in_force }, NOT_INSTALLED]);
      if (init?.method === "PUT") {
        const body = init.body ?? {};
        if (over.put) return over.put(body);
        if ("tier_override" in body) {
          now.tier = tierOf(body.tier_override as string | null) as never;
          now.changes = [{ at: 1_787_000_000_000, says: LINE }, ...now.changes];
        }
        if ("runtime" in body) {
          const wanted = body.runtime as string;
          now.runtime = { wanted, effective: listed?.includes(wanted) ? wanted : null, listed } as never;
        }
        return Promise.resolve({ tier_override: now.tier!.override, runtime: null });
      }
      if (path === `/plugins/${now.name}`) return Promise.resolve(structuredClone(now));
      return Promise.resolve(quiet(path));
    });
    return now;
  }

  /* The risk levels sit behind the "Advanced" fold of Privacy and asking, closed until a tap opens them. */
  const FOLD = "Connector risk level and isolation";
  const open = () => {
    render(<MemoryRouter initialEntries={["/settings/privacy"]}><Settings /></MemoryRouter>);
    void screen.findByRole("button", { name: FOLD }).then((fold) => fireEvent.click(fold));
  };
  const card = async (title: string) => {
    await screen.findByRole("group", { name: `Risk level of ${title}` });
    return within(screen.getByRole("region", { name: title }));
  };
  const pressed = (scope: ReturnType<typeof within>, group: string) =>
    within(scope.getByRole("group", { name: group })).getAllByRole("button").filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.textContent);

  beforeEach(() => { mocks.api.mockReset(); });

  describe("Settings › Safety, a connector's tier", () => {
    it("draws each installed connector with the tier it was computed at and the tier it is held to, and skips one still on its way", async () => {
      serve(HIGH);
      open();
      const scraper = await card("Scraper");
      expect(scraper.getByText("checked list")).toBeTruthy();
      expect(pressed(scraper, "Risk level of Scraper")).toEqual(["high"]);
      expect(screen.queryByRole("region", { name: "Gmail" })).toBeNull();
    });

    it("lowers the tier with one tap, writes only the override, and then shows the line the activity holds", async () => {
      serve(HIGH);
      open();
      const scraper = await card("Scraper");
      fireEvent.click(scraper.getByRole("button", { name: "medium" }));
      await waitFor(() => expect(pressed(scraper, "Risk level of Scraper")).toEqual(["medium"]));
      expect(puts(mocks.api).map(([path, init]) => [path, (init as Init).body])).toEqual([["/plugins/scraper/settings", { tier_override: "medium" }]]);
      expect(scraper.getByText(LINE)).toBeTruthy();
      expect(scraper.getByText(SET_BY_YOU)).toBeTruthy();
      expect(scraper.getByText(LINE).querySelector("span")!.className, "the change log is in the page's own type, not mono").not.toContain("font-mono");
    });

    it("takes the override back with one tap, which writes null, and the computed tier is pressed again", async () => {
      const now = serve(HIGH);
      now.tier = tierOf("low") as never;
      open();
      const scraper = await card("Scraper");
      expect(pressed(scraper, "Risk level of Scraper")).toEqual(["low"]);
      fireEvent.click(scraper.getByRole("button", { name: "Use the suggested level" }));
      await waitFor(() => expect(pressed(scraper, "Risk level of Scraper")).toEqual(["high"]));
      expect(puts(mocks.api).map(([, init]) => (init as Init).body)).toEqual([{ tier_override: null }]);
    });

    it("says why a save was refused, in the server's words, and leaves the tier where it was", async () => {
      serve(HIGH, { put: () => Promise.reject(new Error("The connector's settings kept changing while this was saved, so nothing was saved. Try again.")) });
      open();
      const scraper = await card("Scraper");
      fireEvent.click(scraper.getByRole("button", { name: "low" }));
      expect((await scraper.findByRole("alert")).textContent).toContain("kept changing");
      expect(pressed(scraper, "Risk level of Scraper")).toEqual(["high"]);
    });
  });

  describe("Settings › Safety, a connector's runtime", () => {
    it("offers the three runtimes a sandbox may ask for, with the one it asks for pressed, and writes the pick", async () => {
      serve(FILESYSTEM as never, { listed: ["runc", "runsc"] });
      open();
      const files = await card("Filesystem");
      expect(within(files.getByRole("group", { name: "Isolation of Filesystem" })).getAllByRole("button").map((b) => b.textContent)).toEqual(["Standard", "Stronger isolation", "Strongest isolation"]);
      expect(pressed(files, "Isolation of Filesystem")).toEqual(["Standard"]);
      fireEvent.click(files.getByRole("button", { name: "Stronger isolation" }));
      await waitFor(() => expect(pressed(files, "Isolation of Filesystem")).toEqual(["Stronger isolation"]));
      expect(puts(mocks.api).map(([, init]) => (init as Init).body)).toEqual([{ runtime: "runsc" }]);
      expect(files.queryByRole("alert")).toBeNull();
    });

    it("says in a word what each runtime is", async () => {
      serve(FILESYSTEM as never, { listed: ["runc", "runsc"] });
      open();
      const files = await card("Filesystem");
      expect(files.getByRole("button", { name: "Stronger isolation" }).getAttribute("title")).toMatch(/gVisor/);
      // The engine's own names and the words for the products are not on the buttons: they are in the title, for whoever wants them.
      expect(within(files.getByRole("group", { name: "Isolation of Filesystem" })).queryByText(/^(runc|runsc|kata|gVisor|Kata VM)$/)).toBeNull();
      expect(files.getByText("How isolated its sandbox is")).toBeTruthy();
    });

    /* A sandbox the engine cannot run was selectable, saved and survived a reload, then said it would not start. It is off now, with the reason. */
    it("draws a runtime the engine does not list off, with the reason on it and under it, and writes nothing when it is pressed", async () => {
      serve(FILESYSTEM as never);
      open();
      const files = await card("Filesystem");
      const kata = files.getByRole("button", { name: "Strongest isolation" }) as HTMLButtonElement;
      const gvisor = files.getByRole("button", { name: "Stronger isolation" }) as HTMLButtonElement;
      expect([kata.disabled, gvisor.disabled]).toEqual([true, true]);
      expect(kata.title).toContain("Not installed on this machine");
      expect((files.getByRole("button", { name: "Standard" }) as HTMLButtonElement).disabled).toBe(false);
      expect(files.getByText("Stronger isolation and Strongest isolation: not installed on this machine.")).toBeTruthy();
      fireEvent.click(kata);
      expect(puts(mocks.api)).toEqual([]);
      expect(files.queryByRole("alert")).toBeNull();
    });

    it("keeps a runtime the connector already asks for on show and says it will not start, in words and not the engine's names", async () => {
      const now = serve(FILESYSTEM as never);
      now.runtime = { wanted: "kata", effective: null, listed: ["runc"] } as never;
      open();
      const files = await card("Filesystem");
      expect((files.getByRole("button", { name: "Strongest isolation" }) as HTMLButtonElement).disabled).toBe(false);
      const said = await files.findByRole("alert");
      expect(said.textContent).toBe("Filesystem is set to Strongest isolation, which is not installed on this machine, so it will not start. Pick another.");
    });

    it("does not claim the engine lists nothing when the broker could not be asked", async () => {
      serve(FILESYSTEM as never, { listed: null });
      open();
      const files = await card("Filesystem");
      expect(files.getByText(/could not check which kinds of isolation/i)).toBeTruthy();
      expect((files.getByRole("button", { name: "Strongest isolation" }) as HTMLButtonElement).disabled).toBe(false);
      expect(files.queryByRole("alert")).toBeNull();
    });
  });
});

describe("appearance", () => {
  beforeEach(() => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, opts?: { method?: string }) => {
      if (path === "/ui/layout" && opts?.method === "PUT") return Promise.resolve({ saved: [] });
      if (path === "/ui/layout") return Promise.resolve({ density: "compact" });
      return Promise.resolve(quiet(path));
    });
    delete document.documentElement.dataset.density;
    delete document.documentElement.dataset.motion;
  });

  describe("the Appearance section", () => {
    it("density and motion write the pref and swap the html dataset", async () => {
      render(<MemoryRouter initialEntries={["/settings/appearance"]}><Settings /></MemoryRouter>);
      const density = await screen.findByRole("group", { name: "Text size" });
      await waitFor(() => expect(density.querySelector('[aria-pressed="true"]')?.textContent).toBe("Compact"));
      expect(screen.queryByRole("group", { name: "palette" })).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Comfortable" }));
      expect(document.documentElement.dataset.density).toBeUndefined();
      fireEvent.click(screen.getByRole("button", { name: "Compact" }));
      expect(document.documentElement.dataset.density).toBe("compact");
      fireEvent.click(screen.getByRole("button", { name: "Reduced" }));
      expect(document.documentElement.dataset.motion).toBe("reduced");

      for (const body of [{ density: "comfortable" }, { density: "compact" }, { motion: "reduced" }]) {
        await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/ui/layout", { method: "PUT", body }));
      }
    });

    it("says so when the save fails", async () => {
      mocks.api.mockImplementation((path: string, opts?: { method?: string }) =>
        path === "/ui/layout" && opts?.method === "PUT" ? Promise.reject(new Error("nope"))
          : Promise.resolve(quiet(path)));
      render(<MemoryRouter initialEntries={["/settings/appearance"]}><Settings /></MemoryRouter>);
      fireEvent.click(await screen.findByRole("button", { name: "Compact" }));
      expect((await screen.findByRole("alert")).textContent).toContain("applied here, not saved");
    });

    it("still draws the rows, with the reason, when the read fails", async () => {
      mocks.api.mockImplementation((path: string) =>
        path === "/ui/layout" ? Promise.reject(new Error("read failed"))
          : Promise.resolve(quiet(path)));
      render(<MemoryRouter initialEntries={["/settings/appearance"]}><Settings /></MemoryRouter>);
      expect((await screen.findByRole("alert")).textContent).toContain("read failed");
      expect(screen.getByRole("group", { name: "Text size" })).toBeTruthy();
    });
  });
});

describe("approvals", () => {
  function lever(key: string, value: Setting["value"], choices: string[], kind: Setting["kind"] = "enum"): Setting {
    return { key, label: key, help: "", kind, choices, minimum: null, maximum: null, value, source: "default" };
  }
  const LEVERS: Setting[] = [
    lever("ask.read", "allow", ["allow", "ask", "deny"]),
    lever("ask.write", "ask", ["ask", "deny"]),
    lever("ask.send", "ask", ["ask", "deny"]),
    lever("ask.spend", "allow", ["allow", "deny"]),
    lever("ask.shell", "ask", ["ask", "deny"]),
    lever("ask.private", "ask", ["ask", "deny"]),
    lever("ask.unattended", "park", ["park", "deny"]),
  ];
  const GRANT = {
    id: "a1b2c3d4e5f60718", what: "web_fetch · weather.example", tool: "web_fetch", target: "weather.example",
    scope: "run", granted_at: Date.now(), until: Date.now() + 60_000,
    given_by: "session:ab12cd34@127.0.0.1", last_used: Date.now(),
  };
  // A grant nothing has repeated: the wire says so with null, and the ledger may not know the giver.
  const IDLE = {
    id: "0f0f0f0f0f0f0f0f", what: "bash · rm -rf /workspace/*", tool: "bash", target: "rm -rf /workspace/*",
    scope: "run", granted_at: Date.now(), until: Date.now() + 60_000, given_by: null, last_used: null,
  };

  let grants: (typeof GRANT | typeof IDLE)[] = [];

  // endsChip and usedChip draw a time today and a date on another day, so a test of the time holds the clock at noon: a run at 23:59 otherwise reads the next day.
  const NOON = new Date(2026, 9, 17, 12, 0).getTime();
  const holdNoon = () => vi.useFakeTimers({ now: NOON, toFake: ["Date"] });
  afterEach(() => { vi.useRealTimers(); });
  const calls: { path: string; method: string; body?: unknown }[] = [];

  beforeEach(() => {
    grants = [GRANT];
    calls.length = 0;
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, opts?: { method?: string; body?: unknown }) => {
      calls.push({ path, method: opts?.method ?? "GET", body: opts?.body });
      if (path === "/settings" && opts?.method === "PUT") return Promise.resolve({ saved: {} });
      if (path === "/settings") return Promise.resolve({ settings: LEVERS });
      if (path === "/approvals/grants") return Promise.resolve({ grants });
      if (path.startsWith("/approvals/grants/") && opts?.method === "POST") {
        grants = grants.filter((g) => !path.includes(g.id));
        return Promise.resolve({ revoked: true });
      }
      return Promise.resolve(quiet(path));
    });
  });

  const open = () => render(<MemoryRouter initialEntries={["/settings/privacy"]}><Settings /></MemoryRouter>);
  const region = async (spec: string) => {
    await waitFor(() => expect(document.querySelector(`[data-spec="${spec}"]`)).toBeTruthy());
    return document.querySelector(`[data-spec="${spec}"]`) as HTMLElement;
  };

  describe("Settings › Safety", () => {
    it("draws the prototype's three levers, with the choices each offers, and the other classes behind a fold", async () => {
      open();
      expect(await screen.findByRole("heading", { level: 2, name: "When should it ask me?" })).toBeTruthy();
      const asks = await region("settings.approvals");
      const main = [...within(asks).getByRole("list", { name: "when to ask me" }).children];
      expect(main.map((r) => r.querySelector("b, .font-semibold")?.textContent)).toEqual(["Send", "Private data leaving", "Changes while I'm away"]);
      for (const r of main.slice(0, 2)) expect([...r.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Ask", "Deny"]);
      // Changes while I'm away is the one lever in words of its own: a task's write is held for your OK in the morning, or is refused.
      expect([...main[2]!.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Hold for my OK", "Deny"]);
      expect(main[2]!.textContent).toContain("When no one is watching");
      // Read, Write, Spend and Commands that can't be undone are the same lever, one tap behind "More situations".
      expect(within(asks).queryByRole("list", { name: "more situations" })).toBeNull();
      fireEvent.click(within(asks).getByRole("button", { name: "More situations" }));
      const other = [...within(asks).getByRole("list", { name: "more situations" }).children];
      expect(other.map((r) => r.querySelector("b, .font-semibold")?.textContent)).toEqual(["Read a web page", "Write", "Spend", "Commands that can't be undone"]);
      // Read passes by default, as the sentinel's does, so Allow is pressed and Ask is how its card comes back.
      expect([...other[0]!.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Allow", "Ask", "Deny"]);
      expect(within(other[0] as HTMLElement).getByRole("button", { name: "Allow" }).getAttribute("aria-pressed")).toBe("true");
      expect([...other[2]!.querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Allow", "Deny"]);
      expect(other[3]!.textContent).toContain("change or delete things for good");
    });

    it("draws every lever's choices as a 44px target on a touch screen: each group sits in `.lever-seg`, which the stylesheet sizes for a coarse pointer", async () => {
      open();
      const asks = await region("settings.approvals");
      fireEvent.click(within(asks).getByRole("button", { name: "More situations" }));
      const groups = within(asks).getAllByRole("group");
      expect(groups.length).toBe(7);
      for (const g of groups) expect(g.closest(".lever-seg")).toBeTruthy();
    });

    it("presses Changes while I'm away to Deny and says so on the wire, and shows Hold for my OK pressed by default", async () => {
      open();
      const asks = await region("settings.approvals");
      const group = within(asks).getByRole("group", { name: "Changes while I'm away: what happens first" });
      expect(within(group).getByRole("button", { name: "Hold for my OK" }).getAttribute("aria-pressed")).toBe("true");
      fireEvent.click(within(group).getByRole("button", { name: "Deny" }));
      await waitFor(() => expect(calls).toContainEqual(
        { path: "/settings", method: "PUT", body: { values: { "ask.unattended": "deny" } } }));
    });

    it("offers no choice the lever does not: Send and Commands that can't be undone have no Allow, and a deny is saved through the lever", async () => {
      open();
      const asks = await region("settings.approvals");
      fireEvent.click(within(asks).getByRole("button", { name: "More situations" }));
      const group = (name: string) => within(within(asks).getByRole("group", { name: `${name}: what happens first` }));
      for (const hard of ["Send", "Commands that can't be undone"]) expect(group(hard).queryByRole("button", { name: "Allow" })).toBeNull();
      expect((group("Spend").getByRole("button", { name: "Allow" }) as HTMLButtonElement).disabled).toBe(false);
      fireEvent.click(group("Read a web page").getByRole("button", { name: "Ask" }));
      await waitFor(() => expect(calls).toContainEqual(
        { path: "/settings", method: "PUT", body: { values: { "ask.read": "ask" } } }));
      fireEvent.click(group("Private data leaving").getByRole("button", { name: "Deny" }));
      await waitFor(() => expect(calls).toContainEqual(
        { path: "/settings", method: "PUT", body: { values: { "ask.private": "deny" } } }));
      fireEvent.click(group("Write").getByRole("button", { name: "Deny" }));
      await waitFor(() => expect(calls).toContainEqual(
        { path: "/settings", method: "PUT", body: { values: { "ask.write": "deny" } } }));
    });

    it("draws the single-key switch on, turns it off and on, and keeps the answer in this browser, not in the settings", async () => {
      setSingleKeys(true);
      render(<MemoryRouter initialEntries={["/settings/safety"]}><Settings /></MemoryRouter>);
      const sw = await screen.findByRole("switch", { name: "Single-key shortcuts" });
      expect(sw.getAttribute("aria-checked")).toBe("true");
      expect(screen.getByRole("heading", { level: 2, name: "Safety" })).toBeTruthy();
      expect(screen.getByText(/J and K move on Approvals; Y, T and N decide an approval card, there and wherever else it has focus/)).toBeTruthy();
      fireEvent.click(sw);
      await waitFor(() => expect(sw.getAttribute("aria-checked")).toBe("false"));
      expect(window.localStorage.getItem("oa.single-keys")).toBe("off");
      fireEvent.click(sw);
      await waitFor(() => expect(sw.getAttribute("aria-checked")).toBe("true"));
      expect(window.localStorage.getItem("oa.single-keys")).toBe("on");
      expect(calls.filter((c) => c.method === "PUT")).toEqual([]);
    });

    it("lists a grant with its scope and end, revokes it, and toasts the page's line", async () => {
      holdNoon();
      grants = [{ ...GRANT, until: NOON + 60_000 }];
      open();
      const card = await region("settings.grants");
      await within(card).findByText("web_fetch · weather.example");
      expect(within(card).getByText("conversation")).toBeTruthy();
      expect(within(card).getByText("until 12:01")).toBeTruthy();
      fireEvent.click(within(card).getByRole("button", { name: "Revoke" }));
      expect((await screen.findByRole("status")).textContent).toBe("Revoked. The next call asks again.");
      await waitFor(() => expect(within(card).queryByText("web_fetch · weather.example")).toBeNull());
      expect(calls).toContainEqual({ path: "/approvals/grants/a1b2c3d4e5f60718/revoke", method: "POST", body: undefined });
      expect(within(card).getByText("Nothing is allowed ahead of time.")).toBeTruthy();
    });

    it("says a private mark allowed in a chat covers that chat until Start clean, for at most 7 days, not a conversation's run and not a time", async () => {
      grants = [{ ...GRANT, id: "c1c1c1c1c1c1c1c1", what: "private data · a name from your notes (People › Sam Lee)", tool: "private data", scope: "chat", until: Date.now() + 7 * 86_400_000 }];
      open();
      const card = await region("settings.grants");
      await within(card).findByText(/Sam Lee/);
      expect(within(card).getByText("this chat")).toBeTruthy();
      expect(within(card).getByText("until Start clean, at most 7 days")).toBeTruthy();
      expect(within(card).queryByText("conversation")).toBeNull();
      expect(within(card).queryByText(/^(until \d\d:\d\d|ends \d\d-\d\d)$/)).toBeNull();
    });

    it("draws who gave each grant and when it last covered a call, from the wire", async () => {
      holdNoon();
      grants = [{ ...GRANT, last_used: NOON - 60_000 }, IDLE];
      open();
      const card = await region("settings.grants");
      await within(card).findByText("bash · rm -rf /workspace/*");
      const row = (id: string) => card.querySelector(`[data-grant="${id}"]`) as HTMLElement;
      const col = (id: string, name: string) => row(id).querySelector(`[data-col="${name}"]`)?.textContent;
      expect(col(GRANT.id, "given-by")).toBe("by session:ab12cd34@127.0.0.1");
      expect(col(GRANT.id, "last-used")).toBe("used 11:59");
      expect(col(IDLE.id, "given-by")).toBe("by unknown");
      expect(col(IDLE.id, "last-used")).toBe("never used");
    });

    it("claims only what a grant carries: an end, no review date", async () => {
      open();
      const card = await region("settings.grants");
      expect(card.textContent).toContain("Each has an end; revoke any.");
      expect(card.textContent).not.toMatch(/review date/);
    });

    it("says Nothing is allowed ahead of time. when the gateway holds none", async () => {
      grants = [];
      open();
      const card = await region("settings.grants");
      expect(await within(card).findByText("Nothing is allowed ahead of time.")).toBeTruthy();
      expect(within(card).queryByRole("button", { name: "Revoke" })).toBeNull();
    });

    it("shows a last use as a time today, as a date on another day, and null as never", () => {
      const now = new Date(2026, 9, 17, 9, 0).getTime();
      expect(usedChip(new Date(2026, 9, 17, 8, 41).getTime(), now)).toBe("used 08:41");
      expect(usedChip(new Date(2026, 9, 16, 22, 0).getTime(), now)).toBe("used 10-16");
      expect(usedChip(null, now)).toBe("never used");
    });

    it("ends today as a time and on another day as the page's date", () => {
      const now = new Date(2026, 9, 17, 9, 0).getTime();
      expect(endsChip(new Date(2026, 9, 17, 9, 20).getTime(), now)).toBe("until 09:20");
      expect(endsChip(new Date(2026, 9, 18, 10, 0).getTime(), now)).toBe("ends 10-18");
    });
  });
});

describe("backup", () => {
  const NAME = "demo-20261106T123005Z.tar.enc";
  const PASS = "a long enough passphrase";
  const STATE = { folder: { ready: true, says: null }, holds: ["memory", "memwrite", "policy"], left_out: ["The vault: its credentials never leave it. Backing up from the machine (bash deploy/backup.sh) includes them.", "Connector skills: they come back when the connector is installed again (after a restore, remove it and add it).", "Conversations, approvals and spend: a reset is meant to drop those."], files: [{ name: NAME, bytes: 3_200_000, at_ms: Date.now() - 3_600_000 }] };
  const STAGED = { staged: { name: NAME, at_ms: 1, volumes: { memory: { files: 128, bytes: 1 }, memwrite: { files: 12, bytes: 1 }, policy: { files: 3, bytes: 1 } } }, restarted: false, compared: { checked: 128, matched: 0, missing: 0, differ: 128, already: 0 } };

  let state: unknown;
  let staged: unknown;
  let backUp: (body: unknown) => Promise<unknown>;
  let stage: (body: unknown) => Promise<unknown>;

  beforeEach(() => {
    state = STATE;
    staged = { staged: null };
    backUp = () => Promise.resolve({ name: NAME, bytes: 3_200_000, files: { memory: 128, memwrite: 12, policy: 3 }, at_ms: 1, holds: ["memory", "memwrite", "policy"] });
    stage = () => Promise.resolve(STAGED);
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
      if (path === "/backup" && init?.method === "POST") return backUp(init.body);
      if (path === "/backup") return Promise.resolve(state);
      if (path === "/backup/restore" && init?.method === "POST") return stage(init.body);
      if (path === "/backup/restore" && init?.method === "DELETE") { staged = { staged: null }; return Promise.resolve({ staged: null }); }
      if (path === "/backup/restore") return Promise.resolve(staged);
      if (path === "/settings") return Promise.resolve({ settings: [] });
      return Promise.resolve(quiet(path));
    });
  });

  const open = () => render(<MemoryRouter initialEntries={["/settings/data"]}><Settings /></MemoryRouter>);
  const data = async () => within(await screen.findByRole("list", { name: "data" }));
  const calls = (method: string, path: string) => mocks.api.mock.calls.filter(([p, init]) => p === path && (init?.method ?? "GET") === method);
  /** Press a button of the Data section once it can be pressed. The section draws before the backup folder has been read, and its buttons are off until
   *  then: a press that lands first does nothing, which a loaded machine made the tests find out. */
  const press = async (name: string) => {
    const button = await (await data()).findByRole("button", { name }) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
  };
  const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

  describe("Backup", () => {
    it("says what it holds, what it leaves out and the last file, and has Back up now", async () => {
      open();
      const d = await data();
      expect(await d.findByText(/last demo-20261106T123005Z\.tar\.enc · 3\.1 MB/)).toBeTruthy();
      expect(d.getByText(/The vault: its credentials never leave it/)).toBeTruthy();
      expect(d.getByText(/Connector skills: they come back when the connector is installed again/)).toBeTruthy();
      expect(d.queryByText(/Conversations, approvals and spend/)).toBeNull();
      expect((d.getByRole("button", { name: "Back up now" }) as HTMLButtonElement).disabled).toBe(false);
    });

    it("with no folder mounted says so in the folder's own words and is off, and Restore is off with it", async () => {
      state = { ...STATE, folder: { ready: false, says: "No backup folder is set up. Mount a folder of this machine into the console service and name where it is mounted with OPENASSIST_BACKUP_DIR." }, files: [] };
      open();
      const d = await data();
      expect(await d.findByText(/No backup folder is set up/)).toBeTruthy();
      expect((d.getByRole("button", { name: "Back up now" }) as HTMLButtonElement).disabled).toBe(true);
      expect((d.getByRole("button", { name: "Restore…" }) as HTMLButtonElement).disabled).toBe(true);
    });

    it("asks for the passphrase twice, seals, and says the file is there without showing the passphrase", async () => {
      open();
      await press("Back up now");
      const go = await screen.findByRole("button", { name: "Back up" });
      expect((go as HTMLButtonElement).disabled).toBe(true);
      fill("Passphrase", PASS);
      fill("Passphrase again", PASS);
      fireEvent.click(go);
      expect(await screen.findByText(NAME)).toBeTruthy();
      expect(screen.getByText(/3\.1 MB · 128 notes · 12 write trail · 3 approved rules/)).toBeTruthy();
      expect(calls("POST", "/backup")[0]![1].body).toEqual({ passphrase: PASS, again: PASS });
      expect(document.body.textContent).not.toContain(PASS);
    });

    it("says why it was refused and keeps the sheet", async () => {
      backUp = () => Promise.reject(new ApiError(400, "The two passphrases are not the same. Nothing was backed up.", "bad_backup"));
      open();
      await press("Back up now");
      await screen.findByRole("dialog", { name: "Back up now" });
      fill("Passphrase", PASS);
      fill("Passphrase again", PASS);
      fireEvent.click(screen.getByRole("button", { name: "Back up" }));
      expect((await screen.findByRole("alert")).textContent).toContain("not the same");
      expect(screen.getByRole("dialog")).toBeTruthy();
    });
  });

  describe("Restore", () => {
    it("checks a file opens with its passphrase, says what is in it, and gives the command to run from the machine", async () => {
      open();
      await press("Restore…");
      const file = await screen.findByRole("radio", { name: new RegExp(NAME) });
      expect(file.getAttribute("aria-checked")).toBe("true");
      fill("Its passphrase", PASS);
      fireEvent.click(screen.getByRole("button", { name: "Check the file" }));
      expect(await screen.findByText(`${NAME} opened and is staged. Nothing on this machine has changed yet.`)).toBeTruthy();
      expect(calls("POST", "/backup/restore")[0]![1].body).toEqual({ file: NAME, passphrase: PASS });
      expect(screen.getByText(/It holds 128 notes · 12 write trail · 3 approved rules\./)).toBeTruthy();
      expect(screen.getByText(/Client tokens and the job ledger are never put back, so a token you revoked stays revoked\./)).toBeTruthy();
      expect(screen.getByTestId("restore-command").textContent).toBe(`cd "\${OPENASSIST_DIR:-$HOME/openassist}" && OPENASSIST_PROJECT=demo bash deploy/restore.sh "\${OPENASSIST_HOME:-$HOME/.openassist}/backups/${NAME}" < passphrase.txt`);
      expect(screen.getByText(/The passphrase goes in on standard input and is not in that command\./)).toBeTruthy();
      expect(document.body.textContent).not.toContain(PASS);
    });

    it("says a wrong passphrase or a damaged file in the one sentence, and stays on the picker", async () => {
      stage = () => Promise.reject(new ApiError(400, "That passphrase did not open that file, or it is not a backup this build wrote. Nothing was changed.", "bad_restore"));
      open();
      await press("Restore…");
      await screen.findByRole("radio", { name: new RegExp(NAME) });
      fill("Its passphrase", "nope");
      fireEvent.click(screen.getByRole("button", { name: "Check the file" }));
      expect((await screen.findByRole("alert")).textContent).toContain("Nothing was changed.");
      expect(screen.getByRole("button", { name: "Check the file" })).toBeTruthy();
    });

    it("reopens on what was staged, and Check restore says how many notes are on disk as the file has them", async () => {
      staged = STAGED;
      open();
      await press("Restore…");
      expect(await screen.findByTestId("restore-verdict")).toBeTruthy();
      expect(screen.getByTestId("restore-verdict").textContent).toBe("Not restored yet: none of the 128 notes checked is as the file has it.");
      expect(screen.getByText("OpenAssist has not restarted since this was staged.")).toBeTruthy();
      staged = { ...STAGED, restarted: true, compared: { checked: 128, matched: 128, missing: 0, differ: 0, already: 0 } };
      fireEvent.click(screen.getByRole("button", { name: "Check restore" }));
      await waitFor(() => expect(screen.getByTestId("restore-verdict").textContent).toBe("Restored: all 128 notes checked are exactly as the file has them."));
      expect(screen.getByText("OpenAssist has restarted since this was staged.")).toBeTruthy();
    });

    it("partly restored is said as a count, not as a verdict", async () => {
      staged = { ...STAGED, compared: { checked: 10, matched: 7, missing: 1, differ: 2, already: 2 } };
      open();
      await press("Restore…");
      expect((await screen.findByTestId("restore-verdict")).textContent).toBe("7 of 10 notes checked are as the file has them now, 2 were when it was staged. A note changed since the restore differs.");
    });

    it("does not call a file restored when every note already matched it the moment it was staged: that shows nothing about the restore", async () => {
      staged = { ...STAGED, compared: { checked: 10, matched: 10, missing: 0, differ: 0, already: 10 } };
      open();
      await press("Restore…");
      expect((await screen.findByTestId("restore-verdict")).textContent).toBe("All 10 notes checked already were as the file has them when it was staged, so the page cannot say whether the restore ran.");
    });

    it("matching no more than when it was staged is not progress either", async () => {
      staged = { ...STAGED, compared: { checked: 10, matched: 3, missing: 0, differ: 7, already: 3 } };
      open();
      await press("Restore…");
      expect((await screen.findByTestId("restore-verdict")).textContent).toMatch(/no more than when it was staged/);
    });

    it("a file with no notes in it says the page cannot tell, and Forget this drops the record", async () => {
      staged = { ...STAGED, compared: { checked: 0, matched: 0, missing: 0, differ: 0, already: 0 } };
      open();
      await press("Restore…");
      expect((await screen.findByTestId("restore-verdict")).textContent).toContain("cannot say whether it ran");
      fireEvent.click(screen.getByRole("button", { name: "Forget this" }));
      expect(await screen.findByRole("button", { name: "Check the file" })).toBeTruthy();
      expect(calls("DELETE", "/backup/restore").length).toBe(1);
    });
  });

  describe("the command", () => {
    it("names the project from the file's own name, and the folder as the owner's to fill in", () => {
      expect(restoreCommand("demo-20261106T123005Z.tar.enc")).toBe('cd "${OPENASSIST_DIR:-$HOME/openassist}" && OPENASSIST_PROJECT=demo bash deploy/restore.sh "${OPENASSIST_HOME:-$HOME/.openassist}/backups/demo-20261106T123005Z.tar.enc" < passphrase.txt');
      expect(restoreCommand("openassist-20260101T000000Z.tar.enc")).toContain("OPENASSIST_PROJECT=openassist ");
    });
  });
});

describe("channels", () => {
  const TOKEN = "placeholder-bot-token-never-drawn";
  const CARD = "Every answer in a Discord chat is sent to discord.com, and Discord keeps it. The bot obeys your user ID alone; approvals stay in this browser for now.";
  const INVITE = "https://discord.com/oauth2/authorize?client_id={application_id}&scope=bot&permissions=309237746688";
  /* What `GET /channels` draws for Discord: `core/channels/registry.available(DISCORD)`. */
  const DISCORD: Available = { platform: "discord", title: "Discord", card: CARD, manual: "docs/manual/discord.md", invite: INVITE,
    fields: [{ key: "token", label: "Bot token", hint: "", placeholder: "Paste here", secret: true }] };
  const nothing: ChannelsRead = { platforms: ["discord"], channels: [], drops: {}, available: [DISCORD] };
  const live: ChannelsRead = {
    platforms: ["discord"], drops: { stranger: 2, duplicate: 5 }, available: [DISCORD],
    channels: [{ binding: { platform: "discord", owner_id: "123456789012345678", scope_id: "", channel_ids: [], dm: true }, connected: true,
                 identity: { bot_user_id: "9", application_id: "8", bot_name: "OpenAssist#1", scopes_seen: [], intents: [] } }],
  };

  const card = () => render(<ul><Channels /></ul>);

  describe("the Discord card", () => {
    let world: ChannelsRead;
    beforeEach(() => {
      world = nothing;
      mocks.api.mockReset();
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === "/channels") return Promise.resolve(world);
        if (path === "/channels/discord" && init?.method === "PUT") { world = live; return Promise.resolve({ platform: "discord", stored: true }); }
        if (path === "/channels/discord/check") return Promise.resolve({ platform: "discord", identity: live.channels[0]!.identity });
        if (path === "/channels/discord" && init?.method === "DELETE") { world = nothing; return Promise.resolve({ forgotten: true }); }
        return Promise.reject(new Error(`unexpected ${path}`));
      });
    });

    it("a deployment with no channels service says chat channels need the compose stack, and offers no platform", async () => {
      world = { platforms: [], channels: [], drops: {}, available: [], unavailable: "Chat channels run only in the compose deployment (docker compose up)." };
      card();
      expect(await screen.findByText(/run only in the compose deployment/)).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Set up" })).toBeNull();
    });

    it("a bot Discord closed for good says closed, with why, never Live", async () => {
      world = { ...live, channels: [{ ...live.channels[0]!, connected: false, closed: "Discord refused the token: it was reset or revoked. Replace it" }] };
      card();
      expect(await screen.findByText(/not connected \(closed: Discord refused the token: it was reset or revoked\. Replace it\)\. Press Check\./)).toBeTruthy();
      expect(screen.queryByText(/^Live as/)).toBeNull();
      expect(document.querySelector('[data-spec="settings.channels.discord"]')?.textContent).toContain("Discord");
    });

    it("connects a token alone once the card is understood, checks, and never draws the token back", async () => {
      card();
      fireEvent.click(await screen.findByRole("button", { name: "Set up" }));
      const form = screen.getByRole("form", { name: "Enrol a Discord bot" });
      fireEvent.change(within(form).getByLabelText(/Bot token/), { target: { value: TOKEN } });
      expect(within(form).queryByLabelText(/user ID/i)).toBeNull();
      expect(within(form).getByText(CARD)).toBeTruthy();
      const connect = within(form).getByRole("button", { name: "Connect" }) as HTMLButtonElement;
      expect(connect.disabled).toBe(true);
      fireEvent.click(within(form).getByLabelText("I understand"));
      expect(connect.disabled).toBe(false);
      fireEvent.click(connect);
      await screen.findByText(/Connected as OpenAssist#1/);
      expect(mocks.api).toHaveBeenCalledWith("/channels/discord", { method: "PUT", body: { token: TOKEN, understood: true } });
      await waitFor(() => expect(screen.getByText(/Live as OpenAssist#1/)).toBeTruthy());
      expect(document.body.innerHTML).not.toContain(TOKEN);
      expect(screen.getByText(/2 messages from anyone else or anywhere else ignored/)).toBeTruthy();
    });

    it("a live bot that obeys nobody offers its invite link and Pair; the account that sent the code is enrolled only on Enrol", async () => {
      const unpaired = { ...live.channels[0]!, binding: { ...live.channels[0]!.binding, owner_id: "" } };
      world = { ...live, channels: [unpaired] };
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === "/channels") return Promise.resolve(world);
        if (path === "/channels/discord/pair") {
          world = { ...world, pairing: { discord: { expires_s: 600, claimed: null } } };
          return Promise.resolve({ platform: "discord", code: "K7QM3XRP", expires_s: 600 });
        }
        if (path === "/channels/discord" && init?.method === "PUT") { world = live; return Promise.resolve({ platform: "discord", stored: true }); }
        if (path === "/channels/discord/check") return Promise.resolve({ platform: "discord", identity: live.channels[0]!.identity });
        return Promise.reject(new Error(`unexpected ${path}`));
      });
      card();
      expect(await screen.findByText(/obeys nobody yet\. Press Pair\./)).toBeTruthy();
      expect(screen.getByRole("link", { name: "Add the bot to your server" }).getAttribute("href")).toBe(INVITE.replace("{application_id}", "8"));
      fireEvent.click(screen.getByRole("button", { name: "Pair" }));
      expect(await screen.findByText("K7QM3XRP")).toBeTruthy();
      world = { ...world, pairing: { discord: { expires_s: 540, claimed: { user_id: "123456789012345678", name: "Alex", place: "dm" } } } };
      fireEvent.click(screen.getByRole("button", { name: "Check" }));
      const panel = await screen.findByRole("group", { name: "Enrol the account that sent the code" });
      expect(within(panel).getByText(/Alex \(ID 123456789012345678\) sent the code in a DM/)).toBeTruthy();
      expect(screen.queryByText("K7QM3XRP")).toBeNull();
      const enrol = within(panel).getByRole("button", { name: "Enrol" }) as HTMLButtonElement;
      expect(enrol.disabled).toBe(true);
      fireEvent.click(within(panel).getByLabelText("I understand"));
      fireEvent.click(enrol);
      await waitFor(() => expect(screen.getByText(/obeys your ID 123456789012345678 only/)).toBeTruthy());
      expect(mocks.api).toHaveBeenCalledWith("/channels/discord", { method: "PUT", body: { pair: true, understood: true } });
    });

    it("a Telegram bot's code is a deep link to the bot that sends it, and the row asks for its DM alone", async () => {
      const TELEGRAM: Available = { platform: "telegram", title: "Telegram", card: "DMs only", manual: "docs/manual/telegram.md", invite: "",
        pair_link: "https://t.me/{application_id}?start={code}", fields: DISCORD.fields };
      const bot = { binding: { platform: "telegram", owner_id: "", scope_id: "", channel_ids: [], dm: true }, connected: true,
        identity: { bot_user_id: "7000", application_id: "openassist_bot", bot_name: "OpenAssist", scopes_seen: [], intents: [] } };
      world = { platforms: ["telegram"], drops: {}, available: [TELEGRAM], channels: [bot] };
      mocks.api.mockImplementation((path: string) => {
        if (path === "/channels") return Promise.resolve(world);
        if (path === "/channels/telegram/pair") {
          world = { ...world, pairing: { telegram: { expires_s: 600, claimed: null } } };
          return Promise.resolve({ platform: "telegram", code: "K7QM3XRP", expires_s: 600 });
        }
        return Promise.reject(new Error(`unexpected ${path}`));
      });
      card();
      fireEvent.click(await screen.findByRole("button", { name: "Pair" }));
      const open = await screen.findByRole("link", { name: "open the bot in Telegram" });
      expect(open.getAttribute("href")).toBe("https://t.me/openassist_bot?start=K7QM3XRP");
      expect(screen.queryByText(/one channel it should answer in/)).toBeNull();
      expect(screen.queryByRole("link", { name: "Add the bot to your server" })).toBeNull();
    });

    it("a code hostd no longer holds is taken away with a word to make a new one, and the polling stops", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      try {
        const unpaired = { ...live.channels[0]!, binding: { ...live.channels[0]!.binding, owner_id: "" } };
        world = { ...live, channels: [unpaired] };
        mocks.api.mockImplementation((path: string) => {
          if (path === "/channels") return Promise.resolve(world);
          if (path === "/channels/discord/pair") {
            world = { ...world, pairing: { discord: { expires_s: 240, claimed: null } } };
            return Promise.resolve({ platform: "discord", code: "K7QM3XRP", expires_s: 600 });
          }
          return Promise.reject(new Error(`unexpected ${path}`));
        });
        card();
        fireEvent.click(await screen.findByRole("button", { name: "Pair" }));
        expect(await screen.findByText("K7QM3XRP")).toBeTruthy();
        expect(screen.getByText(/It works once, for 4 minutes\./)).toBeTruthy();
        world = { ...world, pairing: undefined };      // five messages from strangers spent it, or hostd restarted
        await act(async () => { vi.advanceTimersByTime(3000); });
        expect(await screen.findByText(CODE_EXPIRED)).toBeTruthy();
        expect(screen.queryByText("K7QM3XRP")).toBeNull();
        const reads = mocks.api.mock.calls.filter(([path]) => path === "/channels").length;
        await act(async () => { vi.advanceTimersByTime(30_000); });
        expect(mocks.api.mock.calls.filter(([path]) => path === "/channels").length).toBe(reads);
      } finally {
        vi.useRealTimers();
      }
    });

    it("while reading, and when hostd is down, one row says so under the channels hook", async () => {
      mocks.api.mockImplementation(() => Promise.reject(new Error("hostd_unreachable")));
      card();
      await waitFor(() => expect(document.querySelector('[data-spec="settings.channels"]')?.textContent).toContain("Could not read the chat channels"));
    });

    it("Remove forgets the enrolment", async () => {
      world = live;
      card();
      fireEvent.click(await screen.findByRole("button", { name: "Remove" }));
      await screen.findByText(/Removed\. The bot is disconnected/);
      expect(mocks.api).toHaveBeenCalledWith("/channels/discord", { method: "DELETE" });
    });
  });
});

describe("connect refresh", () => {
  const item: Connector = {
    slug: "gmail", name: "Gmail", vendor: "Google",
    siblings: [],
    live: { known: true, connected: false, account: null, client_configured: true },
  };

  describe("Settings ConnectRow start flow", () => {
    beforeEach(() => { mocks.api.mockReset(); });

    it("refreshes on a no-URL success", async () => {
      mocks.api.mockResolvedValue({});
      const onChanged = vi.fn();
      render(<ConnectRow item={item} reachable={true} onChanged={onChanged} />);
      fireEvent.click(screen.getByRole("button", { name: "Connect" }));
      await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    });

    it("does not refresh when an OAuth URL comes back", async () => {
      const start = deferred<{ url: string }>();
      mocks.api.mockReturnValue(start.promise);
      const onChanged = vi.fn();
      render(<ConnectRow item={item} reachable={true} onChanged={onChanged} />);
      fireEvent.click(screen.getByRole("button", { name: "Connect" }));
      expect(mocks.api).toHaveBeenCalledTimes(1);
      await act(async () => start.resolve({ url: "https://oauth.example/consent" }));
      expect(onChanged).not.toHaveBeenCalled();
    });
  });
});

describe("connected", () => {
  const live = (over: Record<string, unknown>) => ({ known: true, connected: false, account: null, client_configured: true, ...over });
  const ITEMS = [
    { slug: "gmail", name: "Gmail", vendor: "Google", siblings: [], live: live({ connected: true, account: "sam@example.com" }) },
    { slug: "calendar", name: "Calendar", vendor: "Google", siblings: [], live: live({}) },
  ];

  beforeEach(() => { mocks.api.mockReset(); });
  const open = () => render(<MemoryRouter initialEntries={["/settings/security"]}><Settings /></MemoryRouter>);

  describe("Connected accounts", () => {
    it("lists each connector with its state and the one control it allows", async () => {
      mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/connect/status" ? { items: ITEMS, hostd_reachable: true } : quiet(path)));
      open();
      const list = await screen.findByRole("list", { name: "connected accounts" });
      const [gmail, calendar] = within(list).getAllByRole("listitem");
      expect(gmail!.textContent).toContain("connected · sam@example.com");
      expect(within(gmail!).getByRole("button", { name: "Disconnect" })).toBeTruthy();
      expect(calendar!.textContent).toContain("not connected");
      expect(within(calendar!).getByRole("button", { name: "Connect" })).toBeTruthy();
    });

    it("a connector with no OAuth client of its own reads as not connected and offers 'Connect Google', which asks for the client", async () => {
      const items = [{ slug: "gmail", name: "Gmail", vendor: "google", siblings: [], live: live({ client_configured: false }) }];
      mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/connect/status" ? { items, hostd_reachable: true } : quiet(path)));
      open();
      const list = await screen.findByRole("list", { name: "connected accounts" });
      expect(list.textContent).toContain("not connected");
      expect(list.textContent).not.toMatch(/OAuth|Set client/);
      fireEvent.click(within(list).getByRole("button", { name: "Connect Google" }));
      expect(within(list).getByLabelText("google client id")).toBeTruthy();
      expect(within(list).getByLabelText("google client secret")).toBeTruthy();
    });

    it("says the credential boundary is not answering, with no control, when hostd cannot be reached", async () => {
      mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/connect/status" ? { items: ITEMS, hostd_reachable: false } : quiet(path)));
      open();
      const list = await screen.findByRole("list", { name: "connected accounts" });
      expect(within(list).getAllByText("the credential boundary is not answering")).toHaveLength(2);
      expect(within(list).queryByRole("button")).toBeNull();
    });

    it("says why the list is missing when the status cannot be read, and draws nothing when nothing is offered", async () => {
      mocks.api.mockImplementation((path: string) => path === "/connect/status" ? Promise.reject(new Error("down")) : Promise.resolve(quiet(path)));
      const { unmount } = open();
      expect((await screen.findByText("the accounts did not load: down"))).toBeTruthy();
      unmount();
      mocks.api.mockImplementation((path: string) => Promise.resolve(quiet(path)));
      open();
      await screen.findByRole("heading", { level: 1, name: "Security" });
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/connect/status"));
      expect(screen.queryByRole("list", { name: "connected accounts" })).toBeNull();
    });

    it("draws no connector as connected after a reload failed: the error row with Try again, and the list back when it answers", async () => {
      let status: () => Promise<unknown> = () => Promise.resolve({ items: ITEMS, hostd_reachable: true });
      mocks.api.mockImplementation((path: string, init?: { method?: string }) =>
        path === "/connect/status" ? status()
          : path.startsWith("/connect/gmail/disconnect") && init?.method === "POST" ? Promise.resolve({})
            : Promise.resolve(quiet(path)));
      open();
      const list = await screen.findByRole("list", { name: "connected accounts" });
      fireEvent.click(within(within(list).getAllByRole("listitem")[0]!).getByRole("button", { name: "Disconnect" }));
      status = () => Promise.reject(new Error("timed out"));
      fireEvent.click(await within(list).findByRole("button", { name: "Disconnect" }, { timeout: 2000 }));
      expect(await screen.findByText("the accounts did not load: timed out")).toBeTruthy();
      expect(screen.queryByText(/connected · sam@example.com/)).toBeNull();
      expect(screen.queryByRole("button", { name: "Disconnect" })).toBeNull();
      status = () => Promise.resolve({ items: ITEMS, hostd_reachable: true });
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(await screen.findByText(/connected · sam@example.com/)).toBeTruthy();
      expect(screen.queryByText(/did not load/)).toBeNull();
    });
  });

  describe("The account row", () => {
    it("does not read as still loading when /account failed, and Try again reads it again", async () => {
      let account: () => Promise<unknown> = () => Promise.reject(new Error("503"));
      mocks.api.mockImplementation((path: string) => path === "/account" ? account() : Promise.resolve(quiet(path)));
      open();
      expect((await screen.findByRole("alert")).textContent).toContain("503");
      expect(screen.queryByText("…")).toBeNull();
      account = () => Promise.resolve({ username: "robin" });
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
      expect(await screen.findByText("robin")).toBeTruthy();
      expect(screen.queryByRole("alert")).toBeNull();
    });
  });
});

describe("models moved", () => {
  beforeEach(() => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => Promise.resolve(quiet(path)));
  });

  describe("Settings without the model panel", () => {
    it("lists no Models & providers section, and keeps the others", async () => {
      render(<MemoryRouter initialEntries={["/settings"]}><Settings /></MemoryRouter>);
      await screen.findByRole("heading", { level: 2, name: "Appearance" });
      expect(screen.queryByRole("link", { name: "Models & providers" })).toBeNull();
      for (const kept of ["You", "Appearance", "Assistant", "Safety", "Notifications", "Setup and data"]) {
        expect(screen.getByRole("link", { name: kept })).toBeTruthy();
        expect(screen.getByRole("heading", { level: 2, name: kept })).toBeTruthy();
      }
    });

    it("has a row in Assistant that opens the Models page, beside the model menu and not instead of it", async () => {
      render(<MemoryRouter initialEntries={["/settings"]}><Settings /></MemoryRouter>);
      await screen.findByRole("heading", { level: 2, name: "Appearance" });
      const assistant = screen.getByRole("heading", { level: 2, name: "Assistant" }).closest("section")!;
      const models = within(assistant).getByRole("link", { name: /Models and providers/ });
      expect(models.getAttribute("href")).toBe("/models");
      expect(within(assistant).getByRole("combobox", { name: "model" })).toBeTruthy();
    });

    it("reads neither the providers nor the model roles (only the models and the chain the one default-model row offers)", async () => {
      render(<MemoryRouter initialEntries={["/settings"]}><Settings /></MemoryRouter>);
      await screen.findByRole("heading", { level: 2, name: "Appearance" });
      const paths = mocks.api.mock.calls.map(([p]) => String(p));
      expect(paths.filter((p) => p.startsWith("/providers") || p.startsWith("/models/roles"))).toEqual([]);
    });
  });
});

describe("new controls", () => {
  const lever = (over: Partial<Setting>): Setting => ({
    key: "x", label: "x", help: "", kind: "enum", choices: [], minimum: null, maximum: null, value: "", source: "default", ...over });
  const TZ = lever({ key: "assistant.tz", choices: ["America/Los_Angeles", "Asia/Tokyo", "Europe/London", "UTC"], value: "America/Los_Angeles" });
  const MODE = lever({ key: "chat.mode", choices: ["manual", "accept_edits", "plan", "auto"], value: "accept_edits" });
  const SLOTS = lever({ key: "subagents.slots", kind: "int", minimum: 1, value: 2 });

  const list = (ul: HTMLElement) => <ul>{ul}</ul>;
  afterEach(() => { cleanup(); mocks.api.mockReset(); });

  describe("Sign out", () => {
    it("posts /logout, clears what this browser kept, and leaves for the sign-in page", async () => {
      mocks.api.mockResolvedValue({ ok: true });
      localStorage.setItem("openassist:stream-snapshot", "{}");
      localStorage.setItem("oa.theme", "dark");
      const go = vi.fn();
      render(list(<SignOutItem go={go} />));
      fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
      await waitFor(() => expect(go).toHaveBeenCalledWith("/app"));
      expect(mocks.api).toHaveBeenCalledWith("/logout", { method: "POST" });
      expect(localStorage.getItem("openassist:stream-snapshot")).toBeNull();
      expect(localStorage.getItem("oa.theme")).toBe("dark");
    });

    it("says why when the sign-out failed, and stays, with what this browser kept cleared anyway", async () => {
      mocks.api.mockRejectedValue(new Error("the door did not answer"));
      localStorage.setItem("openassist:stream-snapshot", "{}");
      const go = vi.fn();
      render(list(<SignOutItem go={go} />));
      fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
      expect((await screen.findByRole("alert")).textContent).toContain("the door did not answer");
      expect(go).not.toHaveBeenCalled();
      expect(localStorage.getItem("openassist:stream-snapshot")).toBeNull();
    });

    it("reloads a page restored from the back-forward cache, and only that", () => {
      const reload = vi.fn();
      const stop = guardRestoredPages(reload);
      const shown = (persisted: boolean) => { const e = new Event("pageshow") as PageTransitionEvent; Object.defineProperty(e, "persisted", { value: persisted }); window.dispatchEvent(e); };
      shown(false);
      expect(reload).not.toHaveBeenCalled();
      shown(true);
      expect(reload).toHaveBeenCalledTimes(1);
      stop();
    });

    it("is on Settings › You and on the account page", async () => {
      mocks.api.mockImplementation((p: string) => Promise.resolve(p === "/settings" ? { settings: [TZ] } : quiet(p)));
      render(<MemoryRouter initialEntries={["/settings"]}><Settings /></MemoryRouter>);
      const you = await screen.findByRole("list", { name: "you" });
      expect(within(you).getByRole("button", { name: "Sign out" })).toBeTruthy();
      expect(within(you).getByRole("combobox", { name: "Time zone" })).toBeTruthy();
      cleanup();
      render(<MemoryRouter initialEntries={["/settings/security"]}><Settings /></MemoryRouter>);
      expect(await screen.findByRole("button", { name: "Sign out" })).toBeTruthy();
    });
  });

  describe("Time zone", () => {
    it("shows the zone in force and saves one picked from the list", async () => {
      const save = vi.fn().mockResolvedValue(undefined);
      render(list(<TimezoneItem row={TZ} save={save} />));
      const box = screen.getByRole("combobox", { name: "Time zone" }) as HTMLInputElement;
      expect(box.value).toBe("America/Los_Angeles");
      expect(screen.getByText("Memory's days, quiet hours and tasks on your zone follow this. The daily spend limit still resets at midnight UTC.")).toBeTruthy();
      fireEvent.change(box, { target: { value: "Asia/Tokyo" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(save).toHaveBeenCalledWith("assistant.tz", "Asia/Tokyo");
      expect((await screen.findByRole("status")).textContent).toContain("Saved");
    });

    it("will not save a name that is not a zone, and offers this browser's zone in one tap", () => {
      const save = vi.fn().mockResolvedValue(undefined);
      vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockReturnValue({ timeZone: "Europe/London" } as Intl.ResolvedDateTimeFormatOptions);
      render(list(<TimezoneItem row={TZ} save={save} />));
      fireEvent.change(screen.getByRole("combobox", { name: "Time zone" }), { target: { value: "Mars/Olympus" } });
      expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
      expect(screen.getByText('"Mars/Olympus" is not a zone this machine knows. Pick one from the list, such as Europe/London.')).toBeTruthy();
      /* A BUTTON WITH A PLATE AND A FINGER-SIZED HEIGHT ON A PHONE: drawn ghost, it read as plain text beside the box. */
      const button = screen.getByRole("button", { name: "Use this browser's zone (Europe/London)" });
      expect(button.className).toMatch(/border-line-hi/);
      expect(button.className).not.toMatch(/border-transparent|bg-transparent/);
      expect(button.className).toMatch(/max-nav:min-h-11/);
      fireEvent.click(button);
      expect(save).toHaveBeenCalledWith("assistant.tz", "Europe/London");
      vi.restoreAllMocks();
    });

    it("shows the server's refusal as it says it", async () => {
      render(list(<TimezoneItem row={TZ} save={vi.fn().mockRejectedValue(new Error("assistant.tz must be one of …"))} />));
      fireEvent.change(screen.getByRole("combobox", { name: "Time zone" }), { target: { value: "UTC" } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect((await screen.findByRole("alert")).textContent).toContain("assistant.tz must be one of");
    });
  });

  describe("New chats start in", () => {
    it("offers Manual, Accept edits, Plan and Auto, the composer's words, with the saved one chosen, and saves a pick", async () => {
      const save = vi.fn().mockResolvedValue(undefined);
      render(list(<DefaultModeItem row={MODE} save={save} />));
      const group = screen.getByRole("radiogroup", { name: "New chats start in" });
      expect(within(group).getAllByRole("radio").map((b) => b.textContent)).toEqual(["Manual", "Accept edits", "Plan", "Auto"]);
      expect(within(group).getByRole("radio", { name: "Accept edits" }).getAttribute("aria-checked")).toBe("true");
      fireEvent.click(within(group).getByRole("radio", { name: "Plan" }));
      expect(save).toHaveBeenCalledWith("chat.mode", "plan");
      expect((await screen.findByRole("status")).textContent).toBe("Saved. New chats start in Plan.");
    });

    it("says a failed save plainly", async () => {
      render(list(<DefaultModeItem row={MODE} save={vi.fn().mockRejectedValue(new Error("not allowed"))} />));
      fireEvent.click(screen.getByRole("radio", { name: "Manual" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not saved: not allowed");
    });
  });

  describe("Background tasks at once", () => {
    const policy = (cap: number) => mocks.api.mockImplementation((p: string) => Promise.resolve(p === "/policy" ? { bounds: [{ key: "max_subagent_slots", value: cap }] } : {}));

    it("shows the count and the machine's cap, steps within it, and saves", async () => {
      policy(3);
      const save = vi.fn().mockResolvedValue(undefined);
      render(list(<SlotsItem row={SLOTS} save={save} />));
      expect(await screen.findByText(/This machine allows up to 3\./)).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "One more" }));
      expect(save).toHaveBeenCalledWith("subagents.slots", 3);
      await screen.findByText("Saved. Up to 3 at once.");
    });

    it("will not step past the cap or below one", async () => {
      policy(2);
      render(list(<SlotsItem row={{ ...SLOTS, value: 2 }} save={vi.fn()} />));
      await screen.findByText(/This machine allows up to 2\./);
      expect((screen.getByRole("button", { name: "One more" }) as HTMLButtonElement).disabled).toBe(true);
      cleanup();
      render(list(<SlotsItem row={{ ...SLOTS, value: 1 }} save={vi.fn()} />));
      expect((screen.getByRole("button", { name: "One fewer" }) as HTMLButtonElement).disabled).toBe(true);
    });

    it("says a failed save plainly", async () => {
      policy(4);
      render(list(<SlotsItem row={SLOTS} save={vi.fn().mockRejectedValue(new Error("must be at least 1"))} />));
      fireEvent.click(screen.getByRole("button", { name: "One fewer" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not saved: must be at least 1");
    });
  });

  describe("Ask for your password on a card (approvals.reauth)", () => {
    const REAUTH = lever({ key: "approvals.reauth", choices: ["auto", "off", "risky", "always"], value: "auto" });

    it("offers Auto, Off, Risky and Always under its data-spec, Auto chosen by default, and saves a pick with its own words", async () => {
      const save = vi.fn().mockResolvedValue(undefined);
      render(<ReauthItem row={REAUTH} save={save} />);
      expect(document.querySelector('[data-spec="approvals.reauth"]')).toBeTruthy();
      const group = screen.getByRole("radiogroup", { name: "Ask for your password on a card" });
      expect(within(group).getAllByRole("radio").map((b) => b.textContent)).toEqual(["Auto", "Off", "Risky", "Always"]);
      expect(within(group).getByRole("radio", { name: "Auto" }).getAttribute("aria-checked")).toBe("true");
      fireEvent.click(within(group).getByRole("radio", { name: "Risky" }));
      expect(save).toHaveBeenCalledWith("approvals.reauth", "risky", "Saved. A risky card asks for your password.");
      expect(screen.getByText(/Lowering this asks for your password/)).toBeTruthy();
    });

    it("says a refused lowering plainly: the password sheet the write asked for was cancelled or wrong, and nothing changed", async () => {
      render(<ReauthItem row={{ ...REAUTH, value: "always" }} save={vi.fn().mockRejectedValue(new Error("your password was not given"))} />);
      fireEvent.click(screen.getByRole("radio", { name: "Off" }));
      expect((await screen.findByRole("alert")).textContent).toBe("Not saved: your password was not given");
    });
  });
});

describe("pages", () => {
  const lever = (key: string, value: unknown, choices: string[] = [], over: Record<string, unknown> = {}) => ({ key, label: key, help: "", kind: "enum", unit: "", choices, minimum: null, maximum: null, value, source: "default", ...over });
  const LEVERS = [
    lever("ask.read", "allow", ["allow", "ask", "deny"]), lever("ask.write", "ask", ["ask", "deny"]), lever("ask.send", "ask", ["ask", "deny"]), lever("ask.spend", "allow", ["allow", "deny"]),
    lever("ask.shell", "ask", ["ask", "deny"]), lever("ask.private", "ask", ["ask", "deny"]), lever("ask.unattended", "park", ["park", "deny"]),
    lever("assistant.proactivity", "balanced", ["quiet", "balanced", "proactive"]), lever("chat.mode", "act", ["ask", "plan", "act"]),
    lever("assistant.tz", "Europe/London", ["Europe/London", "America/New_York"], { kind: "string" }), lever("models.reviewer", "chain", [], { kind: "string" }),
    lever("subagents.slots", 2, [], { kind: "int" }), lever("retention.days", 0, ["7", "30"], { kind: "int" }), lever("retention.logs_days", 90, ["30", "90", "365"], { kind: "int" }),
  ];
  let puts: unknown[];
  let scrolled: string[];

  beforeEach(() => {
    puts = [];
    scrolled = [];
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
      if (path === "/settings" && init?.method === "PUT") { puts.push(init.body); return Promise.resolve({}); }
      if (path === "/settings") return Promise.resolve({ settings: LEVERS });
      if (path === "/ui/layout" && init?.method === "PUT") { puts.push(init.body); return Promise.resolve({}); }
      if (path === "/ui/layout") return Promise.resolve({ density: "comfortable" });
      if (path === "/health") return Promise.resolve({ version: "0.12.0" });
      if (path === "/policy") return Promise.resolve({ bounds: [{ key: "max_subagent_slots", value: 4 }] });
      return Promise.resolve(quiet(path));
    });
    Element.prototype.scrollIntoView = function scrollIntoView(this: Element) { scrolled.push(this.id); };
    delete document.documentElement.dataset.theme;
    delete document.documentElement.dataset.density;
  });

  const Place = () => { const l = useLocation(); return <output data-testid="place">{l.pathname + l.hash}</output>; };
  const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><Settings /><Place /></MemoryRouter>);
  const place = () => screen.getByTestId("place").textContent;

  describe("Privacy and asking", () => {
    it("is the levers as 'When should it ask me?', the things you've allowed, and Advanced, with none of the old words", async () => {
      at("/settings/privacy");
      expect(await screen.findByRole("heading", { level: 1, name: "Privacy and asking" })).toBeTruthy();
      expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["When should it ask me?", "Things you've allowedAll permissions", "Advanced"]);
      expect(screen.getByRole("link", { name: "All permissions" }).getAttribute("href")).toBe("/activity/permissions");
      const text = document.body.textContent ?? "";
      for (const old of ["Ask levers", "Standing grants", "Standing permissions", "Other classes", "Park as card", "Unattended writes", "Connector tiers", "Irreversible", "Start clean"]) expect(text).not.toContain(old);
      expect(text).toContain("Changes while I'm away");
    });

    it("keeps the connector risk levels and the sandbox choices behind Advanced, closed, and asks for no connector until it is opened", async () => {
      at("/settings/privacy");
      const fold = await screen.findByRole("button", { name: "Connector risk level and isolation" });
      expect(fold.getAttribute("aria-expanded")).toBe("false");
      expect(screen.queryByRole("heading", { level: 3, name: "Connector risk level" })).toBeNull();
      expect(mocks.api.mock.calls.some(([path]) => path === "/plugins")).toBe(false);
      fireEvent.click(fold);
      expect(await screen.findByRole("heading", { level: 3, name: "Connector risk level" })).toBeTruthy();
      expect(fold.getAttribute("aria-expanded")).toBe("true");
      await waitFor(() => expect(mocks.api.mock.calls.some(([path]) => path === "/plugins")).toBe(true));
    });

    it("opens Advanced when the address names it", async () => {
      at("/settings/privacy#advanced");
      const fold = await screen.findByRole("button", { name: "Connector risk level and isolation" });
      expect(fold.getAttribute("aria-expanded")).toBe("true");
      await waitFor(() => expect(scrolled).toContain("set-advanced"));
    });
  });

  describe("the old More settings address", () => {
    it("lands each old anchor on the page that holds it: /settings/advanced#levers is still the levers", async () => {
      for (const [old, now] of [["", "/settings/privacy"], ["#levers", "/settings/privacy#levers"], ["#grants", "/settings/privacy#grants"], ["#tiers", "/settings/privacy#advanced"],
                                ["#start-clean", "/chat"], ["#data", "/settings/data"], ["#endpoint", "/settings/apps#endpoint"], ["#tokens", "/settings/apps#tokens"]]) {
        const { unmount } = at(`/settings/advanced${old}`);
        await waitFor(() => expect(place()).toBe(now));
        unmount();
      }
    });

    it("scrolls the levers into view from the old address", async () => {
      at("/settings/advanced#levers");
      await screen.findByRole("heading", { level: 2, name: "When should it ask me?" });
      await waitFor(() => expect(scrolled).toContain("set-levers"));
    });

    it("an old panel name for the data page is the data page now, not a redirect away", async () => {
      at("/settings/data");
      expect(await screen.findByRole("heading", { level: 1, name: "Data" })).toBeTruthy();
      expect(place()).toBe("/settings/data");
    });
  });

  describe("Data and Use from other apps", () => {
    it("Data holds export, backup and restore, then retention, in the plain words, with an address for each", async () => {
      const folder = { folder: { ready: true, says: null }, holds: [], left_out: [], files: [] };
      mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/settings" ? { settings: LEVERS } : path === "/backup" ? folder : quiet(path)));
      at("/settings/data");
      await screen.findByRole("button", { name: "Export" });
      const rows = within(screen.getByRole("list", { name: "data" }));
      await rows.findByText("Your notes and settings, locked with a passphrase, into the folder you mounted. None yet.");
      expect(rows.getByText("Keep the full text of each run in Activity")).toBeTruthy();
      expect(document.body.textContent).not.toMatch(/write trail|approved rules|sealed with a passphrase|Keep prompt and response/);
      for (const id of ["set-export", "set-backup", "set-restore", "set-log-retention", "set-keep-text"]) expect(document.getElementById(id), id).toBeTruthy();
    });

    it("Use from other apps holds the address and the tokens, each with an address", async () => {
      at("/settings/apps");
      expect(await screen.findByRole("heading", { level: 1, name: "Use from other apps" })).toBeTruthy();
      expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Address", "Access tokens"]);
      expect(screen.getByRole("button", { name: "Copy the endpoint address" })).toBeTruthy();
      expect(document.body.textContent).not.toContain("OpenAI-compatible endpoint");
      for (const id of ["set-endpoint", "set-tokens"]) expect(document.getElementById(id), id).toBeTruthy();
    });

    it("scrolls to the row the address names", async () => {
      at("/settings/data#backup");
      await screen.findByRole("button", { name: "Export" });
      await waitFor(() => expect(scrolled).toContain("set-backup"));
    });
  });

  describe("Start clean is not a Settings row", () => {
    it("is on no Settings page: not the long one, not Privacy, not Data, not Use from other apps", async () => {
      for (const path of ["/settings", "/settings/safety", "/settings/setup", "/settings/privacy", "/settings/data", "/settings/apps", "/settings/advanced"]) {
        const { unmount } = at(path);
        await waitFor(() => expect(screen.getByTestId("place")).toBeTruthy());
        await screen.findAllByRole("heading");
        expect(screen.queryByRole("button", { name: /start .*clean|start clean/i }), path).toBeNull();
        expect(document.body.textContent, path).not.toMatch(/Start clean|Start “/);
        unmount();
      }
    });
  });

  describe("every section and row a search can name has an address", () => {
    it("the long page's sections and rows carry the ids the list of addresses names", async () => {
      at("/settings");
      await screen.findByRole("heading", { level: 2, name: "You" });
      for (const id of ["general", "appearance", "assistant", "safety", "notifications", "setup", "timezone", "signout", "theme", "text-size", "motion", "default-model", "mode", "background-tasks",
                        "proactivity", "reviewer", "allow-lasts", "shortcuts", "starter-setup", "switch-setup", "run-setup"]) {
        expect(document.getElementById(`set-${id}`), `set-${id}`).toBeTruthy();
      }
    });

    it("a row of the long page is scrolled to from its address", async () => {
      at("/settings/general#timezone");
      await waitFor(() => expect(scrolled).toContain("set-timezone"));
    });
  });

  describe("Saved, with Undo", () => {
    const toast = () => screen.findByTestId("toast");

    it("a lever says Saved. and Undo writes the old value back, and says so", async () => {
      at("/settings/privacy");
      const send = await screen.findByRole("group", { name: "Send: what happens first" });
      fireEvent.click(within(send).getByRole("button", { name: "Deny" }));
      expect((await toast()).textContent).toContain("Saved.");
      await waitFor(() => expect(puts).toEqual([{ values: { "ask.send": "deny" } }]));
      fireEvent.click(within(screen.getByTestId("toast")).getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(puts).toEqual([{ values: { "ask.send": "deny" } }, { values: { "ask.send": "ask" } }]));
      await waitFor(() => expect(screen.getByTestId("toast").textContent).toBe("Put back."));
      expect(within(screen.getByTestId("toast")).queryByRole("button", { name: "Undo" })).toBeNull();
    });

    it("the Proactivity dial says Saved. with Undo", async () => {
      at("/settings/assistant");
      fireEvent.click(await screen.findByRole("radio", { name: /^Quiet/ }));
      expect((await toast()).textContent).toContain("Saved.");
      fireEvent.click(within(screen.getByTestId("toast")).getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(puts).toEqual([{ values: { "assistant.proactivity": "quiet" } }, { values: { "assistant.proactivity": "balanced" } }]));
    });

    it("a refused save says nothing is saved: no toast, the control's own refusal", async () => {
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === "/settings" && init?.method === "PUT") return Promise.reject(new Error("not allowed"));
        if (path === "/settings") return Promise.resolve({ settings: LEVERS });
        return Promise.resolve(quiet(path));
      });
      at("/settings/privacy");
      fireEvent.click(within(await screen.findByRole("group", { name: "Send: what happens first" })).getByRole("button", { name: "Deny" }));
      expect(await screen.findByText("not allowed")).toBeTruthy();
      expect(screen.queryByTestId("toast")).toBeNull();
    });

    it("a setting that already speaks does not say it twice: the mode new chats start in keeps its own line", async () => {
      at("/settings/assistant");
      fireEvent.click(await screen.findByRole("radio", { name: /^Plan/ }));
      expect(await screen.findByText("Saved. New chats start in Plan.")).toBeTruthy();
      expect(screen.queryByTestId("toast")).toBeNull();
    });

    it("text size says Saved. with Undo, which puts the old size back", async () => {
      at("/settings/appearance");
      fireEvent.click(await screen.findByRole("button", { name: "Compact" }));
      expect((await toast()).textContent).toContain("Saved.");
      expect(document.documentElement.dataset.density).toBe("compact");
      fireEvent.click(within(screen.getByTestId("toast")).getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(document.documentElement.dataset.density).toBeUndefined());
      await waitFor(() => expect(puts).toEqual([{ density: "compact" }, { density: "comfortable" }]));
    });

    it("the theme says Saved. with Undo, which puts the old theme back", async () => {
      at("/settings/appearance");
      fireEvent.click(await screen.findByRole("button", { name: "Dark" }));
      expect((await toast()).textContent).toContain("Saved.");
      expect(document.documentElement.dataset.theme).toBe("dark");
      fireEvent.click(within(screen.getByTestId("toast")).getByRole("button", { name: "Undo" }));
      await waitFor(() => expect(document.documentElement.dataset.theme).toBeUndefined());
    });
  });

  describe("the words of the long page", () => {
    it("says 'you', not 'the local owner', and uses no ask-lever jargon", async () => {
      at("/settings");
      await screen.findByRole("heading", { level: 2, name: "You" });
      const text = document.body.textContent ?? "";
      expect(text).toContain("The only account on this machine");
      for (const old of ["local owner", "Ask levers", "Standing permissions", "Scopes on cards", "Security reviewer", "More settings", "Preset"]) expect(text, old).not.toContain(old);
      expect(text).toContain("Starter setup");
      expect(text).toContain("Model for the second safety check");
    });
  });
});

describe("password", () => {
  const answer = (path: string): Promise<unknown> =>
    Promise.resolve(path === "/password" ? { ok: true } : quiet(path));

  describe("the password row", () => {
    it("posts the new password to /password and stays signed in", async () => {
      mocks.api.mockImplementation(answer);
      render(<MemoryRouter initialEntries={["/settings/security"]}><Settings /></MemoryRouter>);
      const row = await screen.findByText("Password");
      expect(row).toBeTruthy();
      fireEvent.click(screen.getAllByRole("button", { name: "Change" })[0]!);
      fireEvent.change(screen.getByLabelText("current"), { target: { value: "old-one" } });
      fireEvent.change(screen.getByLabelText("new"), { target: { value: "new-one" } });
      fireEvent.change(screen.getByLabelText("new again"), { target: { value: "new-one" } });
      fireEvent.click(screen.getByRole("button", { name: "Change" }));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/password",
        { method: "POST", body: { current: "old-one", new: "new-one", confirm: "new-one" } }));
      expect(await screen.findByText(/this browser stays signed in/)).toBeTruthy();
    });

    it("draws Sign out beside the password and never calls /logout until it is pressed", async () => {
      mocks.api.mockImplementation(answer);
      render(<MemoryRouter initialEntries={["/settings/security"]}><Settings /></MemoryRouter>);
      await screen.findByText("Password");
      expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
      expect(mocks.api.mock.calls.some(([path]) => path === "/logout")).toBe(false);
    });
  });
});

describe("retention", () => {
  function row(over: Partial<Setting> = {}): Setting {
    return {
      key: "retention.days", label: "Keep the full text of each run in Activity",
      help: "Off: the trace keeps sizes and token counts, not the words.",
      kind: "int", unit: " days", choices: ["7", "30"], minimum: 0, maximum: null, value: 0,
      source: "default", ...over,
    };
  }
  const pressed = () => screen.getAllByRole("button").filter((b) => b.getAttribute("aria-pressed") === "true")
    .map((b) => b.textContent);

  describe("the retention row", () => {
    it("draws off, 7 days and 30 days from the lever, with off pressed by default", () => {
      render(<RetentionRow row={row()} save={vi.fn()} />);
      expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual(["off", "7 days", "30 days"]);
      expect(pressed()).toEqual(["off"]);
      expect(screen.getByRole("group", { name: "Keep the full text of each run in Activity" })).toBeTruthy();
    });

    it("presses the stored choice and saves the day count it is turned to", async () => {
      const save = vi.fn().mockResolvedValue(undefined);
      render(<RetentionRow row={row({ value: 7, source: "set" })} save={save} />);
      expect(pressed()).toEqual(["7 days"]);
      fireEvent.click(screen.getByText("30 days"));
      expect(save).toHaveBeenCalledWith("retention.days", 30);
      fireEvent.click(screen.getByText("off"));
      expect(save).toHaveBeenLastCalledWith("retention.days", 0);
    });

    it("shows a stored value above the ceiling as the ceiling, and says why", () => {
      render(<RetentionRow save={vi.fn()} row={row({
        value: 400, source: "set",
        inert: "400 days is more than this machine allows: the ceiling is 30, so 30 are kept.",
      })} />);
      expect(pressed()).toEqual(["30 days"]);
      expect(screen.getByText(/more than this machine allows/)).toBeTruthy();
    });

    it("says what a refused save was refused for", async () => {
      render(<RetentionRow row={row()} save={vi.fn().mockRejectedValue(new Error("not allowed"))} />);
      fireEvent.click(screen.getByText("7 days"));
      expect((await screen.findByRole("alert")).textContent).toContain("not allowed");
    });
  });

  describe("a retention change says so", () => {
    beforeEach(() => { unsay(); });
    afterEach(() => { unsay(); });
    it("log retention: a toast names the new keeping time after the save", async () => {
      const save = vi.fn().mockResolvedValue(undefined);
      render(<><LogRetentionRow row={row({ key: "retention.logs_days", choices: ["30", "90", "365"], value: 90 })} save={save} /><SaidToast /></>);
      fireEvent.change(screen.getByLabelText("Log retention"), { target: { value: "365" } });
      expect((await screen.findByTestId("said-toast")).textContent).toBe("Log retention set to 1 year.");
    });
    it("keep the full text: a toast says what is kept, and says nothing when the save was refused", async () => {
      const save = vi.fn().mockResolvedValue(undefined);
      const view = render(<><RetentionRow row={row()} save={save} /><SaidToast /></>);
      fireEvent.click(screen.getByText("30 days"));
      expect((await screen.findByTestId("said-toast")).textContent).toBe("Keeping the full text of each run for 30 days.");
      view.unmount();
      unsay();
      render(<><RetentionRow row={row()} save={vi.fn().mockRejectedValue(new Error("not allowed"))} /><SaidToast /></>);
      fireEvent.click(screen.getByText("7 days"));
      await screen.findByRole("alert");
      expect(screen.queryByTestId("said-toast")).toBeNull();
    });
  });

  describe("the Data section's retention row", () => {
    beforeEach(() => {
      mocks.api.mockReset();
      mocks.api.mockImplementation((path: string, opts?: { method?: string }) => {
        if (path === "/settings" && opts?.method === "PUT") return Promise.resolve({ saved: {} });
        if (path === "/settings") return Promise.resolve({ settings: [row()] });
        return Promise.resolve(quiet(path));
      });
    });

    it("sits in Data beside Export, and saves through PUT /settings", async () => {
      render(<MemoryRouter initialEntries={["/settings/data"]}><Settings /></MemoryRouter>);
      const data = await screen.findByRole("list", { name: "data" });
      await screen.findByText("30 days");
      expect(data.querySelector('[data-spec="settings.export"]')).toBeTruthy();
      expect(document.querySelector('[data-spec="settings.retention"]')).toBeTruthy();
      fireEvent.click(screen.getByText("7 days"));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/settings", {
        method: "PUT", body: { values: { "retention.days": 7 } } }));
    });
  });

  describe("the Log retention row", () => {
    const logs = (over: Partial<Setting> = {}): Setting => row({
      key: "retention.logs_days", label: "Log retention", choices: ["30", "90", "365"], minimum: 30, maximum: 3650, value: 90, ...over,
    });

    it("is the prototype's select of 30 days, 90 days and 1 year, 90 chosen, and says the audit chain is kept for ever", () => {
      render(<LogRetentionRow row={logs()} save={vi.fn()} />);
      const select = screen.getByRole("combobox", { name: "Log retention" }) as HTMLSelectElement;
      expect([...select.options].map((o) => o.textContent)).toEqual(["30 days", "90 days", "1 year"]);
      expect(select.value).toBe("90");
      expect(screen.getByText(/The audit chain is kept for ever\./)).toBeTruthy();
      expect(screen.getByText(/Runs and their traces/)).toBeTruthy();
    });

    it("promises the cost in Usage's total only: a task's own figure under By task goes with its runs", () => {
      render(<LogRetentionRow row={logs()} save={vi.fn()} />);
      expect(screen.getByText(/stays in Usage's total/)).toBeTruthy();
      expect(screen.getByText(/By task no longer counts them/)).toBeTruthy();
    });

    it("saves the day count it is turned to, and says what a refused save was refused for", async () => {
      const save = vi.fn().mockRejectedValue(new Error("not allowed"));
      render(<LogRetentionRow row={logs({ value: 30 })} save={save} />);
      fireEvent.change(screen.getByRole("combobox", { name: "Log retention" }), { target: { value: "365" } });
      expect(save).toHaveBeenCalledWith("retention.logs_days", 365);
      expect(await screen.findByText(/not allowed/)).toBeTruthy();
    });

    it("is on Data before the words-of-a-call row, which stays as the quieter second row", async () => {
      mocks.api.mockReset();
      mocks.api.mockImplementation((path: string) => path === "/settings"
        ? Promise.resolve({ settings: [logs(), row()] }) : Promise.resolve(quiet(path)));
      render(<MemoryRouter initialEntries={["/settings/data"]}><Settings /></MemoryRouter>);
      const log = await screen.findByRole("combobox", { name: "Log retention" });
      const text = screen.getByRole("group", { name: "Keep the full text of each run in Activity" });
      expect(log.compareDocumentPosition(text) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });
  });
});

describe("reviewer model", () => {
  const lever = (key: string, value: unknown, over: Record<string, unknown> = {}) => ({ key, label: key, help: "", kind: "enum", unit: "", choices: [], minimum: null, maximum: null, value, source: "default", ...over });
  const MODELS = { data: [
    { id: "ollama-local/qwen3", kind: "provider", provider: "ollama-local", label: "qwen3", local: true, available: true },
    { id: "anthropic/claude-haiku", kind: "provider", provider: "anthropic", label: "claude-haiku", local: false, available: true },
  ] };
  let settings: unknown[];
  let puts: unknown[];

  beforeEach(() => {
    puts = [];
    settings = [lever("models.reviewer", "chain", { choices: ["chain", "ollama-local/qwen3", "anthropic/claude-haiku"] })];
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
      if (path === "/settings" && init?.method === "PUT") {
        /* The server keeps what it was given, so the page's re-read shows the pick. */
        const values = (init.body as { values: Record<string, unknown> }).values;
        puts.push(init.body);
        settings = [lever("models.reviewer", values["models.reviewer"], { source: "set", choices: ["chain", "ollama-local/qwen3", "anthropic/claude-haiku"] })];
        return Promise.resolve({});
      }
      if (path === "/settings") return Promise.resolve({ settings });
      if (path === "/models") return Promise.resolve(MODELS);
      if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
      if (path === "/health") return Promise.resolve({ version: "0.12.0" });
      return Promise.resolve(quiet(path));
    });
  });

  const safety = async () => within((await screen.findByRole("heading", { level: 2, name: "Safety" })).closest("section")!);
  const open = () => render(<MemoryRouter initialEntries={["/settings"]}><Settings /></MemoryRouter>);

  describe("the security reviewer's model", () => {
    it("is a row of Safety with the model menu: Auto while the lever is chain, and says it uses the chat's own models and only advises", async () => {
      open();
      const row = await safety();
      expect(await row.findByText("Model for the second safety check")).toBeTruthy();
      expect(row.getByText("Auto: the chat's own models look at a call before its card shows, and your Utility model does the check the card shows. It only advises; you still decide.")).toBeTruthy();
      expect(row.getByRole("combobox", { name: "model" }).textContent).toContain("Auto");
    });

    it("writes the pick the owner makes in the menu, and Auto writes chain", async () => {
      open();
      const row = await safety();
      fireEvent.click(await row.findByRole("combobox", { name: "model" }));
      fireEvent.click(await screen.findByRole("option", { name: /qwen3/ }));
      await waitFor(() => expect(puts).toEqual([{ values: { "models.reviewer": "ollama-local/qwen3" } }]));
      await waitFor(() => expect(row.getByRole("combobox", { name: "model" }).textContent).toContain("qwen3"));
      fireEvent.click(await row.findByRole("combobox", { name: "model" }));
      fireEvent.click(await screen.findByRole("option", { name: "Auto" }));
      await waitFor(() => expect(puts[1]).toEqual({ values: { "models.reviewer": "chain" } }));
    });

    it("says a refused pick, and a cancelled password sheet, with the one lead every page uses", async () => {
      const refuse = (error: Error) => mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === "/settings" && init?.method === "PUT") return Promise.reject(error);
        if (path === "/settings") return Promise.resolve({ settings });
        if (path === "/models") return Promise.resolve(MODELS);
        if (path === "/models/chain") return Promise.resolve({ chain: [], answers_now: null });
        return Promise.resolve(quiet(path));
      });
      for (const [error, said] of [
        [new Error("the store is busy"), "Not saved: the store is busy"],
        [Object.assign(new Error("Use claude-haiku for the second safety check"), { declined: true }), "Not saved: you cancelled “Use claude-haiku for the second safety check”."],
      ] as const) {
        refuse(error);
        const { unmount } = open();
        const row = await safety();
        fireEvent.click(await row.findByRole("combobox", { name: "model" }));
        fireEvent.click(await screen.findByRole("option", { name: /claude-haiku/ }));
        expect((await row.findByRole("alert")).textContent).toBe(said);
        unmount();
      }
    });

    it("says where a pick runs, and which model does the check a card shows, in the sentence Models › Utility says from the same lever", async () => {
      settings = [lever("models.reviewer", "ollama-local/qwen3", { source: "set" })];
      const first = open();
      expect(await (await safety()).findByText(/on your network, so what it reads stays home/)).toBeTruthy();
      first.unmount();
      settings = [lever("models.reviewer", "anthropic/claude-haiku", { source: "set" })];
      open();
      expect(await (await safety()).findByText(/in the cloud, so what it reads is sent there.*Your Utility model does the check the card shows/)).toBeTruthy();
      /* ONE LEVER, TWO PAGES: Utility does the check a card shows exactly when the reviewer is not a model on this machine. */
      expect(reviewerWords(reviewerPlace("ollama-local/qwen3", MODELS.data)).utility).not.toMatch(/safety check/);
      for (const value of ["chain", "anthropic/claude-haiku"]) expect(reviewerWords(reviewerPlace(value, MODELS.data)).utility).toMatch(/second safety check that each approval card shows/);
    });

    it("is not drawn where the registry does not declare the lever", async () => {
      settings = [];
      open();
      const row = await safety();
      expect(row.queryByText("Model for the second safety check")).toBeNull();
    });
  });
});

describe("sections", () => {
  const lever = (key: string, value: unknown, over: Record<string, unknown> = {}) => ({ key, label: key, help: "", kind: "enum", unit: "", choices: [], minimum: null, maximum: null, value, source: "default", ...over });
  const PROACTIVITY = lever("assistant.proactivity", "balanced", { choices: ["quiet", "balanced", "proactive"] });
  let settings: unknown[];
  let put: (body: unknown) => Promise<unknown>;

  beforeEach(() => {
    settings = [PROACTIVITY, lever("ntfy.topic", "", { kind: "string" })];
    put = () => Promise.resolve({});
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
      if (path === "/settings" && init?.method === "PUT") return put(init.body);
      if (path === "/settings") return Promise.resolve({ settings });
      if (path === "/health") return Promise.resolve({ version: "0.12.0" });
      return Promise.resolve(quiet(path));
    });
  });

  const open = (path = "/settings") => render(<MemoryRouter initialEntries={[path]}><Settings /></MemoryRouter>);
  const section = async (name: string) => within((await screen.findByRole("heading", { level: 2, name })).closest("section")!);

  describe("the tabs", () => {
    it("are 44px boxes on a phone with the pill drawn 32 high behind the words, and the strip keeps its height", async () => {
      open();
      const tab = await screen.findByRole("link", { name: "Assistant" });
      expect(tab.className).toEqual(expect.stringContaining("max-nav:min-h-11"));
      expect(tab.className).toEqual(expect.stringContaining("max-nav:before:inset-y-1.5"));
      expect(screen.getByRole("link", { name: "Privacy and asking" }).className).toEqual(expect.stringContaining("max-nav:min-h-11"));
      expect(screen.getByRole("navigation", { name: "settings sections" }).className).toContain("max-nav:-my-1.5");
    });
  });

  describe("You", () => {
    it("names the account, says there is no email or profile on file, and leads to the persona", async () => {
      open();
      const you = await section("You");
      expect(await you.findByText("robin")).toBeTruthy();
      expect(you.getByText(/no email or profile on file/)).toBeTruthy();
      expect(you.queryByText(/local owner/)).toBeNull();
      expect(you.getByRole("link", { name: "Persona" }).getAttribute("href")).toBe("/memory/persona");
    });
  });

  describe("Proactivity", () => {
    it("is a dial of three levels with the one in force checked, and says a level only changes what is suggested", async () => {
      open();
      const dial = within(await screen.findByRole("radiogroup", { name: "Proactivity" }));
      expect(dial.getAllByRole("radio").map((r) => [r.textContent?.match(/Quiet|Balanced|Proactive/)?.[0], r.getAttribute("aria-checked")])).toEqual([["Quiet", "false"], ["Balanced", "true"], ["Proactive", "false"]]);
      expect(screen.getByText("Proactive items arrive as cards set to Ask. It never messages anyone for you.")).toBeTruthy();
      expect(dial.getByRole("radio", { name: /^Quiet/ }).textContent).toContain("Only what you ask for. Morning cards still wait on Today.");
    });

    it("writes the level through PUT /settings, once, and holds the dial while it is written", async () => {
      let done!: () => void;
      put = () => new Promise((resolve) => { done = () => resolve({}); });
      open();
      const quiet_ = await screen.findByRole("radio", { name: /^Quiet/ });
      fireEvent.click(quiet_);
      fireEvent.click(screen.getByRole("radio", { name: /^Proactive/ }));
      expect(screen.getByRole("radiogroup", { name: "Proactivity" }).getAttribute("aria-busy")).toBe("true");
      done();
      await waitFor(() => expect(screen.getByRole("radiogroup", { name: "Proactivity" }).getAttribute("aria-busy")).toBeNull());
      const writes = mocks.api.mock.calls.filter(([, init]) => init?.method === "PUT");
      expect(writes).toEqual([["/settings", { method: "PUT", body: { values: { "assistant.proactivity": "quiet" } } }]]);
    });

    it("says why a level was refused", async () => {
      put = () => Promise.reject(new ApiError(400, "that is not a level"));
      open();
      fireEvent.click(await screen.findByRole("radio", { name: /^Quiet/ }));
      expect(await screen.findByText("that is not a level")).toBeTruthy();
    });

    it("is not drawn where the registry does not declare it", async () => {
      settings = [];
      open();
      await screen.findByRole("heading", { level: 2, name: "Notifications" });
      expect(screen.queryByRole("radiogroup", { name: "Proactivity" })).toBeNull();
    });
  });

  describe("Notifications", () => {
    it("draws Push as ONE switch row, off with no topic set and saying so, and nothing that is not built (no Telegram, no Signal)", async () => {
      open();
      const channels = await section("Notifications");
      const push = channels.getByRole("switch", { name: /^Phone alerts \(ntfy\)/ });
      expect(push.getAttribute("aria-checked")).toBe("false");
      expect(push.textContent).toContain("No topic set: nothing is pushed.");
      expect(channels.queryByRole("link", { name: "Set up push notifications" })).toBeNull();
      expect(channels.queryByText("Telegram")).toBeNull();
      expect(channels.queryByText("Signal")).toBeNull();
      expect(screen.queryByText("Later")).toBeNull();
    });

    it("names the topic once one is set", async () => {
      settings = [PROACTIVITY, lever("ntfy.topic", "my-openassist", { kind: "string" })];
      open();
      const channels = await section("Notifications");
      const push = channels.getByRole("switch", { name: /^Phone alerts \(ntfy\)/ });
      expect(push.getAttribute("aria-checked")).toBe("true");
      expect(push.textContent).toContain("topic my-openassist · criticals and chain breaks");       // the words say what is pushed, which is the two things built
    });

    it("switches off by clearing the topic, and Undo puts the same topic back", async () => {
      settings = [PROACTIVITY, lever("ntfy.topic", "my-openassist", { kind: "string" })];
      const puts: unknown[] = [];
      put = (body) => { puts.push(body); return Promise.resolve({}); };
      open();
      const channels = await section("Notifications");
      fireEvent.click(channels.getByRole("switch", { name: /^Phone alerts \(ntfy\)/ }));
      await waitFor(() => expect(puts).toEqual([{ values: { "ntfy.topic": "" } }]));
      fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
      await waitFor(() => expect(puts).toEqual([{ values: { "ntfy.topic": "" } }, { values: { "ntfy.topic": "my-openassist" } }]));
    });

    it("goes to Security to type a topic when switched on with none (a topic is the owner's to name)", async () => {
      open();
      const channels = await section("Notifications");
      fireEvent.click(channels.getByRole("switch", { name: /^Phone alerts \(ntfy\)/ }));
      expect(screen.queryByRole("heading", { level: 2, name: "Notifications" })).toBeNull();      // the page left Settings for Security
    });
  });

  describe("Assistant and Safety", () => {
    it("draws the model for new chats as a menu pill, with Models, Memory and Usage rows and the Proactivity dial under them", async () => {
      settings = [PROACTIVITY, lever("ntfy.topic", "", { kind: "string" }), lever("models.chain", ["custom/stub-large", "custom/stub-small"], { kind: "list" })];
      const puts: unknown[] = [];
      put = (body) => { puts.push(body); return Promise.resolve({}); };
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => (path === "/models"
        ? Promise.resolve({ data: ["custom/stub-large", "custom/stub-small"].map((id) => ({ id, kind: "provider", provider: "custom", available: true })) }) : base(path, init)));
      open();
      const assistant = await section("Assistant");
      expect(assistant.getByText("Main model")).toBeTruthy();
      expect(assistant.getByRole("combobox", { name: "model" }).textContent).toContain("stub-large");
      /* AUTO IS NOT OFFERED HERE, where it did nothing; a pick moves the model to the top of the order, and the toast says so. */
      fireEvent.click(assistant.getByRole("combobox", { name: "model" }));
      expect(screen.queryByRole("option", { name: "Auto" })).toBeNull();
      fireEvent.click(await screen.findByRole("option", { name: /stub-small/ }));
      await waitFor(() => expect(puts).toContainEqual({ values: { "models.chain": ["custom/stub-small", "custom/stub-large"] } }));
      expect(await screen.findByText("Moved stub-small to the top of your model order.")).toBeTruthy();
      expect(assistant.getByRole("link", { name: /^Memory/ }).getAttribute("href")).toBe("/memory");
      expect(assistant.getByRole("link", { name: /^Usage/ }).getAttribute("href")).toBe("/activity/usage");
      expect(assistant.getByRole("radiogroup", { name: "Proactivity" })).toBeTruthy();
      expect(assistant.getByRole("link", { name: /^Models and providers/ }).getAttribute("href")).toBe("/models");
    });

    it("names the model that answers and says why when the first choice failed its last try", async () => {
      settings = [PROACTIVITY, lever("models.chain", ["custom/claude/haiku", "custom/qwen"], { kind: "list" })];
      const health = { chain: [], answers_now: "custom/qwen", answers_now_label: "qwen", first_label: "claude/haiku", note: "claude/haiku is asked first; its last try failed (502), so qwen answers if it fails again." };
      mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
        if (path === "/settings" && init?.method === "PUT") return put(init.body);
        if (path === "/settings") return Promise.resolve({ settings });
        if (path === "/models/chain") return Promise.resolve(health);
        if (path === "/health") return Promise.resolve({ version: "0.12.0" });
        return Promise.resolve(quiet(path));
      });
      open();
      const assistant = await section("Assistant");
      await waitFor(() => expect(assistant.getByRole("combobox", { name: "model" }).textContent).toContain("qwen"));
      expect(assistant.getByRole("combobox", { name: "model" }).textContent).not.toContain("claude/haiku");
      expect(assistant.getByText(health.note)).toBeTruthy();
    });

    it("says how long an Allow lasts, leads to when to ask me and the Vault, and draws no Touch ID row", async () => {
      mocks.api.mockImplementation((path: string) => path === "/policy"
        ? Promise.resolve({ bounds: [{ key: "run_grant_ttl_secs", display: "17 min" }] }) : Promise.resolve(path === "/settings" ? { settings } : quiet(path)));
      open();
      const safety = await section("Safety");
      expect(safety.getByText("How long an “Allow” lasts")).toBeTruthy();
      expect(safety.queryByText("Scopes on cards")).toBeNull();
      expect(safety.getByText(/“Always” only on tool switches, never on private data or purchases\./)).toBeTruthy();
      /* A sentence with no control, and "for this task" unsaid; it now says the answer, and leads to where its times are. */
      expect(safety.getByRole("link", { name: /^How long an “Allow” lasts.*In a chat, “Allow for this task” lasts until this answer ends, and 17 min at most; in a background task, until the task ends\./ }).getAttribute("href")).toBe("/limits");
      expect(safety.queryByText("Touch ID on high-risk cards")).toBeNull();
      expect(safety.getByRole("link", { name: /^When to ask me/ }).getAttribute("href")).toBe("/settings/privacy#levers");
      expect(safety.getByRole("link", { name: /^Things you've allowed/ }).getAttribute("href")).toBe("/activity/permissions");
      expect(safety.queryByText(/Ask levers|Standing permissions/)).toBeNull();
      expect(safety.getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["/security", "/vault", "/activity/permissions", "/settings/privacy#levers", "/limits", "/limits"]);
    });

    it("links the account, Data and Use from other apps under Setup and data, and ends with the version", async () => {
      open();
      const more = await section("Setup and data");
      const hrefs = more.getAllByRole("link").map((a) => a.getAttribute("href"));
      expect(hrefs.slice(-4)).toEqual(["/settings/security", "/settings/data", "/settings/apps", "/settings/health"]);
      expect(more.queryByText("More settings")).toBeNull();
      expect(await screen.findByText(/^OpenAssist 0\.12\.0/)).toBeTruthy();
    });

    it("holds Brand under Appearance, with no second link to it at the foot", async () => {
      open();
      const look = await section("Appearance");
      expect(look.getByRole("link", { name: /^Brand/ }).getAttribute("href")).toBe("/brand");
    });
  });

  describe("Setup", () => {
    it("runs the first-run steps again: setup goes back to new, then the steps open, and nothing is deleted", async () => {
      const written: unknown[] = [];
      put = (body) => { written.push(body); return Promise.resolve({}); };
      render(<MemoryRouter initialEntries={["/settings/setup"]}><Settings /><Routes><Route path="/welcome" element={<output data-testid="welcome" />} /></Routes></MemoryRouter>);
      const setup = await section("Setup and data");
      expect(setup.getByText("The first-run steps, from the start. Nothing is deleted.")).toBeTruthy();
      fireEvent.click(setup.getByRole("button", { name: "Run setup" }));
      await waitFor(() => expect(written).toEqual([{ values: { "setup.state": "new" } }]));
      expect(await screen.findByTestId("welcome")).toBeTruthy();
      expect(mocks.api.mock.calls.some(([, init]) => init?.method === "DELETE")).toBe(false);
    });

    it("says when setup could not be started and stays on Settings", async () => {
      put = () => Promise.reject(new ApiError(500, "the store failed", "boom"));
      open("/settings/setup");
      fireEvent.click((await (await section("Setup and data")).findByRole("button", { name: "Run setup" })));
      expect(await screen.findByText("Not started: the store failed")).toBeTruthy();
    });
  });

  describe("Use from other apps", () => {
    it("shows the endpoint address of this console and copies it", async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
      open("/settings/apps");
      const url = `${window.location.origin}/v1`;
      expect(await screen.findByText(url)).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Copy the endpoint address" }));
      await waitFor(() => expect(writeText).toHaveBeenCalledWith(url));
      expect(await screen.findByText("Copied.")).toBeTruthy();
    });

    it("says when the browser would not copy", async () => {
      Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn().mockRejectedValue(new Error("not allowed")) }, configurable: true });
      open("/settings/apps");
      fireEvent.click(await screen.findByRole("button", { name: "Copy the endpoint address" }));
      expect(await screen.findByText("Not copied: not allowed")).toBeTruthy();
    });

    it("holds the data rows, and no model chain: the background chain is on the Models page", async () => {
      settings = [lever("models.background", ["ollama-local/alpha"], { kind: "list", choices: ["ollama-local/alpha", "ollama-local/zeta"], maximum: 8 })];
      open("/settings/privacy");
      expect(await screen.findByRole("heading", { level: 2, name: "Advanced" })).toBeTruthy();
      expect(screen.queryByRole("list", { name: "the background chain, in order" })).toBeNull();
      cleanup();
      open("/settings/data");
      expect(await screen.findByRole("heading", { level: 1, name: "Data" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Export" })).toBeTruthy();
      expect(screen.queryByRole("list", { name: "the background chain, in order" })).toBeNull();
    });
  });
});

describe("setup", () => {
  const lever = (key: string, value: unknown, over: Record<string, unknown> = {}) => ({ key, label: key, help: "", kind: "enum", unit: "", choices: [], minimum: null, maximum: null, value, source: "default", ...over });
  const PRESETS = [
    { id: "homelab", name: "Homelab", icon: "server", blurb: "b", layout: "Today + Homelab, My Mac", picks: ["checked:filesystem"],
      spaces: [{ template: "homelab", title: "Homelab", held: false }, { template: "documents", title: "My Mac", held: true }] },
    { id: "work", name: "Work", icon: "briefcase", blurb: "b", layout: "Today + Work", picks: ["checked:github"], spaces: [{ template: "work", title: "Work", held: false }] },
    { id: "custom", name: "Start empty", icon: "settings", blurb: "b", layout: "Today, nothing connected", picks: [], spaces: [] },
  ];
  const CHECKED = [{ name: "filesystem", title: "Filesystem", tier: "low", version: "1", installed: false }, { name: "github", title: "GitHub", tier: "medium", version: "1", installed: true }];

  let kept: string;
  let choose: (id: string) => Promise<unknown>;
  let install: (source: string) => Promise<unknown>;

  beforeEach(() => {
    kept = "work";
    choose = (id) => Promise.resolve({ preset: id, spaces: (PRESETS.find((p) => p.id === id)?.spaces ?? []).filter((s) => !s.held).map((s) => ({ template: s.template, name: s.template, title: s.title, source: `checked:${s.template}` })) });
    install = () => Promise.resolve({ job: "j1" });
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
      if (path === "/settings" && init?.method === "PUT") return Promise.resolve({});
      if (path === "/settings") return Promise.resolve({ settings: [lever("setup.preset", kept, { choices: ["", "homelab", "work", "custom"] }), lever("setup.state", "done", { choices: ["new", "done"] })] });
      if (path === "/spaces/presets") return Promise.resolve(PRESETS);
      if (path === "/plugins/checked") return Promise.resolve(CHECKED);
      if (path.startsWith("/spaces/presets/") && init?.method === "POST") return choose(path.split("/")[3]!);
      if (path === "/plugins/install" && init?.method === "POST") return install((init.body as { source: string }).source);
      return Promise.resolve(quiet(path));
    });
  });

  const Where = () => <output data-testid="where">{useLocation().pathname}</output>;
  const open = () => render(<MemoryRouter initialEntries={["/settings"]}><Routes><Route path="/settings/*" element={<Settings />} /><Route path="*" element={<Where />} /></Routes></MemoryRouter>);
  const setup = async () => within((await screen.findByRole("heading", { level: 2, name: "Setup and data" })).closest("section")!);
  const calls = (method: string, prefix: string) => mocks.api.mock.calls.filter(([p, init]) => String(p).startsWith(prefix) && init?.method === method);

  describe("the preset in force", () => {
    it("names it with the line it draws, and offers the five to switch to", async () => {
      open();
      const s = await setup();
      expect(await s.findByText("Starter setup: Work")).toBeTruthy();
      expect(s.getByText("Today + Work")).toBeTruthy();
      const seg = within(s.getByRole("group", { name: "Starter setup" }));
      expect(seg.getAllByRole("button").map((b) => [b.textContent, b.getAttribute("aria-pressed")])).toEqual([["Homelab", "false"], ["Work", "true"], ["Start empty", "false"]]);
      expect(s.getByText(/Nothing is installed until you approve each, and nothing is removed\./)).toBeTruthy();
    });

    it("says none is chosen until one is", async () => {
      kept = "";
      open();
      const s = await setup();
      expect(await s.findByText("Starter setup: not chosen yet")).toBeTruthy();
      expect(s.queryAllByRole("button", { pressed: true })).toEqual([]);
    });
  });

  const confirm = async () => fireEvent.click(await screen.findByRole("button", { name: "Switch" }));

  describe("Switch starter setup", () => {
    it("remembers the choice, starts a card for each space not held and each connector not installed, and says how many wait", async () => {
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Homelab" }));
      await confirm();
      await waitFor(() => expect(calls("POST", "/spaces/presets/").map(([p]) => p)).toEqual(["/spaces/presets/homelab"]));
      await waitFor(() => expect(calls("POST", "/plugins/install").map(([, init]) => init.body)).toEqual([{ source: "checked:homelab" }, { source: "checked:filesystem" }]));
      expect(await s.findByText("2 cards wait for your OK in Connectors.")).toBeTruthy();
      /* The choice is the route's to write: this page writes no setting of its own for it. */
      expect(calls("PUT", "/settings").length).toBe(0);
    });

    /* A press used to file the install cards at once. It asks first, with the count, and Cancel files nothing. */
    it("asks first, with what it will ask to install, and starts nothing until Switch", async () => {
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Homelab" }));
      const ask = await screen.findByRole("dialog", { name: "Switch to Homelab?" });
      expect(within(ask).getByText("This will ask to install 1 space and 1 connector. Nothing is installed until you approve each.")).toBeTruthy();
      expect(within(ask).getAllByRole("button").map((b) => b.textContent)).toEqual(expect.arrayContaining(["Cancel", "Switch"]));
      expect(calls("POST", "/spaces/presets/").length).toBe(0);
      expect(calls("POST", "/plugins/install").length).toBe(0);
      fireEvent.click(within(ask).getByRole("button", { name: "Switch" }));
      await waitFor(() => expect(calls("POST", "/spaces/presets/").length).toBe(1));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    });

    it("Cancel closes the question and starts nothing", async () => {
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Homelab" }));
      fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
      expect(calls("POST", "/spaces/presets/").length).toBe(0);
      expect(calls("POST", "/plugins/install").length).toBe(0);
      expect(s.getByText("Starter setup: Work")).toBeTruthy();
    });

    it("says when a switch has nothing new to install", async () => {
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Start empty" }));
      const ask = await screen.findByRole("dialog", { name: "Switch to Start empty?" });
      expect(within(ask).getByText("It has nothing new to install, so nothing changes but the choice.")).toBeTruthy();
    });

    it("does nothing for the preset already in force", async () => {
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Work" }));
      expect(calls("POST", "/spaces/presets/").length).toBe(0);
      expect(calls("POST", "/plugins/install").length).toBe(0);
    });

    it("names what did not start and still starts the rest", async () => {
      install = (source) => (source === "checked:homelab" ? Promise.reject(new ApiError(502, "could not pull it", "pull_failed")) : Promise.resolve({ job: "j2" }));
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Homelab" }));
      await confirm();
      expect((await s.findByText(/Not started: Homelab \(could not pull it\)/)).textContent).toContain("1 card waits for your OK in Connectors.");
    });

    it("says why when the choice could not be made, and starts nothing", async () => {
      choose = () => Promise.reject(new ApiError(503, "the spaces could not be read", "spaces_unreadable"));
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Homelab" }));
      await confirm();
      expect(await s.findByText(/Not started: Homelab \(the spaces could not be read\)/)).toBeTruthy();
      expect(calls("POST", "/plugins/install").length).toBe(0);
    });

    it("a preset that brings and suggests nothing new says so", async () => {
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Start empty" }));
      await confirm();
      expect(await s.findByText(/Nothing new to start/)).toBeTruthy();
    });
  });

  describe("Run setup again", () => {
    it("sets the steps new and opens them, deleting nothing", async () => {
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Run setup" }));
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/welcome"));
      expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "setup.state": "new" } }]);
      expect(calls("DELETE", "/").length).toBe(0);
    });

    it("stays and says so when it could not be started", async () => {
      mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
        if (path === "/settings" && init?.method === "PUT") return Promise.reject(new ApiError(500, "the store failed", "boom"));
        if (path === "/settings") return Promise.resolve({ settings: [lever("setup.preset", "work")] });
        if (path === "/spaces/presets") return Promise.resolve(PRESETS);
        return Promise.resolve(quiet(path));
      });
      open();
      const s = await setup();
      fireEvent.click(await s.findByRole("button", { name: "Run setup" }));
      expect(await s.findByText("Not started: the store failed")).toBeTruthy();
    });
  });
});

describe("vault panel", () => {
  const answer = (path: string): Promise<unknown> => Promise.resolve(quiet(path));

  describe("the security panel", () => {
    it("links to the Vault door and reads nothing from the vault itself", async () => {
      mocks.api.mockImplementation(answer);
      render(<MemoryRouter initialEntries={["/settings/security"]}><Settings /></MemoryRouter>);
      expect((await screen.findByRole("link", { name: "Open the Vault" })).getAttribute("href")).toBe("/vault");
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
      expect(mocks.api.mock.calls.some(([p]) => String(p).startsWith("/vault"))).toBe(false);
    });
  });
});
