/* THE CARD THAT HOLDS A COMMAND (`approval.png`, `approvals.png`, `approval-phone.png`): the demo's story again, left waiting. Last, so the held card is on no
 * other picture; the card is refused at the end so the stack is as quiet as it was. */
import { expect, test } from "@playwright/test";

import { DESK, PHONE, open, runTheStory, shot, signedIn } from "./kit";

test("approval card, queue and phone", async ({ browser }) => {
  test.setTimeout(300_000);
  const desk = await browser.newContext({ viewport: DESK, deviceScaleFactor: 1 });
  const page = await desk.newPage();
  await signedIn(page);
  await runTheStory(page);
  const thread = new URL(page.url()).pathname;
  await page.waitForTimeout(1500);
  await shot(page, "approval");

  await open(page, "/app/approvals");
  await expect(page.getByTestId("approval-card").first()).toBeVisible();
  await shot(page, "approvals");

  const phone = await browser.newContext({ viewport: PHONE, hasTouch: true, isMobile: true, deviceScaleFactor: 1 });
  const small = await phone.newPage();
  await signedIn(small);
  await open(small, thread);
  await expect(small.getByTestId("approval-card").first()).toBeVisible();
  await small.waitForTimeout(1200);
  await shot(small, "approval-phone");
  await phone.close();

  await open(page, "/app/approvals");
  await page.getByTestId("approval-card").first().getByRole("button", { name: /Don't allow/ }).click();
  await expect(page.getByTestId("approval-card")).toHaveCount(0, { timeout: 30_000 });
  await desk.close();
});
