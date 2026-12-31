/* The commands the SHELL offers from everywhere: every door, every tab, and the verbs that
 * are true on every screen.
 *
 * Split from `commands.tsx` — which is the shape and the seam and nothing else — because
 * this file is the shell's opinion about what belongs in ⌘K, and those change for different
 * reasons. A view contributing its own rows imports the seam, never this.
 *
 * WHAT IS DELIBERATELY NOT HERE is argued at length in `commands.tsx`'s header: nothing
 * that spends and nothing irreversible. What is left is navigation, a preference, and the
 * one intention that cannot wait for navigation.
 */
import { useNavigate } from "react-router-dom";

import type { SpaceRow } from "../../contract/wire";
import { api } from "../lib/api";
import { say } from "../lib/said";
import { useTurnStore } from "../lib/TurnStore";
import { errorText } from "../ui/feedback";
import { VIEWS } from "../../surfaces";
import { chordLabel } from "./chordLabel";
import { useCommandSource, type Command } from "./commands";
import { SLOT_LABEL } from "../../contract";
import { saveTheme } from "./ThemeToggle";

/** The words a renamed page used to carry, so the palette still finds it by them: Connectors were Plugins and Activity was History. Keyed by view id. */
const OLD_NAMES: Readonly<Record<string, string>> = { plugins: "plugin plugins extensions", runs: "history" };

/* The themes the appearance page offers, capitalised for the palette (the page spells them
   lowercase). Duplicated from that page rather than imported: reaching from the shell into
   a lazy surface would drag its chunk into first paint to read three strings, the trade
   `surfaces/index.ts` keeps each surface lazy to avoid. Three labels going stale is a
   smaller cost than 24KB on every load; no test pins the two lists against each other. */
/** [title, address, extra words] for ⌘K. The anchors are the ids the Settings pages carry (`set-<name>`). */
export const SETTINGS_PLACES: readonly (readonly [string, string, string])[] = [
  ["You", "/settings/general", "account name profile"],
  ["Time zone", "/settings/general#timezone", "timezone clock hour"],
  ["Sign out", "/settings/general#signout", "log out logout leave"],
  ["Appearance", "/settings/appearance", "look"],
  ["Theme", "/settings/appearance#theme", "dark light mode colour color"],
  ["Text size", "/settings/appearance#text-size", "font bigger smaller"],
  ["Motion", "/settings/appearance#motion", "animation reduce"],
  ["Assistant", "/settings/assistant", "chat behaviour"],
  ["Main model", "/settings/assistant#default-model", "default model for new chats chain order"],
  ["Proactivity", "/settings/assistant#proactivity", "chatty suggestions"],
  ["Safety", "/settings/safety", "security"],
  ["Model for the second safety check", "/settings/safety#reviewer", "reviewer critic"],
  ["Single-key shortcuts", "/settings/safety#shortcuts", "keyboard hotkeys keys"],
  ["Notifications", "/settings/notifications", "alerts push"],
  ["Setup", "/settings/setup", "starter preset"],
  ["Privacy and asking", "/settings/privacy", "ask levers safety more settings"],
  ["When should it ask me?", "/settings/privacy#levers", "ask levers approvals"],
  ["Things you've allowed", "/settings/privacy#grants", "standing permissions grants revoke"],
  ["Connector risk level and isolation", "/settings/privacy#advanced", "tiers sandbox runtime gvisor kata advanced plugin"],
  ["Data", "/settings/data", "your data"],
  ["Export", "/settings/data#export", "download archive data"],
  ["Backup", "/settings/data#backup", "back up save copy passphrase"],
  ["Restore", "/settings/data#restore", "import bring back"],
  ["Log retention", "/settings/data#log-retention", "keep history days delete"],
  ["Use from other apps", "/settings/apps", "api endpoint openai compatible"],
  ["Access tokens", "/settings/apps#tokens", "client token api key"],
  ["Change password", "/settings/security#password", "password account"],
  ["Phone alerts", "/settings/security#push", "ntfy push notifications"],
  ["Connected accounts", "/settings/security#connected", "google oauth account"],
];

const THEMES: { label: string; value: string | null }[] = [
  { label: "System", value: null },
  { label: "Light", value: "light" },
  { label: "Dark", value: "dark" },
];

export function ShellCommands({ spaces = null }: { spaces?: SpaceRow[] | null }) {
  const navigate = useNavigate();
  const { running, stopAll } = useTurnStore();

  useCommandSource(() => {
    const go = (to: string) => () => navigate(to);

    /* Every door, then every tab behind one. Doors first because a person reaching for the
       palette usually wants a room rather than a shelf inside one, and the list is short
       enough that both fit above the fold once you have typed two letters. */
    /* A view that a hidden tab names by its own path (the Vault audit, a card of Advanced that is also a page of its own) is offered once, as that tab, under its door's name. */
    const hiddenTabPaths = new Set(VIEWS.flatMap((view) => (view.tabs ?? []).filter((tab) => tab.hidden).map((tab) => tab.path)));
    /* The first-run screen is not a door: it is the verb "Run setup again" below, which does what Settings' button does. */
    const destinations: Command[] = VIEWS.filter((view) => !hiddenTabPaths.has(view.path) && view.id !== "welcome").map((view) => ({
      id: `go:${view.id}`,
      title: view.title,
      /* The room's own name: a grouping label naming a place that no longer exists is how a
         retired concept survives in the one surface everybody uses. */
      group: view.slot || view.lights ? SLOT_LABEL[(view.slot ?? view.lights)!] : "elsewhere",
      hint: view.blurb,
      keywords: OLD_NAMES[view.id],
      run: go(view.path),
    }));

    /* Each installed space, by name: a space is a place the owner opens on purpose. */
    const places: Command[] = (spaces ?? []).map((space) => ({
      id: `go:space:${space.name}`, title: space.title, group: SLOT_LABEL.spaces, hint: "a space",
      run: go(`/spaces/${encodeURIComponent(space.name)}`),
    }));

    /* Every tab behind a door, read off the SAME array the tab bar renders: one list cannot
       disagree with itself.

       `index` tabs are excluded: an index tab is the same destination as its own door, and a
       palette row that duplicates a door is a row that makes the palette longer without
       making anything reachable. */
    const tabs: Command[] = VIEWS.flatMap((view) =>
      (view.tabs ?? [])
        /* A tab pointing at a view's OWN path is excluded for the same reason: the
           destinations list already offers it under its own name. A HIDDEN tab is offered:
           the bar does not draw it, and this is the only place its name exists. */
        .filter((tab) => !tab.index && (tab.hidden || !VIEWS.some((other) => other.path === tab.path)))
        .map((tab) => ({
        id: `go:${tab.path}`,
        /* The parent's name is part of the row, because "Build" and "Metrics" and "Logs"
           are words this product uses in more than one room and a bare one would be a row
           you cannot place. */
        title: `${view.title} · ${tab.title}`,
        group: "inside a sandbox",
        hint: tab.blurb,
        run: go(tab.path),
      })));

    /* Every Settings section and the controls people search for by name (Export, Backup, Password, Sign out, Time zone…), each at its own anchor:
       the page scrolls to `#set-<name>` (`surfaces/settings/anchor.ts`). */
    const settingsPlaces: Command[] = SETTINGS_PLACES.map(([title, path, keywords]) => ({
      id: `go:${path}`, title, group: SLOT_LABEL.settings, hint: "in Settings", keywords, run: () => navigate(path),
    }));

    const verbs: Command[] = [...settingsPlaces,
      {
        id: "verb:run-setup",
        title: "Run setup again",
        group: "do",
        hint: "the first-run steps, from the start; nothing is deleted",
        keywords: "welcome first run setup start over",
        /* Settings' button: the setup goes back to new, then the steps open. A write that fails opens nothing and says so. */
        run: () => {
          api("/settings", { method: "PUT", body: { values: { "setup.state": "new" } } })
            .then(() => navigate("/welcome"))
            .catch((e: unknown) => say(`Setup was not restarted: ${errorText(e)}`));
        },
      },
      {
        id: "verb:new-space",
        title: "New space",
        group: "do",
        hint: "ask for a space from a template",
        keywords: "add create template workspace",
        run: () => navigate("/spaces/new"),
      },
      {
        id: "verb:add-plugin",
        title: "Add a connector",
        group: "do",
        hint: "by name, URL or repo, into its own sandbox",
        keywords: "install community mcp server agent plugin",
        run: () => navigate("/plugins/marketplace"),
      },
      {
        id: "verb:settings",
        title: "Open settings",
        group: "do",
        hint: `the levers you go looking for on purpose — ${chordLabel(",")}`,
        keywords: "preferences levers budget setting gear",
        run: () => navigate("/settings"),
      },
      {
        id: "verb:stop",
        title: "Stop everything running",
        group: "do",
        hint: "ends every run in flight, at its next boundary",
        keywords: "cancel halt kill abort",
        /* The one verb here whose availability is a fact about the moment rather than about
           the screen, so it is the one that proves `inert` does something. A palette that
           offers "stop everything" when nothing is running is a palette that has told you
           something false about your own machine. */
        inert: () => (running.length
          ? null
          : `No chat reply is running in this window, so there is nothing here to stop. Runs from tasks are in the tray (${chordLabel("J")}).`),
        run: stopAll,
      },
      ...THEMES.map((theme) => ({
        id: `verb:theme:${theme.value ?? "system"}`,
        title: `Theme — ${theme.label}`,
        group: "do",
        hint: theme.value ? `always ${theme.label.toLowerCase()}, whatever the OS says`
                          : "follow whatever this machine's OS is set to",
        keywords: "appearance dark light contrast colours",
        /* On screen first, saved second — `saveTheme`'s order, for the Appearance page's
           reason: a failed save means the choice will not survive a reload rather than that
           it did not happen. */
        run: () => saveTheme(theme.value),
      })),
    ];

    /* Verbs first, then the doors, then the shelves inside them: the rows that are NOT
       destinations are the ones a reader has no reason to expect and every reason to be
       shown. */
    return [...verbs, ...destinations, ...places, ...tabs];
  }, [navigate, running.length, stopAll, spaces]);

  return null;
}
