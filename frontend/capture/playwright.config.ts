/* The pictures of every console screen and the demo recording (`make screens`, `deploy/capture_screens.py`): the BUILT bundle on a stack of its own,
 * a real layout engine, light theme, UTC. `deploy/capture_screens.py` brings the stack up, signs the owner in, hands this file the console and the cookie
 * below, and publishes what lands in `SCREENS_OUT`. Run bare, it refuses rather than guess a stack. */
import { defineConfig } from "@playwright/test";

const door = process.env.UI_JOURNEYS_URL;
if (!door || !process.env.UI_JOURNEYS_COOKIE || !process.env.SCREENS_OUT) {
  throw new Error("UI_JOURNEYS_URL, UI_JOURNEYS_COOKIE and SCREENS_OUT name the stack, its signed-in cookie and where the pictures go; run `make screens`, which sets them.");
}

export default defineConfig({
  testDir: ".",
  testMatch: "*.spec.ts",
  // One stack, one account, one conversation at a time: the specs share the stub's state, and the pictures are of one owner's day.
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 300_000,
  expect: { timeout: 30_000 },
  outputDir: `${process.env.SCREENS_OUT}/results`,
  reporter: [["list"]],
  use: { baseURL: door, actionTimeout: 30_000, navigationTimeout: 60_000, trace: "off", screenshot: "off", locale: "en-US", timezoneId: "UTC", colorScheme: "light", deviceScaleFactor: 1 },
});
