/* TH5, THE PLAN CARD as the prototype draws it: a titled article waiting for you, numbered steps, Accept plan, Edit, Reject and the
 * hint, in the real layout engine at both viewports and both themes. The stub model writes no numbered list, so the card is the
 * goal-only one and says so; the tools a step names are proved in unit tests, where the plan's text is the test's. */
import { expect, test } from "@playwright/test";
import { answers, chooseMode, expectOnScreen, openChat, shot } from "./helpers";

test("TH5 Plan mode holds the turn on the prototype's plan card, and Accept plan lets it run", async ({ page }, info) => {
  await openChat(page);
  await chooseMode(page, "Plan");
  await page.getByRole("textbox", { name: "message" }).fill("tidy my notes");
  await page.getByRole("button", { name: "send" }).click();

  const card = page.getByRole("article", { name: "Plan" });
  await expectOnScreen(page, card, "the plan card");
  await expect(card).toContainText("Plan: tidy my notes");
  await expect(card.getByText("Waiting for you")).toBeVisible();
  const accept = card.getByRole("button", { name: "Accept plan" });
  await expectOnScreen(page, accept, "Accept plan");
  await expectOnScreen(page, card.getByRole("button", { name: "Edit" }), "Edit");
  await expectOnScreen(page, card.getByRole("button", { name: "Reject" }), "Reject");
  await expect(card.getByText("Writes still ask, one by one.")).toBeVisible();
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-${theme}`);
  }

  await accept.click();
  await expect(answers(page)).toBeVisible();
  await expect(page.getByRole("article", { name: "Plan" })).toHaveCount(0);
});
