/* THE UNDO TOAST, in a real browser at both viewports: a decide is held four seconds before it is posted, so Undo inside that time sends
 * nothing. The Approvals page is fed through the routes it reads and writes (the held decide is the client's, so the stack behind it is
 * not what is under test); what is asserted is what reaches the route, and that the toast and its Undo are on screen, a status, and
 * reachable from the keyboard. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const card = (id: number, sentence: string) => ({
  id, trace_id: `t-${id}`, span_id: `call-${id}`, ns: "work", tool: "mcp__mail__draft_message", rule: "plugin-ask", reason: "an Ask tool holds for you",
  requested_at: Date.now() - id * 60_000, input_digest: "call mcp__mail__draft_message",
  preview: { kind: "tool_call", tool: "mcp__mail__draft_message", action: "mcp__mail__draft_message(to, subject)\nto: dana@example.test\nsubject: lunch" },
  risk: "contained", actionable: true, decided_at: null, decision: null, content_sha256: String(id).padStart(64, "0"), preview_verified: true,
  kind: "plugin_tool", plugin: "mail", session_id: `s-${id}`, scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null, sentence,
});

/** Long enough for a held decide to have been posted, had it not been taken back (the hold is four seconds). */
const PAST_THE_HOLD = 5_500;

test("U1 a decision is held four seconds with an Undo that sends nothing, reachable by keyboard, and a page that leaves sends nothing", async ({ page }, info) => {
  await signedIn(page);
  let pending = [card(41, "Save a draft to Dana Reed"), card(42, "Save a draft to the plumber")];
  const decisions: { id: number; body: Record<string, unknown> }[] = [];
  await page.route(/\/api\/v1\/approvals(\?.*)?$/, (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const state = new URL(route.request().url()).searchParams.get("state");
    if (state === "history") return route.fulfill({ json: { items: [], total: 0, limit: 25, cursor: null } });
    // No run waits paused on a denied card (`lib/needsyou` reads them apart).
    if (state === "paused") return route.fulfill({ json: [] });
    return route.fulfill({ json: pending });
  });
  await page.route(/\/api\/v1\/approvals\/\d+\/decide$/, (route) => {
    const id = Number(/approvals\/(\d+)\/decide/.exec(route.request().url())![1]);
    decisions.push({ id, body: route.request().postDataJSON() });
    pending = pending.filter((r) => r.id !== id);
    return route.fulfill({ json: { id, decision: "approved", scope: "once", resumed: false, status: "ok" } });
  });

  const items = page.getByTestId("queue-item");
  const detail = page.getByTestId("queue-detail");
  const toast = page.getByTestId("undo-toast");
  const undo = toast.getByRole("button", { name: "Undo" });
  const theNewest = () => detail.getByRole("button", { name: "Allow once Y", exact: true });
  const open = async () => {
    await page.goto("/app/approvals");
    await expect(items).toHaveCount(pending.length);
    await expect(theNewest()).toBeVisible();
    await page.waitForTimeout(900);   // a card put in front of you is read before a key decides it
  };

  // The tap: the card is recorded and the queue moves on, the toast is a status with its words and a button, and nothing is sent.
  await open();
  const [first, second] = [Number(await items.nth(0).getAttribute("data-approval")), Number(await items.nth(1).getAttribute("data-approval"))];
  await theNewest().click();
  await expect(toast).toBeVisible();
  await expect(toast).toHaveAttribute("role", "status");
  await expect(toast).toContainText("Allowing once");
  await expectOnScreen(page, undo, "Undo");
  await expect(detail).toHaveAttribute("data-approval", String(second));
  expect(decisions, "nothing is sent while the decide is held").toEqual([]);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-toast-${theme}`);
  }
  // The desktop project is read at 1366; the design is also read at 1280, so the same two themes there.
  if (info.project.name === "desktop") {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await shot(page, info, `1-toast-1280-${theme}`);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
  }

  // Undo within the time sends nothing, and the owner is back on that card with its buttons.
  await undo.click();
  await expect(toast).toHaveCount(0);
  await expect(detail).toHaveAttribute("data-approval", String(first));
  await expect(theNewest()).toBeEnabled();
  await page.waitForTimeout(PAST_THE_HOLD);
  expect(decisions, "Undo within four seconds sends nothing").toEqual([]);
  await expect(items).toHaveCount(2);

  // The keyboard: Undo is a button in the toast, and Ctrl+Z takes the newest back from wherever focus is.
  await page.keyboard.press("y");
  await expect(toast).toBeVisible();
  await undo.focus();
  await expect(undo).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(toast).toHaveCount(0);
  await expect(theNewest()).toBeVisible();
  await page.waitForTimeout(900);
  await page.keyboard.press("n");
  await expect(toast).toContainText("Denying");
  await page.keyboard.press("Control+z");
  await expect(toast).toHaveCount(0);
  await page.waitForTimeout(PAST_THE_HOLD);
  expect(decisions, "Undo by the keyboard sends nothing").toEqual([]);

  // The page leaving drops the hold and sends nothing; the card is still waiting when the page is opened again.
  await page.keyboard.press("y");
  await expect(toast).toBeVisible();
  await open();
  await page.waitForTimeout(PAST_THE_HOLD);
  expect(decisions, "a page that leaves inside the hold sends nothing").toEqual([]);
  await expect(items).toHaveCount(2);

  // Left alone, the decide goes once, after the hold, and the toast goes with it.
  await page.keyboard.press("y");
  await expect(toast).toBeVisible();
  await expect.poll(() => decisions.length, { timeout: 15_000 }).toBe(1);
  expect(decisions[0]).toEqual({ id: first, body: { decision: "approve", scope: "once", content_sha256: String(first).padStart(64, "0") } });
  await expect(toast).toHaveCount(0);
  await expect(items).toHaveCount(1);
  await page.waitForTimeout(PAST_THE_HOLD);
  expect(decisions).toHaveLength(1);
});
