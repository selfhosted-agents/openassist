/* THE MARKETPLACE'S GITHUB FILTER, in a real browser at both viewports: a repository, a tag and the SHA-256 of the tag's archive reach `POST /plugins/install` as the Package route's source, with the address GitHub
 * serves the archive at (`codeload.github.com`). The install route is answered here; what is asserted is what is on screen, what is sent, and that the form does not run sideways. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const SHA = "4a0b7e1d".repeat(8);

test("PG1 the Marketplace's GitHub filter says unchecked code installs at the high tier, and sends the tag's archive at codeload.github.com with the pin", async ({ page }, info) => {
  await signedIn(page);
  const sent: unknown[] = [];
  await page.route(/\/api\/v1\/plugins\/install(\/[^/]+)?$/, (route) => {
    if (route.request().method() === "POST") { sent.push(route.request().postDataJSON()); return route.fulfill({ json: { job: "pg1" } }); }
    return route.fulfill({ json: { state: "installing", step: "resolving" } });
  });
  await page.goto("/app/plugins/marketplace");
  const source = page.getByRole("group", { name: "Where connectors come from" });
  await expectOnScreen(page, source.getByRole("button", { name: "GitHub" }), "the GitHub source");
  await source.getByRole("button", { name: "GitHub" }).click();
  await expect(page).toHaveURL(/\/app\/plugins\/marketplace\?source=github$/);
  await expect(page.getByRole("note")).toContainText("Unchecked code installs at the high tier: every tool starts at Ask and folders are read-only.");
  const check = page.getByRole("button", { name: "Check repository" });
  await expect(check).toBeDisabled();
  await page.getByRole("textbox", { name: "GitHub repository" }).fill("https://github.com/owner/name");
  await page.getByRole("textbox", { name: "Release tag" }).fill("v1.0.2");
  await page.getByRole("textbox", { name: "SHA-256" }).fill("4a0b");
  await expect(page.getByText("A SHA-256 is 64 hex digits.")).toBeVisible();
  await page.getByRole("textbox", { name: "SHA-256" }).fill(SHA.toUpperCase());
  // On a phone the form runs past the screen, so the owner scrolls to it; once there it is clear of the tab bar.
  await check.scrollIntoViewIfNeeded();
  await expectOnScreen(page, check, "Check repository");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-github-${theme}`);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth), "the form scrolls sideways").toBe(false);
  await check.click();
  await expect(page).toHaveURL(/\/app\/plugins\/install\/pg1$/);
  expect(sent).toEqual([{ source: `package:https://codeload.github.com/owner/name/tar.gz/refs/tags/v1.0.2#sha256=${SHA}` }]);
});
