/* The phone's one row for work that wants a computer: adding a plugin or a connector, keys and the vault, model setup, the wide views (`docs/specs/phone.md`, "Phone scope").
 *
 * It says so and gives the address to open there; it never hides or refuses anything. Its `to` still opens the screen, and the screens behind it are drawn as ever. Drawn only below the
 * product's phone line (`useNarrow`, the `nav` breakpoint), so a wide window shows nothing; no device is asked about, only the window's width. The address is the one this page was opened at. */
import { Link } from "react-router-dom";

import { useNarrow } from "../lib/useNarrow";
import { Icon } from "./Icon";

const ROW = "card flex min-h-11 items-center gap-3 px-4 py-3 text-fg no-underline";

/** `className` is the row's own margin, so a wide window (which draws nothing) leaves no gap behind. */
export function SetUpOnComputer({ what, to, className = "" }: { what: string; to?: string; className?: string }) {
  const narrow = useNarrow();
  if (!narrow) return null;
  const body = (
    <>
      <span aria-hidden="true" className="grid size-9 shrink-0 place-items-center rounded-m bg-surface-3 text-fg-dim"><Icon name="laptop" size={18} /></span>
      <span className="min-w-0 flex-1">
        <span className="block text-lead font-semibold">Set up on a computer</span>
        <span className="block text-body text-fg-dim">{what}</span>
        <span className="block break-all font-mono text-meta text-fg-dimmer">{window.location.origin}</span>
      </span>
      {to ? <Icon name="chevron-right" size={16} className="text-fg-dimmer" /> : null}
    </>
  );
  const classes = `${ROW} ${className}`.trim();
  return to
    ? <Link to={to} data-testid="set-up-on-a-computer" className={classes}>{body}</Link>
    : <div data-testid="set-up-on-a-computer" className={classes}>{body}</div>;
}
