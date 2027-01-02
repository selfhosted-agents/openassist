/* The small vocabulary every view speaks. Colour comes from token names only: no hex value
 * belongs in this file. */
import { createContext, useContext, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router-dom";

import type { ViewMeta } from "../../contract/manifest";
import { num, since, when } from "../lib/format";
import { Icon, type IconName } from "./Icon";
import { ART_OF, ArtContext } from "./Illustration";
import { SubNav, type SubNavItem } from "./SubNav";

/* The kit's other pieces live in their own files and are re-exported here, so a screen
 * imports the whole kit from one place. */
export { Chip } from "./Chip";
export { Seg } from "./Seg";
export type { SegOption } from "./Seg";
export { Kbd } from "./Kbd";
export { TrayPanel, TrayGroup, TrayItem } from "./TrayPanel";

/* Which surface is on screen, so a primitive can ask without knowing what a view is. The shell
 * supplies the view, the door's tabs and the room's name; `Page` reads the tabs and the room.
 * Declared here, not in `shell/`, which would make this file import upward into the layer
 * that imports it. A `Page` outside the routed outlet has no view, so every field may be
 * undefined. */
type ViewCtxValue = {
  view?: ViewMeta; tabs?: SubNavItem[]; room?: string;
};
const ViewCtx = createContext<ViewCtxValue>({});

/** The shell's half: `shell/App.tsx` wraps the routed outlet in this with the view, tabs and
 *  room it has resolved. The rail and the back link walk `viewOf` for themselves; `Page` reads
 *  the tabs and the room from here. */
export function ViewProvider({ view, tabs, room, children }:
    ViewCtxValue & { children: ReactNode }) {
  /* The tab bar is the door's and `Page` renders it for every route inside the door, except
     where `tabs` is `false`. The shell resolves it because `kernel/` may not import a surface. */
  return (
    <ViewCtx.Provider value={{ view, tabs, room }}>
      <ArtContext.Provider value={ART_OF[view?.id ?? ""] ?? "door"}>{children}</ArtContext.Provider>
    </ViewCtx.Provider>
  );
}


/** The small label that sits above a title, in the page's sans. */
function Eyebrow({ icon, children }: { icon?: IconName; children: ReactNode }) {
  return (
    <div className="flex items-center gap-1.5 text-meta font-semibold text-fg-dim">
      {icon ? <Icon name={icon} size={12} /> : null}
      {children}
    </div>
  );
}

/** The tile carries the hue (a translucent fill and border mixed from the tone's token); the
 *  glyph stays `currentColor`. */
const TILE_TONES: Record<Tone, string> = {
  neutral: "bg-surface-2 border-line text-fg-dim",
  signal: "bg-signal/12 border-signal/30 text-signal",
  here: "bg-here/12 border-here/30 text-here",
  sent: "bg-sent/12 border-sent/30 text-sent",
  stop: "bg-stop/12 border-stop/30 text-stop",
};

const TILE_SIZE = {
  sm: { box: "w-8 h-8 rounded-sm", icon: 16 },
  md: { box: "w-10 h-10 rounded-sm", icon: 18 },
  lg: { box: "w-12 h-12 rounded", icon: 22 },
} as const;

function IconTile({ name, tone = "neutral", size = "sm" }: {
  name: IconName; tone?: Tone; size?: keyof typeof TILE_SIZE;
}) {
  return (
    <span className={`inline-flex items-center justify-center shrink-0 border
                      ${TILE_SIZE[size].box} ${TILE_TONES[tone]}`}>
      <Icon name={name} size={TILE_SIZE[size].icon} />
    </span>
  );
}

function IconBadge({ name, tone = "neutral" }: { name: IconName; tone?: Tone }) {
  return <IconTile name={name} tone={tone} size="sm" />;
}

/* `--hue` feeds the glow formula in tokens.css, which falls back to transparent: a card with
   no tone draws no ring. `neutral` is absent on purpose: `var(--neutral)` names no token, so
   the composed shadow computes to invalid and CSS drops it silently. */
const HUE_OF: Partial<Record<Tone, string>> = {
  signal: "var(--signal)", here: "var(--here)", sent: "var(--sent)", stop: "var(--stop)",
};

function hueStyle(tone?: Tone): CSSProperties | undefined {
  const hue = tone ? HUE_OF[tone] : undefined;
  return hue ? ({ "--hue": hue } as CSSProperties) : undefined;
}

export function Page({ title, eyebrow, icon, subtitle, actions, voice, fill, band,
                       why, crumb, hero, tabs: tabsProp, display, lead, children }: {
  title: string;
  eyebrow?: string;
  icon?: IconName;
  subtitle?: ReactNode;
  actions?: ReactNode;

  /** "greeting" renders the h1 in the greeting type step, with its entrance animation. */
  voice?: "greeting";
  /** Fill the shell's scroll container so a child owns the scrolling, e.g. a transcript above
   *  a composer: the page scrolling would carry the composer off the bottom. */
  fill?: boolean;
  /** One slim fixed-height bar in place of the display-size block: the name, `why`, `crumb`,
   *  `actions` and `hero`. `subtitle`, `eyebrow`, `icon`, `voice` and `display` are all ignored
   *  in this mode, silently, so check this list before adopting it. */
  band?: boolean;
  /** One sentence: what a person comes to this screen to DO. Band mode only. */
  why?: string;
  /** Where you are. Band mode only, and never a link: the way up is `shell/BackLink`'s. */
  crumb?: ReactNode;
  /** The one measurement, and its unit. `["28:09", "wall"]`. Band mode only. */
  hero?: [string, string];
  /** `false` on a detail route inside a room: the door's tab bar is not this page's. Opt-in,
   *  never inferred from the route, because only the detail page's own component knows it is
   *  one. */
  tabs?: false;
  /** The editorial head in place of the standard one: a serif title with the subtitle under
   *  it. Opt-in, so the dense rooms keep the sans title. */
  display?: boolean;
  /** A mark before the title in the standard head, e.g. a plugin's avatar. Ignored in band mode. */
  lead?: ReactNode;
  children: ReactNode;
}) {
  const { tabs: roomTabs, room } = useContext(ViewCtx);
  const tabs = tabsProp === false ? undefined : roomTabs;
  /* `shrink-0` on the unfilled wrapper: the shell's scroll column is a flex column, and a wrapper
     that can shrink is clamped to the column's height, so a taller page overflows it and the
     column's bottom padding never joins the scroll. `grow` and not `min-h-full`: it fills what the
     crumb above it leaves and no more, where 100% of the column plus a crumb was a page taller than
     its column by the crumb, which took that much of the clearance for the phone's fixed tab bar. */
  if (band) {
    return (
      <div className={fill ? "flex-1 min-h-0 flex flex-col" : "grow shrink-0"}>
        {/* The band bleeds to the column's side edges (`room-bleed`), so it reads as the frame around the page and not as the first card on it. */}
        {/* Fixed at 52px and never wraps: the height must not depend on what one reading puts
            in it, or the tab bar below moves as you click between a room's tabs. Contents
            truncate instead. */}
        <header className={`shrink-0 room-bleed mb-4 py-2
                           h-[52px] border-b border-line bg-surface
                           flex items-center gap-3.5 flex-nowrap overflow-hidden`}>
          <div className="min-w-[5rem] nav:min-w-[7rem] shrink flex flex-col">
            {/* Full-strength ink at title size, so the name stays the name beside its purpose
                line. */}
            <h1 className="min-w-0 truncate text-title text-fg">{title}</h1>
            {why ? <p className="truncate text-meta text-fg-dimmer m-0">{why}</p> : null}
          </div>
          {/* The crumb is a fact about the reading that the frame does not carry (a
              conversation's name, a run's short id), not a path the rail and tab bar already
              show.

              When the bar is asked for more than it has, things yield by width in a fixed
              order, so the frame never moves: the crumb below `lg`, then the measurement
              below `md`. The title, its purpose line and the actions survive to the narrowest
              width, and the actions strip scrolls sideways when it overflows. */}
          {crumb ? (
            <span className="hidden lg:inline min-w-0 truncate text-ui text-fg-dimmer">
              {crumb}
            </span>
          ) : null}
          <span className="flex-1" />
          {actions ? (
            <div className="band-actions flex gap-2 items-center nav:shrink max-nav:shrink-0 max-nav:max-w-[75%]
                            min-w-0 overflow-x-auto whitespace-nowrap">
              {actions}
            </div>
          ) : null}
          {hero ? (
            /* `tnum`: a live figure that reflows the row as it updates reads as instability. */
            <div className="hidden md:flex shrink-0 items-baseline gap-2">
              <b className="tnum text-num font-medium text-fg">{hero[0]}</b>
              <span className="text-micro text-fg-dimmer">{hero[1]}</span>
            </div>
          ) : null}
        </header>
        {tabs?.length ? <SubNav items={tabs} label={`${room ?? "section"} views`} /> : null}
        {fill ? <div className="flex-1 min-h-0 flex flex-col">{children}</div> : children}
      </div>
    );
  }
  const titles = (
    <>
      {eyebrow ? <Eyebrow icon={icon}>{eyebrow}</Eyebrow> : null}
      {/* A page title is scanned, not read, so the default is sans at `text-greeting`, the
          prototype's large bold head (30px, 26px under the phone line); the serif is for
          `display` only. `voice="greeting"` adds `greet-in`, the entrance. */}
      {/* `[overflow-wrap:anywhere]`: a title can be one unbroken word (a task's name is a slug, `nightly_backup_check`), which wraps nowhere and would
          otherwise run under the actions beside it. */}
      <h1 className={display
        ? "font-serif text-[2.1875rem] leading-[1.1] font-semibold text-fg m-0 text-balance [overflow-wrap:anywhere]"
        : `${voice === "greeting" ? "greet-in " : ""}text-greeting ${voice === "greeting" ? "" : "max-nav:text-[1.625rem] "}text-fg ${eyebrow ? "mt-1.5" : "mt-0"} text-balance [overflow-wrap:anywhere]`}>{title}</h1>
      {subtitle ? (
        <p className={display
          ? "text-[0.8125rem] leading-[1.5] text-fg-dim mt-2 mb-0 max-w-[650px]"
          : "text-body text-fg-dimmer mt-1 max-w-[var(--measure-tight)]"}>{subtitle}</p>
      ) : null}
    </>
  );
  return (
    <div className={fill ? "flex-1 min-h-0 flex flex-col" : "grow shrink-0"}>
      <header className="shrink-0 flex items-start justify-between gap-4 flex-wrap mb-6">
        {/* The title block asks for a width of its own (`basis-64`), so a head whose actions do not fit beside it wraps them under it. At `flex-1` alone its basis was zero:
            the actions always fitted on the line, and on a 390 px phone a space's name was one letter a line beside two buttons. */}
        {lead ? <div className="flex min-w-0 flex-[1_1_16rem] items-center gap-4">{lead}<div className="min-w-0">{titles}</div></div> : <div className="min-w-0 flex-[1_1_16rem]">{titles}</div>}
        {actions ? (
          <div className="flex gap-2 items-center shrink-0 pt-1">
            {actions}
          </div>
        ) : null}
      </header>
      {tabs?.length ? <SubNav items={tabs} label={`${room ?? "section"} views`} /> : null}
      {fill ? <div className="flex-1 min-h-0 flex flex-col">{children}</div> : children}
    </div>
  );
}

export function Card({ title, eyebrow, icon, tone, subtitle, action, hint, full, children,
                       footer, id, testId, lift, strip, fill }: {
  title?: string;
  /** The kind-label above the title. */
  eyebrow?: string;
  icon?: IconName;
  tone?: Tone;
  subtitle?: string;
  /** Right-aligned in the header, e.g. "Open note ↗". */
  action?: ReactNode;
  hint?: string;
  /** Take the whole row (`grid-column: 1 / -1`) rather than one track. The only width a card
   *  may state, and it states a relationship to the cards beside it, not a number; everything
   *  else sizes itself from the grid's track. */
  full?: boolean;
  children: ReactNode;
  footer?: ReactNode;
  /** An anchor target. Set it on the card itself, not a wrapper: a wrapper div inside a grid
   *  loses the column. */
  id?: string;
  /** Becomes `data-testid`. Declared rather than spread: props are not forwarded, so a
   *  `data-testid` passed to a Card directly never renders, and TypeScript does not object. */
  testId?: string;
  /** Hover lift and glow, for cards that navigate. Explicit: `action` is a ReactNode, so only
   *  the caller knows whether the card goes somewhere. */
  lift?: boolean;
  /** A 3px top strip in the card's own hue. */
  strip?: boolean;
  /** Take the height the parent offers and let one child own the scrolling: `min-h-0` lets an
   *  overflowing child shrink instead of making the card taller than its parent. Pairs with
   *  `Page fill`, which supplies the height. */
  fill?: boolean;
}) {
  // Any of `eyebrow`, `icon`, `subtitle` or `action` gives the full header; `title` alone gives
  // the quiet uppercase label.
  const rich = Boolean(eyebrow || icon || subtitle || action);
  return (
    <section
      id={id}
      data-testid={testId}
      className={`card card-pad min-w-0 flex flex-col ${fill ? "flex-1 min-h-0" : ""}
                  ${lift ? "card-lift" : ""} ${strip ? "card-strip" : ""}`}
      style={{
        ...(full ? { gridColumn: "1 / -1" } : undefined),
        ...hueStyle(tone),
      }}
    >
      {rich ? (
        <header className="flex items-start justify-between gap-3 mb-4">
          <div className="flex gap-3 min-w-0">
            {icon ? <IconBadge name={icon} tone={tone} /> : null}
            <div className="min-w-0">
              {eyebrow ? <Eyebrow>{eyebrow}</Eyebrow> : null}
              {title ? <h2 className="text-lead font-semibold text-fg mt-1">{title}</h2> : null}
              {subtitle ? (
                <p className="text-meta text-fg-dim mt-1 max-w-[62ch]">{subtitle}</p>
              ) : null}
            </div>
          </div>
          {action ? <div className="shrink-0">{action}</div> : null}
        </header>
      ) : title ? (
        <h2 className="text-meta font-semibold text-fg-dim mb-4">{title}</h2>
      ) : null}
      {/* `min-h-0` is a no-op in a card with no height bound. A filling card's well is also a
          column, or a `flex-1` child asks a block element for a share of nothing. */}
      <div className={`min-w-0 flex-1 min-h-0 ${fill ? "flex flex-col" : ""}`}>{children}</div>
      {hint ? <p className="text-meta text-fg-dimmer mt-4">{hint}</p> : null}
      {footer ? <div className="mt-4 pt-4 border-t border-line">{footer}</div> : null}
    </section>
  );
}

/** The thin progress bar under an area or a job. The fill is `.bar-fill`, drawn with
 *  `transform: scaleX` (width would relayout every frame) and animated on data change only:
 *  a first render mounts already at its fraction, because a transition needs a previous value.
 *
 *  No denominator, no bar: a fraction of an unknown total is a made-up picture, so the caller
 *  gets the honest sentence instead. */
export function ProgressBar({ done, total, fraction, tone = "neutral", label, split, big }: {
  done?: number | null;
  total?: number | null;
  /** A precomputed 0..1 ratio, for when there is no count pair. */
  fraction?: number | null;
  tone?: Tone;
  /** The accessible name: what this measures. */
  label: string;
  /** Two fractions instead of one: what stayed on this machine fills from the left, what left
   *  it from the right. Takes the place of the count pair. */
  split?: [number, number];
  /** A taller bar, for a figure that is the point of its panel. */
  big?: boolean;
}) {
  const frac = split ? split[0] + split[1] : fraction ?? (total ? (done ?? 0) / total : null);
  if (frac === null || !Number.isFinite(frac)) {
    return <p className="text-meta text-fg-dim m-0">{num(done ?? 0)} so far — nothing to measure against yet</p>;
  }
  const clamped = Math.min(1, Math.max(0, frac));
  const fills: [Tone, number][] = split
    ? [["here", Math.min(1, Math.max(0, split[0]))], ["sent", Math.min(1, Math.max(0, split[1]))]]
    : [[tone, clamped]];
  return (
    <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100}
      aria-valuenow={Math.round(clamped * 100)} className={big ? "bar big" : "bar"}>
      {fills.map(([fillTone, part]) => (
        <div key={fillTone} className="bar-fill" data-tone={fillTone === "neutral" ? undefined : fillTone}
          style={{ transform: `scaleX(${part})` }} />
      ))}
    </div>
  );
}

/* THE CLOSED SET IS FOUR HUES AND THE QUIET ONE. Each carries exactly one meaning and nothing
   else may wear it:

     signal   an approval, or a job waiting on the owner's machine; nothing else is ever amber
     here     this stayed on your machine
     sent     this left your machine
     stop     refused, failed or expired
     neutral  everything else, which is most things

   Fine has no colour: on an instrument the quiet state is the common one, and colouring it
   spends the alphabet on nothing. A sixth key is a failed review. */
export type Tone = "neutral" | "signal" | "here" | "sent" | "stop";

/** The badge's look per tone. Separate from `BUTTON_TONES`: a badge carries the hue on its
 *  text and a 40% rule, a button on a full outline. */
const BADGE_TONES: Record<Tone, string> = {
  neutral: "badge badge-solid",
  signal: "badge badge-signal",
  here: "badge badge-here",
  sent: "badge badge-sent",
  stop: "badge badge-stop",
};

const BUTTON_TONES: Record<Tone, string> = {
  neutral: "border-line text-fg-dim",
  signal: "border-signal text-signal",
  here: "border-here text-here",
  sent: "border-sent text-sent",
  stop: "border-stop text-stop",
};

/** A badge: one fact about the thing beside it, in as few words as the fact allows. The hue
 *  sits on the text and on a rule mixed to 40% of that hue, defined once in `index.css` so call
 *  sites cannot choose their own opacities. The neutral tone is a quiet plate. */
export function Pill({ tone = "neutral", children, title, brand, outline }: {
  tone?: Tone; children: ReactNode; title?: string;
  /** The brand badge, for a label about the product's own vetting rather than a state. Not a
   *  fifth tone. */
  brand?: boolean;
  /** The neutral badge drawn as an outline rather than a quiet plate. */
  outline?: boolean;
}) {
  const cls = brand ? "badge badge-brand" : outline && tone === "neutral" ? "badge" : BADGE_TONES[tone];
  return (
    <span title={title} className={cls}>
      {children}
    </span>
  );
}

const XS = "inline-flex items-center justify-center gap-1 h-[1.375rem] px-[0.4375rem] max-nav:min-w-11 "
  + "rounded-[0.375rem] text-[0.6875rem] whitespace-nowrap";

export function Button({ tone = "neutral", onClick, disabled, children, type = "button",
                         title, label, selected, busy, busyLabel, primary, to, size, ghost, line }: {
  tone?: Tone; onClick?: () => void; disabled?: boolean; children: ReactNode;
  type?: "button" | "submit";
  /** A control that navigates renders as a link wearing the same plate. Navigation is a link,
   *  never a button (see `SubNav.tsx`): the back button, a copied URL and open-in-a-new-tab all
   *  stop working when a destination is a click handler. `onClick` is ignored when this is
   *  set: a control that both navigates and acts is two controls. */
  to?: string;
  /** The accessible name, when the visible text is not it: "+ Checklist" says nothing on its
   *  own to a screen reader. */
  label?: string;
  /** The sentence for a control whose consequence is not obvious from its label.
   *
   *  It is also the disabled reason: a disabled Button with no `title` logs a dev-time warning,
   *  because a dimmed control with no explanation leaves the reader guessing. A warning and not
   *  a type error, which would need a discriminated union at every call site that passes
   *  `disabled` through a variable. */
  title?: string;
  /** Which one is chosen, in a row of buttons that act as a segmented control. Drawn as a
   *  filled surface and full-strength ink, no hue, so it never competes with the one amber
   *  thing on the page. Sets `aria-pressed`: a state held only in a background is one a screen
   *  reader cannot report. */
  selected?: boolean;
  /** This control is doing the thing it was pressed for. The label swaps and the width is
   *  held: the resting label is rendered a second time, invisible and zero height, so the
   *  button's intrinsic width stays the wider of the two strings. A pixel `min-width` would
   *  need a measurement this component cannot take, and one taken in a layout effect would
   *  flash. Disables the button and sets `aria-busy`. */
  busy?: boolean;
  /** What it says while busy. Defaults to the resting label with an ellipsis. */
  busyLabel?: ReactNode;
  /** The one control on the screen that commits: Send, Approve, Apply. Filled in the action
   *  colour (`--brand`, the prototype's accent: a brand role, not one of the four hues, so
   *  emphasis does not spend a meaning), 36px rather than 32 at the default size. At most one
   *  per region. */
  primary?: boolean;
  /** The prototype's line button: a plate on the surface with a full outline and full-strength ink, the second action of a page head beside the primary
   *  one (Customize beside New chat). Not xs. */
  line?: boolean;
  /** `xs`: a row's own control, 22px high, set on the surface rather than on the ground. `lg`: the prototype's large primary (44px, 15px type) for the one button that ends
   *  a form (Create space) and, with `line`, the quieter one beside it (Deny beside Allow); only with `primary` or `line`. */
  size?: "xs" | "lg";
  /** No plate until it is hovered, for the quiet half of a pair (Cancel beside Save). Only the
   *  xs size draws it. */
  ghost?: boolean;
}) {
  if (import.meta.env.DEV && disabled && !title) {
    console.warn("a disabled Button with no `title`: a control that is off and will not "
      + "say why is a reader guessing at what they did wrong", children);
  }
  const kind = size === "xs"
    ? primary ? "bg-brand text-brand-ink border-brand font-semibold hover:enabled:bg-brand-2 hover:enabled:border-brand-2"
      : ghost ? "border-transparent bg-transparent text-fg-dim font-semibold hover:enabled:bg-surface-2 hover:enabled:text-fg"
      : "bg-surface border-line-hi font-semibold text-fg hover:enabled:bg-surface-2"
    : primary ? `${size === "lg" ? "h-11 px-[1.375rem]" : "h-9 px-3.5"} bg-brand text-brand-ink border-brand font-semibold hover:enabled:bg-brand-2 hover:enabled:border-brand-2`
    : line ? `${size === "lg" ? "h-11 px-[1.375rem]" : "h-9 px-3.5"} bg-surface border-line-hi text-fg font-semibold hover:enabled:bg-surface-2`
    : `h-8 px-2.5 hover:enabled:bg-surface-2 ${
        selected ? "bg-surface-3 text-fg font-medium border-line-hi"
                 : `bg-transparent ${BUTTON_TONES[tone]}`}`;
  /* A phone's finger is 44px: the plate is as tall as one whatever its size, and an xs control keeps its look on a desktop. */
  const plate = `${size === "xs" ? `${XS} max-nav:px-3` : size === "lg" ? "text-lead rounded-m" : "text-ui rounded-sm"} max-nav:min-h-11 border cursor-pointer relative
                  disabled:opacity-40 disabled:cursor-default
                  active:enabled:scale-[0.98] ${kind}`;
  if (to) {
    return (
      <Link to={to} title={title} aria-label={label} data-primary={primary || undefined}
        className={`${plate} no-underline inline-flex items-center`}>
        {children}
      </Link>
    );
  }
  return (
    <button type={type} onClick={onClick} disabled={disabled || busy} title={title}
      aria-label={label} aria-pressed={selected} aria-busy={busy || undefined} data-primary={primary || undefined}
      className={plate}>
      {busy ? (
        <>
          {/* `invisible`, not `hidden` or `sr-only`: it must still take part in layout to hold the
              width. Zero height keeps it off the button's height. */}
          <span aria-hidden="true" className="invisible block h-0 overflow-hidden">
            {children}
          </span>
          {busyLabel ?? <>{children}…</>}
        </>
      ) : children}
    </button>
  );
}

/** A disclosure the accessibility tree can see: a real button with `aria-expanded`, never
 *  `<details>/<summary>`. Chromium exposes a `<summary>` with role `group`, so a native fold
 *  is unreachable to anything looking for a control by the role a disclosure has, such as a
 *  screen reader or a UI driver.
 *
 *  Children stay mounted and are hidden with the `hidden` attribute rather than conditionally
 *  rendered, so containment queries and in-page search over mounted text keep working.
 *
 *  Controlled when `open` is passed (the caller owns the state, and `onOpenChange` hears real
 *  clicks only: re-rendering a controlled Fold fires no event); uncontrolled otherwise. */
export function Fold({ label, ariaLabel, open, defaultOpen, onOpenChange, labelClassName,
                       className, testId, children }: {
  label: ReactNode;
  /** When the visible label is terse ("3 levers"), the name a listener needs. */
  ariaLabel?: string;
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Overrides the quiet house style. */
  labelClassName?: string;
  className?: string;
  testId?: string;
  children: ReactNode;
}) {
  const [own, setOwn] = useState(defaultOpen ?? false);
  const isOpen = open ?? own;
  return (
    <div className={className} data-fold="">
      <button type="button" aria-expanded={isOpen} aria-label={ariaLabel}
        data-testid={testId}
        onClick={() => {
          if (open === undefined) setOwn(!isOpen);
          onOpenChange?.(!isOpen);
        }}
        className={`cursor-pointer inline-flex items-baseline gap-1.5 max-nav:min-h-11 max-nav:items-center
                    ${labelClassName ?? "text-ui font-medium text-fg-dimmer hover:text-fg"}`}>
        {/* The caret: without it the label is the only affordance and reads as a sentence, not a
            control. */}
        <span aria-hidden="true" className="text-[0.9em]">{isOpen ? "▾" : "▸"}</span>
        {label}
      </button>
      <div hidden={!isOpen}>{children}</div>
    </div>
  );
}

/** The head of a group of rows that folds: its name, a few words on the right (what the group says of itself when it is shut, or that something in it failed, in red), and the chevron.
 *  A button, so the fold is a keyboard stop with its state in `aria-expanded`. The rows are the caller's to draw or leave out. */
export function GroupHeader({ label, meta, bad, open, onToggle }: { label: string; meta?: string; bad?: boolean; open: boolean; onToggle: () => void }) {
  return (
    <h2 className="m-0 mb-1.5">
      <button type="button" aria-expanded={open} onClick={onToggle}
        className="flex w-full cursor-pointer items-center gap-2 rounded-sm border-0 bg-transparent px-1 py-1.5 text-left text-lead font-semibold text-fg max-nav:min-h-11">
        {label}
        <span className="ml-auto inline-flex items-center gap-1.5 text-body font-normal text-fg-dimmer">
          {meta ? <span className={bad ? "font-semibold text-stop" : ""}>{meta}</span> : null}
          <Icon name="chevron-down" size={14} className={open ? "" : "-rotate-90"} />
        </span>
      </button>
    </h2>
  );
}

/** A line of words that is a control, made a 44px target on a phone and nothing taller to look at: the box is 44 high and its margins take the 12px above and below back, so the
 *  line around it keeps its height. A box that only a pseudo-element reached would still measure as the words. */
export const TAP = "max-nav:inline-flex max-nav:min-h-11 max-nav:items-center max-nav:-my-3";


export function Out({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="text-meta text-fg hover:underline underline-offset-2">
      {children}
    </Link>
  );
}

export function Mono({ children, dim, title }: { children: ReactNode; dim?: boolean; title?: string }) {
  return <span title={title} className={`font-mono text-xs tnum ${dim ? "text-fg-dimmer" : ""}`}>{children}</span>;
}

/** The wall-clock time, with how long ago in the tooltip.
 *
 *  `ms` is an absolute epoch time, never a duration. An activity item carries `age_ms` beside
 *  `since_ms`, which is the trap this signature closes. */
export function Stamp({ ms, dim = true }: { ms: number | null | undefined; dim?: boolean }) {
  if (!ms) return <Mono dim={dim}>—</Mono>;
  return <Mono dim={dim} title={`${since(Date.now() - ms)} ago`}>{when(ms)}</Mono>;
}
