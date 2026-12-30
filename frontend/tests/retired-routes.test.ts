/* The retirement table retires dead prefixes, never live doors.
 *
 *  Regression: `RETIRED` carried rows for `/skills` and `/library` while both were live doors,
 *  so a stray sub-path (`/skills/oops`) was redirected to an unrelated door instead of
 *  reaching `NotFound` like every other flat view — contradicting `App.tsx`'s own
 *  flat-route comment.
 */
import { describe, expect, it } from "vitest";

import { MOVED, REDIRECTS, RETIRED } from "../src/kernel/shell/routes";
import { VIEWS } from "../src/surfaces";

const livePaths = new Set(VIEWS.map((v) => v.path));

describe("the retirement table", () => {
  it("retires no live view: every retired prefix is absent from the registry", () => {
    const stale = RETIRED.filter(({ from }) => livePaths.has(from));
    expect(stale).toEqual([]);
  });

  it("sends the removed doors to the place that answers them", () => {
    const to = Object.fromEntries(RETIRED.map(({ from, to }) => [from, to]));
    expect(to["/usage"]).toBe("/activity/spends");
  });

  it("Connectors is the door Extensions was: /extensions retires to it, bar the sync's connector", () => {
    const to = Object.fromEntries(RETIRED.map(({ from, to }) => [from, to]));
    expect(livePaths.has("/plugins")).toBe(true);
    expect(livePaths.has("/extensions")).toBe(false);
    expect(to["/extensions"]).toBe("/plugins");
    // The sync's connector lives in Settings; the longer row wins for everything under it.
    expect(to["/extensions/connector"]).toBe("/settings/security");
  });

  it("/connectors and /skills land on Connectors, and /marketplace and /discover on its Marketplace tab", () => {
    const to = Object.fromEntries(RETIRED.map(({ from, to }) => [from, to]));
    expect(to["/connectors"]).toBe("/plugins");
    expect(to["/skills"]).toBe("/plugins");
    expect(to["/marketplace"]).toBe("/plugins/marketplace");
    expect(REDIRECTS["/discover"]).toBe("/plugins/marketplace");
  });

  it("the Settings panels that were deleted land where their question is answered", () => {
    expect(REDIRECTS["/settings/policy"]).toBe("/settings");
    expect(REDIRECTS["/settings/usage"]).toBe("/activity/spends");
  });

  it("/approvals and /vault are doors of their own, so nothing redirects them", () => {
    const to = Object.fromEntries(RETIRED.map(({ from, to }) => [from, to]));
    expect(livePaths.has("/approvals") && livePaths.has("/vault")).toBe(true);
    expect(Object.keys(REDIRECTS)).not.toContain("/approvals");
    expect(Object.keys(to)).not.toContain("/approvals");
    expect(Object.keys(to)).not.toContain("/vault");
  });

  it("/models is a door, so nothing redirects it; /settings/providers lands on it", () => {
    expect(livePaths.has("/models")).toBe(true);
    expect(Object.keys(REDIRECTS)).not.toContain("/models");
    expect(REDIRECTS["/settings/providers"]).toBe("/models");
  });

  it("Agents is no door: /agents and an agent's page move under Advanced's Agents page", () => {
    expect(livePaths.has("/agents")).toBe(false);
    expect(MOVED).toContainEqual({ from: "/agents", to: "/advanced/agents" });
    expect(RETIRED.map((r) => r.from)).not.toContain("/agents");
  });

  it("Activity is the one page for every log: the Vault's audit, the old Runs door and the old Audit address land on its tabs", () => {
    const to = Object.fromEntries(RETIRED.map(({ from, to }) => [from, to]));
    expect(REDIRECTS["/vault/audit"]).toBe("/activity/keys");
    expect(REDIRECTS["/audit"]).toBe("/activity/audit");
    expect(to["/runs"]).toBe("/activity/runs");
    expect(livePaths.has("/vault/audit"), "the Vault audit is no view of its own").toBe(false);
    expect(livePaths.has("/activity") && livePaths.has("/vault")).toBe(true);
  });

  it("the roster of agents is a section of How it works: /agents and an agent's page stay under /advanced/agents, whose bare address is the page's own redirect", () => {
    expect(livePaths.has("/security")).toBe(true);
    expect(MOVED).toContainEqual({ from: "/agents", to: "/advanced/agents" });
    expect(Object.keys(REDIRECTS)).not.toContain("/advanced/agents");
  });

  it("lands the three doors that were never built on Activity, where what they were for is read", () => {
    const to = Object.fromEntries(RETIRED.map(({ from, to }) => [from, to]));
    for (const gone of ["/documents", "/library", "/dashboard"]) {
      expect(livePaths.has(gone)).toBe(false);
      expect(to[gone]).toBe("/activity");
      expect(Object.keys(REDIRECTS)).not.toContain(gone);
    }
  });
});
