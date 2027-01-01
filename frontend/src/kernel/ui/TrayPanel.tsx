/* The panel and the tray inside it. `float` places the panel fixed, above the dock at the right
 * edge; without it the panel sits in flow.
 *
 * A held item is the one waiting on you: its row takes a faint wash of the signal hue, and
 * nothing else on the row does.
 */
import type { ReactNode } from "react";

import { Icon } from "./Icon";

/** Where the open panel stands (fixed above the dock, across the phone's width): the panel's own box and what stands in its place when its chunk cannot load. */
export const PANEL_PLACE = "fixed left-[1.125rem] bottom-[3.875rem] z-[31] max-[47.4375rem]:inset-x-2 max-[47.4375rem]:bottom-[7.375rem] max-[47.4375rem]:[&>.panel]:w-auto";

export function TrayPanel({ title, count, onClose, footer, float, children }: {
  title: string;
  /** "3 items": the quiet count beside the title. */
  count?: string;
  onClose?: () => void;
  footer?: ReactNode;
  float?: boolean;
  children: ReactNode;
}) {
  return (
    <section role="dialog" aria-label={title} className={`panel tray ${float ? "panel-float" : ""}`}>
      <header className="pn-h">
        <h3>{title}</h3>
        {count ? <span className="num text-fg-dim">{count}</span> : null}
        {onClose ? (
          <button type="button" onClick={onClose} aria-label="Close"
            className="ml-auto grid h-7 w-7 place-items-center rounded-in text-fg-dim hover:bg-surface-2 hover:text-fg">
            <Icon name="close" size={14} />
          </button>
        ) : null}
      </header>
      <ul className="tray-l">{children}</ul>
      {footer ? <footer className="pn-f">{footer}</footer> : null}
    </section>
  );
}

/** A group heading inside the tray: "Needs you 1". */
export function TrayGroup({ label, count }: { label: string; count: number }) {
  return <li className="tray-g">{label} <span className="num">{count}</span></li>;
}

/** One row: a leading glyph (the mark), the body, and an optional trailing control. */
export function TrayItem({ held, lead, action, spec, ended, children }: {
  held?: boolean; lead?: ReactNode; action?: ReactNode; children: ReactNode;
  /** The region id, set as `data-spec`; `ended` dims the row and sets `data-ended`. */
  spec?: string; ended?: boolean;
}) {
  return (
    <li className={`${held ? "is-held" : ""} ${ended ? "opacity-75" : ""}`.trim()}
      data-spec={spec} data-ended={ended ? "" : undefined}>
      {lead}
      <div className="min-w-0 flex-1">{children}</div>
      {action}
    </li>
  );
}
