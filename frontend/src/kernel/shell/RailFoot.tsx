/* The rail's foot, as the prototype draws it: the theme switch and the search chord (⌘K, or Ctrl K off Apple's systems: `chordLabel`),
 * and the tray's docking point above them. The prototype has no link light
 * at rest, so it draws only while the link is in trouble (degraded or down): the banner says the same and can be dismissed, and the light stays. */
import { useShownLink, type LinkState } from "../lib/stream";
import { Kbd } from "../ui/Kbd";
import { LINK_GLYPH, linkWord } from "./LinkBanner";
import { chordLabel } from "./chordLabel";
import { togglePalette } from "./Palette";
import { ThemeToggle } from "./ThemeToggle";

/* THE LIGHT: each state has its own SHAPE and its own WORD, and the hue is the third signal, never
 * the only one. The vocabulary is `LinkBanner`'s, so the light and the banner cannot drift apart.
 * `degraded` must not wear `--signal`: amber means something is waiting on YOU. */
const LINK_TONE: Record<LinkState, string> = {
  live: "text-live",
  connecting: "text-fg-dimmer",
  degraded: "text-stop",
  down: "text-stop",
};

/* WHAT THE WORD CLAIMS, for the `title`: only that this screen is current. The gateway, the models
 * and the disk can all be in trouble under a lit dot. */
const LINK_MEANS: Record<LinkState, string> = {
  live: "this screen is current",
  connecting: "waiting for the first update",
  degraded: "this tab stopped updating; a reload fixes it",
  down: "no updates are arriving",
};

export function RailFoot() {
  /* The light keeps the banner's quiet (`useShownLink`): a stream the ladder has back in a moment lights nothing red. */
  const { shown: state, reason } = useShownLink();
  return (
    <div className="mt-auto flex flex-col gap-2 pt-3">
      {/* The working tray portals its pill here (`shell/Tray`); a phone's button is in flow. */}
      <div id="tray-dock-mount" className="[&_.dockpill]:w-full [&_.dockpill]:justify-center" />
      <div className="flex items-center gap-1 px-1.5">
        <ThemeToggle />
        {/* `aria-label` is EXACTLY `live updates: <state>`. No `aria-live`: both children are
            `aria-hidden` and the container's label changes, so it would never speak; the
            announcement is `LinkBanner`'s. */}
        {state === "degraded" || state === "down" ? (
          <div className={`flex min-w-0 items-center gap-2 text-meta ${LINK_TONE[state]}`}
            aria-label={`live updates: ${state}`}
            title={`live updates: ${state} — ${LINK_MEANS[state]}${reason ? ` (${reason})` : ""}`}>
            <span aria-hidden="true" className="w-3.5 text-center leading-none">{LINK_GLYPH[state]}</span>
            <span aria-hidden="true" className="truncate">{linkWord(state, reason)}</span>
          </div>
        ) : null}
        <button type="button" onClick={togglePalette} aria-label="Search pages and commands"
          className="ml-auto grid h-8 place-items-center rounded-in px-1.5 hover:bg-surface-3 active:bg-surface-3">
          <Kbd>{chordLabel("K")}</Kbd>
        </button>
      </div>
    </div>
  );
}
