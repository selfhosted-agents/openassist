/* Whether a scrolling box holds more than it shows, and whether the reader has seen all of it.
 *
 * A card's action is free text in a box that scrolls, so what is below the first screen is the model's to choose: padding of any kind (rows,
 * wide characters, written-out characters, a narrow phone) puts a payload there. The gateway says a card continues on its first row, counting
 * by what the box draws; that is a floor, and this is the measure: the real render, in whatever width and height this is.
 *
 * TWO THINGS HAVE TO HAVE HAPPENED before an approve verb is offered, and both are about what was ON SCREEN, not about where a scrollbar is:
 *
 *   1. THE BOX WAS SEEN WHOLE. The box sits in the card's own scroller, which sits in the sheet's, which sits in the window. Every scroller on the way, and the verbs laid
 *      over the foot, clip what can be read, so the box's visible band is the window cut by each of them. Each frame the box is drawn in, the part of it inside that band
 *      is added to what has been seen (in the box's own pixels, so it does not matter which scroller moved it), and the box is seen once every pixel of it has been in the
 *      band. A key that jumps past it (End), or a wheel notch longer than the band is tall, shows nothing and counts for nothing: the reader has to bring the whole box
 *      into view, in as many steps as it takes, and may do it by wheel, by key or by touch. `seen` is sticky: reading what is below the box does not take it back.
 *   2. A BOX THAT SCROLLS INSIDE ITSELF HAS BEEN SCROLLED TO ITS END, the old test (`scrollTop + clientHeight >= scrollHeight`), remembered as a height so a box that
 *      grows afterwards has an end the reader has not been to.
 *
 * A box with no layout (display none, a test with no layout engine) has nothing on screen to read, so the first is not asked of it, but only while it is CONNECTED: a box that has
 * left the page (the held view of a tapped card unmounts it) is not one that was seen. THE BOX IS READ FROM THE REF EACH TIME, not captured: a card that draws its box again (Undo
 * after a Deny, a tap that did not land) has a new element, which starts both over. A box that changes size (a window turned, a zoom, a call that reflows) starts them over too:
 * the pixels once seen are not the rows that are there now. A new `content` starts both again.
 *
 * A BOX THAT MOVES WITHOUT A SCROLL OR A RESIZE IS MEASURED TOO: a card that slides in, a page that lays out under it, a sibling above it that fills in late. Nothing scrolls and no scroller
 * changes size, so the box's place in the band changes with no event of the old kinds; an `IntersectionObserver` on the box says when its share of the READABLE window changes (and once on
 * the first draw), so a card that is fully in view on load is read without a scroll. Its `rootMargin` cuts the window as `band` does where the cut stays put (the phone's tab bar), so a box
 * that moves clear of the bar, whole inside the viewport throughout, still crosses a threshold. The rule is unchanged: Allow waits for the whole exact call to have been in the band. */
import { useLayoutEffect, useRef, useState, type RefObject } from "react";

export type BoxSeen = { overflows: boolean; atEnd: boolean; covered: boolean };

/** Said outside the scroller of a box that holds more than it shows (an approval card says it in its foot, beside the dimmed verbs), and why an approve verb waits: what is below the box's edge is the model's to
 *  write, so a yes before it is read would sign words nobody saw. One wording for every card that has such a box. */
export const CONTINUES_WORDS = "This is longer than its box, and the model chose what is below: scroll it to the end before you allow it.";
/** Said in the foot of a card whose exact call has not been brought fully into view (a tall card in a short window), where Allow is, and why it waits. */
export const COVERED_WORDS = "Part of the exact call is out of sight: scroll to read all of it before you allow it.";
export const UNSEEN_WORDS = "scroll the action to its end first: it is longer than its box";
/** The tooltip on a dimmed Allow while the box does not scroll but part of it is out of sight: never the "longer than its box" words, which are for a box that is. */
export const COVERED_TITLE = "part of the exact call is out of sight: scroll until all of it is in view first";
/** How much of the box has to be in the window for the observer to speak: a few steps, so a slide in or a late layout is seen as it settles. */
const STEPS = [0, 0.25, 0.5, 0.75, 1];

/** One pixel of slack: a box is seen whole when what is missing is a rounding. */
const SLACK = 1;

/** Where a phone's tab bar starts, or null: it is fixed over the foot of the page, and rows scroll behind it, so what is under it is not on screen (a sheet is drawn above the bar,
 *  so a box in one is not cut). */
function tabBarTop(el: HTMLElement): number | null {
  const bar = document.querySelector<HTMLElement>("[data-tabbar]");
  return bar && !el.closest('[role="dialog"]') && getComputedStyle(bar).position === "fixed" ? bar.getBoundingClientRect().top : null;
}

/** The part of the viewport a reader can see `el` through: the window cut by every ancestor that clips (a scroller, or `overflow: hidden`), less whatever `cover` is drawn over
 *  the foot, and the phone's tab bar. `[top, bottom]` in viewport pixels. */
function band(el: HTMLElement, cover?: HTMLElement | null): [number, number] {
  let top = 0, bottom = window.innerHeight;
  // A pinch zoom shows less than the layout viewport: only what the visual viewport holds is on screen.
  const visual = window.visualViewport;
  if (visual) { top = Math.max(top, visual.offsetTop); bottom = Math.min(bottom, visual.offsetTop + visual.height); }
  for (let up = el.parentElement; up && up !== document.documentElement; up = up.parentElement) {
    if (getComputedStyle(up).overflowY === "visible") continue;
    const at = up.getBoundingClientRect();
    top = Math.max(top, at.top + up.clientTop);
    bottom = Math.min(bottom, at.top + up.clientTop + up.clientHeight);
  }
  if (cover) {
    const over = cover.getBoundingClientRect().top;
    if (over > top) bottom = Math.min(bottom, over);
  }
  const bar = tabBarTop(el);
  if (bar !== null) bottom = Math.min(bottom, bar);
  return [top, bottom];
}

/** The `rootMargin` that makes an observer's window the readable one: the viewport less what `band` cuts from it that stays put in the window (the pinch zoom's hidden part, the phone's
 *  tab bar, a foot that is fixed or sticky). Without it a box that moves clear of the bar while it is whole inside the viewport keeps an intersection ratio of 1 and the observer
 *  says nothing. What an ancestor clips, the observer already does. A foot that scrolls with the page is not here: its moving would remake the observer every frame, and the box
 *  moves with it. */
function readableMargin(el: HTMLElement, cover?: HTMLElement | null): string {
  let top = 0, bottom = window.innerHeight;
  const visual = window.visualViewport;
  if (visual) { top = Math.max(top, visual.offsetTop); bottom = Math.min(bottom, visual.offsetTop + visual.height); }
  const bar = tabBarTop(el);
  if (bar !== null) bottom = Math.min(bottom, bar);
  if (cover && /^(fixed|sticky)$/.test(getComputedStyle(cover).position)) {
    const over = cover.getBoundingClientRect().top;
    if (over > top) bottom = Math.min(bottom, over);
  }
  return `${-Math.round(top)}px 0px ${-Math.round(window.innerHeight - bottom)}px 0px`;
}

/** The empty pixels at the top and the foot of a box: its border and padding, where no text is drawn. */
export function insets(el: HTMLElement): [number, number] {
  // Borders from the layout, not the style: a computed border width is its declared one even where the style is none.
  const style = getComputedStyle(el);
  const px = (v: string) => parseFloat(v) || 0;
  const foot = Math.max(0, el.offsetHeight - el.clientTop - el.clientHeight);
  return [el.clientTop + px(style.paddingTop), foot + px(style.paddingBottom)];
}

/** Add `[from, to]` to a list of disjoint sorted intervals. */
function add(seen: [number, number][], from: number, to: number): [number, number][] {
  const out: [number, number][] = [];
  let a = from, b = to;
  for (const [x, y] of seen) {
    if (y < a - SLACK) out.push([x, y]);
    else if (x > b + SLACK) { out.push([a, b]); a = x; b = y; }
    else { a = Math.min(a, x); b = Math.max(b, y); }
  }
  out.push([a, b]);
  return out.sort((p, q) => p[0] - q[0]);
}

/** What the hook says while its box is not on the page: nothing was seen, and Allow waits for a box that is drawn and read. */
const GONE: BoxSeen = { overflows: false, atEnd: false, covered: true };
const NONE: BoxSeen = { overflows: false, atEnd: true, covered: false };

/** `cover` is an element drawn over the bottom of whatever scrolls around the box (the verbs, the card's foot). Whatever is under it is not on screen, whether or not the box itself
 *  overflows, so it is cut from the band; scrolling the thing the box sits in moves the box clear, and any scroll, in any scroller, measures again. */
export function useBoxSeen(ref: RefObject<HTMLElement | null>, content: string, cover?: RefObject<HTMLElement | null>): BoxSeen {
  const [state, setState] = useState<BoxSeen>(NONE);
  const measureRef = useRef<(() => void) | null>(null);
  useLayoutEffect(() => {
    // The box this effect has bound, and what the reader has been to in it: the end of its own scroll, as a height, and the pixels of it that have been in the band, in its own
    // coordinates, with the size those were seen at.
    let bound: HTMLElement | null = null;
    let reachedAt = 0;
    let seen: [number, number][] = [];
    let drawn = "";
    let observer: ResizeObserver | null = null;
    let moved: IntersectionObserver | null = null;
    let margin = "";
    const say = (next: BoxSeen) => setState((was) => was.overflows === next.overflows && was.atEnd === next.atEnd && was.covered === next.covered ? was : next);
    const unbind = () => { bound?.removeEventListener("scroll", measure); observer?.disconnect(); observer = null; moved?.disconnect(); moved = null; margin = ""; bound = null; };
    // The box moving in the window with no scroll and no resize: said once when it is first drawn, and at each step of how much of it is in view of the readable window. The
    // window's edges move (a bar that changes height, a foot that moves), so the observer is made again whenever they do.
    const watchMoves = (el: HTMLElement) => {
      if (typeof IntersectionObserver === "undefined") return;
      const next = readableMargin(el, cover?.current);
      if (moved && next === margin) return;
      moved?.disconnect();
      margin = next;
      moved = new IntersectionObserver(() => measure(), { threshold: STEPS, rootMargin: next });
      moved.observe(el);
    };
    const bind = (el: HTMLElement) => {
      bound = el; reachedAt = 0; seen = []; drawn = "";
      el.addEventListener("scroll", measure, { passive: true });
      if (typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(measure);
        observer.observe(el);
        if (cover?.current) observer.observe(cover.current);
        // A scroller on the way that changes size changes what can be seen of the box.
        for (let up = el.parentElement; up && up !== document.documentElement; up = up.parentElement) observer.observe(up);
      }
      watchMoves(el);
    };
    function measure() {
      const el = ref.current;
      if (el !== bound) {
        const had = bound !== null;
        unbind();
        if (!el) { say(had ? GONE : NONE); return; }
        bind(el);
      }
      if (!el || !el.isConnected) { say(GONE); return; }
      watchMoves(el);
      const at = el.getBoundingClientRect();
      const height = at.bottom - at.top;
      // A box that is another size is another box: what was seen of it is not what is there now.
      const now = `${Math.round(at.right - at.left)}x${Math.round(height)}:${el.scrollHeight}:${el.clientHeight}`;
      if (drawn !== "" && now !== drawn) { reachedAt = 0; seen = []; }
      drawn = now;
      const overflows = el.scrollHeight > el.clientHeight + 1;
      if (overflows && el.scrollTop + el.clientHeight >= el.scrollHeight - 1) reachedAt = el.scrollHeight;
      if (height > 0) {
        const [top, bottom] = band(el, cover?.current);
        const from = Math.max(0, top - at.top), to = Math.min(height, bottom - at.top);
        if (to > from) seen = add(seen, from, to);
      }
      // A BOX THAT HOLDS ALL OF ITS TEXT IS READ ONCE ITS TEXT IS: its padding and border are empty, so a foot of padding under the verbs hides no word (a one-line mkdir sat
      // greyed on a desk for 6px of it). A box that scrolls inside itself shows text at its edges whatever its padding, so all of it is asked there.
      const [over, under] = overflows ? [0, 0] : insets(el);
      const whole = height <= 0 || (seen.length === 1 && seen[0]![0] <= over + SLACK && seen[0]![1] >= height - under - SLACK);
      say({ overflows, atEnd: whole && (!overflows || reachedAt >= el.scrollHeight), covered: !whole });
    }
    measureRef.current = measure;
    measure();
    // Any scroll, the sheet's and the card's too: capture sees a scroll that does not bubble.
    window.addEventListener("scroll", measure, { capture: true, passive: true });
    window.addEventListener("resize", measure);
    window.visualViewport?.addEventListener("resize", measure);
    window.visualViewport?.addEventListener("scroll", measure);
    return () => {
      unbind();
      measureRef.current = null;
      window.removeEventListener("scroll", measure, { capture: true });
      window.removeEventListener("resize", measure);
      window.visualViewport?.removeEventListener("resize", measure);
      window.visualViewport?.removeEventListener("scroll", measure);
    };
  }, [ref, content, cover]);
  // After every commit: the card may have drawn its box again, and a box nobody measured would carry the last one's answer.
  useLayoutEffect(() => { measureRef.current?.(); });
  return state;
}
