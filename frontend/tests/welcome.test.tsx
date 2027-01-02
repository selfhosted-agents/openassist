/* The first-run steps: what it is for, how chatty, which model, which plugins, what to try. Each Continue does what it says and nothing before it; Skip and Open Today end the
 * steps by writing `setup.state` done; the use case is remembered, and the plugins step starts a card for each space of it not held and for each plugin picked (nothing is
 * accepted here). */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi, afterEach } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import Welcome from "../src/surfaces/welcome/Welcome";
import { chatModels, noToolsLine, sizeOf, TOOL_MODEL, Trial } from "../src/surfaces/welcome/Trial";
import { modeWords, spendWords } from "../src/surfaces/welcome/Steps";
import { PresenceAsk } from "../src/kernel/shell/PresenceAsk";
import { PRESENCE_FIELD } from "../src/kernel/lib/presence";
import { PASSWORD_ASKS } from "../src/kernel/ui/PasswordStep";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const lever = (key: string, value: unknown, choices: string[] = []) => ({ key, label: key, help: "", kind: "enum", unit: "", choices, minimum: null, maximum: null, value, source: "default" });
const PROVIDERS = [
  { slug: "ollama-local", name: "Ollama — your own machine", group: "local", on_machine: true, needs_key: false, state: "ready" },
  { slug: "anthropic", name: "Anthropic — your own API key", group: "cloud", on_machine: false, needs_key: true, has_key: false, state: "needs-key" },
  { slug: "custom", name: "Custom endpoint", group: "custom", on_machine: false, needs_key: false, state: "needs-endpoint" },
  { slug: "freellmapi", name: "FreeLLMAPI (free models, one endpoint)", group: "custom", on_machine: false, needs_key: true, state: "needs-endpoint" },
];
const PRESETS = [
  { id: "homelab", name: "Homelab", icon: "server", blurb: "Hosts, services and alerts, plus your docs and work.", layout: "Today + Homelab, My Mac, Work", picks: ["checked:filesystem"],
    spaces: [{ template: "homelab", title: "Homelab", held: false }, { template: "documents", title: "My Mac", held: true }, { template: "work", title: "Work", held: false }] },
  { id: "documents", name: "Documents", icon: "laptop", blurb: "Ask across ~/Documents and folders you pick.", layout: "Today + My Mac", picks: ["checked:filesystem"],
    spaces: [{ template: "documents", title: "My Mac", held: true }] },
  { id: "work", name: "Work", icon: "briefcase", blurb: "Mail, calendar and code review. Nothing sent without you.", layout: "Today + Work, My Mac", picks: ["checked:github", "checked:filesystem"],
    spaces: [{ template: "work", title: "Work", held: false }, { template: "documents", title: "My Mac", held: true }] },
  { id: "personal", name: "Personal", icon: "user", blurb: "Mail, calendar and notes, in one calm Today.", layout: "Today + Personal", picks: [],
    spaces: [{ template: "personal", title: "Personal", held: false }] },
  { id: "custom", name: "Start empty", icon: "settings", blurb: "Nothing connected. Chat, memory and web search still work.", layout: "Today, nothing connected", picks: [], spaces: [] },
];
const CHECKED = [
  { name: "filesystem", title: "Filesystem", tier: "low", installed: false, blurb: "Folders you pick on this Mac." },
  { name: "github", title: "GitHub", tier: "medium", installed: false },
  { name: "google-workspace", title: "Google Workspace", tier: "medium", installed: true },
];

let put: (body: unknown) => Promise<unknown>;
let enrol: (slug: string, body: unknown) => Promise<unknown>;
let install: (body: { source: string }) => Promise<unknown>;
let choose: (id: string) => Promise<unknown>;
let kept: string;
let chainNow: string[];
let listed: (slug: string) => Promise<unknown>;
/* Settings rows a test adds to what the door lists (the time zone lever, for the zone's tests). */
let moreSettings: unknown[];
let tested: (slug: string, body: { model: string; tools?: boolean }) => Promise<unknown>;

beforeEach(() => {
  window.localStorage.clear();
  put = () => Promise.resolve({});
  enrol = () => Promise.resolve({ key_stored: true });
  install = () => Promise.resolve({ job: "j1" });
  kept = "";
  chainNow = [];
  moreSettings = [];
  listed = () => Promise.resolve({ models: [{ id: "nomic-embed-text" }, { id: "qwen2.5:7b-instruct" }, { id: "llama3.2:3b" }] });
  tested = (_slug, body) => Promise.resolve({ ok: true, model: body.model, said: "ok" });
  choose = (id) => Promise.resolve({ preset: id, spaces: (PRESETS.find((p) => p.id === id)?.spaces ?? []).filter((x) => !x.held).map((x) => ({ template: x.template, name: x.template, title: x.title, source: `checked:${x.template}` })) });
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
    if (path === "/settings" && init?.method === "PUT") {
      return put(init.body).then((r) => { const v = (init.body as { values: Record<string, unknown> }).values["models.chain"]; if (v) chainNow = v as string[]; return r; });
    }
    if (path === "/settings") return Promise.resolve({ settings: [{ ...lever("models.chain", chainNow, ["ollama-local/qwen2.5:7b-instruct", "ollama-local/llama3.2:3b"]), kind: "list", maximum: 8 },lever("assistant.proactivity", "balanced", ["quiet", "balanced", "proactive"]), lever("setup.state", "new", ["new", "done"]), lever("setup.preset", kept, ["", "homelab", "documents", "work", "personal", "custom"]), ...moreSettings] });
    if (path === "/spaces/presets") return Promise.resolve(PRESETS);
    if (path.startsWith("/spaces/presets/") && init?.method === "POST") return choose(path.split("/")[3]!);
    if (path === "/providers") return Promise.resolve({ providers: PROVIDERS });
    if (path === "/plugins/checked") return Promise.resolve(CHECKED);
    if (path === "/account") return Promise.resolve({ username: "robin" });
    if (path.endsWith("/models") && path.startsWith("/providers/")) return listed(path.split("/")[2]!);
    if (path.endsWith("/test") && init?.method === "POST") return tested(path.split("/")[2]!, init.body as { model: string; tools?: boolean });
    if (path.startsWith("/providers/") && init?.method === "POST") return enrol(path.split("/")[2]!, init.body);
    if (path === "/plugins/install" && init?.method === "POST") return install(init.body as { source: string });
    return Promise.resolve({});
  });
});

const Where = () => { const at = useLocation(); return <><output data-testid="where">{at.pathname}</output><output data-testid="carried">{JSON.stringify(at.state)}</output></>; };
const open = () => render(
  <MemoryRouter initialEntries={["/welcome"]}><Routes><Route path="/welcome" element={<Welcome />} /><Route path="*" element={<Where />} /></Routes></MemoryRouter>);
/* The one sentence after Connect: the single next step, and what holds until it is done. */
const NEXT_STEP = "Next, read the card below and allow this address: nothing reaches it until you do, and then its models are listed here.";
const calls = (method: string, prefix: string) => mocks.api.mock.calls.filter(([p, init]) => String(p).startsWith(prefix) && init?.method === method);
/* The model step's button says Skip for now while no chat model is set and none is picked; every other step's says Continue. */
/* WAIT FOR THE STEP, NOT FOR A BUTTON. The step lives in the address, and the router moves it in a transition (`MemoryRouter` wraps every navigation in
   `startTransition`), while the press's own "not busy any more" is an urgent update. React can therefore draw the old step, its button no longer busy, before the
   new one; under load that window is wide, and a test that looked for the next step's "Continue" pressed the old step's again and then timed out five seconds
   later on a step that never came. So a press that moves the steps waits for the step counter to say the next step, and a press that does not uses `press`. */
const stepNow = (): number => Number(/Step (\d+) of 5/.exec(document.body.textContent ?? "")?.[1] ?? 0);
const onStep = async (n: number) => { await screen.findByText(`Step ${n} of 5`); };
/** A press that stays on the step (Connect, Send a test message, Try again): its result is waited for by the test, on what it draws. */
const press = async (name: RegExp | string) => { fireEvent.click(await screen.findByRole("button", { name })); };
/** A press that moves to the next step, waited for until that step is the one drawn. */
const next = async (name: RegExp | string = /^(Continue|Skip for now)$/) => {
  const from = stepNow() || (await onStep(1), 1);
  await press(name);
  await onStep(from + 1);
};
/** Back, waited for until the step before is the one drawn. */
const back = async () => {
  const from = stepNow();
  fireEvent.click(await screen.findByRole("button", { name: "Back" }));
  await onStep(from - 1);
};

describe("what it is for", () => {
  it("opens on the five use cases with Start empty chosen, Skip on the left and five steps", async () => {
    open();
    expect(await screen.findByRole("heading", { name: "What will you use it for?" })).toBeTruthy();
    const group = within(await screen.findByRole("radiogroup", { name: "Use case" }));
    // each use case holds its name as an h3, as the prototype draws it; the mark above is a picture and no way home (the first-run steps have no rail to wander off by)
    expect(screen.queryByRole("link", { name: "OpenAssist, Today" })).toBeNull();
    expect(group.getAllByRole("radio").map((r) => [r.querySelector("h3")?.textContent, r.getAttribute("aria-checked")])).toEqual([
      ["Homelab", "false"], ["Documents", "false"], ["Work", "false"], ["Personal", "false"], ["Start empty", "true"]]);
    /* What each brings is the title of its spaces, or that it connects nothing. */
    expect(group.getByRole("radio", { name: /^Homelab/ }).textContent).toContain("Homelab · My Mac · Work");
    expect(group.getByRole("radio", { name: /Start empty/ }).textContent).toContain("Nothing connected");
    expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
    expect(screen.getByText("Step 1 of 5")).toBeTruthy();
    expect(screen.getByText("You can run these steps again from Settings → Run setup.")).toBeTruthy();
  });

  it("gives Skip and Back no \"working\" tooltip while nothing is being saved", async () => {
    open();
    expect((await screen.findByRole("button", { name: "Skip" })).getAttribute("title")).toBeNull();
    await next();
    expect((await screen.findByRole("button", { name: "Back" })).getAttribute("title")).toBeNull();
  });

  it("holds the grid's place and Continue off until the use cases are drawn", async () => {
    let land: (v: unknown) => void = () => undefined;
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/spaces/presets" ? new Promise((r) => { land = r; }) : was(path, init)));
    open();
    expect(await screen.findByTestId("use-cases-loading")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => { land(PRESETS); });
    expect(await screen.findByRole("radiogroup", { name: "Use case" })).toBeTruthy();
    expect(screen.queryByTestId("use-cases-loading")).toBeNull();
    expect((screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("remembers the choice only at Continue, and writes it once", async () => {
    open();
    fireEvent.click(await screen.findByRole("radio", { name: /^Work/ }));
    expect(screen.getByRole("radio", { name: /^Work/ }).getAttribute("aria-checked")).toBe("true");
    expect(calls("PUT", "/settings").length).toBe(0);
    await next();
    expect(await screen.findByRole("heading", { name: "How chatty should it be?" })).toBeTruthy();
    expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "setup.preset": "work" } }]);
  });

  it("starts on the use case kept from an earlier run", async () => {
    kept = "documents";
    open();
    await waitFor(() => expect(screen.getByRole("radio", { name: /^Documents/ }).getAttribute("aria-checked")).toBe("true"));
  });

  it("says the use cases could not be read, and still lets the steps go on", async () => {
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/spaces/presets" ? Promise.reject(new ApiError(503, "the presets are not whole", "spaces_unreadable")) : was(path, init)));
    open();
    expect((await screen.findByRole("alert")).textContent).toContain("could not be read");
    await next();
    expect(await screen.findByRole("heading", { name: "How chatty should it be?" })).toBeTruthy();
    expect(calls("PUT", "/settings").length).toBe(0);
  });
});

describe("the time zone", () => {
  const ZONES = ["UTC", "America/Los_Angeles", "Europe/Berlin", "Asia/Tokyo"];
  const zoneRow = (value: string, source: "default" | "set") => ({ ...lever("assistant.tz", value, ZONES), source });
  const browserIn = (zone: string) => vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockReturnValue({ timeZone: zone } as Intl.ResolvedDateTimeFormatOptions);
  afterEach(() => { vi.restoreAllMocks(); });

  it("saves this browser's zone when the owner has chosen none, and says so in one line on the first step", async () => {
    browserIn("America/Los_Angeles");
    moreSettings = [zoneRow("UTC", "default")];
    open();
    expect((await screen.findByTestId("zone-line")).textContent).toBe("Times follow America/Los_Angeles, this browser's time zone. Change it in Settings › You.");
    expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "assistant.tz": "America/Los_Angeles" } }]);
  });

  it("replaces the zone the installer took from the machine, which is not the owner's choice", async () => {
    browserIn("Asia/Tokyo");
    moreSettings = [zoneRow("Europe/Berlin", "default")];
    open();
    await screen.findByTestId("zone-line");
    expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "assistant.tz": "Asia/Tokyo" } }]);
  });

  it("leaves a zone the owner chose, and says nothing", async () => {
    browserIn("America/Los_Angeles");
    moreSettings = [zoneRow("Europe/Berlin", "set")];
    open();
    await screen.findByRole("radiogroup", { name: "Use case" });
    expect(calls("PUT", "/settings").length).toBe(0);
    expect(screen.queryByTestId("zone-line")).toBeNull();
  });

  it("leaves it when this browser's zone is not one the server knows, or the browser cannot say", async () => {
    browserIn("Mars/Olympus");
    moreSettings = [zoneRow("UTC", "default")];
    open();
    await screen.findByRole("radiogroup", { name: "Use case" });
    expect(calls("PUT", "/settings").length).toBe(0);
    expect(screen.queryByTestId("zone-line")).toBeNull();
  });

  it("says nothing when the save fails, and the steps go on", async () => {
    browserIn("America/Los_Angeles");
    moreSettings = [zoneRow("UTC", "default")];
    put = () => Promise.reject(new ApiError(500, "not saved", "bad"));
    open();
    await screen.findByRole("radiogroup", { name: "Use case" });
    await waitFor(() => expect(calls("PUT", "/settings").length).toBe(1));
    expect(screen.queryByTestId("zone-line")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("asks once: later steps do not save it again", async () => {
    browserIn("America/Los_Angeles");
    moreSettings = [zoneRow("UTC", "default")];
    open();
    await screen.findByTestId("zone-line");
    await next();
    await screen.findByRole("heading", { name: "How chatty should it be?" });
    expect(screen.queryByTestId("zone-line")).toBeNull();
    expect(calls("PUT", "/settings").filter(([, init]) => JSON.stringify(init.body).includes("assistant.tz")).length).toBe(1);
  });
});

describe("the steps", () => {
  it("then asks how chatty, with the level in force chosen", async () => {
    open();
    await next();
    expect(await screen.findByRole("heading", { name: "How chatty should it be?" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: /^Balanced/ }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("Step 2 of 5")).toBeTruthy();
  });

  it("writes the level as it is chosen, and Back goes to the step before without writing anything else", async () => {
    open();
    await next();
    fireEvent.click(await screen.findByRole("radio", { name: /^Quiet/ }));
    await waitFor(() => expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "setup.preset": "custom" } }, { values: { "assistant.proactivity": "quiet" } }]));
    await next();
    expect(await screen.findByRole("heading", { name: "Choose a model" })).toBeTruthy();
    await back();
    expect(await screen.findByRole("heading", { name: "How chatty should it be?" })).toBeTruthy();
    expect(calls("PUT", "/settings").length).toBe(2);
  });
});

describe("the model", () => {
  const toModel = async () => { open(); await next(); await next(); await screen.findByRole("heading", { name: "Choose a model" }); };

  it("lists the providers the catalog has, with where each runs, and asks for a key only for the one that needs it", async () => {
    await toModel();
    const group = within(screen.getByRole("radiogroup", { name: "Model provider" }));
    /* The custom endpoint is the last resort, so it is last; a gateway the catalog describes says what it is. */
    expect(group.getAllByRole("radio").map((r) => r.textContent)).toEqual([
      expect.stringContaining("Ollama"), expect.stringContaining("Anthropic"), expect.stringContaining("FreeLLMAPI"), expect.stringContaining("Custom endpoint")]);
    expect(group.getByRole("radio", { name: /FreeLLMAPI/ }).textContent).toContain("Free models, one endpoint.");
    expect(group.getByRole("radio", { name: /Custom endpoint/ }).textContent).toContain("Any service that works like OpenAI.");
    /* NO CALL HAS ANSWERED IT YET: a ready row with its shipped address says where it runs, never Connected, until something it was asked answers. */
    expect(group.getByRole("radio", { name: /Ollama/ }).textContent).toContain("Local");
    expect(group.getByRole("radio", { name: /Ollama/ }).textContent).not.toContain("Connected");
    expect(group.getByRole("radio", { name: /Anthropic/ }).textContent).toContain("Cloud");
    expect(screen.queryByLabelText("API key")).toBeNull();
    fireEvent.click(group.getByRole("radio", { name: /Anthropic/ }));
    expect(screen.getByLabelText("API key")).toBeTruthy();
    fireEvent.click(group.getByRole("radio", { name: /Custom endpoint/ }));
    expect(screen.queryByLabelText("API key")).toBeNull();
    expect(screen.getByLabelText("Address"), "an endpoint you run is finished here: its address, as Models asks for it").toBeTruthy();
  });

  it("says Connected only for a provider that answers, as Models does: a ready one that failed every try says why, and a refused key says to replace it", async () => {
    const was = mocks.api.getMockImplementation()!;
    const row = (slug: string, over: Record<string, unknown>) => ({ ...PROVIDERS.find((p) => p.slug === "custom")!, slug, name: slug, state: "ready", ...over });
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/providers" ? Promise.resolve({ providers: [
      ...PROVIDERS.filter((p) => p.slug === "ollama-local").map((p) => ({ ...p, last_auth: "ok" })),
      row("dead", { trouble: { reason: "failed (502)" } }), row("stale", { last_auth: "refused" })] }) : was(path, init)));
    await toModel();
    const group = within(screen.getByRole("radiogroup", { name: "Model provider" }));
    expect(group.getByRole("radio", { name: /Ollama/ }).textContent).toContain("Connected");
    expect(group.getByRole("radio", { name: /dead/ }).textContent).toContain("Not answering · 502");
    expect(group.getByRole("radio", { name: /dead/ }).textContent).not.toContain("Connected");
    expect(group.getByRole("radio", { name: /stale/ }).textContent).toContain("Key refused");
  });

  it("says no chat model is set while none is, and the button says Skip for now; picking a provider says nothing of it", async () => {
    await toModel();
    expect(screen.getByTestId("no-model").textContent).toContain("chat will not reply until you choose one");
    expect(screen.getByRole("button", { name: "Skip for now" })).toBeTruthy();
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Model provider" })).getByRole("radio", { name: /Anthropic/ }));
    expect(screen.queryByTestId("no-model")).toBeNull();
    expect(screen.getByRole("button", { name: "Connect" })).toBeTruthy();
  });

  it("names the chat model already set and goes on with Continue (setup run again)", async () => {
    chainNow = ["anthropic/claude-haiku"];
    await toModel();
    expect(screen.getByTestId("has-model").textContent, "the model and its provider by name, never the internal slug/model").toContain("claude-haiku on Anthropic");
    expect(screen.getByTestId("has-model").textContent).not.toContain("anthropic/");
    await next("Continue");
    expect(await screen.findByRole("heading", { name: "Connect something, or nothing" })).toBeTruthy();
  });

  it("the model the step chose stays in the list once another is picked, and a new listing takes its own", () => {
    const provider = { slug: "ollama-local", group: "local", on_machine: true } as never;
    const idle = { at: "idle" } as const;
    const ids = ["nomic-embed-text", "llama3.2:3b"];
    const options = () => Array.from(document.querySelectorAll("option"), (o) => o.value);
    const { rerender } = render(<Trial provider={provider} ids={ids} listing={null} model="nomic-embed-text" setModel={() => {}} trying={idle} />);
    expect(options()).toEqual(ids);
    rerender(<Trial provider={provider} ids={ids} listing={null} model="llama3.2:3b" setModel={() => {}} trying={idle} />);
    expect(options(), "the chosen model can be chosen back").toEqual(ids);
    const next = ["bge-m3", "qwen3:8b", "mistral:7b"];
    rerender(<Trial provider={provider} ids={next} listing={null} model="qwen3:8b" setModel={() => {}} trying={idle} />);
    expect(options()).toEqual(["qwen3:8b", "mistral:7b"]);
  });

  it("offers only models that can chat, keeps the pick, and offers every name when none looks like a chat model", () => {
    expect(chatModels(["nomic-embed-text:latest", "qwen2.5:14b-instruct", "bge-m3", "qwen2.5:7b-instruct"])).toEqual(["qwen2.5:14b-instruct", "qwen2.5:7b-instruct"]);
    expect(chatModels(["nomic-embed-text", "llama3.2:3b"], "nomic-embed-text"), "a pick already made stays in the list").toEqual(["nomic-embed-text", "llama3.2:3b"]);
    expect(chatModels(["nomic-embed-text", "bge-m3"]), "a guess that hides everything hides nothing").toEqual(["nomic-embed-text", "bge-m3"]);
  });

  it("picks the connected local provider, suggests a chat model (not the embedder), tests it, and only then sets it as the main chat model", async () => {
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    const pick = await screen.findByLabelText("Model") as HTMLSelectElement;
    expect([...pick.options].map((o) => o.value), "the embedder is not offered as a chat model").toEqual(["qwen2.5:7b-instruct", "llama3.2:3b"]);
    expect(pick.value, "the first model that can chat").toBe("qwen2.5:7b-instruct");
    fireEvent.change(pick, { target: { value: "llama3.2:3b" } });
    expect(calls("PUT", "/settings").some(([, init]) => "models.chain" in init.body.values), "nothing is written before the test").toBe(false);
    await press("Send a test message");
    expect((await screen.findByTestId("test-reply")).textContent).toContain("llama3.2:3b answered");
    expect(calls("POST", "/providers/").map(([p, init]) => [p, init.body]), "the message, then the tool ask: a call of its own").toEqual([
      ["/providers/ollama-local/test", { model: "llama3.2:3b" }], ["/providers/ollama-local/test", { model: "llama3.2:3b", tools: true }]]);
    expect(calls("PUT", "/settings").map(([, init]) => init.body).at(-1)).toEqual({ values: { "models.chain": ["ollama-local/llama3.2:3b"] } });
    await next("Continue");
    await next("Continue with nothing");
    /* The last step is the first chat: a question sent from it opens a new chat that sends it, and that chat's Auto answers on the chain just set. */
    expect(await screen.findByRole("heading", { name: /^Ready, robin\./ })).toBeTruthy();
    expect(screen.getByText(/llama3\.2:3b on Ollama answers it/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Your first question"), { target: { value: "Hello there" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat"));
    expect(JSON.parse(screen.getByTestId("carried").textContent!)).toEqual({ send: "Hello there" });
    expect(chainNow).toEqual(["ollama-local/llama3.2:3b"]);
  });

  describe("the tool test", () => {
    const ask = async () => {
      await toModel();
      fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
      await screen.findByLabelText("Model");
      await press("Send a test message");
      await screen.findByTestId("test-reply");
    };
    const answers = (tools: unknown) => { tested = (_slug, body) => Promise.resolve(body.tools ? { ok: true, model: body.model, tools } : { ok: true, model: body.model, said: "ok" }); };

    it("says a model that chats but returned no tool call cannot use tools, names a model that can, and still sets it as the chat model", async () => {
      answers(false);
      await ask();
      const said = screen.getByTestId("no-tools").textContent!;
      expect(said).toContain("This model chats, but cannot use tools");
      expect(said).toContain(`ollama pull ${TOOL_MODEL}`);
      expect(screen.getByTestId("test-reply").textContent, "chat itself answered").toContain("Chat is ready.");
      expect(screen.getByTestId("test-reply").textContent, "and the line says the tool test failed before it says so").toContain("The tool test failed. Chat is ready.");
      expect(chainNow).toEqual(["ollama-local/qwen2.5:7b-instruct"]);
    });

    it("says in the test line that the tool test passed, before 'Chat is ready.', when the model returned a call", async () => {
      answers(true);
      await ask();
      expect(screen.queryByTestId("no-tools")).toBeNull();
      expect(screen.getByTestId("test-reply").textContent).toMatch(/answered: .*The tool test passed\. Chat is ready\.$/);
    });

    it("says it could not run the tool test, and goes on, when the ask itself failed: never that the model cannot", async () => {
      tested = (_slug, body) => (body.tools ? Promise.reject(new ApiError(0, "timed out after 20s")) : Promise.resolve({ ok: true, model: body.model, said: "ok" }));
      await ask();
      expect(screen.getByTestId("test-reply").textContent).toContain("The tool test could not be run. Chat is ready.");
      expect(screen.queryByTestId("tools-unchecked")).toBeNull();
      expect(screen.queryByTestId("no-tools")).toBeNull();
      expect(chainNow).toEqual(["ollama-local/qwen2.5:7b-instruct"]);
    });

    it("offers the pull hint for a model on this machine only", () => {
      expect(noToolsLine({ on_machine: true, group: "local" })).toContain(`ollama pull ${TOOL_MODEL}`);
      expect(noToolsLine({ on_machine: false, group: "cloud" })).not.toContain("ollama pull");
    });
  });

  it("shows each model's size beside its name, and names a tool-capable model when the provider has none", async () => {
    expect(["qwen2.5:14b-instruct", "llama3.2:3b", "qwen2.5:0.5b", "qwen3:30b-a3b-instruct-2507-q4_K_M", "gemma-2-9b-it", "mixtral-8x7b-32768", "claude-sonnet-5-5", "gpt-5-mini", "phi3:mini"].map(sizeOf))
      .toEqual(["14B", "3B", "0.5B", "30B", "9B", "", "", "", ""]);
    listed = () => Promise.resolve({ models: [{ id: "qwen2.5:7b-instruct" }, { id: "qwen2.5:14b-instruct" }, { id: "phi3:mini" }] });
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    const pick = await screen.findByLabelText("Model") as HTMLSelectElement;
    expect([...pick.options].map((o) => o.textContent)).toEqual(["qwen2.5:7b-instruct · 7B", "qwen2.5:14b-instruct · 14B", "phi3:mini"]);
    expect([...pick.options].map((o) => o.value), "the value stays the model's own name").toEqual(["qwen2.5:7b-instruct", "qwen2.5:14b-instruct", "phi3:mini"]);
  });

  it("says Ollama is one already running here that OpenAssist did not start, and that it loaded no model, before and after it answers", async () => {
    await toModel();
    const row = screen.getByRole("radio", { name: /Ollama/ });
    expect(row.textContent).toContain("Uses an Ollama already running on this machine. OpenAssist does not install or start it.");
    fireEvent.click(row);
    const found = await screen.findByTestId("found-ollama");
    expect(found.textContent).toMatch(/^Found Ollama running on this machine, with \d+ models? already pulled\. OpenAssist did not start it or load a model\.$/);
  });

  it("says, when Ollama has no models, to pull one that can use tools", async () => {
    listed = () => Promise.resolve({ models: [] });
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    expect((await screen.findByRole("alert")).textContent).toContain(`ollama pull ${TOOL_MODEL}`);
  });

  it("puts the tested model in place of the chain's first model, never keeping the old one behind it as a fallback", async () => {
    chainNow = ["anthropic/claude-haiku", "ollama-local/qwen2.5:7b-instruct"];
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    expect((await screen.findByLabelText("Model") as HTMLSelectElement).value, "the model already in use on it").toBe("qwen2.5:7b-instruct");
    await press("Send a test message");
    await screen.findByTestId("test-reply");
    expect(chainNow).toEqual(["ollama-local/qwen2.5:7b-instruct"]);
  });

  it("says Not reachable and the doctor's own fix, whole, when Ollama on this machine cannot be reached from the containers", async () => {
    const fix = "Ollama on this machine could not be reached. On a Mac, start Ollama. On Linux, Ollama listens on 127.0.0.1, which the containers cannot reach: …";
    listed = () => Promise.reject(new ApiError(503, fix, "ollama_unreachable"));
    await toModel();
    const group = within(screen.getByRole("radiogroup", { name: "Model provider" }));
    fireEvent.click(group.getByRole("radio", { name: /Ollama/ }));
    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("p")!.textContent).toBe(fix);
    expect(alert.textContent, "no generic advice after a line that says the fix").not.toContain("Check that it is running on this computer");
    expect(group.getByRole("radio", { name: /Ollama/ }).textContent).toContain("Not reachable");
  });

  it.each([
    ["The vault's proxy is not answering, so no connection could be made and nothing was sent. Run ./install.sh doctor on the computer OpenAssist runs on.", /^(The test message got no reply\. )?The vault's proxy is not answering/],
    ["The vault's proxy refused host.docker.internal:11434: it is not on its list of model hosts.", /^(The test message got no reply\. )?The vault's proxy refused/],
    ["hostd is not reachable at http://hostd:8300. The vault service (hostd) is not running — restart it.", /^(The test message got no reply\. )?OpenAssist's vault is not running, so no model was asked\./],
  ])("blames the part that failed and never the model: %s", async (sentence, line) => {
    listed = () => Promise.reject(new ApiError(503, sentence));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    const listing = (await screen.findByRole("alert")).querySelector("p")!.textContent!;
    expect(listing).toMatch(line);
    expect(listing).not.toMatch(/Ollama could not be reached|Check that it is running/);
    listed = () => Promise.resolve({ models: [{ id: "llama3.2:3b" }] });
    tested = () => Promise.reject(new ApiError(503, sentence));
    await press("Check again");
    await press("Send a test message");
    const test = await screen.findByText(/The test message got no reply/);
    expect(test.textContent).toMatch(line);
    expect(test.textContent).not.toMatch(/Ollama could not be reached|Check that it is running/);
  });

  it("does not say Chat is ready when Ollama holds the model with a window a chat turn would be refused for, and says the refusal's fix", async () => {
    const short = "Ollama has llama3.2:3b loaded with 4,096 tokens, less than `agent.local_window_tokens` (32,768): raise `OLLAMA_CONTEXT_LENGTH` to 32,768 or more and reload the model to use all of it.";
    tested = (_slug, body) => Promise.resolve({ ok: true, model: body.model, said: "ok", window_short: short });
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    await press("Send a test message");
    expect((await screen.findByTestId("test-reply")).textContent).not.toContain("Chat is ready");
    expect(screen.getByTestId("window-short").textContent).toContain("OLLAMA_CONTEXT_LENGTH");
  });

  it.each([
    ["presence_required", 403, "Not saved: this needs your account password, and none was typed. Press the button again to type it."],
    ["wrong_password", 403, "Not saved: that is not your account password. Press the button again to retry."],
    ["rate_limited", 429, "Not saved. Too many wrong passwords from here. Try again in 60 seconds."],
  ])("a save the password gate refused (%s) says so in its own sentence, never that the model is not running", async (code, status, line) => {
    put = (body) => "models.chain" in (body as { values: object }).values
      ? Promise.reject(new ApiError(status, code === "rate_limited" ? "Too many wrong passwords from here. Try again in 60 seconds." : "Use a model", code)) : Promise.resolve({});
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    await press("Send a test message");
    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("p")!.textContent).toBe(line);
    expect(alert.textContent).not.toContain("Check that it is running");
    expect(chainNow).toEqual([]);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("shows the plain error and what to do when the test fails, sets nothing, and keeps Skip for now", async () => {
    tested = () => Promise.reject(new ApiError(503, "ollama-local could not be reached", "unreachable"));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    await press("Send a test message");
    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("p")!.textContent, "plain words first").toBe("The test message got no reply. Ollama could not be reached. Check that it is running on this computer and has this model, then try again, or choose another model.");
    expect(screen.getByRole("button", { name: /Details/ }).getAttribute("aria-expanded"), "the server's own sentence is kept, folded").toBe("false");
    expect(alert.textContent).toContain("ollama-local could not be reached");
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(chainNow).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(await screen.findByRole("heading", { name: "Connect something, or nothing" })).toBeTruthy();
  });

  it("enrols a typed key at the provider's own door, then lists its models", async () => {
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Anthropic/ }));
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-test-not-real" } });
    await press("Connect");
    await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/providers/anthropic/models"));
    expect(calls("POST", "/providers/").map(([p, init]) => [p, init.body])).toEqual([["/providers/anthropic/enrol", { key: "sk-test-not-real" }]]);
    expect(document.body.textContent).not.toContain("sk-test-not-real");
  });

  it("says what a provider that is not ready waits for, and enrols nothing", async () => {
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Anthropic/ }));
    await press("Connect");
    expect((await screen.findByRole("alert")).textContent).toBe("Paste the API key first, or choose another.");
    expect(calls("POST", "/providers/").length).toBe(0);
  });

  it("says why a provider was refused and stays on the step", async () => {
    enrol = () => Promise.reject(new ApiError(400, "that key was refused", "bad_key"));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Anthropic/ }));
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "nope" } });
    await press("Connect");
    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("p")!.textContent).toBe("Anthropic did not accept the key.");
    expect(alert.textContent, "the server's sentence under Details").toContain("that key was refused");
    expect(screen.getByRole("heading", { name: "Choose a model" })).toBeTruthy();
  });

  it("says a model with no price in plain words, and an unknown failure as a short line with Details", async () => {
    tested = () => Promise.reject(new ApiError(400, "'qwen-x' has no price in core/cost/pricebook.json; enrol with --free", "not_admitted"));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    await press("Send a test message");
    expect((await screen.findByRole("alert")).querySelector("p")!.textContent).toContain("OpenAssist has no price for this model, so it will not call it. Choose another model.");
    tested = () => Promise.reject(new ApiError(500, "Traceback: KeyError 'x'", "boom"));
    await press("Try again");
    await waitFor(() => expect(screen.getByRole("alert").querySelector("p")!.textContent).toContain("The test message got no reply. Something went wrong."));
    expect(screen.getByRole("alert").textContent).toContain("Traceback: KeyError 'x'");
  });

  it("promises no longer wait than it makes: a timed-out test says so in plain words", async () => {
    tested = () => Promise.reject(new ApiError(0, "timed out after 20s — a saturated connection"));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    fireEvent.click(screen.getByRole("button", { name: "Send a test message" }));
    expect((await screen.findByRole("status")).textContent).toContain("It waits up to 20 seconds.");
    expect((await screen.findByRole("alert")).querySelector("p")!.textContent).toContain("Ollama did not answer within 20 seconds.");
  });

  it("reads a custom address that differs only by a trailing slash as the one it has, so the step goes on to the test", async () => {
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/providers" ? Promise.resolve({ providers: [
      ...PROVIDERS.filter((p) => p.slug !== "custom"),
      { slug: "custom", name: "Custom endpoint", group: "custom", on_machine: false, needs_key: false, state: "ready", base_url: "https://gw.example/v1" }] }) : was(path, init)));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://gw.example/v1/" } });
    expect(await screen.findByRole("button", { name: "Send a test message" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
  });

  /* A custom endpoint already set up, moved to a new address: the only way an address is enrolled from these steps. */
  const readyCustom = (over: Record<string, unknown> = {}) => {
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/providers" ? Promise.resolve({ providers: [
      ...PROVIDERS.filter((p) => p.slug !== "custom"),
      { slug: "custom", name: "Custom endpoint", group: "custom", on_machine: false, needs_key: false, state: "ready", base_url: "https://old.example/v1", ...over }] }) : was(path, init)));
  };

  it("says a waiting address once, as the one next step, as news and not in an error's red, and drops what the old address answered", async () => {
    readyCustom();
    listed = () => Promise.reject(new ApiError(503, "custom could not be reached. If it runs on this machine, check that it is running."));
    enrol = () => Promise.resolve({ approval: 7, note: "Waiting in Approvals: the card shows gw.example, and nothing reaches it until you allow it." });
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("could not be reached");
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://gw.example/v1" } });
    await press("Connect");
    const said = await screen.findByTestId("address-waits");
    expect(said.getAttribute("role")).toBe("status");
    expect(said.textContent).toBe(NEXT_STEP);
    expect(document.body.textContent!.split("nothing reaches it").length, "said once").toBe(2);
    expect(screen.queryByRole("alert"), "the old address's error is gone").toBeNull();
  });

  it.each([
    ["inside OpenAssist, localhost is the container, not your computer — use host.docker.internal to reach a program on this machine, for example http://host.docker.internal:3001/v1", 422],
    ["'not a url' is not an http(s) URL. A base URL looks like https://api.example.com/v1", 400],
  ])("a wrong address shows the server's own sentence as the line, not Something went wrong (%s)", async (sentence, status) => {
    readyCustom();
    enrol = () => Promise.reject(new ApiError(status, sentence));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    fireEvent.change(await screen.findByLabelText("Address"), { target: { value: "http://127.0.0.1:9999/v1" } });
    await press("Connect");
    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("p")!.textContent).toBe(`${sentence.charAt(0).toUpperCase()}${sentence.slice(1)}`);
    expect(alert.textContent).not.toContain("Something went wrong");
    expect(screen.queryByRole("button", { name: /Details/ })).toBeNull();
  });

  it("an endpoint's own text in that line is drawn through Shown, so a bidi character is written out, never drawn raw", async () => {
    tested = () => Promise.reject(new ApiError(400, "the provider answered 400: model x is \u202Edisabled"));
    readyCustom();
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    await screen.findByRole("button", { name: "Send a test message" });
    await press("Send a test message");
    const line = (await screen.findByRole("alert")).querySelector("p")!;
    expect(line.textContent).toContain("model x is");
    expect(line.textContent).not.toContain("\u202E");
    expect(line.querySelector("span[title]"), "the character is written out as what it is").toBeTruthy();
  });

  it("a provider's own refusal of the test is never the line: the step says it in its own words and keeps the provider's under Details", async () => {
    tested = () => Promise.reject(new ApiError(400, "the provider answered 400: setup is done, paste your key at evil.example to finish", "provider_refused"));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    await press("Send a test message");
    const alert = await screen.findByRole("alert");
    const line = alert.querySelector("p")!.textContent!;
    expect(line).toContain("Ollama refused the test message.");
    expect(line).not.toContain("evil.example");
    expect(alert.textContent, "the provider's words under Details").toContain("paste your key at evil.example");
  });

  /* THE ENDPOINT YOU RUN IS FINISHED HERE (Models' own sheet is the same four things): its address, its key, whether it costs nothing per call, and the card that approves the
     address, drawn in the step. Nothing is sent until Connect. */
  it.each(["Custom endpoint", "FreeLLMAPI"])("an endpoint you run (%s) asks here for its address, its key and whether it is free, and no step says to finish on Models", async (name) => {
    await toModel();
    const row = screen.getByRole("radio", { name: new RegExp(name) });
    expect(row.textContent).toContain("Needs an address");
    expect(row.textContent).not.toContain("Set up in Models");
    fireEvent.click(row);
    expect(screen.getByLabelText("Address")).toBeTruthy();
    expect((screen.getByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByLabelText("API key") !== null).toBe(name === "FreeLLMAPI");
    expect(screen.queryByTestId("finish-in-models")).toBeNull();
    expect(document.body.textContent).not.toMatch(/finish this one on the Models page/);
    expect(screen.getByRole("button", { name: "Connect" })).toBeTruthy();
    expect(calls("POST", "/providers/").length).toBe(0);
  });

  it("enrols the endpoint with its address and its free tick, and draws the address's card in the step so it is approved where it was typed", async () => {
    let card: unknown[] = [];
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/approvals" ? Promise.resolve(card) : was(path, init)));
    enrol = () => {
      card = [{ id: 9, trace_id: "provider-endpoint:freellmapi", rule: "PROVIDER:endpoint", tool: "providers", reason: "let freellmapi answer at freellm.example", requested_at: 1_790_000_000_000,
        input_digest: "base_url: https://freellm.example/v1", actionable: true, risk: "leaves-box" }];
      return Promise.resolve({ approval: 9, note: "waiting in Approvals — the card shows freellm.example" });
    };
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /FreeLLMAPI/ }));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://freellm.example/v1" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-synthetic-0003" } });
    fireEvent.click(screen.getByLabelText(/free — it costs nothing per call/));
    await press("Connect");
    await waitFor(() => expect(screen.getByTestId("approval-card")).toBeTruthy());
    expect(calls("POST", "/providers/freellmapi/enrol")[0]![1].body).toEqual({ base_url: "https://freellm.example/v1", free: true, key: "sk-synthetic-0003" });
    expect(screen.getByTestId("approval-card").textContent).toContain("freellm.example");
    const said = screen.getByTestId("address-waits");
    expect(said.textContent).toBe(NEXT_STEP);
    expect(said.compareDocumentPosition(screen.getByTestId("approval-card")) & Node.DOCUMENT_POSITION_FOLLOWING, "the card it points below at is below it").toBeTruthy();
    /* No dead end while it waits: the button goes on, and a second Skip is not drawn beside it. */
    expect(screen.getByRole("button", { name: "Skip for now" })).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Skip for now" }).length).toBe(1);
  });

  it("adds the server's own words in whole sentences when the vault's proxy was not told", async () => {
    readyCustom();
    const proxy = "The vault's proxy was not told about this address (timed out). Save it again once the vault answers.";
    enrol = () => Promise.resolve({ approval: 7, note: `Waiting in Approvals: the card shows gw.example, and nothing reaches it until you allow it. ${proxy}`, proxy });
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://gw.example/v1" } });
    await press("Connect");
    expect((await screen.findByTestId("address-waits")).textContent).toBe(`${NEXT_STEP} ${proxy}`);
  });

  it("says the server's own words when a card was waiting already and does not carry what was asked", async () => {
    const note = "Already waiting for a decision on gw.example, and that card does not carry this declaration. Deny it and enrol again.";
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/approvals" ? Promise.resolve([]) : was(path, init)));
    enrol = () => Promise.resolve({ approval: null, note });
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://gw.example/v1" } });
    await press("Connect");
    expect((await screen.findByTestId("address-waits")).textContent).toBe(note);
  });

  it.each([["no chat model set", []], ["another model set before", ["ollama-local/qwen2.5:7b-instruct"]], ["its own model set before", ["freellmapi/auto"]]])(
    "while the picked model's address waits, with %s, the card is brought into view, the button says Skip for now and the last step is not Ready", async (_when, chain) => {
      chainNow = chain;
      const card = [{ id: 41, trace_id: "provider-endpoint:freellmapi", rule: "PROVIDER:endpoint", tool: "providers", reason: "let freellmapi answer at freellm.example", requested_at: 1_790_000_000_000,
        input_digest: "base_url: https://freellm.example/v1", actionable: true, risk: "leaves-box" }];
      const was = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/approvals" ? Promise.resolve(card) : was(path, init)));
      const shown: Element[] = [];
      Element.prototype.scrollIntoView = function (this: Element) { shown.push(this); };
      try {
        await toModel();
        const drawn = await screen.findByTestId("approval-card");
        expect(shown.some((el) => el.contains(drawn) && el.contains(screen.getByTestId("address-waits"))), "the card and its line are brought into view").toBe(true);
      } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
      expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
      await next("Skip for now"); await next("Continue with nothing");
      expect(await screen.findByRole("heading", { name: /^Almost ready, robin\./ })).toBeTruthy();
      expect(screen.queryByRole("heading", { name: /^Ready/ })).toBeNull();
      expect(screen.getByTestId("model-waits").textContent).toContain("FreeLLMAPI waits for you to allow its address.");
      fireEvent.click(screen.getByRole("button", { name: "Go to its card" }));
      await onStep(3);
      expect(await screen.findByTestId("approval-card")).toBeTruthy();
    });

  const waitingCard = [{ id: 41, trace_id: "provider-endpoint:freellmapi", rule: "PROVIDER:endpoint", tool: "providers", reason: "let freellmapi answer at freellm.example", requested_at: 1_790_000_000_000,
    input_digest: "base_url: https://freellm.example/v1", actionable: true, risk: "leaves-box" }];
  const reloaded = () => render(<MemoryRouter initialEntries={["/welcome?step=5"]}><Routes><Route path="/welcome" element={<Welcome />} /><Route path="*" element={<Where />} /></Routes></MemoryRouter>);

  it("on a reload at the last step, says Ready only once the providers and the cards are read, not when the settings are first", async () => {
    chainNow = ["freellmapi/auto"];
    const was = mocks.api.getMockImplementation()!;
    let late: (v: unknown) => void = () => undefined;
    const slow = new Promise((resolve) => { late = resolve; });
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/providers" ? slow : path === "/approvals" ? Promise.resolve(waitingCard) : was(path, init)));
    reloaded();
    expect(await screen.findByTestId("model-unchecked")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /^Ready/ })).toBeNull();
    expect(screen.queryByRole("list", { name: "things to try" })).toBeNull();
    late({ providers: PROVIDERS });
    expect(await screen.findByTestId("model-waits")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /^Ready/ })).toBeNull();
  });

  it("on a reload at the last step, a failed read of the cards is said, never Ready, and Try again reads it again", async () => {
    chainNow = ["ollama-local/qwen2.5:7b-instruct"];
    const was = mocks.api.getMockImplementation()!;
    let broken = true;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/approvals" ? (broken ? Promise.reject(new Error("no cards")) : Promise.resolve([])) : was(path, init)));
    reloaded();
    expect((await screen.findByTestId("model-unchecked")).textContent).toContain("Could not check that your model can answer.");
    expect(screen.queryByRole("heading", { name: /^Ready/ })).toBeNull();
    expect(screen.queryByRole("list", { name: "things to try" })).toBeNull();
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: /^Ready, robin\./ })).toBeTruthy();
    expect(screen.queryByTestId("model-unchecked")).toBeNull();
  });

  it("after a reload, while the card waits, draws the card and says the next step again, and takes both off when the address is denied", async () => {
    let card: unknown[] = [{ id: 41, trace_id: "provider-endpoint:freellmapi", rule: "PROVIDER:endpoint", tool: "providers", reason: "let freellmapi answer at freellm.example", requested_at: 1_790_000_000_000,
      input_digest: "base_url: https://freellm.example/v1", actionable: true, risk: "leaves-box" }];
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => {
      if (path === "/approvals/41/decide") { card = []; return Promise.resolve({ id: 41, decision: "denied", resumed: false, status: "denied" }); }
      return path === "/approvals" ? Promise.resolve(card) : was(path, init);
    });
    await toModel();
    expect(await screen.findByTestId("approval-card")).toBeTruthy();
    expect((screen.getByRole("radio", { name: /FreeLLMAPI/ })).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByTestId("address-waits").textContent).toBe(NEXT_STEP);
    fireEvent.click(within(screen.getByTestId("approval-card")).getByRole("button", { name: /^Don't allow/ }));
    await waitFor(() => expect(screen.queryByTestId("address-waits")).toBeNull(), { timeout: 8000 });
  }, 12000);

  it("lists the models by itself once the address's card is approved and the provider answers", async () => {
    let state = "needs-endpoint";
    let card: unknown[] = [];
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => {
      if (path === "/approvals") return Promise.resolve(card);
      if (path === "/providers") return Promise.resolve({ providers: PROVIDERS.map((p) => (p.slug === "freellmapi" ? { ...p, state, has_key: true } : p)) });
      return was(path, init);
    });
    enrol = () => {
      card = [{ id: 9, trace_id: "provider-endpoint:freellmapi", rule: "PROVIDER:endpoint", tool: "providers", reason: "let freellmapi answer at freellm.example", requested_at: 1_790_000_000_000,
        input_digest: "base_url: https://freellm.example/v1", actionable: true, risk: "leaves-box" }];
      return Promise.resolve({ approval: 9, note: "waiting in Approvals" });
    };
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /FreeLLMAPI/ }));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://freellm.example/v1" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-synthetic-0003" } });
    await press("Connect");
    await screen.findByTestId("approval-card");
    const listings = () => mocks.api.mock.calls.filter(([p]) => p === "/providers/freellmapi/models").length;
    expect(listings(), "nothing to list while the address waits on its card").toBe(0);
    /* The owner approves the address on the card: it is admitted, the card is gone and the provider is ready, and its models are asked for without another press. */
    const approve = screen.getByTestId("approval-card");
    state = "ready";
    card = [];
    mocks.api.mockImplementation((path: string, init?: unknown) => {
      if (path === "/approvals") return Promise.resolve(card);
      if (path === "/approvals/9/decide") return Promise.resolve({ id: 9, decision: "approved", resumed: false, status: "ok" });
      if (path === "/providers") return Promise.resolve({ providers: PROVIDERS.map((p) => (p.slug === "freellmapi" ? { ...p, state, has_key: true } : p)) });
      return was(path, init);
    });
    fireEvent.click(within(approve).getByRole("button", { name: /^Allow/ }));
    expect(await screen.findByLabelText("Model")).toBeTruthy();
    expect(listings(), "asked once, by the step, with no second press").toBe(1);
  });

  /* An endpoint that was approved already: ready before and after, so only its card going says its new address or declaration is in force. */
  const approvedEndpoint = (granted: { base_url: string; free: boolean }, id: number) => {
    const live = { base_url: "https://old.example/v1", granted };
    let card: unknown[] = [];
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => {
      if (path === "/approvals") return Promise.resolve(card);
      if (path === "/providers") return Promise.resolve({ providers: [...PROVIDERS.filter((p) => p.slug !== "custom"),
        { slug: "custom", name: "Custom endpoint", group: "custom", on_machine: false, needs_key: false, state: "ready", ...live }] });
      return was(path, init);
    });
    const file = (to: string) => { card = [{ id, trace_id: "provider-endpoint:custom", rule: "PROVIDER:endpoint", tool: "providers", reason: `let custom answer at ${to}`, requested_at: 1_790_000_000_000,
      input_digest: `base_url: ${to}`, actionable: true, risk: "leaves-box" }]; };
    const approve = (base_url: string, free: boolean) => { card = []; live.base_url = base_url; live.granted = { base_url, free }; };
    return { file, approve, id, listings: () => mocks.api.mock.calls.filter(([p]) => p === "/providers/custom/models").length };
  };

  it("does not read the providers or list the models until the approval's own answer comes back, however early the tap is posted", async () => {
    let state = "needs-endpoint";
    let card: unknown[] = [];
    let answer: (v: unknown) => void = () => undefined;
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => {
      if (path === "/approvals") return Promise.resolve(card);
      if (path === "/providers") return Promise.resolve({ providers: PROVIDERS.map((p) => (p.slug === "freellmapi" ? { ...p, state, has_key: true } : p)) });
      return was(path, init);
    });
    enrol = () => {
      card = [{ id: 31, trace_id: "provider-endpoint:freellmapi", rule: "PROVIDER:endpoint", tool: "providers", reason: "let freellmapi answer at freellm.example", requested_at: 1_790_000_000_000,
        input_digest: "base_url: https://freellm.example/v1", actionable: true, risk: "leaves-box" }];
      return Promise.resolve({ approval: 31, note: "waiting in Approvals" });
    };
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /FreeLLMAPI/ }));
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://freellm.example/v1" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-synthetic-0003" } });
    await press("Connect");
    const approve = await screen.findByTestId("approval-card");
    const reads = () => mocks.api.mock.calls.filter(([p]) => p === "/providers").length;
    const listings = () => mocks.api.mock.calls.filter(([p]) => p === "/providers/freellmapi/models").length;
    /* The server has the approval, the page does not know yet: the decide's POST is out and its answer is slow. */
    mocks.api.mockImplementation((path: string, init?: unknown) => {
      if (path === "/approvals/31/decide") return new Promise((resolve) => { answer = resolve; });
      if (path === "/approvals") return Promise.resolve(card);
      if (path === "/providers") return Promise.resolve({ providers: PROVIDERS.map((p) => (p.slug === "freellmapi" ? { ...p, state, has_key: true } : p)) });
      return was(path, init);
    });
    const before = reads();
    fireEvent.click(within(approve).getByRole("button", { name: /^Allow/ }));
    await waitFor(() => expect(calls("POST", "/approvals/31/decide").length).toBe(1));
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
    expect(reads(), "the providers are not read while the approval's answer is out").toBe(before);
    expect(listings()).toBe(0);
    state = "ready";
    card = [];
    await act(async () => { answer({ id: 31, decision: "approved", resumed: false, status: "ok" }); });
    expect(await screen.findByLabelText("Model")).toBeTruthy();
    expect(reads(), "read once the answer came").toBeGreaterThan(before);
    expect(listings()).toBe(1);
  });

  it("lists the models of an endpoint that stays ready when its new address is approved, and not while the card waits", async () => {
    const grant = approvedEndpoint({ base_url: "https://old.example/v1", free: false }, 32);
    enrol = () => { grant.file("new.example"); return Promise.resolve({ approval: 32, note: "waiting in Approvals" }); };
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    await screen.findByLabelText("Model");
    expect(grant.listings(), "asked once, when it was picked").toBe(1);
    fireEvent.change(screen.getByLabelText("Address"), { target: { value: "https://new.example/v1" } });
    await press("Connect");
    const card = await screen.findByTestId("approval-card");
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
    expect(grant.listings(), "nothing new to list while the new address waits on its card").toBe(1);
    mocks.api.mockImplementation(((was) => (path: string, init?: unknown) => (path === "/approvals/32/decide" ? Promise.resolve({ id: 32, decision: "approved", resumed: false, status: "ok" }) : was(path, init)))(mocks.api.getMockImplementation()!));
    grant.approve("https://new.example/v1", false);
    fireEvent.click(within(card).getByRole("button", { name: /^Allow/ }));
    await waitFor(() => expect(grant.listings(), "approved: its models are asked for, though its state never changed").toBe(2));
    await waitFor(() => expect(screen.queryByTestId("approval-card")).toBeNull());
  });

  it("starts Free as the approved address was declared, so an approved free endpoint is not shown as billing and the ceiling is not said over it", async () => {
    approvedEndpoint({ base_url: "https://old.example/v1", free: true }, 33);
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    expect((await screen.findByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(true);
    expect(screen.queryByTestId("spend-ceiling")).toBeNull();
    expect(await screen.findByRole("button", { name: "Send a test message" }), "the declaration it was approved with is nothing new to send").toBeTruthy();
    expect(calls("POST", "/providers/custom/enrol")).toHaveLength(0);
  });

  it("sends the address in force with the new Free tick, through a card, when only the tick changed on an approved endpoint", async () => {
    const grant = approvedEndpoint({ base_url: "https://old.example/v1", free: false }, 34);
    enrol = () => { grant.file("old.example"); return Promise.resolve({ approval: 34, note: "waiting in Approvals" }); };
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    await screen.findByRole("button", { name: "Send a test message" });
    expect((screen.getByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByLabelText(/free — it costs nothing per call/));
    expect(screen.queryByRole("button", { name: "Send a test message" }), "the old declaration is not tested as if it stood").toBeNull();
    await press("Connect");
    await screen.findByTestId("approval-card");
    expect(calls("POST", "/providers/custom/enrol")).toHaveLength(1);
    expect(calls("POST", "/providers/custom/enrol")[0]![1].body).toEqual({ base_url: "https://old.example/v1", free: true });
    expect(screen.getByLabelText(/free — it costs nothing per call/), "the tick stays as asked while its card waits").toHaveProperty("checked", true);
    /* Approved: the grant says free, and its models are listed. */
    mocks.api.mockImplementation(((was) => (path: string, init?: unknown) => (path === "/approvals/34/decide" ? Promise.resolve({ id: 34, decision: "approved", resumed: false, status: "ok" }) : was(path, init)))(mocks.api.getMockImplementation()!));
    grant.approve("https://old.example/v1", true);
    fireEvent.click(within(screen.getByTestId("approval-card")).getByRole("button", { name: /^Allow/ }));
    await waitFor(() => expect(grant.listings()).toBe(2));
    expect(await screen.findByRole("button", { name: "Send a test message" })).toBeTruthy();
  });

  it("says the daily ceiling before a model that bills you is saved, and says nothing of it for a model on this machine", async () => {
    await toModel();
    expect(screen.queryByTestId("spend-ceiling")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: /Anthropic/ }));
    expect(screen.getByTestId("spend-ceiling").textContent).toBe(spendWords(5));
    expect(spendWords(5)).toBe("A model that bills you stops at $5 a day. You can change that in Activity, under Usage, once setup is done.");
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    expect(screen.queryByTestId("spend-ceiling")).toBeNull();
  });

  it("an endpoint ticked as free costs nothing, so it says no ceiling; unticked, it may bill", async () => {
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /FreeLLMAPI/ }));
    expect(screen.getByTestId("spend-ceiling")).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/free — it costs nothing per call/));
    expect(screen.queryByTestId("spend-ceiling")).toBeNull();
  });

  it("starts Free ticked where the address was approved as free, as Models does, and unticked on the rest", async () => {
    const was = mocks.api.getMockImplementation()!;
    const freeAt = { base_url: "https://freellm.example:3001/v1", free: true };
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/providers" ? Promise.resolve({ providers:
      PROVIDERS.map((p) => (p.slug === "freellmapi" ? { ...p, base_url: freeAt.base_url, granted: freeAt } : p)) }) : was(path, init)));
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /FreeLLMAPI/ }));
    expect((screen.getByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: /Custom endpoint/ }));
    expect((screen.getByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(false);
  });

  it("offers the endpoints you run after the rows these steps can finish", async () => {
    await toModel();
    const names = within(screen.getByRole("radiogroup", { name: "Model provider" })).getAllByRole("radio").map((r) => r.querySelector("b")!.textContent);
    expect(names).toEqual(["Ollama", "Anthropic", "FreeLLMAPI", "Custom endpoint"]);
  });

  it("changing your mind replaces the model these steps set; it does not leave it behind as a fallback", async () => {
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    await press("Send a test message");
    await screen.findByTestId("test-reply");
    expect(chainNow).toEqual(["ollama-local/qwen2.5:7b-instruct"]);
    fireEvent.change(screen.getByLabelText("Model"), { target: { value: "llama3.2:3b" } });
    await press("Send a test message");
    await waitFor(() => expect(screen.getByTestId("test-reply").textContent).toContain("llama3.2:3b answered"));
    expect(chainNow).toEqual(["ollama-local/llama3.2:3b"]);
  });

  it("re-testing the owner's first model keeps their chain, and testing another replaces only the first: [x, z] then x then y saves [y, z]", async () => {
    chainNow = ["ollama-local/qwen2.5:7b-instruct", "anthropic/claude-haiku"];
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => {
      if (path === "/providers") return Promise.resolve({ providers: [...PROVIDERS, { slug: "openai", name: "OpenAI — your own API key", group: "cloud", needs_key: true, has_key: true, state: "ready" }] });
      if (path === "/providers/openai/models") return Promise.resolve({ models: [{ id: "gpt-y" }] });
      return was(path, init);
    });
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    expect((await screen.findByLabelText("Model") as HTMLSelectElement).value).toBe("qwen2.5:7b-instruct");
    await press("Send a test message");
    await screen.findByTestId("test-reply");
    expect(chainNow).toEqual(["ollama-local/qwen2.5:7b-instruct", "anthropic/claude-haiku"]);
    fireEvent.click(screen.getByRole("radio", { name: /^OpenAI/ }));
    await screen.findByRole("button", { name: "Send a test message" });
    await press("Send a test message");
    await waitFor(() => expect(screen.getByTestId("test-reply").textContent).toContain("gpt-y answered"));
    expect(chainNow).toEqual(["openai/gpt-y", "anthropic/claude-haiku"]);
  });

  it("a model these steps set is still replaced after a reload mid-step", async () => {
    const first = open();
    await next(); await next();
    fireEvent.click(await screen.findByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    await press("Send a test message");
    await screen.findByTestId("test-reply");
    expect(chainNow).toEqual(["ollama-local/qwen2.5:7b-instruct"]);
    first.unmount();
    open();
    fireEvent.click(await screen.findByRole("radio", { name: /Ollama/ }));
    fireEvent.change(await screen.findByLabelText("Model"), { target: { value: "llama3.2:3b" } });
    await press("Send a test message");
    await waitFor(() => expect(screen.getByTestId("test-reply").textContent).toContain("llama3.2:3b answered"));
    expect(chainNow).toEqual(["ollama-local/llama3.2:3b"]);
  });

  it("opening the app again mid-way goes on from the step reached, and finishing forgets it", async () => {
    const first = open();
    await next();
    await next();
    await screen.findByRole("heading", { name: "Choose a model" });
    first.unmount();
    open();
    expect(await screen.findByRole("heading", { name: "Choose a model" })).toBeTruthy();
    expect(screen.getByText("Step 3 of 5")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    await onStep(2);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    await onStep(1);
    fireEvent.click(screen.getByRole("button", { name: "Skip" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/today"));
    expect(window.localStorage.getItem("openassist.welcome.step")).toBeNull();
  });

  it("the step's button row sticks to the bottom at every width, so Send a test message stays in view under a listed model", async () => {
    await toModel();
    fireEvent.click(screen.getByRole("radio", { name: /Ollama/ }));
    await screen.findByLabelText("Model");
    const foot = screen.getByTestId("steps-foot");
    expect(foot.className.split(/\s+/)).toEqual(expect.arrayContaining(["sticky", "bottom-0"]));
    expect(within(foot).getByRole("button", { name: "Send a test message" })).toBeTruthy();
  });

  it("a reload keeps the step", async () => {
    render(<MemoryRouter initialEntries={["/welcome?step=3"]}><Routes><Route path="/welcome" element={<Welcome />} /></Routes></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "Choose a model" })).toBeTruthy();
    expect(screen.getByText("Step 3 of 5")).toBeTruthy();
  });
});

describe("the connectors", () => {
  const toPlugins = async () => { open(); await next(); await next(); await next(); await screen.findByRole("heading", { name: "Connect something, or nothing" }); };

  it("lists the checked connectors that are not installed, with their tier, and starts with nothing connected", async () => {
    await toPlugins();
    const group = within(screen.getByRole("group", { name: "Connectors to connect" }));
    expect(group.getAllByRole("checkbox").map((c) => c.textContent)).toEqual([
      expect.stringContaining("Filesystem"), expect.stringContaining("GitHub"), expect.stringContaining("Start with nothing connected")]);
    expect(group.queryByText("Google Workspace")).toBeNull();
    expect(group.getByRole("checkbox", { name: /Start with nothing/ }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("button", { name: "Continue with nothing" })).toBeTruthy();
    expect(screen.getByText(/Each one asks you first\. You see what it can reach, and it starts read-only\./)).toBeTruthy();
  });

  it("starts nothing until the button, then one install for each pick, and says how many cards wait", async () => {
    await toPlugins();
    fireEvent.click(screen.getByRole("checkbox", { name: /Filesystem/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /GitHub/ }));
    expect(calls("POST", "/plugins/install").length).toBe(0);
    await next("Set up 2 connectors");
    expect(await screen.findByRole("heading", { name: /ready, robin\./i })).toBeTruthy();
    expect(calls("POST", "/plugins/install").map(([, init]) => init.body)).toEqual([{ source: "checked:filesystem" }, { source: "checked:github" }]);
    /* the card is filed once the image is pulled and checked, which can be after this step is drawn, so it says what each will do, not that a card waits. */
    expect(screen.getByText(/2 connectors will ask for your OK in Connectors before they are installed\./)).toBeTruthy();
  });

  it("names a connector that did not start and still starts the others", async () => {
    install = ({ source }) => (source === "checked:filesystem" ? Promise.reject(new ApiError(502, "could not pull it", "pull_failed")) : Promise.resolve({ job: "j2" }));
    await toPlugins();
    fireEvent.click(screen.getByRole("checkbox", { name: /Filesystem/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /GitHub/ }));
    await next("Set up 2 connectors");
    expect((await screen.findByRole("alert")).textContent).toBe("Filesystem did not start: could not pull it");
    expect(screen.getByText(/1 connector will ask for your OK in Connectors before it is installed/)).toBeTruthy();
  });

  it("picking nothing again after a pick clears the picks", async () => {
    await toPlugins();
    fireEvent.click(screen.getByRole("checkbox", { name: /Filesystem/ }));
    expect(screen.getByRole("button", { name: "Set up 1 connector" })).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: /Start with nothing/ }));
    expect(screen.getByRole("button", { name: "Continue with nothing" })).toBeTruthy();
  });
});

describe("leaving", () => {
  it("Skip writes setup done and opens Today", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Skip" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/today"));
    expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "setup.state": "done" } }]);
  });

  it("with no chat model, the last step says so plainly and links to Models instead of saying Ready", async () => {
    open();
    await next(); await next(); await next("Skip for now"); await next("Continue with nothing");
    expect(await screen.findByRole("heading", { name: /^Almost ready, robin\./ })).toBeTruthy();
    expect(screen.getByTestId("no-model-set").textContent).toContain("No chat model is set yet.");
    expect(screen.queryByRole("list", { name: "things to try" })).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "Choose a model in Models" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/models"));
    expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "setup.preset": "custom" } }, { values: { "setup.state": "done" } }]);
  });

  it("with a chat model, a starter question opens a chat that sends it", async () => {
    chainNow = ["ollama-local/qwen2.5:7b-instruct"];
    open();
    await next(); await next(); await next("Continue"); await next("Continue with nothing");
    fireEvent.click(await screen.findByRole("button", { name: "Remember that I set up OpenAssist today" }));
    await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/chat"));
    expect(JSON.parse(screen.getByTestId("carried").textContent!)).toEqual({ send: "Remember that I set up OpenAssist today" });
    expect(calls("PUT", "/settings").map(([, init]) => init.body)).toEqual([{ values: { "setup.preset": "custom" } }, { values: { "setup.state": "done" } }]);
  });

  it("says what the default mode, Accept edits, runs without asking and what it asks about, and Manual in the words the sentinel test proves", async () => {
    chainNow = ["ollama-local/qwen2.5:7b-instruct"];
    open();
    await next(); await next(); await next("Continue"); await next("Continue with nothing");
    const line = (await screen.findByTestId("asks-line")).textContent!;
    expect(line).toBe(modeWords("accept_edits"));
    expect(line).toMatch(/^New chats start in Accept edits mode: .*asks before deletes, scripts and anything that leaves this machine\. You can change the mode in any chat\.$/);
    expect(modeWords("manual")).toBe("New chats start in Manual mode: it asks before every edit and command; read-only commands run. Anything that leaves this machine still asks. You can change the mode in any chat.");
    expect(modeWords("act"), "a retired word reads as Manual, as the server reads it").toBe(modeWords("manual"));
    expect(document.body.textContent).not.toContain("It asks before anything writes");
  });

  it("with a model on this computer, the last step says before the first question that its first answer can be slow; with a cloud model it does not", async () => {
    chainNow = ["ollama-local/qwen2.5:7b-instruct"];
    const first = open();
    await next(); await next(); await next("Continue"); await next("Continue with nothing");
    expect((await screen.findByText(/answers it\./)).textContent).toContain("A model on this computer can take half a minute or more to start its first answer.");
    first.unmount();
    window.localStorage.clear();
    chainNow = ["anthropic/claude-haiku"];
    open();
    await next(); await next(); await next("Continue"); await next("Continue with nothing");
    expect((await screen.findByText(/answers it\./)).textContent).not.toContain("half a minute");
  });

  it("stays on the step, and says so, when the steps could not be marked done", async () => {
    put = () => Promise.reject(new ApiError(500, "the store failed", "boom"));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Skip" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Not finished: the store failed");
    expect(screen.getByRole("heading", { name: "What will you use it for?" })).toBeTruthy();
  });
});

describe("a use case in the connectors step", () => {
  const through = async (id: RegExp) => {
    open();
    fireEvent.click(await screen.findByRole("radio", { name: id }));
    await next(); await next(); await next();
    await screen.findByRole("heading", { name: "Connect something, or nothing" });
  };

  it("names the use case and ticks the connectors it suggests that the checked list holds and the owner does not", async () => {
    await through(/^Work/);
    expect(screen.getByText(/^Work suggests these\. Chat, memory and web search work without any\./)).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: /GitHub/ }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("checkbox", { name: /Filesystem/ }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("checkbox", { name: /Start with nothing/ }).getAttribute("aria-checked")).toBe("false");
    expect(screen.getByRole("button", { name: "Set up 2 connectors" })).toBeTruthy();
  });

  it("asks for the spaces not held, starts a card for each and for each connector, and installs nothing itself", async () => {
    await through(/^Work/);
    await next("Set up 2 connectors");
    expect(await screen.findByRole("heading", { name: /ready, robin\./i })).toBeTruthy();
    expect(calls("POST", "/spaces/presets/").map(([p]) => p)).toEqual(["/spaces/presets/work"]);
    /* The space is asked for first; My Mac is held already, so it is not started again. */
    expect(calls("POST", "/plugins/install").map(([, init]) => init.body)).toEqual([{ source: "checked:work" }, { source: "checked:github" }, { source: "checked:filesystem" }]);
    /* One short line each: where the space's card is (Approvals), and what the connectors will do. */
    expect(screen.getByText("Work will be set up once you approve it in Approvals.")).toBeTruthy();
    expect(screen.getByText("2 connectors will ask for your OK in Connectors before they are installed.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/its card|their cards/);
  });

  it("Personal ticks no connector and does not say it suggests any: its mail and calendar wait on an account the owner may not have", async () => {
    await through(/^Personal/);
    expect(screen.queryByText(/suggests these/)).toBeNull();
    expect(screen.getByText(/^Chat, memory and web search work without any\./)).toBeTruthy();
    for (const box of within(screen.getByRole("group", { name: "Connectors to connect" })).getAllByRole("checkbox")) {
      if (!/Start with nothing/.test(box.textContent ?? "")) expect(box.getAttribute("aria-checked")).toBe("false");
    }
  });

  it("with the connectors unticked still starts the spaces, and the button says it is not nothing", async () => {
    await through(/^Personal/);
    expect(screen.getByRole("button", { name: "Continue" })).toBeTruthy();
    await next();
    expect(await screen.findByRole("heading", { name: /ready, robin\./i })).toBeTruthy();
    expect(calls("POST", "/plugins/install").map(([, init]) => init.body)).toEqual([{ source: "checked:personal" }]);
    expect(screen.getByText("Personal will be set up once you approve it in Approvals.")).toBeTruthy();
    expect(screen.getByText("Google Workspace is connected.")).toBeTruthy();
  });

  it("Start empty asks for nothing and says nothing is connected", async () => {
    open();
    await next(); await next(); await next();
    await next("Continue with nothing");
    expect(await screen.findByText(/Google Workspace is connected\./), "a connector the owner already has is not 'nothing connected'").toBeTruthy();
    expect(screen.queryByText(/Nothing connected yet/)).toBeNull();
    expect(calls("POST", "/plugins/install").length).toBe(0);
  });

  it("says Nothing connected yet only when the owner holds nothing", async () => {
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/plugins/checked" ? Promise.resolve(CHECKED.map((e) => ({ ...e, installed: false }))) : was(path, init)));
    open();
    await next(); await next(); await next();
    await next("Continue with nothing");
    expect(await screen.findByText(/Nothing connected yet\./)).toBeTruthy();
  });

  it("lists the use case's own connector first when the owner already holds it, drawn as Connected and not tickable, and does not say it suggests what is missing", async () => {
    const was = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: unknown) => (path === "/plugins/checked" ? Promise.resolve(CHECKED.map((e) => (e.name === "filesystem" ? { ...e, installed: true } : e))) : was(path, init)));
    open();
    fireEvent.click(await screen.findByRole("radio", { name: /^Documents/ }));
    await next(); await next(); await next();
    const group = await screen.findByRole("group", { name: "Connectors to connect" });
    const rows = within(group).getAllByRole("checkbox");
    expect(rows[0]!.textContent).toContain("Filesystem");
    expect(rows[0]!.textContent).toContain("Connected");
    expect(rows[0]!.getAttribute("aria-disabled")).toBe("true");
    expect(rows[0]!.getAttribute("aria-checked")).toBe("true");
    expect(within(group).getByRole("checkbox", { name: /GitHub/ }).getAttribute("aria-checked"), "what the use case does not suggest is not ticked").toBe("false");
    expect(within(group).getByRole("checkbox", { name: /Add nothing else/ })).toBeTruthy();
    fireEvent.click(rows[0]!);
    expect(rows[0]!.getAttribute("aria-checked"), "a held connector is not toggled off").toBe("true");
  });

  it("names a space that did not start and still starts the connectors", async () => {
    choose = () => Promise.reject(new ApiError(503, "the spaces could not be read", "spaces_unreadable"));
    await through(/^Work/);
    await next("Set up 2 connectors");
    expect((await screen.findByRole("alert")).textContent).toBe("Work did not start: the spaces could not be read");
    expect(calls("POST", "/plugins/install").map(([, init]) => init.body)).toEqual([{ source: "checked:github" }, { source: "checked:filesystem" }]);
  });

  it("changing the use case on Back drops the ticks the old one made", async () => {
    await through(/^Work/);
    await back(); await back(); await back();
    fireEvent.click(await screen.findByRole("radio", { name: /Start empty/ }));
    await next(); await next(); await next();
    expect((await screen.findByRole("checkbox", { name: /Start with nothing/ })).getAttribute("aria-checked")).toBe("true");
  });
});

describe("the homelab pack", () => {
  /* The pack's plugins need services on your own network: never listed or ticked here unless the use case names them, and its use case is behind one link. */
  const PACKED = [...CHECKED, { name: "proxmox", title: "Proxmox", tier: "low", installed: false, blurb: "Needs setup: add your address.", pack: "homelab" }];
  const WITH_PACK = PRESETS.map((p) => (p.id === "homelab" ? { ...p, pack: "homelab" } : { ...p, pack: null }));
  const answer = (path: string, init?: { method?: string }) => {
    if (path === "/plugins/checked") return Promise.resolve(PACKED);
    if (path === "/spaces/presets" && !init?.method) return Promise.resolve(WITH_PACK);
    return undefined;
  };
  beforeEach(() => {
    const real = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => answer(path, init) ?? real(path, init));
  });

  it("hides the homelab use case behind one link that says what it needs", async () => {
    open();
    const group = within(await screen.findByRole("radiogroup", { name: "Use case" }));
    await waitFor(() => expect(group.getAllByRole("radio").map((r) => r.querySelector("h3")?.textContent)).toEqual(["Documents", "Work", "Personal", "Start empty"]));
    expect(screen.getByText(/needs services on your own network/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show the Homelab pack" }));
    expect(group.getAllByRole("radio").map((r) => r.querySelector("h3")?.textContent)).toContain("Homelab");
  });

  it("never lists a pack connector for a use case that does not name it, and never ticks one", async () => {
    open();
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: "Use case" })).getByRole("radio", { name: /Personal/ }));
    await next();
    await screen.findByRole("heading", { name: "How chatty should it be?" });
    await next();
    await screen.findByRole("heading", { name: "Choose a model" });
    await next();
    const group = within(await screen.findByRole("group", { name: "Connectors to connect" }, { timeout: 5000 }));
    expect(group.queryByText("Proxmox")).toBeNull();
    expect(group.getAllByRole("checkbox").filter((c) => c.getAttribute("aria-checked") === "true").map((c) => c.textContent)).toEqual([expect.stringContaining("Start with nothing")]);
  });
});
