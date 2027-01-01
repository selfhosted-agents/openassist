/* THE PUBLISHED SURFACE. This package imports NOTHING outside `contract/` (not React, not `ui/`, not the kernel): whatever it imports
 * becomes part of the contract. `ViewMeta` is plain data here; `ViewDef = ViewMeta & { Component }` lives in `shell/routes.ts`.
 * `eslint.config.js` refuses an import out of `contract/`, and `tests/eslint-walls.test.ts` plants one to prove it.
 */

/** The revision keys the server pushes on the live stream (`core/reads/push.py`'s `revisions()`), in emission order: opaque strings,
 *  renamed only with the server's in the same change. The list mirrors what the server EMITS, consumed or not
 *  (`test_the_revision_kinds_agree`). */
export type LiveKind =
  | "events" | "runs" | "approvals" | "proposals" | "operations" | "schedule"
  | "ledger" | "sessions" | "memory" | "todos" | "bench" | "grants"
  | "activity";

export const LIVE_KINDS: readonly LiveKind[] = [
  "events", "runs", "approvals", "proposals", "operations", "schedule",
  "ledger", "sessions", "memory", "todos", "bench", "grants",
  "activity",
] as const;

/** A rail slot: a PLACE the owner opens on an ordinary day without being sent there. `approvals` is a slot with no door of the rail's own:
 *  its page lights Today (`ViewMeta.lights`), because the cards it holds are Today's "Needs you" and its count is on Today.
 *  A SLOT IS NOT A VIEW ID: `memory` is a slot; `data` is the view id that owns it. */
export type SlotId =
  | "today" | "chat" | "approvals" | "activity" | "spaces" | "plugins" | "models" | "vault"
  | "settings" | "memory" | "tasks" | "advanced";

/** The rail, in reading order: seven plain pages, five of them drawn from the first day (`LATER_SLOTS`), ONE HOME PER PAGE. Memory is a door of its own, after Chat; Models, Vault
 *  and the Setup group are pages of Settings;
 *  History, System view, the Map, Trace and Agents are pages of Advanced, which the rail pins at its foot (`ADVANCED_SLOT`). Approvals is not a door: Today's count,
 *  its Needs you list and ⌘K lead to it. */
export const RAIL_SECTIONS: readonly { label: string | null; slots: readonly SlotId[] }[] = [
  { label: null, slots: ["today", "chat", "memory", "tasks", "spaces", "plugins", "settings"] },
] as const;

/** The doors the rail leaves out until the owner has a task or a space, or has opened the page (`kernel/shell/doors.ts`). */
export const LATER_SLOTS: readonly SlotId[] = ["tasks", "spaces"] as const;

/** The door the rail pins at its foot, under a rule. */
export const ADVANCED_SLOT: SlotId = "advanced";

/** The phone's tab bar: these four, then More: Today (Needs you), Chat, Activity (History) and Memory (`docs/specs/phone.md`). `activity` is no door of the rail: History is a page
 *  of Advanced there, and its view carries the slot so the bar can name it. */
export const TAB_SLOTS: readonly SlotId[] = ["today", "chat", "activity", "memory"] as const;

/** What More holds: Tasks, Spaces, Plugins, Settings and Advanced, and the dark-mode switch the sheet draws itself. */
export const MORE_SLOTS: readonly SlotId[] = ["tasks", "spaces", "plugins", "settings", "advanced"] as const;

/** What the palette calls each group. */
export const SLOT_LABEL: Record<SlotId, string> = {
  today: "Today",
  chat: "Chat",
  approvals: "Approvals",
  activity: "Activity",
  spaces: "Spaces",
  plugins: "Connectors",
  models: "Models",
  vault: "Vault",
  settings: "Settings",
  memory: "Memory",
  tasks: "Tasks",
  advanced: "Advanced",
};

/** THE PLACEMENT RULE, as data: ask in order and stop at the first yes. The last question is
 *  the residue — if nothing above claims it, it is a default somebody must defend. */
export const PLACEMENT_RULE: readonly { ask: string; then: string }[] = [
  { ask: "Is it part of a turn?", then: "in the thread — steps, approvals, cost, stop" },
  { ask: "Is it something it knows?", then: "memory" },
  { ask: "Does it run without you?", then: "tasks" },
  { ask: "Is it a record of something that already happened?", then: "activity" },
  { ask: "Would you go looking for it on purpose?", then: "settings — if not, it is a default someone must defend" },
];
