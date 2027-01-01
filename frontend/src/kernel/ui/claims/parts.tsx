/* The small pieces every Memory tab draws: a claim's label, a space chip, the list plate, a row's icon button and the line a refusal is told in.
 * Colour is a token name only. A label is quiet on purpose: `own` takes the brand tint (it is yours); `outside` and `tainted-derived` stay
 * neutral, and `tainted-derived` is told apart by a rule and the heavier ink, since amber is only ever "waiting on you" and red only "refused or failed". */
import type { ReactNode, Ref } from "react";

import { Icon, type IconName } from "../Icon";

import { LABELS } from "./words";

const LOOK: Record<string, string> = {
  own: "bg-brand-soft text-brand",
  outside: "bg-surface-3 text-fg-dim",
  "tainted-derived": "border border-line-hi bg-surface-2 text-fg",
  imported: "bg-surface-3 text-fg-dim",
};

/** A claim's label as a tag, with what it means in its tooltip; `words` is `labelWords(claim)` where the claim itself is known. An unlabeled line is unmeasured, not tainted: it wears none. */
export function LabelTag({ label, words }: { label: string; words?: { word: string; why: string } }) {
  const said = words ?? LABELS[label];
  if (!said) return null;
  return (
    <span title={said.why}
      className={`inline-flex h-5 shrink-0 items-center rounded-sm px-1.5 text-meta font-medium whitespace-nowrap ${LOOK[label] ?? LOOK.outside}`}>
      {said.word}
    </span>
  );
}

/** The plate a list of rows sits on. */
export function Plate({ children, label }: { children: ReactNode; label?: string }) {
  return (
    <div role={label ? "list" : undefined} aria-label={label}
      className="overflow-hidden rounded-l bg-surface shadow-rest">
      {children}
    </div>
  );
}

/** One row of a plate: a hairline above every row but the first. */
export function PlateRow({ children, nested, label }: { children: ReactNode; nested?: boolean; label?: string }) {
  return (
    <div role="listitem" aria-label={label}
      className={`flex items-start gap-3 border-t border-line px-4 py-3 first:border-t-0 max-nav:flex-wrap
                  ${nested ? "bg-surface-2 pl-9" : ""}`}>
      {children}
    </div>
  );
}

/** A row's icon button: 32px at a desk, 44px under the phone line. */
export function IconBtn({ icon, label, hint, onClick, disabled, on, ref }: {
  icon: IconName; label: string; hint?: string; onClick: () => void; disabled?: boolean; on?: boolean; ref?: Ref<HTMLButtonElement>;
}) {
  return (
    <button ref={ref} type="button" aria-label={label} title={hint ?? label} onClick={onClick} disabled={disabled} aria-pressed={on}
      className={`inline-grid size-8 shrink-0 cursor-pointer place-items-center rounded-sm border-0 bg-transparent
                  hover:bg-surface-3 hover:text-fg disabled:cursor-default disabled:opacity-40 max-nav:size-11
                  ${on ? "text-brand" : "text-fg-dim"}`}>
      <Icon name={icon} size={16} />
    </button>
  );
}

/** The sentence a refusal is told in. Red because the act failed, and it is the only place a failure is told here. */
export function Refused({ children }: { children: ReactNode }) {
  return <p role="alert" className="m-0 rounded-m bg-stop-soft px-3 py-2 text-ui text-stop">{children}</p>;
}

/** A quiet plate with one centred sentence: an empty tab, a search that matched nothing. */
export function Quiet({ title, hint, children }: { title: string; hint?: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-l bg-surface px-4 py-10 text-center shadow-rest">
      <p className="m-0 text-lead font-semibold text-fg">{title}</p>
      {hint ? <p className="m-0 max-w-[52ch] text-ui text-fg-dimmer">{hint}</p> : null}
      {children}
    </div>
  );
}

/** The extra reach of a text link inside a line of small print: its box is as tall as the words, and under the phone line a finger needs 44px,
 *  so the link borrows the space above and below it without moving anything. */
export const REACH = "relative before:absolute before:inset-x-0 before:-inset-y-3 before:content-[''] nav:before:hidden";
