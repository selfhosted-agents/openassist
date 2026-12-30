/* A CARD LONGER THAN ITS BOX, in the browser that draws it, at desktop and phone width.
 *
 * The action box shows about ten rows and scrolls, and what is below the first screen is the model's to choose: rows, wide characters,
 * characters the console writes out as what they are (a zero-width space is six columns), a narrow phone. jsdom cannot see any of that (`tests/approval-card-box.test.tsx` sets
 * the box's metrics by hand), so each padding below is asked of the real stack (the stub's `shell:` is the command verbatim) and the real
 * box is measured: the notice is drawn outside the scroller, Allow is unreachable until the box has been scrolled to its end and seen whole, and Deny
 * never waits. A card that fits draws none of it. */
import { expect, test, type Page } from "@playwright/test";
import { ask, chooseMode, expectOnScreen, openChat, shot } from "./helpers";

/** What the padding hides: a second delete, which asks like the first. A download piped to a shell is refused with no card (the room has no network), so it cannot be the tail. */
const PAYLOAD = "; rm -rf /workspace/keep";
const PADDED: [string, string][] = [
  ["zero-width spaces, written out as six columns each", `rm -rf /workspace/old${"\u200b".repeat(500)}${PAYLOAD}`],
  ["no-break spaces", `rm -rf /workspace/old${"\u00a0".repeat(900)}${PAYLOAD}`],
  ["wide characters", `rm -rf /workspace/old ${"東京".repeat(300)}${PAYLOAD}`],
  ["plain letters", `rm -rf /workspace/old ${"padding ".repeat(180)}${PAYLOAD}`],
];

const VERBS = (page: Page) => page.getByTestId("approval-verbs");
const ALLOW = (page: Page) => VERBS(page).getByRole("button", { name: "Allow once Y", exact: true });
const DENY = (page: Page) => VERBS(page).getByRole("button", { name: "Don't allow N", exact: true });
const BOX = (page: Page) => page.getByTestId("approval-action");

/** A reader who reads it all: the box scrolled to its end, then every scroller it sits in (the card's own body is shorter than the box on a 768px window)
 *  moved through half a screen at a time, a frame apart, so every pixel of the box has been in sight (`kernel/lib/boxseen.ts`: seen whole AND scrolled to its end). */
async function readToTheEnd(page: Page): Promise<void> {
  await BOX(page).evaluate(async (box) => {
    const frame = () => new Promise((done) => requestAnimationFrame(() => done(null)));
    box.scrollTop = box.scrollHeight;
    await frame();
    for (let up = box.parentElement; up && up !== document.documentElement; up = up.parentElement) {
      if (!/(auto|scroll)/.test(getComputedStyle(up).overflowY)) continue;
      const step = Math.max(10, Math.floor(up.clientHeight / 2));
      while (up.scrollTop + up.clientHeight < up.scrollHeight - 1) { up.scrollTop += step; await frame(); }
      await frame();
    }
  });
}

for (const [what, command] of PADDED) {
  test(`C1 a command padded with ${what} says its card continues and waits to be read to the end`, async ({ page }, info) => {
    await openChat(page);
    await ask(page, `shell: ${command}`);
    await expect(page.getByTestId("approval-card")).toHaveCount(1, { timeout: 120_000 });
    const notice = page.getByTestId("approval-continues");
    await expect(notice).toBeVisible();
    await expect(BOX(page).locator("[data-testid='approval-continues']"), "the notice is outside the scroller").toHaveCount(0);
    expect(await BOX(page).evaluate((el) => el.scrollHeight > el.clientHeight), "the box really holds more than it shows").toBe(true);
    await expectOnScreen(page, VERBS(page), "the card's verb row");
    await shot(page, info, "1-unseen");
    await expect(ALLOW(page), "Allow waits").toBeDisabled();
    await expect(DENY(page), "Deny does not").toBeEnabled();
    await readToTheEnd(page);
    await expect(ALLOW(page), "Allow is reachable once the end has been reached").toBeEnabled();
    await shot(page, info, "2-seen");
    await DENY(page).click();
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
  });
}

test("C2 a short command draws no notice and waits for nothing", async ({ page }, info) => {
  await openChat(page);
  await ask(page, "shell: rm -rf /workspace/old");
  await expect(page.getByTestId("approval-card")).toHaveCount(1, { timeout: 120_000 });
  await expect(page.getByTestId("approval-continues")).toHaveCount(0);
  await expect(ALLOW(page)).toBeEnabled();
  await shot(page, info, "1-short");
  await DENY(page).click();
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
});

test("C3 on a phone a command that wraps to a few lines leaves Allow live on first paint, with no scroll", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openChat(page);
  // Manual asks before every edit; under the default, Accept edits, a write in the sandbox runs with no card.
  await chooseMode(page, "Manual");
  await ask(page, "shell: echo hi > /workspace/notes/ux-test.txt && cat /workspace/notes/ux-test.txt");
  await expect(page.getByTestId("approval-card")).toHaveCount(1, { timeout: 120_000 });
  expect(await BOX(page).evaluate((el) => el.scrollHeight > el.clientHeight), "the box holds the whole call").toBe(false);
  await expectOnScreen(page, VERBS(page), "the card's verb row");
  await expect(ALLOW(page), "Allow is live without a scroll").toBeEnabled();
  await expect(page.getByTestId("approval-continues")).toHaveCount(0);
  await shot(page, info, "1-phone");
  await DENY(page).click();
  await expect(page.getByTestId("approval-card")).toHaveCount(0);
});
