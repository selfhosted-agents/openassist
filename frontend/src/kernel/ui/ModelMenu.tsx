/* THE MODEL MENU: one popover for every place a model is chosen: the composer, Today's box, a task, Settings' default and the reviewer. The trigger is a quiet pill that names the
 * model; the panel is `ModelMenuPanel` (lazy, portaled: Auto with its reason at the top, then Local, Free cloud and Your endpoints, a check on the current one, and "Manage models…" at
 * the bottom as the ONLY way to the Models page). A phone gets the same list as a sheet. What it groups and says is `lib/modelchoice.ts`'s.
 *
 * It is controlled: `value` is the model (`AUTO_MODEL` or `<provider>/<model>`) and `onChange` says what was picked; where the pick is saved (per chat, per task, a setting) is the caller's.
 * `open` and `onOpenChange` let a caller open it from elsewhere (a refusal's "Pick another model"), and `bare` draws no trigger for that case: the menu is then the sheet (it has no pill to
 * hang from), and focus goes back to whatever had it when the menu was asked for. */
import { Suspense, lazy, useCallback, useLayoutEffect, useRef, useState } from "react";

import { AUTO_MODEL, answeredBy, type ChainHealth, type Listed } from "../lib/modelchoice";
import { memberSlug } from "../lib/words";
import { Icon } from "./Icon";

const ModelMenuPanel = lazy(() => import("./ModelMenuPanel"));

/** The short name a pick wears on its pill: the model without its provider. */
export const shortModel = (id: string): string => memberSlug(id)[1];

export function ModelMenu({ value, onChange, models, chain, label, title, open: asked, onOpenChange, bare, disabled, noAuto, name = "model", className = "" }: {
  value: string;
  onChange: (id: string) => void;
  models: Listed[] | null;
  chain?: ChainHealth | null;
  /** What the pill says; the pick's short name, or "Auto" (and the member answering now, once the chain is read), when left out. */
  label?: string;
  title?: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** No trigger: the panel only, for a caller that opens it from elsewhere. */
  bare?: boolean;
  disabled?: boolean;
  /** Without the Auto row: a job that has no chain to follow (the page's own default is a button beside it). */
  noAuto?: boolean;
  /** The trigger's accessible name, when two menus are on one page and each must say whose it is. */
  name?: string;
  className?: string;
}) {
  const [shown, setShown] = useState(false);
  const open = asked ?? shown;
  const trigger = useRef<HTMLButtonElement>(null);
  const set = useCallback((next: boolean) => { setShown(next); onOpenChange?.(next); }, [onOpenChange]);
  /* A MENU WITH NO PILL gives focus back to what asked for it (the refusal's button), noted before anything inside the menu takes focus. If that is gone (the pick re-drew the card) the
     box that sends is the next place the owner is typing. */
  const asker = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => { if (open && bare) asker.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; }, [open, bare]);
  const close = useCallback((restore: boolean) => {
    set(false);
    if (!restore) return;
    if (trigger.current) { trigger.current.focus(); return; }
    /* After the sheet has gone: Radix returns focus only to a trigger it knows, and this menu has none, so it would leave it on <body>. */
    setTimeout(() => (asker.current?.isConnected ? asker.current : document.querySelector<HTMLElement>("textarea[aria-label=message]"))?.focus(), 0);
  }, [set]);
  const heard = answeredBy(value, chain);
  const words = label ?? (value !== AUTO_MODEL ? shortModel(value) : heard ? `Auto · ${shortModel(heard)}` : "Auto");
  return (
    <>
      {bare ? null : (
        <button ref={trigger} type="button" role="combobox" aria-haspopup="dialog" aria-expanded={open} aria-label={name} disabled={disabled}
          title={title ?? `Model: ${words}`} onClick={() => set(!open)}
          className={`inline-flex h-8 max-w-[14rem] max-nav:max-w-[9rem] min-w-0 overflow-hidden cursor-pointer items-center gap-1.5 rounded-pill border border-line bg-surface-2 px-2.5
                      text-meta text-fg-dim hover:text-fg active:bg-surface-3 disabled:cursor-default disabled:opacity-50 max-nav:h-11 pointer-coarse:h-11 ${className}`}>
          <Icon name="spark" size={14} className="shrink-0" />
          <span className="truncate">{words}</span>
          <Icon name="chevron-down" size={12} className="shrink-0 text-fg-dimmer" />
        </button>
      )}
      {open ? (
        <Suspense fallback={null}>
          <ModelMenuPanel anchor={bare ? null : trigger} value={value} models={models ?? []} chain={chain} onPick={onChange} onClose={close} noAuto={noAuto} />
        </Suspense>
      ) : null}
    </>
  );
}
