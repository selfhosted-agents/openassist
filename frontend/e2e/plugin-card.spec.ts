/* THE INSTALL CARD'S SWITCHES AND THE PAGE AFTER THE TAP, in a real browser at both viewports: each tool has Allow, Ask and Off on the card, an Allow on a tool that sends waits
 * for the warning sheet, the tap carries the positions that were changed, and the install ends on a page with Open plugin and Try it in chat. The job, the card and the decide are
 * answered here (a real install pulls an image, which `install.spec.ts` drives); what is asserted is what is on screen, reachable, and what the tap sends. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const JOB = "9f3c2a4be1d84c5f8a7b6e0d1c2b3a49";
const ID = 4101;
const plugin = {
  name: "mail-bridge", version: "1.0.2", source: "checked:mail-bridge", publisher: "checked",
  image: { kind: "oci", ref: "mcp/mail-bridge", digest: `sha256:${"a".repeat(64)}` }, tier: "low", tier_reason: "checked list", inferred: [],
  hosts: ["api.example.test"], services: [], secrets: [], files: [], skills: [],
  tools: [
    { name: "search_mail", description: "Search the inbox.", direction: "read", default_posture: "allow", source: "checked list: read", legs: { private: true, untrusted: true, exfil: true } },
    { name: "send_mail", description: "Send a message.", direction: "send", default_posture: "ask", source: "server: unlabelled", legs: { private: true, untrusted: false, exfil: true } },
  ],
  can: ["reach api.example.test", "run in its own room"], cant: ["reach any other host"], spec_digest: "f".repeat(64),
};
const row = {
  id: ID, trace_id: `plugin-install:${JOB}`, span_id: "route-gate", ns: "maintenance", tool: "plugin", rule: "PLUGIN:install", requested_at: 1_700_000_000_000,
  input_digest: JSON.stringify({ job: JOB, plugin }), preview: { kind: "grant", tool: "plugin", derived: true, action: "Install connector mail-bridge 1.0.2", plugin, card_text: "Install mail-bridge 1.0.2?" },
  pending: true, actionable: true, decided_at: null, decision: null, content_sha256: "c".repeat(64), preview_verified: true,
};

test("PC1 the card's tools have switches, an Allow that sends waits for its warning, the tap carries what changed, and the install ends on a page that says where to go", async ({ page }, info) => {
  await signedIn(page);
  const taps: Record<string, unknown>[] = [];
  await page.route(new RegExp(`/api/v1/plugins/install/${JOB}$`), (route) => route.fulfill({ json: { state: "needs_accept", step: "card", card_id: ID } }));
  await page.route(new RegExp(`/api/v1/approvals/${ID}$`), (route) => route.fulfill({ json: row }));
  await page.route(new RegExp(`/api/v1/approvals/${ID}/decide$`), (route) => {
    taps.push(route.request().postDataJSON());
    return route.fulfill({ json: { id: ID, decision: "approved", resumed: false, status: "installed", connect: [], output: "mail-bridge is installed, each tool at the position you chose on its card. The sentinel has loaded it." } });
  });
  await page.goto(`/app/plugins/install/${JOB}`);
  await expect(page.getByRole("heading", { level: 2, name: "Mail Bridge" })).toBeVisible();

  const groupOf = (tool: string) => page.getByRole("radiogroup", { name: `${tool}: what happens when it is called` });
  // The card is a page that scrolls (hosts, secrets, folders, then the tools by what they do): the tools are below the fold of a phone, and the
  // second one below a 768px fold, until the owner scrolls to them.
  await groupOf("search_mail").scrollIntoViewIfNeeded();
  await expectOnScreen(page, groupOf("search_mail"), "the switch of search_mail");
  await groupOf("send_mail").scrollIntoViewIfNeeded();
  await expectOnScreen(page, groupOf("send_mail"), "the switch of send_mail");
  await groupOf("search_mail").getByRole("radio", { name: "Off" }).click();
  await expect(groupOf("search_mail").getByRole("radio", { name: "Off" })).toHaveAttribute("aria-checked", "true");

  // An Allow on a send is a warning first, and the tool stays at Ask until it is confirmed.
  await groupOf("send_mail").getByRole("radio", { name: "Allow" }).click();
  const sheet = page.getByRole("dialog", { name: "Allow send_mail without asking?" });
  await expect(sheet).toBeVisible();
  await expectOnScreen(page, sheet.getByRole("button", { name: "Allow send_mail without asking" }), "the Allow in the warning");
  await shot(page, info, "1-warning");
  await sheet.getByRole("button", { name: "Keep Ask" }).click();
  await expect(groupOf("send_mail").getByRole("radio", { name: "Ask" })).toHaveAttribute("aria-checked", "true");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `2-card-${theme}`);
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth), "the card scrolls sideways").toBe(false);

  const install = page.getByRole("button", { name: /^Install/ });
  await install.scrollIntoViewIfNeeded();
  await expectOnScreen(page, install, "Install");
  await install.click();
  await expect(page.getByRole("heading", { name: "Mail Bridge is installed" })).toBeVisible();
  expect(taps).toEqual([{ decision: "approve", content_sha256: "c".repeat(64), postures: { search_mail: { posture: "off" } } }]);
  await expectOnScreen(page, page.getByRole("link", { name: "Open connector" }), "Open connector");
  await expectOnScreen(page, page.getByRole("link", { name: "Try it in chat" }), "Try it in chat");
  await shot(page, info, "3-installed");
});
