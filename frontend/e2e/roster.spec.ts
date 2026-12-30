/* THE ROSTER'S JOURNEY: Advanced's Agents page (`/advanced/agents`, where the old `/agents` lands) and the same roster as How it works' section "Who works for
 * you" (`/security`, a page of Settings). One agent keeps its page at `/advanced/agents/<name>`. Its own file, so its name never collides with a numbered journey
 * in journeys.spec.ts. Same projects, stack and helpers. */
import { expect, test } from "@playwright/test";
import { expectLit, expectOnScreen, shot, signedIn } from "./helpers";

test("R1 the old Agents address lands on Advanced's Agents page, where the roster is read-only, How it works draws it too, an agent keeps its page, and ⌘K offers one Agents row", async ({ page }, info) => {
  await signedIn(page);
  const roster = await (await page.request.get("/api/v1/agents")).json();
  const cards = (roster.principals as { name: string; title: string }[]).filter((p) => p.name !== "sentinel");
  expect(cards.length, "the stack's policy names at least one agent besides the door").toBeGreaterThan(0);
  const first = cards[0]!;

  // The old address lands on the Agents page, a page of Advanced; Advanced is the lit door and the rail has no Agents.
  await page.goto("/app/agents");
  await expect(page).toHaveURL(/\/app\/advanced\/agents$/);
  await expect(page.getByRole("heading", { level: 1, name: "Agents" })).toBeVisible();
  await expectLit(page, "Advanced");
  const nav = page.getByRole("navigation", { name: /^(mission control views|tabs)$/ });
  await expect(nav.getByRole("link", { name: /^Agents/ })).toHaveCount(0);
  const heading = page.getByRole("heading", { level: 3, name: /agents? works? for you\.$/ });
  await heading.scrollIntoViewIfNeeded();
  await expectOnScreen(page, heading, "the roster's heading");
  const door = page.locator("[data-spec='agents.door']");
  const doorCard = door.getByRole("link", { name: /^The safety check/ });   // the sentinel, in the owner's words (Roster.tsx)
  await doorCard.scrollIntoViewIfNeeded();
  await expectOnScreen(page, doorCard, "the door card");
  const card = door.getByRole("link", { name: first.title, exact: true });
  await card.scrollIntoViewIfNeeded();
  await expectOnScreen(page, card, `${first.title}'s card`);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the roster does not widen the page").toBe(true);
  // It shows and changes nothing: the page has no switch, checkbox or field.
  await expect(page.getByRole("main").locator("input, select, textarea, [role='switch'], [role='checkbox']")).toHaveCount(0);

  // How it works, a page of Settings, draws the same roster as its section, and changes nothing there either.
  await page.goto("/app/security");
  await expect(page.getByRole("heading", { level: 1, name: "How it works" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 2, name: "Who works for you" })).toBeVisible();
  await expectLit(page, "Settings");
  await expect(page.locator("section[aria-label='Agents']").locator("[data-spec='agents.door']").getByRole("link", { name: first.title, exact: true })).toHaveCount(1);
  await expect(page.locator("section[aria-label='Agents']").locator("input, select, textarea, [role='switch'], [role='checkbox']")).toHaveCount(0);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.evaluate(() => document.querySelector("section[aria-label='Agents']")?.scrollIntoView());
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-roster-${theme}`);
  }
  // The design is also read at 1280 and 390: the desktop project is 1366, so it is read at 1280 here too.
  if (info.project.name === "desktop") {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await shot(page, info, `1-roster-1280-${theme}`);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
  }

  // ⌘K: no Agents door of its own, only the one Agents row that leads to the roster, and Settings is still there.
  if (info.project.name === "desktop") {
    await page.keyboard.press("Control+k");
    const box = page.getByRole("textbox", { name: "search and run" });
    await expect(box).toBeVisible();
    await box.fill("agents");
    await expect(page.getByRole("option", { name: /^Agents/ })).toHaveCount(1);
    await box.fill("settings");
    await expect(page.getByRole("option", { name: /^Settings/ }).first()).toBeVisible();
    await page.keyboard.press("Escape");
  }

  // A card opens that agent's page under Agents, alone; the old addresses for it land there too.
  await page.goto("/app/advanced/agents");
  await card.scrollIntoViewIfNeeded();
  await card.click();
  await expect(page).toHaveURL(new RegExp(`/app/advanced/agents/${first.name}$`));
  await expect(page.getByRole("heading", { name: first.title, exact: true })).toBeVisible();
  await shot(page, info, "2-agent");
  // Its own way back is the roster, on the Agents page.
  await page.getByRole("link", { name: "All agents" }).click();
  await expect(page).toHaveURL(/\/app\/advanced\/agents$/);
  await expect(page.getByRole("heading", { level: 3, name: /agents? works? for you\.$/ })).toBeVisible();
  await page.goto(`/app/agents/${first.name}`);
  await expect(page).toHaveURL(new RegExp(`/app/advanced/agents/${first.name}$`));
  await expect(page.getByRole("heading", { name: first.title, exact: true })).toBeVisible();
  await page.goto(`/app/settings/security/${first.name}`);
  await expect(page).toHaveURL(new RegExp(`/app/advanced/agents/${first.name}$`));

  // Failure is visible: the roster read down says so, with its Retry.
  await page.route("**/api/v1/agents", (route) => route.fulfill({ status: 500, json: { error: "down" } }));
  await page.goto("/app/security");
  const failed = page.locator("section[aria-label='Agents']").getByTestId("failed-to-load");
  await expect(failed).toBeVisible();
  await expect(failed.getByRole("button", { name: /retry/i })).toBeVisible();
  await expect(page.locator("[data-spec='agents.door']")).toHaveCount(0);
  await shot(page, info, "3-failed");
});
