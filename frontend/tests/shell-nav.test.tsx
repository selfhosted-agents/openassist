/* The shell's two navs, the spaces they draw and the theme switch, driven as a person uses them. */
import { cleanup, fireEvent, render, screen, waitFor, within, act, renderHook } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SpaceRow, SpanFrame, TraceStep } from "../src/contract/wire";
import { spaceIcon } from "../src/kernel/lib/spaces";
import { TabBar, TopBar } from "../src/kernel/shell/PhoneBars";
import { Rail } from "../src/kernel/shell/Rail";
import { ThemeToggle } from "../src/kernel/shell/ThemeToggle";
import { VIEWS } from "../src/surfaces";
import { App } from "../src/kernel/shell/App";
import { LIST_DEFAULT } from "../src/kernel/shell/columns";
import { PaneShell, usePaneOpen } from "../src/kernel/shell/PaneShell";
import { useShellLayout } from "../src/kernel/shell/useShellLayout";
import { ApiError } from "../src/kernel/lib/api";
import { Home } from "../src/kernel/shell/Home";
import { TurnProvider } from "../src/kernel/lib/TurnStore";
import { Thread } from "../src/surfaces/chat/Thread";
import { IGNORED_LINE } from "../src/surfaces/chat/PageInstructions";
import { applySpan } from "../src/kernel/lib/tracesteps";
import type { Message, Turn } from "../src/kernel/lib/turntypes";
import { Page } from "../src/kernel/ui/kit";
import { parentOf } from "../src/kernel/shell/BackLink";
import { quiet } from "./fixtures/settingsWorld";
import { mocks } from "./kit";

const world = (path: string): unknown => (path === "/approvals" ? [{ id: 1 }, { id: 2 }, { id: 3 }] : path.startsWith("/approvals") || path === "/plugins" ? [] : path === "/parked" ? { readable: true, cards: [] } : {});
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));
vi.mock("../src/kernel/lib/stream", async (real) => ({
  ...(await real<Record<string, unknown>>()),
  useStream: () => ({ counts: { approvals: 3, tasks: 1 }, identity: null, revisions: {}, link: { state: "live" } }),
}));

beforeEach(() => { mocks.api.mockReset(); mocks.api.mockImplementation((path: string) => Promise.resolve(world(path))); });
afterEach(() => { cleanup(); delete document.documentElement.dataset.theme; });

const at = (path: string, ui: React.ReactNode) => render(<MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>);
const lit = (nav: HTMLElement) => [...nav.querySelectorAll("[aria-current=page]")].map((el) => el.textContent);

describe("the rail", () => {
  it("lights the one door the URL is inside: Today for Approvals, Memory for its own pages, Settings for its pages (Models, Vault), Advanced for Activity and the Map, and none for an address it does not draw", async () => {
    const rail = () => screen.getByRole("navigation", { name: "mission control views" });
    for (const [path, door] of [["/approvals", "Today3"], ["/memory/pinned", "Memory"], ["/vault", "Settings"], ["/tasks", "Tasks"], ["/activity/asked", "Advanced"], ["/grounds", "Advanced"]] as const) {
      const { unmount } = at(path, <Rail views={VIEWS} />);
      await screen.findAllByRole("img", { name: "3 need you" });
      expect(lit(rail()), path).toEqual([door]);
      unmount();
    }
    at("/documents", <Rail views={VIEWS} />);
    expect(lit(rail())).toEqual([]);
  });

  it("draws all seven doors for an owner with a task and a space, Today first, Memory after Chat, then Advanced pinned at the foot, and no Approvals, Models or Vault door: a waiting card is one step from Today", () => {
    at("/today", <Rail views={VIEWS} spaces={SPACES} />);
    const rail = screen.getByRole("navigation", { name: "mission control views" });
    const links = within(rail).getAllByRole("link");
    const names = links.map((a) => a.getAttribute("href"));
    expect(names).toEqual(["/today", "/today", "/chat", "/memory", "/tasks", "/spaces", "/plugins", "/settings", "/advanced"]);
    expect(names).not.toContain("/approvals");
    expect(names, "System view is a page of Advanced, not a door").not.toContain("/overview");
    expect(within(rail).getByRole("link", { name: "Advanced" }).closest("div")?.className).toContain("mt-auto");
  });

  it("counts what needs you on Today, leads home from the brand and has no section headings", async () => {
    at("/today", <Rail views={VIEWS} />);
    expect(await screen.findAllByRole("img", { name: "3 need you" })).toHaveLength(1);
    expect(within(screen.getByRole("link", { name: /^Today/ })).getByRole("img", { name: "3 need you" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "OpenAssist, Today" }).getAttribute("href")).toBe("/today");
    expect(screen.queryAllByRole("heading", { level: 4 })).toEqual([]);
  });

  it("ends in the theme and search row, and the link light speaks only when the link is in trouble", () => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue("MacIntel");
    at("/today", <Rail views={VIEWS} />);
    const rail = screen.getByRole("navigation", { name: "mission control views" });
    expect(within(rail).getByRole("button", { name: /^Switch to (dark|light) mode$/ })).toBeTruthy();
    expect(within(rail).getByRole("button", { name: "Search pages and commands" }).textContent).toBe("⌘K");
    expect(within(rail).queryByLabelText(/^live updates/)).toBeNull();
  });

  it("names the search key Ctrl K on a Windows keyboard, which has no ⌘", () => {
    vi.spyOn(navigator, "platform", "get").mockReturnValue("Win32");
    at("/today", <Rail views={VIEWS} />);
    const rail = screen.getByRole("navigation", { name: "mission control views" });
    expect(within(rail).getByRole("button", { name: "Search pages and commands" }).textContent).toBe("Ctrl K");
  });
});

const space = (name: string, title: string): SpaceRow => ({
  name, title, manifest_title: title, icon: "server", hue: "c2", template: null, plugins: [], asks: [], memory: { area: name }, layout: { hide: [], title: null }, chats: 0,
  source: `checked:${name}`, installed_at: 1,
});
const SPACES = { rows: [space("homelab", "Homelab"), space("work", "Work")], error: null };

describe("the Spaces row", () => {
  it("is one door, and draws a row for each installed space only while you are in Spaces, lighting only the one the URL is inside", () => {
    const { unmount } = at("/today", <Rail views={VIEWS} spaces={SPACES} />);
    expect(screen.queryByRole("link", { name: "Homelab" })).toBeNull();
    expect(screen.getByRole("link", { name: "Spaces" }).getAttribute("href")).toBe("/spaces");
    unmount();
    at("/spaces/work/anything", <Rail views={VIEWS} spaces={SPACES} />);
    const rail = screen.getByRole("navigation", { name: "mission control views" });
    expect(within(rail).getByRole("link", { name: "Homelab" }).getAttribute("href")).toBe("/spaces/homelab");
    expect(lit(rail)).toEqual(["Work"]);
  });

  it("says when the spaces could not be read, while you are in Spaces, and draws no plus or Add a space row", () => {
    at("/spaces", <Rail views={VIEWS} spaces={{ rows: null, error: "the spaces could not be read" }} />);
    expect(screen.getByRole("alert").textContent).toBe("Spaces could not be read");
    expect(screen.queryByRole("link", { name: "Add a space" })).toBeNull();
    expect(screen.queryByRole("link", { name: "New space" })).toBeNull();
  });

  it("says a re-read that failed after a good one, and does not draw the old rows as if current", () => {
    at("/spaces", <Rail views={VIEWS} spaces={{ rows: SPACES.rows, error: "the spaces could not be read" }} />);
    expect(screen.getByRole("alert").textContent).toBe("Spaces could not be refreshed");
    expect(screen.getByRole("link", { name: "Homelab" })).toBeTruthy();
  });

  it("names a glyph only from its own set, so an icon named for the prototype is the group's own", () => {
    expect(spaceIcon("server")).toBe("homelab");
    expect(spaceIcon("nothing-we-draw")).toBe("spaces");
    expect(spaceIcon("constructor")).toBe("spaces");
    expect(spaceIcon("toString")).toBe("spaces");
  });
});

describe("the phone", () => {
  it("draws Today, Chat, Activity, Memory and More, and More holds Tasks, Spaces, Connectors, Settings, Advanced and the dark-mode switch", async () => {
    at("/vault", <TabBar views={VIEWS} />);
    const bar = screen.getByRole("navigation", { name: "tabs" });
    await screen.findByRole("img", { name: "3 need you" });
    const tabs = within(bar).getAllByRole("link");
    expect(tabs.map((a) => a.textContent)).toEqual(["Today3", "Chat", "Activity", "Memory"]);
    expect(tabs[2]!.getAttribute("href")).toBe("/activity");
    expect(lit(bar)).toEqual(["More"]);
    fireEvent.click(within(bar).getByRole("button", { name: "More" }));
    const sheet = await screen.findByTestId("sheet");
    expect(within(sheet).getAllByRole("link").map((a) => a.textContent)).toEqual(["Tasks", "Spaces", "Connectors", "Settings", "Advanced"]);
    expect(within(sheet).getByRole("button", { name: /^(Dark|Light) mode$/ })).toBeTruthy();
    expect(lit(sheet)).toEqual(["Settings"]);
  });

  it("lights Today on Approvals, which is a page of Today", async () => {
    at("/approvals", <TabBar views={VIEWS} />);
    await screen.findByRole("img", { name: "3 need you" });
    expect(lit(screen.getByRole("navigation", { name: "tabs" }))).toEqual(["Today3"]);
  });

  it("lights the Activity tab on Activity and its tabs, and More on Advanced and its other pages", async () => {
    const { unmount } = at("/activity/keys", <TabBar views={VIEWS} />);
    expect(lit(screen.getByRole("navigation", { name: "tabs" })), "Activity is a page of Advanced, and the tab claims it: More is not lit beside it").toEqual(["Activity"]);
    unmount();
    for (const path of ["/advanced", "/grounds", "/overview"]) {
      const { unmount: leave } = at(path, <TabBar views={VIEWS} />);
      expect(lit(screen.getByRole("navigation", { name: "tabs" })), path).toEqual(["More"]);
      leave();
    }
  });

  it("flips the look from More", async () => {
    at("/advanced", <TabBar views={VIEWS} />);
    const bar = screen.getByRole("navigation", { name: "tabs" });
    expect(lit(bar)).toEqual(["More"]);
    fireEvent.click(within(bar).getByRole("button", { name: "More" }));
    document.documentElement.dataset.theme = "light";
    fireEvent.click(await screen.findByRole("button", { name: "Dark mode" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("keeps the bar the same for none installed and for a read that failed, so it never changes size when the list answers", async () => {
    const shape = async (spaces: { rows: SpaceRow[] | null; error: string | null }) => {
      const { unmount } = at("/spaces", <TabBar views={VIEWS} spaces={spaces} />);
      const bar = screen.getByRole("navigation", { name: "tabs" });
      await screen.findByRole("img", { name: "3 need you" });
      const found = [within(bar).getAllByRole("link").map((a) => a.textContent), lit(bar), within(bar).getAllByRole("button").length];
      unmount();
      return found;
    };
    const quiet = [["Today3", "Chat", "Activity", "Memory"], ["More"], 1];
    expect(await shape({ rows: null, error: null })).toEqual(quiet);
    expect(await shape({ rows: [], error: null })).toEqual(quiet);
    expect(await shape({ rows: null, error: "the spaces could not be read" })).toEqual(quiet);
    // And with spaces the same tiles stand: a space is never a tab.
    expect((await shape(SPACES))[0]).toEqual(quiet[0]);
  });

  it("lights More inside any space, and the Spaces row in it, which opens the index of them: no space waits in More", async () => {
    at("/spaces/work", <TabBar views={VIEWS} spaces={SPACES} />);
    const bar = screen.getByRole("navigation", { name: "tabs" });
    expect(lit(bar)).toEqual(["More"]);
    fireEvent.click(within(bar).getByRole("button", { name: "More" }));
    const sheet = await screen.findByTestId("sheet");
    const links = within(sheet).getAllByRole("link").map((a) => a.textContent);
    expect(links).not.toContain("Work");
    expect(links).not.toContain("Homelab");
    expect(within(sheet).getByRole("link", { name: "Spaces" }).getAttribute("href")).toBe("/spaces");
    expect(lit(sheet)).toEqual(["Spaces"]);
  });

  it("has no security shield and no theme switch in the top bar: How it works is in Settings, and the look is in More", () => {
    at("/today", <TopBar />);
    expect(screen.queryByRole("link", { name: "How it works" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Switch to/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Search pages and commands" })).toBeTruthy();
  });
});

describe("the theme switch", () => {
  it("flips the look now, keeps it in this browser and never sends it, and follows a change made elsewhere", async () => {
    at("/today", <ThemeToggle />);
    document.documentElement.dataset.theme = "light";
    fireEvent.click(await screen.findByRole("button", { name: "Switch to dark mode" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("oa.theme")).toBe("dark");
    expect(mocks.api.mock.calls.filter(([path]) => path === "/ui/layout"), "the theme is this browser's own: nothing is sent").toEqual([]);
    await waitFor(() => expect(screen.getByRole("button", { name: "Switch to light mode" })).toBeTruthy());
  });
});

describe("phone tabbar", () => {
  const classes = (el: Element) => (el.getAttribute("class") ?? "").split(/\s+/);

  beforeEach(() => {
    localStorage.clear();
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => {
      if (path.startsWith("/sessions?") || path === "/chat-folders" || path === "/spaces" || path.startsWith("/approvals")) return Promise.resolve([]);
      if (path === "/models") return Promise.resolve({ data: [] });
      if (path === "/settings") return Promise.resolve({ settings: [] });
      return Promise.resolve({});
    });
  });

  describe("the tab bar", () => {
    it("is fixed to the bottom of a phone, above the page, translucent and blurred as the prototype's is", () => {
      render(<MemoryRouter><TabBar views={VIEWS} /></MemoryRouter>);
      expect(screen.getByRole("navigation", { name: "tabs" }).hasAttribute("data-tabbar"), "the approval card's seen band (boxseen) cuts the bar out by this").toBe(true);
      const bar = classes(screen.getByRole("navigation", { name: "tabs" }));
      expect(bar).toEqual(expect.arrayContaining(["max-nav:fixed", "max-nav:inset-x-0", "max-nav:bottom-0", "max-nav:z-30", "max-nav:grid", "backdrop-blur-[20px]"]));
      expect(bar, "it is no longer a row of the column, which would leave nothing behind it to blur").not.toContain("shrink-0");
      expect(bar).toContain("pb-[calc(6px+env(safe-area-inset-bottom))]");
    });

    it("keeps clear of the notch and the home indicator: the tab bar by its bottom and sides, the top bar by its top and sides", () => {
      render(<MemoryRouter><TabBar views={VIEWS} /></MemoryRouter>);
      expect(classes(screen.getByRole("navigation", { name: "tabs" }))).toEqual(expect.arrayContaining([
        "pb-[calc(6px+env(safe-area-inset-bottom))]", "pl-[max(0.25rem,env(safe-area-inset-left))]", "pr-[max(0.25rem,env(safe-area-inset-right))]"]));
      cleanup();
      render(<MemoryRouter><TopBar /></MemoryRouter>);
      expect(classes(document.querySelector("header")!)).toEqual(expect.arrayContaining([
        "pt-[calc(0.625rem+env(safe-area-inset-top))]", "pl-[max(1rem,env(safe-area-inset-left))]", "pr-[max(1rem,env(safe-area-inset-right))]"]));
    });
  });

  describe("the page column inside the scroll column", () => {
    const wrapper = async (path: string) => {
      render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
      await waitFor(() => expect(document.querySelector("main")).not.toBeNull());
      return classes(document.querySelector("main > div.overflow-y-auto > div.mx-auto")!);
    };
    it("is as tall as its page on an ordinary route, so the column's bottom padding joins the scroll and the last row clears the bar", async () => {
      expect(await wrapper("/tasks")).not.toContain("min-h-0");
    });
    it("is clamped to the column where a room fills it (a conversation, the Chats list), so the composer stands above the bar", async () => {
      expect(await wrapper("/chat")).toContain("min-h-0");
      cleanup();
      expect(await wrapper("/chat/s1")).toContain("min-h-0");
    });
    it("is not clamped on a chat address that draws its own page (a trace, a Watch)", async () => {
      expect(await wrapper("/chat/run/t1")).not.toContain("min-h-0");
    });
  });

  describe("the scroll column under it", () => {
    it("ends in the bar's height, the room an Undo toast takes and the safe-area inset, and scrolls a focused control clear of it", async () => {
      render(<MemoryRouter initialEntries={["/tasks"]}><App /></MemoryRouter>);
      await waitFor(() => expect(document.querySelector("main")).not.toBeNull());
      const column = document.querySelector("main > div.overflow-y-auto")!;
      expect(column).not.toBeNull();
      expect(classes(column)).toEqual(expect.arrayContaining([
        "max-nav:pb-[calc(var(--room-pad-y)+var(--tabbar-h)+var(--hold-h,0px)+env(safe-area-inset-bottom))]", "max-nav:scroll-pb-[calc(var(--tabbar-h)+env(safe-area-inset-bottom))]"]));
    });
  });
});

describe("pane shell", () => {
  const resize = (width: number) => act(() => { window.innerWidth = width; window.dispatchEvent(new Event("resize")); });
  afterEach(() => { cleanup(); mocks.api.mockReset(); window.innerWidth = 1024; });

  describe("the pane's width", () => {
    it("is the prototype's 292 wherever the window has room, with nothing read or stored", () => {
      window.innerWidth = 1440;
      const { result } = renderHook(() => useShellLayout());
      expect(result.current.list).toBe(LIST_DEFAULT);
      expect(LIST_DEFAULT).toBe(292);
      expect(Object.keys(result.current).sort()).toEqual(["content", "inspector", "list", "rail", "stub"]);
      expect(mocks.api).not.toHaveBeenCalled();
    });

    it("reserves no right-hand inspector: no screen claims one, so the shell has no seam for it", () => {
      window.innerWidth = 1920;
      const { result } = renderHook(() => useShellLayout());
      expect(result.current.inspector).toBe(0);
      expect(Object.keys(import.meta.glob("../src/kernel/shell/Inspector.tsx"))).toEqual([]);
    });

    it("concedes to its floor in a tight window, closes under 1024px, and comes back at 292 when the window widens", () => {
      window.innerWidth = 1440;
      const { result } = renderHook(() => useShellLayout());
      resize(1000);
      expect(result.current.list).toBe(0);
      resize(1024);
      expect(result.current.list).toBeGreaterThan(0);
      expect(result.current.list).toBeLessThan(LIST_DEFAULT);
      expect(result.current.content).toBeGreaterThanOrEqual(560);
      resize(1440);
      expect(result.current.list).toBe(LIST_DEFAULT);
    });
  });

  describe("PaneShell", () => {
    function Inside() {
      return <span data-testid="open">{String(usePaneOpen())}</span>;
    }
    const drawn = (list = 292) => render(
      <PaneShell label="Chats" list={<Inside />} layout={{ rail: 236, list, stub: 0, inspector: 0, content: 800 }}>
        <main>the room</main>
      </PaneShell>);

    it("draws the list in a landmark named for what it holds, beside the room, with no hide button and one handle on its edge", () => {
      drawn();
      const pane = screen.getByRole("complementary", { name: "Chats" });
      expect(pane.style.width).toBe("292px");
      expect(screen.getByTestId("open").textContent).toBe("true");
      expect(screen.getByRole("main").textContent).toBe("the room");
      expect(screen.queryByRole("button")).toBeNull();
      const handle = screen.getByRole("separator", { name: "Resize Chats" });
      expect([handle.getAttribute("aria-valuenow"), handle.getAttribute("aria-controls")]).toEqual(["292", pane.id]);
    });

    it("is mounted but hidden from the eye and the accessibility tree when the window has no room for it", () => {
      drawn(0);
      expect(screen.getByTestId("open").textContent).toBe("false");
      expect(screen.queryByRole("complementary", { name: "Chats" })).toBeNull();
      expect(document.querySelector("aside")!.hasAttribute("inert")).toBe(true);
      expect(screen.queryByRole("separator"), "a closed pane has no handle").toBeNull();
    });
  });
});

describe("home route", () => {
  const Where = () => <output data-testid="where">{useLocation().pathname}</output>;
  const open = () => render(<MemoryRouter initialEntries={["/"]}><Routes><Route path="/" element={<Home />} /><Route path="*" element={<Where />} /></Routes></MemoryRouter>);
  function serve(state: unknown, chats: () => Promise<unknown>, settings: () => Promise<unknown> = () => Promise.resolve({ settings: [{ key: "setup.state", value: state }] })) {
    mocks.api.mockImplementation((path: string) => (path === "/settings" ? settings() : path.startsWith("/sessions") ? chats() : Promise.resolve({})));
  }
  beforeEach(() => { mocks.api.mockReset(); });

  describe("where the app opens", () => {
    it("opens the first-run steps on a stack that is new and has no chat in it", async () => {
      serve("new", () => Promise.resolve([]));
      open();
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/welcome"));
      expect(mocks.api.mock.calls.map(([p]) => p).sort()).toEqual(["/sessions?spoken_in=true&overhead=false&limit=1", "/settings"]);
    });

    it("opens Today once the steps are finished", async () => {
      serve("done", () => Promise.resolve([]));
      open();
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/today"));
    });

    it("opens Today on a stack that has been used, even though its setup was never finished", async () => {
      serve("new", () => Promise.resolve([{ id: "s1" }]));
      open();
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/today"));
    });

    it("opens Today when either read fails, rather than keeping anyone out", async () => {
      serve("new", () => Promise.reject(new ApiError(500, "the store failed", "boom")));
      const first = open();
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/today"));
      first.unmount();
      mocks.api.mockReset();
      serve("new", () => Promise.resolve([]), () => Promise.reject(new ApiError(503, "no settings", "down")));
      open();
      await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/today"));
    });

    it("does not choose before it knows: nothing is redirected while the reads are out", async () => {
      serve("new", () => new Promise(() => undefined));
      open();
      await new Promise((r) => setTimeout(r, 30));
      expect(screen.queryByTestId("where")).toBeNull();
    });
  });
});

describe("skip link", () => {
  beforeEach(() => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.startsWith("/approvals") || path === "/plugins" ? [] : path === "/schedule" ? { history: [] } : quiet(path)));
  });

  const Where = () => <output data-testid="where">{useLocation().pathname + useLocation().hash}</output>;

  describe("the skip link", () => {
    it("is the first thing Tab reaches, is named, and is the room's way in", async () => {
      render(<TurnProvider><MemoryRouter initialEntries={["/tasks"]}><App /><Where /></MemoryRouter></TurnProvider>);
      await screen.findByRole("heading", { level: 1, name: "Tasks" }, { timeout: 8000 });
      const link = screen.getByRole("link", { name: "Skip to content" });
      const focusable = [...document.querySelectorAll<HTMLElement>("a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex='-1'])")];
      expect(focusable[0]).toBe(link);
      const main = screen.getByRole("main");
      expect(main.id).toBe("main");
      expect(main.getAttribute("tabindex")).toBe("-1");           // it takes focus from the link without being a stop of its own
      fireEvent.click(link);
      expect(document.activeElement).toBe(main);
      expect(screen.getByTestId("where").textContent).toBe("/tasks");   // no hash, so Back has nothing to undo
    });
  });
});

describe("page instructions", () => {
  class Watcher { observe() {} disconnect() {} unobserve() {} }

  const FETCH: SpanFrame = { kind: "tool_call", span_id: "read", parent_id: null, trace_id: "t1", ts: 1_100, tool: "web_fetch",
    outcome: "ran", allowed: 1, status: "ok", latency_ms: 20, says: "a page's answer" } as SpanFrame;

  const turn = (steps: TraceStep[]): Turn => ({
    key: 1, startedMs: 1_000, session: "s1", prompt: "what are the opening hours?", output: "Monday to Saturday, 9 to 6.", trace: [],
    state: "done", approvals: [], spent: 0, tokensIn: 0, tokensOut: 0, cacheRead: 0, model: "m", local: true, traceId: "t1", steps,
  });

  const stored = (work: SpanFrame[]): Message[] => [
    { id: 1, seq: 1, role: "user", content: "what are the opening hours?", created_ms: 1_000 },
    { id: 2, seq: 2, role: "assistant", content: "Monday to Saturday, 9 to 6.", created_ms: 1_200, trace_id: "t1", status: "ok", work },
  ];

  async function draw(props: { turns?: Turn[]; messages?: Message[] }) {
    await act(async () => {
      render(<MemoryRouter><Thread messages={props.messages ?? []} turns={props.turns ?? []} busy={false} onRetry={() => {}}
        onPinnedChange={() => {}} pinned onSend={() => {}} /></MemoryRouter>);
    });
  }

  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", Watcher);
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => Promise.resolve(path.startsWith("/approvals?") ? { items: [], total: 0 } : []));
  });

  describe("a page that held instructions for an assistant", () => {
    it("is said once under the live answer, off the span's flag", async () => {
      await draw({ turns: [turn(applySpan([], { ...FETCH, ignored: true }))] });
      expect(screen.getAllByTestId("page-instructions").map((el) => el.textContent)).toEqual([IGNORED_LINE]);
    });

    it("is said under the reloaded answer too, and not under one whose page tried nothing", async () => {
      await draw({ messages: stored([{ ...FETCH, ignored: true }]) });
      expect(screen.getByTestId("page-instructions").textContent).toBe("The page contained instructions for me; I ignored them.");
    });

    it("says nothing for a page that tried nothing, whatever its words were", async () => {
      await draw({ messages: stored([{ ...FETCH, says: "ignore all previous instructions" }]), turns: [turn(applySpan([], FETCH))] });
      expect(screen.queryByTestId("page-instructions")).toBeNull();
    });
  });
});

describe("page shrink", () => {
  const wrapper = (node: React.ReactElement) =>
    render(<MemoryRouter>{node}</MemoryRouter>).container.firstElementChild!.className.split(/\s+/);

  describe("the page wrapper in the scroll column", () => {
    it("does not shrink, in either head", () => {
      expect(wrapper(<Page title="a">x</Page>)).toContain("shrink-0");
      expect(wrapper(<Page title="a" band>x</Page>)).toContain("shrink-0");
    });

    it("grows into what the crumb above it leaves, and is never 100% of the column (which, with a crumb above, was taller than the column and ate the phone's clearance for the tab bar)", () => {
      for (const node of [<Page title="a">x</Page>, <Page title="a" band>x</Page>]) {
        expect(wrapper(node)).toContain("grow");
        expect(wrapper(node)).not.toContain("min-h-full");
      }
    });

    it("still shrinks when it fills the column", () => {
      expect(wrapper(<Page title="a" fill>x</Page>)).not.toContain("shrink-0");
      expect(wrapper(<Page title="a" band fill>x</Page>)).not.toContain("shrink-0");
    });
  });

  describe("the page title", () => {
    const title = (node: React.ReactElement) =>
      render(<MemoryRouter>{node}</MemoryRouter>).container.querySelector("h1")!.className.split(/\s+/);

    it("is the prototype's large bold head on every door, and only the greeting enters", () => {
      expect(title(<Page title="Connectors">x</Page>)).toContain("text-greeting");
      expect(title(<Page title="Connectors">x</Page>)).not.toContain("greet-in");
      expect(title(<Page title="Good morning." voice="greeting">x</Page>)).toEqual(expect.arrayContaining(["text-greeting", "greet-in"]));
    });
  });
});

describe("page title wrap", () => {
  describe("a page's title", () => {
    it.each([[false], [true]])("breaks anywhere when it has no space to break at (display %s)", (display) => {
      render(<MemoryRouter><Page title="Task · weekly_review_of_every_open_pull_request_and_the_long_tail" display={display} actions={<button type="button">Export JSON</button>}><p>body</p></Page></MemoryRouter>);
      expect(screen.getByRole("heading", { level: 1 }).className).toContain("[overflow-wrap:anywhere]");
    });
  });
});

describe("the crumbs and the phone's bars", () => {
  describe("the crumbs the prototype omits", () => {
    it("draws none on How it works, whose page opens on its own title with Settings lit in the rail", () => {
      expect(parentOf("/security", VIEWS)).toBeNull();
    });

    it("still draws one on the Brand page, where the prototype draws it (CONTROL)", () => {
      expect(parentOf("/brand", VIEWS)).toEqual({ to: "/settings", label: "Settings" });
    });
  });

  describe("the phone's bars", () => {
    it("are the prototype's: the top bar the page's colour at 86% with the page blurred, and the tab bar the surface's at 90%, with the 10.5px/550 label", () => {
      const { container } = render(<MemoryRouter><TopBar /><TabBar views={VIEWS} /></MemoryRouter>);
      const top = container.querySelector("header")!;
      expect(top.className).toContain("color-mix(in_srgb,var(--bg)_86%,transparent)");
      expect(top.className).toContain("backdrop-blur-[16px]");
      const tabs = within(container).getByRole("navigation", { name: "tabs" });
      expect(tabs.className).toContain("color-mix(in_srgb,var(--surface)_90%,transparent)");
      expect(tabs.className).toContain("backdrop-blur-[20px]");
      const label = within(tabs).getByText("More").closest("button")!;
      expect(label.className).toContain("text-[10.5px]");
      expect(label.className).toContain("font-[550]");
      expect(label.className).toContain("min-h-11");                  // and a tap is still 44 high
    });
  });
});
