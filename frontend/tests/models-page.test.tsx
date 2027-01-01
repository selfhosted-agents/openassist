/* The Models door (`/models`): providers by key or local endpoint with the models each one lists,
 * the three roles from `GET /models/roles`, and the day's spend against its cap. Every fetch has
 * its loading, empty and failed state; every write goes through the one route its lever has
 * (`PUT /settings`, `POST /providers/{slug}/enrol`, `DELETE /providers/{slug}`). */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Models from "../src/surfaces/models/Models";
import { ChainRow } from "../src/kernel/ui/ChainRow";
import type { Setting } from "../src/surfaces/settings/parts";
import { JOBS, JobRow } from "../src/surfaces/models/JobRow";
import type { Provider } from "../src/surfaces/models/parts";
import { ChosenNotes, RoleTable } from "../src/surfaces/models/RoleTable";
import { windowWords } from "../src/kernel/lib/words";
import { ProviderSheet } from "../src/surfaces/models/ProviderSheet";
import { EmbedderRow, type EmbedderHealth } from "../src/surfaces/models/EmbedderRow";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const MODELS = ["custom/stub-large", "custom/stub-small", "ollama-local/qwen3.8"];

function lever(key: string, over: Record<string, unknown>) {
  return { key, label: key, help: `${key} help`, kind: "enum", unit: "", choices: MODELS,
           minimum: null, maximum: null, value: "", source: "set", ...over };
}

type World = {
  chain: string[]; reader: string; choices: string[]; spent: number; cap: number;
  listing: () => Promise<unknown>; providers: unknown[]; cards: unknown[]; enrol: unknown;
  /** How long each chain member usually takes to say its first word, in ms, as `GET /models/chain` serves it. */
  typical?: Record<string, number | null>;
};

/** The card a custom endpoint files: it belongs to no run, and its trace names the provider it would admit. */
const HOST_CARD = { id: 9, trace_id: "provider-endpoint:custom", rule: "PROVIDER:endpoint", tool: "providers", reason: "let custom answer at stub.example",
  requested_at: 1_790_000_000_000, input_digest: "base_url: https://stub.example/v1", actionable: true, risk: "leaves-box" };

const READER_HELP = "Reads each page the assistant fetches, so your chat model sees only its short answer. "
  + "Auto picks the cheapest cloud model you have enrolled, else the local model. "
  + "Auto reads with the local model qwen2.5:14b-instruct here.";

const CUSTOM = { slug: "custom", name: "Custom", group: "custom", base_url: "https://stub.example/v1",
                 needs_key: true, has_key: true, endpoint_source: "approved", on_machine: false,
                 state: "ready" };
const FREELLM = { slug: "freellmapi", name: "FreeLLMAPI (free models, one endpoint)", group: "custom", base_url: null,
                  needs_key: true, has_key: false, endpoint_source: null, on_machine: false, state: "needs-key" };
const ANTHROPIC = { slug: "anthropic", name: "Anthropic", group: "cloud",
                    base_url: "https://api.anthropic.com", needs_key: true, has_key: false,
                    endpoint_source: "shipped", on_machine: false, state: "needs-key" };

function world(over: Partial<World> = {}): World {
  return {
    chain: ["custom/stub-large"], reader: "auto", choices: MODELS, spent: 1.25, cap: 5,
    listing: () => Promise.resolve({ provider: "custom", base_url: "https://stub.example/v1",
                                     models: [{ id: "stub-large" }, { id: "stub-small" }] }),
    providers: [CUSTOM, ANTHROPIC, FREELLM], cards: [], enrol: { note: "stored" },
    ...over,
  };
}

function serve(w: World) {
  mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => {
    if (init?.method === "PUT" && path === "/settings") return Promise.resolve({ saved: {} });
    if (init?.method === "DELETE") return Promise.resolve({ note: "forgotten" });
    if (init?.method === "POST" && path.endsWith("/enrol")) return Promise.resolve(w.enrol);
    if (path === "/settings") {
      return Promise.resolve({ settings: [
        lever("models.chain", { kind: "list", value: w.chain, choices: w.choices, maximum: 8,
          help: "Who answers when you are the one asking, in order: the first that is not rate-limited or down answers. Scheduled tasks run on it too." }),
        lever("models.background", { kind: "list", value: [], choices: w.choices, maximum: 8,
          help: "Work you are not watching: light tasks, and the memory jobs that read your notes and chats. Empty means your chat models here." }),
        lever("models.utility", { value: "ollama-local/qwen3.8", choices: ["ollama-local/qwen3.8"] }),
        lever("models.summariser", { value: "chat/*", choices: ["chat/*", ...w.choices] }),
        lever("models.reader_class", { value: w.reader, choices: ["auto", "local", "chat", ...w.choices],
                                       help: READER_HELP }),
        lever("caps.metered_budget_usd_per_day", { kind: "float", value: w.cap, unit: " USD/day" }),
      ] });
    }
    if (path === "/models/roles") {
      return Promise.resolve([
        { role: "chat", key: "models.chain", value: w.chain, choices: w.choices, auto_means: "", editable: true },
        { role: "background", key: "models.background", value: [], choices: w.choices, auto_means: "your chat models", editable: true },
        { role: "reader", key: "models.reader_class", value: w.reader,
          choices: ["auto", "local", "chat", ...w.choices], auto_means: "", editable: true },
        { role: "utility", key: "models.utility", value: "ollama-local/qwen3.8",
          choices: w.choices, auto_means: "", editable: true },
        { role: "summariser", key: "models.summariser", value: "chat/*", choices: ["chat/*", ...w.choices], auto_means: "your chat model", editable: true },
      ]);
    }
    if (path === "/providers") return Promise.resolve({ providers: w.providers, groups: ["local", "cloud", "custom"] });
    if (path === "/providers/custom/models") return w.listing();
    if (path === "/models/chain") {
      return Promise.resolve({ chain: w.chain.map((model, i) => ({ model, available: true, answers_now: i === 0, typical_ms: w.typical?.[model] ?? null })),
                               answers_now: w.chain[0] ?? null });
    }
    if (path.startsWith("/ledger")) return Promise.resolve({ cost: w.spent });
    if (path === "/approvals") return Promise.resolve(w.cards);
    return Promise.resolve({});
  });
}

function open() {
  return render(<MemoryRouter initialEntries={["/models"]}><Models /></MemoryRouter>);
}

/* The jobs past the main model sit under "More model jobs", closed until opened. */
const unfold = async () => { fireEvent.click(await screen.findByRole("button", { name: /More model jobs/ })); };

/* The calls the OWNER made. The page's own refresh of what every provider serves (`POST /models/refresh`, once, when it opens) is not one of them. */
const calls = (method: string) => mocks.api.mock.calls.filter(([path, init]) => init?.method === method && path !== "/models/refresh");

beforeEach(() => {
  mocks.api.mockReset();
});

describe("opening the page", () => {
  it("asks every enrolled provider what it serves now, once, and reads the roles again, so a new key's models show without a button", async () => {
    serve(world());
    open();
    await screen.findByRole("list", { name: "providers" });
    const refreshes = () => mocks.api.mock.calls.filter(([path]) => path === "/models/refresh");
    await waitFor(() => expect(refreshes()).toEqual([["/models/refresh", { method: "POST" }]]));
    await waitFor(() => expect(mocks.api.mock.calls.filter(([path]) => path === "/models/roles").length).toBeGreaterThanOrEqual(2));
  });

  it("reads the embedder's health again after the refresh, as after a save, so its figures are the chosen model's", async () => {
    serve(world());
    open();
    const health = () => mocks.api.mock.calls.filter(([path]) => path === "/memory/embedder").length;
    await waitFor(() => expect(health()).toBe(2), { timeout: 2000 });
  });

  it("opens all the same when the refresh fails: the lists it had are read", async () => {
    serve(world());
    const served = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string }) => (
      path === "/models/refresh" ? Promise.reject(new Error("the router is down")) : served(path, init)));
    open();
    expect(await screen.findByRole("list", { name: "providers" })).toBeTruthy();
  });
});

describe("the other jobs", () => {
  it("lists the summariser beside the utility model, saying it is your chat model until the owner names one", async () => {
    serve(world());
    open();
    expect((await screen.findByTestId("summariser-model")).textContent).toBe("your chat model");
    expect(screen.getByTestId("utility-model").textContent).toBe("ollama-local/qwen3.8");
  });
});

describe("the page reader's list", () => {
  it("is the model menu: it offers only the models the router can serve, and has no Show unavailable and no dropdown of every id", async () => {
    serve(world());
    const served = mocks.api.getMockImplementation()!;
    const row = (id: string, extra: Record<string, unknown>) => ({ id, kind: "provider", provider: id.split("/")[0], label: id.split("/")[1], tags: [], ...extra });
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => (path === "/models" ? Promise.resolve({ data: [
      row("custom/stub-large", { available: true }), row("custom/stub-small", { available: false, unavailable_why: "the router holds no key for it" }),
      row("ollama-local/qwen3.8", { available: true, health: { available: false, reason: "dead (404)" } })] }) : served(path, init)));
    open();
    await unfold();
    const reader = within(await screen.findByRole("group", { name: "page reader" }));
    expect(reader.getAllByRole("button").map((b) => b.textContent)).toEqual(["Auto", "On this machine", "The chat model"]);
    expect(screen.queryByLabelText("page reader", { selector: "select" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Show unavailable/ })).toBeNull();
    fireEvent.click(screen.getByRole("combobox", { name: "model" }));
    const menu = within(await screen.findByRole("dialog", { name: "Choose a model" }));
    await waitFor(() => expect(menu.getAllByRole("option").map((o) => o.getAttribute("aria-label"))).toEqual(["Auto", "custom/stub-large"]));
  });
});

describe("the providers", () => {
  const providers = () => screen.findByRole("list", { name: "providers" });
  const ROW = "stub.example · key in the Vault · 2 models";
  const edit = async () => fireEvent.click(await screen.findByRole("button", { name: "Edit Custom" }));

  it("lists every provider the catalog offers, the connected one with its host and how many models it lists", async () => {
    serve(world());
    open();
    expect(await screen.findByText(ROW)).toBeTruthy();
    const list = within(await providers());
    expect(list.getAllByRole("listitem")).toHaveLength(3);
    const connected = list.getByText("Connected");
    expect(connected.className, "green, as the prototype draws Connected (`tag here`)").toMatch(/badge-here/);
    expect(connected.querySelector("svg"), "with the check").not.toBeNull();
    expect(connected.parentElement!.className, "and not on a phone, as the prototype's `hide-m`").toContain("max-nav:hidden");
    expect(list.getByText("FreeLLMAPI")).toBeTruthy();
    expect(list.getByText("Anthropic")).toBeTruthy();
    expect(list.getAllByText("Not set up")).toHaveLength(2);
    expect(list.getByRole("button", { name: "Set up Anthropic" })).toBeTruthy();
    expect(list.getByRole("button", { name: "Set up FreeLLMAPI" })).toBeTruthy();
    expect(mocks.api).toHaveBeenCalledWith("/providers/custom/models");
    // A provider that holds nothing is not asked what it lists.
    expect(mocks.api).not.toHaveBeenCalledWith("/providers/anthropic/models");
  });

  it("draws skeleton lines in its sheet while a provider is being asked", async () => {
    serve(world({ listing: () => new Promise(() => {}) }));
    open();
    await edit();
    expect(await screen.findByRole("dialog")).toBeTruthy();
    expect(document.querySelectorAll(".skeleton").length).toBeGreaterThanOrEqual(3);
  });

  it("says a provider lists nothing, and asks again on request", async () => {
    let listed = { models: [] as { id: string }[] };
    serve(world({ listing: () => Promise.resolve(listed) }));
    open();
    expect(await screen.findByText("This provider lists no models.")).toBeTruthy();
    listed = { models: [{ id: "stub-large" }] };
    fireEvent.click(screen.getByRole("button", { name: "Fetch again for custom" }));
    expect(await screen.findByText("stub.example · key in the Vault · 1 model")).toBeTruthy();
  });

  it("shows the provider's own sentence when the listing fails, with Fetch again and Forget in its sheet", async () => {
    serve(world({ listing: () => Promise.reject(new Error("401 from stub.example")) }));
    open();
    expect(await screen.findByText("401 from stub.example")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Fetch again for custom" })).toBeTruthy();
    await edit();
    expect(await screen.findByRole("button", { name: "Forget custom" })).toBeTruthy();
  });

  it("asks before it forgets, says what it drops, and sends nothing until confirmed", async () => {
    serve(world());
    open();
    await screen.findByText(ROW);
    await edit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget custom" }));
    expect(screen.getByText("Drops its key and its approved host.")).toBeTruthy();
    expect(calls("DELETE")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Keep custom" }));
    expect(screen.queryByText("Drops its key and its approved host.")).toBeNull();
    expect(calls("DELETE")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Forget custom" })).toBeTruthy();
  });

  it("forgets a provider through DELETE once confirmed, and reads the roles again", async () => {
    serve(world());
    open();
    await screen.findByText(ROW);
    await edit();
    const before = mocks.api.mock.calls.filter(([p]) => p === "/models/roles").length;
    fireEvent.click(await screen.findByRole("button", { name: "Forget custom" }));
    fireEvent.click(screen.getByRole("button", { name: "Forget custom" }));
    await waitFor(() => expect(calls("DELETE").map(([p]) => p)).toEqual(["/providers/custom"]));
    await waitFor(() =>
      expect(mocks.api.mock.calls.filter(([p]) => p === "/models/roles").length).toBeGreaterThan(before));
    expect(await screen.findByText("Forgot Custom.")).toBeTruthy();
  });

  it("names each provider's controls after the provider, so no two buttons read alike", async () => {
    serve(world({ providers: [CUSTOM, { ...CUSTOM, slug: "other", name: "Other" }] }));
    open();
    await screen.findByText(ROW);
    await screen.findByText("This provider lists no models.");
    const names = screen.getAllByRole("button").map((b) => b.getAttribute("aria-label") || b.textContent || "");
    expect(names.filter((n, i) => names.indexOf(n) !== i)).toEqual([]);
    expect(names).toContain("Edit Other");
  });

  it("lists a provider again once its host is approved, without being asked", async () => {
    const waiting = { ...CUSTOM, state: "needs-endpoint", endpoint_source: null };
    const w = world({ providers: [waiting], listing: () => Promise.reject(new Error("host not admitted")) });
    serve(w);
    open();
    expect(await screen.findByText("host not admitted")).toBeTruthy();
    // No card is waiting, so it does not say one is: the host is what it needs.
    expect(screen.getByText("Needs an approved host")).toBeTruthy();
    expect(screen.queryByText("Waiting for approval")).toBeNull();
    // The owner taps the host's card: the endpoint is approved and the provider answers.
    w.providers = [CUSTOM];
    w.listing = () => Promise.resolve({ models: [{ id: "stub-large" }, { id: "stub-small" }] });
    await edit();
    fireEvent.change(await screen.findByLabelText("base URL"), { target: { value: "https://stub.example/v1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(ROW)).toBeTruthy();
    expect(screen.queryByText("host not admitted")).toBeNull();
  });

  it("says Waiting for approval only while the host's card waits", async () => {
    const waiting = { ...CUSTOM, state: "needs-endpoint", endpoint_source: null };
    serve(world({ providers: [waiting], cards: [HOST_CARD], listing: () => Promise.reject(new Error("host not admitted")) }));
    open();
    expect(await screen.findByText("Waiting for approval")).toBeTruthy();
    expect(screen.queryByText("Needs an approved host")).toBeNull();
    expect(screen.queryByText("Connected")).toBeNull();
  });

  it("a keyed endpoint whose address card waits says it waits, never the guard's refusal in red", async () => {
    const waiting = { ...CUSTOM, state: "needs-endpoint", endpoint_source: null };
    const refusal = `the provider answered 403: {"detail":"'custom' has no endpoint. The catalog row leaves base_url null on purpose"}`;
    serve(world({ providers: [waiting], cards: [HOST_CARD], listing: () => Promise.reject(new Error(refusal)) }));
    open();
    expect(await screen.findByText("Waiting for your OK on its address card below. It lists its models once you allow it.")).toBeTruthy();
    expect(screen.queryByText(/has no endpoint|null on purpose|It refused the request/)).toBeNull();
  });

  it("says Waiting for approval, not Not set up, on a keyless provider whose host card waits", async () => {
    const ollama = { slug: "ollama-local", name: "Ollama", group: "local", base_url: "http://ollama.example:11434/v1", needs_key: false,
                     has_key: false, endpoint_source: null, on_machine: true, state: "needs-endpoint" };
    serve(world({ providers: [ollama], cards: [{ ...HOST_CARD, id: 10, trace_id: "provider-endpoint:ollama-local" }] }));
    open();
    expect(await screen.findByText("Waiting for approval")).toBeTruthy();
    expect(screen.queryByText("Not set up")).toBeNull();
    expect(screen.getByText("ollama.example:11434")).toBeTruthy();
  });

  it("does not call an approved host Connected while the provider still needs its key", async () => {
    // After a Forget of its key in the Vault the host stays approved and the catalog says it cannot answer.
    serve(world({ providers: [{ ...CUSTOM, has_key: false, state: "needs-key" }] }));
    open();
    expect(await screen.findByText("Needs a key")).toBeTruthy();
    expect(screen.queryByText("Connected")).toBeNull();
    await edit();
    expect(await screen.findByLabelText("API key")).toBeTruthy();
  });

  it("says the key was stored when a key-only edit of a custom endpoint files no card", async () => {
    serve(world({ enrol: { key_stored: true, note: "custom already answers at https://stub.example/v1; nothing to approve." } }));
    open();
    await screen.findByText(ROW);
    await edit();
    fireEvent.change(await screen.findByLabelText("API key"), { target: { value: "sk-synthetic-0002" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Key stored in the Vault\. custom already answers at https:\/\/stub\.example\/v1; nothing to approve\./)).toBeTruthy();
    expect(document.body.textContent).not.toContain("sk-synthetic-0002");
  });

  it("sets up a provider by its key, which goes to the vault and is said not to come back", async () => {
    serve(world());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Set up Anthropic" }));
    expect(await screen.findByText("goes to the vault; not shown again")).toBeTruthy();
    // The base URL is for a custom endpoint alone.
    expect(screen.queryByLabelText("base URL")).toBeNull();
    expect(screen.getByText("A cloud provider. Your prompts leave this machine.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-synthetic-0000" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(calls("POST")[0]).toEqual(["/providers/anthropic/enrol",
      { method: "POST", body: { key: "sk-synthetic-0000" } }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.body.textContent).not.toContain("sk-synthetic-0000");
  });

  it("sets up FreeLLMAPI as a custom endpoint: its base URL, its key, and whether it is free", async () => {
    serve(world());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Set up FreeLLMAPI" }));
    fireEvent.change(await screen.findByLabelText("base URL"), { target: { value: "http://freellm.home.arpa:3001/v1" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-synthetic-0001" } });
    fireEvent.click(screen.getByLabelText(/free — it costs nothing per call/));
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(calls("POST")[0]).toEqual(["/providers/freellmapi/enrol",
      { method: "POST", body: { base_url: "http://freellm.home.arpa:3001/v1", free: true, key: "sk-synthetic-0001" } }]);
  });
});

describe("the Free tick on an endpoint you run", () => {
  const SAVED = { ...FREELLM, base_url: "https://freellm.example:3001/v1", has_key: true, endpoint_source: "approved", state: "ready" };

  it("starts as the address was last approved: ticked for one approved as free, unticked for one approved as billing", async () => {
    serve(world({ providers: [{ ...SAVED, granted: { base_url: SAVED.base_url, free: true } }, ANTHROPIC] }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: /^(Set up|Edit|Change) FreeLLMAPI/ }));
    expect((await screen.findByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(true);
    cleanup();
    serve(world({ providers: [{ ...SAVED, granted: { base_url: SAVED.base_url, free: false } }, ANTHROPIC] }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: /^(Set up|Edit|Change) FreeLLMAPI/ }));
    expect((await screen.findByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(false);
  });

  it("leaves Free unticked on an endpoint never approved, which may be metered", async () => {
    serve(world());
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Set up FreeLLMAPI" }));
    expect((await screen.findByLabelText(/free — it costs nothing per call/) as HTMLInputElement).checked).toBe(false);
  });
});

describe("a provider that answers every try with an error", () => {
  it("is not Connected: the pill says Not answering with the status, and the listing's own failure is said beside it", async () => {
    const w = world({ providers: [{ ...CUSTOM, trouble: { reason: "failing (502)", said: "bad gateway" } }] });
    w.listing = () => Promise.reject(new Error("custom answered 502 when asked what it serves: the endpoint is failing, not your request."));
    serve(w);
    open();
    const pill = await screen.findByText("Not answering · 502");
    expect(pill.className).toMatch(/badge-signal|signal/);
    expect(screen.queryByText("Connected")).toBeNull();
    expect(await screen.findByText(/the endpoint is failing, not your request/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Fetch again for custom" })).toBeTruthy();
  });
});

describe("a provider whose endpoint refused the call", () => {
  const SHIM = "Host host.docker.internal is not allowed. Without an API key this server only answers to localhost";

  it("shows the endpoint's own message beside the status, says the endpoint refused this machine, and does not say Key refused", async () => {
    const w = world({ providers: [CUSTOM] });
    w.listing = () => Promise.reject(new Error(`the provider answered 403: {"detail":"${SHIM}"}`));
    serve(w);
    open();
    const pill = await screen.findByText("Endpoint refused this machine");
    expect(pill.className).toMatch(/badge-signal|signal/);
    const line = await screen.findByRole("alert");
    expect(line.textContent).toBe(`The endpoint refused this machine (403). It said: \u201c${SHIM}\u201d. If it only answers to localhost, give it an API key and paste it under Edit.`);
    expect(screen.queryByText(/Key refused/)).toBeNull();
    expect(screen.queryByText("Connected")).toBeNull();
  });

  it("shows the endpoint's message beside a refused key's status too, and keeps Key refused for the key", async () => {
    const w = world({ providers: [{ ...CUSTOM, last_auth: "refused" }] });
    w.listing = () => Promise.reject(new Error(`the provider answered 401: {"error":"bad or missing bearer token"}`));
    serve(w);
    open();
    expect((await screen.findByRole("alert")).textContent).toBe("It refused the request (401). It said: \u201cbad or missing bearer token\u201d. Check the key under Edit.");
    expect(screen.getByText("Key refused — replace the key")).toBeTruthy();
  });

  it("says a chat's own refusal of this machine in the pill, not Not answering", async () => {
    serve(world({ providers: [{ ...CUSTOM, trouble: { reason: "host refused", said: null } }] }));
    open();
    expect(await screen.findByText("Endpoint refused this machine")).toBeTruthy();
    expect(screen.queryByText(/Not answering|Key refused/)).toBeNull();
  });
});

describe("a provider whose address the owner did not allow", () => {
  const refusal = `the provider answered 403: {"detail":"'custom' has no endpoint. The catalog row leaves base_url null on purpose"}`;
  const DENIED = { ...CUSTOM, state: "needs-endpoint", endpoint_source: null, base_url: null, endpoint_denied: true };

  it("says its address was not allowed, not that it has no address yet", async () => {
    serve(world({ providers: [DENIED], listing: () => Promise.reject(new Error(refusal)) }));
    open();
    expect(await screen.findByText("Its address was not allowed. Press Edit to ask for it again.")).toBeTruthy();
    expect(screen.queryByText(/no address yet/)).toBeNull();
  });

  it("says it has no address yet while nobody was asked", async () => {
    serve(world({ providers: [{ ...DENIED, endpoint_denied: false }], listing: () => Promise.reject(new Error(refusal)) }));
    open();
    expect(await screen.findByText("It has no address yet. Press Edit and type its address.")).toBeTruthy();
  });

  it("says the same on a row that holds no key", async () => {
    serve(world({ providers: [{ ...DENIED, has_key: false, state: "needs-endpoint" }] }));
    open();
    expect(await screen.findByText("Its address was not allowed")).toBeTruthy();
    expect(screen.queryByText("Not set up")).toBeNull();
  });
});

describe("a provider that does not answer when it is asked what it serves", () => {
  it("is not Connected: its key may be fine and the provider is stopped, so the pill says Not answering and the page says it in a sentence", async () => {
    const w = world({ providers: [CUSTOM] });
    w.listing = () => Promise.reject(new Error("custom could not be reached. If it runs on this machine, check that it is running."));
    serve(w);
    open();
    const pill = await screen.findByText("Not answering");
    expect(pill.className).toMatch(/badge-signal|signal/);
    expect(screen.queryByText("Connected")).toBeNull();
    expect(screen.getByText("custom could not be reached. If it runs on this machine, check that it is running.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Fetch again for custom" })).toBeTruthy();
  });

  it("does not say Connected before the first answer: it says it is checking", async () => {
    serve(world({ providers: [CUSTOM], listing: () => new Promise(() => {}) }));
    open();
    expect(await screen.findByText("Checking\u2026")).toBeTruthy();
    expect(screen.queryByText("Connected")).toBeNull();
  });

  it("is Connected once it has answered", async () => {
    serve(world({ providers: [CUSTOM] }));
    open();
    expect(await screen.findByText("Connected")).toBeTruthy();
    expect(screen.queryByText("Checking\u2026")).toBeNull();
  });
});

describe("a provider that refused its key", () => {
  it("says to replace the key, not Connected, and the pill is the colour of something waiting on you", async () => {
    serve(world({ providers: [{ ...CUSTOM, last_auth: "refused" }] }));
    open();
    const refused = await screen.findByText("Key refused — replace the key");
    expect(refused.className).toMatch(/badge-signal|signal/);
    expect(screen.queryByText("Connected")).toBeNull();
  });

  it.each(["ok", "unknown", undefined])("is Connected when the provider accepted the key or nobody has asked (%s)", async (last_auth) => {
    serve(world({ providers: [{ ...CUSTOM, last_auth }] }));
    open();
    expect(await screen.findByText("Connected")).toBeTruthy();
    expect(screen.queryByText(/Key refused/)).toBeNull();
  });

  it("learns it from its own listing: the catalog is read again once the listing failed", async () => {
    const w = world({ providers: [CUSTOM] });
    w.listing = () => { w.providers = [{ ...CUSTOM, last_auth: "refused" }]; return Promise.reject(new Error("the provider answered 401")); };
    serve(w);
    open();
    expect(await screen.findByText("Key refused — replace the key")).toBeTruthy();
    expect(screen.queryByText("Connected")).toBeNull();
  });

  it("is Connected again once a listing is accepted, so a replaced key clears it without a reload", async () => {
    const w = world({ providers: [{ ...CUSTOM, last_auth: "refused" }] });
    w.listing = () => { w.providers = [{ ...CUSTOM, last_auth: "ok" }]; return Promise.resolve({ models: [{ id: "stub-large" }] }); };
    serve(w);
    open();
    expect(await screen.findByText("Connected")).toBeTruthy();
    expect(screen.queryByText(/Key refused/)).toBeNull();
  });
});

describe("a host card waiting on a provider", () => {
  it("is drawn on that provider's own row, not under the whole list", async () => {
    const waiting = { ...CUSTOM, state: "needs-endpoint", endpoint_source: null };
    serve(world({ providers: [waiting, ANTHROPIC], cards: [HOST_CARD], listing: () => Promise.reject(new Error("host not admitted")) }));
    open();
    const list = await screen.findByRole("list", { name: "providers" });
    await screen.findByText("Waiting for approval");
    await screen.findByText("let custom answer at stub.example");
    const [custom, anthropic] = within(list).getAllByRole("listitem");
    expect(within(custom).getByText("let custom answer at stub.example")).toBeTruthy();
    expect(within(custom).getByRole("button", { name: /Don't allow/ })).toBeTruthy();
    expect(within(anthropic).queryByText("let custom answer at stub.example")).toBeNull();
    expect(screen.getAllByText("let custom answer at stub.example"), "drawn once, on its row").toHaveLength(1);
  });

  it("offers Allow this endpoint, a standing choice, and never Allow once", async () => {
    const waiting = { ...CUSTOM, state: "needs-endpoint", endpoint_source: null };
    serve(world({ providers: [waiting], cards: [HOST_CARD], listing: () => Promise.reject(new Error("host not admitted")) }));
    open();
    const allow = await screen.findByRole("button", { name: /^Allow this endpoint/ });
    expect(allow.textContent).toContain("until you revoke it");
    const sub = within(allow).getByText("until you revoke it");
    expect(sub.className, "the sub-label is drawn in the button's own ink: the dimmer ink on the blue was unreadable").toContain("text-brand-ink");
    expect(sub.className).not.toContain("text-fg-dimmer");
    expect(screen.queryByRole("button", { name: /Allow once/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Don't allow/ })).toBeTruthy();
  });

  it("is drawn under the list only when no row is its provider's", async () => {
    serve(world({ providers: [CUSTOM], cards: [{ ...HOST_CARD, trace_id: "provider-endpoint:gone" }] }));
    open();
    const list = await screen.findByRole("list", { name: "providers" });
    await screen.findByText("let custom answer at stub.example");
    expect(within(list).queryByText("let custom answer at stub.example")).toBeNull();
  });
});

describe("FreeLLMAPI", () => {
  const ROUTER = "http://host.docker.internal:3001/v1";
  const PRESET = { ...FREELLM, suggest_base_url: ROUTER, suggest_chain_head: "auto" };
  const APPROVED = { ...PRESET, base_url: ROUTER, has_key: true, endpoint_source: "approved", state: "ready" };
  const withListing = (ids: string[] = ["auto", "llama-3.3-70b"]) => {
    const served = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => (
      path === "/providers/freellmapi/models" ? Promise.resolve({ models: ids.map((id) => ({ id })) }) : served(path, init)));
  };

  it("suggests the URL a container reaches your computer at, as a placeholder and never as a value", async () => {
    serve(world({ providers: [CUSTOM, PRESET] }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Set up FreeLLMAPI" }));
    const url = (await screen.findByLabelText("base URL")) as HTMLInputElement;
    expect(url.placeholder).toBe(ROUTER);
    expect(url.value).toBe("");
    expect(screen.getByText(/host\.docker\.internal, not localhost/)).toBeTruthy();
    // A custom endpoint with no suggestion keeps the generic placeholder, and says the same about reaching this machine and when a key is needed.
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(await screen.findByRole("button", { name: "Edit Custom" }));
    expect(((await screen.findByLabelText("base URL")) as HTMLInputElement).placeholder).toBe("https://…/v1");
    expect(screen.getByText("A server on this machine is reached as host.docker.internal, not localhost. If it only answers to localhost, give it an API key and paste that key here.")).toBeTruthy();
  });

  it("offers its own auto model as the first of the chain once its host is approved, and writes the chain when taken", async () => {
    serve(world({ providers: [CUSTOM, APPROVED], chain: ["custom/stub-large"] }));
    withListing();
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Edit FreeLLMAPI" }));
    fireEvent.click(await screen.findByRole("button", { name: "Use FreeLLMAPI auto as the first model" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0]).toEqual(["/settings", { method: "PUT", body: { values: { "models.chain": ["freellmapi/auto"] } } }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("does not offer it before the host is approved, or when it already leads the chain", async () => {
    serve(world({ providers: [CUSTOM, PRESET] }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Set up FreeLLMAPI" }));
    await screen.findByLabelText("base URL");
    expect(screen.queryByRole("button", { name: /as the first model/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    cleanup();
    mocks.api.mockReset();
    serve(world({ providers: [CUSTOM, APPROVED], chain: ["freellmapi/auto", "custom/stub-large"] }));
    withListing();
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Edit FreeLLMAPI" }));
    await screen.findByLabelText("API key");
    expect(screen.queryByRole("button", { name: /as the first model/ })).toBeNull();
  });

  it("does not offer it when the router's own listing does not name it: the chain only takes listed models", async () => {
    serve(world({ providers: [CUSTOM, APPROVED], chain: ["custom/stub-large"] }));
    withListing(["llama-3.3-70b"]);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Edit FreeLLMAPI" }));
    expect(await screen.findByText("llama-3.3-70b")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /as the first model/ })).toBeNull();
  });

  it("labels a Custom row on its host and port as FreeLLMAPI, and says how to move", async () => {
    serve(world({ providers: [{ ...CUSTOM, base_url: ROUTER, known_as: "freellmapi" }, PRESET] }));
    open();
    expect(await screen.findByText("FreeLLMAPI (set up as a custom endpoint)")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Edit FreeLLMAPI (set up as a custom endpoint)" })).toBeTruthy();
    expect(screen.getByText(/Set up the FreeLLMAPI row with the same key, then forget this one/)).toBeTruthy();
    // The preset's own row is not relabelled.
    expect(screen.getByRole("button", { name: "Set up FreeLLMAPI" })).toBeTruthy();
  });
});

describe("an Ollama on your machine or network", () => {
  const OLLAMA = { slug: "ollama-local", name: "Ollama — your own machine", group: "local", base_url: "http://host.docker.internal:11434/v1",
                   needs_key: false, has_key: true, endpoint_source: "shipped", on_machine: true, state: "ready" };

  it("shows its address in the Edit sheet, sends nothing while it is unchanged, and sends a changed one to its own enrol", async () => {
    serve(world({ providers: [OLLAMA, CUSTOM], enrol: { note: "waiting in Approvals — the card shows ollama.lan" } }));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Edit Ollama" }));
    const sheet = within(await screen.findByRole("dialog"));
    const address = sheet.getByLabelText("Address") as HTMLInputElement;
    expect(address.value).toBe("http://host.docker.internal:11434/v1");
    expect((sheet.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled, "the shipped address is no change").toBe(true);
    fireEvent.change(address, { target: { value: "http://ollama.lan:11434/v1" } });
    fireEvent.click(sheet.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("POST").map(([p, init]) => [p, init.body])).toEqual([["/providers/ollama-local/enrol", { base_url: "http://ollama.lan:11434/v1", free: true }]]));
  });
});

describe("the roles", () => {
  it("draws Chat as the chain in order, Page reader as one pick, Utility as an editable job with the model it uses", async () => {
    serve(world({ chain: ["custom/stub-large", "custom/stub-small"] }));
    open();
    await unfold();
    const chain = await screen.findByRole("list", { name: "the chat chain, in order" });
    expect([...chain.querySelectorAll("li")].map((li) => li.textContent))
      .toEqual([expect.stringContaining("custom/stub-large"), expect.stringContaining("custom/stub-small")]);
    expect(within(screen.getByRole("group", { name: "page reader" })).getByRole("button", { name: "Auto" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByTestId("utility-model").textContent).toBe("ollama-local/qwen3.8");
    expect(screen.queryByText(/local only|read-only/i)).toBeNull();
  });

  it("draws Background tasks as a chain of its own, saying which model an empty one uses", async () => {
    serve(world());
    open();
    await unfold();
    const heading = await screen.findByRole("heading", { level: 2, name: "Background tasks" });
    expect(heading).toBeTruthy();
    expect(await screen.findByText("Uses your chat models · the default")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add a fallback to the background chain" })).toBeTruthy();
  });

  it("says each role in one clause and keeps the rest as the line's title", async () => {
    serve(world());
    open();
    const chat = await screen.findByText("Who answers when you are the one asking, in order");
    expect(chat.getAttribute("title")).toContain("Scheduled tasks run on it too");
    expect(screen.queryByText(/Scheduled tasks run on it too/)).toBeNull();
    // The background row says its own lever's first clause, the rest kept as its title.
    expect(screen.getByText("Work you are not watching").getAttribute("title")).toContain("Empty means your chat models here");
    // Auto in force: the reader's own closing sentence, whole (the model name's colon is not a clause end).
    const reader = screen.getByText("Auto reads with the local model qwen2.5:14b-instruct here.");
    expect(reader.getAttribute("title")).toBe(READER_HELP);
    expect(screen.queryByText(/cheapest cloud model you have enrolled/)).toBeNull();
  });

  it("gives a picked reader its first clause, not the Auto sentence", async () => {
    serve(world({ reader: "custom/stub-large" }));
    open();
    expect(await screen.findByText("Reads each page the assistant fetches, so your chat model sees only its short answer")).toBeTruthy();
    expect(screen.queryByText(/Auto reads with/)).toBeNull();
  });

  it("gives Utility the same controls as any role: a model menu, and no word that ties it to a place", async () => {
    serve(world());
    open();
    await unfold();
    await screen.findByTestId("utility-model");
    const row = document.querySelector("[data-role='utility']") as HTMLElement;
    expect(row).toBeTruthy();
    expect(within(row).getByRole("combobox", { name: "model for Utility" })).toBeTruthy();
    expect(within(row).queryByText(/read-only|local only/i)).toBeNull();
  });

  it("warns on a chain member that takes over 30 s to say its first word, with the time, and on no other", async () => {
    serve(world({ chain: ["custom/stub-large", "custom/stub-small", "ollama-local/qwen3.8"],
                  typical: { "custom/stub-large": 100_400, "custom/stub-small": 30_000, "ollama-local/qwen3.8": null } }));
    open();
    const chain = await screen.findByRole("list", { name: "the chat chain, in order" });
    const row = (name: string) => [...chain.querySelectorAll("li")].find((li) => li.textContent?.includes(name))?.textContent;
    await waitFor(() => expect(row("stub-large")).toContain("slow to start: about 100 s"));
    expect(row("stub-small")).not.toContain("slow to start");
    expect(row("qwen3.8")).not.toContain("slow to start");
  });

  it("leads an empty chain with Main model, one Choose a model button and an optional backup, in the colour of something waiting on you", async () => {
    serve(world({ chain: [] }));
    open();
    const main = await screen.findByTestId("main-model");
    expect(main.textContent).toContain("Main model");
    expect(within(main).getByText("No model chosen yet.").className).toContain("text-signal");
    expect(screen.getByTestId("backup-model").textContent).toContain("Backup model (optional)");
    expect(screen.queryByRole("button", { name: /Add a fallback to the chat chain/ })).toBeNull();
    fireEvent.click(within(main).getByRole("button", { name: "Choose a model" }));
    const picker = await screen.findByRole("dialog", { name: "Choose a model" });
    fireEvent.click(within(picker).getByRole("button", { name: "add ollama-local/qwen3.8" }));
    await waitFor(() => expect(calls("PUT").map(([, init]) => init.body)).toEqual([{ values: { "models.chain": ["ollama-local/qwen3.8"] } }]));
  });

  it("says to connect a provider first when no model can be chosen yet", async () => {
    serve(world({ chain: [], choices: [] }));
    open();
    const main = await screen.findByTestId("main-model");
    expect((within(main).getByRole("button", { name: "Choose a model" }) as HTMLButtonElement).disabled).toBe(true);
    expect(main.textContent).toContain("First connect a provider under Providers below.");
  });

  it("folds every other model job under More model jobs, closed, with each control still there once opened", async () => {
    serve(world());
    open();
    const fold = await screen.findByRole("button", { name: /More model jobs/ });
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("heading", { level: 2, name: "Background tasks" })).toBeNull();
    expect(screen.getByRole("heading", { level: 2, name: "Main model" })).toBeTruthy();
    fireEvent.click(fold);
    for (const name of ["Background tasks", "Other jobs", "Page reader"]) expect(screen.getByRole("heading", { level: 2, name })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "model for Utility" })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "model for Summariser" })).toBeTruthy();
  });

  it("says a chain member whose provider is gone is gone, and offers only listed models to add", async () => {
    serve(world({ chain: ["custom/stub-large", "anthropic/claude-gone"] }));
    open();
    const chain = await screen.findByRole("list", { name: "the chat chain, in order" });
    const gone = [...chain.querySelectorAll("li")].find((li) => li.textContent?.includes("claude-gone"));
    expect(gone?.textContent).toContain("gone · pick another");
    fireEvent.click(screen.getByRole("button", { name: "Add a fallback to the chat chain" }));
    const picker = await screen.findByRole("dialog", { name: "Add a fallback" });
    expect([...picker.querySelectorAll("button[aria-label^='add ']")].map((b) => b.getAttribute("aria-label")))
      .toEqual(["add custom/stub-small", "add ollama-local/qwen3.8"]);
  });

  it("reads a page reader naming a gone model as gone, not as the first choice", async () => {
    serve(world({ reader: "anthropic/claude-gone" }));
    open();
    await unfold();
    const pick = await screen.findByRole("combobox", { name: "model" });
    expect(pick.textContent).toContain("claude-gone · gone");
    expect(pick.getAttribute("title")).toContain("pick another");
    for (const button of within(screen.getByRole("group", { name: "page reader" })).getAllByRole("button")) expect(button.getAttribute("aria-pressed")).toBe("false");
  });

  it("writes the chain and the reader through PUT /settings and nothing else", async () => {
    serve(world());
    open();
    await unfold();
    fireEvent.click(await screen.findByRole("button", { name: "Add a fallback to the chat chain" }));
    fireEvent.click(await screen.findByRole("button", { name: "add custom/stub-small" }));
    fireEvent.click(within(await screen.findByRole("group", { name: "page reader" })).getByRole("button", { name: "On this machine" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(2));
    expect(calls("PUT").map(([p, init]) => [p, init.body])).toEqual([
      ["/settings", { values: { "models.chain": ["custom/stub-large", "custom/stub-small"] } }],
      ["/settings", { values: { "models.reader_class": "local" } }],
    ]);
  });
});

describe("the page", () => {
  it("has no cost cap: that is Activity's Usage tab, so the day's spend is not asked for here", async () => {
    serve(world());
    open();
    await screen.findByText("stub.example · key in the Vault · 2 models");
    expect(screen.queryByText(/Cost cap|USD a day/)).toBeNull();
    expect(mocks.api.mock.calls.some(([p]) => String(p).startsWith("/ledger"))).toBe(false);
  });

  it("shows no price column anywhere", async () => {
    serve(world());
    open();
    await screen.findByText("stub.example · key in the Vault · 2 models");
    expect(screen.queryByText(/per million|\/ ?1M|price/i)).toBeNull();
  });
});

describe("the page's first line and its words for auto", () => {
  const RESOLVED = [
    { role: "chat", setting: "set", answers: ["custom/stub-large", "ollama-local/qwen3.8"], why: "the chat chain in Settings → Models", why_more: "", last_used: null },
    { role: "reader", setting: "auto", answers: ["custom/stub-large"], why: "nothing is set, so auto answers: your chat model", why_more: "", last_used: null },
  ];
  /** The page with `GET /models/resolved`, `GET /models/chosen` and `GET /models/chain` answering what the test says (the chain as `world()` serves it unless `chain` is given; a function is a read that fails). */
  function serveRead(resolved: unknown, chosen: unknown = {}, chain?: unknown) {
    serve(world());
    const served = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: { method?: string; body?: unknown }) => (
      path === "/models/resolved" ? Promise.resolve(resolved) : path === "/models/chosen" ? Promise.resolve(chosen)
        : path === "/models/chain" && chain !== undefined ? (typeof chain === "function" ? chain() : Promise.resolve(chain)) : served(path, init)));
  }
  const member = (model: string, over: Record<string, unknown> = {}) => ({ model, available: true, answers_now: false, ...over });

  it("says which model answers chat and that the rest are fallbacks and helpers, first", async () => {
    serveRead(RESOLVED);
    open();
    const line = await screen.findByText(/^stub-large answers your chat; the other models are fallbacks and helpers\./);
    expect(line.tagName).toBe("P");
    expect(line.compareDocumentPosition(screen.getByRole("heading", { name: "Main model" })) & Node.DOCUMENT_POSITION_FOLLOWING, "above the first section").toBeTruthy();
  });

  it("names the backup that is answering, not the first model chosen, while that one is cooling down", async () => {
    // `resolved` is the order the owner set (stub-large first); the chain is the health-aware read, where stub-large waits and qwen3.8 would answer now.
    serveRead(RESOLVED, {}, { chain: [member("custom/stub-large", { available: false, reason: "rate-limited", unavailable_until_ms: 1_790_000_300_000 }), member("ollama-local/qwen3.8", { answers_now: true })],
                              answers_now: "ollama-local/qwen3.8", answers_now_label: "qwen3.8" });
    open();
    expect(await screen.findByText(/^qwen3\.8 answers your chat; the other models are fallbacks and helpers\./)).toBeTruthy();
    expect(screen.queryByText(/^stub-large answers your chat/)).toBeNull();
  });

  it("names the model the server says answers, by its own name, when only the id came", async () => {
    serveRead(RESOLVED, {}, { chain: [member("custom/stub-large", { answers_now: true })], answers_now: "custom/stub-large" });
    open();
    expect(await screen.findByText(/^stub-large answers your chat;/)).toBeTruthy();
  });

  it("says so when no model answers chat yet: no chain is set", async () => {
    serveRead([{ ...RESOLVED[0], answers: [] }, RESOLVED[1]], {}, { chain: [], answers_now: null });
    open();
    expect(await screen.findByText(/^No model answers your chat yet, so choose one below; the other models are fallbacks and helpers\./)).toBeTruthy();
  });

  it("says a chain that cannot answer now is not an empty one: every member waits or is refused, and the Main model section says why", async () => {
    serveRead(RESOLVED, {}, { chain: [member("custom/stub-large", { available: false, reason: "rate-limited", unavailable_until_ms: 1_790_000_300_000 }),
                                      member("ollama-local/qwen3.8", { available: false, reason: "the vault refused its key" })], answers_now: null });
    open();
    expect(await screen.findByText(/^No model can answer your chat right now; the Main model section says why; the other models are fallbacks and helpers\./)).toBeTruthy();
    expect(screen.queryByText(/^No model answers your chat yet/)).toBeNull();
    expect(screen.queryByText(/ answers your chat; the other/)).toBeNull();
  });

  it("says what the page is for while the read has not come or when it failed, never that nobody answers and never a name", async () => {
    serveRead(RESOLVED, {}, () => Promise.reject(new Error("the chain did not load")));
    open();
    expect(await screen.findByText(/^Which model does each job, and where your words go\./)).toBeTruthy();
    expect(screen.queryByText(/answers your chat|No model/)).toBeNull();
  });

  it("says Not set for a job nobody chose a model for and that has no default", async () => {
    serveRead([{ ...RESOLVED[0], setting: "none", answers: [] }, RESOLVED[1]], {}, { chain: [], answers_now: null });
    open();
    expect((await screen.findByTestId("role-chat")).querySelectorAll("td")[1]!.textContent).toBe("Not set");
    expect(screen.getByTestId("role-reader").querySelectorAll("td")[1]!.textContent).toBe("Auto");
  });

  it("explains auto in one line, once, above the first place the page says it", async () => {
    serveRead(RESOLVED, { routing_unreadable: null, offers: [{ slug: "ollama-local", model: "qwen2.5:14b-instruct" }, { slug: "ollama-local", model: "qwen2.5:7b-instruct" }] });
    open();
    const line = await screen.findByTestId("auto-line");
    expect(screen.getAllByTestId("auto-line")).toHaveLength(1);
    expect(line.textContent).toBe("Auto means you have not set that job, so its default answers. The Why column says which model, or why none can.");
    expect(line.textContent, "no claim of whose model: some defaults use a model on this machine nobody chose").not.toMatch(/you chose|you picked/);
    expect(line.compareDocumentPosition(await screen.findByText("qwen2.5:14b-instruct is installed on this machine. Use it for auto?")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(line.compareDocumentPosition(screen.getByTestId("role-table")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("calls the folded list 'Models your calls may use'", () => {
    render(<ChosenNotes changed={() => undefined} chosen={{ routing_unreadable: null, vault: true, pairs: [{ slug: "ollama-local", model: "qwen2.5:7b-instruct", roles: [] }] }} />);
    expect(screen.getByTestId("chosen-list").textContent).toContain("Models your calls may use (1)");
    expect(screen.queryByText(/Models calls may use/)).toBeNull();
  });
});

describe("a read that fails", () => {
  it("says so with a retry, and does not leave the last render up as if it were data", async () => {
    mocks.api.mockRejectedValue(new Error("the console is down"));
    open();
    expect((await screen.findAllByText("the console is down")).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "try again" }).length).toBeGreaterThan(0);
  });
});

describe("background chain", () => {
  function row(overrides: Partial<Setting> = {}): Setting {
    return {
      key: "models.background", label: "Background tasks", help: "",
      kind: "list", unit: "", choices: ["ollama-local/alpha", "ollama-local/zeta"],
      minimum: null, maximum: 8,
      value: ["ollama-local/alpha"], source: "default",
      ...overrides,
    };
  }

  describe("the background chain row", () => {
    it("never calls the chat chain's health endpoint and shows no chat-chain note", () => {
      mocks.api.mockRejectedValue(new Error("must not be called"));
      render(<ChainRow row={row()} save={vi.fn()} name="background chain" withHealth={false} />);
      expect(mocks.api).not.toHaveBeenCalled();
      expect(screen.getByText("ollama-local/alpha")).toBeTruthy();
      // No health word (`answers now`, `available`, …) beside the member, and no
      // chat-chain-only note such as "no chain is set" leaking onto this row.
      expect(screen.queryByText(/answers now|available|no chain is set/)).toBeNull();
    });

    it("still reorders and removes, writing through the same `save`", () => {
      mocks.api.mockRejectedValue(new Error("must not be called"));
      const save = vi.fn().mockResolvedValue(undefined);
      render(<ChainRow row={row({
        choices: ["ollama-local/alpha", "ollama-local/zeta"],
        value: ["ollama-local/alpha", "ollama-local/zeta"],
      })} save={save} name="background chain" withHealth={false} />);
      fireEvent.click(screen.getByRole("button",
        { name: "remove ollama-local/alpha from the background chain" }));
      expect(save).toHaveBeenCalledWith("models.background", ["ollama-local/zeta"]);
    });
  });

  describe("a cancelled password sheet", () => {
    it("leaves one lead on the Models page: Not saved: <the act>, never the bare act", async () => {
      const { ApiError } = await import("../src/kernel/lib/api");
      mocks.api.mockRejectedValue(new Error("must not be called"));
      const cancelled = Object.assign(new ApiError(403, "Let your chats use zeta on ollama-local", "presence_required"), { declined: true });
      render(<ChainRow row={row({ value: ["ollama-local/alpha", "ollama-local/zeta"] })} save={vi.fn().mockRejectedValue(cancelled)}
        name="background chain" withHealth={false} />);
      fireEvent.click(screen.getByRole("button", { name: "remove ollama-local/alpha from the background chain" }));
      await waitFor(() => expect(screen.getByText(/Let your chats use/).textContent).toBe("Not saved: you cancelled “Let your chats use zeta on ollama-local”."));
    });
  });

  describe("a model id from an endpoint", () => {
    it("is drawn with a character that acts written out, and the controls name it the same way", () => {
      mocks.api.mockRejectedValue(new Error("must not be called"));
      const odd = "custom/a\u202eb";
      render(<ChainRow row={row({ choices: [odd], value: [odd] })} save={vi.fn()} name="background chain" withHealth={false} />);
      expect(screen.getByRole("list", { name: "the background chain, in order" }).textContent).toContain("\\u202e");
      expect(screen.getByRole("list", { name: "the background chain, in order" }).textContent).not.toContain("\u202e");
      expect(screen.getByRole("button", { name: "remove custom/a\\u202eb from the background chain" })).toBeTruthy();
    });
  });

  describe("the two chains on one screen", () => {
    /** Every control's accessible name — its `aria-label`, else its `<label>`, else its text. */
    function names(role: "button"): string[] {
      return screen.getAllByRole(role).map((el) => (el.getAttribute("aria-label")
        || (el as HTMLSelectElement).labels?.[0]?.textContent || el.textContent || "").trim());
    }

    it("give every control a name of its own, saying which chain it acts on", () => {
      mocks.api.mockResolvedValue({ chain: [] });
      // ONE MODEL IN BOTH CHAINS, the case where a member's own name told them apart least.
      const both = { choices: ["ollama-local/alpha", "ollama-local/zeta"],
                     value: ["ollama-local/alpha"] };
      render(<>
        <ChainRow row={row({ ...both, key: "models.chain" })} save={vi.fn()} name="chat chain" />
        <ChainRow row={row(both)} save={vi.fn()} name="background chain" withHealth={false} />
      </>);
      for (const chain of ["chat chain", "background chain"]) {
        expect(screen.getByRole("button", { name: `Test the ${chain}` })).toBeTruthy();
        const add = screen.getByRole("button", { name: `Add a fallback to the ${chain}` });
        expect(add.getAttribute("aria-label"), "the name holds the visible label").toContain(add.textContent);
        expect(screen.getByRole("button",
          { name: `remove ollama-local/alpha from the ${chain}` })).toBeTruthy();
        expect(screen.getByRole("list", { name: `the ${chain}, in order` })).toBeTruthy();
      }
      for (const role of ["button"] as const) {
        const seen = names(role);
        expect(seen.filter((n, i) => seen.indexOf(n) !== i)).toEqual([]);
      }
    });
  });

  describe("the chat chain keeps a model", () => {
    const chat = (members: string[]) => ({ ...row({ key: "models.chain", choices: ["ollama-local/alpha", "ollama-local/zeta"], value: members }) });

    it("cannot lose its only model, and says why", () => {
      mocks.api.mockResolvedValue({ chain: [] });
      render(<ChainRow row={chat(["ollama-local/alpha"])} save={vi.fn()} name="chat chain" />);
      const remove = screen.getByRole("button", { name: "remove ollama-local/alpha from the chat chain" }) as HTMLButtonElement;
      expect(remove.disabled).toBe(true);
      expect(remove.title).toBe("a chat chain keeps at least one model");
    });

    it("can drop one of two, and the background chain can be emptied since the chat models then answer", () => {
      mocks.api.mockResolvedValue({ chain: [] });
      const save = vi.fn().mockResolvedValue(undefined);
      const first = render(<ChainRow row={chat(["ollama-local/alpha", "ollama-local/zeta"])} save={save} name="chat chain" />);
      fireEvent.click(screen.getByRole("button", { name: "remove ollama-local/zeta from the chat chain" }));
      expect(save).toHaveBeenCalledWith("models.chain", ["ollama-local/alpha"]);
      first.unmount();
      render(<ChainRow row={row()} save={save} name="background chain" withHealth={false} />);
      expect((screen.getByRole("button", { name: "remove ollama-local/alpha from the background chain" }) as HTMLButtonElement).disabled).toBe(false);
    });
  });

  describe("a change offers its way back", () => {
    it("says what was done and Undo writes the list it came from", async () => {
      mocks.api.mockResolvedValue({ chain: [] });
      const save = vi.fn().mockResolvedValue(undefined);
      render(<ChainRow row={row({ value: ["ollama-local/alpha", "ollama-local/zeta"] })} save={save} name="background chain" withHealth={false} />);
      fireEvent.click(screen.getByRole("button", { name: "move ollama-local/zeta up the background chain" }));
      const toast = await screen.findByTestId("chain-undo-toast");
      expect(toast.textContent).toContain("ollama-local/zeta moved up.");
      fireEvent.click(within(toast).getByRole("button", { name: "Undo" }));
      expect(save).toHaveBeenLastCalledWith("models.background", ["ollama-local/alpha", "ollama-local/zeta"]);
    });
  });

  describe("the picker", () => {
    const many = Array.from({ length: 120 }, (_, i) => `freellmapi/model-${String(i).padStart(3, "0")}`);
    const providers = [
      { slug: "freellmapi", name: "FreeLLMAPI", group: "custom", on_machine: false, state: "ready" as const },
      { slug: "ollama-local", name: "Ollama on this machine", group: "local", on_machine: true, state: "ready" as const },
    ];

    it("groups the models by provider, the ones on this machine first, and shows a few of a long list with how to reach the rest", async () => {
      mocks.api.mockResolvedValue({ chain: [] });
      render(<ChainRow row={row({ choices: [...many, "ollama-local/qwen"], value: [] })} save={vi.fn()} name="chat chain" providers={providers} />);
      fireEvent.click(screen.getByRole("button", { name: "Add a fallback to the chat chain" }));
      const dialog = await screen.findByRole("dialog", { name: "Add a fallback" });
      const groups = [...dialog.querySelectorAll("section")].map((s) => s.getAttribute("aria-label"));
      expect(groups).toEqual(["Ollama on this machine", "FreeLLMAPI"]);
      expect(within(dialog).getByText("Local")).toBeTruthy();
      expect(dialog.querySelectorAll("button[aria-label^='add freellmapi/']").length).toBe(8);
      expect(within(dialog).getByText("112 more: type to search them.")).toBeTruthy();
    });

    it("searches across the whole list, and an empty search says so", async () => {
      mocks.api.mockResolvedValue({ chain: [] });
      render(<ChainRow row={row({ choices: many, value: [] })} save={vi.fn()} name="chat chain" providers={providers} />);
      fireEvent.click(screen.getByRole("button", { name: "Add a fallback to the chat chain" }));
      const dialog = await screen.findByRole("dialog", { name: "Add a fallback" });
      fireEvent.change(within(dialog).getByRole("searchbox", { name: "Search models" }), { target: { value: "model-119" } });
      expect([...dialog.querySelectorAll("button[aria-label^='add ']")].map((b) => b.getAttribute("aria-label"))).toEqual(["add freellmapi/model-119"]);
      fireEvent.change(within(dialog).getByRole("searchbox", { name: "Search models" }), { target: { value: "zzz" } });
      expect(within(dialog).getByText("No model matches that.")).toBeTruthy();
    });

    it("leaves out a model the router says it cannot serve, a search does not find it either, and nothing is hidden when the read fails", async () => {
      const rows = [{ id: "freellmapi/llama-3.3-70b", available: true }, { id: "freellmapi/agnes-1", available: false, unavailable_why: "the router holds no key for it" }];
      mocks.api.mockImplementation((path: string) => (path === "/models" ? Promise.resolve({ data: rows }) : Promise.resolve({ chain: [] })));
      const choices = ["freellmapi/llama-3.3-70b", "freellmapi/agnes-1"];
      const { unmount } = render(<ChainRow row={row({ choices, value: [] })} save={vi.fn()} name="chat chain" providers={providers} />);
      fireEvent.click(screen.getByRole("button", { name: "Add a fallback to the chat chain" }));
      const dialog = await screen.findByRole("dialog", { name: "Add a fallback" });
      await waitFor(() => expect(dialog.querySelector("button[aria-label='add freellmapi/agnes-1']")).toBeNull());
      expect(dialog.querySelector("button[aria-label='add freellmapi/llama-3.3-70b']")).toBeTruthy();

      fireEvent.change(within(dialog).getByRole("searchbox", { name: "Search models" }), { target: { value: "agnes" } });
      expect(dialog.querySelector("button[aria-label='add freellmapi/agnes-1']")).toBeNull();
      expect(within(dialog).queryByRole("button", { name: /unavailable/i })).toBeNull();
      unmount();

      mocks.api.mockImplementation((path: string) => (path === "/models" ? Promise.reject(new Error("down")) : Promise.resolve({ chain: [] })));
      render(<ChainRow row={row({ choices, value: [] })} save={vi.fn()} name="chat chain" providers={providers} />);
      fireEvent.click(screen.getByRole("button", { name: "Add a fallback to the chat chain" }));
      const open = await screen.findByRole("dialog", { name: "Add a fallback" });
      expect(open.querySelectorAll("button[aria-label^='add freellmapi/']").length).toBe(2);
    });

    it("leaves out a model the router answered 404 for, like one it has no key for, with no Show unavailable to open", async () => {
      const rows = [{ id: "freellmapi/llama-3.3-70b", available: true }, { id: "freellmapi/claude-sonnet-4-5", available: true, health: { available: false, reason: "dead (404)" } },
        { id: "freellmapi/agnes-1", available: false, unavailable_why: "the router holds no key for it" }];
      mocks.api.mockImplementation((path: string) => (path === "/models" ? Promise.resolve({ data: rows }) : Promise.resolve({ chain: [] })));
      const choices = rows.map((r) => r.id);
      render(<ChainRow row={row({ choices, value: [] })} save={vi.fn()} name="chat chain" providers={providers} />);
      fireEvent.click(screen.getByRole("button", { name: "Add a fallback to the chat chain" }));
      const dialog = await screen.findByRole("dialog", { name: "Add a fallback" });
      await waitFor(() => expect([...dialog.querySelectorAll("button[aria-label^='add ']")].map((b) => b.getAttribute("aria-label"))).toEqual(["add freellmapi/llama-3.3-70b"]));
      expect(within(dialog).queryByRole("button", { name: /unavailable/i })).toBeNull();
    });

    it("adds the model tapped and closes", async () => {
      mocks.api.mockResolvedValue({ chain: [] });
      const save = vi.fn().mockResolvedValue(undefined);
      render(<ChainRow row={row({ choices: ["ollama-local/alpha", "ollama-local/zeta"], value: ["ollama-local/alpha"] })} save={save} name="background chain" withHealth={false} providers={providers} />);
      fireEvent.click(screen.getByRole("button", { name: "Add a fallback to the background chain" }));
      fireEvent.click(await screen.findByRole("button", { name: "add ollama-local/zeta" }));
      expect(save).toHaveBeenCalledWith("models.background", ["ollama-local/alpha", "ollama-local/zeta"]);
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("says in plain words what a migrated job keeps: this machine's model, or your chat models, never the raw marker", () => {
      mocks.api.mockRejectedValue(new Error("must not be called"));
      const { unmount } = render(<ChainRow row={row({ value: ["ollama-local/*"], choices: ["ollama-local/*"] })} save={vi.fn()} name="background chain" withHealth={false} />);
      expect(screen.getByText("This machine's model")).toBeTruthy();
      expect(screen.getByText(/only a model on this machine/)).toBeTruthy();
      expect(screen.queryByText("ollama-local/*")).toBeNull();
      expect(screen.getByRole("button", { name: "remove This machine's model from the background chain" })).toBeTruthy();
      expect(screen.queryByText(/gone/)).toBeNull();
      unmount();
      render(<ChainRow row={row({ value: ["chat/*"], choices: ["chat/*"] })} save={vi.fn()} name="background chain" withHealth={false} />);
      expect(screen.getByText("Your chat models")).toBeTruthy();
      expect(screen.getByText(/follows your chat chain/)).toBeTruthy();
      expect(screen.queryByText("chat/*")).toBeNull();
    });
  });
});

describe("jobs", () => {
  function row(overrides: Partial<Setting> = {}): Setting {
    return {
      key: "models.utility", label: "Utility model", help: "", kind: "enum", unit: "",
      choices: ["ollama-local/alpha", "anthropic/haiku"], minimum: null, maximum: null,
      value: "ollama-local/alpha", source: "default", ...overrides,
    };
  }
  const LOCAL = { slug: "ollama-local", group: "local", state: "ready", on_machine: true } as Provider;
  const CLOUD = { slug: "anthropic", group: "cloud", state: "ready", on_machine: false } as Provider;
  const MODELS = { data: [
    { id: "ollama-local/alpha", kind: "provider", provider: "ollama-local", local: true, label: "alpha", tags: ["local"] },
    { id: "anthropic/haiku", kind: "provider", provider: "anthropic", label: "haiku", tags: [] },
  ] };

  const job = JOBS[0]!;
  const save = vi.fn();
  const reset = vi.fn();

  beforeEach(() => {
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/models" ? MODELS : path === "/models/chain" ? { chain: [], answers_now: null } : {}));
    save.mockReset().mockResolvedValue(undefined);
    reset.mockReset().mockResolvedValue(undefined);
  });

  const draw = (over: Partial<Setting> = {}, providers = [LOCAL, CLOUD]) =>
    render(<MemoryRouter><ul><JobRow row={row(over)} job={job} save={save} reset={reset} providers={providers} /></ul></MemoryRouter>);

  describe("a job row", () => {
    it("names the model it uses, says it is the default, and carries no local-only or read-only words", () => {
      draw();
      expect(screen.getByTestId("utility-model").textContent).toBe("ollama-local/alpha");
      expect(screen.getByText(/· the default/)).toBeTruthy();
      expect(screen.queryByText(/read-only|local only/i)).toBeNull();
      expect(screen.getByText("Local")).toBeTruthy();
      expect(screen.queryByRole("button", { name: /Use the default/ })).toBeNull();
    });

    it("says Cloud for a cloud model the owner picked, and offers the way back to the default", () => {
      draw({ value: "anthropic/haiku", source: "set" });
      expect(screen.getByText("Cloud")).toBeTruthy();
      expect(screen.queryByText(/· the default/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Use the default for Utility" }));
      expect(reset).toHaveBeenCalledOnce();
    });

    it("lets any listed model be picked, cloud included, and writes it through the lever", async () => {
      draw();
      fireEvent.click(screen.getByRole("combobox", { name: "model for Utility" }));
      const list = await screen.findByRole("listbox", { name: "Models" });
      expect(within(list).queryByRole("option", { name: "Auto" })).toBeNull();
      fireEvent.click(await within(list).findByRole("option", { name: "anthropic/haiku" }));
      await waitFor(() => expect(save).toHaveBeenCalledWith("models.utility", "anthropic/haiku"));
    });

    it("says when a pick could not be saved", async () => {
      save.mockRejectedValue(new Error("not a listed model"));
      draw();
      fireEvent.click(screen.getByRole("combobox", { name: "model for Utility" }));
      fireEvent.click(await screen.findByRole("option", { name: "anthropic/haiku" }));
      expect(await screen.findByText(/not a listed model/)).toBeTruthy();
    });
  });


  describe("the summariser row", () => {
    const summariser = JOBS.find((j) => j.key === "models.summariser")!;
    const srow = (over: Partial<Setting> = {}): Setting => ({
      key: "models.summariser", label: "Summariser model", help: "", kind: "enum", unit: "", choices: ["chat/*", "ollama-local/alpha", "anthropic/haiku"],
      minimum: null, maximum: null, value: "chat/*", source: "default", ...over,
    });
    const drawS = (over: Partial<Setting> = {}) =>
      render(<MemoryRouter><ul><JobRow row={srow(over)} job={summariser} save={save} reset={reset} providers={[LOCAL, CLOUD]} /></ul></MemoryRouter>);

    it("is a job like the utility one, answering the summariser role", () => {
      expect(summariser).toMatchObject({ role: "summariser", title: "Summariser" });
      expect(JOBS.map((j) => j.key)).toEqual(["models.utility", "models.summariser"]);
    });

    it("says plainly that it is your chat model while nothing is set, with no place word and no way back to draw", () => {
      drawS();
      expect(screen.getByTestId("summariser-model").textContent).toBe("your chat model");
      expect(screen.getByText(/· the default/)).toBeTruthy();
      expect(screen.queryByText("Local")).toBeNull();
      expect(screen.queryByText("Cloud")).toBeNull();
      expect(screen.queryByText(/read-only|local only/i)).toBeNull();
      expect(screen.queryByRole("button", { name: /Use the default/ })).toBeNull();
      expect((screen.getByRole("combobox", { name: "model for Summariser" }) as HTMLElement).textContent).toMatch(/your chat model/);
    });

    it("says the chat waits while the summary is written and that a faster model shortens it, and names no model for the owner", () => {
      drawS();
      const hint = screen.getByText(/the chat waits while it writes/);
      expect(hint.textContent).toMatch(/Until you pick one it is your chat model; a faster model makes the wait shorter/);
      expect(hint.textContent).not.toMatch(/haiku|sonnet|opus|gemini|llama|qwen/i);
      expect(screen.getByTestId("summariser-model").textContent).toBe("your chat model");
    });

    it("names the model the owner picked, local or cloud, and offers the way back", () => {
      drawS({ value: "anthropic/haiku", source: "set" });
      expect(screen.getByTestId("summariser-model").textContent).toBe("anthropic/haiku");
      expect(screen.getByText("Cloud")).toBeTruthy();
      expect(screen.queryByText(/· the default/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Use the default for Summariser" }));
      expect(reset).toHaveBeenCalledOnce();
    });

    it("writes a pick through its own lever, cloud included", async () => {
      drawS();
      fireEvent.click(screen.getByRole("combobox", { name: "model for Summariser" }));
      const list = await screen.findByRole("listbox", { name: "Models" });
      fireEvent.click(await within(list).findByRole("option", { name: "anthropic/haiku" }));
      await waitFor(() => expect(save).toHaveBeenCalledWith("models.summariser", "anthropic/haiku"));
    });
  });
});

describe("role table", () => {
  const ROWS = [
    { role: "chat", setting: "set", answers: ["custom/claude-haiku-4-5"], why: "the chat chain in Settings → Models", why_more: "", last_used: null },
    { role: "reader", setting: "auto", answers: ["custom/claude-haiku-4-5"], why: "nothing is set, so auto answers: your chat model, claude-haiku-4-5",
      why_more: "", last_used: { model: "qwen2.5:7b", ts: 1_763_400_000_000 } },
    { role: "background", setting: "auto", answers: ["ollama-local/qwen2.5:7b"], why: "nothing is set, so auto answers: qwen2.5:7b, on this machine",
      why_more: "background work reads text an attacker can influence, so a model on this machine is the default", last_used: null },
    { role: "utility", setting: "auto", answers: [], why: "no local model is installed for utility work", why_more: "", last_used: null },
  ];

  describe("the role table", () => {
    it("names the model each role resolves to now, and says why in one clause with the rest on hover", () => {
      render(<RoleTable rows={ROWS} />);
      expect(screen.getByTestId("role-reader-answers").textContent).toBe("claude-haiku-4-5");
      expect(screen.getByTestId("role-reader").textContent).toContain("nothing is set, so auto answers");
      expect(screen.getByTestId("role-reader").textContent).not.toContain("your chat model");
      expect(screen.getByTestId("role-reader").textContent).toContain("qwen2.5:7b");
      expect(screen.getByTestId("role-background").textContent).not.toContain("attacker can influence");
      expect(screen.getByTitle(/attacker can influence/)).toBeTruthy();
      expect(screen.getByTestId("role-utility-answers").textContent).toBe("nobody");
    });

    it("draws nothing when the table did not load", () => {
      const { container } = render(<RoleTable rows={[]} />);
      expect(container.textContent).toBe("");
    });

    it("writes a role's thinking through its own lever and shows what the table read back", () => {
      const save = vi.fn(() => Promise.resolve());
      const effort = (value: string, refused = false) => ({ key: "models.effort.chat", value, auto_means: "low", refused });
      const { rerender } = render(<RoleTable rows={[{ ...ROWS[0]!, effort: effort("auto") }]} save={save} />);
      const select = screen.getByRole("combobox", { name: "Thinking for Chat" }) as HTMLSelectElement;
      expect(select.value).toBe("auto");
      expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Auto (low)", "Off", "Low", "Medium", "High"]);
      fireEvent.change(select, { target: { value: "high" } });
      expect(save).toHaveBeenCalledWith("models.effort.chat", "high");
      rerender(<RoleTable rows={[{ ...ROWS[0]!, effort: effort("high", true) }]} save={save} />);
      expect((screen.getByRole("combobox", { name: "Thinking for Chat" }) as HTMLSelectElement).value).toBe("high");
      expect(screen.getByTestId("role-not-taken").textContent).toBe("* this model does not take the setting");
    });

    it("says 'this model does not take the setting' once under the table, and marks each row it holds for with a star", () => {
      const effort = (refused: boolean) => ({ key: "models.effort.x", value: "auto", auto_means: "low", refused });
      render(<RoleTable rows={[{ ...ROWS[0]!, effort: effort(true) }, { ...ROWS[1]!, effort: effort(true) }, { ...ROWS[2]!, effort: effort(false) }]} />);
      expect(screen.getAllByText(/does not take the setting/), "the words are drawn once, not in each cell").toHaveLength(1);
      expect(screen.getByTestId("role-table").textContent, "and not inside the table at all").not.toContain("does not take the setting");
      const stars = screen.getAllByRole("img", { name: "this model does not take the setting" });
      expect(stars.map((star) => star.closest("tr")!.getAttribute("data-testid"))).toEqual(["role-chat", "role-reader"]);
    });

    it("says nothing under the table when every model takes the setting", () => {
      render(<RoleTable rows={[{ ...ROWS[0]!, effort: { key: "models.effort.chat", value: "auto", auto_means: "low", refused: false } }]} />);
      expect(screen.queryByTestId("role-not-taken")).toBeNull();
      expect(screen.queryByRole("img")).toBeNull();
    });
  });

  describe("a backup the owner never kept", () => {
    const chain: Setting = { key: "models.chain", label: "Chat", help: "", kind: "list", unit: "", minimum: null, maximum: 8, source: "set",
      choices: ["custom/claude-haiku-4-5", "ollama-local/qwen2.5:7b"], value: ["custom/claude-haiku-4-5", "ollama-local/qwen2.5:7b"] };

    it("is its own row, Not in use yet, never 'if the one above fails', with Use as fallback and Remove each writing the chain", () => {
      mocks.api.mockResolvedValue({});
      const save = vi.fn(() => Promise.resolve({}));
      render(<ChainRow row={chain} save={save} name="chat chain" held={["ollama-local/qwen2.5:7b"]} />);
      const rows = within(screen.getByTestId("model-chain")).getAllByRole("listitem");
      expect(rows[1]!.textContent).toContain("Not in use yet");
      expect(screen.queryByText(/if the one above fails/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Use ollama-local/qwen2.5:7b as a fallback" }));
      expect(save).toHaveBeenCalledWith("models.chain", ["custom/claude-haiku-4-5", "ollama-local/qwen2.5:7b"]);
      expect(within(rows[1]!).getByRole("button", { name: "remove ollama-local/qwen2.5:7b from the chat chain" }).textContent).toBe("Remove");
      fireEvent.click(within(rows[1]!).getByRole("button", { name: "remove ollama-local/qwen2.5:7b from the chat chain" }));
      expect(save).toHaveBeenCalledWith("models.chain", ["custom/claude-haiku-4-5"]);
    });

    it("undoes Use as fallback by writing the chain as it answered before, without the backup", async () => {
      mocks.api.mockResolvedValue({});
      const save = vi.fn(() => Promise.resolve({}));
      render(<ChainRow row={chain} save={save} name="chat chain" held={["ollama-local/qwen2.5:7b"]} />);
      fireEvent.click(screen.getByRole("button", { name: "Use ollama-local/qwen2.5:7b as a fallback" }));
      const toast = await screen.findByTestId("chain-undo-toast");
      fireEvent.click(within(toast).getByRole("button", { name: "Undo" }));
      expect(save).toHaveBeenLastCalledWith("models.chain", ["custom/claude-haiku-4-5"]);
    });

    it("says a kept backup answers if the one above fails", () => {
      mocks.api.mockResolvedValue({});
      render(<ChainRow row={chain} save={vi.fn()} name="chat chain" />);
      expect(screen.getByText(/if the one above fails/)).toBeTruthy();
      expect(screen.queryByText("Not in use yet")).toBeNull();
    });
  });
});

describe("window", () => {
  beforeEach(() => { mocks.api.mockReset(); mocks.api.mockResolvedValue({}); });

  const CUSTOM = { slug: "custom", name: "Custom", group: "custom", base_url: "https://shim.example/v1", needs_key: true, has_key: true,
                   endpoint_source: "approved", on_machine: false, state: "ready" } as Provider;
  /* A provider whose address is not in the form: its Save has nothing to send until a key or a window is staged. */
  const SHIM = { slug: "shim", name: "Shim", group: "hosted", needs_key: true, has_key: true, endpoint_source: "approved", on_machine: false, state: "ready" } as Provider;
  const ASSUMED = { tokens: null, source: "assumed", assumed: 32768, owner: null } as const;

  function sheet(models: { id: string; window?: unknown }[], reload = vi.fn(), onDone = vi.fn(), row: Provider = CUSTOM) {
    const listing = { data: { models }, error: null, loading: false, first: false, reload } as never;
    render(<ProviderSheet row={row} word="Custom" listing={listing} ids={models.map((m) => m.id)} onChain={vi.fn()} onClose={vi.fn()} onDone={onDone} />);
    return { reload, onDone };
  }
  const SAVE = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
  const BOX = (id = "claude/sonnet") => screen.getByLabelText(`window of ${id}, in tokens`);
  const open = (id = "claude/sonnet") => fireEvent.click(screen.getByRole("button", { name: `Set the window of ${id}` }));

  describe("the words", () => {
    it("say who gave the window, and the assumed one as assumed", () => {
      expect(windowWords({ tokens: 200000, source: "owner", assumed: 32768, owner: 200000 })).toBe("window 200,000 · set by you");
      expect(windowWords({ tokens: 131072, source: "listed", assumed: 32768, owner: null })).toBe("window 131,072 · from the endpoint");
      expect(windowWords(ASSUMED)).toBe("window not published · assumed 32,768");
    });
  });

  describe("a provider's model rows", () => {
    it("show the assumed window on a model whose endpoint publishes none", () => {
      sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      const list = within(screen.getByRole("list", { name: "models and their windows" }));
      expect(list.getByText("window not published · assumed 32,768")).toBeTruthy();
    });

    it("write the owner's window only when the sheet's own Save is pressed, send it for that model, read the listing again and close", async () => {
      const { reload, onDone } = sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      open();
      fireEvent.change(BOX(), { target: { value: "200,000" } });
      expect(mocks.api).not.toHaveBeenCalled();
      expect(screen.getByText("window 200,000 · set by you when you press Save")).toBeTruthy();
      fireEvent.click(SAVE());
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/providers/custom/window", { method: "POST", body: { model: "claude/sonnet", tokens: 200000 } }));
      await waitFor(() => expect(reload).toHaveBeenCalled());
      await waitFor(() => expect(onDone).toHaveBeenCalledWith("Window saved."));
      expect(mocks.api).not.toHaveBeenCalledWith("/providers/custom/enrol", expect.anything());
    });

    it("have no save button of their own: there is one save level", () => {
      sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      open();
      expect(screen.queryByRole("button", { name: /Save the window/ })).toBeNull();
      expect(screen.getAllByRole("button", { name: /^Save/ })).toHaveLength(1);
    });

    it("do not save a window that is not a whole number", () => {
      sheet([{ id: "claude/sonnet", window: ASSUMED }], vi.fn(), vi.fn(), SHIM);
      open();
      expect(SAVE().disabled).toBe(true);
      fireEvent.change(BOX(), { target: { value: "lots" } });
      expect(SAVE().disabled).toBe(true);
      expect(screen.getByText("a whole number of tokens")).toBeTruthy();
      fireEvent.change(BOX(), { target: { value: "65536" } });
      expect(SAVE().disabled).toBe(false);
    });

    it("take the owner's window back with null, when Save is pressed", async () => {
      sheet([{ id: "claude/sonnet", window: { tokens: 200000, source: "owner", assumed: 32768, owner: 200000 } }]);
      expect(screen.getByText("window 200,000 · set by you")).toBeTruthy();
      open();
      fireEvent.click(screen.getByRole("button", { name: "Take back the window you set for claude/sonnet" }));
      expect(mocks.api).not.toHaveBeenCalled();
      expect(screen.getByText("your number is taken back when you press Save")).toBeTruthy();
      fireEvent.click(SAVE());
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/providers/custom/window", { method: "POST", body: { model: "claude/sonnet", tokens: null } }));
    });

    it("drop what was typed when Cancel is pressed", () => {
      sheet([{ id: "claude/sonnet", window: ASSUMED }], vi.fn(), vi.fn(), SHIM);
      open();
      fireEvent.change(BOX(), { target: { value: "200000" } });
      expect(SAVE().disabled).toBe(false);
      fireEvent.click(screen.getByRole("button", { name: "Cancel the window of claude/sonnet" }));
      expect(SAVE().disabled).toBe(true);
      expect(screen.getByText("window not published · assumed 32,768")).toBeTruthy();
    });

    it("say what the server refused, in its words and in plain type, and keep the number to try again", async () => {
      mocks.api.mockRejectedValue(new Error("a window is a whole number of tokens from 4,096 to 10,000,000"));
      const { onDone } = sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      open();
      fireEvent.change(BOX(), { target: { value: "100" } });
      fireEvent.click(SAVE());
      const refused = await screen.findByRole("alert");
      expect(refused.textContent).toMatch(/from 4,096 to 10,000,000/);
      expect(refused.className).not.toContain("font-mono");
      expect(onDone).not.toHaveBeenCalled();
      expect(screen.getByText("window 100 · set by you when you press Save")).toBeTruthy();
    });

    it("put the cursor in the box as it opens, so a number can be typed at once", () => {
      sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      open();
      expect(document.activeElement).toBe(BOX());
    });

    it("say it is saved with the form's own Save", () => {
      sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      open();
      expect(screen.getByText(/Saved with this form's Save/)).toBeTruthy();
    });

    it("draw a model on this machine as before, with no window and no control", () => {
      sheet([{ id: "qwen3.8" }]);
      expect(screen.queryByRole("list", { name: "models and their windows" })).toBeNull();
      expect(screen.queryByRole("button", { name: /Set the window/ })).toBeNull();
      expect(screen.getByText("qwen3.8")).toBeTruthy();
    });
  });

  describe("the chat chain", () => {
    const row = { key: "models.chain", label: "Chat", help: "", kind: "list", unit: "", choices: ["custom/claude/sonnet", "ollama-local/qwen3.8"], minimum: null, maximum: 8,
                  value: ["custom/claude/sonnet", "ollama-local/qwen3.8"], source: "set" } as Setting;

    it("says each cloud member's window, and says nothing of one on this machine", async () => {
      mocks.api.mockImplementation((path: string) => Promise.resolve(path === "/models/chain" ? { chain: [
        { model: "custom/claude/sonnet", available: true, answers_now: true, window: ASSUMED },
        { model: "ollama-local/qwen3.8", available: true, answers_now: false }] } : {}));
      render(<MemoryRouter><ChainRow row={row} save={vi.fn()} name="chat chain" /></MemoryRouter>);
      expect(await screen.findByText("window not published · assumed 32,768")).toBeTruthy();
      expect(screen.getAllByText(/window /)).toHaveLength(1);
    });
  });

  describe("inside the provider sheet's own form", () => {
    it("Enter in the box is the form's own Save: it writes the window through that one save and never sends the sheet's Connect twice", async () => {
      sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      open();
      const box = BOX();
      fireEvent.change(box, { target: { value: "200000" } });
      fireEvent.keyDown(box, { key: "Enter" });
      expect(mocks.api).not.toHaveBeenCalled();                         // the key writes nothing itself
      fireEvent.submit(box.closest("form")!);
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/providers/custom/window", { method: "POST", body: { model: "claude/sonnet", tokens: 200000 } }));
      expect(mocks.api).not.toHaveBeenCalledWith("/providers/custom/enrol", expect.anything());
    });

    it("a window and a new key go in the same Save: the window first, then the key", async () => {
      const { onDone } = sheet([{ id: "claude/sonnet", window: ASSUMED }]);
      open();
      fireEvent.change(BOX(), { target: { value: "200000" } });
      fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-new" } });
      fireEvent.click(SAVE());
      await waitFor(() => expect(onDone).toHaveBeenCalled());
      expect(mocks.api.mock.calls.map((c) => c[0])).toEqual(["/providers/custom/window", "/providers/custom/enrol"]);
      expect(onDone.mock.calls[0]![0]).toContain("Window saved.");
    });
  });
});

describe("embedder", () => {
  const on = (overrides: Partial<Setting> = {}): Setting => ({
    key: "models.embedder_on", label: "Find notes by meaning", kind: "bool", unit: "", choices: [], minimum: null, maximum: null, value: true, source: "default",
    help: "Finds a note by what it says, not only by its words: a question about the car service finds the garage invoice. It runs on this machine and your notes are never sent out for it.", ...overrides,
  });
  const model = (overrides: Partial<Setting> = {}): Setting => ({
    key: "models.embedder", label: "Embedding model", kind: "enum", unit: "", choices: ["nomic-embed-text"], minimum: null, maximum: null, value: "nomic-embed-text", source: "default",
    help: "The model on this machine that turns a note into numbers for meaning search. Changing it makes the notes be embedded again.", ...overrides,
  });

  const draw = (props: { on?: Partial<Setting>; model?: Partial<Setting>; health?: EmbedderHealth } = {}, save = vi.fn().mockResolvedValue(undefined)) => {
    render(<ul><EmbedderRow on={on(props.on)} model={model(props.model)} save={save} health={props.health} /></ul>);
    return save;
  };

  describe("the embedder row", () => {
    it("is on by default, names the model it uses and says it is the default", () => {
      draw();
      const row = screen.getByRole("switch", { name: "Find notes by meaning" });
      expect(row.getAttribute("aria-checked")).toBe("true");
      expect(screen.getByTestId("embedder-model").textContent).toBe("nomic-embed-text");
      expect(screen.getByText("the default")).toBeTruthy();
      expect(screen.queryByRole("group", { name: "embedding model" }), "one model: nothing to pick").toBeNull();
    });

    it("switches off by saving false and on again by saving true", async () => {
      const save = draw();
      fireEvent.click(screen.getByRole("switch"));
      expect(save).toHaveBeenCalledWith("models.embedder_on", false);
      cleanup();
      const again = draw({ on: { value: false, source: "set" } });
      expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("false");
      expect(screen.queryByText("the default")).toBeNull();
      fireEvent.click(screen.getByRole("switch"));
      expect(again).toHaveBeenCalledWith("models.embedder_on", true);
    });

    it("offers the other embedders of this machine as a switch and saves a pick as itself", () => {
      const save = draw({ model: { choices: ["nomic-embed-text", "mxbai-embed-large"] } });
      const group = within(screen.getByRole("group", { name: "embedding model" }));
      expect(group.getAllByRole("button").map((b) => [b.textContent, b.getAttribute("aria-pressed")])).toEqual([["nomic-embed-text", "true"], ["mxbai-embed-large", "false"]]);
      fireEvent.click(group.getByRole("button", { name: "mxbai-embed-large" }));
      expect(save).toHaveBeenCalledWith("models.embedder", "mxbai-embed-large");
    });

    it("says why when the choice was not saved", async () => {
      draw({}, vi.fn().mockRejectedValue(new Error("the settings could not be written")));
      fireEvent.click(screen.getByRole("switch"));
      await waitFor(() => expect(screen.getByRole("alert").textContent).toMatch(/^Not saved: .*could not be written/));
    });

    it("says how many claims have a vector, a model that is not pulled, and the last failure while some have none", () => {
      draw({ health: { on: true, model: "nomic-embed-text", present: false, done: 74, total: 80, last_error: { reason: "nomic-embed-text did not embed: down", at: 1 } } });
      const said = screen.getByTestId("embedder-health").textContent;
      expect(said).toContain("74 of 80 claims searchable by meaning.");
      expect(said).toContain("ollama pull nomic-embed-text");
      expect(said).toContain("Last error: nomic-embed-text did not embed: down");
      cleanup();
      draw({ health: { on: true, model: "nomic-embed-text", present: true, done: 80, total: 80, last_error: { reason: "old", at: 1 } } });
      expect(screen.getByTestId("embedder-health").textContent).toBe("80 of 80 claims searchable by meaning.");
    });
  });
});

describe("the vault's list of chosen models", () => {
  it("names the model settings file that does not read, and Reset model choices goes through its password-gated route", async () => {
    mocks.api.mockImplementation(() => Promise.resolve({ set_aside: "routing.json.reset-20261118T000000Z-001" }));
    const changed = vi.fn();
    render(<ChosenNotes chosen={{ routing_unreadable: "/policy/routing.json" }} changed={changed} />);
    expect(screen.getByText("/policy/routing.json")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Reset model choices" }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(mocks.api).toHaveBeenCalledWith("/models/reset", { method: "POST", body: {} });
    expect(await screen.findByText(/kept as routing.json.reset-/)).toBeTruthy();
  });

  it("offers an installed model for auto and a refused model to choose, each through its own source", async () => {
    mocks.api.mockImplementation(() => Promise.resolve({}));
    const changed = vi.fn();
    render(<ChosenNotes changed={changed} chosen={{ routing_unreadable: null, offers: [{ slug: "ollama-local", model: "qwen2.5:14b-instruct" }],
      refused: [{ slug: "freellmapi", model: "gemini-3.5-flash", said_role: "chat", count: 10, last_ms: 2 }] }} />);
    expect(screen.getByText("qwen2.5:14b-instruct is installed on this machine. Use it for auto?")).toBeTruthy();
    expect(screen.getByText("10 calls asked for gemini-3.5-flash on freellmapi (chat), which you have not chosen.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Use qwen2.5:14b-instruct for auto" }));
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
    expect(mocks.api).toHaveBeenCalledWith("/models/choose", { method: "POST", body: { slug: "ollama-local", model: "qwen2.5:14b-instruct", source: "auto" } });
    fireEvent.click(screen.getByRole("button", { name: "Choose gemini-3.5-flash on freellmapi" }));
    /* A refused row is a name the agent sent that nobody chose, so one tap only warns; the choice is a second, password-gated tap. */
    expect(screen.getByTestId("chosen-refused-warning").textContent).toContain("The agent asked for this model; you never chose it.");
    expect(mocks.api).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Choose gemini-3.5-flash on freellmapi anyway" }));
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(2));
    expect(mocks.api).toHaveBeenCalledWith("/models/choose", { method: "POST", body: { slug: "freellmapi", model: "gemini-3.5-flash", source: "choose" } });
  });

  const VAULT = { routing_unreadable: null, vault: true, enforce: false, refilled_from: null,
    pairs: [{ slug: "ollama-local", model: "qwen2.5:7b-instruct", roles: ["reader", "utility"] }, { slug: "anthropic", model: "claude-haiku-5", roles: [] }],
    refused: [{ slug: "freellmapi", model: "gemini-3.5-flash", said_role: "chat", count: 10, last_ms: 2 }] };

  it("ships the switch off and says so; turning it on lists what it would refuse and waits for Turn on", async () => {
    mocks.api.mockImplementation(() => Promise.resolve({ enforce: true }));
    const changed = vi.fn();
    render(<ChosenNotes chosen={VAULT} changed={changed} />);
    expect(screen.getByText("Off, as it ships: a call for a model not on your list is counted, not refused.")).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Refuse models I did not choose" }));
    const sheet = screen.getByTestId("refuse-confirm");
    expect(sheet.textContent).toContain("This model will be refused:");
    expect(sheet.textContent).toContain("gemini-3.5-flash on freellmapi");
    expect(mocks.api).not.toHaveBeenCalled();
    fireEvent.click(within(sheet).getByRole("button", { name: "Turn on" }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(mocks.api).toHaveBeenCalledWith("/models/enforce", { method: "POST", body: { on: true } });
  });

  it("says a list set aside turned refusing off, and names the kept file", () => {
    render(<ChosenNotes chosen={{ ...VAULT, refilled_from: "chosen-models.json.corrupt-20261118T000000Z-001" }} changed={() => undefined} />);
    expect(screen.getByTestId("refuse-set-aside").textContent).toContain("chosen-models.json.corrupt-20261118T000000Z-001");
  });

  it("folds the list calls may use: Remove on a model no job uses, the job's name on one in use", async () => {
    mocks.api.mockImplementation(() => Promise.resolve({ removed: ["anthropic", "claude-haiku-5"] }));
    const changed = vi.fn();
    render(<ChosenNotes chosen={VAULT} changed={changed} />);
    fireEvent.click(screen.getByTestId("chosen-list"));
    const [used, free] = screen.getAllByTestId("chosen-pair");
    expect(used.textContent).toContain("Used by Page reader, Utility");
    expect(within(used).queryByRole("button")).toBeNull();
    fireEvent.click(within(free).getByRole("button", { name: "Remove claude-haiku-5 on anthropic" }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    expect(mocks.api).toHaveBeenCalledWith("/models/unchoose", { method: "POST", body: { slug: "anthropic", model: "claude-haiku-5" } });
  });

  it("draws nothing while the file reads", () => {
    const { container } = render(<ChosenNotes chosen={{ routing_unreadable: null }} changed={() => undefined} />);
    expect(container.textContent).toBe("");
  });
});
