/* The rail is seven plain pages: Today, Chat, Memory, Tasks, Spaces, Plugins and Settings, with Advanced pinned at the foot. One home per page: Memory is a door
 * of its own; Models and the Vault are pages of Settings; System view (the old Overview), Activity (every log in one page), the Map and Trace are Advanced's, and the agents are a section of How it works. Approvals is a page of Today and no door: it lights Today, carries Today's count and a way back
 * to Today. Agents is no door, its address lands on How it works. Today is drawn only while its data source is live. */
import { describe, expect, it } from "vitest";

import { ADVANCED_SLOT, LATER_SLOTS, MORE_SLOTS, RAIL_SECTIONS, TAB_SLOTS } from "../src/contract";
import { parentOf } from "../src/kernel/shell/BackLink";
import { advancedDoor, doorOf, isTabLit, moreDoors, railDoors, slotOf, tabDoors } from "../src/kernel/shell/nav";
import { VIEWS } from "../src/surfaces";

describe("the rail", () => {
  it("draws the seven doors, Today first, Memory after Chat, Advanced apart, and the installed spaces are not doors", () => {
    expect(railDoors(VIEWS).map((d) => d.title)).toEqual(["Today", "Chat", "Memory", "Tasks", "Spaces", "Connectors", "Settings"]);
    expect(railDoors(VIEWS, LATER_SLOTS).map((d) => d.title), "what a new owner sees (`rail-doors.test.tsx` says when)").toEqual(["Today", "Chat", "Memory", "Connectors", "Settings"]);
    expect(advancedDoor(VIEWS)?.title).toBe("Advanced");
    expect(RAIL_SECTIONS).toHaveLength(1);
  });

  it("registers every slot once; Approvals and Activity are the two slots with no door of the rail (the phone's tab bar names Activity), and the pages with no slot are each a page of one door", () => {
    const slots = VIEWS.filter((v) => v.slot).map((v) => v.slot);
    expect(new Set(slots).size).toBe(slots.length);
    expect(slots.filter((s) => !RAIL_SECTIONS.some((sec) => sec.slots.includes(s!)) && s !== ADVANCED_SLOT)).toEqual(["activity", "approvals"]);
    expect(VIEWS.some((v) => v.slot && (v.id === "agents" || v.title === "Agents")), "Agents has no door of the rail").toBe(false);
    const page = VIEWS.filter((v) => !v.door);
    expect(page.map((v) => [v.id, v.parent, v.lights]).sort()).toEqual([
      ["agents", "advanced", "advanced"], ["approvals", "today", "today"], ["brand", "settings", "settings"], ["grounds", "advanced", "advanced"], ["limits", "settings", "settings"], ["models", "settings", "settings"],
      ["overview", "advanced", "advanced"], ["runs", "advanced", "advanced"], ["security", "settings", "settings"], ["vault", "settings", "settings"], ["welcome", "today", "today"]]);
    expect(parentOf("/grounds", VIEWS)).toEqual({ to: "/advanced", label: "Advanced" });
    expect(parentOf("/overview", VIEWS), "System view is a page of Advanced, at its old address").toEqual({ to: "/advanced", label: "Advanced" });
    expect(parentOf("/activity", VIEWS)).toEqual({ to: "/advanced", label: "Advanced" });
    expect(VIEWS.find((v) => v.id === "runs")?.title, "the old History is Activity").toBe("Activity");
    expect(parentOf("/models", VIEWS)).toEqual({ to: "/settings", label: "Settings" });
    expect(parentOf("/vault", VIEWS)).toEqual({ to: "/settings", label: "Settings" });
    expect(parentOf("/approvals", VIEWS)).toEqual({ to: "/today", label: "Today" });
  });

  it("lights Today on every address of Approvals, Settings on its pages and Advanced on its pages", () => {
    expect(["/approvals", "/approvals/5"].map((p) => slotOf(p, VIEWS))).toEqual(["today", "today"]);
    expect(["/models", "/vault", "/security"].map((p) => slotOf(p, VIEWS))).toEqual(["settings", "settings", "settings"]);
    expect(["/memory", "/memory/held"].map((p) => slotOf(p, VIEWS)), "Memory is a door of its own").toEqual(["memory", "memory"]);
    expect(slotOf("/activity/keys", VIEWS), "the keys' record is a tab of Activity, so it lights Advanced and not Settings").toBe("advanced");
    expect(doorOf("/activity/keys", VIEWS)?.id, "and it is inside Advanced's room").toBe("advanced");
    expect(["/activity", "/activity/runs", "/activity/audit", "/activity/keys", "/grounds", "/overview", "/advanced"].map((p) => slotOf(p, VIEWS))).toEqual(
      ["advanced", "advanced", "advanced", "advanced", "advanced", "advanced", "advanced"]);
    expect(slotOf("/security", VIEWS), "How it works holds the agents and is a page of Settings").toBe("settings");
    expect(slotOf("/advanced/agents/session", VIEWS), "an agent's page lights Advanced").toBe("advanced");
    expect(slotOf("/advanced/agents", VIEWS), "the Agents page lights Advanced").toBe("advanced");
    expect(slotOf("/tasks", VIEWS)).toBe("tasks");
  });

  it("gives the phone four tabs and More: Today, Chat, Activity and Memory, with Tasks, Spaces, Connectors, Settings, Advanced and dark mode in More", () => {
    expect(TAB_SLOTS).toEqual(["today", "chat", "activity", "memory"]);
    expect(MORE_SLOTS).toEqual(["tasks", "spaces", "plugins", "settings", "advanced"]);
    expect(tabDoors(VIEWS).map((d) => d.title)).toEqual(["Today", "Chat", "Activity", "Memory"]);
    expect(moreDoors(VIEWS).map((d) => d.title)).toEqual(["Tasks", "Spaces", "Connectors", "Settings", "Advanced"]);
    // Nothing the phone can reach is in two places, and nothing is in neither: the rail's doors and Advanced are the tabs plus More.
    const rail = new Set([...RAIL_SECTIONS.flatMap((s) => s.slots), ADVANCED_SLOT]);
    expect([...rail].filter((s) => !TAB_SLOTS.includes(s) && !MORE_SLOTS.includes(s))).toEqual([]);
    expect(TAB_SLOTS.filter((s) => MORE_SLOTS.includes(s))).toEqual([]);
  });

  it("makes Activity the phone's tab and no door of the rail: the rail still lights Advanced there, and the tab lights where the rail does not", () => {
    const history = VIEWS.find((v) => v.id === "runs");
    expect(history?.slot, "the slot the tab bar names").toBe("activity");
    expect(history?.door, "no door of the rail").toBeUndefined();
    expect(railDoors(VIEWS).some((d) => d.slot === "activity")).toBe(false);
    expect(slotOf("/activity/keys", VIEWS)).toBe("advanced");
    const tab = tabDoors(VIEWS).find((d) => d.slot === "activity")!;
    const lit = (path: string) => isTabLit(tab, path, slotOf(path, VIEWS), VIEWS);
    expect(["/activity", "/activity/keys", "/activity/audit"].map(lit)).toEqual([true, true, true]);
    expect(["/advanced", "/overview", "/grounds", "/today", "/memory"].map(lit), "Advanced's other pages stay in More").toEqual([false, false, false, false, false]);
  });

  it("counts held calls on Today and nowhere else", () => {
    expect(VIEWS.filter((v) => v.badge).map((v) => [v.id, v.badge])).toEqual([["today", "approvals"]]);
  });

  it("renames Extensions to Connectors: the same door, at its own address", () => {
    const door = VIEWS.find((v) => v.slot === "plugins");
    expect(door?.path).toBe("/plugins");
    expect(door?.nested).toBe(true);
    expect(VIEWS.some((v) => v.path === "/extensions" || v.title === "Extensions")).toBe(false);
  });

});
