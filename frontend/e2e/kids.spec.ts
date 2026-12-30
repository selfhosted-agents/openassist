/* TH3, THE HELPERS UNDER AN ANSWER THAT STARTED OTHER WORK (`chat/Helpers.tsx`): one quiet line per helper, its name, where it stands and for
 * how long; the running one open on its detail with the model and the cost the run read holds, and Open full opening the conversation's Watch page. The conversation, its children and the subagent read are stubbed
 * because the stub model starts no background task; the shapes are the ones `GET /sessions/{id}`, `/sessions/{id}/children` and
 * `GET /runs/{id}/subagents` serve. */
import { expect, test } from "@playwright/test";
import { expectOnScreen, shot, signedIn } from "./helpers";

const T0 = Date.now() - 60_000;
const node = (over: Record<string, unknown>) => ({
  parent_trace_id: "t-kids", parent_span_id: "call-a", effort: "light", model: "stub-small", why: null, started: T0, ended: null,
  tokens_in: 120, tokens_out: 30, cost: 0.004, depth: 1, pending_card: null, escalated_from: null, ...over,
});
const STORED = {
  id: "kids-1", title: "Backup retention fix",
  messages: [
    { id: 1, seq: 0, role: "user", content: "Dry-run the prune on node1 and size VM 201's disks.", created_ms: T0, parent_id: null },
    { id: 2, seq: 1, role: "assistant", content: "Both tasks are going; I will report when they end.", created_ms: T0 + 4000, parent_id: 1,
      trace_id: "t-kids", status: "ok", took_ms: 4200,
      work: [{ kind: "tool_call", tool: "spawn", span_id: "call-a", parent_id: null, tokens_in: 0, tokens_out: 0, cache_read: 0, cost: 0,
               allowed: 1, status: "ok", latency_ms: 40, ts: T0 + 1500 }] },
  ],
};
const TREE = {
  root: node({ trace_id: "t-kids", parent_trace_id: null, parent_span_id: null, title: null, effort: null, depth: 0, status: "ok", ended: T0 + 4000 }),
  subagents: [
    node({ trace_id: "t-run", title: "Dry-run prune on node1", status: "running" }),
    node({ trace_id: "t-done", title: "Size VM 201 disks", status: "ok", ended: T0 + 5200, cost: 0.001 }),
  ],
  depth_max: 2,
};

const CHILDREN = {
  forks: [],
  tasks: [
    { trace_id: "t-run", title: "Dry-run prune on node1", status: "running", parent_trace_id: "t-kids", waiting: false, started: T0, ended: null, model: "stub-small", cost: 0.004 },
    { trace_id: "t-done", title: "Size VM 201 disks", status: "ok", parent_trace_id: "t-kids", waiting: false, started: T0, ended: T0 + 5200, model: "stub-small", cost: 0.001 },
  ],
};

test("TH3 the answer that started two helpers draws a line for each with where it stands, the running one open with its cost, and Open full opens the chat's Watch page", async ({ page }, info) => {
  await signedIn(page);
  await page.route(/\/api\/v1\/sessions\/kids-1\/children$/, (route) => route.fulfill({ json: CHILDREN }));
  await page.route(/\/api\/v1\/runs\/t-(run|done)\/(trace|stream)$/, (route) => route.fulfill({ status: 404, json: { error: "no_such_run", detail: "stub" } }));
  await page.route(/\/api\/v1\/sessions\/kids-1$/, (route) => route.fulfill({ json: STORED }));
  await page.route(/\/api\/v1\/runs\/t-kids\/subagents$/, (route) => route.fulfill({ json: TREE }));
  await page.goto("/app/chat/kids-1");

  const block = page.getByRole("region", { name: "Helpers" });
  await expectOnScreen(page, block, "the helpers block");
  const rows = block.getByTestId("helper");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0).getByTestId("helper-toggle")).toHaveText(/^Dry-run prune on node1 · Running( · |$)/);
  await expect(rows.nth(1).getByTestId("helper-toggle")).toHaveText("Size VM 201 disks · Done · 5.2s");
  // The running helper is open on its detail: the model and the cost the run read holds; the finished one is a line.
  await expect(rows.nth(0).getByTestId("helper-toggle")).toHaveAttribute("aria-expanded", "true");
  await expect(rows.nth(0).getByTestId("helper-detail")).toContainText("stub-small");
  await expect(rows.nth(0).getByTestId("helper-detail")).toContainText("$0.0040");
  await expect(rows.nth(1).getByTestId("helper-toggle")).toHaveAttribute("aria-expanded", "false");
  await expect(block, "no budget is drawn that the read does not hold").not.toContainText(/budget| of \$/);
  for (const theme of ["light", "dark"]) {
    await page.evaluate((t) => { document.documentElement.dataset.theme = t; }, theme);
    await shot(page, info, `1-${theme}`);
  }

  const watch = rows.nth(0).getByRole("link", { name: "Open full" });
  await expectOnScreen(page, watch, "Open full");
  await watch.click();
  await expect(page).toHaveURL(/\/app\/chat\/kids-1\/watch\/t-run$/);
  await expect(page.getByRole("heading", { name: "Watch" })).toBeVisible();
  const nodes = page.getByTestId("watch-node");
  await expect(nodes).toHaveCount(2);
  await expect(nodes.nth(0)).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("watch-detail")).toContainText("Dry-run prune on node1");
  await expect(page.getByTestId("watch-detail").getByRole("button", { name: "Stop" })).toBeVisible();
  await shot(page, info, "2-watch");
  await nodes.nth(1).click();
  await expect(page).toHaveURL(/\/app\/chat\/kids-1\/watch\/t-done$/);
  await expect(page.getByTestId("watch-detail")).toContainText("Finished");
  await page.reload();
  await expect(page.getByTestId("watch-detail")).toContainText("Size VM 201 disks");
});
