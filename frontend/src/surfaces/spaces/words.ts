/* What the Spaces pages say. The sentences that come from a result or a rule are a stranger's and are drawn through `Shown` by the block kit; these
 * are the page's own, from counts. */
import { UNNAMED_CHAT } from "../../kernel/lib/chatName";
import { notSaved } from "../../kernel/ui/feedback";

/** A page left open reads its two rows again this often, while it is shown. */
export const MINUTE = 60_000;

export const PATH = { spaces: "/spaces", plugins: "/plugins" } as const;

export const ADDRESS = (name: string): string => `${PATH.spaces}/${encodeURIComponent(name)}`;

export const MISSING = { title: "No space by that name.", hint: "It may have been removed.", action: "Open Spaces" };
export const NO_BLOCKS = {
  title: "This space has no widgets yet.",
  hint: "A widget shows what this space holds (its chats, what it remembers, its tasks) or what a connector reads. Add one and it appears here.",
  action: "Add a widget",
};
export const ALL_OFF = { title: "Every widget is turned off.", hint: "Customize turns them back on." };
export const NOTE = "Each widget comes from a connector in this space, or from the space itself. Add a connector, get its widgets.";

/** The "Needs setup" widget of a plugin a space reads that is not installed (`needs.ts`, `NeedsSetup.tsx`). */
export const SETUP = {
  tag: "Needs setup", button: "Set up",
  plain: (title: string): string => `${title} is not set up yet. Its widgets appear here once it is.`,
};

export type Tab = "dashboard" | "chats" | "sources" | "plugins" | "memory";
/** The segments after `/spaces/<name>/` that are tabs (the dashboard is the space's own address). */
export const TAB_PATHS: readonly string[] = ["chats", "sources", "plugins", "memory"];
export const TABS = { label: "this space", dashboard: "Dashboard", chats: "Chats", sources: "Sources", plugins: "Connectors", memory: "Memory" };
export const CHATS = {
  list: "chats", none: "No chats in this space yet.", newIn: (title: string) => `New chat in ${title}`,
  note: "Chats started here are filed under this space and listed here.",
  turns: (n: number) => `${n} turn${n === 1 ? "" : "s"}`, untitled: UNNAMED_CHAT,
};
export const SOURCES = {
  list: "sources", none: "This space's connectors read no folders, hosts or accounts.", add: "Add a source",
  note: "A source is something a connector reads: a folder, an account, a host.",
  connected: "Connected", needsToken: "Needs token", needsFolder: "Needs folder", needsSignIn: "Needs sign-in", pending: "Not installed yet",
  folder: (plugin: string, mode: string) => `${plugin} · ${mode === "rw" ? "read and write" : "read-only"}`,
  host: (plugin: string) => `${plugin} · host it talks to`,
  secret: (plugin: string, kind: string) => `${plugin} · ${kind === "oauth" ? "account" : "token"}`,
  /** The Add button when a plugin of the space has a folder slot (`AddFolder`), when it will have one after an update, and the line beside each. */
  addFolder: "Add a folder",
  folders: (n: number, max: number) => `${n} of ${max} folders added`,
  full: (plugin: string, max: number) => `${plugin} takes at most ${max} folders. Take one back to add another.`,
  update: (plugin: string) => `Update ${plugin}`,
  updateWhy: (plugin: string) => `${plugin} was installed before it could take more than one folder. Update it, then add folders here.`,
  takeBack: "Take back", takeBackOf: (folder: string) => `Take back ${folder}`,
  notTakenBack: (why: string) => `Not taken back: ${why}`,
};
/** The sheet that adds a folder to a plugin's folder slot. The prototype's words, bar the two it cannot keep: what the sheet says is only what the console and the
 *  broker do (the plugin sees the folder and what is in it, and not what is above it; a change reaches its room at the next start), and the access choice is the
 *  slot's own ceiling. */
export const ADD_FOLDER = {
  title: "Add a folder",
  sees: (plugin: string) => `${plugin} sees this folder and everything inside it, and nothing above it.`,
  access: "Access", ro: "Read-only", rw: "Read-write",
  declaredRo: (plugin: string) => `Read-only: ${plugin} was accepted that way.`,
  high: "A high tier is given its folders read-only.",
  note: (plugin: string) => `${plugin} gets it the next time its room starts. You can take the folder back from this list.`,
  add: (name: string) => `Add ${name}`, addNone: "Add folder", adding: "Adding…", cancel: "Cancel",
  pick: "Open a folder inside this one first.",
  notAdded: (why: string) => `Not added: ${why}`,
};
export const MEMORY = {
  scope: "Memory scope",
  /** What the scope line says of the area, by what the owner chose: an open area is found first by chats here and still readable by every chat; a sealed one is read only by chats started in this space. */
  area: (area: string, sealed = false) => (sealed
    ? `${area} area · sealed: only chats started in this space read it, and no other chat sees it listed`
    : `${area} area · chats here look in this area first, then in everything else you have told it`),
  none: "No facts in this area yet.", all: "All of memory",
  list: "facts in this area", share: "Who reads this area", open: "Open", sealed: "Sealed",
  openHint: "Every chat can find this area; chats here find it first", sealedHint: "Only chats started in this space read this area",
  sealAdvice: "If this area holds health or money, seal it: then only chats in this space read it, and no other chat sees it listed.",
  note: "Pinning a fact copies it to Pinned, which every chat reads.",
};
export const HEAD = { customize: "Customize", chat: "New chat" };
export const ASK = { group: "quick asks" };
export const CUSTOMIZE = {
  title: (title: string) => `Customize ${title}`,
  hint: "What this space shows. Each widget says where it reads from. Turn one off, move it, or add another.",
  list: "widgets",
  asks: "Quick asks",
  asksNote: "Shortcuts to a new chat",
  name: "Space name",
  done: "Done",
  from: (plugin: string) => `From ${plugin}`,
  here: "From this space",
  opens: "Opens the app in a new tab",
  files: (plugin: string) => `From the ${plugin} index`,
  waitsOn: (on: string) => `Waits on ${on}`,
  menu: (title: string) => `More for ${title}`, up: "Move up", down: "Move down", remove: "Remove from this space",
  add: "Add a widget", addNone: "Every widget there is for this space is on its page.", addOne: "Add", notAdded: (why: string) => `Not changed: ${why}`,
  needs: "not added yet",
  morePlugins: (n: number) => `Add a connector to get ${n} more widget${n === 1 ? "" : "s"}`, addPlugin: "Add connector",
  removeSpace: "Remove this space", removeAsk: (title: string) => `Remove ${title}?`, removeGoes: "The space and what it shows go. Its chats and the notes in its memory area stay.",
  removeYes: "Remove space", removeNo: "Keep it", removing: "Removing", notRemoved: (why: string) => `Not removed: ${why}`,
};
/** What a block with nothing in it says and offers, by what it is drawn from. */
export const FILL = {
  chats: { says: "No chats in this space yet." },
  memory: (area: string) => ({ says: `No facts in the ${area} area yet.`, action: "Open Memory" }),
  tasks: { says: "No task is set to run from this space.", action: "Open Tasks" },
  tag: "Not added",
  add: (title: string) => `Add ${title}`,
  notAdded: (title: string) => `${title} is not added yet. Add it to fill this widget.`,
  notListed: (plugin: string) => `${plugin} is not installed here, and it is not on the checked list, so it cannot be added from this page.`,
  open: (title: string) => `Open ${title}`,
  lost: "This widget's rows did not come back.",
  /** What a read that failed says, by the one cause the console names (`SpaceRule.why`): never the sentence the room answered with, which is a record and not the owner's to read. Where a cause has a
   *  tap, `to` is the page that holds it: the plugin's own page for a sign-in that is not there, the Vault for a token that was refused. */
  broke: {
    signed_out: (title: string) => `${title} is not signed in yet.`,
    refused: (title: string) => `${title} rejected its key.`,
    not_started: (title: string) => `${title} could not be started, so this widget has nothing yet.`,
    slow: (title: string) => `${title} did not answer in time.`,
    unreachable: (title: string) => `${title} could not be reached, or its certificate is not the one you trust.`,
    other: (title: string) => `${title} could not be read just now.`,
  },
  /** Where a failing read is headed: it waits longer after each failure, so the page says when, in the owner's clock. */
  retry: (at: string) => `Retrying at ${at}.`,
  retryOwn: "It is tried again on its own.",
  /** The tap that reads a failing rule again at the next pass, and what the tile says once it has. */
  tryAgain: "Try again", retrying: "Trying again within a minute.", notRetried: (why: string) => `Not retried: ${why}`,
  openVault: "Open Vault",
};
export const BIND = {
  title: "Add a connector", hint: "Pick a connector this space uses. It is added to this space's Sources and Connectors. A connector you have not installed opens its install card next; nothing installs until you accept it.",
  none: "Every connector on the checked list is already in this space.", installed: "Installed", notInstalled: "Not installed", use: "Use here", add: "Add", adding: "Adding",
  notAdded: (why: string) => `Not added: ${why}`,
  namedNotStarted: (title: string, why: string) => `${title} is in this space now. Its install card could not be started: ${why}`,
};
export const PLUGINS = {
  title: "Connectors",
  list: "connectors",
  none: "This space suggests no connectors.",
  noneSet: "No connector is set up in this space yet. Add one and its widgets appear on the dashboard.",
  add: "Add a connector",
  addOne: "Add",
  checked: "Checked list",
  notInstalled: "Checked list · not installed",
  unlisted: "Not on the checked list yet",
  registry: "Registry · not on the checked list yet",
  /** Which chats use the space's plugins (`kernel/lib/chatPlugins.ts`, the rule a chat's run is offered by). */
  rule: "Which chats use them",
  ruleLine: (title: string, everywhere: string): string => `Chats in ${title} use this space's connectors${everywhere ? ` and ${everywhere}, which every chat uses` : ""}. `
    + "Any other chat asks you before it uses one of this space's, unless you set it for every chat.",
  where: (title: string): string => `Which chats use ${title}`,
  only: "This space", every: "Every chat",
  onlyHint: "Only chats in this space use it; another chat asks you first", everyHint: "Every chat uses it, in any space or none",
};

export const OPENED = {
  label: "About memory areas",
  says: "Every chat can find a space's memory unless you seal it; areas that were private stay sealed.",
  seal: "Seal an area",
  dismiss: "Got it",
};
export const INDEX = {
  title: "Spaces",
  subtitle: "A space is a workspace for one part of your life. Make one from a template.",
  add: "New space",
  yours: "Your spaces",
  empty: "No spaces yet. Chat works without one.",
  templates: "Templates",
  note: "A template only pre-picks community connectors and widgets. You review each install card.",
};
export const NEW = {
  title: "New space", subtitle: "Templates pre-pick community connectors. Nothing installs until you accept each card.",
  pick: "1 · Pick a template", picks: (name: string) => `2 · What ${name} pre-picks`, sources: "3 · Sources and memory", name: "Name",
  memory: "Memory", memoryNote: "Its own area. Pinned and About-you facts are shared.", own: "Own area", cancel: "Cancel", create: "Create space", creating: "Creating",
  next: "Install card next", installed: "Installed", elsewhere: "Add it from Connectors", none: "Add connectors from the Connectors page after you create it.", unlisted: "Not on the checked list yet", choose: "Choose folders",
  foldersWhere: "You choose them with the Files connector: on its install card, or on its page once it is installed.",
};
/** Where a pick comes from, as the prototype badges it. */
export const BADGE: Record<string, string> = { checked: "Checked list", registry: "MCP Registry", package: "Agent Plugin", github: "GitHub · high" };

/** The documents section of a space that reads folders (`Documents.tsx`): the prototype's words where the product keeps the promise. A search reads the index and no model reads a
 *  file; a PDF, an image and an Office file are listed by name and their text is Later. */
export const DOCS = {
  ask: { title: "Ask across your documents", label: "Ask about your documents", placeholder: "e.g. When does my warranty expire?", send: "Search",
    note: "The index and full text stay on this computer. A search reads the index: no model reads your files.", none: "No file says that.",
    still: "Still indexing: this covers what is indexed so far.", nameOnly: "Matched by name. Its text is not read.", asking: "Searching…" },
  banner: { reading: (done: number, total: number, pct: number | null) => `Indexing your folders · ${pct ?? 0}% (${done.toLocaleString()} of ${total.toLocaleString()} files)`,
    listing: "Listing your folders", sub: "You can search now. Answers include what is indexed so far." },
  folders: { title: "Folders", none: "No folder yet. Add one and indexing starts.", files: (n: number) => `${n.toLocaleString()} ${n === 1 ? "file" : "files"}`,
    waiting: "waiting to be listed", indexing: (pct: number | null) => `indexing ${pct ?? 0}%`, indexed: "indexed", failed: "could not be listed", blocked: "not read",
    mode: (mode: string) => (mode === "rw" ? "read-write" : "read-only") },
  types: { title: "File types", later: "Their text is read once an extractor is built.", laterNote: "PDFs, images and Office files are listed by name." },
  never: { title: "Never indexed", skipped: "Secret-looking lines are skipped even inside allowed folders.", edit: "Edit exclusions", own: "Yours", mine: "Added by you" },
  edit: { title: "Edit exclusions", hint: "Names and paths the index never lists or reads. The shipped ones stay.", add: "Add", placeholder: "e.g. *.bak or Documents/Old", save: "Save", cancel: "Cancel",
    remove: (p: string) => `Remove ${p}`, none: "You have added none.", saving: "Saving…", notSaved: (why: string) => notSaved(why), patternLabel: "A name or a path to leave out" },
  attention: { title: "Needs attention", none: "Nothing needs you.",
    not_listed: (n: number) => `${n} ${n === 1 ? "folder" : "folders"} could not be listed`,
    too_large: (n: number) => `${n} ${n === 1 ? "file was" : "files were"} too large to read — skipped`,
    unreadable: (n: number) => `${n} ${n === 1 ? "file" : "files"} could not be read — skipped` },
  recent: { title: "Recently changed", none: "Nothing has changed since the first listing.", new: "new", changed: "changed" },
  by: (plugin: string) => `from ${plugin}`,
};
