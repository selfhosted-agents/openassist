/* THE RAIL — the approved prototype's (v3): the brand, the doors (`RAIL_SECTIONS`; Tasks and Spaces once they are wanted, `doors.ts`), Advanced pinned at the
 * bottom under a rule, then a foot. One home per page: Memory, Models and the Vault are rows of Settings; Activity, the Map, Trace, Audit and Agents are cards of
 * Advanced. A phone has no rail: `PhoneBars` draws the same doors from the same `railDoors` list, so the two shapes cannot disagree about what a door is.
 *
 * ONE LIST, ONE LIT SLOT. `slotOf` walks the parent chain from the view that owns the URL to
 * the first row that names a slot, so a route lights one door at most (`nav.ts` states the
 * rule, I1). A door is a row, not a tile: the label is the only thing that survives a door
 * nobody designed.
 */
import { Fragment, useCallback, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import type { Spaces } from "../lib/spaces";
import { useNeedsYou } from "../lib/needsyou";
import { useStream } from "../lib/stream";
import { Icon } from "../ui/Icon";
import { SpaceTile } from "../ui/SpaceTile";
import { Brand } from "./Brand";
import { SentinelCard } from "./SentinelCard";
import { RailFoot } from "./RailFoot";
import { useHiddenDoors } from "./doors";
import { useHotkey } from "./hotkeys";
import { advancedDoor, isLit, railDoors, roomPath, slotOf, spaceDoor, type Door } from "./nav";
import type { ViewDef } from "./routes";

/** A count the owner is the blocker on, on `--signal`'s solid; never rendered at zero. A NUMBER,
 *  with `role="img"` and a label, so the door's accessible name becomes "Approvals 3 need you"
 *  rather than a bare digit appended to a place. `n` is `undefined` until the stream has read the count. When the count RISES from a
 *  number already read, the badge ticks once (motion budget entry 13, `.count-tick`: something new needs you); the first read, a fall
 *  and a count that stays do not. A new key restarts the one-shot animation. */
export function Badge({ n, className = "" }: { n: number | undefined; className?: string }) {
  const [seen, setSeen] = useState(n);
  const [ticks, setTicks] = useState(0);
  if (n !== seen) {
    setSeen(n);
    if (seen !== undefined && n !== undefined && n > seen) setTicks(ticks + 1);
  }
  return n ? (
    <span key={ticks} role="img" aria-label={`${n} need you`}
      className={`grid h-5 min-w-5 place-items-center rounded-pill bg-signal-solid px-1.5 text-eyebrow
                  font-bold tracking-normal text-on-signal ${ticks ? "count-tick" : ""} ${className}`}>
      {n}
    </span>
  ) : null;
}

/* One row of the rail, as the prototype's `.nav` draws it: lit is the page's surface with its rest shadow, and a quiet row takes the hover. */
const ROW = "flex items-center gap-2.5 rounded-in px-2.5 py-1.5 text-ui font-medium no-underline";
const rowTone = (lit: boolean): string =>
  (lit ? "bg-surface text-fg shadow-rest" : "text-fg-dim hover:bg-surface-3 hover:text-fg active:bg-surface-3");

/* What follows the Spaces row while a space is open: a read that failed, said whether the list holds rows from an earlier read or none, rather than drawing a list that
 * may be out of date as if it were current. */
function SpacesNote({ spaces }: { spaces: Spaces }) {
  if (!spaces.error) return null;
  return (
    <p role="alert" title={spaces.error} className="m-0 px-2.5 py-1.5 text-meta text-stop">
      {spaces.rows === null || spaces.rows.length === 0 ? "Spaces could not be read" : "Spaces could not be refreshed"}
    </p>
  );
}

/** One row. `Link`, NOT `NavLink`: a prefix match lights nothing for a page inside a door whose URL does not start with the door's path (the zero-lit half of I1). `slotOf` answers. */
function Row({ door, lit, count, small = false }: { door: Door; lit: boolean; count?: number; small?: boolean }) {
  return (
    <Link to={door.path} title={door.blurb} aria-current={lit ? "page" : undefined}
      className={`${ROW} ${rowTone(lit)} ${small ? "py-1 text-body" : ""}`}>
      {door.space ? <SpaceTile icon={door.icon ?? "spaces"} hue={door.hue} size="xs" />
        : door.icon ? <Icon name={door.icon} size={18} className={lit ? "text-brand" : ""} /> : null}
      <span className="min-w-0 truncate">{door.title}</span>
      <Badge n={count} className="ml-auto" />
    </Link>
  );
}

export function Rail({ views, spaces = { rows: null, error: null } }: { views: ViewDef[]; spaces?: Spaces }) {
  const { counts } = useStream();
  /* ONE NUMBER for "things need you", here, on the phone's tab, in the tab title and on Today (`lib/needsyou`). */
  const needs = useNeedsYou();
  const { pathname: here, search } = useLocation();
  const pathname = roomPath(here, search);
  const navigate = useNavigate();
  /* ⌘, is the binding every desktop application on this machine uses for Settings. */
  useHotkey("mod+,", "settings", useCallback(() => navigate("/settings"), [navigate]));
  const slot = slotOf(pathname, views);
  const hidden = useHiddenDoors(slot, spaces);
  const advanced = advancedDoor(views);
  const onSpaces = slot === "spaces";
  /* Inside one space the row for that space is the lit one, and the Spaces door above it is only where it sits (the prototype's `navsub`). */
  const inASpace = onSpaces && (spaces.rows ?? []).some((row) => isLit(spaceDoor(row), pathname, slot));

  return (
    <nav id="rail-nav" aria-label="mission control views"
      className="flex h-full w-[var(--rail-w)] shrink-0 flex-col gap-px overflow-y-auto border-r
                 border-line bg-rail pl-[calc(0.625rem+env(safe-area-inset-left))] pr-2.5 py-3.5 max-nav:hidden">
      <Brand className="px-2.5 pb-4 pt-1.5" />
      {railDoors(views, hidden).map((door) => (
        <Fragment key={door.id}>
          <Row door={door} lit={isLit(door, pathname, slot) && !(door.slot === "spaces" && inASpace)} count={door.badge === "approvals" ? needs : counts[door.badge ?? ""]} />
          {/* The installed spaces, one row each under Spaces while you are in them, as the prototype draws its `navsub`. */}
          {door.slot === "spaces" && onSpaces ? (
            <div className="pl-4.5">
              {(spaces.rows ?? []).map((row) => { const sub = spaceDoor(row); return <Row key={sub.id} door={sub} lit={isLit(sub, pathname, slot)} small />; })}
              <SpacesNote spaces={spaces} />
            </div>
          ) : null}
        </Fragment>
      ))}
      <SentinelCard />
      {/* ADVANCED, pinned to the foot under a rule: the one place for everything that looks under the hood. */}
      <div className="mt-auto border-t border-line pt-2.5">
        {advanced ? <Row door={advanced} lit={isLit(advanced, pathname, slot)} /> : null}
      </div>
      <RailFoot />
    </nav>
  );
}
