/* W1: a space's watch rule read in a REAL room. Every other journey stubs the plugin routes; this one stubs nothing.
 *
 * The stack's guest half makes a folder with a known file in it and keeps the space `files`, whose one rule reads the folder with the filesystem
 * plugin's `list_directory` (`deploy/ui_journeys.py`, `seed_the_watch`). This spec INSTALLS the plugin from the checked list through the product's
 * own routes and gives it the folder, then waits for the clock to read the rule: the console decides, the AGENT calls the room (the broker grants a
 * call into a room to the agent alone), the sentinel decides the call, and the answer reaches `GET /api/v1/spaces/files/blocks`. Then the owner
 * takes the read back through the product's own route and the rule shows as off, with no data; put back, it is read again.
 *
 * It installs the plugin itself, and removes it again, because `install.spec.ts` runs first and removes `filesystem` at its start and its end: a
 * plugin seeded by the guest was gone by the time this ran, the rule stayed off ("filesystem is not installed") and nothing said so.
 * It is also the one check of what the owner sees on a real stack: the space's page draws the folder's real listing, and says Off with the
 * reason, and none of the listing, once the read is taken back. `UI_JOURNEYS_GREP=W1 make ui-journeys` runs it alone.
 */
import { expect, test, type Page } from "@playwright/test";
import { shot, signedIn, withOwnersPassword } from "./helpers";

const DIR = process.env.UI_JOURNEYS_WATCH_DIR;
const MARKER = process.env.UI_JOURNEYS_WATCH_MARKER;
const NAME = "filesystem";

type Rule = { id: string; state: string; says: string; at: number | null; tried: number | null; data: Record<string, unknown> | null };
type Answer = { status: number; json: any; at: number };

/** A same-origin request from the page, as the bundle makes one: the cookie and the `Origin` the console asks of a write. `at` is the console's own
 *  clock when it answered (its `Date` header, to the second), the one the rule's times are written by. */
async function call(page: Page, method: string, path: string, body?: unknown): Promise<Answer> {
  return page.evaluate(async ([m, p, b]) => {
    const answer = await fetch(`/api/v1${p}`, { method: m as string, credentials: "same-origin",
      headers: b === undefined ? {} : { "Content-Type": "application/json" }, body: b === undefined ? undefined : JSON.stringify(b) });
    return { status: answer.status, json: await answer.json().catch(() => ({})), at: Date.parse(answer.headers.get("date") ?? "") };
  }, [method, path, body] as const);
}

async function rule(page: Page): Promise<Rule> {
  const answer = await call(page, "GET", "/spaces/files/blocks");
  expect(answer.status, JSON.stringify(answer.json)).toBe(200);
  return answer.json.watch.find((r: Rule) => r.id === "listing");
}

/** The plugin is gone from the stack. Idempotent: one that is not installed is a 404 and nothing to remove. */
async function removed(page: Page): Promise<void> {
  const gone = await call(page, "DELETE", `/plugins/${NAME}`);
  expect([200, 404], `removing ${NAME} answered HTTP ${gone.status}: ${JSON.stringify(gone.json)}`).toContain(gone.status);
}

/** The first result this run left, at or after `since` (the console's clock, in ms), or the whole rule in the failure. A row older than `since` is an
 *  earlier run's and is waited past; the first newer one decides, so a read that fails once is a failure here and does not become a pass by a later read
 *  that works. A rule that stays off says why in `says`, and a poll that reports only its state hides it. */
async function read(page: Page, since: number): Promise<Rule> {
  let last: Rule | undefined;
  for (const deadline = Date.now() + 8 * 60_000; Date.now() < deadline; await page.waitForTimeout(5000)) {
    last = await rule(page);
    if ((last.tried ?? 0) >= since) break;
  }
  expect(last?.tried ?? 0, `the rule was not read: ${JSON.stringify(last)}`).toBeGreaterThanOrEqual(since);
  expect(last, `the read did not give a result: ${JSON.stringify(last)}`).toMatchObject({ state: "ready", says: "" });
  return last!;
}

test("W1 a watch rule on the filesystem connector is read in a real room on the clock, and is off with no data once the read is taken back", async ({ page }, info) => {
  // Both viewports run it, since a skipped journey is a red line in `deploy/ui_journeys.py`'s count: it starts from a removed plugin each time and
  // draws the space's page each time. A stack with no folder is a harness that did not set up, which is a failure.
  expect(DIR && MARKER, "the guest made no folder to watch").toBeTruthy();
  test.setTimeout(30 * 60_000);
  await signedIn(page);
  await page.goto("/app/today");
  await removed(page);
  try {
    // Install it from the checked list as an owner does: the card, then the tap, then the folder.
    const started = await call(page, "POST", "/plugins/install", { source: `checked:${NAME}` });
    expect(started.status, JSON.stringify(started.json)).toBe(200);
    const poll = async () => (await call(page, "GET", `/plugins/install/${started.json.job}`)).json;
    await expect.poll(async () => (["needs_accept", "failed"].includes((await poll()).state) ? "settled" : "working"), { timeout: 10 * 60_000, intervals: [3000] })
      .toBe("settled");
    const job = await poll();
    expect(job.state, `the install did not reach its card: ${JSON.stringify(job)}`).toBe("needs_accept");
    const card = await call(page, "GET", `/approvals/${job.card_id}`);
    const decided = await call(page, "POST", `/approvals/${job.card_id}/decide`, { decision: "approve", content_sha256: card.json.content_sha256 ?? undefined });
    expect(decided.status, JSON.stringify(decided.json)).toBe(200);
    // `/mnt` is the plugin's slot: a folder goes under it, at the name the space's rule lists (`WATCH_SPACE` in `deploy/ui_journeys.py`). Giving a plugin a
    // folder loosens it, so the write carries the owner's password as the page's sheet would send it.
    const folder = await call(page, "PUT", `/plugins/${NAME}/settings`, withOwnersPassword({ files: [{ path: "/mnt/watched", host_dir: DIR, mode: "ro" }] }));
    expect(folder.status, JSON.stringify(folder.json)).toBe(200);

    // The clock reads the rule: the agent calls the room, the sentinel decides the call, and the folder's listing is the rule's result.
    const first = await read(page, folder.at);
    expect(first.at).toBeGreaterThan(0);
    expect(first.tried).toBe(first.at);
    expect(JSON.stringify(first.data)).toContain(MARKER!);

    // The page draws it: the Listing block holds the folder's real file, with no state tag, in the owner's own browser.
    await page.goto("/app/spaces/files");
    const listing = page.getByRole("region", { name: "Listing", exact: true });
    await expect(listing).toContainText(MARKER!);
    await expect(listing).toHaveAttribute("data-state", "ready");
    await shot(page, info, "1-listing");

    // The owner takes the read back: the rule is off at once, with the reason and none of the data it left.
    const asked = await call(page, "PUT", `/plugins/${NAME}/tools/list_directory`, { posture: "ask" });
    expect(asked.status, JSON.stringify(asked.json)).toBe(200);
    const off = await rule(page);
    expect(off.state).toBe("off");
    expect(off.data).toBeNull();
    expect(off.says).toContain("set to Ask");
    await page.reload();
    await expect(listing).toHaveAttribute("data-state", "off");
    await expect(listing).toContainText("set to Ask");
    await expect(listing).not.toContainText(MARKER!);
    await shot(page, info, "2-listing-off");

    // Put back to Allow it is read AGAIN. The row the first read left stays for a tick of the clock (20 s) after the rule is off; waiting past one
    // lets the clock drop it, so what comes back is a read made after the put-back and not that row. Were no second read made, the rule would stay
    // `waiting` for the 8 minutes `read` gives it and the journey would fail with the rule printed.
    await page.waitForTimeout(25_000);
    // Allow is a loosening, so it asks for the owner's password unless one was typed a moment ago (`presence_required`).
    const allowed = await call(page, "PUT", `/plugins/${NAME}/tools/list_directory`, withOwnersPassword({ posture: "allow", confirm: true }));
    expect(allowed.status, JSON.stringify(allowed.json)).toBe(200);
    const again = await read(page, first.tried! + 1);
    expect(again.tried).toBeGreaterThan(first.tried!);
    expect(JSON.stringify(again.data)).toContain(MARKER!);
  } finally {
    await removed(page);
  }
});
