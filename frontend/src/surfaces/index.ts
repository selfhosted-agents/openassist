/* The registry. Adding a view is one file plus one row here: every branch the shell makes
 * about a view is a field on the row, so a surface registers itself in one place.
 *
 * THE DOORS — the doors `RAIL_SECTIONS` names are the rail (Today, Chat, Tasks, Spaces, Plugins, Settings) and Advanced, pinned at its foot. ONE HOME PER PAGE:
 * Memory, Models and the Vault are pages of Settings (they light it and go back to it); History, System view, the Map and Trace are pages of Advanced.
 * History is the one page for every log (tool calls, chats and runs, the full record, key use); the agents are a section of How it works, and `/agents` lands there (`routes.ts`).
 * Approvals is a page of Today, not a door: it lights Today, carries Today's count, and a way back to it.
 * Today is drawn only once its data source is live. A screen for a system that is
 * not running is not a door;
 * first-run setup is a server-rendered route (`core/surfaces/ui.py`), not a screen here.
 *
 * A door whose data source is not live (`kernel/lib/dataSources.ts`) is not drawn.
 *
 * AN ID IS WHAT THE MACHINERY CALLS A SURFACE (`parent`, the palette's `go:<id>`, the error
 * beacon), not what a person does: the memory room is `data` while its door says Memory,
 * and run-land is `runs` while its door says History.
 *
 * `nested` marks a door that owns sub-addresses (a conversation, a note, a filter of the
 * stream, a task); a stray path under a door that owns none is NotFound. */
import { lazy } from "react";

import type { ViewDef } from "../kernel/shell/routes";

import Chat from "./chat/Chat";

/* Chat is the landing and stays eager; the other doors are doors you CLICK, and a door
   you click can pay a skeleton flash for a smaller first paint (ADR-009's ceiling). The
   component NAME is preserved on each because the contract tests read this file with a
   regex and resolve the component from it. */
const Memory = lazy(() => import("./memory/Memory"));
const Tasks = lazy(() => import("./tasks/Tasks"));
const Activity = lazy(() => import("./activity/Activity"));
const Models = lazy(() => import("./models/Models"));
const Settings = lazy(() => import("./settings/Settings"));
const Today = lazy(() => import("./today/Today"));
const Overview = lazy(() => import("./overview/Overview"));
const Plugins = lazy(() => import("./plugins/Plugins"));
const Approvals = lazy(() => import("./approvals/Approvals"));
const Vault = lazy(() => import("./vault/Vault"));
const Spaces = lazy(() => import("./spaces/Spaces"));
const HowItWorks = lazy(() => import("./howitworks/HowItWorks"));
const BrandPage = lazy(() => import("./brand/Brand"));
const AdvancedPage = lazy(() => import("./advanced/Advanced"));
const AgentsPage = lazy(() => import("./advanced/AgentsPage"));
const Welcome = lazy(() => import("./welcome/Welcome"));
const Grounds = lazy(() => import("./grounds/Grounds"));
const Limits = lazy(() => import("./limits/Limits"));

const SHIPPED: ViewDef[] = [
  // System view, a page of Advanced: a live map of the real calls, the walls they pass and where they went. Today is your own day; this is what was done for it.
  // It keeps its address (`/overview`) so a bookmark still opens it; Advanced and ⌘K lead to it.
  { id: "overview", lights: "advanced", parent: "advanced", title: "System view", icon: "pulse",
    path: "/overview", order: 35, Component: Overview, doc: false,
    blurb: "what the assistant is doing right now, and what it is allowed to reach" },

  // The count on Today is the cards waiting: Approvals is its page, and the way to every card that is not in a thread.
  { id: "today", slot: "today", door: true, badge: "approvals", title: "Today", icon: "sun",
    path: "/today", order: 10, Component: Today, doc: false,
    blurb: "what needs you, what ran, the day and the spend" },

  { id: "chat", slot: "chat", door: true, title: "Chat", icon: "chat",
    path: "/chat", order: 10, nested: true, Component: Chat, doc: false,
    blurb: "ask it to do something, and watch it work",
    // The Chats pane beside the thread (`surfaces/chat/SessionRail.tsx`), which closes under
    // 1024px; there `/chat` draws the same list as the page and a conversation has a way back to it. A turn's trace and Watch are
    // drawn full width, as the prototype draws them (no pane on either).
    pane: { label: "Chats", list: "sessions", hideOn: ["^/chat/run(/|$)", "^/chat/[^/]+/(trace|watch)(/|$)"] },
  },

  { id: "data", slot: "memory", door: true, title: "Memory", icon: "memory",
    path: "/memory", order: 20, nested: true, Component: Memory, doc: false,
    blurb: "what it knows, and what the overnight tidy-up changed",
    // The page draws its own tabs, so these are hidden: declared so `parentOf` sees a view
    // of this room rather than a level below it, and the palette can jump to each one.
    tabs: [
      { id: "held", title: "Held", path: "/memory/held", hidden: true },
      { id: "changes", title: "Changes", path: "/memory/changes", hidden: true },
      { id: "read", title: "Read", path: "/memory/read", hidden: true },
      { id: "persona", title: "Persona", path: "/memory/persona", hidden: true },
      { id: "import", title: "Import", path: "/memory/import", hidden: true },
    ] },

  { id: "automation", slot: "tasks", door: true, title: "Tasks", icon: "tasks",
    path: "/tasks", order: 10, nested: true, Component: Tasks, doc: false,
    blurb: "what runs without you" },

  // Extensions' door, renamed: one kind of thing, a plugin, and the addresses under it are the install's.
  { id: "plugins", slot: "plugins", door: true, title: "Connectors", icon: "plugins",
    path: "/plugins", order: 10, nested: true, Component: Plugins, doc: false,
    blurb: "what each connector may reach, and what you let it do",
    // The page draws its own tab bar (Installed, Marketplace), so the tab is hidden: declared so the palette can jump to it.
    tabs: [{ id: "marketplace", title: "Marketplace", path: "/plugins/marketplace", hidden: true }],
    // An install's page draws its own way back (`InstallPage`, `kernel/shell/BackLink.tsx`): to the Marketplace for an add, to the plugin for an update.
  },

  // History, a page of Advanced: every log in one place. It keeps `/activity` so every old link still opens it; the logs are its first four tabs. It is the slot `activity`, the phone's
  // Activity tab (`TAB_SLOTS`), and no door of the rail: there it lights Advanced.
  { id: "runs", slot: "activity", lights: "advanced", parent: "advanced", title: "Activity", icon: "activity",
    path: "/activity", order: 20, nested: true, Component: Activity, doc: false,
    blurb: "every chat, tool call and use of a key, and what you allowed",
    // The readings of the calls are the page's own, so they draw no back link and the heading stays where it is between them
    // (`parentOf`); hidden because the page draws the segment itself, and declared so the palette can jump to each one.
    tabs: [
      { id: "runs", title: "Chats and runs", path: "/activity/runs", hidden: true, blurb: "every chat and task that ran, and what it cost" },
      { id: "asked", title: "Asked you", path: "/activity/asked", hidden: true },
      { id: "refused", title: "Refused or off", path: "/activity/refused", hidden: true },
      { id: "audit", title: "Full record", path: "/activity/audit", hidden: true, blurb: "the audit: every call told as a sentence, with a check that nothing was altered" },
      { id: "keys", title: "Keys", path: "/activity/keys", hidden: true, blurb: "the vault audit: every time a key was lent, replaced or forgotten" },
      { id: "permissions", title: "Permissions", path: "/activity/permissions", hidden: true },
      { id: "usage", title: "Usage", path: "/activity/usage", hidden: true },
      { id: "analyst", title: "Nightly check", path: "/activity/analyst", hidden: true, blurb: "the analyst's findings from last night's logs" },
    ] },

  // The model that answers and the keys behind it: a page of Settings, reached from the model picker's "Manage models…" and from Settings. The day's cap is on History's Usage tab.
  { id: "models", lights: "settings", parent: "settings", title: "Models", icon: "models",
    path: "/models", order: 20, Component: Models, doc: false,
    blurb: "who answers you, and with whose key" },

  { id: "settings", slot: "settings", door: true, title: "Settings", icon: "settings",
    path: "/settings", order: 10, nested: true, Component: Settings, doc: false,
    blurb: "the levers you go looking for on purpose" },

  // A page of Today: the count that says a card waits is on Today, Today's Needs you opens each card and says "All approvals", and
  // ⌘K and the phone's More list it. The card that decides a call is also in the thread it came from.
  { id: "approvals", slot: "approvals", lights: "today", parent: "today", title: "Approvals",
    icon: "approvals", path: "/approvals", order: 20, Component: Approvals, doc: false,
    blurb: "every card waiting on you, from any source, and the decisions already taken" },

  // The Map, a page of Advanced: the same facts as a picture, so it has no door of its own (`docs/specs/6-interface.md`). Advanced and ⌘K lead to it.
  { id: "grounds", lights: "advanced", parent: "advanced", title: "Map", icon: "grounds",
    path: "/grounds", order: 30, Component: Grounds, doc: false,
    blurb: "your spaces and connectors at a glance: what is running, where, and what waits at the gate" },

  // Pages of Settings: its Safety section leads to How it works and its Appearance section to Brand, a plugin's sandbox card says "How sandboxes work" there, and ⌘K lists both.
  // How it works also holds the agents (who works for you, and what each may touch): `/agents` and `/advanced/agents` land on it.
  { id: "security", lights: "settings", parent: "settings", title: "How it works", icon: "security",
    path: "/security", order: 20, Component: HowItWorks, doc: false,
    blurb: "the walls between the model and your things, who works for you, the sandboxes running now, and what was blocked" },
  { id: "limits", lights: "settings", parent: "settings", title: "Limits", icon: "sliders",
    path: "/limits", order: 25, Component: Limits, doc: false,
    blurb: "how long, how far and how much it may run, in plain words" },
  { id: "brand", lights: "settings", parent: "settings", title: "Brand", icon: "spark",
    path: "/brand", order: 30, Component: BrandPage, doc: false,
    blurb: "the marks that were weighed and the one that was chosen" },

  // The one door for everything that looks under the hood (the prototype's `#/advanced`): System view, Map, History, Trace and How it works, one card each.
  { id: "advanced", slot: "advanced", door: true, title: "Advanced", icon: "layers",
    path: "/advanced", order: 10, Component: AdvancedPage, doc: false,
    blurb: "for when you want to look under the hood" },

  // Advanced's Agents page: every agent at `/advanced/agents`, one at `/advanced/agents/<name>`; How it works draws the same roster as a section.
  { id: "agents", lights: "advanced", parent: "advanced", title: "Agents", icon: "bot",
    path: "/advanced/agents", order: 50, nested: true, Component: AgentsPage, doc: false,
    blurb: "who works for you, and what each may touch" },

  // First-run steps, drawn alone: `/` opens them on a stack nobody has set up (`kernel/shell/Home`), and Settings › Setup runs them again.
  { id: "welcome", lights: "today", parent: "today", title: "Welcome", icon: "spark",
    path: "/welcome", order: 40, Component: Welcome, doc: false, bare: true,
    blurb: "the first-run steps: how chatty it is, which model, which connectors" },

  // A page of Settings; its audit (every time a key was lent, replaced or forgotten) is History's Keys tab, `/activity/keys`, and `/vault/audit` lands there.
  { id: "vault", lights: "settings", parent: "settings", title: "Vault", icon: "key",
    path: "/vault", order: 20, nested: true, Component: Vault, doc: false,
    blurb: "every secret it holds, and what each one may do" },

  // The Spaces group of the rail: `/spaces` is the index of the spaces and the templates, `/spaces/new` asks for one, `/spaces/<name>` is one installed space (the rail draws a row for each, from `GET /spaces`).
  { id: "spaces", slot: "spaces", door: true, title: "Spaces", icon: "spaces",
    path: "/spaces", order: 10, nested: true, listed: true, levels: ["/new"], Component: Spaces, doc: false,
    blurb: "a part of your life, arranged from the connectors you have" },
];

export const VIEWS: ViewDef[] = [...SHIPPED];
