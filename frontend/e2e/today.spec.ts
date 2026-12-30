/* TODAY, in a real browser at both viewports. T1 is the quiet line: its figures come from the reads Activity and the Models cap
 * use, drawn on one row that wraps on a phone and keeps both links on screen. The reads are fed through their routes so the figures
 * are known; what is asserted is what the owner reads and can reach. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

test("T1 the quiet line says the calls, what left the network, the spend against the cap and the memory changes, and both links are reachable", async ({ page }, info) => {
  await signedIn(page);
  const lines = [{ host: "api.github.com" }, { host: "www.googleapis.com" }, { host: "ha.home.arpa" }, {}];
  const asked: string[] = [];
  await page.route(/\/api\/v1\/audit\?/, (route) => {
    asked.push(route.request().url());
    return route.fulfill({ json: { lines, files: ["gateway.jsonl"], total: 58, limit: 1000, truncated: false } });
  });
  await page.route(/\/api\/v1\/ledger\?/, (route) => route.fulfill({ json: { cost: 0.0213, runs: 3 } }));
  await page.route(/\/api\/v1\/settings$/, (route) => route.request().method() !== "GET" ? route.continue()
    : route.fulfill({ json: { settings: [{ key: "caps.metered_budget_usd_per_day", value: 5 }] } }));
  await page.route(/\/api\/v1\/memory\/changes\/summary\?/, (route) => route.fulfill({ json: { since: 0, changes: 4 } }));
  // Something is connected, or the prototype draws no quiet line.
  await page.route(/\/api\/v1\/plugins$/, (route) => route.request().method() !== "GET" ? route.continue()
    : route.fulfill({ json: [{ name: "filesystem", title: "Filesystem", state: "installed", tier: "low" }] }));
  await page.goto("/app/today");
  const line = page.locator("p", { has: page.getByRole("link", { name: "4 memory changes" }) });
  await expect(line).toContainText("2 calls went out today (2 sites) · $0.02 spent");
  await expect(line).not.toContainText("tool calls");
  // The line is the page's foot, under the cards that need you: on a phone with cards waiting, the owner scrolls it up past the tab bar, again if a
  // section above it (the spaces, the cards) lands after the first scroll and pushes it and its links back down.
  await expect(async () => {
    await line.evaluate((el) => el.scrollIntoView({ block: "center" }));
    await expectOnScreen(page, line, "the quiet line");
    await expectOnScreen(page, line.getByRole("link", { name: "Activity" }), "the Activity link");
    await expectOnScreen(page, line.getByRole("link", { name: "4 memory changes" }), "the memory changes link");
  }).toPass({ timeout: 30_000 });
  expect(asked.length, "the audit is asked for the day's allowed calls").toBeGreaterThan(0);
  expect(asked[0]).toMatch(/since=\d+&decision=allow&limit=1000/);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await line.scrollIntoViewIfNeeded();
    await shot(page, info, `1-quiet-${theme}`);
  }
  await line.getByRole("link", { name: "4 memory changes" }).click();
  await expect(page).toHaveURL(/\/app\/memory\/changes$/);
});
