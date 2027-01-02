/* The sentences the Plugins page says for the states the console reports. A code or a state is a
 * word that stays the same when its sentence is reworded; the sentence is drawn from here. */
import { cap } from "../../kernel/ui/AllowWarning";
import type { CallLine, Mode, Posture, Tool, ImageRef } from "./types";
import type { CardTool, PluginCard } from "../../contract/wire";

/** The sentinel's reason for a plugin it reads as off, one line per code. */
export const OFF_SAYS: Record<string, string> = {
  files_not_whole: "off · a file of it is missing or not whole",
  spec_refused: "off · its spec or tool list is one the safety check refuses",
  settings_refused: "off · its settings are not what the console writes",
  host_not_admitted: "off · reaches a host this machine does not admit",
  reload_pending: "off · waiting for a reload",
};

/** A plugin off for a host: the sentinel's code names why, and the row names the hosts. Nothing here offers to admit one. */
export const offForHosts = (hosts: string[]) => `off · this machine does not admit ${hosts.join(", ")}, so it stays off`;

export const DRIFT_SAYS = "its tools changed since the pin · see the card";

/** The steps an install reports, as the page says them. */
export const STEP_WORDS: Record<string, string> = {
  resolving: "Resolving", pulling: "Pulling the image", checking: "Checking its tools", card: "Your card",
};

/** An install whose card is filed and waits for the owner: what the row says, linking to the card, in place of the last step it ran. */
export const WAITING_OK = "Waiting for your OK";

/** What an installed plugin's card says before its example asks (the checked list's, at most `ASKS_SHOWN`): the "now try this" step. */
export const TRY_ASKING = "Try asking";
export const ASKS_SHOWN = 2;

export const SENTINEL_SILENT = "the safety check did not answer, so this is what its files say";

export const calls = (n: number) => `${n} call${n === 1 ? "" : "s"} today`;

/** A version is `v2.0.3`; a plugin checked by digest has no version, and its digest prints as it is. */
export const versionWord = (version: string) => (version.startsWith("sha256:") ? version : `v${version}`);

/** What an update on offer is to: its version, or, when the checked list carries the version the plugin already has (the build under it changed and the label did not), nothing to name. */
export const updateTo = (installed: string | undefined, to: string): string | null => (installed === to ? null : versionWord(to));

/** What the chip beside an update says, and what its tap does. A version that differs names itself; one that does not is a build under the same label, and says so, since "Update available"
 *  beside the version the plugin already has reads as nothing to do. Nothing changes until the owner agrees: a build that can do more arrives as a card first. */
export const OFFER_SAME = "Update ready";
/** The same offer on the list's row, under the plugin's name. */
export const OFFER_SAME_ROW = "update ready";
export const OFFER_WHY = "Updating shows what the new build can newly do, and nothing changes until you agree.";

/** The three positions of a tool and what each does in a few words; the order is the switch's. */
export const POSITIONS: { key: Posture; label: string; hint: string }[] = [
  { key: "allow", label: "Allow", hint: "runs without asking you" },
  { key: "ask", label: "Ask", hint: "asks you first" },
  { key: "off", label: "Off", hint: "turned off" },
];
export const POSITIONS_LEGEND = "Allow runs it · Ask asks you first · Off turns it off";
/** A tool held at Ask for good (`ask_only`) has no Allow: it is Ask or Off. */
export const POSITIONS_ASK_OR_OFF = POSITIONS.filter(({ key }) => key !== "allow");
/** What a tool held at Ask for good says under its switch: a send to people, or (the checked list's own hold) any other tool. */
export const askOnlyLine = (tool: { direction: string; does?: string }) => (tool.direction === "send" || tool.does === "send" ? "Sends to people: always asks." : "Always asks.");

export { cap } from "../../kernel/ui/AllowWarning";

/** A write the server answered and a later read did not show: the read is what the plugin holds. */
export const stale = (held: Posture, wrote: Posture) => `Not saved: it reads ${cap(held)}, not ${cap(wrote)}, when read again.`;

/** The owner's own sentence for a tool they switched off. */
export const OFF_TOOL = "Off: the assistant can't use this tool.";
/** A tool the checked list holds Off for good (`off_only`): drawn in place of its switch. */
export const OFF_ONLY = "Off — locked by the checked list";
/** A tool the sign-in was not granted the permission for: off whatever the owner set, which comes back when the permission does. */
export const NOT_GRANTED = { pill: "Off · not granted", kept: (position: string) => `Your setting, ${position}, comes back when it is granted.`, grant: "Grant" };
export const refusedBy = (lever: string) => `refused: your ${lever} lever is set to deny`;

export const PUBLISHER: Record<string, string> = { checked: "checked list", ours: "ours", other: "unchecked" };

export const LEGS = ["private", "untrusted", "exfil"] as const;

/** The same label in a sentence a person reads, for the title of a tool's name on the plugin's page: the install card draws the label as it tags the tool, and this page leaves it
 *  off the row (the row is the tool's plain title, what it does, and its name in mono) and keeps it one hover away. */
export function serverSays(tool: Pick<Tool, "annotations" | "direction">, checked: boolean): string {
  const { annotations } = tool;
  if (annotations.destructiveHint) return "its server calls it destructive";
  /* Off the checked list a read-only label is not believed (`core/plugins/domain/effects.py`, UNCHECKED_READ): the tool is held as a write. */
  if (annotations.readOnlyHint) return !checked && tool.direction !== "read" ? "the server says read-only; not checked" : "its server calls it read-only";
  return "its server does not say what it does";
}

/** An install card's tool whose text held invisible characters (`CardTool.hid`). */
export const HID = "its text hid invisible characters, which the assistant is not shown";

export const MODE_WORD: Record<Mode, string> = { ro: "read-only", rw: "read-write" };
export const HIGH_FOLDERS = "A high tier is given its folders read-only.";
/** The anchor of the Files card, which a refused folder links to. */
export const FILES_ID = "plugin-files";

/** Directions in the order a person weighs them: what only looks, what changes, what leaves. */
export const DIRECTIONS = ["read", "write", "send"];

/** The rules that mean a tap paid for the call. */
const TAPPED = new Set(["approved-by-owner", "approved-for-this-task"]);

/** A call's tool without the plugin's prefix on the wire, which the page already names. */
export const toolOf = (wire: string, plugin: string) => (wire.startsWith(`mcp__${plugin}__`) ? wire.slice(`mcp__${plugin}__`.length) : wire);

/** What a gateway row says of a call, in the owner's words: allowed, asked and approved, or refused with the sentence for its rule (the rule
 *  itself when core has none). A decision this page has no word for is shown as the gateway wrote it. */
export function outcome(line: CallLine): { word: string; refused: boolean; why: string } {
  if (line.decision === "deny") return { word: "refused", refused: true, why: line.plain || line.rule || "" };
  if (line.decision === "allow") return { word: TAPPED.has(line.rule ?? "") || line.approval_id ? "asked and approved" : "allowed", refused: false, why: "" };
  return { word: shown(line.decision || "—"), refused: false, why: "" };
}

/** A held call is the card waiting, which the Plugins list counts; it is a call when it runs or is refused, in a row of its own. */
export const isCall = (line: CallLine) => line.decision !== "need_approval";

export const NO_CALLS = "No calls yet.";

/** The install card's Space section, in the words a person says it (`Space.tsx`). The exact reads are the card's own lines, one fold down. */
export const SPACE = {
  intro: "It keeps its notes in an area of memory of its own, runs no code and installs nothing. It only reads: a read runs only when its tool is a read set to Allow, and never writes or sends.",
  package: "A package you add by its address",
  own: "from this space",
  today: " · also on Today",
  waits: (on: string) => `waits on ${on}, shows nothing yet`,
  from: (plugin: string) => `from ${plugin}`,
  feeds: { chats: "from this space's chats", memory: "from this space's memory", tasks: "from this space's tasks", files: "from your folders" } as Record<string, string>,
  reads: (plugins: string[]) => `It reads from ${plugins.length === 1 ? plugins[0] : `${plugins.slice(0, -1).join(", ")} and ${plugins[plugins.length - 1]}`}, each on its own clock.`,
  exact: (n: number) => `The exact ${n === 1 ? "read" : "reads"} · ${n}`,
};

/** What a sign-in that could not start says when the console gave no reason. */
export const NO_START = "Signing in could not start.";

/** The banner of a plugin whose sign-in is not held (`SignIn.tsx`). `unset` is the machine with no Google client set up: Settings is where the client is given, so it is the one place pointed at. */
/** The fold on a plugin's page that holds the OAuth client's setup steps (`SetupSteps`). */
export const SETUP_STEPS = { label: (provider: string) => `How to set up ${provider || "the"} sign-in on this machine` };

export const SIGN_IN = {
  title: "Sign in to start it.",
  needs: (provider: string) => `It needs your ${provider} account.`,
  unset: (provider: string) => `${provider} sign-in is not set up on this machine yet. Set it up in Settings, under Account and connected accounts, and then sign in here.`,
  button: (provider: string) => `Sign in with ${provider}`,
  openSettings: "Open Settings",
  again: (provider: string) => `Ask ${provider} again`,
  grantSend: "Grant send",
  asksAgain: (provider: string, level: string) => `${provider} will ask again, for ${level.toLowerCase()}.`,
  level: "How far to sign in",
  opened: (provider: string) => `Finish signing in to ${provider} in the tab that opened. This page reads again when you come back.`,
  notStarted: (why: string) => `Sign-in did not start: ${why}`,
};

/** Characters a reader cannot see or that move other text: controls, line and paragraph separators, bidi marks, embeddings, overrides and
 *  isolates, zero-width characters, tags. A call's arguments can carry them (the gateway keeps a right-to-left override in its digest). */
const hidden = (c: number) =>
  c < 0x20 || (c >= 0x7f && c <= 0x9f) || c === 0xad || c === 0x61c || c === 0x180e || (c >= 0x200b && c <= 0x200f) || (c >= 0x2028 && c <= 0x202e)
  || (c >= 0x2060 && c <= 0x206f) || c === 0xfeff || (c >= 0xfff9 && c <= 0xfffb) || (c >= 0xe0000 && c <= 0xe007f);

/** Text that came from a call, with each of those characters written out as `\u202E` so it is seen and moves nothing. Anything else is as it was. */
export const shown = (text: string) =>
  Array.from(text, (ch) => (hidden(ch.codePointAt(0) ?? 0) ? `\\u${(ch.codePointAt(0) ?? 0).toString(16).toUpperCase().padStart(4, "0")}` : ch)).join("");

/** The optional homelab pack: plugins that need a service on your own network, folded away under one group in the Marketplace and never suggested at first run. */
export const PACK = {
  title: "Homelab pack",
  line: "These need that service running on your own network, such as a Proxmox server or Home Assistant. Without it they cannot work.",
  count: (n: number) => `${n} connector${n === 1 ? "" : "s"}`,
};
/** The default catalog: what anyone can run. */
export const inPack = (entry: { pack?: string | null }): boolean => Boolean(entry.pack);

/** A plugin that declares folders and was given none. */
export const NEEDS_FOLDER = "Needs a folder";

/* The words of finding, adding and updating a plugin: the Marketplace's search of the MCP registry, the install's own page while it works, and the sheet Update opens.
 * One place, so the page that starts a job and the page that follows it name the same things the same way. */

export const MARKET = {
  search: "Search connectors by name, or paste a server's npx line, a package or a GitHub address",
  /** The line under the catalog: the registry is searched from the box above it, and the two typed sources are a tap away. */
  more: "Not here? Search the MCP registry by name, or add a",
  orRepo: "or a",
  noChecked: "Nothing on the checked list matches.",
  typed: {
    github: (repo: string) => `A GitHub repository: ${repo}`,
    package: "A package address",
    toGithub: "Add from GitHub",
    toPackage: "Add as a package",
  },
  packageHint: "Paste a package's address and the SHA-256 checksum of the build you trust.",
  githubHint: "Paste a GitHub repository, its release tag and the SHA-256 checksum of that release.",
  lineHint: "Paste the line a server's README gives. Nobody reviewed it: every tool starts at Ask, and its room reaches no host and no folder.",
};

/** The registry's half of the Marketplace (`RegistryResults`). */
export const REGISTRY = {
  title: "From the MCP registry",
  /** What the registry is and what adding from it means, before anything is typed. */
  intro: "Community MCP servers listed at registry.modelcontextprotocol.io, searched by name. None is checked by us: one you add starts at the high tier, every tool at Ask.",
  prompt: "Type a name to search the MCP registry.",
  short: "Type two letters or more to search the MCP registry.",
  searching: (q: string) => `Searching the MCP registry for “${q}”…`,
  failed: (why: string) => `Couldn't search the MCP registry: ${why}`,
  none: (q: string) => `Nothing in the MCP registry is named like “${q}”.`,
  found: (n: number, q: string, runs: number) =>
    `${n === 1 ? "1 server" : `${n} servers`} in the MCP registry ${n === 1 ? "matches" : "match"} “${q}”${n ? ` · ${runs === n ? (n === 1 ? "it can" : "all can") : runs === 0 ? "none can" : `${runs} can`} run here` : ""}.`,
  more: "The registry has more matches than it sends at once. Type more of the name to narrow them.",
  by: (publisher: string) => `by ${publisher}`,
  /** Who checked the publisher: the registry, when it was published, and nobody here. */
  byWhy: "The registry checked that the publisher controls this GitHub account or domain. Nobody here has reviewed the server.",
  source: "MCP registry · unchecked",
  cannot: (n: number) => `${n === 1 ? "1 that can't" : `${n} that can't`} run here yet`,
  deprecated: "deprecated by its publisher",
};

/** Where a job's wait goes, in the owner's words: what is downloaded or built, and from where. */
export function fetchingWords(image: ImageRef): { line: string; detail: string } {
  const short = image.digest ? `${image.digest.slice(0, 19)}…` : "";
  switch (image.kind) {
    case "oci": {
      const first = image.ref.split("/")[0] ?? "";
      const host = image.ref.includes("/") && (first.includes(".") || first === "localhost") ? first : "Docker Hub";
      return { line: `Downloading its container image from ${host}`, detail: [image.ref, short].filter(Boolean).join(" · ") };
    }
    case "npm":
      return { line: "Building it from its npm package. This usually takes 1–3 minutes", detail: image.ref };
    case "pypi":
      return { line: "Building it from its Python package. This usually takes 1–3 minutes", detail: image.ref };
    case "bundled":
      return { line: "Building it from the source this OpenAssist ships", detail: image.ref };
    default:
      return { line: "Fetching what it runs", detail: image.ref };
  }
}

/** The install's own page (`InstallPage`). */
export const JOB = {
  adding: (title: string) => `Adding ${title}`,
  addingSome: "Adding a connector",
  updating: (title: string) => `Updating ${title}`,
  /** The title once the job has ended without a card: it was cancelled, or an update wrote (or found nothing to write); the sentence under it says which. */
  stoppedAdding: (title: string) => `Stopped adding ${title}`,
  stoppedAddingSome: "Stopped adding a connector",
  stoppedUpdating: (title: string) => `Stopped updating ${title}`,
  updateDone: (title: string) => `${title}: update done`,
  /** What a step is doing, said beside how long it has taken. Pulling says what it fetches instead (`fetchingWords`). */
  stepLine: { resolving: "Reading where it comes from", checking: "Starting it in a sealed room to list its tools", card: "Writing your card" } as Record<string, string>,
  waited: (seconds: number) => (seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, "0")} s`),
  slow: "A first download or build can take a few minutes. You can leave this page: the install keeps going, and the Connectors list shows it.",
  /** Twenty seconds with no new line from the pull or build: quiet is said, so it is not taken for stuck. */
  quiet: (seconds: number) => `No new output for ${seconds} s. Still working.`,
  quietNpm: "Still working; npm can be quiet for a while.",
  showLog: "Show log",
  lastLines: "Its last lines",
  stepOf: (n: number, m: number) => `step ${n} of ${m}`,
  pulled: (percent: number) => `${percent}% downloaded`,
  cancel: "Cancel",
  cancelWhy: "Stops before anything is installed. A download already under way finishes on its own and is left unused.",
  cancelUpdateWhy: "Stops before anything is changed. A download already under way finishes on its own and is left unused.",
  cancelled: "Cancelled. Nothing was installed.",
  cancelledUpdate: (title: string) => `Cancelled. ${title} was not changed.`,
  notCancelled: (why: string) => `Not cancelled: ${why}`,
  failed: (title: string) => `Couldn't add ${title}`,
  failedSome: "Couldn't add this connector",
  failedUpdate: (title: string) => `Couldn't update ${title}`,
  tryAgain: "Try again",
  backToMarket: "Marketplace",
  backToPlugins: "Back to Connectors",
};

/** The sheet Update opens (`UpdateSheet`). */
export const UPDATE = {
  title: (title: string) => `Update ${title}?`,
  reading: "Reading what the update changes…",
  versions: (from: string, to: string | null) =>
    to === null ? `From ${versionWord(from)} to what its source names now.`
      : from === to ? `Same version, ${versionWord(from)}: a new build of it.` : `From ${versionWord(from)} to ${versionWord(to)}.`,
  program: "What it runs",
  sameProgram: "The same program. What changed is the checked list's entry for it.",
  rebuilt: "A new build of the source this OpenAssist ships, with the same packages under it.",
  reach: "What it can reach",
  reachSame: "Nothing new: no new host, secret, folder or permission.",
  reachMore: "More than now. It would also:",
  reachLater: "Known once the new build is fetched.",
  card: "Anything it can newly do comes to you as a card first, and nothing is written until you approve it.",
  tools: "Its tools are listed when the new build runs. A new tool that changes or sends something is on that card too. Your Allow, Ask and Off settings stay.",
  confirm: "Update",
  cancel: "Cancel",
  notStarted: (why: string) => `Not started: ${why}`,
};

/* The words the install card says in its own voice (`docs/specs/plugins.md`). Can and Can't are the console's lines over the
 * card's fields and arrive from the API; a tool's description is the server's, drawn as its words and never as these. */

export const WAITING = "Install · waiting for you";
export const WAITING_UPDATE = "Update · waiting for you";
export const INSTALLED = "Its sandbox starts the first time a chat needs it.";
/** A plugin the sentinel keeps off for a host it does not admit: installed, and not starting; nothing here offers to admit the host. */
export const installedOff = (hosts: string[]) => `Installed · off: this machine does not admit ${hosts.join(", ")}.`;
export const NOT_INSTALLED = "Not installed. Nothing was written.";
export const PICK_A_FOLDER = "Pick a folder.";
/** The Folders row of a card whose folders are added one by one (`many`): it takes none on the card, so the row says what happens, where it would have said "none". */
export const PICK_NEXT = { summary: "you pick next", body: "You pick a folder next, on the page that opens after Install. Until you do, it can see none." };
export const PASTE_TOKEN = "Paste the token.";
/** What a secret's field and row are called: the checked list's words when it gave some, else the secret's name, and whether Install waits for it. */
export const secretLabel = (s: { name: string; label?: string; optional?: boolean }) => `${s.label ?? s.name}${s.optional ? " (optional)" : ""}`;
/** The line under a token field, as the prototype says it. */
export const TOKEN_NOTE = "Goes straight to the Vault. The connector reads it as a file; you never see it again.";
export const tokenKept = (names: string[]) => `${names.length === 1 ? "Its token is" : "Its tokens are"} in the Vault.`;
export const tokenNotKept = (name: string, why: string) => `${name} was not kept: ${why}. The connector is installed; add it from the connector's page.`;
export const INFERRED = "No permission block from the publisher; what it may do is inferred.";
export const HIGH_TIER = "Every tool starts at Ask, even read-only ones.";
export const UNCHECKED = "Unchecked code.";
/** Before the one line a registry or package plugin says it is for: its own words, which the model reads in the tool catalogue. */
export const SAYS_OF_ITSELF = "In its own words:";
/** What the banner adds: the permissions are inferred only when the publisher gave no block, and the dependencies are unreviewed either way. */
export const UNCHECKED_WHY = { inferred: "Its permissions are inferred and its dependencies were not reviewed.", plain: "Its dependencies were not reviewed." };
/** A high-tier card whose publisher is neither the checked list nor ours: the one case the card can call unchecked. */
export const unchecked = (card: Pick<PluginCard, "tier" | "publisher">) => card.tier === "high" && card.publisher !== "checked" && card.publisher !== "ours";
/** `GET /approvals/{id}` does not carry why a card was withdrawn, so a withdrawn card says only that it was. */
export const WITHDRAWN = "Withdrawn or expired before it was answered.";
export const UNREADABLE = "This card could not be read, so it can only be denied.";

/** What a card waits for before Install is live, as the prototype says it: the section, or how many. */
export const openEvery = (left: string[]) => (left.length === 1 ? `Open ${left[0]}.` : `Open ${left.length} sections.`);

/** An Allow on a tool that is not a plain read waits for its warning, as `core/plugins/domain/effects.py::chosen` holds it. The card does not carry the server's
 *  annotations, so a read the server calls destructive anyway is told by `source`; the console still holds back an Allow it did not see confirmed. */
export const needsWarning = (tool: CardTool) => tool.direction !== "read" || tool.source.endsWith("destructive");

/** The reason the warning gives, in the words `core/plugins/app/postures.py::warning` gives it for a plugin's page: the tier, what the tool does, and whose it is. */
export function allowReason(card: Pick<PluginCard, "tier" | "source" | "publisher">, tool: CardTool): string {
  const kind = tool.direction === "send" ? "a send" : tool.source.endsWith("destructive") ? "a destructive" : "a write";
  const who = card.publisher === "checked" || card.publisher === "ours" ? "a checked publisher"
    : card.source.startsWith("registry:") ? "the MCP registry, where nothing was reviewed"
    : card.source.startsWith("line:") ? "a pasted line, where nothing was reviewed" : "a package, where nothing was reviewed";
  return `${card.tier}: ${kind} tool, from ${who}`;
}
export const SAVING = "Installed · saving its folder…";
/** The approval went through and the folder did not: the owner is told the install happened, and why the rest waits. */
export const unsaved = (why: string) => `Installed; its folder wasn't saved: ${why}`;
/** What the space's card says of the cards that were started beside it and cancelled with it. */
export const alsoCancelled = (titles: string[]): string => `The ${titles.length === 1 ? "card" : "cards"} it started for ${titles.join(", ")} ${titles.length === 1 ? "was" : "were"} cancelled too.`;
export const notInstalled = (why: string) => `Not installed: ${why}`;

/** What the card says in its own voice for an install and for an update of a plugin that is installed: the same card and the same tap. */
export type Words = { verb: string; yes: string; no: string; doing: string; keys: string; waiting: string; done: string; undone: string; failed: (why: string) => string };
export const INSTALL_WORDS: Words = { verb: "Install", yes: "installed", no: "not installed", doing: "Installing…", keys: "installs", waiting: WAITING, done: INSTALLED, undone: NOT_INSTALLED, failed: notInstalled };
export const UPDATE_WORDS: Words = {
  verb: "Update", yes: "updated", no: "not updated", doing: "Updating…", keys: "updates", waiting: WAITING_UPDATE,
  done: "Updated · its sandbox starts on the new pin on first use.", undone: "Not updated. Nothing was written.", failed: (why) => `Not updated: ${why}`,
};
/** A space is made, not installed, and has no room to start: its card is worded for a person making a page, and each plugin it suggests asks on its own card. */
export const SPACE_WORDS: Words = {
  verb: "Create space", yes: "created", no: "not created", doing: "Creating…", keys: "creates", waiting: "New space · waiting for you",
  done: "Created. Each connector it suggests asks you on its own card.", undone: "Not created. Nothing was written.", failed: (why) => `Not created: ${why}`,
};
export const wordsOf = (card: PluginCard): Words =>
  card.update ? UPDATE_WORDS : card.space ? SPACE_WORDS : card.unadmitted?.length ? { ...INSTALL_WORDS, done: installedOff(card.unadmitted) } : INSTALL_WORDS;

/** The head of the lines that say what an update lets the plugin do that it could not. */
export const grewSince = (from: string) => `Wider than ${from.startsWith("sha256:") ? from : `v${from}`}`;

/** `Folder Reader` for `folder-reader`: the same rule the Plugins list titles a row by. */
/** A name spelt as its maker spells it, where capitalising its first letter is wrong. */
export { titleOf } from "../../kernel/lib/pluginName";

const PACKAGE = "package:";

/** The host of a package's source (`package:https://host/path#sha256=…`), which is the one name the owner typed. */
const hostOf = (source: string) => {
  try { return new URL(source.slice(PACKAGE.length).replace(/#.*$/, "")).host; } catch { return "an address this card cannot read"; }
};

/** `mcp/folder-reader · v1.0.2 · checked list · pinned by digest`: a plugin checked at a digest has no version to print.
 *  A package says where it came from, that nobody reviewed it, and that its tarball's sha256 is what the owner pinned; its image's pin
 *  is then the image's own (`image pinned by lock`). */
export function sourceLine(card: Pick<PluginCard, "source" | "version" | "publisher" | "image" | "space">, { trust = true }: { trust?: boolean } = {}): string {
  if (card.space) return card.publisher === "checked" ? "A space from a built-in template" : "A space from a package nobody reviewed";
  const packaged = card.source.startsWith(PACKAGE);
  const digest = card.version.startsWith("sha256:");
  /* "checked at" is the checked list's word, and only while it vouches: a plugin it does not vouch for (a registry plugin, one the list dropped) is its bare digest. */
  const version = !digest ? `v${card.version}` : packaged ? `pinned at ${card.version}` : card.publisher === "checked" ? `checked at ${card.version}` : card.version;
  /* A pypi image's extra pins run in the room beside its ref, so they are on the line the owner approves. */
  const image = [card.image.ref, ...(card.image.extra ?? [])].join(" + ");
  const pin = card.image.kind === "oci" ? "pinned by digest" : "pinned by lock";
  /* `trust: false` leaves the publisher's word out: a plugin's page says how far it is trusted once, in its own words (`Source.tsx`), and the line is its technical details. */
  if (card.source.startsWith("line:")) return [image, version, "a line you pasted", "not reviewed", pin].join(" · ");
  if (!packaged) return [image, version, ...(trust ? [PUBLISHER[card.publisher] ?? card.publisher] : []), pin].join(" · ");
  const sha = /#sha256=([0-9a-f]{64})$/.exec(card.source)?.[1];
  return [image, version, ...(digest || !sha ? [] : [`pinned at sha256:${sha.slice(0, 12)}`]), `package at ${hostOf(card.source)}`, "not reviewed", `image ${pin}`].join(" · ");
}

export const POSTURE: Record<string, string> = { allow: "Allow", ask: "Ask", off: "Off" };
export const ACCESS: Record<string, string> = { ro: "read-only", rw: "read-write" };

/** What a leg of the trifecta means, for the tag's tooltip. */
export const LEG_TITLES: Record<string, string> = {
  private: "it is given a secret or a folder",
  untrusted: "it reads text that came from outside",
  exfil: "anything it is given can leave through its host",
};

/** The same three legs as short words on a tool's row, and a direction as the prototype heads its groups. */
export const LEG_WORDS: Record<string, string> = { private: "given a secret or folder", untrusted: "reads outside text", exfil: "can send out what it is given" };
export const DIRECTION_WORDS: Record<string, string> = { read: "Reads", write: "Changes things", send: "Sends" };
/** The groups of a plugin's page, by what each tool does (`Tool.does`), in the order a person weighs them: what only looks, what changes, what leaves, what runs anything. */
export const DOES_WORDS: Record<string, string> = { read: "Reads", change: "Changes things", send: "Sends", run: "Runs commands" };
export const DOES_ORDER = ["read", "change", "send", "run"];
/** A group's tools counted in a sentence: "3 tools that change things". */
export const DOES_COUNT: Record<string, (n: number) => string> = {
  read: (n) => `${n} read${n === 1 ? "" : "s"}`, change: (n) => `${n} tool${n === 1 ? " that changes" : "s that change"} things`,
  send: (n) => `${n} tool${n === 1 ? " that sends" : "s that send"}`, run: (n) => `${n} tool${n === 1 ? " that runs" : "s that run"} commands`,
};

/** THE ONE RISK THAT MATTERS for a tool, said in its row and never in a hover: a command runs anything on the machines it reaches, a change can alter or
 *  delete, a send carries what it is given out, and a read of a plugin with a host brings back outside text. `where` names what the plugin reaches
 *  ("on host.example and 6 more"), empty for a plugin that reaches nothing. A read with nothing to fear says nothing. */
export function riskOf(tool: Pick<Tool, "does" | "direction" | "annotations" | "legs">, where: { on: string; files: boolean }): string {
  const does = tool.does ?? (tool.direction === "write" ? "change" : tool.direction);
  if (does === "run") return `Runs any command it is given${where.on ? ` ${where.on}` : ""}`;
  if (tool.annotations.destructiveHint && does !== "read") return "Can delete or overwrite things";
  if (does === "change") return `Changes things${where.on ? ` ${where.on}` : where.files ? " in the folders you gave it" : ""}`;
  if (does === "send") return `Sends what it is given${where.on ? ` ${where.on.replace(/^on /, "to ")}` : " out"}`;
  if (tool.legs.untrusted) return "Brings back text from outside";
  return tool.legs.private ? (where.files ? "Reads the folders you gave it" : "Reads with the key you gave it") : "";
}
/** A tool's name as a title: `read_multiple_files` is "Read multiple files". The name itself stays under it, small. The connector
 *  names it, so the prefix pattern has one way to match (`[^_]+` already takes a dash): a nested repeat backtracks exponentially. */
export const toolTitle = (name: string): string => {
  const words = name.replace(/^mcp__[^_]+__/, "").replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : name;
};

/** The card's "run <command> (npm <package>; its dependencies are not reviewed)" line, split: a plain sentence for the card and the exact command for its Details. The command
 *  stays on the card (an approval shows the exact action), one tap down, because a person who reads the plain line does not read an argv. Any other line, and a run line this
 *  shape does not fit, comes back null and is drawn as the server wrote it. */
export function runLine(line: string): { says: string; command: string } | null {
  const found = /^run (.+) \(npm ([^;()]+); its dependencies are not reviewed\)$/.exec(line);
  return found ? { says: `run the npm package ${found[2]}, whose own parts are not reviewed`, command: found[1]! } : null;
}

export const providerOf = (provider: string) => provider.charAt(0).toUpperCase() + provider.slice(1);

export const minutes = (seconds: number) =>
  seconds < 60 ? `${seconds} seconds` : `${Math.round(seconds / 60)} minute${Math.round(seconds / 60) === 1 ? "" : "s"}`;

/** A flow whose service or scopes are not ones the card showed is not offered: a label must name what its link opens. */
export const unmatched = (name: string) => `${name} could not be matched to a service the card showed, so no sign-in is offered.`;

/** What a skill on the install card says beside its name: whether it loads, whether it would apply to every conversation, and the tools it may use. */
export function skillLine(s: { loaded: boolean; always?: boolean; allowed_tools?: string[]; verdict?: string; findings?: string }): string {
  const scan = s.verdict === "concern" ? ` · the safety scan flags it: ${s.findings}` : s.verdict ? " · the safety scan found nothing known to be dangerous" : "";
  if (!s.loaded) return `scripts listed, not loaded${scan}`;
  const uses = s.allowed_tools?.length ? `may use ${s.allowed_tools.join(", ")}` : "may use this connector's tools only";
  return `${s.always ? "applies to every conversation" : "loaded when a request needs it"} · ${uses}${scan}`;
}
/** A plugin page whose name nothing has: no head from the address, and the way back. */
export const PLUGIN_GONE = { title: "Connectors", says: "No connector by that name.", hint: "It may have been removed.", open: "Open Connectors" };
