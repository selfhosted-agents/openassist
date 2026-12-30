/* What every journey shares: a signed-in page, a way to ask, and the check jsdom cannot make. */
import { expect, type Locator, type Page, type TestInfo } from "@playwright/test";

import { AUTO_CLOSE_UNDER, RAIL_IS_A_BAR_UNDER } from "../src/kernel/shell/columns";

const SHOTS = process.env.UI_JOURNEYS_OUT || "../ui-journeys";

/** The cookie `deploy/ui_journeys.py` signed in with, as the browser would hold it. */
export async function signedIn(page: Page): Promise<void> {
  const [name, ...rest] = (process.env.UI_JOURNEYS_COOKIE || "").split("=");
  await page.context().addCookies([{ name: name!, value: rest.join("="),
    url: process.env.UI_JOURNEYS_URL! }]);
  await typesItsPassword(page);
}

/** A request the journey makes itself, carrying the owner's password as the page would after the owner typed it: for a route that loosens,
 *  which answers `presence_required` to the cookie alone. In the JSON body's `presence_password`, as `api()` sends it. */
export function withOwnersPassword<T extends object>(data: T): T & { presence_password: string } {
  return { ...data, presence_password: process.env.UI_JOURNEYS_PASSWORD ?? "" };
}

/** THE OWNER'S STANDING ANSWER TO "Read a web page" (`ask.read`, Settings › Safety) set to Ask while `run` runs, and put back after, pass or fail. A fetch
 *  of a public host the allowlist does not name passes at the default (`allow`); at `ask` it waits on a card with the exact url (docs/specs/3-gateway.md,
 *  "What passes, asks and is refused"). Putting `allow` back loosens, so the request carries the owner's password. */
export async function withReadAsking(page: Page, run: () => Promise<void>): Promise<void> {
  const headers = { Origin: new URL(process.env.UI_JOURNEYS_URL!).origin };
  const read = await page.request.get("/api/v1/settings");
  expect(read.status(), await read.text()).toBe(200);
  const before = ((await read.json()) as { settings: { key: string; value: unknown }[] }).settings.find((s) => s.key === "ask.read")?.value ?? "allow";
  const set = async (value: unknown) => {
    const put = await page.request.put("/api/v1/settings", { data: withOwnersPassword({ values: { "ask.read": value } }), headers });
    expect(put.status(), `ask.read = ${String(value)}: ${await put.text()}`).toBe(200);
  };
  await set("ask");
  try { await run(); } finally { await set(before); }
}

/** A PLUGIN WHOSE FOLDERS ARE ADDED ONE BY ONE (the filesystem plugin's `/mnt` is a slot, `core/plugins/domain/slots.py`) takes none on its card: after Install
 *  the card's one next step is "Pick a folder", which opens the plugin's page on the picker, and the folder goes in at `<slot>/<its name>`. Answers that room path,
 *  as the page draws it. */
export async function pickTheFirstFolder(page: Page, title: string, slot: string, folder: string, access: "read-only" | "read-write"): Promise<string> {
  const next = page.getByTestId("next-pick-folder");
  await expect(next).toContainText(`${title} can't see any folder yet.`);
  await expectOnScreen(page, next.getByRole("link", { name: "Pick a folder" }), "Pick a folder");
  await next.getByRole("link", { name: "Pick a folder" }).click();
  await expect(page).toHaveURL(/\?pick=folder$/);
  const form = page.getByRole("form", { name: `Add a folder to ${slot}` });
  await form.getByRole("textbox", { name: "Folder to add" }).fill(folder);
  if (access === "read-write") await form.getByRole("group", { name: `Access to ${slot}` }).getByRole("button", { name: "read-write" }).click();
  await form.getByRole("button", { name: "Save" }).click();
  const quoted = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const row = page.getByRole("region", { name: "Files" }).getByText(new RegExp(`^${quoted(folder)} → ${quoted(slot)}/[a-z0-9._-]+ · ${access}$`));
  await expect(row).toBeVisible();
  return /→ (\S+) ·/.exec(await row.innerText())![1]!;
}

const answering = new WeakSet<Page>();
const typedOn = new WeakMap<Page, number>();

/** How many times the password field has shown on this page and been answered. The answer is silent, so a journey that says whether a
 *  step asks reads this before and after it: a labelled plugin read or write is one tap (no field); an install card and a tool set to
 *  Allow show the field. */
export const passwordsTyped = (page: Page): number => typedOn.get(page) ?? 0;

/** THE OWNER TYPES THE PASSWORD WHEN ASKED: a card for a destructive call, an install, a tool set to Allow. Whenever the password field
 *  shows (on a card or in the sheet a page asks through), the journey's own account password is typed and sent, as the owner would. Nothing is
 *  skipped: the server still checks it. `UI_JOURNEYS_PASSWORD` is the password `deploy/ui_journeys.py` made the account with. */
async function typesItsPassword(page: Page): Promise<void> {
  const password = process.env.UI_JOURNEYS_PASSWORD;
  if (!password || answering.has(page)) return;
  answering.add(page);
  const form = page.getByTestId("approval-password").first();
  await page.addLocatorHandler(form, async () => {
    typedOn.set(page, passwordsTyped(page) + 1);
    await form.locator("input[type=password]").fill(password);
    await form.locator("button[type=submit]").click();
  }, { noWaitAfter: true });
}

/** Under this width the Chats pane has closed: `/chat` is the list. */
export const listIsThePage = (page: Page): boolean => page.viewportSize()!.width < AUTO_CLOSE_UNDER;

/** Under the product's phone line (`nav`): the rail is a bar, the prototype hides the model pill and the head's Trace link. Wider than that, up to the Chats pane's line, is a tablet. */
export const isPhone = (page: Page): boolean => page.viewportSize()!.width < RAIL_IS_A_BAR_UNDER;

/** New chat, from wherever the owner stands: the pane's button, or on a phone the list's, one tap back from a thread. */
export async function newChat(page: Page): Promise<void> {
  if (listIsThePage(page) && !(await page.getByRole("button", { name: "New chat" }).isVisible())) {
    await page.getByRole("link", { name: "All chats" }).click();
  }
  await page.getByRole("button", { name: "New chat" }).click();
}

/** A new conversation: `/app/chat` is a fresh chat on a desktop and the list on a phone; New chat heads the Chats list on both, so pressing it
 *  opens a conversation of this journey's own either way. */
export async function openChat(page: Page): Promise<void> {
  await signedIn(page);
  await page.goto("/app/chat");
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByRole("textbox", { name: "message" })).toBeVisible();
}

/** The stub's answers in the open conversation. Scoped to it: a Chats row shows the last line of its last answer under its name, the same words. */
export function answers(page: Page): Locator {
  return page.locator("section[aria-label='conversation']").getByText(/answering on the key ending/);
}

export async function ask(page: Page, text: string): Promise<void> {
  await page.getByRole("textbox", { name: "message" }).fill(text);
  await page.getByRole("button", { name: "send" }).click();
}

/** The composer's four modes, as `surfaces/chat/modes.ts` words them; Accept edits is a new chat's. */
export const MODES = ["Manual", "Accept edits", "Plan", "Auto"] as const;
export type ModeName = (typeof MODES)[number];

/** The chat's mode, chosen as the owner chooses it (`ModeSeg`): a desk presses its segment under the text; a phone presses the one button that names
 *  the mode, then the choice in the sheet it opens, whose buttons begin with the mode's name and go on with what it asks for. */
export async function chooseMode(page: Page, mode: ModeName): Promise<void> {
  if (isPhone(page)) {
    await page.getByRole("button", { name: /^Mode: / }).click();
    const sheet = page.getByRole("dialog", { name: "Mode" });
    await sheet.getByRole("group", { name: "Mode" }).getByRole("button", { name: new RegExp(`^${mode}`) }).click();
    await expect(sheet).toHaveCount(0);
    await expect(page.getByRole("button", { name: `Mode: ${mode}` })).toBeVisible();
    return;
  }
  const segment = page.getByRole("group", { name: "Mode" }).getByRole("button", { name: mode, exact: true });
  await segment.click();
  await expect(segment).toHaveAttribute("aria-pressed", "true");
}

/** The box once it has stopped moving: a panel that slides in is measured at its resting place, not mid-slide. */
async function settledBox(target: Locator) {
  let last = await target.boundingBox();
  for (let i = 0; i < 30; i++) {
    await target.page().waitForTimeout(100);
    const now = await target.boundingBox();
    if (JSON.stringify(now) === JSON.stringify(last)) return now;
    last = now;
  }
  return last;
}

/** THE CHECK THIS HARNESS EXISTS FOR. The control's box lies inside the viewport, and the pixel at its
 *  centre belongs to it: a box can sit "inside" while a clipping parent or an overlay hides it, and
 *  a box past the clipped edge is exactly what the owner met. */
export async function expectOnScreen(page: Page, target: Locator, what: string): Promise<void> {
  await expect(target, `${what} is rendered`).toBeVisible();
  const box = await settledBox(target);
  const view = page.viewportSize()!;
  expect(box, `${what} has a box`).not.toBeNull();
  const b = box!;
  const inside = b.x >= -0.5 && b.y >= -0.5 && b.x + b.width <= view.width + 0.5
    && b.y + b.height <= view.height + 0.5;
  expect(inside, `${what} is inside ${view.width}x${view.height}: ${JSON.stringify(b)}`).toBe(true);
  const reachable = await target.evaluate((el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return !!hit && (el === hit || el.contains(hit));
  });
  expect(reachable, `${what} is not covered or clipped at its centre`).toBe(true);
}

/** Two controls share no pixel. jsdom has no layout, and at 1280 a header once ran its token count
 *  over the model select; the boxes are compared in the browser that draws them. */
export async function expectClear(page: Page, a: Locator, b: Locator, what: string): Promise<void> {
  await expect(a, `${what}: the first is drawn`).toBeVisible();
  await expect(b, `${what}: the second is drawn`).toBeVisible();
  const [x, y] = [await settledBox(a), await settledBox(b)];
  expect(x && y, `${what}: both have a box`).toBeTruthy();
  const apart = x!.x + x!.width <= y!.x + 0.5 || y!.x + y!.width <= x!.x + 0.5
    || x!.y + x!.height <= y!.y + 0.5 || y!.y + y!.height <= x!.y + 0.5;
  expect(apart, `${what} overlap: ${JSON.stringify([x, y])}`).toBe(true);
}

/** `<viewport>-<journey>-<step>.png` under the gitignored screenshots directory. */
export async function shot(page: Page, info: TestInfo, step: string): Promise<void> {
  const journey = info.title.split(" ")[0]!.replace(/\W/g, "");
  await page.screenshot({ path: `${SHOTS}/${info.project.name}-${journey}-${step}.png` });
}

/** The newest answer's receipt: the model the turn names, its calls and where they went. */
export function receipt(page: Page): Locator {
  return page.getByTestId("receipt").last();
}

/** The newest answer's Details button, which opens its trace. */
export function details(page: Page): Locator {
  return page.getByTestId("timeline-toggle").last();
}

/** The Plugins door's Marketplace tab, the one way to add a plugin (`surfaces/plugins/Plugins.tsx` `PluginsHead`). */
export function marketplaceTab(page: Page): Locator {
  return page.getByRole("navigation", { name: "Connectors views" }).getByRole("link", { name: "Marketplace", exact: true });
}

/** From the Plugins door to the Marketplace, where each plugin of the checked list has its Add. */
export async function toMarketplace(page: Page): Promise<void> {
  await marketplaceTab(page).click();
  await expect(page).toHaveURL(/\/app\/plugins\/marketplace/);
}

/** The door the URL is inside, as this viewport draws it: the rail's link on a desktop, the tab on
 *  a phone, and the More button for a door the tab bar has no room for. `door` is a name prefix,
 *  because Today carries the count of waiting cards in its name. Scoped to the two navs, so a link in the page
 *  that happens to start with the same word is never mistaken for the door. */
export async function expectLit(page: Page, door: string): Promise<void> {
  const nav = page.getByRole("navigation", { name: /^(mission control views|tabs)$/ });
  const link = nav.getByRole("link", { name: new RegExp(`^${door}`) });
  if (await link.count()) await expect(link).toHaveAttribute("aria-current", "page");
  else await expect(nav.getByRole("button", { name: "More" })).toHaveAttribute("aria-current", "page");
}
