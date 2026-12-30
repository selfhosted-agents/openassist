/* THE OVERVIEW, in a real browser at 1440×900 and at 400 px, in the light and the dark: what the owner sees of the machine at work. The read (`GET /overview/live`) and the cards it names
 * are answered here from the fixtures the component tests use; the rail, the stream and the rest are the stack's own.
 *
 * Asserted: at most four blocks stand on the screen and the chip and the Today line never together; the idle map draws the day's marks dim and the Today line; a busy day of twelve rooms
 * folds by group and the strip stays on the first screen; a press on a mark opens the panel (a bottom sheet on a phone) and moves nothing; the playhead takes the page into the past
 * and one button takes it back; the map is stacked to the width of the screen on a phone and the page never scrolls sideways; with motion off nothing runs; the badge on Overview is the number of cards
 * that wait; a call longer than the chip's line offers no verb there; no console errors. Screenshots of each, named for the room, the width and the theme. */
import { expect, test, type Page } from "@playwright/test";

import { SCENES, pending, type Scene } from "../tests/overview-fixtures";
import { signedIn } from "./helpers";

const SHOTS = process.env.UI_JOURNEYS_OUT || "../ui-journeys";
const SIZES = [{ project: "desktop", name: "1440", width: 1440, height: 900 }, { project: "phone", name: "400", width: 400, height: 860 }] as const;

async function serve(page: Page, scene: Scene, asks = true): Promise<{ errors: string[] }> {
  const errors: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(String(e)));
  const now = Date.now();
  const full = SCENES[scene](now);
  const world = asks ? full : { ...full, needs: [] };
  await page.route(/\/api\/v1\/overview\/live/, (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.has("trace")) return route.fulfill({ json: SCENES.recorded(now) });
    return route.fulfill({ json: url.searchParams.has("since") ? { ...world, since: Number(url.searchParams.get("since")), spans: [] } : world });
  });
  await page.route(/\/api\/v1\/approvals(\?.*)?$/, (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const state = new URL(route.request().url()).searchParams.get("state");
    return route.fulfill({ json: state === "paused" ? [] : state === "history" ? { items: [], total: 0, limit: 25, cursor: null } : pending(world) });
  });
  return { errors };
}

async function open(page: Page, scene: Scene, scheme: "light" | "dark", query = "", asks = true): Promise<{ errors: string[] }> {
  await signedIn(page);
  const seen = await serve(page, scene, asks);
  await page.emulateMedia({ colorScheme: scheme });
  await page.goto(`/app/overview${query}`);
  await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, scheme);
  await expect(page.getByTestId("map")).toBeVisible();
  return seen;
}

/** A picture once the panel has come to rest: it slides in, and a picture mid-slide shows half a panel. */
const shoot = async (page: Page, name: string, size: string, scheme: string) => { await page.waitForTimeout(350); await page.screenshot({ path: `${SHOTS}/overview-${name}-${size}-${scheme}.png` }); };
const blocks = (page: Page) => page.locator("[data-block]:visible").evaluateAll((els) => els.map((el) => el.getAttribute("data-block")));

for (const size of SIZES) {
  for (const scheme of ["light", "dark"] as const) {
    // Each size runs in its own project only (`@desktop`, `@phone`, `playwright.config.ts`): a skip would be a red line in the count.
    test.describe(`${size.name} ${scheme}`, { tag: `@${size.project}` }, () => {
      test.use({ viewport: { width: size.width, height: size.height } });
      test.beforeEach(({ page: _page }, info) => { expect(info.project.name, `${size.name} px is the ${size.project} project's`).toBe(size.project); });

      test(`OV1 idle draws the day's marks dim on the walls, the Today line and no chip, in four blocks at most (${size.name} ${scheme})`, async ({ page }) => {
        const seen = await open(page, "idle", scheme);
        const got = await blocks(page);
        expect(got.length).toBeLessThanOrEqual(4);
        expect(got).toContain("today");
        expect(got).not.toContain("need");
        await expect(page.getByTestId("status")).toContainText("All quiet");
        await expect(page.getByTestId("map")).toHaveAttribute("data-quiet", "true");
        await expect(page.getByTestId("map").getByRole("button", { name: /web_fetch · refused/ })).toBeVisible();
        await page.getByTestId("today-line").click();
        await expect(page.getByTestId("panel")).toHaveAttribute("data-open", "true");
        await expect(page.getByTestId("panel-title")).toHaveText("What crossed the walls");
        await shoot(page, "idle", size.name, scheme);
        expect(seen.errors).toEqual([]);
      });

      test(`OV2 three chats and two jobs: the chip says the exact action, the dot waits at the Sentinel, four blocks at most (${size.name} ${scheme})`, async ({ page }) => {
        const seen = await open(page, "multi", scheme);
        const got = await blocks(page);
        expect(got.length).toBeLessThanOrEqual(4);
        expect(got).toContain("need");
        expect(got).not.toContain("today");
        await expect(page.getByTestId("status")).toHaveText("4 runs working · 1 needs you");
        const chip = page.getByRole("group", { name: "Needs you" });
        await expect(chip).toContainText("Restart VM 101 (web-app) on node1.");
        if (size.width >= 1180) {
          // Room on the title line: the chip takes the answer itself.
          await expect(chip.getByTestId("approval-action")).toHaveText('mcp__homelab__restart_vm(vmid=101, node="node1")');
          await expect(chip.getByRole("button", { name: "Allow once" })).toBeEnabled();
          await expect(chip.getByRole("button", { name: "Don't allow" })).toBeVisible();
          expect((await chip.boundingBox())!.y, "the chip is on the title line").toBeLessThan(90);
          // A line too narrow for the call, as measured (1280 px): no verb on the chip, which keeps its height; Details is the way in.
          const tall = (await chip.boundingBox())!.height;
          await page.setViewportSize({ width: 1280, height: size.height });
          await expect(chip.getByTestId("approval-cramped")).toBeVisible();
          await expect(chip.getByRole("button", { name: "Allow once" })).toHaveCount(0);
          expect((await chip.boundingBox())!.height, "the chip keeps its height").toBe(tall);
          await page.setViewportSize({ width: size.width, height: size.height });
          await expect(chip.getByRole("button", { name: "Allow once" })).toBeEnabled();
        } else {
          // No room: the words and the way in, and the row has the call and both buttons.
          await expect(chip.getByRole("button", { name: "Allow once" })).toHaveCount(0);
          await expect(chip.getByTestId("need-toggle")).toBeVisible();
        }
        if (size.width >= 640) {
          await expect(page.getByTestId("map").locator("[data-flight=held]")).toHaveCount(1);
          await expect(page.getByTestId("map").locator("[data-flight=deciding]")).toHaveCount(1);
        }
        await shoot(page, "multi", size.name, scheme);
        await page.getByTestId("need-toggle").click();
        const card = page.getByTestId("need-card");
        await expect(card).toBeVisible();
        if (size.width < 1180) {
          await expect(card.getByTestId("approval-action")).toHaveText('mcp__homelab__restart_vm(vmid=101, node="node1")');
          await expect(card.getByRole("button", { name: "Allow once" })).toBeVisible();
        }
        await shoot(page, "multi-card", size.name, scheme);
        expect(seen.errors).toEqual([]);
      });

      test(`OV3 a busy day of twelve rooms folds by group and the strip stays on the first screen (${size.name} ${scheme})`, async ({ page }) => {
        const seen = await open(page, "busy", scheme);
        const got = await blocks(page);
        expect(got.length).toBeLessThanOrEqual(4);
        const map = page.getByTestId("map");
        if (size.width >= 640) {
          expect(await map.locator("[data-node^='room:']").count()).toBeLessThanOrEqual(8);
          expect(await map.locator("[data-node^='room:group:']").count()).toBeGreaterThanOrEqual(1);
        } else {
          await expect(map.getByRole("button", { name: /^\+\d+ (Public|LAN|Sealed) rooms/ }).first()).toBeVisible();
        }
        const lanes = await page.getByLabel("Timeline", { exact: true }).locator("[data-lane]").count();
        // Four lanes (three on a phone), and never fewer than the runs that wait on you or have a refusal: here three wait and one was refused, so a phone draws four.
        expect(lanes).toBe(4);
        for (const trace of ["a1", "a2", "a3", "a5"]) await expect(page.getByLabel("Timeline", { exact: true }).locator(`[data-lane=${trace}]`)).toHaveCount(1);
        await expect(page.getByRole("button", { name: /\+\d+ lanes?/ })).toBeVisible();
        if (size.width >= 1000) {
          const scale = await page.getByTestId("map").evaluate((el) => el.getBoundingClientRect().width / (el as unknown as SVGSVGElement).viewBox.baseVal.width);
          expect(scale, "the map is drawn at its own scale or larger").toBeGreaterThanOrEqual(1);
          const bottom = await page.locator("[data-block=timeline]").evaluate((el) => el.getBoundingClientRect().bottom);
          expect(bottom, "the timeline ends inside the first screen").toBeLessThanOrEqual(size.height);
        } else {
          await expect(page.getByTestId("map-scroll")).toHaveCount(0);
          expect(await map.evaluate((el) => el.scrollWidth <= el.clientWidth), "the stacked map fits the width of the screen").toBe(true);
          expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the page does not scroll sideways").toBe(true);
        }
        await shoot(page, "busy", size.name, scheme);
        // "n refused" reads inside its lane, never cut by the strip's right edge.
        for (const label of await page.getByLabel("Timeline", { exact: true }).locator("span", { hasText: /^\d+ refused$/ }).all()) {
          const lane = (await label.locator("xpath=ancestor::div[contains(@class,'border-dashed')][1]").boundingBox())!;
          const r = (await label.boundingBox())!;
          expect(r.x + r.width, "a refusal label inside its track").toBeLessThanOrEqual(lane.x + lane.width + 1);
        }
        // Three asks: one compact row each, about 240 px, scrolling inside itself.
        await page.getByTestId("need-toggle").click();
        const list = page.getByTestId("need-card");
        await expect(list.getByTestId(/^ask-/)).toHaveCount(3);
        expect((await list.boundingBox())!.height).toBeLessThanOrEqual(245);
        await expect(list.getByRole("button", { name: "Allow once" })).toHaveCount(3);
        await shoot(page, "busy-asks", size.name, scheme);
        expect(seen.errors).toEqual([]);
      });

      test(`OV4 a press opens a panel and moves nothing; the playhead is the timeline's alone (${size.name} ${scheme})`, async ({ page }) => {
        const seen = await open(page, "multi", scheme);
        const url = page.url();
        await page.getByTestId("map").getByRole("button", { name: /^GitHub, busy/ }).click();
        const panel = page.getByTestId("panel");
        await expect(panel).toHaveAttribute("data-open", "true");
        await expect(panel.locator("dd")).not.toHaveCount(0);
        for (const dt of await panel.locator("dt").all()) await expect(dt).not.toBeEmpty();
        // The panel slides in: measured where it comes to rest.
        if (size.width < 640) await expect.poll(async () => (await panel.boundingBox())!.width).toBeGreaterThanOrEqual(size.width - 1);
        else await expect.poll(async () => { const b = (await panel.boundingBox())!; return b.x + b.width; }).toBeLessThanOrEqual(size.width + 1);
        if (size.width < 640) await expect.poll(async () => { const b = (await panel.boundingBox())!; return b.y + b.height; }).toBeLessThanOrEqual(size.height + 1);
        expect(page.url()).toBe(url);
        if (size.width >= 640) {
          const head = (await page.locator("[data-block=header]").boundingBox())!;
          expect((await panel.boundingBox())!.y, "the panel starts below the header").toBeGreaterThanOrEqual(head.y + head.height - 1);
          const deny = page.getByRole("group", { name: "Needs you" }).getByRole("button", { name: "Don't allow" });
          expect(await deny.evaluate((el) => { const r = el.getBoundingClientRect(); const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return !!hit && (el === hit || el.contains(hit)); }), "Deny is not under the panel").toBe(true);
        }
        await expect(page.getByTestId("playhead")).toHaveCount(0);
        await shoot(page, "panel", size.name, scheme);
        await page.keyboard.press("Escape");
        await expect(panel).toHaveAttribute("data-open", "false");
        await page.getByRole("slider").focus();
        await page.keyboard.press("ArrowLeft");
        await expect(page.getByTestId("status")).toContainText("Replaying");
        await expect(page.getByTestId("playhead")).toBeVisible();
        await shoot(page, "replaying", size.name, scheme);
        await page.getByTestId("go-live").click();
        await expect(page.getByTestId("status")).toHaveText("4 runs working · 1 needs you");
        expect(seen.errors).toEqual([]);
      });

      test(`OV5 a run replays from its own record: past, no call in the air, one button back to live (${size.name} ${scheme})`, async ({ page }) => {
        const seen = await open(page, "multi", scheme, "?trace=r1");
        await expect(page.getByTestId("status")).toContainText("Replay");
        await expect(page.getByTestId("live-dot")).toHaveAttribute("data-dot", "past");
        await expect(page.getByTestId("map").locator("[data-flight]")).toHaveCount(0);
        await expect(page.getByTestId("playhead")).toBeVisible();
        expect((await blocks(page)).length).toBeLessThanOrEqual(4);
        await shoot(page, "run-replay", size.name, scheme);
        await page.getByTestId("leave-replay").click();
        await expect(page).toHaveURL(/\/app\/overview$/);
        await expect(page.getByTestId("status")).toHaveText("4 runs working · 1 needs you");
        expect(seen.errors).toEqual([]);
      });

      test(`OV7 the map does not move when an ask arrives, and the axis break and the playhead keep clear of the labels (${size.name} ${scheme})`, async ({ page }) => {
        const seen = await open(page, "multi", scheme);
        const withAsk = (await page.locator("[data-block=map]").boundingBox())!.y;
        const quiet = await page.context().newPage();
        await signedIn(quiet);
        await serve(quiet, "multi", false);
        await quiet.emulateMedia({ colorScheme: scheme });
        await quiet.goto("/app/overview");
        await expect(quiet.getByTestId("map")).toBeVisible();
        const without = (await quiet.locator("[data-block=map]").boundingBox())!.y;
        if (size.width >= 1000) expect(Math.abs(withAsk - without), "the map starts where it did").toBeLessThanOrEqual(4);
        await quiet.close();
        // Idle draws the break between the day and the hour: no label sits on it.
        const idle = await page.context().newPage();
        await signedIn(idle);
        await serve(idle, "idle");
        await idle.goto("/app/overview");
        await expect(idle.getByTestId("map")).toBeVisible();
        const brk = idle.locator("[data-axis] [title='Earlier today, compressed']");
        await expect(brk).toHaveCount(1);
        const b = (await brk.boundingBox())!;
        for (const label of await idle.locator("[data-axis] span.font-mono").all()) {
          const r = (await label.boundingBox())!;
          expect(r.x + r.width <= b.x - 2 || r.x >= b.x + b.width + 2, "a label clear of the break").toBe(true);
        }
        await idle.close();
        // A scrubbed playhead is drawn under the labels, which carry the strip's own ground.
        await page.getByRole("slider").focus();
        await page.keyboard.press("ArrowLeft");
        await expect(page.getByTestId("playhead")).toBeVisible();
        const ground = await page.locator("[data-axis] span.font-mono").first().evaluate((el) => ({ bg: getComputedStyle(el).backgroundColor, z: getComputedStyle(el).zIndex }));
        expect(ground.bg).not.toBe("rgba(0, 0, 0, 0)");
        expect(Number(ground.z)).toBeGreaterThan(1);
        expect(seen.errors).toEqual([]);
      });

      test(`OV6 with motion off nothing runs, and System view is a page of Advanced, not a rail door (${size.name} ${scheme})`, async ({ page }) => {
        await page.emulateMedia({ reducedMotion: "reduce" });
        const seen = await open(page, "busy", scheme);
        await page.waitForTimeout(400);
        const running = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running" && (a.effect?.getComputedTiming().iterations ?? 1) === Infinity).length);
        expect(running).toBe(0);
        if (size.width >= 640) {
          const rail = page.getByRole("navigation", { name: "mission control views" });
          await expect(rail.getByRole("link", { name: /^Today/ }).getByRole("img", { name: "3 need you" })).toBeVisible();
          const links = await rail.getByRole("link").evaluateAll((els) => els.map((el) => el.getAttribute("href")));
          expect(links.slice(0, 3), "the brand, Today, then Chat").toEqual(["/app/today", "/app/today", "/app/chat"]);
          expect(links, "System view is not a rail door").not.toContain("/app/overview");
          await expect(rail.getByRole("link", { name: "Advanced" })).toHaveAttribute("aria-current", "page");
        }
        expect(seen.errors).toEqual([]);
      });
    });
  }
}

/* WINDOWS BETWEEN THE PHONE AND A FULL DESKTOP, and a very wide one: the chip stays on the title line (or gives way to its words and a way in) and the map does not move when an ask arrives;
 * the panel starts under the header and never covers the chip's buttons; a run's title has the width the window gives it. */
const WINDOWS = [{ name: "800", width: 800, height: 900 }, { name: "1024", width: 1024, height: 900 }, { name: "1100", width: 1100, height: 900 }, { name: "1920", width: 1920, height: 1080 }] as const;

for (const size of WINDOWS) {
  for (const scheme of ["light", "dark"] as const) {
    if (scheme === "dark" && size.width !== 1024) continue;
    test.describe(`${size.name} ${scheme} window`, { tag: "@desktop" }, () => {
      test.use({ viewport: { width: size.width, height: size.height } });
      test.beforeEach(({ page: _page }, info) => { expect(info.project.name, "a desktop window").toBe("desktop"); });

      test(`OW1 the map does not move when an ask arrives, no page scrolls sideways, and the panel keeps clear of the chip (${size.name} ${scheme})`, async ({ page }) => {
        const seen = await open(page, "multi", scheme);
        const withAsk = (await page.locator("[data-block=map]").boundingBox())!.y;
        const quiet = await page.context().newPage();
        await signedIn(quiet);
        await serve(quiet, "multi", false);
        await quiet.emulateMedia({ colorScheme: scheme });
        await quiet.goto("/app/overview");
        await expect(quiet.getByTestId("map")).toBeVisible();
        const without = (await quiet.locator("[data-block=map]").boundingBox())!.y;
        await quiet.close();
        expect(Math.abs(withAsk - without), "the map starts where it did").toBeLessThanOrEqual(4);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the page does not scroll sideways").toBe(true);
        const chip = page.getByRole("group", { name: "Needs you" });
        const row = (await page.locator("[data-block=header]").boundingBox())!;
        const box = (await chip.boundingBox())!;
        expect(box.x + box.width, "the chip is inside the window").toBeLessThanOrEqual(size.width + 1);
        await page.getByTestId("map").getByRole("button", { name: /^GitHub, busy/ }).click();
        const panel = page.getByTestId("panel");
        await expect(panel).toHaveAttribute("data-open", "true");
        await expect.poll(async () => (await panel.boundingBox())!.y).toBeGreaterThanOrEqual(row.y + row.height - 1);
        const covered = await chip.getByRole("button").evaluateAll((els) => els.filter((el) => { const r = el.getBoundingClientRect(); const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return !(hit && (el === hit || el.contains(hit))); }).length);
        expect(covered, "no button of the chip is under the panel").toBe(0);
        await shoot(page, "window-panel", size.name, scheme);
        expect(seen.errors).toEqual([]);
      });

      if (size.width >= 1900) {
        test(`OW2 a run's title has the width the window gives it (${size.name} ${scheme})`, async ({ page }) => {
          const seen = await open(page, "multi", scheme);
          const map = page.getByTestId("map");
          // The words as the map draws them (its `<text>`), whole: no ellipsis.
          await expect(map.locator("text", { hasText: /^Any emails worth replying to\?$/ })).toHaveCount(1);
          await expect(map.locator("text", { hasText: /^Is VM 101 stuck\? Restart it if so\.$/ })).toHaveCount(1);
          const scale = await map.evaluate((el) => el.getBoundingClientRect().width / (el as unknown as SVGSVGElement).viewBox.baseVal.width);
          expect(scale, "the map is not scaled up: the room went to the runs column").toBeLessThanOrEqual(1.01);
          await shoot(page, "window-titles", size.name, scheme);
          expect(seen.errors).toEqual([]);
        });
      }
    });
  }
}
