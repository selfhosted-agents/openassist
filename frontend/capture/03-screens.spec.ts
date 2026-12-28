/* THE PICTURES (`docs/assets/screens/*.png`): one per console screen, at a desk's 1440x900 and a phone's 390x844, light theme, on the account
 * `deploy/capture/seed.py` filled in. They run in the order of the files: the demo came first (its chat and the History rows it left are on
 * these screens) and the plugin was added (02), and the held card's pictures come last (04), so no card is waiting on the pictures here. */
import { expect, test } from "@playwright/test";

import { DESK, PHONE, open, shot, signedIn } from "./kit";

/** Name, route and what the screen has shown when it is ready; the name is the file's. */
const SCREENS: [string, string, string | RegExp][] = [
  ["today", "/app/today", "Today"],
  ["memory", "/app/memory", "Memory"],
  ["tasks", "/app/tasks", "Tasks"],
  ["spaces", "/app/spaces", "Spaces"],
  ["settings", "/app/settings", "Settings"],
  ["vault", "/app/vault", /vault|keys/i],
  ["security", "/app/security", /security|how it works/i],
  ["limits", "/app/limits", /limits|spend/i],
  ["activity", "/app/activity", /history|activity/i],
  ["advanced", "/app/advanced", "Advanced"],
  ["system-view", "/app/overview", /system/i],
  ["map", "/app/grounds", /map/i],
];

test.describe("desk", () => {
  test.use({ viewport: DESK });

  for (const [name, path, heading] of SCREENS) {
    test(`screen ${name}`, async ({ page }) => {
      await signedIn(page);
      await open(page, path);
      await expect(page.getByText(heading).first()).toBeVisible();
      await shot(page, name);
    });
  }

  test("screen chat", async ({ page }) => {
    await signedIn(page);
    await open(page, "/app/chat");
    await page.getByText("The week ahead", { exact: true }).first().click();
    await expect(page.getByText("Here is the week")).toBeVisible();
    await page.waitForTimeout(900);
    await shot(page, "chat");
  });

  test("screen memory-notes", async ({ page }) => {
    await signedIn(page);
    await open(page, "/app/memory");
    await page.getByText("Notes", { exact: true }).first().click();
    await page.getByText("memory/2026-11-09.md", { exact: true }).click();
    await page.waitForTimeout(1400);
    await shot(page, "memory-notes");
  });

  test("screen task", async ({ page }) => {
    await signedIn(page);
    await open(page, "/app/tasks");
    await page.getByText("Summarise my week", { exact: true }).first().click();
    await page.waitForTimeout(1500);
    await shot(page, "task");
  });

  test("screen settings-safety", async ({ page }) => {
    await signedIn(page);
    await open(page, "/app/settings");
    await page.getByRole("link", { name: "Safety" }).or(page.getByRole("button", { name: "Safety" })).first().click();
    await page.waitForTimeout(1200);
    await shot(page, "settings-safety");
  });

  test("screen models", async ({ page }) => {
    await signedIn(page);
    await open(page, "/app/models");
    await shot(page, "models");
  });

  test("screen chat-citations", async ({ page }) => {
    await signedIn(page);
    await open(page, "/app/chat");
    await page.getByText("Kettle", { exact: true }).first().click();
    await expect(page.getByText("Citric acid is the usual best method")).toBeVisible();
    await page.waitForTimeout(900);
    await shot(page, "chat-sources");
  });
});

test.describe("phone", () => {
  test.use({ viewport: PHONE, hasTouch: true, isMobile: true });

  test("screen chat-phone", async ({ page }) => {
    await signedIn(page);
    await open(page, "/app/chat");
    await page.getByText("The week ahead", { exact: true }).first().click();
    await expect(page.getByText("Here is the week")).toBeVisible();
    await page.waitForTimeout(900);
    await shot(page, "chat-phone");
  });
});
