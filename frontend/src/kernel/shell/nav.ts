/* Which surface a URL is inside, and which rail slot that lights. Pure, so the rail, the
 * back link and the tab bar cannot disagree about where you are.
 *
 * Longest path wins, because `/memory/note/9` must resolve to the view mounted at
 * `/memory` and not to the one mounted at `/`.
 *
 * ONE WALK, exported: "which view owns this URL" has a single implementation, so it cannot
 * be fixed in one place and not another.
 */
import { ADVANCED_SLOT, MORE_SLOTS, RAIL_SECTIONS, TAB_SLOTS, type SlotId } from "../../contract";
import type { SpaceRow } from "../../contract/wire";
import { sourceOf } from "../lib/dataSources";
import { spaceIcon } from "../lib/spaces";

import type { ViewDef } from "./routes";

/** The view a URL is inside — longest literal path wins. */
export function viewOf(pathname: string, views: ViewDef[]): ViewDef | undefined {
  let best: ViewDef | undefined;
  for (const view of views) {
    const hit = view.path === "/"
      ? pathname === "/"
      : pathname === view.path || pathname.startsWith(view.path + "/");
    if (hit && (!best || view.path.length > best.path.length)) best = view;
  }
  return best;
}

/** THE ROOM A URL IS DRAWN IN, when it is not the room its path says. A new space's card is the plugins' install page (one card, one tap, `/plugins/install/<job>`), and
 *  the space is what the owner is making: `?space` on that address puts it in Spaces, so that door is the lit one and the way back is Spaces, not "Add a plugin". The address
 *  the router mounts and the page reads is still the real one; only the rail, the tabs and the back link ask this. */
export function roomPath(pathname: string, search = ""): string {
  return /^\/plugins\/install\/[^/]+\/?$/.test(pathname) && new URLSearchParams(search).has("space")
    ? pathname.replace("/plugins/install/", "/spaces/new/") : pathname;
}

/** The DOOR a URL is inside — the row carrying `door: true` at the top of its parent
 *  chain, or undefined for a 404.
 *
 *  `slotOf` answers "which rail item lights" and this answers "whose room am I in"; they
 *  are the same walk and deliberately not the same return, because the rail needs an id it
 *  can compare and `Page` needs the row's own `tabs`. Sharing the walk is the point —
 *  three surfaces that must agree about where you are, asking one function. */
export function doorOf(pathname: string, views: ViewDef[]): ViewDef | undefined {
  let view = viewOf(pathname, views);
  for (let hops = 0; view && hops <= views.length; hops += 1) {
    if (view.door) return view;
    if (!view.parent) return undefined;
    const next: ViewDef | undefined = views.find((v) => v.id === view?.parent);
    if (!next || next === view) return undefined;
    view = next;
  }
  return undefined;
}

/** WHICH RAIL SLOT THIS URL LIGHTS, or `undefined` when it lights none.
 *
 *  **A route inside a door lights that door's slot and no other** (I1). `viewOf` already
 *  answers "which view owns this URL" with the longest-match `best` loop, so exactly one row
 *  enters the walk, and the walk returns the first `slot` it meets. TWO lit would need one
 *  view to name two slots, which the type forbids: `slot` is a single value. (The type does
 *  not forbid a row naming both a `slot` and a `parent`: this walk returns the slot and
 *  never reads the parent, though `doorOf` and the back link's `parentOf` do read it.) ZERO
 *  lit is a chain that reaches no `slot`, as when a row names neither a `slot` nor a
 *  `parent`: the walk ends on nothing, the rail lights nothing, and it stops answering
 *  "where am I". A URL that no view owns lights nothing either.
 *
 *  The chain is walked rather than assumed one deep: a view inside a room inside a door
 *  lights that door. A depth guard bounds it because a registry with a parent cycle would
 *  otherwise hang the rail rather than fail a test.
 *
 *  A view may name the slot it lights (`lights`) when that is not its own: Approvals is the one, and it lights Today. */
export function slotOf(pathname: string, views: ViewDef[]): SlotId | undefined {
  let view = viewOf(pathname, views);
  for (let hops = 0; view && hops <= views.length; hops += 1) {
    const lit = view.lights ?? view.slot;
    if (lit) return lit;
    if (!view.parent) return undefined;       // neither a slot nor a parent: lights nothing
    const next: ViewDef | undefined = views.find((v) => v.id === view?.parent);
    if (!next || next === view) return undefined;
    view = next;
  }
  return undefined;
}

/** A row of the rail: a view that is a door, or one installed space (`space`, with its `hue`), which the Spaces row draws under itself while a space is open. */
export type Door = Pick<ViewDef, "id" | "title" | "path" | "icon" | "badge" | "blurb" | "slot"> & { space?: boolean; hue?: string | null };

export const spaceDoor = (row: SpaceRow): Door => ({
  id: `space:${row.name}`, title: row.title, path: `/spaces/${encodeURIComponent(row.name)}`, icon: spaceIcon(row.icon),
  blurb: `${row.title}, a space`, slot: "spaces", space: true, hue: row.hue,
});

/** Whether this row is the one lit: a space by its own address (every space shares the `spaces` slot, so the slot cannot say which), a door by its slot. */
export const isLit = (door: Door, pathname: string, slot: SlotId | undefined): boolean =>
  door.space ? pathname === door.path || pathname.startsWith(`${door.path}/`) : slot === door.slot;

/** The view that IS a slot, as the one row a bar draws for it, or none while its data is still mock. It need not be a door of the rail: History is the slot `activity`, a tab of the phone's bar. */
const doorOfSlot = (views: ViewDef[], id: SlotId): Door[] => {
  const view = views.find((v) => v.slot === id && v.door) ?? views.find((v) => v.slot === id);
  return view && sourceOf(view.slot ?? "") !== "mock" ? [view] : [];
};

/** The doors the rail draws, in the contract's order, less the slots `hidden` names (`useHiddenDoors`). A door whose data is still mock is hidden
 *  rather than badged. Spaces is ONE door; the rail draws the installed spaces under it only while one is open. */
export function railDoors(views: ViewDef[], hidden: readonly SlotId[] = []): Door[] {
  return RAIL_SECTIONS.flatMap(({ slots }) => slots.flatMap((id) => (hidden.includes(id) ? [] : doorOfSlot(views, id))));
}

/** Advanced, which the rail pins at its foot under a rule. */
export const advancedDoor = (views: ViewDef[]): Door | undefined => doorOfSlot(views, ADVANCED_SLOT)[0];

/** What the phone's More holds: `MORE_SLOTS` in their order. A slot whose data is still mock is left out, as in the rail. */
export function moreDoors(views: ViewDef[]): Door[] {
  return MORE_SLOTS.flatMap((id) => doorOfSlot(views, id));
}

/** The phone's tab bar: `TAB_SLOTS` in their order, before More. A slot whose data is still mock is left out, as in the rail. */
export function tabDoors(views: ViewDef[]): Door[] {
  return TAB_SLOTS.flatMap((id) => doorOfSlot(views, id));
}

/** Whether this tab is the one lit. A tab is lit by its slot, as a rail door is, and also by the view that IS its slot where the rail lights another door instead: History is
 *  the Activity tab here and a page of Advanced in the rail, so the tab bar and the rail each say where you are in their own words. */
export const isTabLit = (door: Door, pathname: string, slot: SlotId | undefined, views: ViewDef[]): boolean =>
  isLit(door, pathname, slot) || viewOf(pathname, views)?.slot === door.slot;
