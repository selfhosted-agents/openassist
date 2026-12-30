/* THE STEPS AFTER THE INSTALL, on the stack as it is. `install.spec.ts` proves a checked plugin reaches its card; these go on from
 * there with nothing on the hand-off stubbed: a plugin is installed through its card, a chat turn calls one of its tools, the rooms broker
 * starts the room through hostd's vault on the sentinel's ticket, and the folder (or the update, or the registry's record) is read back from
 * the places the owner would look. No `page.route` anywhere: a double here would hide a broken hand-off.
 *
 * THE FILESYSTEM PLUGIN IS SHARED WITH `watch.spec.ts`, whose rule reads the guest's folder through it: this file installs it through its card (removing
 * what the stack seeded), and leaves it as it found it, installed with that folder read-only.
 *
 * WHAT IS A DOUBLE, AND WHERE. The model is the journey's stub (`deploy/stub_provider.py`): `mcp-call: <tool> <json>` is how a question makes
 * it call a plugin's tool, the one thing a stub model has to do for a room to start on a real turn. The registry is the stub too, at the
 * network edge only (the edge dials `registry.modelcontextprotocol.io` and finds the stub, over TLS; `deploy/journey.override.yml`): the
 * record names a real npm package, so the broker builds and runs the real server. The folder is the guest's (`UI_JOURNEYS_WATCH_DIR`).
 *
 * Its own file, so a journey that changes any of this is never a conflict in `journeys.spec.ts`. Every journey starts by removing what it installs, so the
 * second viewport starts as the first did; the registry's plugins are removed at the end too. The image pull and the npm build are the slow steps. */
import { expect, test, type Locator, type Page, type TestInfo } from "@playwright/test";

import { answers, ask, details, expectOnScreen, newChat, openChat, passwordsTyped, pickTheFirstFolder, receipt, shot, signedIn, withOwnersPassword, toMarketplace } from "./helpers";

/** The folder the guest made for the watch journey (`deploy/ui_journeys.py`, `seed_the_watch`), the file in it and what that file says. */
const FOLDER = process.env.UI_JOURNEYS_WATCH_DIR ?? "";
const MARKER = process.env.UI_JOURNEYS_WATCH_MARKER ?? "";
const NOTE = "kept for the watch journey";
const FILES = "mcp__filesystem__";
const REGISTRY_NAME = "io.github.journey/memory";
const MEMORY = "journey-memory";
const REGISTRY_VAULTED = "io.github.journey/vaulted";
const VAULTED = "journey-vaulted";
const SECRET = "journey-api-token";
const [FIRST, SECOND] = ["2025.8.4", "2025.9.25"];

const ANSWER = (page: Page) => answers(page).first();
const origin = () => new URL(process.env.UI_JOURNEYS_URL!).origin;

/** The plugin is gone from the stack: a plugin that is not installed is a 404 and nothing to remove. A call of its that is running (the watch journey's
 *  space reads this plugin on a clock) holds the removal off with a 409 until it ends, which is the console's own answer and is asked again. */
async function removed(page: Page, name: string): Promise<void> {
  /* The door refuses a cookie-proved write that does not prove its origin, as it does a browser's cross-site one. */
  for (let attempt = 1; ; attempt++) {
    const gone = await page.request.delete(`/api/v1/plugins/${name}`, { headers: { Origin: origin() }, timeout: 60_000 });
    if (gone.status() === 409 && attempt < 6) { await page.waitForTimeout(5_000); continue; }
    expect([200, 404], `removing ${name} answered HTTP ${gone.status()}: ${await gone.text()}`).toContain(gone.status());
    return;
  }
}

/** The plugin as the stack seeded it, which `watch.spec.ts` reads: installed, with the guest's folder, read-only. A write test widens the folder and
 *  puts it back here; a plugin that is not installed is the failure the test already holds. */
async function readOnlyAgain(page: Page): Promise<void> {
  const read = await page.request.get("/api/v1/plugins/filesystem");
  if (read.status() !== 200) return;
  const given = ((await read.json()) as { files?: { path: string; host_dir: string | null }[] }).files?.find((f) => f.host_dir === FOLDER);
  if (!given) return;
  const put = await page.request.put("/api/v1/plugins/filesystem/settings", { data: withOwnersPassword({ files: [{ path: given.path, host_dir: FOLDER, mode: "ro" }] }), headers: { Origin: origin() } });
  expect(put.status(), await put.text()).toBe(200);
}

/** An install started by `begin`, followed to its card. Removing a plugin deletes its image, so every install pulls again from Docker Hub (or builds on a
 *  base it pulls), and the guest's resolver drops a lookup now and then. That one sentence is the owner's "Try again", taken up to twice after a pause;
 *  any other stop is the journey's failure, in the console's own words. */
async function toItsCard(page: Page, card: Locator, what: string, begin: () => Promise<void>): Promise<void> {
  const stopped = page.getByRole("alert");
  for (let attempt = 1; ; attempt++) {
    await begin();
    await expect(card.or(stopped)).toBeVisible({ timeout: 900_000 });
    const why = !(await stopped.count()) ? "" : await stopped.first().innerText();
    if (!why.startsWith("The image could not be fetched") || attempt === 3) {
      expect(why, `${what} reached its card`).toBe("");
      return;
    }
    await page.waitForTimeout(20_000);
  }
}

/** Filesystem, from the checked list, through the Add button and its card, then given the guest's folder at `access` from the picker the card sends it to.
 *  Answers where the room sees the folder (`/mnt/<its name>`: `/mnt` is a slot). */
async function installFilesystem(page: Page, access: "read-only" | "read-write"): Promise<string> {
  await toItsCard(page, page.getByRole("heading", { level: 2, name: "Filesystem" }), "the install", async () => {
    await page.goto("/app/plugins");
    await expect(page.getByRole("heading", { level: 1, name: "Connectors" })).toBeVisible();
    await toMarketplace(page);
    await page.getByRole("button", { name: "Add filesystem" }).click();
  });
  const install = page.getByRole("button", { name: /^Install/ });
  await install.scrollIntoViewIfNeeded();
  await install.click();
  return pickTheFirstFolder(page, "Filesystem", "/mnt", FOLDER, access);
}

/** A question in a conversation of its own, and the stub's answer to it. The first call of a plugin starts its room, so the wait is long. */
async function asked(page: Page, text: string): Promise<void> {
  await openChat(page);
  await ask(page, text);
  await expect(ANSWER(page)).toBeVisible({ timeout: 180_000 });
}

/** Activity's rows for one tool, by the name a row is headed with: the sentinel's own `room_start` is a row too, and its line carries the
 *  turn's words, so a match on the text would count it with the call it started. */
const callsOf = (page: Page, tool: string) => page.getByTestId("call").filter({ has: page.locator("p > span.font-mono", { hasText: new RegExp(`^${tool}$`) }) });

/** One tool of the filesystem plugin, called by the stub on the owner's question. */
const call = (tool: string, args: Record<string, string>) => `mcp-call: ${FILES}${tool} ${JSON.stringify(args)}`;

/** What the stub's registry names as its latest version from now on. */
async function publish(page: Page, version: string): Promise<void> {
  await asked(page, `publish-registry: ${version}`);
}

/** The open sections of a high-tier card, each once: the card keeps Install shut until the owner has looked at what it grants. */
async function openEverySection(page: Page): Promise<void> {
  // Read again after each tap: an opened section leaves the list, so a list read once points past its end and its last tap waits for nothing.
  const closed = page.getByRole("region", { name: "install card" }).getByRole("button", { expanded: false });
  for (let tap = 0; tap < 20 && (await closed.count()); tap++) await closed.first().click();
  await expect(closed).toHaveCount(0);
}

test("RS1 an installed connector is used for the first time: the turn calls a read tool, the room starts through the vault, the answer carries the file, the receipt names where it stayed and History lists the call", async ({ page }, info) => {
  test.setTimeout(900_000);
  expect(FOLDER && MARKER, "the guest made no folder").toBeTruthy();
  await signedIn(page);
  await removed(page, "filesystem");
  try {
    const room = await installFilesystem(page, "read-only");
    await shot(page, info, "1-installed");

    await page.goto("/app/activity");
    const rows = callsOf(page, "read_text_file");
    await expect(page.getByRole("heading", { level: 1, name: "Activity" })).toBeVisible();
    // Counted once the read is in: the list of calls, or the page that says there are none (`activity/Log.tsx`).
    await expect(page.getByRole("list", { name: "calls" }).or(page.getByText("No calls yet."))).toBeVisible();
    const before = await rows.count();

    await asked(page, call("read_text_file", { path: `${room}/${MARKER}` }));
    // A read starts at Allow: nothing stops on a card, and the answer holds the words only the folder had.
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(ANSWER(page)).toContainText(NOTE);
    await shot(page, info, "2-answer");

    // The receipt: one call, and the plugin stayed here, because its room has no host to reach. The model's own endpoint (the stub, a custom
    // one) is what the line says left, and the plugin is not named there.
    await expect(page.getByTestId("receipt-calls").last()).toHaveText(/^1 call/);
    await expect(page.getByTestId("receipt-stayed").last()).toContainText("filesystem");
    await expect(page.getByTestId("receipt-left").last()).not.toContainText("filesystem");
    // On a phone where the answer went is folded under Details (`Receipt.tsx`), so the owner opens it there to read the receipt.
    if (info.project.name === "phone") {
      await details(page).click();
      await receipt(page).evaluate((el) => el.scrollIntoView({ block: "center" }));
    }
    await expectOnScreen(page, receipt(page), "the receipt");
    await shot(page, info, "3-receipt");

    // Activity: one more row for the call, allowed, under the plugin's name.
    await page.goto("/app/activity");
    await expect(rows).toHaveCount(before + 1);
    await expect(rows.first()).toContainText("Filesystem");
    await expect(rows.first().locator(".badge")).toHaveText("Allowed");
    await shot(page, info, "4-activity");
  } finally {
    await readOnlyAgain(page);
  }
});

/** The card's action box naming `file` and the folder it goes in, in either of its two forms. The audit digest's path (`gateway/internal/digest`)
 *  is a row of the box, `<folder>/<file>`, with the content under it; where the digest hides a stretch of segments that reads as no words, as a folder
 *  with a random name can, the box says the card's own sentence instead (`plainOpener`), `write <file> in <folder>`. Either is a whole row. */
function cardWrites(file: string, folder: string): RegExp {
  const q = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(?:^|\n)(?:${q(folder)}/${q(file)}|write ${q(file)} in ${q(folder)})(?:\n|$)`);
}

test("RS2 a write tool asks on a card: Approve writes the file into the folder, Deny writes nothing, and a later turn reads back what is there", async ({ page }, info) => {
  test.setTimeout(900_000);
  expect(FOLDER && MARKER, "the guest made no folder").toBeTruthy();
  await signedIn(page);
  await removed(page, "filesystem");
  try {
    const beforeInstall = passwordsTyped(page);
    const room = await installFilesystem(page, "read-write");
    expect(passwordsTyped(page), "the install card asked for the password").toBeGreaterThan(beforeInstall);
    const verbs = page.getByTestId("approval-verbs");
    // Names and words of this run's own: the folder is the stack's for as long as it is up, and the second viewport must not read the first one's file.
    const stamp = `${info.project.name}${Date.now()}`;
    const [approved, denied] = [`approved-${stamp}.txt`, `denied-${stamp}.txt`];
    const [yes, no] = [`CODEWORD-APPROVED${Date.now()}`, `CODEWORD-DENIED${Date.now()}`];

    // Approve: the call waits on its card with the file it would write and the folder it goes in, and runs only after the tap (`cardWrites`).
    await openChat(page);
    await ask(page, call("write_file", { path: `${room}/${approved}`, content: `Written after Approve. ${yes}` }));
    await expect(page.getByTestId("approval-action").first()).toContainText(cardWrites(approved, room), { timeout: 180_000 });
    await expect(page.getByTestId("approval-card")).toHaveCount(1);
    await expectOnScreen(page, verbs, "the card's verb row");
    await shot(page, info, "1-card");
    const beforeWrite = passwordsTyped(page);
    await verbs.getByRole("button", { name: "Allow once Y", exact: true }).click();
    await expect(ANSWER(page)).toBeVisible({ timeout: 180_000 });
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    expect(passwordsTyped(page), "a labelled connector write at Ask is one tap: no password field").toBe(beforeWrite);

    // Deny: a second question, a second card, and the tap that refuses it.
    await newChat(page);
    await expect(page.getByText("Nothing said yet.")).toBeVisible();
    await ask(page, call("write_file", { path: `${room}/${denied}`, content: `Written after Deny. ${no}` }));
    await expect(page.getByTestId("approval-action").first()).toContainText(cardWrites(denied, room), { timeout: 180_000 });
    await verbs.getByRole("button", { name: "Don't allow N", exact: true }).click();
    await expect(page.getByTestId("approval-card")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "send" })).toBeVisible();
    await shot(page, info, "2-denied");

    // The folder, read back by a room the turn starts afresh: the approved file is there with its words, the denied one is not.
    await asked(page, call("read_text_file", { path: `${room}/${approved}` }));
    await expect(ANSWER(page)).toContainText(yes);
    await asked(page, call("read_text_file", { path: `${room}/${denied}` }));
    await expect(ANSWER(page)).toContainText(/ENOENT|no such file/);
    await expect(ANSWER(page)).not.toContainText(no);
    await shot(page, info, "3-readback");

    // Activity keeps both cards: the one the owner allowed and the one the owner denied.
    await page.goto("/app/activity/asked");
    const writes = callsOf(page, "write_file");
    // Each row's tag is the verdict and its chip the owner's tap (`activity/words.ts` `tagOf`, `ruleWords`).
    await expect(writes.filter({ has: page.locator(".badge", { hasText: /^Approved$/ }) }).filter({ hasText: "You allowed it once" })).not.toHaveCount(0);
    await expect(writes.filter({ has: page.locator(".badge", { hasText: /^Denied$/ }) }).filter({ hasText: "You said no" })).not.toHaveCount(0);
    await shot(page, info, "4-activity");
  } finally {
    await readOnlyAgain(page);
  }
});

/** A registry plugin, from its name to Installed: the record read through the edge, the package built, its tools listed in the install room and the
 *  card tapped. The stub's registry names `version` as the plain one's latest first. */
async function installFromRegistry(page: Page, info: TestInfo, version: string, of = { name: REGISTRY_NAME, plugin: MEMORY, title: "Journey Memory" },
                                   paste?: { name: string; value: string }): Promise<void> {
  await removed(page, of.plugin);
  await publish(page, version);

  // What the name would install, before anything is: the record's package at its exact version, the floor tier, nothing searched.
  const preview = await page.request.get(`/api/v1/plugins/resolve?name=${encodeURIComponent(of.name)}`, { timeout: 120_000 });
  expect(preview.status(), await preview.text()).toBe(200);
  expect(await preview.json()).toMatchObject({ name: of.name, version, image: { kind: "npm", ref: `@modelcontextprotocol/server-memory@${version}` }, tier: "high" });

  await toItsCard(page, page.getByRole("heading", { level: 2, name: of.title }), "the registry install", async () => {
    const started = await page.request.post("/api/v1/plugins/install", { data: { source: `registry:${of.name}` }, headers: { Origin: origin() } });
    expect(started.status(), await started.text()).toBeLessThan(300);
    const { job } = (await started.json()) as { job: string };
    await page.goto(`/app/plugins/install/${job}`);
  });
  await expect(page.getByText("Install · waiting for you")).toBeVisible();
  await expect(page.getByText(`@modelcontextprotocol/server-memory@${version}`).first()).toBeVisible();
  await expect(page.getByRole("button", { name: /^Tools [1-9]\d* · \d+ ask first$/ })).toBeVisible();
  await shot(page, info, `1-card-${of.plugin}`);

  await openEverySection(page);
  const install = page.getByRole("button", { name: /^Install/ });
  // A token the vault does not hold is pasted on the card, and Install waits for it (`InstallCard.tsx`); it goes to the vault once the install is taken.
  if (paste) {
    await expect(install).toBeDisabled();
    await expect(page.getByRole("region", { name: "install card" })).toContainText("Paste the token.");
    const field = page.getByRole("textbox", { name: paste.name });
    await expect(field).toHaveAttribute("type", "password");
    await field.fill(paste.value);
  }
  await install.scrollIntoViewIfNeeded();
  await install.click();
  await expect(page.getByText("Its sandbox starts the first time a chat needs it.")).toBeVisible();
  if (paste) await expect(page.getByText("Its token is in the Vault.")).toBeVisible();
}

test("RS3 a connector installs by its registry name: the record is read through the edge, the package is built and its tools listed, the card is tapped and the connector is listed", async ({ page }, info) => {
  test.setTimeout(1_800_000);
  await signedIn(page);
  try {
    await installFromRegistry(page, info, FIRST);
    await shot(page, info, "2-installed");

    const listed = await page.request.get(`/api/v1/plugins/${MEMORY}`);
    expect(listed.status()).toBe(200);
    expect(await listed.json()).toMatchObject({ name: MEMORY, state: "installed", version: FIRST, source: `registry:${REGISTRY_NAME}`, tier: { computed: "high", in_force: "high" } });
    await page.goto("/app/plugins");
    const row = page.getByRole("list", { name: "connectors" }).getByRole("listitem").filter({ hasText: "Journey Memory" });
    await expect(row).toHaveCount(1);
    await expectOnScreen(page, row.getByRole("link", { name: "Journey Memory" }), "the Journey Memory row");
    await shot(page, info, "3-listed");
  } finally {
    await removed(page, MEMORY);
  }
});

test("RS4 an installed connector is updated to a new pin: the registry names the next version, the update is read, built and listed again, and the connector is at the new version", async ({ page }, info) => {
  test.setTimeout(2_400_000);
  await signedIn(page);
  try {
    await installFromRegistry(page, info, FIRST);

    await publish(page, SECOND);
    const started = await page.request.post(`/api/v1/plugins/${MEMORY}/update`, { headers: { Origin: origin() } });
    expect(started.status(), await started.text()).toBeLessThan(300);
    const { job } = (await started.json()) as { job: string };
    await page.goto(`/app/plugins/install/${job}`);

    // A new pin that grew nothing is written at once, with the sentence that says so; one that grew files a card for the owner to tap.
    const card = page.getByRole("region", { name: "install card" });
    const wrote = page.getByText(new RegExp(`^Updated ${MEMORY} from ${FIRST} to ${SECOND}`));
    const stopped = page.getByRole("alert");
    await expect(card.or(wrote).or(stopped)).toBeVisible({ timeout: 1_200_000 });
    expect(!(await stopped.count()) ? "" : await stopped.first().innerText(), "the update reached its end").toBe("");
    if (await card.isVisible()) {
      await shot(page, info, "1-update-card");
      await openEverySection(page);
      await page.getByRole("button", { name: /^Update/ }).click();
      await expect(page.getByText("Updated · its sandbox starts on the new pin on first use.")).toBeVisible();
    } else {
      await expectOnScreen(page, wrote, "the sentence that says what the update wrote");
    }
    await shot(page, info, "2-updated");

    const now = await page.request.get(`/api/v1/plugins/${MEMORY}`);
    expect(await now.json()).toMatchObject({ name: MEMORY, state: "installed", version: SECOND });
  } finally {
    await removed(page, MEMORY);
  }
});

test("RS5 a connector that holds a secret is used for the first time: the token is pasted on its card into the vault, the call asks, the room starts with the secret handed over on the live ticket and the answer comes back without it", async ({ page }, info) => {
  test.setTimeout(1_800_000);
  await signedIn(page);
  const token = `journey-secret-${info.project.name}-${Date.now()}-never-drawn`;
  const vaulted = { name: REGISTRY_VAULTED, plugin: VAULTED, title: "Journey Vaulted" };
  const forgotten = async () => {
    const gone = await page.request.delete(`/api/v1/vault/secret/${SECRET}`, { headers: { Origin: origin() } });
    expect([200, 404], `forgetting ${SECRET} answered HTTP ${gone.status()}`).toContain(gone.status());
  };
  await forgotten();
  try {
    await installFromRegistry(page, info, FIRST, vaulted, { name: SECRET, value: token });
    expect(await page.content(), "no page carries the value").not.toContain(token);

    // The card named the secret and took it: the vault holds it, and the plugin's page leads with it.
    const before = await page.request.get(`/api/v1/plugins/${VAULTED}`);
    expect((await before.json()).secrets).toMatchObject([{ name: SECRET, kind: "token", held: true }]);

    // The plugin's own door takes it again; the console relays it to hostd and keeps nothing.
    const typed = await page.request.post(`/api/v1/plugins/${VAULTED}/secrets`, { data: withOwnersPassword({ name: SECRET, value: token }), headers: { Origin: origin() } });
    expect(typed.status(), await typed.text()).toBe(200);
    expect(await typed.json()).toEqual({ name: SECRET, held: true });
    await page.goto(`/app/plugins/${VAULTED}`);
    // A plugin's one token is its "key" on the page (`Lead.tsx`), not the secret's file name.
    await expect(page.getByRole("list", { name: "account" })).toContainText(new RegExp(`^${vaulted.title} key.*Key saved$`));
    await shot(page, info, "2-held");

    // The first call: a high-tier plugin asks for every tool, and the card shows the one argument. (`read_graph`, which takes none, raises a card
    // that cannot be approved: the sentinel renders no action for a call with no arguments, so there is nothing to bind the tap to.) The tap
    // starts nothing new: the room started at the call, with the secret.
    await openChat(page);
    await ask(page, `mcp-call: mcp__${VAULTED}__search_nodes {"query":"kestrel"}`);
    await expect(page.getByTestId("approval-action").first()).toContainText("kestrel", { timeout: 300_000 });
    await expectOnScreen(page, page.getByTestId("approval-verbs"), "the card's verb row");
    await shot(page, info, "3-card");
    await page.getByTestId("approval-verbs").getByRole("button", { name: "Allow once Y", exact: true }).click();
    await expect(ANSWER(page)).toContainText("entities", { timeout: 180_000 });
    await expect(page.getByTestId("receipt-stayed").last()).toContainText(VAULTED);
    expect(await page.content(), "no page carries the value").not.toContain(token);
    await shot(page, info, "4-answer");

    // A tool that takes no arguments, at Ask: the card says so, Allow is offered, and the tap is spent, so the call runs.
    await openChat(page);
    await ask(page, `mcp-call: mcp__${VAULTED}__read_graph`);
    await expect(page.getByTestId("approval-action").first()).toContainText("(no arguments)", { timeout: 300_000 });
    const allow = page.getByTestId("approval-verbs").getByRole("button", { name: "Allow once Y", exact: true });
    await expect(allow).toBeEnabled();
    await expectOnScreen(page, page.getByTestId("approval-verbs"), "the zero-argument card's verb row");
    await shot(page, info, "5-card-no-arguments");
    await allow.click();
    await expect(ANSWER(page)).toContainText("entities", { timeout: 180_000 });
    await expect(page.getByTestId("receipt-stayed").last()).toContainText(VAULTED);
    expect(await page.content(), "no page carries the value").not.toContain(token);
    await shot(page, info, "6-answer-no-arguments");

    const after = await page.request.get(`/api/v1/plugins/${VAULTED}`);
    expect((await after.json()).secrets).toMatchObject([{ name: SECRET, held: true }]);
    expect(await after.text(), "no answer carries the value").not.toContain(token);
  } finally {
    await removed(page, VAULTED);
    await forgotten();
  }
});
