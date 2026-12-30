/* THE DRAFT CARD IN A REAL BROWSER at both viewports: a held mail tool is the email, with everyone it goes to on screen beside Approve,
 * edited through the amendment, held four seconds like any decide, and kept in the thread as a decided card; a tool that is Off says so. The
 * chat is fed through the routes it reads and writes, so what is asserted is what the card draws and what reaches the decide route. */
import { expect, test, type Page } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

/** A conversation held on a draft: the model asked to draft a reply (the card), and, before it, to post in a channel whose tool is Off (the
 *  guard refused it with the sentence the loop tells the model). Fed to the real chat through the routes it reads and writes. */
const DRAFT_TOOL = "mcp__google-workspace__draft_gmail_message";
const DRAFT_ARGS = { to: "marco@example.com", subject: "Re: Saturday meetup", cc: "dana@example.com", bcc: "alex.archive@example.com", reply_to: "alex@example.com",
  body: "Hey Marco,\n\nCount me in for Saturday. I'll bring the spare chairs so we can set up the games table.\n\nOne ask: do you have a folding table I could borrow for a couple of weeks?\n\nAlex" };
function draftCard() {
  const text = (v: unknown) => String(v);
  return { id: 61, trace_id: "t-draft", span_id: "call-draft", ns: "work", tool: DRAFT_TOOL, rule: "plugin-ask", reason: "an Ask tool holds for you",
    requested_at: Date.now() - 120_000, input_digest: "to marco@example.com", risk: "leaves-box", actionable: true, decided_at: null, decision: null,
    content_sha256: "d".repeat(64), preview_verified: true, kind: "plugin_tool", plugin: "google-workspace", session_id: "s-draft",
    scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null,
    preview: { kind: "tool_call", tool: DRAFT_TOOL, arguments: JSON.stringify(DRAFT_ARGS),
      action: `to: ${DRAFT_ARGS.to}\nto ${DRAFT_ARGS.to} — ${DRAFT_ARGS.subject}: ${text(DRAFT_ARGS.body)}\nbcc: ${DRAFT_ARGS.bcc}\ncc: ${DRAFT_ARGS.cc}\nreply_to: ${DRAFT_ARGS.reply_to}` } };
}

/** What the approvals reads answer: the cards waiting, an empty history, and no run that is denied and still paused (`state=paused`, which the chat
 *  reads to say a card the owner refused; a waiting card listed there would read as refused). */
function approvalsRead(url: string, waiting: unknown[]): unknown {
  const state = new URL(url).searchParams.get("state");
  if (state === "history") return { items: [], total: 0, limit: 100, cursor: null };
  return state === "paused" ? [] : waiting;
}

/** Scroll the email's box to its end, as the owner reading to the bottom does. */
async function readToTheEnd(page: Page): Promise<void> {
  await page.getByTestId("mail-box").evaluate((el) => { el.scrollTop = el.scrollHeight; });
}

test("M1 a held draft is the email: it is edited through the amendment, approved, and stays in the thread as a decided card; a tool that is Off says so", async ({ page }, info) => {
  await signedIn(page);
  let pending = [draftCard()];
  let resumed = false;
  const decisions: Record<string, unknown>[] = [];
  await page.route(/\/api\/v1\/sessions\/s-draft$/, (route) => {
    if (route.request().method() !== "GET") return route.continue();
    return route.fulfill({ json: { id: "s-draft", title: "Morning triage", messages: [
      { id: 1, seq: 1, role: "user", content: "Post the backup failure in #homelab, then draft the reply to Marco.", trace_id: "t-draft" },
      { id: 2, seq: 2, role: "assistant", content: resumed ? "Saved the draft to Gmail Drafts." : "Paused: waiting for your approval",
        status: resumed ? "ok" : "needs_approval", trace_id: "t-draft", parent_id: 1,
        work: [{ kind: "tool_call", tool: "mcp__discord__send_message", status: "denied", allowed: 0, span_id: "call-off", ts: Date.now() - 60_000,
                 says: "Denied by policy [plugin-tool-off]: mcp__discord__send_message is off: you switched it off. A tool that is off is refused whatever the agent was offered and whatever is tapped, until it is switched on again." },
               { kind: "tool_call", tool: DRAFT_TOOL, status: "needs_approval", span_id: "call-draft", ts: Date.now() - 30_000 }] }] } });
  });
  await page.route(/\/api\/v1\/approvals(\?.*)?$/, (route) => route.request().method() !== "GET" ? route.continue() : route.fulfill({ json: approvalsRead(route.request().url(), pending) }));
  await page.route(/\/api\/v1\/approvals\/61\/decide$/, (route) => {
    decisions.push(route.request().postDataJSON());
    pending = [];
    resumed = true;
    return route.fulfill({ json: { id: 61, decision: "approved", scope: "once", resumed: false, amended: true, status: "moot" } });
  });

  await page.goto("/app/chat/s-draft");
  const card = page.getByTestId("approval-card");
  await expect(card).toHaveCount(1);
  await expect(page.getByTestId("mail-to")).toHaveText("marco@example.com");
  await expect(page.getByTestId("mail-subject")).toHaveText("Re: Saturday meetup");
  await expect(page.getByTestId("mail-body")).toContainText("folding table");
  const verbs = page.getByTestId("approval-verbs");
  for (const name of ["Approve draft Y", "Edit", "Don't allow N"]) await expectOnScreen(page, verbs.getByRole("button", { name, exact: true }), `the "${name}" verb`);
  // EVERYONE IT GOES TO IS ON SCREEN WHERE THE OWNER TAPS: To, Cc, Bcc and Reply-to are rows under it, not a line past the body that the
  // verb bar covers, and on a phone they are inside the sheet beside Approve, uncovered.
  for (const id of ["mail-to", "mail-cc", "mail-bcc", "mail-reply-to", "mail-subject"]) await expectOnScreen(page, page.getByTestId(id), id);
  await expect(page.getByTestId("mail-cc")).toHaveText("dana@example.com");
  await expect(page.getByTestId("mail-bcc")).toHaveText("alex.archive@example.com");
  await expect(page.getByTestId("mail-extra")).toHaveCount(0);
  // The Off note names the switch and links the plugin where it is changed.
  const note = page.getByTestId("off-note");
  await note.scrollIntoViewIfNeeded();
  await expect(note).toContainText("discord's send_message is set to Off");
  await expect(note.getByRole("link", { name: "Change in discord" })).toHaveAttribute("href", /\/plugins\/discord\?tools#plugin-tools$/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), "the card does not widen the page").toBe(true);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-held-${theme}`);
  }
  if (info.project.name === "desktop") {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
      await shot(page, info, `1-held-1280-${theme}`);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
  }

  // Edit: the body opens in a field, and with it open no key decides the card behind it.
  await verbs.getByRole("button", { name: "Edit", exact: true }).click();
  const field = page.getByRole("textbox", { name: "Email body" });
  await expect(field).toBeFocused();
  await expectOnScreen(page, page.getByRole("button", { name: "Save and approve" }), "Save and approve");
  await page.getByRole("button", { name: "Cancel" }).focus();
  for (const k of ["y", "n", "a", "d"]) await page.keyboard.press(k);
  await page.waitForTimeout(300);
  expect(decisions, "no key decides behind an open editor").toEqual([]);
  // SAVING SENDS THE WHOLE CALL, so the box (To to the body, the editor inside it) has to have been read to its end first.
  await readToTheEnd(page);
  await field.fill("Count me in for Saturday. I'll bring the spare chairs. Do you have a folding table to lend?\n\nAlex");
  // THE FIELD SCROLLS ON ITS OWN, and on a phone the owner's own three paragraphs wrap past its rows: Save waits for the field's end too, as the owner reading back what they wrote reaches it.
  await field.evaluate((el) => { el.scrollTop = el.scrollHeight; });
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `2-editing-${theme}`);
  }
  await page.getByRole("button", { name: "Save and approve" }).click();
  // HELD, NOT SENT: the edit is captured at the tap and goes after the hold, with the sha the owner saw.
  await expect(page.getByTestId("undo-toast")).toBeVisible();
  expect(decisions, "an edited approve is held, not posted at the tap").toEqual([]);
  await expect.poll(() => decisions.length, { timeout: 15_000 }).toBe(1);
  expect(decisions[0]).toEqual({ decision: "approve", scope: "once", content_sha256: "d".repeat(64),
    amended_input: { ...DRAFT_ARGS, body: "Count me in for Saturday. I'll bring the spare chairs. Do you have a folding table to lend?\n\nAlex" } });

  // The card leaves the sheet and stays in the thread, decided, with the words that were approved.
  await expect(card).toHaveCount(0);
  const decided = page.getByTestId("mail-decided");
  await expect(decided).toContainText("Edited and approved");
  await expect(decided.getByTestId("mail-cc")).toHaveText("dana@example.com");
  await expect(decided.getByTestId("mail-bcc")).toHaveText("alex.archive@example.com");
  // Nothing is amber once nothing waits: the resumed run's own message replaces the paused one.
  await expect(page.getByText("Paused: waiting for your approval")).toHaveCount(0);
  await expect(decided.getByTestId("mail-body")).toContainText("Do you have a folding table to lend?");
  await decided.scrollIntoViewIfNeeded();
  await expectOnScreen(page, decided.getByTestId("mail-to"), "the decided card's To");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `3-decided-${theme}`);
  }
});


/* THE EMAIL'S BOX, MEASURED BY THE BROWSER THAT DRAWS IT. `tests/mail-card-box.test.tsx` hands the box its metrics by hand; here nothing
 * is set. A box that did not really overflow would leave the gate open silently, since a box that does not overflow counts as read. Three sizes: a desktop, a phone
 * standing up and a phone on its side, where the sheet (55vh) is shortest and the card scrolls in it. */
const SEND_TOOL = "mcp__google-workspace__send_gmail_message";
const SIZES = [{ name: "desktop", width: 1366, height: 768 }, { name: "phone", width: 390, height: 844 }, { name: "landscape phone", width: 844, height: 390 }];

function holdMail(page: Page, args: Record<string, unknown>) {
  const text = (v: unknown) => (Array.isArray(v) ? v.join(", ") : String(v));
  const card = { id: 62, trace_id: "t-mailbox", span_id: "call-mailbox", ns: "work", tool: SEND_TOOL, rule: "plugin-ask", reason: "send-direction tools ask first",
    requested_at: Date.now() - 60_000, input_digest: `to ${args.to}`, risk: "leaves-box", actionable: true, decided_at: null, decision: null,
    content_sha256: "e".repeat(64), preview_verified: true, kind: "plugin_tool", plugin: "google-workspace", session_id: "s-mailbox",
    scopes: ["once", "run", "always"], run_title: null, parent_trace_id: null,
    preview: { kind: "tool_call", tool: SEND_TOOL, arguments: JSON.stringify(args), action: `to: ${text(args.to)}\nto ${text(args.to)} — ${text(args.subject)}: ${text(args.body)}` } };
  return Promise.all([
    // The stream the page listens on answers (and says nothing), so no "this tab stopped updating" banner takes room from the thread in a short window.
    page.route(/\/events\/stream/, (route) => route.fulfill({ status: 200, contentType: "text/event-stream", body: ": open\n\n" })),
    page.route(/\/api\/v1\/sessions\/s-mailbox$/, (route) => route.request().method() !== "GET" ? route.continue() : route.fulfill({ json: { id: "s-mailbox", title: "Send the notes", messages: [
      { id: 1, seq: 1, role: "user", content: "Send Marco the notes.", trace_id: "t-mailbox" },
      { id: 2, seq: 2, role: "assistant", content: "Paused: waiting for your approval", status: "needs_approval", trace_id: "t-mailbox", parent_id: 1,
        work: [{ kind: "tool_call", tool: SEND_TOOL, status: "needs_approval", span_id: "call-mailbox", ts: Date.now() - 30_000 }] }] } })),
    page.route(/\/api\/v1\/approvals(\?.*)?$/, (route) => route.request().method() !== "GET" ? route.continue() : route.fulfill({ json: approvalsRead(route.request().url(), [card]) })),
  ]);
}

/** Whether `inner` lies wholly inside `outer`'s visible rectangle. */
const inside = (inner: { y: number; height: number }, outer: { y: number; height: number }) => inner.y >= outer.y - 0.5 && inner.y + inner.height <= outer.y + outer.height + 0.5;

const CC = Array.from({ length: 60 }, (_, i) => `person${String(i).padStart(2, "0")}@example.com`).join(", ");
const PADDED: [string, Record<string, unknown>, string][] = [
  ["a padded subject over a short body", { to: "marco@example.com", subject: "S".repeat(500), body: "See attached.", attachments: ["report.pdf"] }, "report.pdf"],
  ["a long cc over a bcc", { to: "marco@example.com", subject: "Notes", body: "See attached.", cc: CC, bcc: "hidden@example.com", attachments: ["report.pdf"] }, "hidden@example.com"],
];

for (const [what, args, hidden] of PADDED) {
  test(`M2 ${what}: the real box overflows, Send waits until its end, and the last row is clear of the verbs when Send enables`, { tag: "@desktop" }, async ({ page }, info) => {
    expect(info.project.name, "the three sizes are set inside the test").toBe("desktop");
    await signedIn(page);
    await holdMail(page, args);
    for (const size of SIZES) {
      await page.setViewportSize({ width: size.width, height: size.height });
      await page.goto("/app/chat/s-mailbox");
      const box = page.getByTestId("mail-box");
      const send = page.getByRole("button", { name: /^Send/ });
      await expect(box, `${size.name}: the email is drawn`).toBeVisible();
      expect(await box.evaluate((el) => el.scrollHeight > el.clientHeight), `${size.name}: the real box holds more than it shows`).toBe(true);
      await expect(page.getByTestId("approval-continues"), `${size.name}: the notice`).toBeVisible();
      await expect(box.getByTestId("approval-continues"), `${size.name}: the notice is outside the scroller`).toHaveCount(0);
      await expect(send, `${size.name}: Send waits`).toBeDisabled();
      const row = page.getByText(hidden, { exact: false }).first();
      const [boxRect, rowRect] = [await box.boundingBox(), await row.boundingBox()];
      expect(rowRect === null || !inside(rowRect, boxRect!), `${size.name}: ${hidden} starts below the fold of the box`).toBe(true);
      await shot(page, info, `m2-${size.name.replace(" ", "-")}-1-unread`);

      await readToTheEnd(page);
      // Where the sheet is too short for the whole card, the box is seen whole and Send reached only once the sheet itself is scrolled to its end.
      await page.getByTestId("approval-sheet").evaluate((el) => { el.scrollTop = el.scrollHeight; });
      await expect(send, `${size.name}: Send is reachable once the end has been reached`).toBeEnabled();
      // AT THE MOMENT SEND ENABLES nothing of the box may be under the verbs, or its last rows were never in view.
      const [boxNow, verbs, last] = [await box.boundingBox(), await page.getByTestId("approval-verbs").boundingBox(), await page.getByTestId("mail-body").boundingBox()];
      expect(boxNow!.y + boxNow!.height, `${size.name}: the box ends above the verbs (box ${JSON.stringify(boxNow)}, verbs ${JSON.stringify(verbs)})`).toBeLessThanOrEqual(verbs!.y + 0.5);
      expect(inside(last!, boxNow!), `${size.name}: the body, the last row, is inside the box`).toBe(true);
      await expectOnScreen(page, send, `${size.name}: Send`);
      await expect(row, `${size.name}: ${hidden} is in view at the end`).toBeVisible();
      await shot(page, info, `m2-${size.name.replace(" ", "-")}-2-read`);
    }
  });
}

test("M3 a short email draws no notice and Send is live where it fits; at every size, a phone on its side too, the box ends above the verbs and Send is on screen once the sheet is scrolled to it", { tag: "@desktop" }, async ({ page }, info) => {
  expect(info.project.name, "the three sizes are set inside the test").toBe("desktop");
  await signedIn(page);
  await holdMail(page, { to: "marco@example.com", subject: "Lunch", body: "Noon?" });
  for (const size of SIZES) {
    await page.setViewportSize({ width: size.width, height: size.height });
    await page.goto("/app/chat/s-mailbox");
    const [box, send] = [page.getByTestId("mail-box"), page.getByRole("button", { name: /^Send/ })];
    await expect(box).toBeVisible();
    const under = async () => { const [b, v] = [await box.boundingBox(), await page.getByTestId("approval-verbs").boundingBox()]; return b!.y + b!.height > v!.y + 1; };
    // THE FOOT IS A BAND UNDER THE BOX (`MailCard.tsx`): the verbs are drawn over nothing, so even on a phone on its side, where the sheet is about 215px, no row of the
    // box is ever under them. Three rows fit their box, so nothing is said and Send is live; where the sheet is too short for the card, its verbs are below the sheet's
    // fold, and scrolling the sheet brings Send on screen with the whole box still above it.
    expect(await box.evaluate((el) => el.scrollHeight > el.clientHeight + 1), `${size.name}: a short email fits its box`).toBe(false);
    await expect(page.getByTestId("approval-continues"), `${size.name}: no notice`).toHaveCount(0);
    expect(await under(), `${size.name}: nothing of the box is under the verbs`).toBe(false);
    await expect(send, `${size.name}: Send is live`).toBeEnabled();
    await page.getByTestId("approval-sheet").evaluate((el) => { el.scrollTop = el.scrollHeight; });
    await expectOnScreen(page, send, `${size.name}: Send`);
    expect(await under(), `${size.name}: nothing of the box is under the verbs with the sheet at its end`).toBe(false);
    await shot(page, info, `m3-${size.name.replace(" ", "-")}`);
  }
});
