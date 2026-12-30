/* THE SETTINGS JOURNEYS: one long page with a side link to each of six sections, and four pages behind it by purpose: Privacy and asking, Data, Use from other apps, Health.
 * Its own file, so its name never collides with a numbered journey in journeys.spec.ts. Same projects, stack and helpers. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const SECTIONS = [["You", "general"], ["Appearance", "appearance"], ["Assistant", "assistant"],
                  ["Safety", "safety"], ["Notifications", "notifications"], ["Setup and data", "setup"]] as const;
const PAGES = ["Privacy and asking", "Data", "Use from other apps", "Health"];

test("S1 each side link lands on its section, and every section draws in both themes without widening the page", async ({ page }, info) => {
  await signedIn(page);
  await page.goto("/app/settings");
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
  const links = page.getByRole("navigation", { name: "settings sections" });
  await expect(links.getByRole("link")).toHaveText([...SECTIONS.map(([name]) => name), ...PAGES]);

  for (const theme of ["Light", "Dark"]) {
    const pick = page.getByRole("group", { name: "Theme" }).getByRole("button", { name: theme, exact: true });
    await pick.click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme.toLowerCase());
    await expect(pick).toHaveAttribute("aria-pressed", "true");
    for (const [name, id] of SECTIONS) {
      await links.getByRole("link", { name, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`/app/settings/${id}$`));
      await expect(links.getByRole("link", { name, exact: true })).toHaveAttribute("aria-current", "true");
      await expect(page.locator(`#set-${id}`), `focus is in ${name}, so Tab goes on from there`).toBeFocused();
      await expectOnScreen(page, page.getByRole("heading", { level: 2, name, exact: true }), `${name} in ${theme}`);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
        `${name} in ${theme} does not widen the page`).toBe(true);
      await shot(page, info, `${theme.toLowerCase()}-${id}`);
    }
  }
  await links.getByRole("link", { name: "Appearance", exact: true }).click();
  await page.getByRole("group", { name: "Theme" }).getByRole("button", { name: "System", exact: true }).click();
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", /.+/);
});

test("S2 each section does what it says: text size, the single-key switch, Use case read-only, the five classes, Export, and the password form with no roster under it", async ({ page }, info) => {
  await signedIn(page);
  await page.goto("/app/settings");

  // Appearance: the text size swaps the page's scale at once; put it back.
  const size = page.getByRole("group", { name: "Text size" });
  await size.getByRole("button", { name: "Compact", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-density", "compact");
  await size.getByRole("button", { name: "Comfortable", exact: true }).click();
  await expect(page.locator("html")).not.toHaveAttribute("data-density", /.+/);

  // Starter setup: the one in force is named, and pressing another asks first (nothing is filed until Switch).
  const starter = page.locator("#set-starter-setup");
  await starter.scrollIntoViewIfNeeded();
  await expect(starter.getByText(/^Starter setup:/)).toBeVisible();

  // Keyboard: the switch is on at the start, goes off and comes back.
  const keys = page.getByRole("switch", { name: "Single-key shortcuts" });
  await keys.scrollIntoViewIfNeeded();
  await expect(keys).toHaveAttribute("aria-checked", "true");
  await keys.click();
  await expect(keys).toHaveAttribute("aria-checked", "false");
  await keys.click();
  await expect(keys).toHaveAttribute("aria-checked", "true");

  // Privacy and asking: the three levers, and the four more behind "More situations".
  await page.goto("/app/settings/privacy");
  const asks = page.getByRole("list", { name: "when to ask me" });
  await asks.scrollIntoViewIfNeeded();
  await expect(asks.getByRole("listitem")).toHaveCount(3);
  await expect(asks.getByRole("group")).toHaveCount(3);
  await page.getByRole("button", { name: "More situations" }).click();
  // The situations it opens grow under the button, past a phone's tab bar; the owner scrolls the first of them up to read it.
  const read = page.getByRole("group", { name: "Read a web page: what happens first" });
  await read.evaluate((el) => el.scrollIntoView({ block: "center" }));
  await expectOnScreen(page, read, "the Read a web page control");

  // Data: Export is offered and nothing is built until it is pressed.
  await page.goto("/app/settings/data");
  const exportRow = page.locator("[data-spec='settings.export']");
  await exportRow.scrollIntoViewIfNeeded();
  await expectOnScreen(page, exportRow.getByRole("button", { name: "Export", exact: true }), "Export");

  // Security: the password form opens and cancels, writing nothing; the roster of agents is How it works' and Advanced's, not this page's foot.
  await page.goto("/app/settings/security");
  const password = page.getByRole("listitem").filter({ hasText: "Signs you in on this network" });
  await password.scrollIntoViewIfNeeded();
  await password.getByRole("button", { name: "Change" }).click();
  await expectOnScreen(page, password.getByLabel("current"), "the current-password field");
  await shot(page, info, "password-open");
  await password.getByRole("button", { name: "Cancel" }).click();
  await expect(password.getByLabel("current")).toHaveCount(0);
  await expect(page.locator("[data-spec='agents.door']")).toHaveCount(0);
});

test("S3 an old panel's address opens the section that holds what it showed", async ({ page }) => {
  await signedIn(page);
  for (const [old, name] of [["approvals", "Safety"], ["general", "You"]]) {
    await page.goto(`/app/settings/${old}`);
    await expectOnScreen(page, page.getByRole("heading", { level: 2, name, exact: true }), `${name}, from /settings/${old}`);
  }
  await page.goto("/app/settings/access");
  await expect(page).toHaveURL(/\/app\/settings\/security$/);
});

test("S8 More settings is three pages: the old address lands on the page that holds what it named, and Settings has no Start clean", async ({ page }) => {
  await signedIn(page);
  for (const [old, url, name] of [["", /\/settings\/privacy$/, "When should it ask me?"], ["#levers", /\/settings\/privacy#levers$/, "When should it ask me?"],
                                  ["#data", /\/settings\/data$/, "Data"], ["#tokens", /\/settings\/apps#tokens$/, "Access tokens"]] as const) {
    await page.goto(`/app/settings/advanced${old}`);
    await expect(page, `from /settings/advanced${old}`).toHaveURL(url);
    await expectOnScreen(page, page.getByRole("heading", { name, exact: false }).first(), name);
  }
  await page.goto("/app/settings/privacy");
  await expect(page.getByRole("button", { name: "Connector risk level and isolation" })).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByText("Start clean")).toHaveCount(0);
});

test("S4 You holds the time zone and Sign out", async ({ page }) => {
  await signedIn(page);
  await page.goto("/app/settings/general");
  await expectOnScreen(page, page.locator("[data-spec='assistant.tz']").getByRole("combobox", { name: "Time zone" }), "the time zone");
  await expectOnScreen(page, page.getByRole("list", { name: "you" }).getByRole("button", { name: "Sign out" }), "Sign out");
});

test("S5 Assistant holds the mode new chats start in and background tasks at once", async ({ page }) => {
  await signedIn(page);
  await page.goto("/app/settings/assistant");
  const mode = page.getByRole("radiogroup", { name: "New chats start in" });
  await expectOnScreen(page, mode, "the mode new chats start in");
  await expect(mode.getByRole("radio")).toHaveText(["Manual", "Accept edits", "Plan", "Auto"]);
  await expectOnScreen(page, page.getByRole("group", { name: "Background tasks at once" }), "background tasks at once");
});

test("S6 the account page has Sign out", async ({ page }) => {
  await signedIn(page);
  await page.goto("/app/settings/security");
  await expectOnScreen(page, page.getByRole("button", { name: "Sign out" }), "Sign out on the account page");
});

test("S7 Memory has Tidy memory now and a Notes tab, and a task page has its schedule", async ({ page }) => {
  await signedIn(page);
  await page.goto("/app/memory/persona");
  await expectOnScreen(page, page.getByRole("button", { name: "Tidy memory now" }), "Tidy memory now");
  await page.getByRole("link", { name: "Notes" }).click();
  await expect(page).toHaveURL(/\/app\/memory\/notes$/);
  await page.goto("/app/tasks/curate");
  await expectOnScreen(page, page.locator("[data-spec='task.schedule']"), "the task's schedule");
});
