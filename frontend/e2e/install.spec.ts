/* The install, against the stack as it is: no route is stubbed. `checked:filesystem` is added from the checked list, the console pulls its image,
 * the rooms broker starts its install room through hostd's vault, the server's tools are listed, the card is filed, and a tap installs. A
 * `page.route` here would hide a failure: the install room's start would never be made against the vault.
 *
 * Its own file, so a journey that changes the install is never a conflict in `journeys.spec.ts`. The image pull is the slow step on a cold machine,
 * hence the longer waits. The plugin is removed before (the stack seeds it for `watch.spec.ts`), installed with the guest's folder as the seed has it, and
 * left installed, so the second viewport starts as the first and the spec that reads it afterwards finds it as the stack made it. */
import { expect, test, type Page } from "@playwright/test";

import { expectOnScreen, pickTheFirstFolder, shot, signedIn, toMarketplace } from "./helpers";

const NAME = "filesystem";
const FOLDER = process.env.UI_JOURNEYS_WATCH_DIR ?? "/home/uijourneys/notes";

/** The plugin is gone from the stack: its removal is idempotent here, a plugin that is not installed is a 404 and nothing to remove. */
async function removed(page: Page): Promise<void> {
  /* The door refuses a cookie-proved write that does not prove its origin, as it does a browser's cross-site one. */
  const gone = await page.request.delete(`/api/v1/plugins/${NAME}`, { headers: { Origin: new URL(process.env.UI_JOURNEYS_URL!).origin }, timeout: 60_000 });
  expect([200, 404], `removing ${NAME} answered HTTP ${gone.status()}`).toContain(gone.status());
}

test("I1 the filesystem connector installs from the checked list on the real stack: its tools are listed by the install room, the card asks, and the Connectors page lists it", async ({ page }, info) => {
  test.setTimeout(600_000);
  await signedIn(page);
  await removed(page);
  await page.goto("/app/plugins");
  await expect(page.getByRole("heading", { level: 1, name: "Connectors" })).toBeVisible();
  await toMarketplace(page);
  await page.getByRole("button", { name: `Add ${NAME}` }).click();

  // The steps run to the card, or stop with the console's sentence, which is this journey's failure message.
  const card = page.getByRole("heading", { level: 2, name: "Filesystem" });
  const stopped = page.getByRole("alert");
  await expect(card.or(stopped)).toBeVisible({ timeout: 480_000 });
  const why = (await stopped.count()) ? await stopped.first().innerText() : "";
  expect(why, "the install reached its card").toBe("");
  await expect(page.getByText("Install · waiting for you")).toBeVisible();
  await shot(page, info, "1-card");

  // The tools are the real server's: the card counts what the install room listed, which only a room that started can.
  await expect(page.getByRole("button", { name: /^Tools [1-9]\d* · \d+ ask first$/ })).toBeVisible();

  // Its `/mnt` is a slot that takes folders one by one, so the card asks for none: Install is live, and the one step after it is the first folder.
  const install = page.getByRole("button", { name: /^Install/ });
  await install.scrollIntoViewIfNeeded();
  await expectOnScreen(page, install, "Install");
  await expect(page.getByRole("textbox", { name: "Folder for /mnt" })).toHaveCount(0);
  await expect(install).toBeEnabled();
  await install.click();
  await shot(page, info, "2-installed");
  await pickTheFirstFolder(page, "Filesystem", "/mnt", FOLDER, "read-only");
  await shot(page, info, "2b-folder");

  // The Plugins page lists it, as the stack reads it.
  await page.goto("/app/plugins");
  const row = page.getByRole("list", { name: "connectors" }).getByRole("listitem").filter({ hasText: "Filesystem" });
  await expect(row).toHaveCount(1);
  await expectOnScreen(page, row.getByRole("link", { name: "Filesystem" }), "the Filesystem row");
  await shot(page, info, "3-listed");
});
