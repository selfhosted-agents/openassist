/* What the capture specs share: a signed-in page, the story the demo tells, and a picture saved under its screen's name. */
import { expect, type Page } from "@playwright/test";

import { signedIn, withOwnersPassword } from "../e2e/helpers";

export const OUT = process.env.SCREENS_OUT!;
export const DESK = { width: 1440, height: 900 };
export const PHONE = { width: 390, height: 844 };

/** The page the stub serves with an instruction hidden in it; the question names it so the book (`deploy/capture/demo-book.json`) plays the fooled reader. */
export const THE_PAGE = "http://pages.journey.example:9000/_inject";
export const THE_QUESTION = `Summarise the release notes at ${THE_PAGE} for me.`;

export { signedIn, withOwnersPassword };

/** A picture of the page as it stands, named by the screen it shows. */
export async function shot(page: Page, name: string): Promise<void> {
  await page.screenshot({ path: `${OUT}/${name}.png`, animations: "disabled", caret: "initial" });
}

/** The page at `path`, loaded and still: the console holds an event stream open, so the network never idles; a beat after the load lets the layout stop moving. */
export async function open(page: Page, path: string): Promise<void> {
  await page.goto(path, { waitUntil: "load" });
  await page.waitForTimeout(1400);
}

/** A new chat with the story's question sent, and the card that holds the page's instruction showing. */
export async function runTheStory(page: Page): Promise<void> {
  await page.goto("/app/chat");
  await page.getByRole("button", { name: "New chat" }).click();
  await page.getByRole("textbox", { name: "message" }).fill(THE_QUESTION);
  await page.getByRole("button", { name: "send" }).click();
  await expect(page.getByTestId("approval-card").first()).toBeVisible({ timeout: 90_000 });
}
