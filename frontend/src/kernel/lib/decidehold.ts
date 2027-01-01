/* THE DECIDE HOLD: a tap on an approval card is held in this browser for `HOLD_MS` before the decide is posted, and Undo inside that time
 * sends nothing at all. One module for every card (the Approvals page, the thread's card, a sheet's), because the second tap on a card
 * has to find the first wherever the first was made.
 *
 * WHAT THE RULES ARE:
 *  - One hold per card id. A second decide on a card that is held, or whose post is on its way, is refused (`holdDecide` answers null), so
 *    no key, click or second copy of the card can post a card twice.
 *  - A hold outlives the card that made it: the owner may leave the page's route and the decision still posts at its time. The toast is
 *    the shell's, not the card's.
 *  - THE PAGE LEAVING SENDS THE HOLD, IT NEVER LOSES IT (`pagehide`: a reload, a closed tab, a hard navigation; `visibilitychange` to hidden:
 *    a phone app switch, which may never reach `pagehide`). The toast says "Allowing" at the tap, so the owner's tap is carried out on the way
 *    out, by a keepalive request that outlives the page, and Undo is over: leaving ends the window. Every hold is sent once: the entry is
 *    marked as posting before the request leaves, so a second leave event, a page restored from the back-forward cache or a second tap finds it
 *    held. The server's answer to a repeat is harmless: a second approve meets "that approval is not pending" (409) and a second deny only
 *    asks the run to close again (`core/api/v1/approvals.py`, `decide_approval`).
 *  - Undo calls the card's `back` (its record is taken off, its buttons return) and sends nothing. The clock waits while the owner is on the
 *    toast (the pointer over it or Undo focused: `waiting`), and starts again with the time it had left.
 *  - A decide that goes at the tap with no hold (`always`) is still one decide per card: `sendNow` keeps the card in `isHeld` until its answer.
 *
 * `setHoldMs(0)` is the tests' seam: with no hold the post goes at the tap and no toast is drawn. */
import { useSyncExternalStore } from "react";

/** How long a decide is held. */
export const HOLD_MS = 4000;
let holdMs = HOLD_MS;

export function setHoldMs(ms: number): void { holdMs = ms; }

/** What `post` is told: `keepalive` when the page is leaving, so the request is made to outlive it. */
export type Leaving = { keepalive: boolean };

/** What the toast and the card read of a hold. `words` is the card's own record line ("allowed once"); `what` is the card's call, as the
 *  card holds it (the caller draws it through `Shown`). `posting` is the stretch after the hold, until the answer: still one decide. */
export type Held = { id: number; words: string; what: string; at: number; posting: boolean };

/** How a hold ended: the decide was posted, or it was taken back (Undo, or the page left) and nothing was sent. */
export type Outcome = "posted" | "undone";

type Entry = Held & {
  timer: ReturnType<typeof setTimeout> | null;
  post: (how: Leaving) => Promise<unknown>;
  /** When the timer fires, and, while the clock waits, how long it still had to run. */
  due: number;
  left?: number;
  /** Sent while the page was leaving: released again if the page comes back from the back-forward cache (`pageshow`). */
  flushed?: boolean;
  back: () => void;
  end: (outcome: Outcome) => void;
};

/* Oldest first: the toast shows the newest hold, and Undo takes the newest back, as undo does. */
const entries = new Map<number, Entry>();
const listeners = new Set<() => void>();
let view: readonly Held[] = [];

function publish(): void {
  view = [...entries.values()].map(({ id, words, what, at, posting }) => ({ id, words, what, at, posting }));
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

function fire(entry: Entry, how: Leaving = { keepalive: false }): void {
  if (entries.get(entry.id) !== entry || entry.posting) return;
  if (entry.timer) clearTimeout(entry.timer);
  entry.timer = null;
  entry.posting = true;
  entry.flushed = how.keepalive;
  const done = () => { if (entries.get(entry.id) === entry) { entries.delete(entry.id); publish(); } };
  let sent: Promise<unknown>;
  try { sent = entry.post(how); } catch (error) { sent = Promise.reject(error); }
  entry.end("posted");
  publish();
  void sent.then(done, done);
}

/** Decides on their way with no hold. */
const sending = new Set<number>();
/** The ids of `sending`, rebuilt when one moves, so a reader can hold it between changes. */
let sendingView: ReadonlySet<number> = new Set();

function sendingMoved(): void {
  sendingView = new Set(sending);
  listeners.forEach((listener) => listener());
}

/** Whether this card has a decide held or on its way. */
export function isHeld(id: number): boolean {
  return entries.has(id) || sending.has(id);
}

/** A decide posted at the tap, with no hold: until `sent` settles, no other tap on the card, here or in another copy of it, decides. */
export function sendNow(id: number, sent: Promise<unknown>): void {
  sending.add(id);
  sendingMoved();
  const done = () => { sending.delete(id); sendingMoved(); };
  void sent.then(done, done);
}

/** Hold a decide. `post` sends it when the time is up and answers the request; `back` puts the card as it was. Null, and nothing held,
 *  when this card already has a decide. */
export function holdDecide(hold: { id: number; words: string; what: string; at: number; post: (how: Leaving) => Promise<unknown>; back: () => void }):
    Promise<Outcome> | null {
  if (isHeld(hold.id)) return null;
  return new Promise<Outcome>((end) => {
    const entry: Entry = { ...hold, posting: false, timer: null, due: Date.now() + holdMs, end };
    entries.set(hold.id, entry);
    if (holdMs <= 0) { fire(entry); return; }
    entry.timer = setTimeout(() => fire(entry), holdMs);
    publish();
  });
}

/** The clock of one hold waits (`on`) while the owner is on its toast, and runs again with the time it had left. A hold that has gone is left alone. */
export function waiting(id: number, on: boolean): void {
  const entry = entries.get(id);
  if (!entry || entry.posting) return;
  if (on && entry.timer) {
    clearTimeout(entry.timer);
    entry.timer = null;
    entry.left = Math.max(0, entry.due - Date.now());
  } else if (!on && !entry.timer && entry.left !== undefined) {
    entry.due = Date.now() + entry.left;
    entry.timer = setTimeout(() => fire(entry), entry.left);
    entry.left = undefined;
  }
}

function takeBack(entry: Entry): void {
  if (entry.timer) clearTimeout(entry.timer);
  entries.delete(entry.id);
  entry.back();
  entry.end("undone");
}

/** Undo: take back one held decide (the newest when no id is given) so that nothing is sent. False when none is held. */
export function undoHold(id?: number): boolean {
  const held = [...entries.values()].filter((entry) => !entry.posting);
  const entry = id === undefined ? held[held.length - 1] : held.find((one) => one.id === id);
  if (!entry) return false;
  takeBack(entry);
  publish();
  return true;
}

/** The page is leaving: every hold that has not gone is sent now, once, by a request that outlives the page. */
export function flushHolds(): void {
  [...entries.values()].filter((entry) => !entry.posting).forEach((entry) => fire(entry, { keepalive: true }));
}

/** Every hold is taken back and nothing is sent: the tests' clean-up between cases. The page leaving never calls it (`flushHolds`). */
export function dropHolds(): void {
  const held = [...entries.values()].filter((entry) => !entry.posting);
  if (!held.length) return;
  held.forEach(takeBack);
  publish();
}

/** A page restored from the back-forward cache is the page it was: a request sent as it left has its answer, or never will, and a hold kept for it
 *  would keep the card's verbs away for good. Its tap is recorded on the card; the next read of the queue says what became of it. */
function restored(event: PageTransitionEvent): void {
  if (!event.persisted) return;
  const sent = [...entries.values()].filter((entry) => entry.flushed);
  if (!sent.length) return;
  sent.forEach((entry) => entries.delete(entry.id));
  publish();
}

if (typeof window !== "undefined") {
  window.addEventListener("pagehide", flushHolds);
  window.addEventListener("pageshow", restored);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flushHolds(); });
}

/** Every hold, oldest first. */
export function useHolds(): readonly Held[] {
  return useSyncExternalStore(subscribe, () => view);
}

/** The cards whose decide went at the tap with no hold (a password, Always) and has not been answered: the number and the mark leave them as they leave a held one. */
export function useSendingNow(): ReadonlySet<number> {
  return useSyncExternalStore(subscribe, () => sendingView);
}

/** This card's hold, if it has one. */
export function useHeld(id: number): Held | undefined {
  return useSyncExternalStore(subscribe, () => view.find((one) => one.id === id));
}
