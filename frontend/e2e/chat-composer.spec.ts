/* the composer's Manual, Accept edits, Plan and Auto, in the real layout engine at both viewports: a desk's segments under the text, a phone's one button
 * that names the mode and opens the four in a sheet (`ModeSeg`). A spec of its own, so the chat journeys (`journeys.spec.ts`) are not edited again for
 * every composer row. */
import { expect, test, type Page } from "@playwright/test";
import { answers, MODES, ask, chooseMode, expectClear, expectOnScreen, isPhone, listIsThePage, openChat, shot, signedIn } from "./helpers";

const SEND = (page: Page) => page.getByRole("button", { name: "send" });
const ANSWERS = answers;
/** What each mode asks for, the composer foot's line and the sheet's (`MODE_SCOPE`). */
const PLAN_SCOPE = "Proposes a plan card first. Nothing runs until you accept.";
const ACCEPT_EDITS_SCOPE = "Edits and builds in its sandbox run without asking. Asks before deletes, downloaded scripts and anything that leaves.";

test("the mode sits under the text beside the model pick and Send (on a phone one button that opens the four modes), and the head carries no mode", async ({ page }, info) => {
  await openChat(page);
  const pick = page.getByRole("combobox", { name: "model" });
  await expect(page.locator("section[aria-label='conversation'] > header").getByRole("combobox")).toHaveCount(0);
  if (isPhone(page)) {
    // One button that names the mode, on the row with the model pick and Send: four segments beside those do not fit a phone's row.
    const mode = page.getByRole("button", { name: "Mode: Accept edits" });
    await expectOnScreen(page, mode, "the mode button");
    await expectClear(page, mode, pick, "the mode button and the model pick");
    await expectClear(page, mode, SEND(page), "the mode button and Send");
    await expectClear(page, pick.locator("svg").last(), SEND(page), "the model pick's arrow and Send");
    await shot(page, info, "1-modes");
    // Its sheet holds the four, each with what it asks for (a desk's foot line), the chosen one pressed; a choice closes it and the button names it.
    await mode.click();
    const sheet = page.getByRole("dialog", { name: "Mode" });
    const choices = sheet.getByRole("group", { name: "Mode" });
    for (const name of MODES) await expectOnScreen(page, choices.getByRole("button", { name: new RegExp(`^${name}`) }), `${name} in the sheet`);
    await expect(choices.getByRole("button", { name: /^Accept edits/ })).toHaveAttribute("aria-pressed", "true");
    await expect(choices.getByText(PLAN_SCOPE)).toBeVisible();
    await shot(page, info, "1-sheet");
    await choices.getByRole("button", { name: /^Plan/ }).click();
    await expect(sheet).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Mode: Plan" })).toBeVisible();
    await expect(page.getByTestId("mode-toast")).toContainText("Plan");
    // The toast stands above the box (`--toast-floor`), never on its row: a tap on Send right after choosing reaches Send.
    await expectClear(page, page.getByTestId("mode-toast"), page.getByRole("textbox", { name: "message" }).locator("xpath=ancestor::form"), "the mode toast and the box");
    await chooseMode(page, "Accept edits");
    return;
  }
  const modes = page.getByRole("group", { name: "Mode" });
  await expectOnScreen(page, modes, "the four modes");
  await expectClear(page, modes, pick, "the mode control and the model pick");
  await expectClear(page, modes, SEND(page), "the mode control and Send");
  for (const name of MODES) await expect(modes.getByRole("button", { name, exact: true })).toBeVisible();
  await expect(modes.getByRole("button", { name: "Accept edits", exact: true })).toHaveAttribute("aria-pressed", "true");
  await shot(page, info, "1-modes");

  // Pressing a mode raises it and says what it means; the line under the box names what it asks for.
  await modes.getByRole("button", { name: "Plan", exact: true }).click();
  await expect(modes.getByRole("button", { name: "Plan", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(modes.getByRole("button", { name: "Accept edits", exact: true })).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("mode-toast")).toContainText("Plan");
  await expect(page.getByText(PLAN_SCOPE)).toBeVisible();
  await modes.getByRole("button", { name: "Accept edits", exact: true }).click();
  await expect(modes.getByRole("button", { name: "Accept edits", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(ACCEPT_EDITS_SCOPE)).toBeVisible();
});

test("a desk window whose panes leave the message box narrow keeps the model pick clear of Send", async ({ page }, info) => {
  test.skip(isPhone(page), "a desk's layout");
  await page.setViewportSize({ width: 1024, height: 768 });
  await openChat(page);
  const pick = page.getByRole("combobox", { name: "model" });
  await expectOnScreen(page, pick, "the model pick");
  await expectClear(page, pick, SEND(page), "the model pick and Send");
  await expectClear(page, page.getByRole("button", { name: "Mode: Accept edits" }), pick, "the mode button and the model pick");
  await shot(page, info, "1-narrow-desk");
});

test("the model pick sits beside Send at every width; on a phone it shares one row with the mode and Send, and the mode is a thumb's target", async ({ page }, info) => {
  await openChat(page);
  const form = page.getByRole("textbox", { name: "message" }).locator("xpath=ancestor::form");
  const pick = page.getByRole("combobox", { name: "model" });
  const mode = isPhone(page) ? page.getByRole("button", { name: /^Mode: / }) : page.getByRole("group", { name: "Mode" });
  // The owner picks the model at every width (invariant 6): a phone draws the pill too, a short name that opens the menu as a sheet.
  await expectOnScreen(page, pick, "the model pick");
  await expect(form.getByRole("combobox", { name: "model" })).toHaveCount(1);
  await expectClear(page, mode, pick, "the mode control and the model pick");
  if (isPhone(page)) {
    // One row: the pill gives way (it truncates) rather than wrapping onto a line of its own.
    const m = (await mode.boundingBox())!;
    for (const [what, control] of [["the model pick", pick], ["Send", SEND(page)]] as const) {
      const b = (await control.boundingBox())!;
      expect(Math.abs((b.y + b.height / 2) - (m.y + m.height / 2)), `${what} is on the mode's row`).toBeLessThan(m.height / 2);
    }
  }
  // A touch screen's mode control is as tall as Send.
  if (await page.evaluate(() => matchMedia("(pointer: coarse)").matches)) {
    const targets = isPhone(page) ? [mode] : MODES.map((name) => mode.getByRole("button", { name, exact: true }));
    for (const target of targets) expect((await target.boundingBox())!.height, "a 44px target").toBeGreaterThanOrEqual(43);
  }
  await shot(page, info, "3-pick");
});

test("the row under the text holds Stop beside the mode while a turn waits (on a phone beside the pick, in the mode's place), and the box does not jump", async ({ page }, info) => {
  await openChat(page);
  const form = page.getByRole("textbox", { name: "message" }).locator("xpath=ancestor::form");
  const phone = isPhone(page);
  const mode = phone ? page.getByRole("button", { name: /^Mode: / }) : page.getByRole("group", { name: "Mode" });
  const idle = (await form.boundingBox())!;
  await ask(page, "head-edit: the bike");
  await expect(page.getByTestId("approval-action").first()).toBeVisible();
  const stop = page.getByRole("button", { name: "stop this run" });
  await expectOnScreen(page, stop, "Stop, while the turn waits on its card");
  // A phone's row gives the mode's place to Stop while a turn goes (the next message's mode waits for the answer); a desk's holds both.
  if (phone) await expect(mode).toBeHidden();
  const beside = phone ? page.getByRole("combobox", { name: "model" }) : mode;
  await expectClear(page, beside, stop, phone ? "the model pick and Stop" : "the mode control and Stop");
  const m = (await beside.boundingBox())!;
  const s = (await stop.boundingBox())!;
  expect(Math.abs((m.y + m.height / 2) - (s.y + s.height / 2)), "Stop is on the row, not wrapped under it").toBeLessThan(Math.max(m.height, s.height) / 2);
  expect(Math.abs((await form.boundingBox())!.height - idle.height), "the box keeps its height while a turn runs").toBeLessThan(3);
  await shot(page, info, "4-running");
  await stop.click();
  await expect(stop).toHaveCount(0);
});

test("once something has been said the box is a reply", async ({ page }, info) => {
  await openChat(page);
  await ask(page, "hello on the chain");
  await expect(ANSWERS(page)).toHaveCount(1);
  await expect(page.getByRole("textbox", { name: "message" })).toHaveAttribute("placeholder", "Reply, or ask a follow-up");
  await shot(page, info, "2-reply");
});

test("the box is as tall while the chain is still being read as after, and the pick says nothing it does not know yet", { tag: "@desktop" }, async ({ page }) => {
  expect(listIsThePage(page), "under the Chats pane's line a cold /app/chat is the list, with no box to measure").toBe(false);
  // The catalog arrives and the chain does not, held by the spec: the moment a cold page was measured at, when the pick drew "nobody answers
  // now" and the way to Models, which took a row of the box (36px) until the chain came.
  let open!: () => void;
  const held = new Promise<void>((resolve) => { open = resolve; });
  await page.route(/\/api\/v1\/models\/chain/, async (route) => { await held; await route.continue(); });
  await signedIn(page);
  const catalog = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/models" && r.ok());
  await page.goto("/app/chat");
  const form = page.getByRole("textbox", { name: "message" }).locator("xpath=ancestor::form");
  // The pill that opens the model menu (`ModelMenu`), which names the model it would send to.
  const pick = page.getByRole("combobox", { name: "model" });
  await expect(form).toBeVisible();
  await catalog;
  await expect(page.getByText("another model?"), "no way to Models is drawn before the chain says nobody answers").toHaveCount(0);
  await expect(pick).toHaveText("Auto");
  const reading = (await form.boundingBox())!;
  open();
  await expect(pick).toHaveText(/^Auto · \S+/);
  const read = (await form.boundingBox())!;
  expect(Math.abs(read.height - reading.height), "the box keeps its height when the chain arrives").toBeLessThan(2);
});
