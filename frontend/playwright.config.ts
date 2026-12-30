/* The browser loop: the BUILT bundle, a real layout engine, two real viewports.
 *
 * `npm test` (vitest + jsdom) cannot see layout, scroll or clipping: the approval sheet hid its own
 * buttons in a 1365 px window and every one of those tests passed. These journeys run against a
 * live stack that serves the built bundle, and each asserts the control it needs is on screen.
 *
 * Not run by `npm test` or `make check`. `make ui-journeys` (deploy/ui_journeys.py) brings the stack
 * up, signs an account in, hands this file the console and the cookie below, and tears the stack down.
 * Run bare, it refuses rather than guess a stack.
 *
 * THE BROWSER LIVES IN THE CHECKOUT: PLAYWRIGHT_BROWSERS_PATH=0 puts it under
 * node_modules/playwright-core/.local-browsers, never the home directory (the Makefile sets it for
 * the install and the run; CONTRIBUTING.md says why).
 */
import { defineConfig } from "@playwright/test";

const door = process.env.UI_JOURNEYS_URL;
if (!door || !process.env.UI_JOURNEYS_COOKIE) {
  throw new Error("UI_JOURNEYS_URL and UI_JOURNEYS_COOKIE name the stack and its signed-in cookie; run `make ui-journeys`, which sets them.");
}
const out = process.env.UI_JOURNEYS_OUT || "../ui-journeys";

export default defineConfig({
  testDir: "./e2e",
  testMatch: "*.spec.ts",
  // `UI_JOURNEYS_GREP=J1 make ui-journeys` runs the journeys whose title matches, a regular expression; unset, all of them.
  grep: process.env.UI_JOURNEYS_GREP ? new RegExp(process.env.UI_JOURNEYS_GREP) : undefined,
  // One stack, one account, one conversation at a time: the journeys share the stub's state.
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: Number(process.env.UI_JOURNEYS_TEST_TIMEOUT_MS || 120_000),
  expect: { timeout: Number(process.env.UI_JOURNEYS_EXPECT_TIMEOUT_MS || 45_000) },
  outputDir: `${out}/results`,
  reporter: [["list"], ["json", { outputFile: `${out}/report.json` }]],
  use: { baseURL: door, trace: "off", screenshot: "only-on-failure" },
  // A journey bound to one viewport is tagged with its project (`@desktop`, `@phone`) and is not in the other one's list: a skip is a red line in
  // `deploy/ui_journeys.py`'s count, so a journey never skips itself.
  projects: [
    { name: "desktop", grepInvert: /@phone\b/, use: { viewport: { width: 1366, height: 768 } } },
    { name: "phone", grepInvert: /@desktop\b/, use: { viewport: { width: 390, height: 844 }, hasTouch: true } },
  ],
});
