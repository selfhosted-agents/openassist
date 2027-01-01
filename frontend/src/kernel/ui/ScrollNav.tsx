/* A row of tabs that may be wider than the screen: it scrolls sideways, brings the lit tab into view, and never shows a tab cut in half.
 *
 * A strip that only overflowed (`overflow-x-auto` with the scrollbar hidden, as the prototype's does) ran off a phone with the last tabs ("Persona", "Audit", "Appearance") out of
 * sight and nothing to say they were there; a fade over the edge then left "Pers" cut mid-word, which reads as a bug. The strip is still one line and still scrolls, so every tab can be
 * reached by a swipe or Tab, and now it shows WHOLE TABS ONLY: where more lies past an edge, a chevron stands at that edge (it steps to the next tab that is hidden) and a tab that does
 * not fit whole between the chevrons is drawn clear, not cut. A swipe comes to rest on a tab's edge (scroll snap), and the lit tab is brought into view before paint, never the one off
 * screen. Used by every page's tabs, so they read alike. */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "./Icon";

/** The room a chevron takes at an edge, in px: a tab shows only if it fits whole between the chevrons, and the lit tab is kept this far in. */
const REACH = 36;

/** What the chevrons are called to a screen reader and on hover. */
export const MORE_TABS = "More tabs";
export const EARLIER_TABS = "Earlier tabs";

/** The strip as every page's tabs draw it: one line under the head, a rule beneath, scrolling sideways. `overflow-y-hidden`, because a tab's own rule laps the strip's by a pixel
 *  and the strip would scroll down by it. */
export const STRIP = "mb-5 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line";

/** A chevron sits over the strip's edge and takes no room in it: its width and the strip's gap are given back (`-m`), so showing or hiding one never moves a tab. */
const CHEVRON = "z-10 grid w-9 shrink-0 cursor-pointer place-items-center self-stretch border-0 bg-transparent p-0 text-fg-dim hover:text-fg";

/** The tabs, not the chevrons. */
const tabsOf = (el: HTMLElement) => Array.from(el.children).filter((child): child is HTMLElement => child instanceof HTMLElement && !child.hasAttribute("data-more"));

/** Where the strip's visible part lies in the viewport, and how much of it the chevrons leave. */
function roomOf(el: HTMLElement, before: boolean, after: boolean) {
  const left = el.getBoundingClientRect().left + el.clientLeft;
  return { left, from: left + (before ? REACH : 0), to: left + el.clientWidth - (after ? REACH : 0) };
}

/** Scroll the strip until the lit tab is first after the left chevron, unless it already stands clear of both chevrons' room. */
function reveal(el: HTMLElement, on: HTMLElement) {
  const { left } = roomOf(el, false, false);
  const at = on.getBoundingClientRect();
  const x = at.left - left;
  if (x < REACH || at.right - left > el.clientWidth - REACH) el.scrollLeft = Math.max(0, el.scrollLeft + x - REACH);
}

export function ScrollNav({ label, className = STRIP, children }: { label: string; className?: string; children: ReactNode }) {
  const nav = useRef<HTMLElement>(null);
  const [cut, setCut] = useState({ before: false, after: false });
  /* Whether the lit tab was whole at the last look: a strip narrowed under it (a window turned, a sidebar opened) draws it clear and unclickable, and the lit one has not changed, so
     the effect below would not bring it back. */
  const litWhole = useRef(true);
  const measure = useCallback(() => {
    const el = nav.current;
    if (!el) return;
    const before = el.scrollLeft > 1, after = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
    setCut((was) => (was.before === before && was.after === after ? was : { before, after }));
    // A tab that does not fit whole between the chevrons is drawn clear (`data-cut-off`), so nothing is ever cut mid-word. Set on the element, not in state: every scroll frame asks.
    const { from, to } = roomOf(el, before, after);
    for (const tab of tabsOf(el)) {
      const at = tab.getBoundingClientRect();
      tab.toggleAttribute("data-cut-off", (before || after) && (at.left < from - 1 || at.right > to + 1));
    }
    litWhole.current = !el.querySelector("[aria-current][data-cut-off]");
  }, []);

  /* The lit tab comes into view whenever the lit one changes, before paint, so the strip never shows it cut and then jumps. It is put first after the left chevron, which is
     where a swipe would leave it too (scroll snap), so the browser has nothing to move it from. */
  const lit = useRef<string | null>(null);
  useLayoutEffect(() => {
    const el = nav.current;
    if (!el) return;
    const on = el.querySelector<HTMLElement>("[aria-current]");
    const now = on?.getAttribute("href") ?? null;
    if (on && now !== lit.current) reveal(el, on);
    lit.current = now;
    measure();
  });
  /* A RESIZE is not a scroll: the lit tab that was whole before it and is drawn clear after it is brought back, where a scroll the reader made away from it is left alone. */
  const resized = useCallback(() => {
    const el = nav.current;
    if (!el) return;
    const was = litWhole.current;
    measure();
    const on = el.querySelector<HTMLElement>("[aria-current][data-cut-off]");
    if (was && on) { reveal(el, on); measure(); }
  }, [measure]);
  useEffect(() => {
    const el = nav.current;
    if (!el) return;
    el.addEventListener("scroll", measure, { passive: true });
    const watch = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(resized);
    watch?.observe(el);
    return () => { el.removeEventListener("scroll", measure); watch?.disconnect(); };
  }, [measure, resized]);
  /** A chevron steps to the next tab that is drawn clear on its side: that tab lands first after the left chevron, or last before the right one. */
  const step = (dir: 1 | -1) => {
    const el = nav.current;
    if (!el) return;
    const { left, from, to } = roomOf(el, cut.before, cut.after);
    const hidden = tabsOf(el).filter((tab) => tab.hasAttribute("data-cut-off"));
    const tab = dir === 1 ? hidden.find((one) => one.getBoundingClientRect().right > to) : hidden.reverse().find((one) => one.getBoundingClientRect().left < from);
    if (!tab) return;
    const at = tab.getBoundingClientRect();
    el.scrollLeft = Math.max(0, el.scrollLeft + (dir === 1 ? at.left - left - REACH : at.right - left - (el.clientWidth - REACH)));
    measure();
  };
  return (
    <nav ref={nav} aria-label={label} data-cut={cut.before && cut.after ? "both" : cut.before ? "before" : cut.after ? "after" : undefined}
      className={`[scrollbar-width:none] [&::-webkit-scrollbar]:hidden snap-x snap-proximity scroll-px-9 [&>:not([data-more])]:snap-start [&>[data-cut-off]]:pointer-events-none [&>[data-cut-off]]:opacity-0
                  [&>[data-cut-off]:focus-visible]:opacity-100 ${className}`}>
      {cut.before ? (
        <button type="button" data-more="" onClick={() => step(-1)} aria-label={EARLIER_TABS} title={EARLIER_TABS} className={`sticky left-0 -mr-10 ${CHEVRON}`}>
          <Icon name="chevron-left" size={16} />
        </button>
      ) : null}
      {children}
      {cut.after ? (
        <button type="button" data-more="" onClick={() => step(1)} aria-label={MORE_TABS} title={MORE_TABS} className={`sticky right-0 -ml-10 ${CHEVRON}`}>
          <Icon name="chevron-right" size={16} />
        </button>
      ) : null}
    </nav>
  );
}
