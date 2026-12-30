/* the Chats pane against the real stack, in the real layout engine at both viewports. A spec of its own, so
 * the chat journeys (`journeys.spec.ts`) are not edited for every pane row.
 *
 * THESE CONVERSATIONS ARE THE OWNER'S. A driven browser files its own as the machine's (`test_poke`, so `overhead`),
 * which the list leaves out by design (`overhead=false`), so a journey that talks through a driven browser has no
 * conversation of its own to find in the list once it leaves it. This spec presents as an ordinary browser to the one
 * door that reads `navigator.webdriver` (`kernel/lib/attribution.ts`): its conversations are filed as an owner's. */
import { expect, test, type Page } from "@playwright/test";
import { answers, ask, expectClear, expectOnScreen, listIsThePage, newChat, openChat, shot } from "./helpers";

const ANSWERS = answers;
const ROW = (page: Page) => page.getByRole("link", { name: /hello on the chain/ }).first();

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, "webdriver", { get: () => false }));
});

test("a chat is in the Chats once it has been said: beside the thread on a desktop, as the page on a phone", async ({ page }, info) => {
  await openChat(page);
  await ask(page, "hello on the chain");
  await expect(ANSWERS(page)).toHaveCount(1);

  // Beside the thread, named by its words and marked open, with no navigation: the list follows the turn.
  if (!listIsThePage(page)) {
    await expectOnScreen(page, ROW(page), "the conversation in the Chats pane");
    await expect(ROW(page)).toHaveAttribute("aria-current", "page");
    await shot(page, info, "1-beside");
  }

  // And from the list alone, after a reload: the pane on a desktop, the page on a phone.
  await page.goto("/app/chat");
  await expectOnScreen(page, ROW(page), "the conversation in the list");
  await expect(page.getByText("No conversations yet.")).toHaveCount(0);
  await shot(page, info, "2-list");
});

test("a conversation's verbs are its menu in the head, a thumb's target on a phone, and closing it, going back and opening a chat move focus", async ({ page }, info) => {
  await openChat(page);
  await ask(page, "hello on the chain");
  await expect(ANSWERS(page)).toHaveCount(1);

  // The verbs on one conversation (pin, file, rename, delete) are its thread menu's, opened from the head's ⋯ (`ThreadMenu.tsx`); a row carries none.
  await expect(page.getByRole("button", { name: /^actions for hello on the chain/ })).toHaveCount(0);
  const more = page.locator("section[aria-label='conversation'] > header").getByRole("button", { name: "More for this conversation" });
  await expectOnScreen(page, more, "the conversation's menu");
  if (await page.evaluate(() => matchMedia("(pointer: coarse)").matches)) {
    const box = (await more.boundingBox())!;
    expect(Math.min(box.width, box.height), "the menu's target is 44px on a touch screen").toBeGreaterThanOrEqual(43);
    await more.tap();
  } else {
    await more.click();
  }
  const sheet = page.getByRole("dialog");
  await expectOnScreen(page, sheet.getByRole("button", { name: "Rename" }), "Rename in the conversation's menu");
  await shot(page, info, "3-verbs");
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await expect(more, "closing the menu gives focus back to its button").toBeFocused();

  const touch = listIsThePage(page);
  if (touch) {
    // The phone's list is the page: one tap back from the thread, and focus goes to the list's title.
    await page.getByRole("link", { name: "All chats" }).click();
    await expect(page.getByRole("heading", { level: 2, name: "Chats" }), "going back focuses the list's title").toBeFocused();
  } else {
    // The pane keeps its rows beside the thread: a second chat makes the first an other row to open.
    await page.getByRole("button", { name: "New chat" }).click();
    await expect(page).toHaveURL(/\/app\/chat\/new$/);
    await ask(page, "second on the chain");
    await expect(ANSWERS(page)).toHaveCount(1);
    await expect(page.locator("section[aria-label='conversation'] > header h1")).toHaveText(/second on the chain/);
  }
  await expectOnScreen(page, ROW(page), "the conversation in the list");

  // Opening a chat from the list focuses its title.
  await ROW(page).click();
  await expect(page.locator("section[aria-label='conversation'] > header h1"), "opening a chat focuses its title").toBeFocused();
  await expect(page.locator("section[aria-label='conversation'] > header h1")).toHaveText(/hello on the chain/);
});

test("New chat makes nothing until the first message, which goes to the new chat however slow it is to be made", async ({ page }) => {
  await openChat(page);
  await ask(page, "hello on the chain");
  await expect(ANSWERS(page)).toHaveCount(1);

  let made = 0;
  await page.route("**/api/v1/sessions", async (route) => {
    if (route.request().method() === "POST") { made += 1; await new Promise((done) => setTimeout(done, 1500)); }
    await route.continue();
  });
  await newChat(page);
  await expect(page).toHaveURL(/\/app\/chat\/new$/);
  await expect(page.getByText("Nothing said yet.")).toBeVisible();
  expect(made, "a New chat not yet used stores nothing").toBe(0);
  const box = page.getByRole("textbox", { name: "message" });
  await box.click();
  await page.keyboard.type("second on the chain");
  await page.keyboard.press("Enter");
  await expect(page).not.toHaveURL(/\/app\/chat\/new$/);
  await expect(page.getByTestId("asked"), "the new chat holds what was said after New chat, and only that")
    .toHaveText(["second on the chain"]);
  await expect(ANSWERS(page)).toHaveCount(1);
  expect(made).toBe(1);
  await page.unroute("**/api/v1/sessions");

  // And the conversation the owner left still holds only its own words.
  if (listIsThePage(page)) await page.getByRole("link", { name: "All chats" }).click();
  await ROW(page).click();
  await expect(page.locator("section[aria-label='conversation'] > header h1")).toHaveText(/hello on the chain/);
  await expect(page.getByTestId("asked")).toHaveText(["hello on the chain"]);
});
