/* The console's one list row: a tile with the glyph, the name and one line under it, what the row shows on the right (`chip`), its control, and a chevron.
 *
 * The name is the row's one link, and it stretches over the whole row (`after:absolute`), so the row opens as one target and no control sits inside another. What does
 * something else (`chip`, `control`, `note`) lifts above the stretch with `relative`. The line is one line, cut with an ellipsis and whole in its `title`; it turns red for a
 * failure and amber for a step waiting on the owner, and the words say so, so colour is never the only sign. An `off` row is dimmed. */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import type { IconName } from "../../contract/icons";
import { Icon } from "./Icon";

const LINE = { plain: "text-fg-dimmer", stop: "text-stop", signal: "text-signal" } as const;

/** The square that holds a row's glyph, and the same one larger at the head of its page. */
export function Tile({ icon, off = false, big = false }: { icon: IconName; off?: boolean; big?: boolean }) {
  return (
    <span aria-hidden="true" className={`grid shrink-0 place-items-center bg-surface-2 ${big ? "size-12 rounded-m" : "size-8 rounded-sm"} ${off ? "text-fg-dimmer" : "text-fg-dim"}`}>
      <Icon name={icon} size={big ? 24 : 17} />
    </span>
  );
}

export function SettingRow({ icon, name, to, line, lineTitle, tone = "plain", off = false, chip, control, note, attrs }: {
  icon: IconName;
  name: string;
  /** Where the row opens. */
  to: string;
  /** The one line under the name. */
  line: ReactNode;
  /** The line as text, for its title when it is cut: a `line` that is not a string (it is drawn through `Shown`) has none of its own. */
  lineTitle?: string;
  tone?: keyof typeof LINE;
  off?: boolean;
  /** What the row shows on the right, lifted above the stretched link: a button, as the schedule is. */
  chip?: ReactNode;
  /** The row's control, lifted likewise: a switch, or a press. */
  control?: ReactNode;
  /** Words that may wrap under the line, and links in them work. */
  note?: ReactNode;
  attrs?: Record<`data-${string}`, string>;
}) {
  return (
    <li {...attrs}
      className="relative flex min-h-[3.75rem] items-center gap-3 border-t border-line px-3.5 py-2.5 first:border-t-0 hover:bg-surface-2 max-nav:min-h-[3.875rem] max-nav:px-3">
      <Tile icon={icon} off={off} />
      <div className="min-w-0 flex-1">
        <Link to={to}
          className={`block truncate text-body no-underline after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline focus-visible:after:outline-2
            focus-visible:after:-outline-offset-2 focus-visible:after:outline-brand ${off ? "font-medium text-fg-dimmer" : "font-semibold text-fg"}`}>
          {name}
        </Link>
        <div className={`truncate text-meta ${LINE[tone]}`} title={lineTitle ?? (typeof line === "string" ? line : undefined)}>{line}</div>
        {note ? <div className="relative">{note}</div> : null}
      </div>
      {chip}
      {control}
      <Icon name="chevron-right" size={14} className="shrink-0 text-fg-dimmer max-nav:hidden" />
    </li>
  );
}
