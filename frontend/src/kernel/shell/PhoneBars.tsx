/* The phone's shape of the rail: a top bar (brand, search) and a bottom tab bar, both in
 * the content column's flow, of the doors `TAB_SLOTS` names (Today, Chat, Activity, Memory), with More holding the rest (`MORE_SLOTS`: Tasks, Spaces, Plugins, Settings and Advanced,
 * and the dark-mode switch). The tabs read `tabDoors` and More `moreDoors`, the two lists in the contract, so a slot moved between them moves here with no third list. Below
 * `nav` the rail is hidden and these are the nav. Both are drawn as the prototype draws them: 55 and 60 high, the page's colour at 86% and the surface's at 90% with the page blurred
 * behind, and nothing in either animates.
 */
import { Suspense, lazy, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import type { Spaces } from "../lib/spaces";
import { useNeedsYou } from "../lib/needsyou";
import { useStream } from "../lib/stream";
import { Icon } from "../ui/Icon";
import { Brand } from "./Brand";
import { togglePalette } from "./Palette";
import { Badge } from "./Rail";
import { isLit, isTabLit, moreDoors, roomPath, slotOf, tabDoors, type Door } from "./nav";
import type { ViewDef } from "./routes";

/* Radix rides this chunk (the lazy rule `ui/Sheet.tsx` states). */
const MoreSheet = lazy(() => import("./MoreSheet"));

/** The bar's buttons are the prototype's 34 to look at and 44 to touch: the button is a real 44px box, pulled in 5px on every side so the bar is still 55 high, with the
 *  hover fill drawn 34 square behind the glyph. A hit area that only a pseudo-element reached left the box itself at 34. */
const BAR_BTN = "relative isolate -m-[5px] grid h-11! w-11! place-items-center rounded-in text-fg-dim before:absolute before:inset-[5px] before:-z-10 before:rounded-in before:content-[''] "
  + "hover:bg-transparent! active:bg-transparent! hover:before:bg-surface-3 active:before:bg-surface-3";

export function TopBar() {
  return (
    <header className="hidden shrink-0 items-center gap-2.5 border-b border-line bg-[color-mix(in_srgb,var(--bg)_86%,transparent)] pb-2.5 pt-[calc(0.625rem+env(safe-area-inset-top))]
                       pl-[max(1rem,env(safe-area-inset-left))] pr-[max(1rem,env(safe-area-inset-right))] backdrop-blur-[16px] max-nav:flex">
      <Brand className="mr-auto max-nav:-my-2.5 max-nav:min-h-11" />
      <div id="tray-bar-mount" className="flex min-w-0 max-w-1/2" />
      <button type="button" onClick={togglePalette} aria-label="Search pages and commands"
        className={BAR_BTN}>
        <Icon name="search" size={18} />
      </button>
    </header>
  );
}

const TILE = "relative flex min-h-11 flex-col items-center justify-center gap-0.5 border-0 bg-transparent py-1 text-[10.5px] font-[550] no-underline";

export function TabBar({ views }: { views: ViewDef[]; spaces?: Spaces }) {
  const { counts } = useStream();
  const needs = useNeedsYou();
  const { pathname: here, search } = useLocation();
  const pathname = roomPath(here, search);
  const slot = slotOf(pathname, views);
  const [more, setMore] = useState(false);
  /* One tab for each slot of `TAB_SLOTS`; the rest wait in More. Spaces is one of them, the index of the spaces, so the bar is the same whether the list has answered or not. */
  const tabs = tabDoors(views);
  const rest = moreDoors(views);
  const tone = (lit: boolean) => (lit ? "text-brand" : "text-fg-dimmer");
  const tabLit = (door: Door) => isTabLit(door, pathname, slot, views);
  /* More is lit by what it holds, unless a tab claims the page: History is Advanced's in More and the Activity tab's here. */
  const inMore = !tabs.some(tabLit) && rest.some((door) => isLit(door, pathname, slot));
  return (
    <>
      <nav aria-label="tabs" data-tabbar=""
        className="hidden grid-flow-col auto-cols-fr border-t border-line bg-[color-mix(in_srgb,var(--surface)_90%,transparent)]
                   pl-[max(0.25rem,env(safe-area-inset-left))] pr-[max(0.25rem,env(safe-area-inset-right))] pt-1.5 pb-[calc(6px+env(safe-area-inset-bottom))] backdrop-blur-[20px] backdrop-saturate-[1.6]
                   max-nav:fixed max-nav:inset-x-0 max-nav:bottom-0 max-nav:z-30 max-nav:grid">
        {tabs.map((view) => (
          <Link key={view.id} to={view.path} aria-current={tabLit(view) ? "page" : undefined}
            className={`${TILE} ${tone(tabLit(view))}`}>
            <Icon name={view.icon ?? "spark"} size={22} />
            <span className="max-w-full truncate px-1">{view.title}</span>
            <Badge n={view.badge === "approvals" ? needs : counts[view.badge ?? ""]} className="absolute left-1/2 top-1 ml-1.5" />
          </Link>
        ))}
        <button type="button" onClick={() => setMore(true)} aria-haspopup="dialog"
          aria-current={inMore ? "page" : undefined} className={`${TILE} ${tone(inMore)}`}>
          <Icon name="more" size={22} />
          <span>More</span>
        </button>
      </nav>
      {more ? <Suspense fallback={null}><MoreSheet doors={rest} lit={(door) => isLit(door, pathname, slot)} onClose={() => setMore(false)} /></Suspense> : null}
    </>
  );
}
