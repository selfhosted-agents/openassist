/* TODAY'S ANALYST CARD, in a real browser at both viewports. T2: a critical finding from last night's run is a card under "While you slept"
 * with its sentence and the way to read it; a night with only warnings draws no section. The reads (the findings and the night) are fed through
 * their routes so the finding is known and its run is the night's; what is asserted is what the owner reads and can reach. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const finding = (id: number, over: Record<string, unknown> = {}) => ({
  id, rule: "unknown-principal", tier: "critical", source: "A", page: "sent", suggested_action: "Find what presented that identity.",
  what: "2 decision(s) were made for a principal no policy or schedule names: svc:ghost.", evidence: [], ...over,
});
const run = (findings: unknown[]) => ({
  state: "done", findings, failure: null, heartbeat_ms: Date.now(),
  run: { id: 1, started_ms: Date.now() - 3_600_000, finished_ms: Date.now() - 3_000_000, rows_read: {}, pages_sent: 1, error: null, model: null,
    box_kind: null, phase_b: null, b_kept: 0, b_lowered: 0 },
});

test("T2 a critical finding is a card under While you slept that reads the finding and links to it, and a night with none draws no section", async ({ page }, info) => {
  await signedIn(page);
  let body = run([finding(1), finding(2, { what: "A second one." })]);
  await page.route(/\/api\/v1\/analyst\/findings$/, (route) => route.fulfill({ json: body }));
  // Today draws a finding only from a run that began in the night it covers (`criticalFindings`, `/today/slept`): the night is answered to hold the run.
  await page.route(/\/api\/v1\/today\/slept\?/, (route) => route.fulfill({ json: { from_ms: body.run.started_ms - 3_600_000, to_ms: Date.now(), runs: [] } }));
  await page.goto("/app/today");
  const section = page.getByRole("region", { name: "While you slept" });
  const card = section.getByRole("article", { name: "Analyst: a decision came from an unknown source" });
  await expect(card).toContainText("2 decision(s) were made for a principal");
  await expect(card).toContainText("pushed to your phone");
  await expect(card).toContainText("1 more");
  await expectOnScreen(page, card, "the finding card");
  const see = card.getByRole("link", { name: "See findings" });
  await expectOnScreen(page, see, "See findings");
  await expect(see).toHaveAttribute("href", /\/app\/advanced\/agents\/analyst$/);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-finding-${theme}`);
  }
  await see.click();
  await expect(page).toHaveURL(/\/app\/advanced\/agents\/analyst$/);

  // Only a warning and a note: the page has nothing from the night to say, so there is no section.
  body = run([finding(3, { tier: "warning" }), finding(4, { tier: "note" })]);
  await page.goto("/app/today");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "While you slept" })).toHaveCount(0);
});
