/* THE FIRST RUN ENDS ON A WORKING CHAT, on the stack as it is: no route is stubbed. The setup steps are opened on the model step (`?step=3`, which is also what
 * a reload keeps), the stub provider the stack enrolled (`deploy/ui_journeys.py`, the Custom row) is picked, the steps list its models, one test message is sent
 * and its reply drawn, and only then is that model the main chat model (`models.chain`, it first). The last step is the first chat: a question typed there opens a
 * chat that sends it, and the stub answers.
 *
 * The stack is shared, so the chain is read before and written back after, and the steps end as they found them (`setup.state` done). Its own file, so a change
 * to the first run is never a conflict in `journeys.spec.ts`. */
import { expect, test } from "@playwright/test";

import { answers, expectOnScreen, shot, signedIn, withOwnersPassword } from "./helpers";

const origin = () => new URL(process.env.UI_JOURNEYS_URL!).origin;
const PICK = "stub-small";

test("F1 the setup steps pick a model, test it, set it as the main chat model, and the last step's question gets an answer", async ({ page }, info) => {
  test.setTimeout(240_000);
  await signedIn(page);
  const read = await page.request.get("/api/v1/settings");
  expect(read.status()).toBe(200);
  const before = ((await read.json()) as { settings: { key: string; value: unknown }[] }).settings.find((s) => s.key === "models.chain")?.value;
  try {
    // A reload keeps the step: the address says which one.
    await page.goto("/app/welcome?step=3");
    await expect(page.getByRole("heading", { level: 1, name: "Choose a model" })).toBeVisible();
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: "Choose a model" })).toBeVisible();

    await page.getByRole("radio", { name: /^Custom OpenAI-compatible endpoint/ }).click();
    const model = page.getByRole("combobox", { name: "Model" });
    await expect(model).toBeVisible();
    await model.selectOption(PICK);
    await shot(page, info, "1-model");

    const test_ = page.getByRole("button", { name: "Send a test message" });
    await expectOnScreen(page, test_, "Send a test message");
    await test_.click();
    await expect(page.getByTestId("test-reply")).toContainText(`${PICK} answered`, { timeout: 90_000 });
    await shot(page, info, "2-answered");

    const settings = await (await page.request.get("/api/v1/settings")).json() as { settings: { key: string; value: unknown }[] };
    expect((settings.settings.find((s) => s.key === "models.chain")?.value as string[])[0]).toBe(`custom/${PICK}`);

    await page.getByRole("button", { name: "Continue", exact: true }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Connect something, or nothing" })).toBeVisible();
    /* The plugins step would start the kept use case's cards on this shared stack, so the address goes on to the last step instead: it reads the chain, not this page's memory. */
    await page.goto("/app/welcome?step=5");
    await expect(page.getByRole("heading", { level: 1, name: /^Ready/ })).toBeVisible();
    await shot(page, info, "3-ready");

    await page.getByRole("textbox", { name: "Your first question" }).fill("Say hello");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(page).toHaveURL(/\/app\/chat/);
    await expect(answers(page).first()).toBeVisible({ timeout: 90_000 });
    await shot(page, info, "4-first-answer");
  } finally {
    if (Array.isArray(before)) {
      const put = await page.request.put("/api/v1/settings", { data: withOwnersPassword({ values: { "models.chain": before, "setup.state": "done" } }), headers: { Origin: origin() } });
      expect(put.status(), await put.text()).toBe(200);
    }
  }
});
