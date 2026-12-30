/* The Plugins page (`/plugins`): one row per installed plugin, Add (the Marketplace: `plugin-marketplace.test.tsx`), and the
 * install job's address. Every fetch has its loading and failed state, and each write goes through
 * the one route it has (`POST /plugins/install`). */
import { fireEvent, render, screen, waitFor, within, cleanup } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import Plugins from "../src/surfaces/plugins/Plugins";
import { Providers } from "../src/surfaces/models/Providers";
import { proxyRefused, type Provider, type Providers as Catalog } from "../src/surfaces/models/parts";
import type { Resource } from "../src/kernel/lib/useResource";
import { SkillSwitches } from "../src/kernel/ui/SkillSwitches";
import { NewSkills } from "../src/surfaces/today/NewSkills";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const server = (over: Record<string, unknown> = {}) => ({
  name: "files", hosts: [], tools_total: 13, tools_allow: 9, tools_ask: 4, tools_off: 0, ...over });

const FILESYSTEM = {
  name: "filesystem", title: "Filesystem", kind: "mcp_server", version: "1.0.2", checked: true, publisher: "checked",
  tier: "low", tier_reason: "checked list", state: "installed", servers: [server()], skills: [],
  calls_today: 14, last_call_ms: 1, waiting: 1,
};
const GOOGLE = {
  name: "google-workspace", title: "Google Workspace", kind: "mcp_server", version: "sha256:0123456789ab",
  checked: true, publisher: "checked", tier: "medium", tier_reason: "checked list", state: "needs_reconnect",
  servers: [server({ name: "google", hosts: ["gmail.googleapis.com"], tools_total: 3, tools_allow: 1, tools_ask: 1, tools_off: 1 }),
            server({ name: "calendar", tools_total: 2, tools_allow: 0, tools_ask: 2, tools_off: 0 })],
  skills: [], calls_today: 0, last_call_ms: null, waiting: 0,
};
const off = (code: string, name = "broken") => ({ ...FILESYSTEM, name, title: name, state: "off", code, calls_today: 0, waiting: 0 });
const INSTALLING = {
  name: "github", title: "Github", kind: "mcp_server", source: "checked:github", state: "installing", job: "j9",
  step: "pulling", version: "2.0.3", tier: "medium", checked: true, publisher: "checked",
};
const WAITING = { ...INSTALLING, name: "notes", title: "Notes", state: "needs_accept", step: "pulling", job: "j8", card_id: 4 };
const CHECKED = [
  { name: "filesystem", title: "Filesystem", tier: "low", version: "1.0.2", installed: false },
  { name: "google-workspace", title: "Google Workspace", tier: "medium", version: "sha256:0123456789ab", installed: true },
];

type World = {
  plugins: () => Promise<unknown>;
  checked: () => Promise<unknown>;
  install: () => Promise<unknown>;
  job: () => Promise<unknown>;
  rooms: () => Promise<unknown>;
  spaces: () => Promise<unknown>;
};

function serve(over: Partial<World> = {}) {
  const w: World = {
    plugins: () => Promise.resolve([FILESYSTEM, GOOGLE]),
    checked: () => Promise.resolve(CHECKED),
    install: () => Promise.resolve({ job: "j1" }),
    job: () => Promise.resolve({ state: "installing", step: "pulling" }),
    rooms: () => Promise.resolve([]),
    spaces: () => Promise.resolve([]),
    ...over,
  };
  mocks.api.mockImplementation((path: string, init?: { method?: string }) => {
    if (path === "/plugins/install" && init?.method === "POST") return w.install();
    if (path.startsWith("/plugins/install/")) return w.job();
    if (path === "/plugins/checked") return w.checked();
    if (path === "/rooms") return w.rooms();
    if (path === "/spaces") return w.spaces();
    if (path === "/plugins") return w.plugins();
    return Promise.resolve({});
  });
}

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}

function open(path = "/plugins") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/plugins/*" element={<Plugins />} /></Routes><Where />
    </MemoryRouter>);
}

const posts = () => mocks.api.mock.calls.filter(([, init]) => init?.method === "POST");

beforeEach(() => {
  mocks.api.mockReset();
});

describe("loading and failing", () => {
  it("draws three skeleton rows while the list is read", async () => {
    serve({ plugins: () => new Promise(() => {}) });
    open();
    await waitFor(() => expect(document.querySelectorAll(".skeleton").length).toBe(3));
    expect(screen.queryByText(/No connectors yet/)).toBeNull();
    // A read of 2–5 s was a blank page, since a pale block is not a word.
    expect(screen.getByText("Reading your connectors…")).toBeTruthy();
  });

  it("says why the list could not be read, and Retry reads it again", async () => {
    let answer: () => Promise<unknown> = () => Promise.reject(new ApiError(503, "the connector store is not readable"));
    serve({ plugins: () => answer() });
    open();
    expect(await screen.findByText("Could not read your connectors: the connector store is not readable")).toBeTruthy();
    // A failed read is not an empty list.
    expect(screen.queryByText(/No connectors yet/)).toBeNull();
    answer = () => Promise.resolve([FILESYSTEM]);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("link", { name: "Filesystem" })).toBeTruthy();
    expect(screen.queryByText(/Could not read your connectors/)).toBeNull();
  });
});

describe("an address that is a word of the console's API", () => {
  it.each(["checked", "install", "resolve"])("/plugins/%s lands on the list and is never read as a connector's name", async (word) => {
    serve();
    open(`/plugins/${word}`);
    expect(await screen.findByRole("link", { name: "Filesystem" })).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/plugins");
    expect(mocks.api).not.toHaveBeenCalledWith(`/plugins/${word}`);
  });
});

describe("the empty page", () => {
  it("says what fills it, and its one way in is the Marketplace", async () => {
    serve({ plugins: () => Promise.resolve([]) });
    open();
    expect(await screen.findByText("No connectors yet.")).toBeTruthy();
    expect(screen.getByText("Look through the Marketplace, or add one by name, URL or repo.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Add connector" })).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "Open the Marketplace" }));
    expect(await screen.findByRole("list", { name: "Marketplace steps" })).toBeTruthy();
    expect(screen.getByTestId("where").textContent).toBe("/plugins/marketplace");
  });
});

describe("the list", () => {
  it("makes a row's waiting count the way to the cards waiting on it", async () => {
    serve();
    open();
    const files = (await screen.findByRole("link", { name: "Filesystem" })).closest("li")!;
    expect(within(files).getByRole("link", { name: "1 waiting" }).getAttribute("href")).toBe("/approvals?plugin=filesystem");
    expect(within(files).getByRole("link", { name: "1 waiting" }).className).toMatch(/max-nav:min-h-11.*max-nav:-my-3/);
  });

  it("heads the page with the large title and v2's sentence, and wears no band", async () => {
    serve();
    open();
    const title = await screen.findByRole("heading", { level: 1, name: "Connectors" });
    expect(title.className).toContain("text-greeting");
    expect(screen.getByText("Tools from community MCP servers, packages and skills. Each runs in its own sandbox.")).toBeTruthy();
    expect(screen.queryByText(/each runs sealed in its own sandbox/)).toBeNull();
  });

  it("says a connector that waits on its token as Needs token, the word Today says, in the one amber, and a fine one by its sandbox", async () => {
    serve({ plugins: () => Promise.resolve([FILESYSTEM, { ...GOOGLE, state: "needs_secret" }]),
      rooms: () => Promise.resolve([{ plugin: "filesystem", room: "r1", up_s: 960, busy: false, runtime: "runc" }]) });
    open();
    const waiting = await screen.findByText("Needs token");
    expect(waiting.className).toContain("text-signal");
    expect(await screen.findByText("Running")).toBeTruthy();
    expect(screen.queryByText(/needs secret/i)).toBeNull();
  });

  it("says Running while a connector's sandbox is up, Idle while it is not, and only Installed when the sandboxes could not be read", async () => {
    serve({ plugins: () => Promise.resolve([FILESYSTEM, { ...GOOGLE, state: "installed" }]),
      rooms: () => Promise.resolve([{ plugin: "filesystem", room: "r1", up_s: 5, busy: true, runtime: "runc" }]) });
    const first = open();
    const running = (await screen.findByRole("link", { name: "Filesystem" })).closest("li")!;
    await waitFor(() => expect(within(running).getByText("Running")).toBeTruthy());
    expect(within(screen.getByRole("link", { name: "Google Workspace" }).closest("li")!).getByText("Idle")).toBeTruthy();
    first.unmount();
    serve({ plugins: () => Promise.resolve([FILESYSTEM]), rooms: () => Promise.reject(new ApiError(503, "the sandboxes broker could not be reached")) });
    open();
    const row = (await screen.findByRole("link", { name: "Filesystem" })).closest("li")!;
    await waitFor(() => expect(within(row).getByText("Installed")).toBeTruthy());
    expect(within(row).queryByText("Idle")).toBeNull();
  });

  it("draws a row for each connector as the prototype does: its blurb, the spaces that use it, its tier and its state", async () => {
    serve({ plugins: () => Promise.resolve([{ ...FILESYSTEM, blurb: "Folders you pick on this Mac." }, GOOGLE]),
      spaces: () => Promise.resolve([{ name: "mac", title: "My Mac", icon: "folder", plugins: ["filesystem"], asks: [], memory: { area: "mac" }, source: "checked", installed_at: 1 }]) });
    open();
    const link = await screen.findByRole("link", { name: "Filesystem" });
    expect(link.getAttribute("href")).toBe("/plugins/filesystem");
    const files = link.closest("li")!;
    expect(within(files).getByText("Folders you pick on this Mac.")).toBeTruthy();
    expect(within(files).getAllByText("Low risk")).toHaveLength(2);                                  // the column from a tablet up, and the phone's own, beside the name
    expect(within(within(files).getByTestId("tier-phone")).getByText("Low risk")).toBeTruthy();
    expect(within(files).getByTestId("tier-phone").className).toContain("sm:hidden");           // shown only where the column is not
    await waitFor(() => expect(within(files).getByRole("link", { name: "My Mac" }).getAttribute("href")).toBe("/spaces/mac"));
    expect(within(files).getByRole("link", { name: "My Mac" }).classList.contains("spc")).toBe(true);
    expect(within(files).getByText("1 waiting")).toBeTruthy();
    // What a plugin's tools stand at, its version and its calls are on its page and not on the row.
    for (const gone of [/allow ·/, /calls today/, /^v1\.0\.2$/]) expect(within(files).queryByText(gone)).toBeNull();
    expect(screen.getByText("A connector can serve several spaces. Its switches are the same everywhere.")).toBeTruthy();
  });

  it("tells an installed connector's example asks, at most two, and none while it needs a folder or cannot answer", async () => {
    const asks = ["List the files in my Projects folder.", "Create todo.txt with three things for Monday.", "A third ask the card never shows."];
    serve({ plugins: () => Promise.resolve([
      { ...FILESYSTEM, examples: asks },
      { ...GOOGLE, examples: ["What is on my calendar tomorrow?"] },
      { ...FILESYSTEM, name: "folderless", title: "Folderless", needs_folder: true, examples: ["Never shown yet."] },
      { ...off("files_not_whole"), examples: ["Never shown off."] },
    ]) });
    open();
    await screen.findByRole("link", { name: "Filesystem" });
    const told = screen.getAllByTestId("plugin-asks");
    expect(told).toHaveLength(1);
    expect(told[0]!.textContent).toBe(`Try asking: ${asks[0]} · ${asks[1]}`);   // the quotes are the <q> element's, drawn by the browser
    expect(screen.queryByText(/A third ask/)).toBeNull();
    expect(screen.queryByText(/Never shown/)).toBeNull();
    expect(screen.queryByText(/calendar tomorrow/)).toBeNull();
  });

  it("draws Installed and Marketplace as the door's two tabs, Installed with its count", async () => {
    serve();
    open();
    await screen.findByRole("link", { name: "Filesystem" });
    const tabs = within(screen.getByRole("navigation", { name: "Connectors views" }));
    expect(tabs.getByRole("link", { name: /^Installed/ }).textContent).toContain("2");
    expect(tabs.getByRole("link", { name: "Marketplace" }).getAttribute("href")).toBe("/plugins/marketplace");
    expect(tabs.getByRole("link", { name: /^Installed/ }).getAttribute("aria-current")).toBe("page");
    expect(screen.queryByRole("link", { name: "Vault" })).toBeNull();
  });

  it("says a connector that needs its sign-in again as Needs reconnect", async () => {
    serve();
    open();
    const google = (await screen.findByRole("link", { name: "Google Workspace" })).closest("li")!;
    expect(within(google).getByText("Needs reconnect")).toBeTruthy();
    expect(within(google).queryByText(/waiting/)).toBeNull();
  });

  it("says why a connector is off, in the sentence for its code", async () => {
    serve({ plugins: () => Promise.resolve([
      off("files_not_whole", "a"), off("spec_refused", "b"), off("settings_refused", "c"),
      off("host_not_admitted", "d"), off("reload_pending", "e")]) });
    open();
    for (const said of [
      "off · a file of it is missing or not whole",
      "off · its spec or tool list is one the safety check refuses",
      "off · its settings are not what the console writes",
      "off · reaches a host this machine does not admit",
      "off · waiting for a reload",
    ]) expect(await screen.findByText(said)).toBeTruthy();
  });

  it("draws the sentence of a connector that is off or drifted under its name on a phone, and a one-word state beside it", async () => {
    serve({ plugins: () => Promise.resolve([off("spec_refused", "b"), { ...off("spec_refused", "drifted"), state: "drift" }, FILESYSTEM]) });
    open();
    const UNDER = ["max-sm:col-span-3", "max-sm:col-start-2", "max-sm:row-start-2"];
    for (const said of ["off · its spec or tool list is one the safety check refuses", "its tools changed since the pin · see the card"]) {
      const cell = (await screen.findByText(said)).closest("[data-testid=plugin-state]")!;
      for (const placed of UNDER) expect(cell.className).toContain(placed);
    }
    const files = (await screen.findByRole("link", { name: "Filesystem" })).closest("li")!;
    for (const placed of UNDER) expect(within(files).getByTestId("plugin-state").className).not.toContain(placed);
  });

  it("names the hosts a connector is off for when the console could, and says nothing more than it knows", async () => {
    const named = { ...off("host_not_admitted", "d"), unadmitted: ["api.gadgets.example", "cdn.gadgets.example"] };
    serve({ plugins: () => Promise.resolve([named]) });
    open();
    expect(await screen.findByText("off · this machine does not admit api.gadgets.example, cdn.gadgets.example, so it stays off")).toBeTruthy();
  });

  it("shows an install still on its way as a row that leads to its page", async () => {
    serve({ plugins: () => Promise.resolve([INSTALLING, WAITING]) });
    open();
    const running = (await screen.findByText("Github")).closest("li")!;
    expect(within(running).getByText("Installing")).toBeTruthy();
    expect(within(running).getByRole("link", { name: "Pulling the image" }).getAttribute("href"))
      .toBe("/plugins/install/j9");
    const waiting = screen.getByText("Notes").closest("li")!;
    /* a filed card is the owner's turn, whatever step the install ran last. */
    expect(within(waiting).getByRole("link", { name: "Waiting for your OK" }).getAttribute("href"))
      .toBe("/plugins/install/j8");
    // An install has no tools, calls or servers yet, and none is drawn as if it had.
    expect(within(running).queryByText(/allow/)).toBeNull();
    expect(within(running).queryByText(/calls today/)).toBeNull();
  });

  it("says when the safety check could not be asked, since the state then is the files' word", async () => {
    serve({ plugins: () => Promise.resolve([{ ...FILESYSTEM, sentinel: "unreachable" }]) });
    open();
    expect(await screen.findByText(/the safety check did not answer/i)).toBeTruthy();
  });
});

describe("the install's address", () => {
  it("follows the job: the step it is on, in words", async () => {
    serve({ job: () => Promise.resolve({ state: "installing", step: "checking" }) });
    open("/plugins/install/j1");
    expect(await screen.findByText("Checking its tools")).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/plugins/install/j1");
  });

  it("says the step's own sentence when the install failed", async () => {
    serve({ job: () => Promise.resolve({ state: "failed", step: "pulling", error: "the image's digest does not match" }) });
    open("/plugins/install/j1");
    expect(await screen.findByText("the image's digest does not match")).toBeTruthy();
  });

  it("says an install this console does not remember is gone, not that something broke", async () => {
    serve({ job: () => Promise.reject(new ApiError(404, "no install by that id")) });
    open("/plugins/install/j1");
    expect(await screen.findByText("No install by that id.")).toBeTruthy();
    expect(screen.queryByText(/Could not read/)).toBeNull();
  });

  it("draws a skeleton while the job is read, and says why it could not be", async () => {
    serve({ job: () => new Promise(() => {}) });
    open("/plugins/install/j1");
    await waitFor(() => expect(document.querySelectorAll(".skeleton").length).toBeGreaterThan(0));
  });

  it("says why the job could not be read, and Retry reads it again", async () => {
    let answer: () => Promise<unknown> = () => Promise.reject(new ApiError(503, "the console is busy"));
    serve({ job: () => answer() });
    open("/plugins/install/j1");
    expect(await screen.findByText("Could not read this install: the console is busy")).toBeTruthy();
    answer = () => Promise.resolve({ state: "installing", step: "resolving" });
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Resolving")).toBeTruthy();
  });
});

describe("proxy allow", () => {
  const REFUSED = "The vault's proxy refused llm.example.com:443: it is not on its list of model hosts. To let calls through, open Settings → Models and press Allow.";
  const ROW: Provider = { slug: "custom", group: "custom", state: "ready", has_key: true, base_url: "https://llm.example.com/v1",
    endpoint_source: "approved", granted: { free: false } };

  function catalog(row: Provider): Resource<Catalog> {
    return { data: { providers: [row] }, error: null, loading: false, first: false, notFound: false, reload: vi.fn() };
  }

  function answer(listing: () => Promise<unknown>) {
    mocks.api.mockImplementation((path: unknown, opts?: { method?: string }) => {
      if (typeof path !== "string") return Promise.resolve({});
      if (path === "/approvals") return Promise.resolve([]);
      if (path.endsWith("/models")) return listing();
      if (path.endsWith("/enrol") && opts?.method === "POST") return Promise.resolve({ note: "The vault's proxy carries llm.example.com for custom." });
      return Promise.resolve({});
    });
  }

  const show = (row: Provider) => render(<MemoryRouter><Providers providers={catalog(row)} onChain={vi.fn()} onChanged={vi.fn()} onListed={vi.fn()} /></MemoryRouter>);

  beforeEach(() => mocks.api.mockReset());

  describe("the vault's proxy refused an approved endpoint", () => {
    it("reads the host and port off the server's sentence, and nothing off any other", () => {
      expect(proxyRefused(REFUSED)).toEqual({ host: "llm.example.com", port: 443 });
      expect(proxyRefused("The vault's proxy refused [fd00::1]:8443: it is not on its list of model hosts.")).toEqual({ host: "fd00::1", port: 8443 });
      expect(proxyRefused("custom could not be reached. If it runs on this machine, check that it is running.")).toBeNull();
      expect(proxyRefused(null)).toBeNull();
    });

    it("says why and offers Allow, which saves the approved address again", async () => {
      answer(() => Promise.reject(new ApiError(503, REFUSED)));
      show(ROW);
      const allow = await screen.findByRole("button", { name: "Allow llm.example.com for custom" });
      expect(screen.getByText(/The vault's proxy refused llm\.example\.com:443/)).toBeTruthy();
      fireEvent.click(allow);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/providers/custom/enrol",
        { method: "POST", body: { base_url: "https://llm.example.com/v1", free: false } }));
    });

    it("offers no Allow for a failure that is not the proxy's, or for an address the owner did not approve", async () => {
      answer(() => Promise.reject(new ApiError(503, "custom could not be reached. If it runs on this machine, check that it is running.")));
      show(ROW);
      await screen.findByText(/could not be reached/);
      expect(screen.queryByRole("button", { name: /^Allow / })).toBeNull();
      cleanup();
      answer(() => Promise.reject(new ApiError(503, REFUSED)));
      show({ ...ROW, endpoint_source: "shipped" });
      await screen.findByText(/The vault's proxy refused/);
      expect(screen.queryByRole("button", { name: /^Allow / })).toBeNull();
    });
  });
});

describe("skill switches", () => {
  const SHA = "a".repeat(64);
  const row = (over: Record<string, unknown> = {}) => ({ sha: SHA, name: "triage", source: "plugin:gadgets", enabled: true, waiting: [], ...over });

  function serve(skills: unknown[], put: () => Promise<unknown> = () => Promise.resolve({})) {
    let current = skills;
    mocks.api.mockImplementation((path: string, opts?: { method?: string; body?: { enabled: boolean } }) => {
      if (opts?.method === "PUT") {
        current = current.map((s) => ({ ...(s as object), enabled: opts.body?.enabled }));
        return put();
      }
      return Promise.resolve({ skills: current });
    });
  }

  beforeEach(() => mocks.api.mockReset());

  describe("SkillSwitches", () => {
    it("reads the skills of its source and switches one off with a PUT, then reads them again", async () => {
      serve([row()]);
      render(<SkillSwitches source="plugin:gadgets" />);
      const sw = await screen.findByRole("switch", { name: "Offer the skill triage to the assistant" });
      expect(mocks.api).toHaveBeenCalledWith("/skills?source=plugin%3Agadgets");
      expect(sw.getAttribute("aria-checked")).toBe("true");
      fireEvent.click(sw);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith(`/skills/${SHA}/enabled`, { method: "PUT", body: { enabled: false } }));
      await waitFor(() => expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("false"));
      expect(mocks.api.mock.calls.filter(([path]) => String(path).startsWith("/skills?")).length).toBe(2);
    });

    it("says what a skill that is on still waits for, and says nothing for one that is off", async () => {
      serve([row({ waiting: ["Waiting for the daily safety check, which reads every new skill before the assistant may use it. It next runs Tuesday at 07:30 America/Los_Angeles."] }), row({ sha: "b".repeat(64), name: "lookup", enabled: false, waiting: ["x"] })]);
      render(<SkillSwitches source="plugin:gadgets" />);
      expect(await screen.findByText(/^Not in use yet\. Waiting for the daily safety check.*It next runs Tuesday at 07:30/)).toBeTruthy();
      expect(screen.queryByText(/Not in use yet\. x/)).toBeNull();
    });

    it("keeps the switch and says why when the write fails", async () => {
      serve([row()], () => Promise.reject(new Error("the console is down")));
      render(<SkillSwitches source="authored" title="Your skills" />);
      fireEvent.click(await screen.findByRole("switch"));
      expect(await screen.findByRole("alert")).toHaveProperty("textContent", "the console is down");
      expect(screen.getByRole("heading", { name: "Your skills" })).toBeTruthy();
    });

    it("keeps a switch the server holds back off, and says why", async () => {
      serve([row({ enabled: false, held: "It carries scripts, which are listed and never loaded, so it stays off." })]);
      render(<SkillSwitches source="plugin:gadgets" />);
      const sw = await screen.findByRole("switch");
      expect(sw.hasAttribute("disabled")).toBe(true);
      expect(screen.getByText(/carries scripts/)).toBeTruthy();
    });

    it("draws nothing when there is no skill of its source", async () => {
      serve([]);
      const { container } = render(<SkillSwitches source="authored" title="Your skills" />);
      await waitFor(() => expect(mocks.api).toHaveBeenCalled());
      expect(container.innerHTML).toBe("");
    });
  });
});

describe("new skills", () => {
  const draft = { id: 7, kind: "skill", title: "Tidy inbox", why: "You did this 3 times recently, the same way each time.", said: "When a request looks like this, it would use memory search.",
    tools: ["memory_search"], uses: "memory search", body: "---\nname: tidy\n---\n\n# tidy\n\n## Procedure\n\n1. Search the inbox.\n", written_by: "model",
    state: "new", created_ms: 1, decided_ms: null, note: "", sha256: "a".repeat(64) };

  const mount = () => render(<MemoryRouter><NewSkills /></MemoryRouter>);

  describe("Drafts to review", () => {
    it("draws nothing when no draft waits", async () => {
      mocks.api.mockResolvedValue({ proposals: [] });
      const { container } = mount();
      await waitFor(() => expect(mocks.api).toHaveBeenCalled());
      expect(container.querySelector("section")).toBeNull();
    });

    it("shows the draft with why and what it would do, and Add it posts the accept and removes the card", async () => {
      let waiting = [draft];
      mocks.api.mockImplementation((path: string) => {
        if (path === "/proposals/7/accept") { waiting = []; return Promise.resolve({ proposal: { ...draft, state: "accepted" }, installed: { name: "tidy", enabled: false }, says: "Added the skill tidy." }); }
        return Promise.resolve({ proposals: waiting });
      });
      mount();
      expect(await screen.findByRole("region", { name: "Drafts to review" })).toBeTruthy();
      expect(screen.getByText("You did this 3 times recently, the same way each time.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Add it" }));
      await waitFor(() => expect(screen.queryByText("Tidy inbox")).toBeNull());
      expect(mocks.api).toHaveBeenCalledWith("/proposals/7/accept", { method: "POST", body: { sha256: "a".repeat(64) } });
    });

    it("shows the whole skill as it would be added, line for line", async () => {
      mocks.api.mockResolvedValue({ proposals: [draft] });
      mount();
      const box = await screen.findByLabelText("The skill as it would be added");
      expect(box.textContent).toBe(draft.body);
    });

    it("draws no body box for a draft that carries none", async () => {
      mocks.api.mockResolvedValue({ proposals: [{ ...draft, body: "", written_by: "" }] });
      mount();
      await screen.findByRole("region", { name: "Drafts to review" });
      expect(screen.queryByLabelText("The skill as it would be added")).toBeNull();
    });

    it("Not now posts the dismiss", async () => {
      mocks.api.mockImplementation((path: string) => Promise.resolve(path.endsWith("/dismiss") ? { proposal: { ...draft, state: "dismissed" } } : { proposals: [draft] }));
      mount();
      fireEvent.click(await screen.findByRole("button", { name: "Not now" }));
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/proposals/7/dismiss", expect.objectContaining({ method: "POST" })));
    });

    it("says why a draft could not be added and keeps the card", async () => {
      mocks.api.mockImplementation((path: string) => path.endsWith("/accept") ? Promise.reject(new Error("The draft changed after it was proposed")) : Promise.resolve({ proposals: [draft] }));
      mount();
      fireEvent.click(await screen.findByRole("button", { name: "Add it" }));
      expect((await screen.findByRole("alert")).textContent).toContain("The draft changed");
      expect(screen.getByText("Tidy inbox")).toBeTruthy();
    });
  });
});
