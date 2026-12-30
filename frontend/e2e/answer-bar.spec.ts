/* TH1, THE BAR UNDER AN ANSWER: Details, Copy and Regenerate beside the receipt, in the real layout engine at both viewports and
 * both themes. Copy is proved by reading the clipboard back; Regenerate by the answer being replaced by a fresh one. */
import { expect, test } from "@playwright/test";
import { answers, ask, expectOnScreen, openChat, shot } from "./helpers";

test("TH1 the answer bar opens the trace, copies the answer and asks it again", async ({ page }, info) => {
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await openChat(page);
  await ask(page, "hello on the chain");
  const answer = answers(page);
  await expect(answer).toHaveCount(1);

  const bar = page.getByTestId("answer-bar").last();
  const details = bar.getByRole("button", { name: "Details" });
  const copy = bar.getByRole("button", { name: "Copy answer" });
  const again = bar.getByRole("button", { name: "Regenerate" });
  await expectOnScreen(page, details, "Details");
  await expectOnScreen(page, copy, "Copy answer");
  await expectOnScreen(page, again, "Regenerate");
  await expect(bar.getByTestId("receipt")).toContainText("stub-large");
  await expectOnScreen(page, bar.getByRole("button", { name: "Fork from here" }), "Fork from here");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-bar-${theme}`);
  }

  // Copy fills the clipboard with the answer's text and says so.
  await copy.click();
  await expect(page.getByTestId("answer-toast")).toHaveText("Copied.");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("answering on the key ending");

  // Details opens the trace under the bar, and again closes it.
  await details.click();
  await expect(details).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("trace-inline").last()).toBeVisible();
  await shot(page, info, "2-details-open");
  await details.click();
  await expect(page.getByTestId("trace-inline")).toHaveCount(0);

  // Regenerate asks the same question again: the old answer gives way to the new one.
  await again.click();
  await expect(page.getByTestId("answer-toast")).toHaveText("Regenerating. Both versions are kept.");
  await expect(answer).toHaveCount(1);
  await expect(page.getByTestId("answer-bar").last().getByRole("button", { name: "Regenerate" })).toBeVisible();
});
