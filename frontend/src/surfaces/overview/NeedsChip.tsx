/* THE NEEDS-YOU CHIP, on the title line, only when something waits. One ask: its words, the exact call under them, and Allow once and Deny on the chip itself. Several: the count, and a short
 * list of one row each (the words, the call, Allow once, Deny), kept to about 240 px and scrolling inside itself; a row opens to the full card for the scopes and the reason. It is the
 * approval card underneath (`ApprovalCard`, compact): a call measured too long for its line offers no verb there, and is answered from the full card, where its end can be read; a tap is held for
 * Undo, and a card that is held or answered draws nothing, so the chip closes after the last one. A tap on it is the owner's answer, so the page is live again at once: a decision made
 * while looking at the past is made about now. */
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { OverviewCard } from "../../contract/wire";
import type { Approval } from "../../kernel/lib/approvaltypes";
import { askTitle } from "../../kernel/lib/askTitle";
import { useHeld, useHolds } from "../../kernel/lib/decidehold";
import type { Resource } from "../../kernel/lib/useResource";
import { ApprovalCard } from "../../kernel/shell/ApprovalCard";
import { editPair, exactAction } from "../../kernel/shell/cardEdit";
import { isInstallCard } from "../../kernel/shell/cardWords";
import { mailOf } from "../../kernel/shell/mailfields";
import { isPrivate } from "../../kernel/shell/words";
import { Icon } from "../../kernel/ui/Icon";
import { Shown } from "../../kernel/ui/Shown";
import { useReducedMotion } from "./motion";
import { useRoomy } from "./viewport";
import { NEED, age, cardPath } from "./words";

type Plugins = readonly { name: string; title?: string | null }[];
type Props = { needs: readonly OverviewCard[]; cards: Resource<Approval[] | null>; plugins: Plugins; now: number; onTap: () => void; elsewhere: number };

/** A card with a compact shape: a plain call, whole on a line. An email, an install, a private-data call, an edit, a morning card and a card whose text is not bound to its action keep their
 *  own card (their verbs and their reading are not a line's). */
const compactable = (row: Approval): boolean =>
  !isInstallCard(row) && !mailOf(row) && !isPrivate(row) && !editPair(row) && !row.parked && row.preview_verified !== false && exactAction(row).length > 0;

const waited = (c: OverviewCard, now: number): string => (c.requested_at ? NEED.waiting(age(now - c.requested_at)) : "");

/** One ask's words and its wait; with others behind it, how many more. The count of what needs you is the header's alone. */
function Words({ card, plugins, now, more }: { card: OverviewCard; plugins: Plugins; now: number; more?: number }) {
  return (
    <p className="m-0 flex min-w-0 items-baseline gap-2 text-meta leading-[1.25rem] text-fg">
      <span className="min-w-0 truncate"><Shown text={askTitle(card as Approval, plugins)} /></span>
      {card.requested_at ? <small className="flex-none whitespace-nowrap font-mono text-[11px] text-signal">{waited(card, now)}</small> : null}
      {more ? <small className="flex-none whitespace-nowrap text-[11px] text-fg-dim">{NEED.more(more)}</small> : null}
    </p>
  );
}

/** One ask in the list: the line, or the full card where it has no line. */
function Ask({ card, row, plugins, now, onTap, full, toggle }: { card: OverviewCard; row: Approval | undefined; plugins: Plugins; now: number; onTap: () => void; full: boolean; toggle?: () => void }) {
  const held = useHeld(card.id);
  // A row whose call is longer than its two lines offers no verb, so it gives way to the full card, once and for good.
  const [cramped, setCramped] = useState(false);
  const cram = useCallback((c: boolean) => { if (c) setCramped(true); }, []);
  if (held) return null;
  const words = <Words card={card} plugins={plugins} now={now} />;
  if (!row) return <div className="px-2 py-1.5">{words}</div>;
  if (isInstallCard(row)) {
    return <div className="flex items-center gap-2 px-2 py-1.5">{words}<Link to={cardPath(row)} className="ml-auto flex-none text-meta font-medium text-brand no-underline hover:underline">{NEED.reviewInstall}</Link></div>;
  }
  const line = compactable(row) && !cramped;
  if (line && !full) {
    return (
      <div className="flex items-center gap-1.5 px-1.5 py-1.5" data-testid={`ask-${card.id}`}>
        <ApprovalCard row={row} compact="row" lead={words} plugins={plugins} onTap={onTap} onCramped={cram} />
        {toggle ? <button type="button" onClick={toggle} aria-label={NEED.showCard} aria-expanded={false} className="grid size-7 flex-none cursor-pointer place-items-center rounded-sm border-0 bg-transparent p-0 text-fg-dim hover:bg-surface-3"><Icon name="chevron-down" size={13} /></button> : null}
      </div>
    );
  }
  return (
    <div className="px-2 py-1.5" data-testid={`ask-${card.id}`}>
      <div className="flex items-center gap-2">{words}{line && toggle ? <button type="button" onClick={toggle} aria-label="Show the line" aria-expanded className="ml-auto grid size-7 flex-none cursor-pointer place-items-center rounded-sm border-0 bg-transparent p-0 text-fg-dim hover:bg-surface-3"><Icon name="chevron-up" size={13} /></button> : null}</div>
      <ApprovalCard row={row} flat plugins={plugins} onTap={onTap} />
    </div>
  );
}

export default function NeedsChip({ needs: asked, cards, plugins, now, onTap, elsewhere }: Props) {
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState<ReadonlySet<number>>(new Set());
  const still = useReducedMotion();
  const roomy = useRoomy();
  const holds = useHolds();
  const box = useRef<HTMLDivElement>(null);
  /* THE ASKS STILL OPEN: one in its hold for Undo is answered as far as the owner can tell, so it is not counted, listed or drawn at once, and comes back with its row if Undo takes the tap
     back. With none open the chip is gone. */
  const needs = asked.filter((n) => !holds.some((h) => h.id === n.id));
  const answered = asked.length > 0 && needs.length === 0;
  useEffect(() => {
    if (!open) return;
    if (answered) { setOpen(false); return; }
    const away = (e: PointerEvent): void => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent): void => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc, true);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc, true); };
  }, [open, answered]);
  const dot = <span className={`size-[7px] flex-none rounded-full bg-signal-solid ${still ? "" : "working-pulse"}`} aria-hidden="true" />;
  const frame = "relative flex min-w-0 max-w-[44rem] flex-1 items-center gap-2.5 rounded-m border border-signal-solid/45 bg-signal-soft py-1 pl-3 pr-1.5 max-nav:max-w-none";

  if (needs.length === 0) {
    if (elsewhere === 0) return null;
    return (
      <div data-block="need" role="group" aria-label={NEED.group} className={frame}>
        {dot}
        <span className="min-w-0 flex-1 truncate text-meta text-fg">{NEED.elsewhere}</span>
        <Link to="/today" className="flex-none rounded-in border border-signal-solid/45 bg-surface px-2.5 py-1 text-meta font-semibold text-fg no-underline">{NEED.openToday}</Link>
      </div>
    );
  }
  const rows = needs.map((card) => ({ card, row: (cards.data ?? []).find((r) => r.id === card.id) }));
  const only = needs.length === 1 ? rows[0]! : null;
  /* ON THE TITLE LINE ONLY WHERE IT HAS ROOM: a chip squeezed beside the sentence would give Allow once a call it cannot show, so a narrower window gets the words and the way to the row.
     The window is only the first guess: a call measured longer than the line offers no verb there (`ApprovalCard`), and Details is the way to the card that scrolls. */
  const inline = roomy && only?.row && compactable(only.row) && !isInstallCard(only.row) ? only.row : null;
  const toggleFull = (id: number) => () => setFull((was) => { const next = new Set(was); if (!next.delete(id)) next.add(id); return next; });
  const oldest = needs.reduce((a, b) => ((a.requested_at ?? Infinity) <= (b.requested_at ?? Infinity) ? a : b));

  return (
    <div ref={box} data-block="need" role="group" aria-label={NEED.group} className={frame}>
      {dot}
      {inline && only ? (
        <ApprovalCard row={inline} compact="chip" lead={<Words card={only.card} plugins={plugins} now={now} />} plugins={plugins} onTap={onTap} />
      ) : (
        <span className="min-w-0 flex-1" data-testid="need-action"><Words card={only?.card ?? oldest} plugins={plugins} now={now} more={needs.length > 1 ? needs.length - 1 : undefined} /></span>
      )}
      {/* Beside an inline call the toggle is its chevron alone: at 1440 px the words "Details" were the 45 px the call's one line lacked. */}
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-label={open ? NEED.closeLabel : NEED.openLabel} data-testid="need-toggle"
        className="inline-flex h-7 flex-none cursor-pointer items-center gap-1 rounded-in border border-signal-solid/45 bg-surface px-2 text-meta font-semibold text-fg">
        <span className={inline ? "sr-only" : "nav:max-[1179px]:sr-only"}>{open ? NEED.close : inline ? NEED.details : NEED.review}</span><Icon name={open ? "chevron-up" : "chevron-down"} size={12} />
      </button>
      {open ? (
        <div role="dialog" aria-label={NEED.group} data-testid="need-card"
          className={`absolute right-0 top-[calc(100%+6px)] z-50 w-[min(560px,92vw)] overflow-y-auto rounded-m border border-line bg-surface p-1 shadow-2 ${needs.length > 1 ? "max-h-60" : "max-h-[70vh]"}`}>
          {cards.data === null && cards.error ? (
            <p className="m-0 p-2 text-meta text-fg-dim">{NEED.unread} <Link to="/approvals" className="font-medium text-brand no-underline hover:underline">{NEED.approvals}</Link></p>
          ) : rows.map(({ card, row }) => (
            <div key={card.id} className="[&+&]:border-t [&+&]:border-line">
              <Ask card={card} row={row} plugins={plugins} now={now} onTap={onTap} full={full.has(card.id) || (asked.length === 1 && !!inline)} toggle={asked.length > 1 ? toggleFull(card.id) : undefined} />
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
