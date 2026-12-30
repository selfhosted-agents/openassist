/* THE VAULT JOURNEY, at 1366x768 and 390x844 against the built UI on a live stack. It lives in a file of its own so a row that adds a
 * journey to `journeys.spec.ts` cannot collide with it. A token is added, replaced and forgotten from `/vault`; what is asserted is where the controls
 * are and what hostd holds (its state and version), never a value, which no answer or render may carry. */
import { expect, test } from "@playwright/test";
import { expectLit, expectOnScreen, shot, signedIn } from "./helpers";

test("V1 a token is added, replaced and forgotten from the Vault, and no value is ever drawn", async ({ page }, info) => {
  await signedIn(page);
  const name = `journey-token-${info.project.name.toLowerCase().replace(/[^a-z0-9]/g, "")}`;
  const FIRST = "journey-first-value-never-drawn";
  const SECOND = "journey-second-value-never-drawn";
  const held = async () => {
    const body = await (await page.request.get("/api/v1/vault")).json();
    return body.entries.find((e: { id: string }) => e.id === `secret:${name}`) as { state: string; version: number } | undefined;
  };

  await page.goto("/app/vault");
  await expect(page.getByRole("heading", { level: 1, name: "Vault" })).toBeVisible();
  // The Vault is a page of Settings (`surfaces/index.ts`): it lights that door.
  await expectLit(page, "Settings");
  const add = page.getByRole("button", { name: "Add secret" });
  await expectOnScreen(page, add, "Add secret");
  // The access log and its Verify now are Activity's Keys tab (`Vault.tsx`); the Vault says every use is recorded and links there.
  await expect(page.getByRole("link", { name: "See the key history" })).toHaveAttribute("href", /\/app\/activity\/keys$/);
  await expect(page.getByRole("button", { name: "Verify now" })).toHaveCount(0);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-vault-${theme}`);
  }

  // Add: a token under a name of its own (Type Token, For "Another name", `vault/Add.tsx`), typed once into a masked field.
  await add.click();
  const sheet = page.getByRole("dialog");
  await sheet.getByLabel("Type").selectOption({ label: "Token" });
  await sheet.getByLabel("For").selectOption({ label: "Another name" });
  await sheet.getByLabel("Name").fill(name);
  const secret = sheet.getByLabel("Value");
  await expect(secret).toHaveAttribute("type", "password");
  await secret.fill(FIRST);
  const store = sheet.getByRole("button", { name: "Add", exact: true });
  await expectOnScreen(page, store, "Add");
  await shot(page, info, "2-add");
  await store.click();
  await expect(sheet).toHaveCount(0);
  const row = page.getByRole("listitem").filter({ hasText: name });
  await expect(row).toBeVisible();
  const added = await held();
  expect(added?.state).toBe("held");
  expect(await page.content()).not.toContain(FIRST);

  // Replace: the same name with a new value; the version moves and the page says the value is not shown again.
  const replace = row.getByRole("button", { name: `Replace ${name}` });
  await expectOnScreen(page, replace, "Replace");
  await replace.click();
  await page.getByLabel(`New value for ${name}`).fill(SECOND);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText(`Stored ${name}. It is not shown again.`)).toBeVisible();
  await expect.poll(async () => (await held())?.version, "the replace is a new version in the vault").toBeGreaterThan(added!.version);
  expect(await page.content()).not.toContain(SECOND);
  await shot(page, info, "3-replaced");

  // Forget: it names what stops, asks, and then the vault no longer holds it.
  const forget = row.getByRole("button", { name: `Forget ${name}` });
  await expectOnScreen(page, forget, "Forget");
  await forget.click();
  await expect(page.getByText(/nothing stops working|may name it/)).toBeVisible();
  await shot(page, info, "4-forget");
  await page.getByRole("button", { name: `Forget ${name}` }).click();
  await expect(page.getByText(`Forgot ${name}.`)).toBeVisible();
  await expect(row).toHaveCount(0);
  expect((await held())?.state).toBe("revoked");
});
