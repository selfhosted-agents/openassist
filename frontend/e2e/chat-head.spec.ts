/* the chat head (title, when it was last spoken in, the ⋯ menu) and the answer with no author line, in the real layout engine at both viewports. A spec
 * of its own, so the chat journeys are not edited for every head row. The head carries no Trace and no Watch (`ChatHead.tsx`): the trace is Advanced's
 * card, which opens the newest conversation's. */
import { expect, test } from "@playwright/test";
import { answers, ask, expectClear, expectOnScreen, listIsThePage, openChat, shot } from "./helpers";

const ANSWERS = answers;

test("the head says when the conversation was last spoken in, offers its menu, and Advanced's Trace opens the newest conversation's trace, once something is said", async ({ page }, info) => {
  await openChat(page);
  const head = page.locator("section[aria-label='conversation'] > header");
  const title = head.getByRole("heading", { level: 1 });

  await ask(page, "hello on the chain");
  await expect(ANSWERS(page)).toHaveCount(1);
  await expect(page).toHaveURL(/\/app\/chat\/[^/?#]+$/);
  const id = new URL(page.url()).pathname.split("/").pop()!;
  const menu = head.getByRole("button", { name: "More for this conversation" });
  await expectOnScreen(page, menu, "the conversation's menu");
  await expectClear(page, title, menu, "the conversation's title and its menu");
  if (listIsThePage(page)) await expectClear(page, head.getByRole("link", { name: "All chats" }), title, "the way back and the title");
  // A chat in no space says so before when it was last spoken in.
  await expect(head.locator("p")).toContainText(/Today, /);
  await expect(head.getByRole("link", { name: "Trace" }), "the trace is Advanced's, not the head's").toHaveCount(0);
  await expect(head.getByRole("link", { name: /watch/i }), "Watch is drawn only where a conversation-wide read exists").toHaveCount(0);
  await shot(page, info, "1-head");

  // The answer carries no author line: the receipt under it names the model.
  await expect(page.locator("b", { hasText: /^OpenAssist$/ })).toHaveCount(0);
  await expect(page.getByTestId("receipt").last()).toContainText("stub-large");

  // Advanced's Trace card opens the newest conversation's trace, as `GET /sessions?overhead=false` orders them, and the chat list when there is none. A
  // driven browser's chats are a machine's (`test_poke`, `attribution.ts`), so this one is never listed there: the card names whatever the store holds, and
  // on a fresh stack that can be nothing yet. A trace page draws no Chats pane (the prototype's trace pages have none): the card's, and this conversation's.
  await page.goto("/app/advanced");
  const trace = page.getByTestId("advanced-card").filter({ hasText: "Trace" });
  const expected = async () => {
    const newest = ((await (await page.request.get("/api/v1/sessions?spoken_in=true&overhead=false&limit=1")).json()) as { id: string }[])[0];
    return newest ? `/app/chat/${encodeURIComponent(newest.id)}/trace` : "/app/chat";
  };
  await expect.poll(async () => `${await trace.getAttribute("href")} ${await expected()}`, { message: "the Trace card names the newest conversation, or the list" })
    .toMatch(/^(\S+) \1$/);
  await expectOnScreen(page, trace, "Advanced's Trace card");
  const opened = (await trace.getAttribute("href"))!;
  await trace.click();
  await expect(page).toHaveURL(new RegExp(`${opened}$`));
  if (opened.endsWith("/trace")) await expect(page.getByRole("complementary", { name: "Chats" })).toHaveCount(0);
  await page.goto(`/app/chat/${id}/trace`);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Chats" })).toHaveCount(0);
});
