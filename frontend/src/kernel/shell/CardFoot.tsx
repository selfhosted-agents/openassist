/* AN APPROVAL CARD'S FOOT: the verbs, under the card's text and over nothing, so no row of the action is ever under them. While the
 * password field is open it stands where the verbs were. Start clean sits here, never in the body, so it is in sight on every width. */
import type { ReactNode, RefObject } from "react";

import type { PrivateBlock } from "../../contract/wire";
import { Icon } from "../ui/Icon";
import { Kbd } from "../ui/kit";
import type { VerbButton } from "./cardVerbs";
import type { Verb } from "./decisionRecords";
import { isGapMatch, isReadMatch, NEVER_ALWAYS, readReach } from "./words";
import { StartClean } from "./WallSays";

const LEAD = `inline-flex h-8 items-center gap-1.5 rounded-sm border border-brand bg-brand px-2.5 text-ui font-semibold
  text-brand-ink cursor-pointer hover:enabled:border-brand-2 hover:enabled:bg-brand-2 active:enabled:scale-[0.98]
  [&_.kbd]:bg-transparent [&_.kbd]:text-current disabled:opacity-40 disabled:cursor-default max-nav:h-11`;
// "Always allow this tool" is drawn quiet, at the far end, apart from the taps that decide this call.
const ALWAYS = `order-last ml-auto inline-flex h-8 items-center gap-1.5 rounded-sm border-0 bg-transparent px-2.5 text-ui text-fg-dim
  cursor-pointer hover:enabled:bg-surface-3 hover:enabled:text-fg active:enabled:scale-[0.98] disabled:opacity-40 disabled:cursor-default max-nav:h-11`;
const OTHER = `inline-flex h-8 items-center gap-1.5 rounded-sm border border-line-hi bg-transparent px-2.5 text-ui text-fg
  cursor-pointer hover:enabled:bg-surface-3 active:enabled:scale-[0.98] disabled:opacity-40 disabled:cursor-default max-nav:h-11`;

export function CardFoot({ verbsRef, verbs, held, approvable, whyNot, busy, needsPassword, decide, step, moreOpen, openMore, flat,
  cleanSession, waits, privateCard, private_ }: {
  verbsRef: RefObject<HTMLElement | null>;
  verbs: readonly VerbButton[];
  /** Every verb waits: a decide on its way, a warning open, or the card moved under an editor. */
  held: boolean;
  approvable: boolean;
  whyNot?: string;
  busy: Verb | null;
  needsPassword: (verb: Verb) => boolean;
  decide: (verb: Verb) => void;
  step: ReactNode;
  moreOpen: boolean;
  openMore: () => void;
  flat?: boolean;
  /** The chat to Start clean, on a card that waits because of the chat's reads. */
  cleanSession: string | null;
  /** Why Allow waits (the call is longer than its box, out of sight, or behind a closed Details), drawn beside the verbs. */
  waits: { id: string; words: string } | null;
  /** A private-data card has no "Always"; on a read, "For this task" says what it lets through. */
  privateCard: boolean;
  private_: PrivateBlock | null;
}) {
  return (
    <div data-testid="approval-verbs" ref={(el) => { verbsRef.current = el; }}
      className={`flex shrink-0 flex-wrap items-center gap-2 border-t border-line bg-surface-2 py-3 ${flat ? "-mx-5 -mb-4 mt-4 px-5" : "px-4"}`}>
      {step ? <div className="min-w-0 basis-full">{step}</div> : verbs.filter((v) => !v.more || moreOpen).map(({ verb, label, approves, hint, key }, i) => (
        <button key={verb} type="button" onClick={() => decide(verb)}
          disabled={held || (approves && !approvable)}
          title={approves ? whyNot : undefined}
          aria-busy={busy === verb || undefined}
          aria-keyshortcuts={key}
          className={i === 0 ? LEAD : verb === "always" ? ALWAYS : OTHER}>
          {label}
          {needsPassword(verb) ? <Icon name="lock" size={12} title="Asks for your password" /> : null}
          {/* The lead verb is drawn on the brand colour, where the dimmer ink is unreadable: its sub-label wears the button's own ink. */}
          {hint ? <>{" "}<span className={`text-meta ${i === 0 ? "text-brand-ink" : "text-fg-dimmer"}`}>{hint}</span></> : null}
          {key ? <>{" "}<Kbd>{key}</Kbd></> : null}
        </button>
      ))}
      {!step && !moreOpen && verbs.some((v) => v.more) ? (
        <button type="button" data-testid="approval-more" onClick={openMore} aria-expanded={false} disabled={held}
          className="order-last ml-auto inline-flex h-8 cursor-pointer items-center gap-1 rounded-sm border-0 bg-transparent px-2.5 text-ui text-fg-dim hover:bg-surface-3 hover:text-fg max-nav:h-11">
          More<Icon name="chevron-down" size={12} />
        </button>
      ) : null}
      {cleanSession && !step ? <div className="min-w-0 max-nav:basis-full"><StartClean session={cleanSession} /></div> : null}
      {waits && !step ? <p data-testid={waits.id} role="note" className="m-0 basis-full text-meta font-semibold text-signal">{waits.words}</p> : null}
      {privateCard ? <p data-testid="private-never-always" className="m-0 min-w-[12rem] flex-1 text-right text-xs text-fg-dimmer max-nav:basis-full max-nav:text-left">{NEVER_ALWAYS}</p> : null}
      {privateCard && private_ && isReadMatch(private_) && !isGapMatch(private_) && verbs.some((v) => v.verb === "mark")
        ? <p data-testid="private-reach" className="m-0 basis-full text-xs text-fg-dimmer">{readReach(private_.host)}</p> : null}
    </div>
  );
}
