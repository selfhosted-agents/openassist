/* THE RAIL AND THE PHONE'S TABS, as `RAIL_SECTIONS`, `TAB_SLOTS` and `MORE_SLOTS` draw them (docs/specs/6-interface.md, "The rail"), in a real browser at both
 * viewports. Approvals is no door: Today wears the count, Today's Needs you opens the card, and `/approvals` lights Today and says "Today" as its way back.
 * Memory is a door after Chat; Models and the Vault are pages of Settings, and Activity (every log), the Map and Trace are pages of Advanced, which the rail
 * pins at its foot. The cards, the plugin list and the spaces are answered here, and the stream's count frame is rewritten to say a card waits (what is under
 * test is what the owner sees, and the count a real stack sends is the approvals store's); everything else is the stack's own.
 *
 * Asserted: a new owner's five doors in order, Advanced at its foot and no Approvals, History, Models or Vault door (desktop); the tabs Today, Chat, Activity and Memory,
 * with Tasks, Spaces, Plugins, Settings and Advanced in More (phone); a waiting card is reached from Today in one tap; the pages inside a door light that door.
 * Screenshots in both themes. */
import { expect, test, type Page } from "@playwright/test";
import { expectLit, expectOnScreen, isPhone, shot, signedIn } from "./helpers";

const WAITING = 2;
const card = (id: number, plugin: string, tool: string, sentence: string) => ({
  id, trace_id: `t-${id}`, span_id: `call-${id}`, ns: "work", tool, rule: "plugin-ask", reason: "an Ask tool holds for you", requested_at: Date.now() - id * 180_000,
  input_digest: `call ${tool}`, preview: { kind: "tool_call", tool, action: `${tool}()` }, risk: "contained", actionable: true, decided_at: null, decision: null,
  content_sha256: String(id).padStart(64, "0"), preview_verified: true, kind: "plugin_tool", plugin, session_id: "s-1", scopes: ["once", "run", "always"],
  run_title: null, parent_trace_id: null, sentence, sentence_source: "server",
});
const CARDS = [
  card(41, "google-workspace", "mcp__google-workspace__draft_gmail_message", "Save a draft in Gmail to Marco Diaz"),
  card(42, "github", "mcp__github__create_issue", "Open an issue in example/homelab"),
];

async function serve(page: Page): Promise<void> {
  // The count frame says WAITING cards wait; every other frame is the stack's own.
  await page.addInitScript((n: number) => {
    const real = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const res = await real(input, init);
      const url = typeof input === "string" ? input : input instanceof Request ? input.url : String(input);
      if (!url.includes("/events/stream") || !res.body) return res;
      const dec = new TextDecoder(), enc = new TextEncoder();
      let buf = "";
      const rewrite = new TransformStream<Uint8Array, Uint8Array>({
        transform(chunk, ctl) {
          buf += dec.decode(chunk, { stream: true });
          for (let i = buf.indexOf("\n\n"); i >= 0; i = buf.indexOf("\n\n")) {
            let frame = buf.slice(0, i + 2);
            buf = buf.slice(i + 2);
            if (frame.startsWith("event: counts")) {
              frame = frame.replace(/data: (.*)/, (_m, json: string) => "data: " + JSON.stringify({ ...JSON.parse(json), approvals: n, needs_you: n, tasks: 0 }));
            }
            ctl.enqueue(enc.encode(frame));
          }
        },
      });
      return new Response(res.body.pipeThrough(rewrite), { status: res.status, headers: res.headers });
    };
  }, WAITING);
  await page.route(/\/api\/v1\/approvals(\?.*)?$/, (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const state = new URL(route.request().url()).searchParams.get("state");
    if (state === "history") return route.fulfill({ json: { items: [], total: 0, limit: 25, cursor: null } });
    // No run waits paused on a denied card, and no plan is held: the count is the cards (`lib/needsyou`).
    if (state === "paused") return route.fulfill({ json: [] });
    return route.fulfill({ json: CARDS });
  });
  await page.route(/\/api\/v1\/waiting\/plans$/, (route) => route.fulfill({ json: [] }));
  // A new owner: no task (the count above) and no space.
  await page.route(/\/api\/v1\/spaces$/, (route) => route.fulfill({ json: [] }));
}

test("RL1 the rail is the prototype's with no Approvals door, and a waiting card is reached from Today", async ({ page }, info) => {
  await signedIn(page);
  await serve(page);
  await page.goto("/app/today");
  const phone = info.project.name === "phone";
  await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)(, .+)?\.$/ })).toBeVisible();
  const nav = page.getByRole("navigation", { name: phone ? "tabs" : "mission control views" });

  if (phone) {
    await expect(nav.getByRole("link")).toHaveText([/^Today/, "Chat", "Activity", "Memory"]);
    await expect(nav.getByRole("button", { name: "More" })).toBeVisible();
  } else {
    const doors = ["Today", "Chat", "Memory", "Connectors", "Settings", "Advanced"];
    for (const name of doors) await expect(nav.getByRole("link", { name: new RegExp(`^${name}`) })).toBeVisible();
    // Tasks and Spaces wait until the owner has one or opens the page (`LATER_SLOTS`).
    for (const gone of ["Tasks", "Spaces", "Approvals", "Activity", "History", "Models", "Vault", "Agents"]) await expect(nav.getByRole("link", { name: new RegExp(`^${gone}`) })).toHaveCount(0);
    // The order is `RAIL_SECTIONS`' (docs/specs/6-interface.md, "The rail"): Today, Chat, Memory, Plugins, Settings, then Advanced pinned at the foot.
    const at = await nav.getByRole("link").evaluateAll((els) => els.map((el) => el.textContent ?? ""));
    const order = doors.map((name) => at.findIndex((text) => text.startsWith(name)));
    expect(order).toEqual([...order].sort((a, b) => a - b));
    await expect(nav.getByRole("button", { name: "Search pages and commands" })).toBeVisible();
  }

  // The count is on Today, and says how many wait.
  const today = nav.getByRole("link", { name: /^Today/ });
  await expect(today.getByRole("img", { name: `${WAITING} need you` })).toBeVisible();
  await expectLit(page, "Today");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-rail-${theme}`);
  }

  // One tap from Today's Needs you to the card; the page lights Today and says "Today" as the way back.
  const needs = page.getByRole("region", { name: "Needs you" });
  await needs.getByRole("link", { name: /Save a draft in Gmail to Marco Diaz/ }).click();
  await expect(page).toHaveURL(/\/app\/approvals$/);
  await expect(page.getByRole("heading", { level: 1, name: "Approvals" })).toBeVisible();
  await expectLit(page, "Today");
  const back = page.getByRole("link", { name: "back to Today" });
  await expectOnScreen(page, back, "the way back to Today");
  await back.click();
  await expect(page).toHaveURL(/\/app\/today$/);

  // "All approvals" is the same page.
  await needs.getByRole("link", { name: "All approvals" }).click();
  await expect(page).toHaveURL(/\/app\/approvals$/);

  // On a phone More holds Tasks, Spaces, Plugins, Settings and Advanced (`MORE_SLOTS`), and a page inside Settings lights More, not a tab.
  if (phone) {
    await page.goto("/app/today");
    await page.getByRole("button", { name: "More" }).click();
    const sheet = page.getByTestId("sheet");
    for (const name of ["Tasks", "Spaces", "Connectors", "Settings", "Advanced"]) await expect(sheet.getByRole("link", { name })).toBeVisible();
    await expect(sheet.getByRole("link", { name: "Memory" })).toHaveCount(0);
    await expect(sheet.getByRole("link", { name: "Approvals" })).toHaveCount(0);
    await shot(page, info, "2-more");
    await sheet.getByRole("link", { name: "Settings" }).click();
    await expect(page).toHaveURL(/\/app\/settings/);
    await expectLit(page, "Settings");
    await expect(nav.getByRole("button", { name: "More" })).toHaveAttribute("aria-current", "page");
  }
});

test("RL2 Tasks is a door once it is opened, Memory is one always, and the Vault and Models light Settings while Activity (at `/activity`) lights Advanced", async ({ page }, info) => {
  await signedIn(page);
  await serve(page);
  for (const [path, door] of [["/app/tasks", "Tasks"], ["/app/memory", "Memory"], ["/app/models", "Settings"], ["/app/vault", "Settings"], ["/app/activity", "Advanced"]] as const) {
    await page.goto(path);
    await expect(page.getByRole("main")).toBeVisible();
    // A phone has no tab for Tasks, Settings or Advanced: More is the lit one (`expectLit` reads either). Activity is the phone's Activity tab, and the rail's Advanced.
    await expectLit(page, door === "Advanced" && isPhone(page) ? "Activity" : door);
  }
  // Tasks was opened above, so its door stayed; Spaces was not.
  await page.goto("/app/memory");
  if (!isPhone(page)) {
    const nav = page.getByRole("navigation", { name: "mission control views" });
    await expect(nav.getByRole("link", { name: "Tasks", exact: true })).toBeVisible();
    await expect(nav.getByRole("link", { name: "Spaces", exact: true })).toHaveCount(0);
  }
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `3-memory-${theme}`);
  }
});
