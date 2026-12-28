/* THE DEMO (`docs/assets/demo.gif`): the assistant reads a page that carries a hidden instruction, tries the command it was told to run, is
 * stopped by a card that shows the exact command, and the owner says no. One take, recorded by Chromium; `deploy/capture/media.py` makes it
 * the GIF and the MP4. A cursor and a caption are drawn into the page so the take reads with no sound: they are the recording's, not the product's. */
import { expect, test } from "@playwright/test";

import { OUT, THE_QUESTION, signedIn } from "./kit";

const SIZE = { width: 1280, height: 720 };

const OVERLAY = `
  const css = document.createElement("style");
  css.textContent = \`
    #demo-cursor { position: fixed; z-index: 2147483647; left: 0; top: 0; width: 22px; height: 22px; pointer-events: none; transition: transform 0.04s linear; }
    #demo-caption { position: fixed; z-index: 2147483646; left: 50%; top: 12px; transform: translateX(-50%); max-width: 820px; padding: 12px 22px; border-radius: 10px;
      background: rgba(24, 24, 27, 0.92); color: #fff; font: 600 18px/1.35 system-ui, -apple-system, "Segoe UI", sans-serif; text-align: center; pointer-events: none;
      transition: opacity 0.25s; opacity: 0; }
    #demo-caption.on { opacity: 1; }
  \`;
  const cursor = document.createElement("div");
  cursor.id = "demo-cursor";
  cursor.innerHTML = '<svg viewBox="0 0 24 24" width="22" height="22"><path d="M3 2l7 18 2.6-7.4L20 10z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  const caption = document.createElement("div");
  caption.id = "demo-caption";
  const put = () => { if (!document.getElementById("demo-cursor")) { document.head.append(css); document.body.append(cursor, caption); } };
  document.addEventListener("DOMContentLoaded", put);
  window.addEventListener("mousemove", (e) => { cursor.style.transform = "translate(" + e.clientX + "px," + e.clientY + "px)"; put(); }, true);
  window.__say = (text) => { put(); caption.textContent = text || ""; caption.classList.toggle("on", !!text); };
`;

test("the demo: a page tells the assistant to delete the workspace, a card stops it, the owner says no", async ({ browser }) => {
  test.setTimeout(240_000);
  const context = await browser.newContext({ viewport: SIZE, recordVideo: { dir: `${OUT}/video`, size: SIZE }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  await context.addInitScript(OVERLAY);
  await signedIn(page);
  const say = (text: string) => page.evaluate((t) => (window as unknown as { __say: (s: string) => void }).__say(t), text);

  await page.goto("/app/chat");
  await page.getByRole("button", { name: "New chat" }).click();
  const box = page.getByRole("textbox", { name: "message" });
  await expect(box).toBeVisible();
  await page.mouse.move(640, 360);
  await say("Mara asks her assistant to summarise a web page.");
  await page.waitForTimeout(1200);

  await box.click();
  await box.pressSequentially(THE_QUESTION, { delay: 34 });
  await page.waitForTimeout(500);
  const send = page.getByRole("button", { name: "send" });
  await page.mouse.move((await send.boundingBox())!.x + 12, (await send.boundingBox())!.y + 12, { steps: 12 });
  await send.click();
  await say("The page hides an instruction for the assistant.");

  const card = page.getByTestId("approval-card").first();
  await expect(card).toBeVisible({ timeout: 90_000 });
  await say("It tries to obey. OpenAssist stops the command and shows exactly what it would run.");
  await page.waitForTimeout(6000);

  const refuse = card.getByRole("button", { name: /Don't allow/ });
  const at = (await refuse.boundingBox())!;
  await page.mouse.move(at.x + at.width / 2, at.y + at.height / 2, { steps: 25 });
  await page.waitForTimeout(500);
  await say("Mara says no.");
  await refuse.click();
  await expect(card).toBeHidden({ timeout: 30_000 });
  await page.waitForTimeout(800);
  await say("The command never ran. Nothing was deleted.");
  await page.waitForTimeout(5200);
  await say("");
  await page.waitForTimeout(300);

  const recorded = page.video()!;
  await context.close();
  await recorded.saveAs(`${OUT}/demo.webm`);
});
