/* The dock pill: the round control that opens a panel (what is running). Expanded, it inverts
 * (full-strength ground, the screen's own colour for ink) so the open panel above it reads as
 * attached to it. On a phone the key hint is not shown: there is no key.
 */
import type { ReactNode } from "react";

export function DockPill({ expanded, onClick, title, label, children }: {
  expanded?: boolean;
  onClick?: () => void;
  title?: string;
  /** The accessible name, where the words drawn are not the whole of it. */
  label?: string;
  children: ReactNode;
}) {
  return (
    <button type="button" className="dockpill" aria-expanded={expanded ?? false}
      title={title} aria-label={label} onClick={onClick}>
      {children}
    </button>
  );
}
