/* THE JOURNEYS, at 1366x768 and 390x844, against the built UI on a live stack whose model
 * is the journey stub. The stub answers the same sentence every time and names the model it was asked
 * for, so what is asserted here is where the controls are and who answered, never prose. Every
 * "control I need is on screen" is `expectOnScreen`: the class of defect jsdom cannot see. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { answers, ask, details, expectClear, expectLit, expectOnScreen, isPhone, listIsThePage, newChat, openChat, passwordsTyped, receipt, shot, signedIn, toMarketplace, marketplaceTab, withReadAsking } from "./helpers";

const ANSWERS = answers;
const SEND = (page: Page) => page.getByRole("button", { name: "send" });

/** One card, once it has settled: a card drawn twice (the live turn's and the stored row's) is a failure too. */
async function theCard(page: Page): Promise<void> {
  await expect(page.getByTestId("approval-card")).toHaveCount(1);
}

async function verbsOnScreen(page: Page, names: string[]): Promise<void> {
  await theCard(page);
  const verbs = page.getByTestId("approval-verbs");
  await expectOnScreen(page, verbs, "the card's verb row");
  for (const name of names) {
    await expectOnScreen(page, verbs.getByRole("button", { name, exact: true }), `the "${name}" verb`);
  }
}

test("J1 a search and the page it found raise no card by default; with Read a web page at Ask, the fetch waits on a card, Allow for this task covers the next fetch of that host, and the answer arrives", async ({ page }, info) => {
  // At the default a search and a GET of a public page the allowlist does not name pass, so a research turn raises no card (docs/specs/3-gateway.md).
  await openChat(page);
  await askAnswered(page, "search-then-fetch: journey weather in fernhollow");
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
  await expect(SEND(page)).toBeVisible();
  await shot(page, info, "0-no-card");

  await withReadAsking(page, async () => {
    await newChat(page);
    // `fetch-twice:` reads the found page, then reads it again: the first fetch asks, and "for this task" admits the host for the rest of the run.
    await ask(page, "fetch-twice: the page the search found");
    await expect(page.getByTestId("approval-action").first()).toContainText("_found");
    // The task verb names the host it admits (`cardVerbs.ts`: "Allow {host} for this task" on a card for an unlisted host).
    await verbsOnScreen(page, ["Allow once Y", "Allow pages.journey.example for this task T", "Don't allow N"]);
    // The card leads with its sentence and its exact call; the tool's name, the reason and why it asked are under Details, closed.
    await expect(page.getByTestId("approval-details").first()).toHaveAttribute("aria-expanded", "false");
    await shot(page, info, "1-fetch-card");

    await page.getByTestId("approval-verbs").getByRole("button", { name: "Allow pages.journey.example for this task T", exact: true }).click();
    await expect(ANSWERS(page).first()).toBeVisible();
    await expect(page.getByTestId("approval-card"), "the second fetch of the same host passed on the task's grant").toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Used 2 tools/ }), "both fetches ran").toBeVisible();
    await expect(SEND(page)).toBeVisible();
    await shot(page, info, "2-answered");
  });
});

test("J1b a double click on Send sends the message once and does not stop it", async ({ page }) => {
  await openChat(page);
  await page.getByRole("textbox", { name: "message" }).fill("hello on the chain");
  await expectOnScreen(page, SEND(page), "Send");
  await SEND(page).dblclick();
  await expect(ANSWERS(page)).toHaveCount(1);
  await expect(page.getByText(/stopped/i)).toHaveCount(0);
  // The line under the answer is the model and where it went; the figures wait for Details.
  await expect(receipt(page).getByTestId("receipt-calls")).toBeHidden();
  await expectOnScreen(page, details(page), "the answer's Details");
  await details(page).click();
  await expect(receipt(page).getByTestId("receipt-calls")).toBeVisible();
});

test("J2 a held head edit with a long old and new pair can be denied, and Stop ends one that is still held, and the turn settles", async ({ page }, info) => {
  await openChat(page);
  await ask(page, "head-edit: the bike");
  await expect(page.getByTestId("approval-action").first()).toContainText("memory_edit_head");
  await verbsOnScreen(page, ["Allow once Y", "Don't allow N"]);
  await shot(page, info, "1-card");
  // What the card was handed, kept with the run: how a replace is drawn depends on it.
  await info.attach("approvals.json", { body: await (await page.request.get("/api/v1/approvals")).text(),
    contentType: "application/json" });

  await page.getByTestId("approval-verbs").getByRole("button", { name: "Don't allow N", exact: true }).click();
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
  await expect(SEND(page)).toBeVisible();
  await expect(page.getByRole("button", { name: "stop this run" })).toHaveCount(0);
  await shot(page, info, "2-settled");

  // New chat starts a fresh conversation; a turn held on a card is ended by Stop, which is on screen the
  // whole time, and the card goes with it.
  const before = page.url();
  await newChat(page);
  await expect(page).not.toHaveURL(before);
  await expect(page.getByText("Nothing said yet.")).toBeVisible();
  await ask(page, "head-edit: the bike");
  await expect(page.getByTestId("approval-action").first()).toContainText("memory_edit_head");
  const stop = page.getByRole("button", { name: "stop this run" });
  await expectOnScreen(page, stop, "Stop, while the turn waits on its card");
  await stop.click();
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
  await expect(SEND(page)).toBeVisible();
  await expect(stop).toHaveCount(0);
  await shot(page, info, "3-stopped");
});

/** Ask and wait for exactly one more answer, so a later check cannot read the turn before it. */
async function askAnswered(page: Page, text: string): Promise<void> {
  const before = await ANSWERS(page).count();
  await ask(page, text);
  await expect(ANSWERS(page)).toHaveCount(before + 1);
}

/** The newest turn's receipt and its trace both name the model that answered. */
async function turnNames(page: Page, model: string): Promise<void> {
  const toggle = details(page);
  await expect(receipt(page)).toContainText(model);
  await toggle.click();
  const trace = page.getByTestId("trace-inline").last();
  await expect(trace).toContainText(model);
  const whole = page.getByTestId("trace-inspect").last();
  await whole.scrollIntoViewIfNeeded();
  await expectOnScreen(page, whole, "the trace's link to the whole turn");
  await toggle.click();
  await expect(trace).toHaveCount(0);
}

/** What the server holds as this conversation's model: null is Auto. Read from the API, the row the pick writes. */
async function pinned(page: Page): Promise<string | null> {
  const id = /\/chat\/([^/?#]+)/.exec(page.url())?.[1];
  const row = await (await page.request.get(`/api/v1/sessions/${id}`)).json();
  return row.model;
}

/** Pick a model from the pill: it opens the model menu (`ModelMenuPanel`: a popover on a desk, the sheet "Model" on a phone), and a tap on a row picks
 *  it. Auto is the row that begins with its name. */
async function pickModel(page: Page, id: string) {
  await page.getByRole("combobox", { name: "model" }).click();
  const sheet = page.getByRole("dialog", { name: /^(Choose a model|Model)$/ });
  await (id === "openassist-auto" ? sheet.getByRole("option", { name: /^Auto/ }) : sheet.getByRole("option", { name: id, exact: true })).click();
}

test("J3 a model switch mid-conversation names the model that answered each turn", { tag: "@desktop" }, async ({ page }, info) => {
  expect(isPhone(page), "the model pick is a desk's: the prototype hides it at the phone line").toBe(false);
  const pick = page.getByRole("combobox", { name: "model" });
  await openChat(page);
  await expectOnScreen(page, pick, "the model pick");
  // The head holds a title (and on a phone the arrow back to the Chats); the box holds the pick and Send. None shares a pixel.
  const head = page.locator("section[aria-label='conversation'] > header");
  const title = head.getByRole("heading", { level: 1 });
  if (listIsThePage(page)) {
    const back = head.getByRole("link", { name: "All chats" });
    await expectOnScreen(page, back, "the way back to the Chats");
    await expectClear(page, back, title, "the way back and the title");
  } else {
    await expectOnScreen(page, page.getByRole("button", { name: "New chat" }), "New chat in the Chats pane");
  }
  await expectOnScreen(page, SEND(page), "Send");
  await expectClear(page, pick, SEND(page), "the model pick and Send");

  await askAnswered(page, "hello on the chain");
  await turnNames(page, "stub-large");
  await shot(page, info, "1-chain");

  expect(await pinned(page)).toBeNull();
  await pickModel(page, "custom/stub-small");
  await expect.poll(() => pinned(page), "the pick is the conversation's, held by the server").toBe("custom/stub-small");
  await askAnswered(page, "hello on a pick");
  await turnNames(page, "stub-small");
  await shot(page, info, "2-pick");

  await pickModel(page, "openassist-auto");
  await expect.poll(() => pinned(page), "Auto undoes the pick").toBeNull();
  await askAnswered(page, "hello on the chain again");
  await turnNames(page, "stub-large");
  await shot(page, info, "3-chain-again");
});

/** The cap lever as the server holds it. */
async function cap(page: Page): Promise<number> {
  const body = await (await page.request.get("/api/v1/settings")).json();
  return body.settings.find((s: { key: string }) => s.key === "caps.metered_budget_usd_per_day").value;
}

test("J4 the Models door names who answers, with whose key, lists the providers, folds the other jobs, and the day's cap holds on Activity", async ({ page }, info) => {
  await signedIn(page);
  await page.goto("/app/models");
  await expect(page.getByRole("heading", { level: 1, name: "Models" })).toBeVisible();
  // Models is a page of Settings (`surfaces/index.ts`): it lights that door.
  await expectLit(page, "Settings");

  // Providers: every provider the catalog offers; the stub's is connected, with its host and what it lists, and FreeLLMAPI waits to be set up.
  const provider = page.getByRole("list", { name: "providers" }).getByText(/stub:9000 · key in the Vault · \d+ models?$/);
  await provider.scrollIntoViewIfNeeded();
  await expectOnScreen(page, provider, "the stub provider's line");
  await expectOnScreen(page, page.getByRole("button", { name: /^Edit Custom/ }), "Edit on the connected provider");
  await expectOnScreen(page, page.getByRole("button", { name: "Set up FreeLLMAPI" }), "Set up FreeLLMAPI");

  // Roles: the main model is the chain in order; Utility, under the closed "More model jobs" fold, is an editable job that names the model it uses.
  const chain = page.getByRole("list", { name: "the chat chain, in order" });
  await chain.scrollIntoViewIfNeeded();
  await expectOnScreen(page, chain, "the chat chain");
  await expect(chain.getByText("custom/stub-large")).toBeVisible();
  await expect(chain.getByText("custom/stub-small")).toBeVisible();
  const fold = page.getByTestId("more-model-jobs");
  await fold.scrollIntoViewIfNeeded();
  await expect(fold).toHaveAttribute("aria-expanded", "false");
  await fold.click();
  const utility = page.locator("[data-role='utility']");
  await utility.scrollIntoViewIfNeeded();
  await expectOnScreen(page, utility, "the utility model");
  await expect(utility.getByRole("combobox", { name: "model for Utility" })).toBeVisible();
  await expect(utility).not.toContainText(/read-only|local only/i);

  // Both themes, the same page.
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await page.evaluate(() => document.querySelector("h1")?.scrollIntoView());
    await expect(page.getByRole("heading", { level: 1, name: "Models" })).toBeVisible();
    await shot(page, info, `1-models-${theme}`);
  }

  // The day's cap is on Activity's Usage tab (`/activity/spends` lands on it): written through the one lever when typing stops, and read back from the server.
  await page.goto("/app/activity/spends");
  const field = page.getByLabel("Daily cap in dollars");
  await field.scrollIntoViewIfNeeded();
  await expectOnScreen(page, field, "the cap field");
  const before = await cap(page);
  const asked = passwordsTyped(page);
  await field.fill(String(before + 2));
  await field.press("Enter");
  // RAISING THE CAP LOOSENS IT, so the server asks for the owner's password (`presence_required`) and the page asks through its sheet. The owner's
  // password is typed when the sheet shows (`typesItsPassword`), which Playwright does before an action: the poll hovers the field each round.
  await expect.poll(async () => { await field.hover(); return cap(page); }, "the cap is the one the owner typed").toBe(before + 2);
  expect(passwordsTyped(page), "raising the cap asked for the password once").toBe(asked + 1);
});

/** A worn instance's plugin list: thirty rows in every state a row can be in, a name too long for its line, and the
 *  junk a long-lived install collects. Fed to the real page through the one route it reads. */
function worn() {
  const states = ["installed", "needs_reconnect", "off", "installing", "needs_accept", "drift"] as const;
  const codes = ["files_not_whole", "spec_refused", "settings_refused", "host_not_admitted", "reload_pending"];
  return Array.from({ length: 30 }, (_, i) => {
    const state = states[i % states.length]!;
    const name = i === 7 ? "a-community-server-with-a-name-that-is-far-too-long-for-the-line-it-sits-on" : `plugin-${i}`;
    const base = { name, title: name, kind: "mcp_server", version: `${i % 4}.${i}.0`, checked: i % 3 !== 0, publisher: "checked",
      tier: ["low", "medium", "high"][i % 3], tier_reason: "checked list", state };
    if (state === "installing" || state === "needs_accept") return { ...base, job: `job-${i}`, step: state === "installing" ? "pulling" : "card" };
    return { ...base, ...(state === "off" ? { code: codes[i % codes.length] } : {}),
      servers: [{ name, hosts: [], tools_total: 14, tools_allow: i % 5, tools_ask: 14 - (i % 5), tools_off: 0 }],
      skills: [], calls_today: i * 3, last_call_ms: null, waiting: i % 4 === 0 ? 2 : 0 };
  });
}

test("J5 the Connectors door lists what is installed, fails visibly, and the old Extensions address lands on it", async ({ page }, info) => {
  await signedIn(page);
  await page.goto("/app/extensions/mcp");
  await expect(page).toHaveURL(/\/app\/plugins$/);
  await expect(page.getByRole("heading", { level: 1, name: "Connectors" })).toBeVisible();
  await expectLit(page, "Connectors");

  // The stack's own answer: its rows, or the empty page with its one way to the Marketplace.
  const stored = await (await page.request.get("/api/v1/plugins")).json();
  // A row whose install waits on its card links to the card, not to a plugin page it does not have yet.
  if (stored.length) await expectOnScreen(page, page.getByRole("link", { name: stored[0].state === "needs_accept" ? "Waiting for your OK" : stored[0].title }), "the first connector's row");
  else await expectOnScreen(page, page.getByRole("link", { name: "Open the Marketplace", exact: true }), "the way to add on the empty page");
  await expectOnScreen(page, marketplaceTab(page), "the Marketplace tab");
  await shot(page, info, "1-stack");

  // A worn instance: thirty rows in every state, drawn in both themes, the last one reachable.
  const rows = worn();
  await page.route("**/api/v1/plugins", (route) =>
    route.request().method() === "GET" ? route.fulfill({ json: rows }) : route.continue());
  await page.reload();
  await expectOnScreen(page, marketplaceTab(page), "the Marketplace tab, the way to add");
  const last = page.getByRole("link", { name: rows[29]!.title, exact: true });
  await last.scrollIntoViewIfNeeded();
  await expectOnScreen(page, last, "the last connector's row");
  await page.evaluate(() => document.querySelector("h1")?.scrollIntoView());
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `2-worn-${theme}`);
  }

  // The API gone: the failure says what failed and offers the retry, and the retry recovers.
  await page.unroute("**/api/v1/plugins");
  await page.route("**/api/v1/plugins", (route) =>
    route.request().method() === "GET" ? route.fulfill({ status: 503, json: { error: "down", detail: "the connector store is not readable" } })
      : route.continue());
  await page.reload();
  await expect(page.getByText("Could not read your connectors: the connector store is not readable")).toBeVisible();
  const retry = page.getByRole("button", { name: "Retry" });
  await expectOnScreen(page, retry, "Retry");
  await shot(page, info, "3-failed");
  await page.unroute("**/api/v1/plugins");
  await retry.click();
  await expect(page.getByText(/Could not read your connectors/)).toHaveCount(0);
});

/** A worn instance's plugin: forty-two tools in three directions, a name and a folder too long for their lines, a tool already
 *  off, one a lever refuses. It is fed to the real page through the routes the page reads and writes, and answers them as the API
 *  does: an Allow on a tool that is not a read is a warning until it is confirmed. */
function wornPlugin() {
  const legs = { private: true, untrusted: false, exfil: true };
  const make = (name: string, direction: string, posture: string, extra: Record<string, unknown> = {}) => ({
    name, description: `${name.replaceAll("_", " ")}, as a sentence long enough to wrap on a phone and still be read in full by the owner.`,
    direction, annotations: {}, posture, default_posture: direction === "read" ? "allow" : "ask", legs, ...extra });
  const tools = [
    ...Array.from({ length: 30 }, (_, i) => make(`read_item_${i}`, "read", "allow")),
    make("a_tool_with_a_name_that_is_far_too_long_for_the_line_it_sits_on_in_any_viewport", "read", "allow"),
    ...Array.from({ length: 9 }, (_, i) => make(`write_item_${i}`, "write", "ask")),
    make("send_note", "send", "ask"), make("send_mail", "send", "off"), make("send_digest", "send", "ask", { refused_by: "send" }),
  ];
  return {
    name: "worn-files", title: "Worn Files", kind: "mcp_server", version: "3.1.0", publisher: "checked", checked: true, state: "installed",
    tier_reason: "checked list", servers: [], skills: [], calls_today: 0, last_call_ms: null, waiting: 0, tools,
    hosts: ["api.example.org", "files.example.org"], services: [], secrets: [], tier: { computed: "medium", override: null, in_force: "medium", reason: "checked list" },
    card: { can: ["read and write /Users/example/documents", "reach api.example.org"], cant: ["reach any other host"], inferred: [] },
    files: [
      { path: "/data", mode: "ro", ceiling: "rw", host_dir: "/Users/example/a/very/long/folder/name/that/does/not/fit/on/one/line/of/a/phone/documents" },
      { path: "/archive", mode: "ro", ceiling: "ro", host_dir: null },
    ],
  };
}

/** What a worn instance's audit holds for that plugin: twenty rows (the route's cap) of every outcome, a tool and a digest too long for
 *  their lines, a refusal whose reason is a full sentence, and a card still waiting, which is not a call. */
function wornCalls() {
  const base = Date.UTC(2026, 9, 30, 14, 0, 0);
  const wire = (tool: string) => `mcp__worn-files__${tool}`;
  const lines = Array.from({ length: 20 }, (_, i) => {
    const at = base - i * 60_000;
    if (i % 5 === 0) return { ts_ms: at, trace_id: `t${i}`, tool: wire(`write_item_${i}`), decision: "deny", rule: "plugin-tool-off", known: true,
      plain: "That connector tool is switched off, or its connector's settings could not be checked, so the gateway refused it. Nothing was run." };
    if (i % 5 === 1) return { ts_ms: at, trace_id: `t${i}`, tool: wire("a_tool_with_a_name_that_is_far_too_long_for_the_line_it_sits_on_in_any_viewport"),
      decision: "allow", rule: "approved-by-owner", approval_id: String(i), known: true,
      input_digest: `edit /Users/example/a/very/long/folder/name/that/does/not/fit/on/one/line/of/a/phone/documents/notes-${i}.md` };
    if (i % 5 === 2) return { ts_ms: at, trace_id: `t${i}`, tool: wire("send_note"), decision: "need_approval", rule: "irreversible-needs-approval", known: true };
    return { ts_ms: at, trace_id: `t${i}`, tool: wire(`read_item_${i}`), decision: "allow", rule: "allowed", known: i % 2 === 0 };
  });
  return { lines, files: ["gateway-20260830.jsonl"], total: 61, limit: 20, truncated: true, counts: { allow: 40, deny: 12, need_approval: 9, hosts: 0 } };
}

/** What removing that plugin does: a room, its files, an image, a skill each, a sign-in, and the owner's folder and the history left. */
function wornRemoval() {
  const skills = Array.from({ length: 8 }, (_, i) => ({ kind: "skill", name: `triage-${i}`, says: `Removes its skill triage-${i}.` }));
  return {
    name: "worn-files", blocked: null as null | { code: string; says: string },
    goes: [
      { kind: "room", name: "0000000000000001", says: "Stops its running room." },
      { kind: "files", name: "worn-files", says: "Deletes its accepted spec, the tool list it was accepted with and its settings." },
      ...skills,
      { kind: "image", name: "abababababab", says: "Deletes its image." },
      { kind: "grant", name: "google", says: "Revokes its Google Workspace sign-in at Google, which nothing else signs in with." },
    ],
    stays: [
      { kind: "audit", says: "The history of its calls stays in the audit log." },
      { kind: "folder", name: "/Users/example/a/very/long", says: "Your folder /Users/example/a/very/long/folder/name/that/does/not/fit/on/one/line/of/a/phone/documents and everything in it is not touched." },
    ],
  };
}

test("J6 a connector's page switches a tool by keyboard, asks before an Allow on a write, saves a folder, shows a refusal and its recent calls, and removes itself naming what goes", async ({ page }, info) => {
  await signedIn(page);
  const plugin = wornPlugin();
  const removal = wornRemoval();
  const failing = { on: false };
  const removed = { done: false };
  await page.route(/\/api\/v1\/audit\?plugin=worn-files&limit=20$/, (route) => route.fulfill({ json: wornCalls() }));
  await page.route(/\/api\/v1\/plugins$/, (route) => route.fulfill({ json: removed.done ? [] : [plugin] }));
  await page.route(/\/api\/v1\/plugins\/worn-files(\/.*)?$/, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (failing.on) return route.fulfill({ status: 503, json: { error: "down", detail: "the connector store is not readable" } });
    if (url.pathname.endsWith("/removal")) return route.fulfill({ json: removal });
    if (request.method() === "DELETE") {
      removed.done = true;
      return route.fulfill({ json: { removed: true, name: "worn-files", goes: removal.goes, stays: removal.stays,
        left: [{ step: "image", says: "Its image was not deleted: the engine did not answer." }, { step: "grant", says: "Its Google Workspace sign-in was not withdrawn: hostd did not answer." }] } });
    }
    if (request.method() === "GET") return route.fulfill({ json: plugin });
    const body = request.postDataJSON();
    if (url.pathname.endsWith("/settings")) {
      const row = body.files[0];
      if (row.host_dir.startsWith("/etc")) {
        return route.fulfill({ status: 400, json: { error: "bad_files", detail: "/etc is a system place; a connector is not given one." } });
      }
      plugin.files[0] = { ...plugin.files[0]!, host_dir: row.host_dir, mode: row.mode };
      return route.fulfill({ json: { files: plugin.files } });
    }
    const tool = plugin.tools.find((t) => url.pathname.endsWith(`/tools/${t.name}`))!;
    if (body.posture === "allow" && tool.direction !== "read" && body.confirm !== true) {
      return route.fulfill({ json: { posture: tool.posture, warning: { reason: "medium: a send tool, from a checked publisher" } } });
    }
    /* A TOOL SET TO ALLOW asks for the owner's password, as the console does: the cookie alone is refused naming the act. */
    if (body.posture === "allow" && !body.presence_password) {
      return route.fulfill({ status: 403, json: { error: "presence_required", detail: `Set ${tool.name} to Allow` } });
    }
    tool.posture = body.posture;
    return route.fulfill({ json: { posture: tool.posture } });
  });

  await page.goto("/app/plugins/worn-files?tools");
  await expect(page.getByRole("heading", { level: 1, name: "Worn Files" })).toBeVisible();
  await expectLit(page, "Connectors");
  await expectOnScreen(page, page.getByRole("link", { name: "back to Connectors" }), "the way back to Connectors");

  // Forty-two tools, every one listed under its direction's head with its switch (the page folds none: `ToolsSection` in Tools.tsx), and the one with the long name reachable.
  /* Centred, not merely inside the window. */
  const bring = (target: Locator) => target.evaluate((el) => el.scrollIntoView({ block: "center" }));
  const switchOf = (tool: string) => page.getByRole("radiogroup", { name: `${tool}: what happens when it is called` });
  const pressed = (tool: string, position: string) => switchOf(tool).getByRole("radio", { name: position });
  await expect(page.getByRole("list", { name: "read tools" }).getByRole("listitem")).toHaveCount(31);
  await expect(switchOf("read_item_0")).toHaveCount(1);
  const longest = page.getByRole("listitem", { name: /^a_tool_with_a_name/ });
  await bring(longest);
  await expectOnScreen(page, longest.getByRole("radio", { name: "Off" }), "the switch of the tool with the long name");

  // An Allow by keyboard on a send tool is a warning, with nothing written; Escape, with the focus still on the switch, keeps Ask.
  await bring(switchOf("send_note"));
  await pressed("send_note", "Allow").focus();
  await page.keyboard.press("Enter");
  const warning = page.getByRole("group", { name: "send_note: confirm Allow" });
  await expect(warning).toBeVisible();
  await expectOnScreen(page, warning.getByRole("button", { name: "Keep Ask" }), "Keep Ask");
  await expectOnScreen(page, warning.getByRole("button", { name: "Allow send_note without asking" }), "the confirming Allow");
  await expect(pressed("send_note", "Ask")).toHaveAttribute("aria-checked", "true");
  await shot(page, info, "1-warning");
  await page.keyboard.press("Escape");
  await expect(warning).toHaveCount(0);

  // The second, confirmed tap writes it; Off is one press and says it is not offered.
  const beforeAllow = passwordsTyped(page);
  await pressed("send_note", "Allow").click();
  await warning.getByRole("button", { name: "Allow send_note without asking" }).click();
  await expect(pressed("send_note", "Allow")).toHaveAttribute("aria-checked", "true");
  expect(passwordsTyped(page), "a tool set to Allow asked for the password").toBe(beforeAllow + 1);
  await pressed("send_note", "Off").focus();
  await page.keyboard.press("Space");
  await expect(page.getByRole("listitem", { name: "send_note" }).getByText("Off: the assistant can't use this tool.")).toBeVisible();
  const refusal = page.getByRole("listitem", { name: "send_digest" }).getByText(/refused: your send lever is set to deny/);
  await bring(refusal);
  await expectOnScreen(page, refusal, "the lever's refusal");

  // The folder: a refusal is shown where it was made, in the server's words; a good path is saved and read back.
  const files = page.getByRole("region", { name: "Files" });
  await bring(files);
  await files.getByRole("button", { name: "Change… for /data" }).click();
  await page.getByRole("textbox", { name: "Folder for /data" }).fill("/etc/secrets");
  await page.getByRole("button", { name: "Save" }).click();
  const refused = page.getByText("Not saved: /etc is a system place; a connector is not given one.");
  await bring(refused);
  await expectOnScreen(page, refused, "the folder's refusal");
  await shot(page, info, "2-refused");
  await page.getByRole("textbox", { name: "Folder for /data" }).fill("/srv/notes");
  await page.getByRole("button", { name: "Save" }).click();
  const saved = files.getByText("/srv/notes → /data · read-only");
  await bring(saved);
  await expectOnScreen(page, saved, "the saved folder");
  const pick = files.getByRole("button", { name: "Pick a folder… for /archive" });
  await bring(pick);
  await expectOnScreen(page, pick, "Pick a folder for the path with none");

  // Both themes, from the top, with the folds closed: the state of every switch is a word.
  await page.evaluate(() => { for (let el: HTMLElement | null = document.querySelector("h1"); el; el = el.parentElement) el.scrollTop = 0; });
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `3-worn-${theme}`);
  }

  // Recent calls: twenty rows of every outcome in words, the card waiting is not one, and a cut list says it is the newest.
  const calls = page.getByRole("list", { name: "recent calls" });
  await bring(calls);
  await expect(calls.getByRole("listitem")).toHaveCount(16);
  const refusedCall = calls.getByRole("listitem").filter({ hasText: "refused" }).first();
  await bring(refusedCall);
  await expectOnScreen(page, refusedCall.locator("p", { hasText: /switched off/ }), "a refusal's reason");
  const approvedCall = calls.getByRole("listitem").filter({ hasText: "asked and approved" }).first();
  await bring(approvedCall);
  await expectOnScreen(page, approvedCall.getByText("asked and approved"), "an approved call's outcome");
  // A cut list says it is the newest, and draws no link to Activity: the rail's door is the one way there (one home per page, `Calls.tsx`).
  const newest = page.getByText("Only the newest are shown.");
  // The last switch's Undo is a toast over the foot of the page for a few seconds (`Toast.tsx`); the line under the list is read once it has gone.
  await expect(page.locator("[data-testid=toast], [data-testid$='-toast']")).toHaveCount(0);
  await bring(newest);
  await expectOnScreen(page, newest, "the line that says the list was cut");
  await expect(page.getByRole("link", { name: "All activity" })).toHaveCount(0);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `5-calls-${theme}`);
  }

  // The API gone: the failure says what failed and offers the retry, and the retry recovers.
  failing.on = true;
  await page.reload();
  await expect(page.getByText("Could not read this connector: the connector store is not readable")).toBeVisible();
  const retry = page.getByRole("button", { name: "Retry" });
  await expectOnScreen(page, retry, "Retry");
  await shot(page, info, "4-failed");
  failing.on = false;
  await retry.click();
  await expect(page.getByText(/Could not read this connector/)).toHaveCount(0);

  // Remove: a call running says why and offers no Remove; Escape writes nothing; the sheet names every line of what goes and what stays.
  await page.evaluate(() => { for (let el: HTMLElement | null = document.querySelector("h1"); el; el = el.parentElement) el.scrollTop = 0; });
  const panel = page.getByRole("dialog", { name: "Remove Worn Files?" });
  removal.blocked = { code: "call_running", says: "A call of worn-files is running. Remove it when the call has finished." };
  await bring(page.getByRole("button", { name: /^Remove .+…$/ }));
  await expectOnScreen(page, page.getByRole("button", { name: /^Remove .+…$/ }), "Remove…, at the foot of the side column");
  await page.getByRole("button", { name: /^Remove .+…$/ }).click();
  await expect(panel.getByText(removal.blocked.says)).toBeVisible();
  await expectOnScreen(page, panel.getByRole("button", { name: "Cancel" }), "Cancel, on a removal that is blocked");
  await expect(panel.getByRole("button", { name: "Remove", exact: true })).toHaveCount(0);
  await shot(page, info, "6-blocked");
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);

  removal.blocked = null;
  await page.getByRole("button", { name: /^Remove .+…$/ }).click();
  await expect(panel.getByRole("list", { name: "goes" }).getByRole("listitem")).toHaveCount(removal.goes.length);
  await expect(panel.getByRole("list", { name: "stays" }).getByRole("listitem")).toHaveCount(removal.stays.length);
  const last = panel.getByRole("list", { name: "stays" }).getByRole("listitem").last();
  await bring(last);
  await expectOnScreen(page, last, "the last line of what stays, whole");
  await bring(panel.getByRole("button", { name: "Remove", exact: true }));
  await expectOnScreen(page, panel.getByRole("button", { name: "Remove", exact: true }), "Remove");
  await expectOnScreen(page, panel.getByRole("button", { name: "Cancel" }), "Cancel");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `7-remove-${theme}`);
  }

  // Remove writes once, tells the steps that did not happen, and the way on is Plugins.
  await panel.getByRole("button", { name: "Remove", exact: true }).click();
  const left = page.getByRole("group", { name: "Removed Worn Files" });
  await expect(left.getByText(/Its image was not deleted/)).toBeVisible();
  await bring(left.getByRole("link", { name: "Go to Connectors" }));
  await expectOnScreen(page, left.getByRole("link", { name: "Go to Connectors" }), "Go to Connectors");
  await shot(page, info, "8-left");
  await left.getByRole("link", { name: "Go to Connectors" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Connectors" })).toBeVisible();
  await expect(page.getByText("No connectors yet.")).toBeVisible();

  // A plugin the sentinel reads as off says why as the page's first line, whole and wrapping, and its Remove… is still at the foot of the page, on a phone as on a desktop.
  await page.route(/\/api\/v1\/plugins\/off-one$/, (route) => route.fulfill({ json: { name: "off-one", title: "Off One", kind: "mcp_server", state: "off",
    code: "spec_refused", tools: [], servers: [], skills: [], version: "1.0.0", publisher: "checked", tier: { computed: "low", override: null, in_force: "low", reason: "checked list" } } }));
  await page.goto("/app/plugins/off-one");
  await expectOnScreen(page, page.getByText("off · its spec or tool list is one the safety check refuses"), "the whole sentence for a connector that is off");
  await bring(page.getByRole("button", { name: /^Remove .+…$/ }));
  await expectOnScreen(page, page.getByRole("button", { name: /^Remove .+…$/ }), "Remove… on a connector that is off");
  await shot(page, info, "9-off");
});

/** The install card of a worn instance, fed to the real page through the routes it reads: a folder-bound plugin that also reaches a
 *  host and holds a Google secret, thirty tools in four groups, one description of 2 kB, a scope longer than the phone is wide. */
const JOB = "9f3c2a4be1d84c5f8a7b6e0d1c2b3a49";
const BODY = `${`Reads the file at the path it is given and returns every line of it, whole. ${"It never shortens what it says. ".repeat(80)}`.slice(0, 2047)}.`;
const SCOPE = `https://scopes.example.test/${"long-scope-segment/".repeat(12)}mail.read`;

function wornCard() {
  const tool = (name: string, over: object = {}) => ({ name, description: `${name} does one thing.`, direction: "read", default_posture: "allow",
    source: "checked list: read", legs: { private: true, untrusted: false, exfil: true }, ...over });
  const plugin = {
    name: "folder-reader", version: "1.0.2", source: "checked:folder-reader", publisher: "checked",
    image: { kind: "oci", ref: "mcp/folder-reader", digest: `sha256:${"a".repeat(64)}` },
    tier: "medium", tier_reason: "checked list", inferred: [], hosts: ["api.example.test"],
    services: [{ provider: "google", scopes: [SCOPE] }], secrets: [{ name: "google-oauth", kind: "oauth", held: false }],
    files: [{ path: "/data", mode: "ro", host_dir: null }],
    tools: [tool("read_file"), ...Array.from({ length: 24 }, (_, i) => tool(`read_part_${i}`)),
            tool("write_file", { description: BODY, direction: "write", default_posture: "ask", source: "server: unlabelled" }),
            tool("move_file", { direction: "write", default_posture: "ask", source: "server: unlabelled" }),
            tool("send_copy", { direction: "send", default_posture: "ask", source: "server: unlabelled" })],
    skills: [{ name: "triage-folder", loaded: true }],
    can: ["use google as you, with " + SCOPE, "reach api.example.test", "read the folder you pick, shown to it as /data", "run in its own room"],
    cant: ["reach any other host", "hold any other secret", "touch your files outside the folder you pick"], spec_digest: "f".repeat(64),
  };
  return { id: 77, trace_id: `plugin-install:${JOB}`, tool: "plugin", rule: "PLUGIN:install", requested_at: Date.now(), input_digest: "{}",
    preview: { kind: "grant", tool: "plugin", derived: true, action: "Install connector folder-reader 1.0.2", plugin, card_text: "" },
    pending: true, actionable: true, decided_at: null, decision: null, content_sha256: "c".repeat(64), preview_verified: true };
}

test("J7 the install card asks before it installs: folded by its tier until its hosts and tools are opened, whole, with its folder and its Google sign-in, and Cancel writes nothing", async ({ page, context }, info) => {
  const writes: string[] = [];
  const card = wornCard();
  await signedIn(page);
  await page.route("**/api/v1/plugins/install/*", (route) => route.fulfill({ json: { state: "needs_accept", step: "card", card_id: 77 } }));
  await page.route("**/api/v1/approvals/77", (route) => route.fulfill({ json: card }));
  await page.route("**/api/v1/approvals/77/decide", (route) => {
    const decision = route.request().postDataJSON().decision;
    writes.push(`decide ${decision}`);
    return route.fulfill({ json: decision === "deny" ? { id: 77, decision: "denied", resumed: false, status: null }
      : { id: 77, decision: "approved", resumed: false, status: "installed", output: "folder-reader is installed.",
          connect: [{ name: "google-oauth", service: "google", scopes: [SCOPE], url: "https://accounts.example.test/consent?state=journey", expires_in_s: 600 }] } });
  });
  await page.route("**/api/v1/plugins/folder-reader/settings", (route) => {
    writes.push("settings");
    return route.fulfill({ json: { files: route.request().postDataJSON().files.map((f: object) => ({ ceiling: "ro", ...f })) } });
  });
  await context.route("https://accounts.example.test/**", (route) => route.fulfill({ contentType: "text/html", body: "<p>consent</p>" }));

  await page.goto(`/app/plugins/install/${JOB}`);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Adding Folder Reader");
  await expect(page.getByRole("heading", { level: 2, name: "Folder Reader" })).toBeVisible();
  await expect(page.getByText("Install · waiting for you")).toBeVisible();

  // A MEDIUM CARD ARRIVES FOLDED (`CardView.tsx`: a tier sets where its sections start and what Install waits for): Install waits for its folder, and says so
  // first, and for Hosts and Tools to be opened once; Cancel waits for nothing.
  const install = page.getByRole("button", { name: /^Install/ });
  await install.scrollIntoViewIfNeeded();
  await expectOnScreen(page, install, "Install");
  await expect(install).toBeDisabled();
  await expect(page.getByText("Pick a folder.")).toBeVisible();
  await expectOnScreen(page, page.getByRole("button", { name: /^Cancel/ }), "Cancel");
  await page.getByRole("textbox", { name: "Folder for /data" }).fill("/home/example/Documents");
  await expect(install).toBeDisabled();
  await expect(page.getByText("Open 2 sections.")).toBeVisible();

  // Opened, Hosts shows the long scope whole, and Tools the 2 kB description whole, in a box that does not scroll or clip it.
  await page.getByRole("button", { name: /^Hosts/ }).click();
  const scope = page.getByText(SCOPE, { exact: true }).first();
  await scope.scrollIntoViewIfNeeded();
  await expectOnScreen(page, scope, "the long scope");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the long scope does not widen the page").toBe(true);
  await expect(page.getByText("Open Tools.")).toBeVisible();
  await page.getByRole("button", { name: /^Tools/ }).click();
  const body = page.getByText(BODY, { exact: true });
  await body.scrollIntoViewIfNeeded();
  await expectOnScreen(page, body, "the 2 kB description");
  expect(await body.evaluate((el) => el.scrollHeight <= el.clientHeight + 1 && el.getBoundingClientRect().width > 0), "nothing inside the description clips").toBe(true);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-card-${theme}`);
  }

  // Install: approve first, then the folder; the Google sign-in opens in a tab of its own.
  await expect(install).toBeEnabled();
  await install.click();
  await expect(page.getByText("Its sandbox starts the first time a chat needs it.")).toBeVisible();
  expect(writes, "the decision came first, then the folder").toEqual(["decide approve", "settings"]);
  await expect(page.getByText("/home/example/Documents → /data · read-only")).toBeVisible();
  const signIn = page.getByRole("button", { name: "Sign in with Google" });
  await signIn.scrollIntoViewIfNeeded();
  await expectOnScreen(page, signIn, "Sign in with Google");
  const [tab] = await Promise.all([context.waitForEvent("page"), signIn.click()]);
  await tab.waitForURL(/accounts\.example\.test\/consent/);
  await tab.close();
  await shot(page, info, "2-installed");

  // The same card again, and Cancel: one decision, no folder, nothing else.
  writes.length = 0;
  await page.reload();
  await page.getByRole("button", { name: /^Cancel/ }).click();
  await expect(page.getByText("Not installed. Nothing was written.")).toBeVisible();
  expect(writes).toEqual(["decide deny"]);
  await shot(page, info, "3-not-now");
});

/** A worn instance's queue: thirty cards from every source, among them a send tool, four with no conversation, one whose action is 2 kB
 *  of unbroken text, and one an agent's container rewrote with escapes, an override and markup in every value. Fed to the real page
 *  through the routes it reads and writes; a decision removes its card, and an `always` on a send tool is a warning until it is confirmed. */
function wornQueue() {
  const card = (id: number, over: Record<string, unknown> = {}) => {
    const tool = (over.tool as string | undefined) ?? "mcp__files__read_file";
    return { id, trace_id: `t-${id}`, span_id: `call-${id}`, ns: "work", tool, rule: "plugin-ask", reason: "an Ask tool holds for you",
      requested_at: Date.now() - id * 60_000, input_digest: `call ${tool}`,
      preview: { kind: "tool_call", tool, action: `${tool}(path)\npath: /Users/example/documents/report-${id}.txt` }, risk: "contained",
      actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
      kind: "plugin_tool", plugin: "files", session_id: `s-${id % 4}`, scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null, ...over };
  };
  const rows = [
    ...Array.from({ length: 20 }, (_, i) => card(1 + i, i % 5 === 4 ? { plugin: "ci", tool: "mcp__ci__rerun_build" } : {})),
    card(21, { plugin: "mail", tool: "mcp__mail__send_mail", preview: { kind: "tool_call", tool: "mcp__mail__send_mail", action: "mcp__mail__send_mail(to, subject)\nto: a@example.test\nsubject: hello" } }),
    ...[22, 23].map((id) => card(id, { kind: "task_run", plugin: null, tool: "nightly", session_id: null, trace_id: null, scopes: ["once"], rule: "TASK:run" })),
    ...[24, 25].map((id) => card(id, { kind: "plugin_install", plugin: "notes", tool: "plugin", session_id: null, trace_id: `plugin-install:job-${id}`, scopes: ["once"], rule: "PLUGIN:install",
      preview: { kind: "grant", tool: "plugin", action: "Install connector notes 1.0.0" } })),
    card(26, { preview: { kind: "tool_call", tool: "mcp__files__write_file", action: `write_file(content)\ncontent: ${"x".repeat(2000)}` } }),
    card(27, { tool: "mcp__files__a_tool_with_a_name_that_is_far_too_long_for_the_line_it_sits_on_in_any_viewport" }),
    card(28, { tool: "mcp__files__read\x1b]0;pwned\x07", plugin: "files\u202eslin", reason: "<img src=x onerror=alert(1)> **bold**",
      preview: { kind: "tool_call", tool: "x", action: "send(to)\nto: a@example.test\u202eevil\x9b2J" } }),
  ];
  return rows.sort((a, b) => b.requested_at - a.requested_at);
}

/** Centred, not merely inside the window. */
const centred = (target: Locator) => target.evaluate((el) => el.scrollIntoView({ block: "center" }));

test("J8 the Approvals page lists every card waiting beside the one in front of you, decides by J K Y N until the switch is off, asks before an always on a send tool in a sheet, and fails visibly", async ({ page }, info) => {
  await signedIn(page);
  let pending = wornQueue();
  const total = pending.length;
  const decisions: { id: number; body: Record<string, unknown> }[] = [];
  const down = { on: false };
  await page.route(/\/api\/v1\/approvals(\?.*)?$/, (route) => {
    if (route.request().method() !== "GET") return route.continue();
    if (down.on) return route.fulfill({ status: 503, json: { error: "down", detail: "the approvals store is not readable" } });
    const q = new URL(route.request().url()).searchParams;
    // The cards the owner denied whose run is still paused are a read of their own, which the one number counts (`lib/needsyou`): none here.
    if (q.get("state") === "paused") return route.fulfill({ json: [] });
    if (q.get("state") === "history") {
      const items = Array.from({ length: 30 }, (_, i) => ({ ...wornQueue()[0], id: 900 - i, decided_at: Date.now() - i * 1000, decision: "approved", scope: "once", decided_by: "owner" }));
      const from = Number(q.get("cursor") ?? 0);
      return route.fulfill({ json: { items: items.slice(from, from + 25), total: 30, limit: 25, cursor: from + 25 < 30 ? String(from + 25) : null } });
    }
    return route.fulfill({ json: pending.filter((r) => (!q.get("plugin") || r.plugin === q.get("plugin")) && (!q.get("kind") || r.kind === q.get("kind"))
      && (q.get("conversation") !== "none" || r.session_id === null)) });
  });
  await page.route(/\/api\/v1\/approvals\/\d+\/decide$/, (route) => {
    const id = Number(/approvals\/(\d+)\/decide/.exec(route.request().url())![1]);
    const body = route.request().postDataJSON();
    decisions.push({ id, body });
    if (body.scope === "always" && body.confirm !== true && id === 21) {
      return route.fulfill({ json: { id, decided: false, posture: "ask", warning: { reason: "medium: a send tool, from a checked publisher" } } });
    }
    pending = pending.filter((r) => r.id !== id);
    return route.fulfill({ json: { id, decision: body.decision === "deny" ? "denied" : "approved", scope: body.scope ?? null, resumed: false, status: "ok" } });
  });

  // No plan is held either, so the line under the title counts the cards alone.
  await page.route(/\/api\/v1\/waiting\/plans$/, (route) => route.fulfill({ json: [] }));
  await page.goto("/app/approvals");
  await expect(page.getByRole("heading", { level: 1, name: "Approvals" })).toBeVisible();
  await expect(page.getByText(`${total} waiting on you`)).toBeVisible();
  // Approvals is a page of Today: no door of its own, so Today is the lit one, and the way back says so.
  await expectLit(page, "Today");
  await expect(page.getByRole("link", { name: "back to Today" })).toBeVisible();
  const items = page.getByTestId("queue-item");
  await expect(items).toHaveCount(total);
  const detail = page.getByTestId("queue-detail");
  const first = items.first();
  // The card in front of you is the selected one. On a phone it is drawn above the list and its own row leaves the list (`Queue.tsx`), so its
  // selection is read whether or not the row is drawn.
  await expect(first.getByRole("option", { includeHidden: true })).toHaveAttribute("aria-selected", "true");
  if (info.project.name === "phone") await expect(first).toBeHidden();
  await centred(detail.getByTestId("approval-verbs"));
  await expectOnScreen(page, detail.getByTestId("approval-verbs").getByRole("button", { name: "Allow once Y", exact: true }), "the card in front of you's Allow once");
  // A wider yes the card does not lead with is under More (`cardVerbs.ts`: at most three buttons in sight), and More brings it on screen.
  await expect(detail.getByRole("button", { name: /^Always allow/ })).toHaveCount(0);
  await detail.getByTestId("approval-more").click();
  await expectOnScreen(page, detail.getByRole("button", { name: "Always allow this tool" }), "its Always allow");
  await expectOnScreen(page, detail.getByTestId("approval-verbs").getByRole("button", { name: /^Don't allow/ }), "its Deny");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the long names and the 2 kB action do not widen the page").toBe(true);
  const listBox = await page.getByRole("listbox", { name: "waiting for you" }).boundingBox();
  expect(listBox!.height, "twenty-eight cards scroll inside the list; they do not make the page a wall").toBeLessThan(page.viewportSize()!.height);

  // The rewritten card: its values are text, and what acts is written out where the owner reads it.
  await items.filter({ hasText: "\\x1b]0;pwned\\x07" }).getByRole("option").click();
  await expect(detail.getByText("\\u202eevil\\x9b2J", { exact: false })).toBeVisible();
  await expect(page.locator("img[src='x']")).toHaveCount(0);
  await centred(detail.getByTestId("approval-verbs"));
  await expectOnScreen(page, detail.getByTestId("approval-verbs").getByRole("button", { name: "Allow once Y", exact: true }), "the rewritten card's Allow once");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-queue-${theme}`);
  }
  // The desktop project is read at 1366; the design is also read at 1280, so the same two themes there.
  if (info.project.name === "desktop") {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await shot(page, info, `1-queue-1280-${theme}`);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
  }

  // The keyboard: J and K move, Y decides the card in front of you bound to its fingerprint, and the next one arrives held until read.
  const [firstId, secondId] = await Promise.all([0, 1].map(async (i) => Number(await items.nth(i).getAttribute("data-approval"))));
  await first.getByRole("option").click();
  await page.keyboard.press("j");
  await expect(items.nth(1).getByRole("option", { includeHidden: true })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("k");
  await expect(first.getByRole("option", { includeHidden: true })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("y");
  // HELD, NOT SENT: the card in front moves on at the tap; the second Y, straight after the first, is a reflex and decides nothing.
  await expect(items.nth(1).getByRole("option", { includeHidden: true })).toHaveAttribute("aria-selected", "true");
  await expect(detail.getByTestId("approval-card")).toBeFocused();
  await page.keyboard.press("y");
  await expect(page.getByTestId("undo-toast")).toHaveCount(1);
  expect(decisions.length, "nothing is sent while the decide is held").toBe(0);
  await expect.poll(() => decisions.length, { timeout: 15_000 }).toBe(1);
  await page.waitForTimeout(500);
  expect(decisions.length, "a second press of Y, straight after the first, decides nothing").toBe(1);
  expect(decisions[0]).toEqual({ id: firstId, body: { decision: "approve", scope: "once", content_sha256: String(firstId).padStart(64, "0") } });
  await expect(items).toHaveCount(total - 1);
  await expect(items.first().getByRole("option", { includeHidden: true })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("n");
  await expect.poll(() => decisions.length, { timeout: 15_000 }).toBe(2);
  expect(decisions[1]).toEqual({ id: secondId, body: { decision: "deny", content_sha256: String(secondId).padStart(64, "0") } });
  await expect(items).toHaveCount(total - 2);

  // The switch is in Settings; off, no letter does anything on Approvals, and the buttons still do.
  await page.goto("/app/settings/approvals");
  const keys = page.getByRole("switch", { name: "Single-key shortcuts" });
  await expect(keys).toHaveAttribute("aria-checked", "true");
  await keys.click();
  await expect(keys).toHaveAttribute("aria-checked", "false");
  await shot(page, info, "2-switch-off");
  await page.goto("/app/approvals");
  await expect(items).toHaveCount(total - 2);
  const firstNow = await items.first().getAttribute("data-approval");
  await page.waitForTimeout(900);
  for (const k of ["j", "k", "y", "n", "t"]) await page.keyboard.press(k);
  expect(decisions.length, "with the switch off J K Y N T do nothing").toBe(2);
  await expect(items.first().getByRole("option", { includeHidden: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("queue-detail").getByRole("button", { name: "Allow once", exact: true })).toBeVisible();
  await expect(page.getByTestId("queue-detail").locator("kbd")).toHaveCount(0);
  await expect(page.getByText(/\bmove\b/), "the keys hint is not drawn").toHaveCount(0);
  expect(await items.first().getAttribute("data-approval")).toBe(firstNow);
  await page.goto("/app/settings/approvals");
  await page.getByRole("switch", { name: "Single-key shortcuts" }).click();
  await expect(page.getByRole("switch", { name: "Single-key shortcuts" })).toHaveAttribute("aria-checked", "true");
  await page.goto("/app/approvals");
  await expect(items).toHaveCount(total - 2);

  // An always on a send tool is a sheet with a warning, with nothing written, until the second tap.
  const send = items.filter({ hasText: "send_mail" });
  await expect(send, "the list names the tool without its connector's prefix").not.toContainText("mcp__");
  await send.getByRole("option").click();
  await centred(detail.getByTestId("approval-verbs"));
  await detail.getByTestId("approval-more").click();
  await detail.getByRole("button", { name: /^Always allow/ }).click();
  const warning = page.getByRole("dialog", { name: "Allow mcp__mail__send_mail without asking?" });
  await expect(warning).toBeVisible();
  await expectOnScreen(page, warning.getByRole("button", { name: "Keep Ask" }), "Keep Ask");
  await expectOnScreen(page, warning.getByRole("button", { name: "Allow mcp__mail__send_mail without asking" }), "the confirming Allow");
  await shot(page, info, "3-warning");
  expect(decisions.at(-1)).toMatchObject({ id: 21, body: { scope: "always" } });
  expect(decisions.at(-1)!.body.confirm).toBeUndefined();
  await page.keyboard.press("Escape");
  await expect(warning).toHaveCount(0);
  // More stays open on the card the owner opened it on, or folds again; either way Always allow is reached the owner's way.
  if (await detail.getByTestId("approval-more").isVisible()) await detail.getByTestId("approval-more").click();
  await detail.getByRole("button", { name: /^Always allow/ }).click();
  await warning.getByRole("button", { name: "Allow mcp__mail__send_mail without asking" }).click();
  await expect.poll(() => decisions.at(-1)?.body.confirm).toBe(true);
  await expect(items.filter({ hasText: "send_mail" })).toHaveCount(0);

  // The address narrows: cards with no conversation are listed, say so, and offer no turn to open.
  await page.goto("/app/approvals?conversation=none");
  await expect(items).toHaveCount(4);
  await expect(page.getByText(/^Only no conversation/)).toBeVisible();
  await expect(items.first().getByTestId("queue-meta")).toContainText("No conversation");
  await expect(page.getByRole("link", { name: /^Open the turn/ })).toHaveCount(0);
  // An install is decided on its own page and nowhere else: its card here is a title and the way there, by its own id, with no verb.
  await page.locator('[data-testid="queue-item"][data-approval="24"]').getByRole("option").click();
  await expect(detail.getByRole("link", { name: /^Open the install card/ })).toHaveAttribute("href", /\/plugins\/install\/24$/);
  await expect(detail.getByTestId("approval-verbs")).toHaveCount(0);
  await expect(detail.getByRole("button")).toHaveCount(0);
  await shot(page, info, "4-no-conversation");
  await page.getByRole("button", { name: "Show all" }).click();
  await expect(page).not.toHaveURL(/conversation=none/);

  // Decided today: a cursor while every decision on the page is from today.
  await expect(page.getByTestId("history-row")).toHaveCount(25);
  const more = page.getByRole("button", { name: "Load more" });
  await centred(more);
  await expectOnScreen(page, more, "Load more");
  await more.click();
  await expect(page.getByTestId("history-row")).toHaveCount(30);

  // The API gone: the failure says what failed and offers the retry, and the retry recovers.
  down.on = true;
  await page.goto("/app/approvals");
  await expect(page.getByText("Could not read what needs you: the approvals store is not readable")).toBeVisible();
  const retry = page.getByRole("button", { name: "Retry" }).first();
  await expectOnScreen(page, retry, "Retry");
  await shot(page, info, "5-failed");
  down.on = false;
  await retry.click();
  await expect(page.getByText(/Could not read what needs you/)).toHaveCount(0);
});

test("J9 Today lists a card and a connector missing its token, and a question typed there is sent in a new chat that answers once", async ({ page }, info) => {
  await signedIn(page);
  const card = { id: 31, trace_id: "t-31", tool: "mcp__google-workspace__draft_gmail_message", plugin: "google-workspace", kind: "plugin_tool",
    rule: "plugin-tool-asks", requested_at: Date.now() - 180_000, decided_at: null, sentence: "Save a draft in Gmail to Dana Reed" };
  const plugins = [
    { name: "home-assistant", title: "Home Assistant", state: "needs_secret", tier: "medium" },
    { name: "filesystem", title: "Filesystem", state: "installed", tier: "low" },
  ];
  await page.route(/\/api\/v1\/approvals$/, (route) => route.fulfill({ json: [card] }));
  await page.route(/\/api\/v1\/plugins$/, (route) =>
    route.request().method() === "GET" ? route.fulfill({ json: plugins }) : route.continue());
  await page.goto("/app/today");
  await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)(, .+)?\.$/ })).toBeVisible();
  await expectLit(page, "Today");
  await expect(page.getByText("Two things need you.")).toBeVisible();

  // The ask box is on the first screen, and its Send is reachable.
  const box = page.getByRole("textbox", { name: "Message" });
  await expectOnScreen(page, box, "the ask box");

  // Needs you: the waiting card, and the plugin that cannot start without its token. The plugin that is installed is not a row.
  const needs = page.getByRole("region", { name: "Needs you" });
  const token = needs.getByRole("link", { name: /Home Assistant needs its token/ });
  await token.scrollIntoViewIfNeeded();
  await expectOnScreen(page, token, "the token row");
  await expect(needs.getByText("Needs token")).toBeVisible();
  await expect(needs.getByRole("link", { name: /Save a draft in Gmail to Dana Reed/ })).toBeVisible();
  await expect(needs.getByText(/Filesystem/)).toHaveCount(0);
  // The row opens the plugin's own page, where its token is added (`Needs.tsx`).
  await expect(token).toHaveAttribute("href", "/app/plugins/home-assistant");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot(page, info, `1-today-${theme}`);
  }

  // A question typed here is sent in a new chat, once: the words are in the thread and one answer comes back.
  await box.fill("what is waiting on me today");
  await expectOnScreen(page, page.getByRole("button", { name: "Send" }), "Send");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page).toHaveURL(/\/app\/chat\/[^/?#]+$/);
  await expect(page.getByText("what is waiting on me today").first()).toBeVisible();
  await expect(ANSWERS(page).first()).toBeVisible();
  await expect(ANSWERS(page)).toHaveCount(1);
  await shot(page, info, "2-sent");

  // A refresh of that chat sends nothing: the words were carried in the navigation, not the address.
  await page.reload();
  await expect(page.getByText("what is waiting on me today").first()).toBeVisible();
  // Resent words would draw a second bubble at once, where a second answer is slower to land.
  await expect(page.getByTestId("asked").filter({ hasText: "what is waiting on me today" })).toHaveCount(1);
  await expect(ANSWERS(page)).toHaveCount(1);
});

/** A host's folders, as the broker offers them: the home it starts at, a few folders in it, and one with a name too long for a phone. */
const HOME = "/home/example";
const LONG = "a-folder-name-far-too-long-for-the-line-it-sits-on-in-any-viewport-so-it-wraps";
const TREE: Record<string, string[]> = {
  [HOME]: ["Documents", "Downloads", "code", LONG],
  [`${HOME}/Documents`]: ["Notes", "Receipts", "Tax 2025"],
  [`${HOME}/Documents/Notes`]: ["homelab", "journal"],
};

test("J10 the filesystem connector installs from the checked list with its folder picked from the sheet", async ({ page }, info) => {
  const writes: { what: string; body?: unknown }[] = [];
  const asked: string[] = [];
  const plugin = { ...wornCard().preview.plugin, name: "filesystem", source: "checked:filesystem", tier: "low", hosts: [], services: [], secrets: [],
    can: ["read and write the folder you pick, shown to it as /data", "reach no host", "run in its own room"],
    cant: ["reach the network", "hold any secret", "see anything outside the folder you pick"], files: [{ path: "/data", mode: "rw", host_dir: null }] };
  const row = { ...wornCard(), id: 78, trace_id: `plugin-install:${JOB}`, preview: { ...wornCard().preview, plugin, action: "Install connector filesystem 1.0.2" } };
  await signedIn(page);
  await page.route(/\/api\/v1\/plugins$/, (route) => route.fulfill({ json: [] }));
  await page.route("**/api/v1/plugins/checked", (route) =>
    route.fulfill({ json: [{ name: "filesystem", title: "Filesystem", tier: "low", version: "1.0.2", installed: false }] }));
  await page.route("**/api/v1/plugins/install", (route) => route.fulfill({ json: { job: JOB } }));
  await page.route(`**/api/v1/plugins/install/${JOB}`, (route) => route.fulfill({ json: { state: "needs_accept", step: "card", card_id: 78 } }));
  await page.route("**/api/v1/approvals/78", (route) => route.fulfill({ json: row }));
  await page.route("**/api/v1/approvals/78/decide", (route) => {
    writes.push({ what: "decide" });
    return route.fulfill({ json: { id: 78, decision: "approved", resumed: false, status: "installed", output: "filesystem is installed.", connect: [] } });
  });
  await page.route("**/api/v1/plugins/filesystem/settings", (route) => {
    writes.push({ what: "settings", body: route.request().postDataJSON() });
    return route.fulfill({ json: { files: route.request().postDataJSON().files.map((f: object) => ({ ceiling: "rw", ...f })) } });
  });
  await page.route("**/api/v1/folders**", (route) => {
    const path = new URL(route.request().url()).searchParams.get("path") || HOME;
    asked.push(path);
    return path in TREE ? route.fulfill({ json: { path, root: HOME, folders: TREE[path], truncated: false, pickable: path !== HOME, home: true } })
      : route.fulfill({ status: 400, json: { error: "mount_system", detail: `'${path}' is at or under /etc, which the kernel or the system keeps and no room is given` } });
  });

  // Add from the checked list: the install page follows the job to its card.
  await page.goto("/app/plugins");
  await toMarketplace(page);
  await page.getByRole("button", { name: "Add filesystem" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Filesystem" })).toBeVisible();
  const install = page.getByRole("button", { name: /^Install/ });
  await expect(install).toBeDisabled();

  // The sheet opens at the start, which can be walked and never taken.
  const browse = page.getByRole("button", { name: "Browse for /data" });
  await browse.scrollIntoViewIfNeeded();
  await expectOnScreen(page, browse, "Browse");
  // A place typed that the broker refuses is its sentence in the sheet, with the way back to the start.
  await page.getByRole("textbox", { name: "Folder for /data" }).fill("/etc");
  await browse.click();
  const sheet = page.getByRole("dialog", { name: "Pick a folder" });
  await expect(sheet.getByText(/Could not read that folder: '\/etc' is at or under \/etc/)).toBeVisible();
  await expectOnScreen(page, sheet.getByRole("button", { name: "Retry" }), "Retry");
  await shot(page, info, "0-refused");
  await sheet.getByRole("button", { name: "Retry" }).click();
  await expect(sheet.getByRole("button", { name: "Documents" })).toBeVisible();
  const use = sheet.getByRole("button", { name: "Use this folder" });
  await expectOnScreen(page, use, "Use this folder");
  await expect(use).toBeDisabled();
  await expectOnScreen(page, sheet.getByRole("button", { name: LONG }), "the folder with the long name");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-sheet-${theme}`);
  }

  // Walk in, see where it is, take it.
  await sheet.getByRole("button", { name: "Documents" }).click();
  await sheet.getByRole("button", { name: "Notes" }).click();
  await expect(sheet.getByText("Selected:")).toContainText("~/Documents/Notes");
  await expect(sheet.getByRole("navigation", { name: "folder path" }).getByRole("button")).toHaveText(["~", "Documents", "Notes"]);
  await expect(use).toBeEnabled();
  await shot(page, info, "2-walked");
  await use.click();
  await expect(sheet).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Folder for /data" })).toHaveValue(`${HOME}/Documents/Notes`);
  expect(asked).toEqual(["/etc", HOME, `${HOME}/Documents`, `${HOME}/Documents/Notes`]);

  // Install: approve first, then the folder picked, in the mode the plugin declared at the least reach.
  await expect(install).toBeEnabled();
  await install.click();
  await expect(page.getByText("Its sandbox starts the first time a chat needs it.")).toBeVisible();
  expect(writes).toEqual([{ what: "decide" }, { what: "settings", body: { files: [{ path: "/data", host_dir: `${HOME}/Documents/Notes`, mode: "ro" }] } }]);
  await expect(page.getByText(`${HOME}/Documents/Notes → /data · read-only`)).toBeVisible();
  await shot(page, info, "3-installed");
});

test("J11 a space of the checked list asks on the install card, lists its widgets, connectors and exact reads whole, and installs with one decision and no folder", async ({ page }, info) => {
  const writes: string[] = [];
  const LONG_ARG = "a-watch-argument-far-too-long-for-the-line-it-sits-on-in-any-viewport-so-it-wraps-and-never-widens-the-page";
  const space = {
    name: "homelab", title: "Homelab", icon: "server", memory: { area: "homelab" }, asks: ["Did every backup finish?"],
    plugins: ["checked:proxmox", "registry:io.github.grafana/mcp-grafana"],
    watch: [{ id: "hosts", plugin: "proxmox", tool: "list_nodes", args: { filter: LONG_ARG }, every: "15m" }],
    blocks: [{ id: "hosts", kind: "table", from: "hosts", columns: ["node", "status", "cpu", "mem", "a-column-name-far-too-long-for-the-line-it-sits-on-in-any-viewport"], today: true }],
  };
  const plugin = { name: "homelab", version: "", source: "checked:homelab", publisher: "checked", image: { kind: "none", ref: "" },
    tier: "low", tier_reason: "a space brings no host, secret, folder or code of its own, so nothing is scored", inferred: [], hosts: [], services: [], secrets: [], files: [],
    tools: [], skills: [], space,
    can: ["keep its notes in the homelab memory area", "show 1 widget on a page of its own",
      "read 1 tool of connectors you installed on a clock; a tool that is not a read at Allow does not run",
      "suggest 2 connectors, each of which installs through its own card", "offer 1 quick ask"],
    cant: ["install or change a connector", "write or send through a connector, or call anything but a read at Allow", "hold a secret, or reach a host of its own", "run code"], spec_digest: "e".repeat(64) };
  const row = { ...wornCard(), id: 79, trace_id: `plugin-install:${JOB}`, preview: { ...wornCard().preview, plugin, action: "Install space homelab" } };
  await signedIn(page);
  await page.route("**/api/v1/plugins/install/*", (route) => route.fulfill({ json: { state: "needs_accept", step: "card", card_id: 79 } }));
  await page.route("**/api/v1/approvals/79", (route) => route.fulfill({ json: row }));
  await page.route("**/api/v1/approvals/79/decide", (route) => {
    writes.push(`decide ${route.request().postDataJSON().decision}`);
    return route.fulfill({ json: { id: 79, decision: "approved", resumed: false, status: "installed", connect: [],
      output: "The space homelab is installed. It runs no code and installed no connector." } });
  });

  await page.goto(`/app/plugins/install/${JOB}`);
  await expect(page.getByRole("heading", { level: 2, name: "Homelab" })).toBeVisible();
  await expect(page.getByText("A space from a built-in template", { exact: true })).toBeVisible();
  // A space ran no pull and no tool check, so the page draws none of the install's steps above its card.
  await expect(page.getByRole("list", { name: "install steps" })).toHaveCount(0);

  // The Space section starts open and holds all of it; the long argument and column wrap inside the page.
  const section = page.getByRole("button", { name: /^Space/ });
  await expect(section).toHaveAttribute("aria-expanded", "true");
  for (const label of ["widgets", "suggested connectors", "quick asks"]) {
    await page.getByRole("list", { name: label }).scrollIntoViewIfNeeded();
    await expect(page.getByRole("list", { name: label })).toBeVisible();
  }
  // The exact reads, what the space will send, are one tap down in a fold, whole (`SpaceBody` in plugins/Space.tsx).
  await expect(page.getByRole("list", { name: "exact reads" })).toHaveCount(0);
  const exact = page.getByRole("button", { name: "The exact read · 1" });
  await exact.scrollIntoViewIfNeeded();
  await exact.click();
  /* The rule's line wraps, so its inline text has no one centre to hit: the list that holds it is the block that must be on screen. */
  const rules = page.getByRole("list", { name: "exact reads" });
  await rules.scrollIntoViewIfNeeded();
  await expect(rules.getByText(new RegExp(`list_nodes .*${LONG_ARG}`))).toBeVisible();
  await expectOnScreen(page, rules, "the exact reads");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the long argument does not widen the page").toBe(true);

  // There is no folder to pick, so Create space is live, and a space has no tools, hosts, secrets or skills to open.
  const install = page.getByRole("button", { name: /^Create space/ });
  await install.scrollIntoViewIfNeeded();
  await expectOnScreen(page, install, "Create space");
  await expect(install).toBeEnabled();
  await expectOnScreen(page, page.getByRole("button", { name: /^Cancel/ }), "Cancel");
  for (const name of [/^Tools/, /^Hosts/, /^Secrets/, /^Skills/]) await expect(page.getByRole("button", { name })).toHaveCount(0);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-card-${theme}`);
  }

  // One decision and nothing else; the card says it was created and offers no plugin page.
  await install.click();
  await expect(page.getByText("Created. Each connector it suggests asks you on its own card.")).toBeVisible();
  await expect(page.getByText("The space homelab is installed. It runs no code and installed no connector.")).toBeVisible();
  await expect(page.getByRole("link", { name: /^Open Homelab/ })).toHaveCount(0);
  expect(writes).toEqual(["decide approve"]);
  await shot(page, info, "2-installed");
});

/** A worn instance's calls: a draft waiting, a send you approved, a start you denied, a tool switched off, a refusal with a long
 *  tool name, reads on this network and out of it, and the gateway's outcome row, which is not a call. Fed through the routes the page reads. */
function wornActivity() {
  const now = Date.now();
  const line = (over: Record<string, unknown>) => ({ ts_ms: now, trace_id: "t-1", known: true, rule: "allowed", decision: "allow", ...over });
  const lines = [
    line({ ts_ms: now - 60_000, tool: "mcp__google-workspace__draft_gmail_message", span_id: "a", decision: "need_approval", rule: "plugin-ask", input_digest: "draft_gmail_message(to, subject)\nto: dana@example.test", host: "gmail.googleapis.com" }),
    line({ ts_ms: now - 120_000, tool: "mcp__google-workspace__send_gmail_message", span_id: "b", decision: "need_approval", rule: "plugin-ask", input_digest: "send_gmail_message(to, subject)", host: "gmail.googleapis.com" }),
    line({ ts_ms: now - 110_000, tool: "mcp__google-workspace__send_gmail_message", span_id: "b", approval_id: "2", scope: "once", rule: "approved-by-owner", host: "gmail.googleapis.com" }),
    line({ ts_ms: now - 100_000, tool: "mcp__google-workspace__send_gmail_message", span_id: "b", decision: "executed", rule: "broker-dispatch" }),
    line({ ts_ms: now - 180_000, tool: "mcp__proxmox__start_vm", span_id: "c", decision: "need_approval", rule: "plugin-ask", host: "node1.home.arpa", trace_id: "t-2" }),
    line({ ts_ms: now - 200_000, tool: "mcp__discord__send_message", span_id: "d", decision: "deny", rule: "plugin-tool-off", plain: "That connector tool is switched off, or its connector's settings could not be checked, so the gateway refused it. Nothing was run." }),
    line({ ts_ms: now - 220_000, tool: "mcp__github__a_tool_with_a_name_that_is_far_too_long_for_the_line_it_sits_on_in_any_viewport", span_id: "e", decision: "deny", rule: "plugin-argument-missing", plain: "That connector tool asks you first, but the call left out something its card has to show you, so the gateway refused it before asking. Nothing was run." }),
    line({ ts_ms: now - 240_000, tool: "mcp__proxmox__list_tasks", span_id: "f", host: "node1.home.arpa", trace_id: "t-2" }),
    line({ ts_ms: now - 260_000, tool: "mcp__grafana__query_prometheus", span_id: "g", host: "grafana.home.arpa", trace_id: "t-2" }),
    line({ ts_ms: now - 280_000, tool: "mcp__google-workspace__search_gmail_messages", span_id: "h", host: "gmail.googleapis.com" }),
    line({ ts_ms: now - 2 * 86_400_000, tool: "mcp__filesystem__read_text_file", span_id: "i", trace_id: "t-3", host: "" }),
  ];
  const card = (id: number, span_id: string, over: Record<string, unknown> = {}) => ({ id, span_id, trace_id: "t-1", requested_at: now - 60_000, decided_at: null, decision: null, ...over });
  const cards = [card(1, "a"), card(2, "b", { decided_at: now - 110_000, decision: "approved", scope: "once" }),
    card(3, "c", { trace_id: "t-2", decided_at: now - 170_000, decision: "denied" })];
  const runs = [{ trace_id: "t-1", raw_prompt: "Morning triage", conversation_id: "s-1" }, { trace_id: "t-2", job: "Nightly backup check" }, { trace_id: "t-3", raw_prompt: "Backup notes", conversation_id: "s-3" }];
  const plugins = ["google-workspace", "proxmox", "grafana", "github", "discord", "filesystem"].map((name) => ({ name, title: name.replace(/(^|-)(\w)/g, (_, d, c) => (d ? " " : "") + c.toUpperCase()), state: "installed", tier: "low" }));
  return { lines, cards, runs, plugins };
}

test("J12 Activity lists one row per call with the host it reached, /activity/asked lists only the calls that asked, and Refused, off or blocked lists what did not run", async ({ page }, info) => {
  await signedIn(page);
  const data = wornActivity();
  const reads: string[] = [];
  await page.route(/\/api\/v1\/audit(\?.*)?$/, (route) => {
    const q = new URL(route.request().url()).searchParams;
    reads.push(`${q.get("decision") ?? "all"}${q.get("plugin") ? `:${q.get("plugin")}` : ""}`);
    const lines = data.lines.filter((l) => (!q.get("decision") || l.decision === q.get("decision")) && (!q.get("plugin") || l.tool.startsWith(`mcp__${q.get("plugin")}__`)));
    return route.fulfill({ json: { lines, total: lines.length, limit: 200, truncated: false } });
  });
  await page.route(/\/api\/v1\/approvals(\?.*)?$/, (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const history = new URL(route.request().url()).searchParams.get("state") === "history";
    return route.fulfill({ json: history ? { items: data.cards.filter((c) => c.decided_at), total: 2, limit: 100, cursor: null } : data.cards.filter((c) => !c.decided_at) });
  });
  await page.route(/\/api\/v1\/runs(\?.*)?$/, (route) => route.fulfill({ json: { items: data.runs, total: data.runs.length } }));
  await page.route(/\/api\/v1\/plugins$/, (route) => (route.request().method() === "GET" ? route.fulfill({ json: data.plugins }) : route.continue()));

  await page.goto("/app/activity");
  await expect(page.getByRole("heading", { level: 1, name: "Activity" })).toBeVisible();
  await expectLit(page, isPhone(page) ? "Activity" : "Advanced");
  const rows = page.getByTestId("call");
  await expect(rows).toHaveCount(9);
  await expect(page.getByRole("button", { name: "All", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the long tool name does not widen the page").toBe(true);
  // The waiting card is the one amber tag; the refusals are red; a host on this network is marked as having stayed.
  await expect(page.locator(".badge-signal")).toHaveCount(1);
  // The tags are the prototype's words (`tagOf` in activity/words.ts): a card still waiting says Asked, in amber.
  await expect(rows.first().locator(".badge-signal")).toHaveText("Asked");
  await expect(page.locator(".badge-stop")).toHaveCount(3);
  const chips = page.locator('[data-testid="host-chip"]:visible');
  await expect(chips.filter({ hasText: "node1.home.arpa" }).first()).toHaveAttribute("data-where", "here");
  await expect(chips.filter({ hasText: "gmail.googleapis.com" }).first()).toHaveAttribute("data-where", "sent");
  await expectOnScreen(page, page.getByRole("button", { name: "Asked you" }), "the Asked you segment");
  await expectOnScreen(page, page.getByRole("button", { name: "Refused, off or blocked" }), "the Refused, off or blocked segment");
  await expectOnScreen(page, rows.first().locator(".badge"), "the first row's tag");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await page.evaluate(() => window.scrollTo(0, 0));
    await shot(page, info, `1-all-${theme}`);
  }
  if (info.project.name === "desktop") {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await shot(page, info, `1-all-1280-${theme}`);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
  }

  // Asked you: the address changes and only the calls that asked are left, whatever was decided.
  await page.getByRole("button", { name: "Asked you" }).click();
  await expect(page).toHaveURL(/\/app\/activity\/asked$/);
  await expect(rows).toHaveCount(3);
  for (const kind of await rows.evaluateAll((els) => els.map((el) => el.getAttribute("data-kind")))) expect(kind).toBe("asked");
  await expect(rows.filter({ hasText: "start_vm" }).locator(".badge")).toHaveText("Denied");
  await expect(rows.filter({ hasText: "send_gmail_message" }).locator(".badge")).toHaveText("Approved");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `2-asked-${theme}`);
  }

  // A refresh lands on the same rows; Refused, off or blocked lists what did not run, and a plugin picked in the Plugin list narrows it.
  await page.reload();
  await expect(rows).toHaveCount(3);
  await page.getByRole("button", { name: "Refused, off or blocked" }).click();
  await expect(page).toHaveURL(/\/app\/activity\/refused$/);
  await expect(rows).toHaveCount(3);
  await expect(rows.filter({ hasText: "send_message" }).locator(".badge")).toHaveText("Off");
  await page.getByRole("combobox", { name: "Connector" }).selectOption({ label: "Proxmox" });
  await expect(page).toHaveURL(/\/app\/activity\/plugin\/proxmox\/refused$/);
  await expect(rows).toHaveCount(1);
  await shot(page, info, "3-refused-proxmox");
  expect(reads).toContain("need_approval:proxmox");

  // Nothing matching is a calm sentence; the way out is the filters themselves (the prototype draws no clear-the-filter button): All plugins, then All.
  await page.getByRole("combobox", { name: "Connector" }).selectOption({ label: "Grafana" });
  await expect(page.getByText("Nothing from Grafana in this reading.")).toBeVisible();
  await expect(page.getByRole("button", { name: "clear the filter" })).toHaveCount(0);
  await shot(page, info, "4-empty");
  await page.getByRole("combobox", { name: "Connector" }).selectOption({ label: "All connectors" });
  await expect(page).toHaveURL(/\/app\/activity\/refused$/);
  await page.getByRole("group", { name: "Outcome" }).getByRole("button", { name: "All", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/activity$/);
  await expect(rows).toHaveCount(9);
});
