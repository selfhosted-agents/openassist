/* A PLUGIN'S SOURCE AND USED IN, in a real browser at both viewports: the Source card says where the plugin came from and what it is pinned at, Used in names the spaces
 * that list it and each name is a link to the space's page. The two reads are answered here (a plugin and a space that name each other); what is asserted is what is on
 * screen, reachable, and that the page does not run sideways. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const detail = {
  name: "demo-files", title: "Demo Files", kind: "mcp_server", version: "1.0.2", source: "registry:io.github.owner/demo-files", publisher: "other", checked: false,
  tier: { computed: "medium", override: null, in_force: "medium", reason: "registry · named hosts" }, tier_reason: "registry · named hosts", state: "installed",
  servers: [{ name: "files", hosts: [], tools_total: 1, tools_allow: 1, tools_ask: 0, tools_off: 0, image: { kind: "pypi", ref: "demo-files==1.0.2" } }],
  skills: [], calls_today: 0, last_call_ms: null, waiting: 0, hosts: [], services: [], secrets: [], files: [], changes: [],
  tools: [{ name: "list_things", description: "List things.", direction: "read", annotations: {}, posture: "allow", default_posture: "allow", legs: { private: false, untrusted: false, exfil: false } }],
  card: { can: ["list things"], cant: ["reach any host"], inferred: [] },
};
/* A space lists its plugins by their source, never by the name one is installed under (`UsedIn` in Source.tsx). */
const spaces = [
  { name: "mac", title: "My Mac", icon: "folder", plugins: ["registry:io.github.owner/demo-files"], asks: [], memory: { area: "mac" }, source: "checked", installed_at: 1 },
  { name: "work", title: "Work", icon: "folder", plugins: ["checked:other"], asks: [], memory: { area: "work" }, source: "checked", installed_at: 1 },
];

test("PS1 a connector's page says where it came from and which spaces use it, each a link to the space", async ({ page }, info) => {
  await signedIn(page);
  await page.route(/\/api\/v1\/plugins\/demo-files$/, (route) => route.fulfill({ json: detail }));
  await page.route(/\/api\/v1\/spaces$/, (route) => route.fulfill({ json: spaces }));
  await page.goto("/app/plugins/demo-files");
  await expect(page.getByRole("heading", { level: 1, name: "Demo Files" })).toBeVisible();

  const source = page.getByRole("heading", { name: "Source" }).locator("xpath=ancestor::section[1]");
  await source.scrollIntoViewIfNeeded();
  await expect(source).toContainText("Not checked · from the MCP registry (io.github.owner/demo-files)");
  await expect(source).toContainText("demo-files==1.0.2 · v1.0.2 · pinned by lock");
  const used = page.getByRole("list", { name: "spaces that use it" });
  await expect(used.getByRole("link")).toHaveCount(1);
  // Used in is a side card under Source: on a 768px window it is reached by scrolling the page, as a reader would.
  await used.scrollIntoViewIfNeeded();
  await expectOnScreen(page, used.getByRole("link", { name: "My Mac" }), "the space this connector is used in");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-source-${theme}`);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth), "the page scrolls sideways").toBe(false);

  await used.getByRole("link", { name: "My Mac" }).click();
  await expect(page).toHaveURL(/\/app\/spaces\/mac$/);
});
