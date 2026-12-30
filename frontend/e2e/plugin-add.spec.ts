/* ADD A PLUGIN, in a real browser at both viewports: the Marketplace is the one add page (the old `/plugins/add` lands on it), its filter and its
 * search are in the address, and a server the MCP registry search found or a package with its SHA-256 reaches `POST /plugins/install` as the
 * source text the console reads. The registry's search and the install route are answered here (a real install pulls an image, which
 * `install.spec.ts` and `real-stack.spec.ts` already drive); what is asserted is the source that is sent and the page it opens. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const SHA = "4a0b7e1d".repeat(8);
const SERVER = { name: "io.github.owner/server", source: "registry:io.github.owner/server", title: "Server", publisher: "owner on GitHub", description: "A server.",
  version: "1.0.0", repository: "", installable: true, status: "active", plugin: "owner-server", installed: false };

test("PA1 the Marketplace is the one add page: a server the registry search found and a package each start an install with the source they were typed as", async ({ page }, info) => {
  await signedIn(page);
  const sent: unknown[] = [];
  await page.route(/\/api\/v1\/plugins\/install(\/[^/]+)?$/, (route) => {
    if (route.request().method() === "POST") {
      sent.push(route.request().postDataJSON());
      return route.fulfill({ json: { job: "pa1" } });
    }
    return route.fulfill({ json: { state: "installing", step: "resolving" } });
  });
  await page.route(/\/api\/v1\/plugins\/registry\?/, (route) => route.fulfill({ json: { query: "server", more: false, servers: [SERVER] } }));

  await page.goto("/app/plugins/add");
  await expect(page).toHaveURL(/\/app\/plugins\/marketplace$/);
  const source = page.getByRole("group", { name: "Where connectors come from" });
  for (const name of ["All", "Checked list", "MCP registry", "Packages", "GitHub"]) await expectOnScreen(page, source.getByRole("button", { name, exact: true }), `the ${name} source`);
  await shot(page, info, "1-marketplace");

  // The registry: searched by name from the one box; the filter and the words are in the address, so a refresh lands on the same search.
  await source.getByRole("button", { name: "MCP registry", exact: true }).click();
  await page.getByRole("searchbox", { name: "Search connectors" }).fill("server");
  await expect(page).toHaveURL(/\/app\/plugins\/marketplace\?source=registry&q=server$/);
  await page.reload();
  const add = page.getByRole("button", { name: `Add ${SERVER.name}` });
  await expectOnScreen(page, add, "the server's Add");
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `2-registry-${theme}`);
  }
  await add.click();
  await expect(page).toHaveURL(/\/app\/plugins\/install\/pa1$/);
  expect(sent).toEqual([{ source: SERVER.source }]);

  // Package: nothing is sent until the address is https and the pin is 64 digits; the pin goes lower-cased after #sha256=.
  await page.goto("/app/plugins/marketplace?source=package");
  const check = page.getByRole("button", { name: "Check package" });
  await page.getByRole("textbox", { name: "Agent Plugin package URL" }).fill("https://example.test/toolkit-0.9.2.tgz");
  await page.getByRole("textbox", { name: "SHA-256" }).fill("4a0b");
  await expect(page.getByText("A SHA-256 is 64 hex digits.")).toBeVisible();
  await expect(check).toBeDisabled();
  await page.getByRole("textbox", { name: "SHA-256" }).fill(SHA.toUpperCase());
  await expectOnScreen(page, check, "Check package");
  await shot(page, info, "3-package");
  await check.click();
  await expect(page).toHaveURL(/\/app\/plugins\/install\/pa1$/);
  expect(sent[1]).toEqual({ source: `package:https://example.test/toolkit-0.9.2.tgz#sha256=${SHA}` });

  // The page does not run sideways at this width.
  await page.goto("/app/plugins/marketplace?source=package");
  const sideways = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);
  expect(sideways, "the Marketplace scrolls sideways").toBe(false);
});
