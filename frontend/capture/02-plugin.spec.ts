/* THE PLUGIN'S PICTURES: the marketplace, the install card the owner reads, and the plugin once it holds a folder. The
 * plugin is the checked list's Filesystem, added through the product's own pages: its image is pulled the first time (minutes on a cold
 * machine; the install's own steps are the wait). No chat uses it, so no room starts. */
import { expect, test } from "@playwright/test";

import { DESK, open, shot, signedIn, withOwnersPassword } from "./kit";

const FOLDER = process.env.SCREENS_FOLDER ?? "";

test("connectors marketplace, install card, filesystem connector", async ({ page }) => {
  test.setTimeout(1_200_000);
  expect(FOLDER, "capture_screens.py names the folder the connector may read").not.toBe("");
  await page.setViewportSize(DESK);
  await signedIn(page);

  await open(page, "/app/plugins/marketplace");
  await shot(page, "plugins-marketplace");

  await page.getByRole("button", { name: "Add filesystem" }).click();
  const waiting = page.getByText("Install · waiting for you");
  await expect(waiting).toBeVisible({ timeout: 900_000 });
  // The whole card, to its Install button: taller than a desk's window, so this one picture is taller than the rest.
  await page.setViewportSize({ width: 1440, height: 1400 });
  await page.waitForTimeout(1200);
  await shot(page, "plugin-install");
  await page.getByRole("button", { name: "Install", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Filesystem is installed" })).toBeVisible();

  // The folder is granted through the settings route, as the page's own Save sends it. The page's Save would also ask the broker whether the folder
  // can be mounted, and on Docker Desktop that is only a folder inside the home of whoever runs this, which the picture would then draw. The room does
  // not start until a chat needs it, so nothing here asks the broker.
  const saved = await page.request.put("/api/v1/plugins/filesystem/settings", {
    headers: { Origin: process.env.UI_JOURNEYS_URL! },
    data: withOwnersPassword({ files: [{ path: "/mnt/notes", host_dir: FOLDER, mode: "ro" }] }),
  });
  expect(saved.status(), await saved.text()).toBe(200);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await open(page, "/app/plugins");
  await page.getByText("Filesystem", { exact: true }).first().click();
  await expect(page.getByText(FOLDER).first()).toBeVisible();
  await page.waitForTimeout(1200);
  await shot(page, "plugin-filesystem");

  await page.setViewportSize(DESK);
  await open(page, "/app/plugins");
  await shot(page, "plugins");
});
