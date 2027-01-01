/* THE SPACES, in a real browser at both viewports. The routes they read are answered here (`GET /spaces`, `/spaces/{name}`, `/spaces/{name}/blocks`, the templates,
 * the layout route, the checked list, the plugins, the chats and the claims): what is under test is what the owner sees, and a watch rule read in a real room is W1's
 * (`watch.spec.ts`). The Homelab space is the LLD's own example; the hosts, the listing and the numbers are synthetic.
 *
 * Asserted: the rail's Spaces door (desktop) or the Spaces tab (phone) opens the index, whose card opens a space, which the rail then lists and lights; each block shows what its rule is in
 * (data with a meter and a line, a result in words, a column a row lacks as a dash, stale with when it was read, off with the reason); nothing overflows the page; the colours are
 * the rules' (no amber on a page that waits on nobody, `--stop` only on a read that failed); New space asks for a space from a template and starts its cards; and the
 * five tabs say what their routes say. Screenshots in both themes. */
import { expect, test, type Page } from "@playwright/test";
import { expectLit, expectOnScreen, shot, signedIn } from "./helpers";

const HOUR = 3_600_000;
const row = (name: string, title: string) => ({ name, title, manifest_title: title, icon: "server", hue: "c2", template: "homelab", plugins: ["checked:proxmox"],
  asks: ["Did every backup finish?"], memory: { area: name }, layout: { hide: [] as string[], title: null as string | null }, chats: 2, source: `checked:${name}`, installed_at: 1 });
const TEMPLATES = [
  { id: "homelab", name: "Homelab", icon: "server", blurb: "Servers, backups and what is running.", widgets: "", picks: [
    { name: "Proxmox", kind: "package", source: "" }, { name: "Grafana", kind: "checked", source: "checked:grafana" }], reads: { label: "Proxmox host URL", value: "node1.home.arpa:8006", folders: false },
    space: { title: "Homelab" } },
  { id: "custom", name: "Custom", icon: "settings", blurb: "Start empty.", widgets: "", picks: [], reads: { label: "Sources", value: "Added with each connector", folders: false }, space: { title: "My space" } },
];
const rule = (id: string, plugin: string, tool: string, over: Record<string, unknown>) => ({
  id, plugin, tool, every: "15m", state: "ready", says: "", at: Date.now() - 4 * 60_000, tried: Date.now() - 4 * 60_000, data: null, ...over });
const BLOCKS = {
  name: "homelab",
  blocks: [
    { id: "hosts", kind: "table", from: "hosts", columns: ["node", "status", "cpu", "mem", "up"], today: true },
    { id: "site-backup", kind: "stats", from: "disk", columns: ["used", "trend"], today: false },
    { id: "backups", kind: "list", from: "backups", columns: ["vm", "result"], today: false },
    { id: "files", kind: "list", from: "files", columns: ["text"], today: false },
    { id: "alerts", kind: "status", from: "alerts", columns: ["name", "state"], today: false },
  ],
  watch: [
    rule("hosts", "proxmox", "list_nodes", { data: { nodes: [
      { node: "node1", status: "online", cpu: 12.5, mem: 71, up: "41d" }, { node: "node2", status: "online", cpu: 3, mem: 38 }, { node: "nas01", status: "online", cpu: 9, mem: 22, up: "88d" }] } }),
    rule("disk", "grafana", "query_range", { data: { used: "94%", trend: [71, 74, 76, 79, 83, 86, 84, 88, 90, 91, 93, 94] } }),
    rule("backups", "proxmox", "list_tasks", { state: "stale", every: "5m", at: Date.now() - 3 * HOUR, tried: Date.now() - 4 * 60_000, says: "The room did not answer.",
      data: { tasks: [{ vm: "VM 201 media", result: "failed: out of space" }, { vm: "VM 202 ci", result: "ok" }] } }),
    rule("files", "filesystem", "list_directory", { every: "5m", data: { text: "[DIR] Documents\n[DIR] Scans\n[FILE] notes.txt" } }),
    rule("alerts", "grafana", "list_alerts", { state: "off", says: "list_alerts is set to Ask, so the space does not read it.", at: null, tried: null }),
  ],
  /* What the server counts of it (`core/spaces/app/summary.py`): the stale backups read is the one alert. */
  summary: { widgets: 5, states: { ready: 3, stale: 1, off: 1 }, alerts: 1, says: null, unfed: [] },
};

/** On a phone every control the page draws is a 44px target (the finger's, not the pointer's). */
async function expectTouchable(page: Page, what: string, locator: ReturnType<Page["locator"]>): Promise<void> {
  if (page.viewportSize()!.width > 600) return;
  for (const one of await locator.all()) {
    const box = await one.boundingBox();
    expect(box && box.height >= 43.5, `${what} is 44px high on a phone: ${JSON.stringify(box)}`).toBe(true);
  }
}

type Writes = Record<string, unknown>[];
/** What the layout route has kept for Homelab: a save is a patch of it, as the server's is, and the row carries it back. */
type Kept = { hide: string[]; title: string | null };

/** The routes the page reads. A PUT of the layout patches `kept` and answers the row, so a reload reads back what was saved. */
/** `installed`: the plugins `GET /plugins` lists. A widget that reads a plugin that is not installed is folded into that plugin's one "Needs setup" widget
 *  (`surfaces/spaces/needs.ts`), so a page that is to draw every block has every plugin its rules read installed. */
async function serve(page: Page, kept: Kept = { hide: [], title: null }, writes: Writes = [], installed: string[] = ["proxmox"]): Promise<void> {
  const homelab = () => ({ ...row("homelab", kept.title ?? "Homelab"), manifest_title: "Homelab", layout: { hide: [...kept.hide], title: kept.title },
    plugins: ["checked:proxmox", "checked:grafana", "registry:io.github.example/mcp-thing"] });
  await page.route(/\/api\/v1\/plugins\/checked$/, (route) => route.fulfill({ json: [
    { name: "proxmox", title: "Proxmox", tier: "medium", version: "1.0.0", installed: true },
    { name: "grafana", title: "Grafana", tier: "medium", version: "1.0.0", installed: false }] }));
  await page.route(/\/api\/v1\/plugins$/, (route) => route.fulfill({ json: installed.map((name) => (
    { name, title: name.charAt(0).toUpperCase() + name.slice(1), state: "installed", tier: "medium", source: `checked:${name}` })) }));
  await page.route(/\/api\/v1\/plugins\/proxmox$/, (route) => route.fulfill({ json: { name: "proxmox", title: "Proxmox", state: "installed", tools: [], hosts: ["node1.home.arpa"],
    files: [{ path: "/mnt", mode: "ro", ceiling: "rw", host_dir: "/Users/me/Documents" }], secrets: [{ name: "PVE_TOKEN", kind: "token", held: false }] } }));
  await page.route(/\/api\/v1\/plugins\/install$/, (route) => route.fulfill({ json: { job: "j1" } }));
  // A new chat: the session is made, opened as an empty thread, and listed by the Chats pane; the space's own list holds two.
  await page.route(/\/api\/v1\/sessions(\?.*)?$/, (route) => {
    const request = route.request();
    if (request.method() === "POST") return route.fulfill({ json: { id: "s1" } });
    return route.fulfill({ json: request.url().includes("space=homelab")
      ? [{ id: "c1", title: "Did the backups finish", messages: 4, updated_ms: Date.now() - HOUR }, { id: "c2", title: "Restart Jellyfin", messages: 2, updated_ms: Date.now() - 30 * HOUR }] : [] });
  });
  await page.route(/\/api\/v1\/sessions\/s1$/, (route) => route.fulfill({ json: { id: "s1", title: "", messages: [] } }));
  /* A claim as `GET /memory/claims` answers one (`Claim` in contract/wire.ts), every field present: the row reads them all. */
  const claim = (id: string, text: string, day: string | null, pinned: boolean) => ({ id, text, day, pinned, source: "chat", label: "own", kind: "fact", area: "homelab",
    person: null, state: "live", tainted: false, sha256: id.repeat(32).slice(0, 64), parent: null, derived: 0, pin: null, chat: null, space: "homelab" });
  await page.route(/\/api\/v1\/memory\/claims\?.*$/, (route) => route.fulfill({ json: { claims: [
    claim("m1", "node1 is the primary node", "2026-11-01", true), claim("m2", "VM 203 is stopped on purpose", null, false)], next: null } }));
  await page.route(/\/api\/v1\/memory\/areas$/, (route) => route.fulfill({ json: { areas: [{ name: "homelab", count: 2 }] } }));
  await page.route(/\/api\/v1\/spaces(\/[^?]*)?(\?.*)?$/, (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^.*\/api\/v1/, "");
    if (route.request().method() === "POST") {
      writes.push({ post: path, body: route.request().postDataJSON() });
      return route.fulfill({ json: { name: "rack", title: "Rack", template: "homelab", source: "checked:rack" } });
    }
    if (path === "/spaces") return route.fulfill({ json: [homelab(), row("work", "Work")] });
    if (path === "/spaces/templates") return route.fulfill({ json: TEMPLATES });
    if (path === "/spaces/summary") return route.fulfill({ json: [{ name: "homelab", summary: BLOCKS.summary }, { name: "work", summary: null }] });
    if (path === "/spaces/homelab") return route.fulfill({ json: homelab() });
    if (path === "/spaces/homelab/blocks") return route.fulfill({ json: BLOCKS });
    return route.fulfill({ status: 404, json: { error: "no_such_space", detail: "No space by that name." } });
  });
  // Registered last, so it is asked first: a save of the layout.
  await page.route(/\/api\/v1\/spaces\/homelab\/layout$/, (route) => {
    const body = route.request().postDataJSON() as { hide?: string[]; title?: string };
    writes.push(body);
    if (body.hide) kept.hide = body.hide;
    if (body.title !== undefined) kept.title = body.title === "" || body.title === "Homelab" ? null : body.title;
    return route.fulfill({ json: homelab() });
  });
}

test("SP1 a space draws its blocks from what its rules last read, says what each rule is in, and the rail or the phone's tab opens it", async ({ page }, info) => {
  await signedIn(page);
  await serve(page, undefined, undefined, ["proxmox", "grafana", "filesystem"]);
  await page.goto("/app/today");
  const phone = info.project.name === "phone";

  // The way in: the rail's Spaces door, or Spaces in the phone's More, opens the index, where each space is a card. The rail lists the installed spaces only while
  // one is open (docs/specs/6-interface.md, "The rail").
  const nav = page.getByRole("navigation", { name: phone ? "tabs" : "mission control views" });
  if (!phone) await expect(nav.getByRole("link", { name: "Homelab", exact: true })).toHaveCount(0);
  if (phone) {
    await nav.getByRole("button", { name: "More" }).click();
    await page.getByTestId("sheet").getByRole("link", { name: "Spaces", exact: true }).click();
  } else await nav.getByRole("link", { name: "Spaces", exact: true }).click();
  await expect(page).toHaveURL(/\/app\/spaces$/);
  await page.getByRole("region", { name: "Your spaces" }).getByRole("link", { name: /^Homelab/ }).click();
  await expect(page).toHaveURL(/\/app\/spaces\/homelab$/);
  await expectLit(page, phone ? "Spaces" : "Homelab");
  if (!phone) await expect(nav.getByRole("link", { name: "Work" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Homelab" })).toBeVisible();
  await expect(page.getByText(/^5 widgets · 3 read · 1 alert · 1 off · from the Homelab template$/)).toBeVisible();

  // Each block is what its rule is in.
  const block = (name: string) => page.getByRole("region", { name, exact: true });
  await expect(block("Hosts").getByRole("cell", { name: "node1" })).toBeVisible();
  await expect(block("Hosts").getByRole("progressbar")).toHaveCount(6);
  // A column a row lacks is a dash, never a blank cell and never dev words ("not sent").
  await expect(block("Hosts").getByRole("cell", { name: "—", exact: true })).toHaveCount(1);
  await expect(block("Hosts").getByText(/not sent/i)).toHaveCount(0);
  await expect(block("Site backup").getByRole("img", { name: /trend, the last 12 readings/ })).toBeVisible();
  await expect(block("Backups").getByText("Stale", { exact: true })).toBeVisible();
  // A failed read says its cause in the page's own words, never the sentence the room answered with (`FILL.broke` in surfaces/spaces/words.ts).
  await expect(block("Backups")).toContainText("The latest read failed: Proxmox could not be read just now.");
  await expect(block("Backups")).not.toContainText("The room did not answer.");
  await expect(block("Backups")).toContainText("failed: out of space");
  await expect(block("Files").getByRole("listitem")).toHaveCount(3);
  await expect(block("Alerts").getByText("Off", { exact: true })).toBeVisible();
  await expect(block("Alerts")).toContainText("list_alerts is set to Ask");

  // The colours are the rules': nothing on this page waits on the owner, `--stop` is on the one read that failed (the Stale tag), and the table's meters are neutral.
  expect(await page.locator("main .text-signal, main .bg-signal-soft, main .bg-signal-solid").count()).toBe(0);
  expect(await page.locator("main .text-stop").allTextContents()).toEqual(["Stale"]);
  expect(await block("Hosts").locator("[data-tone]").count()).toBe(0);

  // Nothing runs off the page, and the table scrolls inside its card when it must.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  await expectOnScreen(page, block("Hosts").getByRole("cell", { name: "node1" }), "the first host");

  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-space-${theme}`);
  }
  // The design is also read at 1280.
  if (!phone) {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await shot(page, info, `1-space-1280-${theme}`);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
  }

  // `/spaces` is the index: a card for each space and the templates a new one starts from, and the phone's More holds no space.
  await page.goto("/app/spaces");
  await expect(page).toHaveURL(/\/app\/spaces$/);
  await expect(page.getByRole("heading", { level: 1, name: "Spaces" })).toBeVisible();
  const yours = page.getByRole("region", { name: "Your spaces" });
  await expect(yours.getByRole("link", { name: /^Homelab/ })).toHaveAttribute("href", "/app/spaces/homelab");
  await expect(yours.getByRole("link", { name: /^Work/ })).toBeVisible();
  await expect(page.locator('a[href*="/spaces/new?t="]')).toHaveCount(TEMPLATES.length);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-index-${theme}`);
  }
  if (phone) {
    await page.getByRole("button", { name: "More" }).click();
    await expect(page.getByTestId("sheet").getByRole("link", { name: "Work" })).toHaveCount(0);
  }
});

test("SP2 with no space installed the rail has no Spaces door, Settings and the phone's More are the way in, and /spaces says there are none and offers the templates", async ({ page }, info) => {
  await signedIn(page);
  await page.route(/\/api\/v1\/spaces$/, (route) => route.fulfill({ json: [] }));
  await page.route(/\/api\/v1\/spaces\/templates$/, (route) => route.fulfill({ json: TEMPLATES }));
  await page.route(/\/api\/v1\/memory\/areas$/, (route) => route.fulfill({ json: { areas: [] } }));
  await page.goto("/app/today");
  const phone = info.project.name === "phone";
  const nav = page.getByRole("navigation", { name: phone ? "tabs" : "mission control views" });
  if (phone) {
    await expect(nav.getByRole("link")).toHaveText([/^Today/, "Chat", "Activity", "Memory"]);
    await nav.getByRole("button", { name: "More" }).click();
  } else {
    await expect(nav.getByRole("link", { name: "Connectors", exact: true })).toBeVisible();
    await expect(nav.getByRole("link", { name: "Spaces", exact: true })).toHaveCount(0);
    await nav.getByRole("link", { name: "Settings", exact: true }).click();
  }
  const way = phone ? page.getByTestId("sheet").getByRole("link", { name: "Spaces", exact: true }) : page.getByRole("main").getByRole("link", { name: /^Spaces/ });
  await expect(way).toBeVisible();
  await expect(way).toHaveAttribute("href", "/app/spaces");
  await way.click();
  await expect(page).toHaveURL(/\/app\/spaces$/);
  await expect(page.getByText("No spaces yet. Chat works without one.")).toBeVisible();
  await expect(page.getByRole("main").getByRole("link", { name: "New space" })).toHaveAttribute("href", "/app/spaces/new");
  await expect(page.locator('a[href*="/spaces/new?t="]')).toHaveCount(TEMPLATES.length);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `3-none-${theme}`);
  }
  if (!phone) {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await shot(page, info, `3-none-1280-${theme}`);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
  }
});

test("SP3 the quick asks, Customize and the Connectors tab: a quick ask opens a chat with the words in its composer and sends nothing, a hidden block and a given name survive a reload, and the connectors say what the checked list says", async ({ page }, info) => {
  await signedIn(page);
  const kept: Kept = { hide: [], title: null };
  const writes: Writes = [];
  await serve(page, kept, writes);
  await page.goto("/app/spaces/homelab");
  const phone = info.project.name === "phone";
  const block = (name: string) => page.getByRole("region", { name, exact: true });
  await expect(block("Hosts")).toBeVisible();

  // The header and the tabs, as the prototype draws them.
  await expect(page.getByRole("button", { name: "Customize" })).toBeVisible();
  await expect(page.getByRole("button", { name: "New chat" })).toBeVisible();
  const tabs = page.getByRole("navigation", { name: "this space" });
  await expect(tabs.getByRole("link", { name: "Dashboard" })).toHaveAttribute("aria-current", "page");
  await expect(tabs.getByRole("link")).toHaveText([/^Dashboard$/, /^Chats/, /^Sources/, /^Connectors/, /^Memory$/]);
  await expect(page.getByRole("link", { name: /back to/ })).toHaveCount(0);
  await expectTouchable(page, "the head's buttons", page.getByRole("button", { name: /^(Customize|New chat)$/ }));
  await expectTouchable(page, "a tab", tabs.getByRole("link"));
  await expectTouchable(page, "a quick ask", page.getByRole("group", { name: "quick asks" }).getByRole("button"));

  // Customize: the sheet is on screen with the prototype's rows and the name, a switch hides the block at once and is saved, and the name is saved too.
  await page.getByRole("button", { name: "Customize" }).click();
  const sheet = page.getByTestId("sheet");
  await expectOnScreen(page, sheet.getByRole("button", { name: "Done" }), "Done");
  await expect(sheet.getByRole("textbox", { name: "Space name" })).toHaveValue("Homelab");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-customize-${theme}`);
  }
  await sheet.getByRole("switch", { name: "Hosts" }).click();
  await expect(sheet.getByRole("switch", { name: "Hosts" })).toHaveAttribute("aria-checked", "false");
  await sheet.getByRole("textbox", { name: "Space name" }).fill("Rack");
  await sheet.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Rack" })).toBeVisible();
  await expect(block("Hosts")).toHaveCount(0);
  await expect(block("Backups")).toBeVisible();
  expect(writes).toEqual([{ hide: ["hosts"] }, { title: "Rack" }]);
  // The rail names the space as the owner did, with no reload (the phone's Spaces tab opens the index, which names no space).
  if (!phone) await expect(page.getByRole("navigation", { name: "mission control views" }).getByRole("link", { name: "Rack" })).toBeVisible();

  // A reload draws the same page: no Hosts, and the name.
  await page.reload();
  await expect(block("Backups")).toBeVisible();
  await expect(block("Hosts")).toHaveCount(0);
  await expect(page.getByRole("heading", { level: 1, name: "Rack" })).toBeVisible();

  // Turned back on and named as the manifest names it, it is drawn again and is no name at all.
  await page.getByRole("button", { name: "Customize" }).click();
  await page.getByTestId("sheet").getByRole("switch", { name: "Hosts" }).click();
  await page.getByTestId("sheet").getByRole("textbox", { name: "Space name" }).fill("Homelab");
  await page.getByTestId("sheet").getByRole("button", { name: "Done" }).click();
  await expect(block("Hosts")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Homelab" })).toBeVisible();
  expect(writes.slice(2)).toEqual([{ hide: [] }, { title: "Homelab" }]);

  // The Plugins tab: installed with its tier and state and its page, one tap to add a checked one, and nothing the checked list does not hold.
  await tabs.getByRole("link", { name: /^Connectors/ }).click();
  await expect(page).toHaveURL(/\/app\/spaces\/homelab\/plugins$/);
  const plugins = page.getByRole("list", { name: "connectors" });
  await expect(plugins.getByRole("link", { name: "Proxmox" })).toHaveAttribute("href", "/app/plugins/proxmox");
  await expect(plugins.getByText("Installed", { exact: true })).toBeVisible();
  await expect(plugins.getByRole("button", { name: "Add Grafana" })).toBeVisible();
  await expectTouchable(page, "Add", plugins.getByRole("button"));
  // What the tab lists is what the page counts (`PluginsTab`): a registry name nothing installed answers to cannot be set up from here, so it is not listed.
  await expect(plugins.getByRole("listitem")).toHaveCount(2);
  await expect(plugins.getByText("Checked list · not installed")).toBeVisible();
  await expect(plugins.getByText(/mcp-thing/)).toHaveCount(0);
  // Add a plugin names another plugin in this space, from a sheet on this page.
  await page.getByRole("button", { name: "Add a connector" }).click();
  await expect(page.getByRole("dialog", { name: "Add a connector" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Add a connector" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /back to/ })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `2-plugins-${theme}`);
  }

  // A quick ask opens a new chat filed under the space (`/chat/new?space=`, `startChat.ts`): nothing is stored on the press, the words wait in its
  // composer as a draft, and nothing is sent: the page and the chat make no write at all, and the box still holds the words.
  await tabs.getByRole("link", { name: "Dashboard" }).click();
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `3-dashboard-${theme}`);
  }
  const posted: string[] = [];
  page.on("request", (request) => { if (request.method() !== "GET") posted.push(`${request.method()} ${new URL(request.url()).pathname.replace(/^.*\/api\/v1/, "")}`); });
  await page.getByRole("group", { name: "quick asks" }).getByRole("button", { name: "Did every backup finish?" }).click();
  await expect(page).toHaveURL(/\/app\/chat\/new\?space=homelab$/);
  await expect(page.getByRole("textbox", { name: "message" })).toHaveValue("Did every backup finish?");
  await page.waitForTimeout(1500);                       // long enough for a send, had one been made
  expect(posted).toEqual([]);
  await expect(page.getByRole("textbox", { name: "message" })).toHaveValue("Did every backup finish?");
  await shot(page, info, "4-chat-draft");
});

test("SP4 New space: a template to pick, what it pre-picks, a name, and Create asks for the space and starts its cards; nothing is installed by it", async ({ page }, info) => {
  await signedIn(page);
  const writes: Writes = [];
  await serve(page, { hide: [], title: null }, writes);
  const started: unknown[] = [];
  await page.route(/\/api\/v1\/plugins\/install$/, (route) => {
    started.push(route.request().postDataJSON());
    return route.fulfill({ json: { job: "j1" } });
  });
  await page.goto("/app/spaces");
  await page.getByRole("region", { name: "Templates" }).getByRole("link", { name: /^Homelab/ }).click();
  await expect(page).toHaveURL(/\/app\/spaces\/new\?t=homelab$/);
  await expect(page.getByRole("heading", { level: 1, name: "New space" })).toBeVisible();
  await expect(page.getByRole("link", { name: "back to Spaces" })).toBeVisible();

  // Three numbered sections; the template lit is the one the link named, and what it pre-picks says where each comes from.
  const radios = page.getByRole("radiogroup", { name: "Template" }).getByRole("radio");
  await expect(radios).toHaveCount(TEMPLATES.length);
  await expect(radios.first()).toHaveAttribute("aria-checked", "true");
  const picks = page.getByRole("region", { name: "2 · What Homelab pre-picks" });
  await expect(picks.getByRole("listitem")).toHaveCount(2);
  await expect(picks).toContainText("Agent Plugin");
  await expect(picks.getByText("Install card next")).toHaveCount(1);          // Grafana is on the checked list and not installed; Proxmox is not on it
  await expect(page.getByRole("textbox", { name: "Name" })).toHaveValue("Homelab");
  await expectTouchable(page, "Create space", page.getByRole("button", { name: "Create space" }));
  await expectTouchable(page, "a template", radios);
  await page.getByRole("button", { name: "Create space" }).scrollIntoViewIfNeeded();
  await expectOnScreen(page, page.getByRole("button", { name: "Create space" }), "Create space");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `5-new-space-${theme}`);
  }

  await page.getByRole("textbox", { name: "Name" }).fill("Rack");
  await page.getByRole("button", { name: "Create space" }).click();
  await expect(page).toHaveURL(/\/app\/plugins\/install\/j1\?space&with=/);   // the card of a space: drawn in Spaces, with the cards that came beside it named
  expect(writes).toEqual([{ post: "/spaces", body: { template: "homelab", title: "Rack" } }]);
  expect(started).toEqual([{ source: "checked:rack" }, { source: "checked:grafana" }]);
});

test("SP5 the Chats, Sources and Memory tabs say what their routes say, and none draws a switch that changes nothing", async ({ page }, info) => {
  await signedIn(page);
  await serve(page);
  await page.goto("/app/spaces/homelab");
  const tabs = page.getByRole("navigation", { name: "this space" });
  await expect(page.getByRole("region", { name: "Hosts", exact: true })).toBeVisible();

  // Chats: the chats filed under the space, each a way into it, and a New chat in the space.
  await tabs.getByRole("link", { name: /^Chats/ }).click();
  await expect(page).toHaveURL(/\/app\/spaces\/homelab\/chats$/);
  const chats = page.getByRole("list", { name: "chats" });
  await expect(chats.getByRole("link", { name: "Did the backups finish" })).toHaveAttribute("href", "/app/chat/c1");
  await expect(chats.getByRole("button", { name: "New chat in Homelab" })).toBeVisible();
  await expectTouchable(page, "a chat row, which its link covers", chats.getByRole("listitem"));
  await expectTouchable(page, "New chat in the space", chats.getByRole("button"));
  await expectOnScreen(page, chats.getByRole("button", { name: "New chat in Homelab" }), "New chat in Homelab");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `6-chats-${theme}`);
  }

  // Sources: read from the plugin that declares each, with what waits on the owner in amber.
  await tabs.getByRole("link", { name: /^Sources/ }).click();
  const sources = page.getByRole("list", { name: "sources" });
  await expect(sources.getByRole("listitem")).toHaveCount(3);
  await expect(sources).toContainText("/Users/me/Documents");
  await expect(sources.getByText("Needs token")).toHaveClass(/text-signal/);
  await expect(sources.getByRole("link", { name: "PVE_TOKEN" })).toHaveAttribute("href", "/app/plugins/proxmox");
  await expectTouchable(page, "a source row, which its link covers", sources.getByRole("listitem"));
  // Add a source names another plugin in this space (a source is what a plugin reads): it opens the "Add a plugin" sheet here, and Escape puts focus back on it.
  const addSource = page.getByRole("button", { name: "Add a source" });
  await expectTouchable(page, "Add a source", addSource);
  await addSource.click();
  await expect(page.getByRole("dialog", { name: "Add a connector" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Add a connector" })).toHaveCount(0);
  await expect(addSource).toBeFocused();
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `7-sources-${theme}`);
  }

  // Memory: the area and its claims; the Open / Sealed switch is the owner's seal on the area, open by default.
  await tabs.getByRole("link", { name: /^Memory/ }).click();
  await expect(page.getByRole("region", { name: "Memory scope" })).toContainText("homelab area · chats here look in this area first");
  await expect(page.getByRole("list", { name: "facts in this area" }).getByRole("listitem")).toHaveCount(2);
  await expect(page.getByRole("group", { name: "Who reads this area" })).toBeVisible();
  await expect(page.getByRole("link", { name: "All of memory" })).toHaveAttribute("href", "/app/memory");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `8-memory-${theme}`);
  }
});
