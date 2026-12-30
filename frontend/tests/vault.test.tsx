/* The Vault (`/vault`): each installed plugin's typed secrets and every other held entry, with their kind, scope and last use, and Add, Replace and
 * Forget. The world answers as the API does: `GET /plugins`, `GET /plugins/{name}` (the secrets its spec names), `GET /vault` (what is held), the
 * plugin's `POST …/secrets`, the vault's `PUT` and `DELETE /vault/{kind}/{name}` and `GET /vault/audit`. A value is typed once and appears in no
 * answer and no later render. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/kernel/lib/api";
import Plugins from "../src/surfaces/plugins/Plugins";
import Vault from "../src/surfaces/vault/Vault";
import { mocks } from "./kit";
vi.mock("../src/kernel/lib/api", async (real) => ({ ...(await real<object>()), api: (await import("./kit")).mocks.api }));

const TYPED = "ghp_typed_once_and_never_shown_again";
const USED = Date.UTC(2026, 10, 4, 10, 12);

const row = (name: string, title: string) => ({ name, title, kind: "mcp_server", state: "installed", tier: "medium", servers: [], skills: [] });
const detail = (name: string, title: string, secrets: Record<string, unknown>[]) => ({ ...row(name, title), tools: [], hosts: [], secrets });
const token = (name: string) => ({ name, kind: "token", held: false });
const entry = (service: string, over: Record<string, unknown> = {}) => ({
  id: `secret:${service}`, service, kind: "secret", scoped_to: [`room:${service}`], state: "held", version: 1, created_ms: 1, last_used_ms: null, ...over });

const AUDIT = { name: null, rows: [], chain: { state: "verified", rows: 3, break_at: null, anchor: "unanchored", findings: [], checked_ms: 1 } };

type Init = { method?: string; body?: unknown };
type World = { entries: Record<string, unknown>[]; plugins: Record<string, unknown>[]; details: Record<string, Record<string, unknown>> };

const GITHUB = detail("github", "GitHub", [token("github-token")]);

/** One world: the vault's entries move when a write lands, so the page's re-read shows what the server holds. */
function serve(world: Partial<World> = {}, over: { post?: (path: string, body: unknown) => Promise<unknown>; put?: (path: string, body: unknown) => Promise<unknown>; del?: (path: string) => Promise<unknown> } = {}) {
  const now: World = {
    entries: [entry("github-token", { last_used_ms: USED })],
    plugins: [row("github", "GitHub"), row("google-workspace", "Google Workspace")],
    details: { github: GITHUB, "google-workspace": detail("google-workspace", "Google Workspace", [{ name: "google-token", kind: "oauth", held: true }]) },
    ...world,
  };
  mocks.api.mockReset();
  mocks.api.mockImplementation((path: string, init?: Init) => {
    if (init?.method === "POST" && path.endsWith("/secrets")) {
      const name = (init.body as { name: string }).name;
      return (over.post ?? (() => Promise.resolve({ name, held: true })))(path, init.body).then((answer) => {
        now.entries = [...now.entries.filter((e) => e.service !== name), entry(name)];
        return answer;
      });
    }
    if (init?.method === "PUT") {
      const [, , kind, raw] = path.split("/");
      const name = decodeURIComponent(raw ?? "");
      return (over.put ?? (() => Promise.resolve({ id: `${kind}:${name}`, kind, service: name, held: true, version: 2 })))(path, init.body).then((answer) => {
        now.entries = now.entries.map((e) => (e.service === name ? { ...e, last_used_ms: null } : e));
        return answer;
      });
    }
    if (init?.method === "DELETE") {
      const name = decodeURIComponent(path.split("/").pop() ?? "");
      return (over.del ?? (() => Promise.resolve({ id: `secret:${name}`, kind: "secret", service: name, held: false, forgotten: true })))(path).then((answer) => {
        now.entries = now.entries.map((e) => (e.service === name ? { ...e, state: "revoked" } : e));
        return answer;
      });
    }
    if (path.startsWith("/vault/audit")) return Promise.resolve(AUDIT);
    if (path === "/plugins") return Promise.resolve(now.plugins);
    if (path === "/vault") return Promise.resolve({ entries: now.entries });
    const one = /^\/plugins\/([^/]+)$/.exec(path);
    if (one && now.details[one[1]!]) return Promise.resolve(now.details[one[1]!]);
    return Promise.reject(new ApiError(404, "No connector by that name."));
  });
  return now;
}

const visit = (path = "/vault") =>
  render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/vault" element={<Vault />} /><Route path="/plugins/*" element={<Plugins />} />
  </Routes></MemoryRouter>);
const writes = () => mocks.api.mock.calls.filter(([, init]) => init?.method === "POST" || init?.method === "PUT" || init?.method === "DELETE");
const listed = async () => within(await screen.findByRole("list", { name: "secrets" }));

beforeEach(() => { mocks.api.mockReset(); });

describe("the list", () => {
  it("names each typed secret with its connector, kind, scope and last use, and lists a connector's sign-in as one to reconnect", async () => {
    serve();
    visit();
    const tokens = await listed();
    expect(tokens.getByText("github-token")).toBeTruthy();
    expect(tokens.getByText("token")).toBeTruthy();
    expect(tokens.queryByText("Missing")).toBeNull();
    expect(tokens.getByRole("link", { name: "GitHub" }).getAttribute("href")).toBe("/plugins/github");
    expect(tokens.getByText(/a file in its sandbox, lent when it starts/)).toBeTruthy();
    expect(tokens.getByText(/last used/)).toBeTruthy();
    expect(tokens.queryByText(/never used/)).toBeNull();
    const signin = tokens.getByText("google-token").closest("li")!;
    expect(within(signin).getByText("sign-in")).toBeTruthy();
    expect(within(signin).getByRole("button", { name: /^(Reconnect|Connect) google-token$/ })).toBeTruthy();
    expect(within(signin).queryByRole("button", { name: /^(Replace|Forget) / })).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Vault");
  });

  it("says a held secret that was never read has never been used", async () => {
    serve({ entries: [entry("github-token")] });
    visit();
    expect((await listed()).getByText(/never used/)).toBeTruthy();
  });

  it("offers Add for a name the vault does not hold and Replace and Forget for one it does", async () => {
    serve({ entries: [], details: { github: GITHUB, "google-workspace": detail("google-workspace", "Google Workspace", []) } });
    visit();
    const tokens = await listed();
    expect(tokens.getByText("Missing")).toBeTruthy();
    expect(tokens.getByRole("button", { name: "Add github-token" })).toBeTruthy();
    expect(tokens.queryByRole("button", { name: /Replace|Forget/ })).toBeNull();
  });

  it("does not list a forgotten name as held", async () => {
    serve({ entries: [entry("github-token", { state: "revoked" })] });
    visit();
    const tokens = await listed();
    expect(tokens.getByText("Missing")).toBeTruthy();
    expect(tokens.queryByRole("button", { name: /Forget/ })).toBeNull();
  });

  it("lists a held name that no installed connector names, with Replace and Forget", async () => {
    serve({ entries: [entry("github-token"), entry("old-token")] });
    visit();
    const tokens = await listed();
    expect(tokens.getByText("old-token")).toBeTruthy();
    expect(tokens.getByText(/no installed connector names it/)).toBeTruthy();
    expect(tokens.getByRole("button", { name: "Forget old-token" })).toBeTruthy();
    expect(tokens.getByRole("button", { name: "Replace old-token" })).toBeTruthy();
  });

  it("lists only a name under the sandbox mount: another mount labelled secret is not a connector's token", async () => {
    serve({ entries: [entry("github-token"), entry("stray", { scoped_to: ["mount:stray"] })] });
    visit();
    const tokens = await listed();
    expect(tokens.getByText("github-token")).toBeTruthy();
    expect(tokens.queryByText("stray")).toBeNull();
  });

  it("says so when no connector names a token", async () => {
    serve({ entries: [], details: { github: detail("github", "GitHub", []), "google-workspace": detail("google-workspace", "Google Workspace", []) } });
    visit();
    expect(await screen.findByText("The vault is empty.")).toBeTruthy();
  });

  it("leaves out an install on its way, which has no spec to name a secret", async () => {
    serve({ plugins: [row("github", "GitHub"), { ...row("notes", "Notes"), state: "installing", job: "j1" }] });
    visit();
    await listed();
    expect(mocks.api).not.toHaveBeenCalledWith("/plugins/notes");
  });
});

describe("Add and Replace", () => {
  it("Add posts the value once to the connector's own door, shows it nowhere, and the re-read says it is held", async () => {
    serve({ entries: [] });
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Add github-token" }));
    const field = screen.getByLabelText("Value for github-token") as HTMLInputElement;
    expect(field.type).toBe("password");
    expect(field.autocomplete).toBe("off");
    expect(screen.getByText("goes to the vault; not shown again")).toBeTruthy();
    fireEvent.change(field, { target: { value: TYPED } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("button", { name: "Replace github-token" })).toBeTruthy();
    expect(writes()).toEqual([["/plugins/github/secrets", { method: "POST", body: { name: "github-token", value: TYPED } }]]);
    expect(screen.getByText("Stored github-token. It is not shown again.")).toBeTruthy();
    expect(screen.queryByLabelText(/Value for/)).toBeNull();
    expect(document.body.innerHTML).not.toContain(TYPED);
  });

  it("Replace is the same door with a new value, and Escape writes nothing", async () => {
    serve();
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Replace github-token" }));
    fireEvent.change(screen.getByLabelText("New value for github-token"), { target: { value: TYPED } });
    fireEvent.keyDown(screen.getByLabelText("New value for github-token"), { key: "Escape" });
    expect(screen.queryByLabelText("New value for github-token")).toBeNull();
    expect(writes()).toEqual([]);
    expect(document.body.innerHTML).not.toContain(TYPED);

    fireEvent.click(screen.getByRole("button", { name: "Replace github-token" }));
    expect((screen.getByLabelText("New value for github-token") as HTMLInputElement).value).toBe("");
    fireEvent.change(screen.getByLabelText("New value for github-token"), { target: { value: TYPED } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toEqual(["/plugins/github/secrets", { method: "POST", body: { name: "github-token", value: TYPED } }]);
    await waitFor(() => expect(screen.queryByLabelText(/New value for/)).toBeNull());
  });

  it("will not save an empty value", async () => {
    serve();
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Replace github-token" }));
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("New value for github-token"), { target: { value: "   " } });
    expect(save.disabled).toBe(true);
    expect(writes()).toEqual([]);
  });

  it("shows the server's refusal in its own words and keeps the field open for another try", async () => {
    serve({}, { post: () => Promise.reject(new ApiError(409, "github is off: its files are missing. Add it again.")) });
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Replace github-token" }));
    fireEvent.change(screen.getByLabelText("New value for github-token"), { target: { value: TYPED } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Not stored: github is off: its files are missing. Add it again.");
    expect(screen.getByLabelText("New value for github-token")).toBeTruthy();
    expect(document.body.textContent).not.toContain(TYPED);
  });

  it("takes the last write's remark down when the next one starts", async () => {
    serve();
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Replace github-token" }));
    fireEvent.change(screen.getByLabelText("New value for github-token"), { target: { value: TYPED } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Stored github-token. It is not shown again.")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Forget github-token" }));
    fireEvent.click(screen.getByRole("button", { name: "Forget github-token" }));
    expect(await screen.findByText("Forgot github-token.")).toBeTruthy();
    expect(screen.queryByText(/^Stored/)).toBeNull();
  });

  it("does not take an answer that does not say the vault holds it", async () => {
    serve({}, { post: () => Promise.resolve({ name: "github-token" }) });
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Replace github-token" }));
    fireEvent.change(screen.getByLabelText("New value for github-token"), { target: { value: TYPED } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toContain("the vault did not say it holds it");
    expect(screen.queryByText(/^Stored/)).toBeNull();
  });
});

describe("Forget", () => {
  it("names what stops working before it writes anything, and Keep writes nothing", async () => {
    serve();
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget github-token" }));
    expect(writes()).toEqual([]);
    expect(screen.getByText(/GitHub cannot start until you add it again/)).toBeTruthy();
    expect(screen.getByText(/A sandbox that is running keeps its copy until it stops/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Keep github-token" }));
    expect(writes()).toEqual([]);
    expect(await screen.findByRole("button", { name: "Forget github-token" })).toBeTruthy();
    expect(screen.queryByText(/cannot start/)).toBeNull();
  });

  it("Escape is a Keep", async () => {
    serve();
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget github-token" }));
    fireEvent.keyDown(screen.getByRole("group", { name: "Forget github-token" }), { key: "Escape" });
    expect(writes()).toEqual([]);
    expect(screen.queryByRole("group", { name: "Forget github-token" })).toBeNull();
  });

  it("the tap that confirms deletes the vault's entry by name, and the row reads not held with Add", async () => {
    serve();
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget github-token" }));
    fireEvent.click(screen.getByRole("button", { name: "Forget github-token" }));
    expect(await screen.findByRole("button", { name: "Add github-token" })).toBeTruthy();
    expect(writes()).toEqual([["/vault/secret/github-token", { method: "DELETE" }]]);
    expect(screen.getByText("Forgot github-token.")).toBeTruthy();
    expect(screen.getByText("Missing")).toBeTruthy();
  });

  it("names every connector that shares the secret, since the vault holds one entry for the name", async () => {
    serve({
      plugins: [row("github", "GitHub"), row("linear", "Linear"), row("notes", "Notes")],
      entries: [entry("shared-token")],
      details: { github: detail("github", "GitHub", [token("shared-token")]), linear: detail("linear", "Linear", [token("shared-token")]),
        notes: detail("notes", "Notes", [token("shared-token")]) },
    });
    visit();
    const tokens = await listed();
    fireEvent.click(tokens.getAllByRole("button", { name: "Forget shared-token" })[0]!);
    expect(screen.getByText(/GitHub, Linear and Notes cannot start until you add it again/)).toBeTruthy();
  });

  it("says nothing stops working for a name no installed connector names, and the row goes once it is forgotten", async () => {
    serve({ entries: [entry("github-token"), entry("old-token")] });
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget old-token" }));
    expect(screen.getByText("No installed connector names it, so nothing stops working.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Forget old-token" }));
    await waitFor(() => expect(screen.queryByText("old-token")).toBeNull());
    expect(writes()).toEqual([["/vault/secret/old-token", { method: "DELETE" }]]);
    expect(screen.getByText("Forgot old-token.")).toBeTruthy();
  });

  it("says when the vault held nothing under the name, which is not an error", async () => {
    serve({}, { del: () => Promise.resolve({ id: "secret:github-token", kind: "secret", service: "github-token", held: false, forgotten: false }) });
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget github-token" }));
    fireEvent.click(screen.getByRole("button", { name: "Forget github-token" }));
    expect(await screen.findByText("The vault held nothing under github-token.")).toBeTruthy();
  });

  it("shows a refusal in the server's words and keeps the row held", async () => {
    serve({}, { del: () => Promise.reject(new ApiError(503, "the credential boundary is not answering")) });
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget github-token" }));
    fireEvent.click(screen.getByRole("button", { name: "Forget github-token" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Not forgotten: the credential boundary is not answering");
    expect(screen.queryByText("Missing")).toBeNull();
  });
});

describe("reading", () => {
  it("holds a skeleton while the first read is out", async () => {
    mocks.api.mockImplementation(() => new Promise(() => {}));
    visit();
    expect(screen.queryByRole("list", { name: "secrets" })).toBeNull();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Vault");
  });

  it("says in words what it is reading while the secrets are out, and the words go when the answer lands", async () => {
    serve();
    const world = mocks.api.getMockImplementation()!;
    let answer: (v: unknown) => void = () => {};
    mocks.api.mockImplementation((path: string, init?: Init) => (path === "/vault" ? new Promise((resolve) => { answer = resolve; }) : world(path, init)));
    visit();
    expect(screen.getByText("Reading the vault…").getAttribute("role")).toBe("status");
    answer({ entries: [] });
    await waitFor(() => expect(screen.queryByText("Reading the vault…")).toBeNull());
  });

  it("says in words what it is reading while the record is out on the audit page (a hundred thousand rows take seconds), and the words go when the answer lands", async () => {
    serve();
    const world = mocks.api.getMockImplementation()!;
    let answer: (v: unknown) => void = () => {};
    mocks.api.mockImplementation((path: string, init?: Init) => (path.startsWith("/vault/audit") ? new Promise((resolve) => { answer = resolve; }) : world(path, init)));
    render(<MemoryRouter><Vault embedded /></MemoryRouter>);
    expect(screen.getByText("Checking the record…").getAttribute("role")).toBe("status");
    answer(AUDIT);
    expect(await screen.findByText("3 key events, record intact")).toBeTruthy();
    expect(screen.queryByText("Checking the record…")).toBeNull();
  });

  it("fails with the reason and a Retry that reads again", async () => {
    serve();
    mocks.api.mockImplementationOnce(() => Promise.reject(new ApiError(503, "the credential boundary is not answering")));
    visit();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not read the vault: the credential boundary is not answering");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await within(await screen.findByRole("list", { name: "secrets" })).findByText("github-token")).toBeTruthy();
  });

  it("gives a connector that cannot be read one row with a Retry, and the others still list and still forget", async () => {
    serve({
      plugins: [row("github", "GitHub"), row("linear", "Linear")],
      entries: [entry("linear-token", { last_used_ms: USED })],
      details: { github: GITHUB, linear: detail("linear", "Linear", [token("linear-token")]) },
    });
    let broken = true;
    const world = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: Init) =>
      path === "/plugins/github" && broken ? Promise.reject(new ApiError(500, "its store would not open")) : world(path, init));
    visit();
    const tokens = await listed();
    expect(tokens.getByRole("button", { name: "Retry GitHub" }).closest("li")?.textContent).toContain("GitHub: its tokens could not be read — its store would not open");
    expect(tokens.getByText("linear-token")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();

    broken = false;
    fireEvent.click(tokens.getByRole("button", { name: "Retry GitHub" }));
    expect(await screen.findByText("github-token")).toBeTruthy();
    expect(screen.queryByText(/could not be read/)).toBeNull();
  });

  it("forgets another connector's token while one connector cannot be read, and says the unread one may need it too", async () => {
    serve({
      plugins: [row("github", "GitHub"), row("linear", "Linear")],
      entries: [entry("linear-token")],
      details: { github: GITHUB, linear: detail("linear", "Linear", [token("linear-token")]) },
    });
    const world = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: Init) =>
      path === "/plugins/github" ? Promise.reject(new ApiError(500, "its store would not open")) : world(path, init));
    visit();
    fireEvent.click(await screen.findByRole("button", { name: "Forget linear-token" }));
    expect(screen.getByText(/Linear cannot start until you add it again\. A connector that could not be read may need it too\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Forget linear-token" }));
    expect(await screen.findByText("Forgot linear-token.")).toBeTruthy();
    expect(writes()).toEqual([["/vault/secret/linear-token", { method: "DELETE" }]]);
  });

  it("does not say nothing stops working for a held name while a connector cannot be read", async () => {
    serve({ entries: [entry("old-token")] });
    const world = mocks.api.getMockImplementation()!;
    mocks.api.mockImplementation((path: string, init?: Init) =>
      path === "/plugins/github" ? Promise.reject(new ApiError(500, "its store would not open")) : world(path, init));
    visit();
    const tokens = await listed();
    expect(tokens.getByText(/a connector that could not be read may name it/)).toBeTruthy();
    expect(tokens.queryByText(/no installed connector names it/)).toBeNull();
    fireEvent.click(tokens.getByRole("button", { name: "Forget old-token" }));
    expect(screen.getByText("A connector that could not be read may name it, so something may stop working.")).toBeTruthy();
    expect(screen.queryByText(/nothing stops working/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Forget old-token" }));
    expect(await screen.findByText("Forgot old-token.")).toBeTruthy();
    expect(writes()).toEqual([["/vault/secret/old-token", { method: "DELETE" }]]);
  });

  it("fails the page only when every read it cannot do without fails", async () => {
    serve();
    mocks.api.mockImplementation((path: string) => (path === "/vault" ? Promise.reject(new ApiError(503, "the credential boundary is not answering"))
      : Promise.resolve(path.startsWith("/vault/audit") ? AUDIT : [])));
    visit();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not read the vault: the credential boundary is not answering");
    expect(screen.queryByRole("list", { name: "secrets" })).toBeNull();
  });

  it("passes over a connector that went between the list and its page", async () => {
    serve({ plugins: [row("github", "GitHub"), row("gone", "Gone")] });
    visit();
    expect((await listed()).getByText("github-token")).toBeTruthy();
  });
});

describe("the way in", () => {
  it("/plugins/vault lands on the Vault, not on a connector named vault", async () => {
    serve();
    visit("/plugins/vault");
    expect((await screen.findByRole("heading", { level: 1, name: "Vault" })).textContent).toBe("Vault");
    expect(mocks.api).not.toHaveBeenCalledWith("/plugins/vault");
  });

  it("sends the old address to the door", async () => {
    serve();
    visit("/plugins/vault");
    expect((await listed()).getByText("github-token")).toBeTruthy();
    expect(mocks.api).not.toHaveBeenCalledWith("/plugins/vault");
  });

  it("never reads the word vault as a connector's name", async () => {
    serve();
    visit();
    await listed();
    expect(mocks.api).not.toHaveBeenCalledWith("/plugins/vault");
  });
});

describe("door", () => {
  const SECRET = "sk-typed-and-never-shown-again";
  const entry = (kind: string, service: string, over: Record<string, unknown> = {}) => ({
    id: `${kind}:${service}`, service, kind, scoped_to: ["inference"], state: "held", version: 1, created_ms: 1, last_used_ms: null, ...over });
  const GMAIL = entry("oauth_token", "gmail", { scoped_to: ["connector:gmail"], last_used_ms: 1_790_000_500_000 });
  const ANTHROPIC = entry("api_key", "anthropic");
  const FORGOTTEN = entry("api_key", "openai", { state: "revoked" });
  const BOX = entry("box_credential", "box-edge", { scoped_to: ["box-edge:box-edge"] });

  const log = (over: Record<string, unknown> = {}) => ({
    at_ms: 1_790_000_500_000, actor: "console", action: "get", path: "connectors/gmail", kind: "oauth_token", why: "full:GET /v1/vault", outcome: "ok", linked: true, ...over });
  const chain = (over: Record<string, unknown> = {}) => ({
    state: "verified", rows: 1204, break_at: null, anchor: "anchored", findings: [], checked_ms: 1_790_000_600_000, ...over });
  const CATALOG = { providers: [{ slug: "anthropic", name: "Anthropic", group: "cloud", needs_key: true, state: "needs-key" },
    { slug: "ollama", name: "Ollama", group: "local", needs_key: false, state: "ready" }] };

  type Init = { method?: string; body?: unknown };
  let entries: Record<string, unknown>[];
  let audit: (path: string) => unknown;
  let write: (path: string, init: Init) => Promise<unknown>;

  beforeEach(() => {
    entries = [GMAIL, ANTHROPIC, FORGOTTEN, BOX];
    audit = () => ({ name: null, rows: [log(), log({ path: "providers/anthropic", kind: "api_key", action: "put" })], chain: chain() });
    write = () => Promise.resolve({ held: true, stored: true });
    mocks.api.mockReset();
    mocks.api.mockImplementation((path: string, init?: Init) => {
      if (init?.method) return write(path, init);
      if (path.startsWith("/vault/audit")) return Promise.resolve(audit(path));
      if (path === "/vault") return Promise.resolve({ entries });
      if (path === "/providers") return Promise.resolve(CATALOG);
      if (path === "/plugins") return Promise.resolve([]);
      return Promise.reject(new Error(`unexpected ${path}`));
    });
  });

  const open = () => render(<MemoryRouter><Vault /></MemoryRouter>);
  const openAudit = () => render(<MemoryRouter><Vault embedded /></MemoryRouter>);
  const writes = () => mocks.api.mock.calls.filter(([, init]) => init?.method);
  const secrets = async () => within(await screen.findByRole("list", { name: "secrets" }));

  describe("every kind the vault holds", () => {
    it("lists a key and the entries with a door of their own, and leaves out a forgotten one", async () => {
      open();
      const list = await secrets();
      expect(list.getByText("anthropic")).toBeTruthy();
      expect(list.getByText("API key")).toBeTruthy();
      expect(list.getByText("gmail")).toBeTruthy();
      expect(list.getByText("box-edge")).toBeTruthy();
      expect(list.queryByText("openai")).toBeNull();
      expect(list.getByRole("link", { name: "Open Settings" }).getAttribute("href")).toBe("/settings/security");
      /* A sign-in is not replaced or forgotten here: its door refuses it. A box's credential nothing reads takes Forget only. */
      expect(list.queryByRole("button", { name: /(Replace|Forget) gmail/ })).toBeNull();
      expect(list.queryByRole("button", { name: "Replace box-edge" })).toBeNull();
      expect(list.getByRole("button", { name: "Forget box-edge" })).toBeTruthy();
      expect(screen.queryByText("mock")).toBeNull();
    });

    it("replaces a provider key through the vault's own door and says it was stored", async () => {
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Replace anthropic" }));
      fireEvent.change(screen.getByLabelText("New value for anthropic"), { target: { value: SECRET } });
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(await screen.findByText("Stored anthropic. It is not shown again.")).toBeTruthy();
      expect(writes()).toEqual([["/vault/api_key/anthropic", { method: "PUT", body: { value: SECRET } }]]);
      expect(document.body.innerHTML).not.toContain(SECRET);
    });

    it("forgets a provider key by kind and name, and says what it leaves", async () => {
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Forget anthropic" }));
      expect(screen.getByText(/Chat cannot use anthropic until you add its key again\. Its approved host stays\./)).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Forget anthropic" }));
      expect(await screen.findByText("Forgot anthropic.")).toBeTruthy();
      expect(writes()).toEqual([["/vault/api_key/anthropic", { method: "DELETE" }]]);
    });

    it("forgets a box's credential by its kind and says nothing stops, and that the provider may still hold it", async () => {
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Forget box-edge" }));
      expect(screen.getByText("Nothing reads it now, so nothing stops working.")).toBeTruthy();
      expect(screen.getByText("Revoke it at the provider too if it may have leaked.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Forget box-edge" }));
      expect(await screen.findByText("Forgot box-edge.")).toBeTruthy();
      expect(writes()).toEqual([["/vault/box_credential/box-edge", { method: "DELETE" }]]);
    });

    it("hands the hand back to the button that opened a panel, not to the first in the row", async () => {
      open();
      const opener = await screen.findByRole("button", { name: "Replace anthropic" });
      opener.focus();
      fireEvent.click(opener);
      fireEvent.keyDown(screen.getByLabelText("New value for anthropic"), { key: "Escape" });
      await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Replace anthropic" })));
      fireEvent.click(screen.getByRole("button", { name: "Forget anthropic" }));
      fireEvent.click(screen.getByRole("button", { name: "Keep anthropic" }));
      await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Forget anthropic" })));
    });

    it("shows a vault that refused as a failure, never as an empty vault", async () => {
      mocks.api.mockImplementation((path: string) => path.startsWith("/vault/audit") ? Promise.resolve(audit(path))
        : path === "/plugins" ? Promise.resolve([]) : Promise.reject(new ApiError(503, "vault-audit-unavailable")));
      open();
      expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
      expect(screen.queryByText("The vault is empty.")).toBeNull();
    });
  });

  describe("Add secret", () => {
    const sheet = async () => {
      open();
      fireEvent.click(await screen.findByRole("button", { name: "Add secret" }));
      return screen.findByRole("dialog");
    };

    it("offers the two types the vault has a consumer for, with a masked value", async () => {
      await sheet();
      const type = screen.getByLabelText("Type") as HTMLSelectElement;
      expect([...type.options].map((o) => o.textContent)).toEqual(["Token", "API key"]);
      expect((screen.getByLabelText("Value") as HTMLInputElement).type).toBe("password");
      fireEvent.change(type, { target: { value: "api_key" } });
      await waitFor(() => expect(screen.getByRole("option", { name: "Anthropic" })).toBeTruthy());
      expect(screen.queryByRole("option", { name: "Ollama" })).toBeNull();
      // A password or an SSH key would have no room to read it, so neither is offered; the account password and a sign-in have doors of their own.
      expect(screen.queryByRole("option", { name: /password|SSH/i })).toBeNull();
    });

    it("fills the name from who it is for, and a token for a connector's own name is read-only", async () => {
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: Init) => path === "/plugins" ? Promise.resolve([{ name: "github", title: "GitHub", state: "installed" }])
        : path === "/plugins/github" ? Promise.resolve({ name: "github", title: "GitHub", secrets: [{ name: "github-token", kind: "token", held: false }] }) : base(path, init));
      await sheet();
      await waitFor(() => expect(screen.getByRole("option", { name: /^GitHub · github-token$/ })).toBeTruthy());
      const forEl = screen.getByLabelText("For") as HTMLSelectElement;
      const github = [...forEl.options].find((o) => o.textContent?.startsWith("GitHub"));
      expect(github).toBeTruthy();
      fireEvent.change(forEl, { target: { value: github!.value } });
      const name = screen.getByLabelText("Name") as HTMLInputElement;
      expect(name.value).toBe("github-token");
      expect(name.readOnly).toBe(true);
      fireEvent.change(forEl, { target: { value: "" } });
      expect(name.readOnly).toBe(false);
      expect(name.value).toBe("");
    });

    it("stores kind, name and value once, closes, says so, and reads the list and the log again", async () => {
      await sheet();
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: "github_token" } });
      fireEvent.change(screen.getByLabelText("Value"), { target: { value: SECRET } });
      const reads = (match: (p: string) => boolean) => mocks.api.mock.calls.filter(([p, i]) => !i && match(String(p))).length;
      const lists = reads((p) => p === "/vault");
      const logs = reads((p) => p.startsWith("/vault/audit"));
      fireEvent.click(screen.getByRole("button", { name: "Add" }));
      expect(await screen.findByText(/Stored\. The access log has a new row/)).toBeTruthy();
      expect(writes()).toEqual([["/vault", { method: "POST", body: { kind: "secret", name: "github_token", secret: SECRET } }]]);
      expect(screen.queryByRole("dialog")).toBeNull();
      await waitFor(() => expect(reads((p) => p === "/vault")).toBe(lists + 1));
      expect(reads((p) => p.startsWith("/vault/audit"))).toBe(logs + 1);
      expect(document.body.textContent).not.toContain(SECRET);
    });

    it("keeps a token added for a connector for that connector: the write names it, and 'Another name' names none", async () => {
      const base = mocks.api.getMockImplementation()!;
      mocks.api.mockImplementation((path: string, init?: Init) => path === "/plugins" ? Promise.resolve([{ name: "github", title: "GitHub", state: "installed" }])
        : path === "/plugins/github" ? Promise.resolve({ name: "github", title: "GitHub", secrets: [{ name: "github-token", kind: "token", held: false }] }) : base(path, init));
      await sheet();
      await waitFor(() => expect(screen.getByRole("option", { name: /^GitHub · github-token$/ })).toBeTruthy());
      const forEl = screen.getByLabelText("For") as HTMLSelectElement;
      fireEvent.change(forEl, { target: { value: [...forEl.options].find((o) => o.textContent?.startsWith("GitHub"))!.value } });
      fireEvent.change(screen.getByLabelText("Value"), { target: { value: SECRET } });
      fireEvent.click(screen.getByRole("button", { name: "Add" }));
      expect(await screen.findByText(/Stored\. The access log has a new row/)).toBeTruthy();
      expect(writes()).toEqual([["/vault", { method: "POST", body: { kind: "secret", name: "github-token", secret: SECRET, plugin: "github" } }]]);
    });

    it("shows hostd's reason for a refused write and keeps the sheet open", async () => {
      write = () => Promise.reject(new ApiError(503, "vault-audit-unavailable"));
      await sheet();
      fireEvent.change(screen.getByLabelText("Type"), { target: { value: "api_key" } });
      await waitFor(() => expect(screen.getByRole("option", { name: "Anthropic" })).toBeTruthy());
      fireEvent.change(screen.getByLabelText("For"), { target: { value: "anthropic" } });
      expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("anthropic");
      fireEvent.change(screen.getByLabelText("Value"), { target: { value: SECRET } });
      fireEvent.click(screen.getByRole("button", { name: "Add" }));
      expect((await screen.findByRole("alert")).textContent).toContain("vault-audit-unavailable");
      expect(screen.getByRole("dialog")).toBeTruthy();
      expect(document.body.textContent).not.toContain(SECRET);
    });
  });

  describe("the audit chain and the access log", () => {
    it("says the chain is verified, how many rows, and that it is anchored", async () => {
      const { container } = openAudit();
      expect(await screen.findByText("1,204 key events, record intact")).toBeTruthy();
      expect(screen.getByText(/^Every add, use, replace and forget is tamper-evident · anchored · verified \d/)).toBeTruthy();
      expect(screen.getByRole("button", { name: "Verify now" })).toBeTruthy();
      expect(container.querySelectorAll('[data-spec="vault.audit"] i')).toHaveLength(9);
    });

    it("is Activity's Keys tab, not a page of the Vault: the Vault's list says every use is recorded and leads to it", async () => {
      open();
      expect((await screen.findByRole("link", { name: "See the key history" })).getAttribute("href")).toBe("/activity/keys");
      expect(screen.queryByText(/key events/)).toBeNull();
    });

    it("says where a broken chain breaks, and marks the rows it can no longer vouch for", async () => {
      audit = () => ({ name: null, rows: [log({ linked: false }), log()], chain: chain({ state: "broken", break_at: 3 }) });
      const { container } = openAudit();
      expect(await screen.findByText("Access log broken at row 3")).toBeTruthy();
      expect(screen.queryByText(/record intact/)).toBeNull();
      expect(container.querySelector('[data-chain="broken"]')).toBeTruthy();
      expect(container.querySelectorAll('[title="The chain no longer vouches for this row."]')).toHaveLength(1);
    });

    it("reads the chain again on Verify now and says what it found", async () => {
      let checked = 1_790_000_600_000;
      audit = () => ({ name: null, rows: [log()], chain: chain({ checked_ms: (checked += 1000) }) });
      openAudit();
      const verify = await screen.findByRole("button", { name: "Verify now" });
      const reads = () => mocks.api.mock.calls.filter(([p]) => String(p).startsWith("/vault/audit")).length;
      const before = reads();
      fireEvent.click(verify);
      expect(await screen.findByText("Chain verified just now: 1,204 rows, no break.")).toBeTruthy();
      expect(reads()).toBe(before + 1);
    });

    it("lists newest first with When, Actor, Action, Path, Why and the chain mark", async () => {
      openAudit();
      // The rows are one tap away, behind the chain.
      fireEvent.click(await screen.findByRole("button", { name: /^Access log · newest first, every read and write$/ }));
      const table = within(await screen.findByRole("table"));
      expect(table.getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["When", "Actor", "Action", "Path", "Why", "Chain"]);
      expect(table.getAllByText("console")).toHaveLength(2);
      expect(table.getByText("providers/anthropic")).toBeTruthy();
    });

    /** The credential select inside the access log: a row of the list above carries Replace and Forget only, as the prototype's does. */
    const narrowTo = async (name: string) => {
      fireEvent.click(await screen.findByRole("button", { name: /^Access log · newest first, every read and write/ }));
      const select = (await screen.findByLabelText("Credential")) as HTMLSelectElement;
      fireEvent.change(select, { target: { value: [...select.options].find((o) => o.textContent === name)!.value } });
    };

    it("narrows to one credential from the log's own select, not from a button on every row, and clears with All credentials", async () => {
      audit = (path) => path.includes("name=anthropic")
        ? { name: "anthropic", rows: [log({ path: "providers/anthropic" })], chain: chain() }
        : { name: null, rows: [log(), log({ path: "providers/anthropic" })], chain: chain() };
      openAudit();
      await narrowTo("anthropic");
      await waitFor(() => expect(mocks.api).toHaveBeenCalledWith("/vault/audit?name=anthropic&kind=api_key"));
      await waitFor(() => expect(screen.queryByText("connectors/gmail")).toBeNull());
      fireEvent.change(screen.getByLabelText("Credential"), { target: { value: "" } });
      expect(await screen.findByText("connectors/gmail")).toBeTruthy();
    });

    it("writes out a character that acts in the name it narrows to, in the select and in the empty sentence", async () => {
      const odd = "odd\u202ename";
      entries = [entry("api_key", odd)];
      audit = (path) => (path.includes("name=") ? { name: odd, rows: [], chain: chain() } : { name: null, rows: [log()], chain: chain() });
      openAudit();
      await narrowTo("odd\\u202ename");
      expect(await screen.findByText("Nothing has used odd\\u202ename yet.")).toBeTruthy();
      expect(document.body.textContent).not.toContain("\u202e");
    });

    it("says a credential never used has no rows, which is not an error", async () => {
      audit = (path) => (path.includes("name=anthropic") ? { name: "anthropic", rows: [], chain: chain() } : { name: null, rows: [log()], chain: chain() });
      openAudit();
      await narrowTo("anthropic");
      expect(await screen.findByText("Nothing has used anthropic yet.")).toBeTruthy();
    });

    it("shows a log that cannot be read as an error with a Retry, not as an empty log", async () => {
      audit = () => { throw new Error("the credential boundary is not answering"); };
      mocks.api.mockImplementation((path: string) => path === "/vault" ? Promise.resolve({ entries: [ANTHROPIC] })
        : path === "/plugins" ? Promise.resolve([]) : Promise.reject(new Error("the credential boundary is not answering")));
      openAudit();
      expect(await screen.findByText(/the credential boundary is not answering/)).toBeTruthy();
      expect(screen.queryByText("The access log is empty.")).toBeNull();
    });
  });
});
