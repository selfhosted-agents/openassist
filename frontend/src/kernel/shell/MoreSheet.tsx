/* The phone's More, as the prototype (v3) draws it: one bordered list of what the tab bar has no tab for (`moreDoors`: Tasks, Spaces, Plugins, Settings and Advanced), each a bold title and a
 * chevron, then the dark-mode switch. Its own chunk, because it is the only thing on the phone's first paint that wants Radix. */
import { useSyncExternalStore } from "react";
import { Link } from "react-router-dom";

import { Icon } from "../ui/Icon";
import { Sheet } from "../ui/Sheet";
import type { Door } from "./nav";
import { isDarkNow, saveTheme, watchTheme } from "./ThemeToggle";

const ROWS = "flex min-h-11 w-full items-center gap-3 px-3.5 py-3 text-ui font-semibold text-fg no-underline hover:bg-surface-3 active:bg-surface-3";

export default function MoreSheet({ doors, lit, onClose }:
    { doors: Door[]; lit: (door: Door) => boolean; onClose: () => void }) {
  const dark = useSyncExternalStore(watchTheme, isDarkNow);
  return (
    <Sheet title="More" onClose={onClose} width="w-[min(26rem,92vw)]">
      <ul className="m-4 list-none overflow-hidden rounded-m border border-line p-0">
        {doors.map((view) => (
          <li key={view.id} className="border-t border-line first:border-t-0">
            <Link to={view.path} onClick={onClose} aria-current={lit(view) ? "page" : undefined} className={`${ROWS} aria-[current=page]:bg-surface-2`}>
              <Icon name={view.icon ?? "spark"} size={18} className="text-fg-dim" />
              <span>{view.title}</span>
              <Icon name="chevron-right" size={16} className="ml-auto text-fg-dimmer" />
            </Link>
          </li>
        ))}
        <li className="border-t border-line">
          <button type="button" onClick={() => saveTheme(dark ? "light" : "dark")} className={`${ROWS} cursor-pointer border-0 bg-transparent text-left`}>
            <Icon name={dark ? "sun" : "moon"} size={18} className="text-fg-dim" />
            <span>{dark ? "Light mode" : "Dark mode"}</span>
          </button>
        </li>
      </ul>
    </Sheet>
  );
}
