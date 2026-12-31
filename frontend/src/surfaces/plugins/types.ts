/* What the Plugins pages read: `GET /plugins`, `GET /plugins/checked`, `GET /plugins/install/{job}`,
 * `GET /plugins/{name}`, `GET /plugins/{name}/removal` and `GET /audit?plugin=` (`docs/specs/plugins.md`). Only the fields a row or a line draws; a plugin whose install is
 * still on its way has a row with no servers, tools or calls, and one that is off has a page with no
 * tools, so those are optional here and drawn only when present. */
import type { LanEntry } from "../../contract/wire";
import type { KeyRefused } from "../../kernel/lib/keyRefused";
import type { ChangeLine } from "../../kernel/ui/ChangeLines";

export type PluginState =
  | "installing" | "needs_accept" | "needs_secret" | "needs_reconnect" | "installed"
  | "updating" | "drift" | "failed" | "off";

export type PluginServer = {
  name: string; tools_total: number; tools_allow: number; tools_ask: number; tools_off: number;
  /** What the room runs: the Source card's line. Absent on a plugin whose files are not whole. */
  image?: { kind: string; ref: string; digest?: string; extra?: string[] };
};

export type Plugin = {
  name: string;
  title: string;
  state: PluginState;
  version?: string;
  /** The checked list's one line about it, for a plugin it vouches for. */
  blurb?: string;
  /** One or two things to ask once it is installed, from the checked list; the card shows them. */
  examples?: string[];
  /** Where it came from, as the install was asked for it: `checked:<name>`, `registry:<name>` or `package:<https url>#sha256=<hex>`. */
  source?: string;
  /** `checked` while the checked list vouches for the build installed. */
  publisher?: string;
  tier?: string;
  tier_reason?: string;
  /** The sentinel's reason, on an `off` row: a word that stays the same when its sentence is reworded. */
  code?: string;
  /** On an `off` row whose code is `host_not_admitted`: the hosts of its spec that this machine does not admit. */
  unadmitted?: string[];
  /** The sentinel could not be asked, so `state` is what the plugin's files say. */
  sentinel?: "unreachable";
  servers?: PluginServer[];
  calls_today?: number;
  /** When the gateway last recorded a call of it (a chat's, a task's, a space's watch or a Test), within the days its record keeps. */
  last_call_ms?: number | null;
  waiting?: number;
  /** An install still on its way: the job whose page follows it. */
  job?: string;
  step?: string;
  /** The checked list names another pin than the one this plugin was accepted at: an offer, which runs only when the owner taps Update. */
  update?: { to: string };
  /** It declares folders and was given none, so it can reach nothing yet: its row and Today say "Needs a folder". */
  needs_folder?: boolean;
  /** Its latest call that answered was refused for its key (a 401 or a 403): when, which tool, and `sign_in` for a plugin that signs in rather than holding a
   *  typed key. Gone once a call answers or a new key is stored (`core/plugins/adapters/keys.py`). Every page that draws the plugin says it from this field. */
  key_refused?: KeyRefused;
};

/** One entry of the checked list, as the Add picker reads it. */
export type Checked = { name: string; title: string; tier: string; version: string; installed: boolean; blurb?: string;
  /** The repository it is maintained at, as the list names it. */
  by?: string;
  /** The optional pack it belongs to: `homelab` for one that needs a service on your own network. Absent or null: the default catalog anyone can run. */
  pack?: string | null };

/** What a plugin runs, as its spec or the checked list names it: an `oci` image pulled by digest, an `npm` or `pypi` package built here, or `bundled` source of this build. */
export type ImageRef = { kind: string; ref: string; digest?: string; extra?: string[] };

/** `says`: what an update that grew nothing wrote, which has no card to follow. `kind` says whether it installs or updates; `name` and `title` are the plugin's once they are
 *  known (a package's only once it is read); `image` is what it fetches or builds; `started_ms` and `step_ms` are when the job and its step began; `cancellable` while a cancel
 *  is still safe (before its card step). */
export type InstallJob = {
  state: string; step: string; card_id?: number; error?: string; says?: string;
  kind?: "install" | "update"; name?: string; title?: string; image?: ImageRef; started_ms?: number; step_ms?: number; now_ms?: number; cancellable?: boolean;
  /** The job's own id, which the page that follows it adds: the job's read does not repeat its address. */
  id?: string;
  /** Present while the card waits, when the plugin's tools alone would fill the default local model's window (`core/api/v1/plugins_fit.py`): the model and the window it holds. */
  fit?: { model: string; window: number; tools: number };
  /** What the broker's pull or build has streamed so far (`core/rooms/domain/progress.py`), in the chat's `tool_progress` shape: the last lines (untrusted
   *  text, drawn as text), how many came in all, a pull's bytes and percent, a build's `[n, m]` step. While it pulls, and after a failure. */
  progress?: InstallProgress;
};
export type InstallProgress = { tail: string; lines: number; bytes: number; percent: number | null; step: [number, number] | null; failed?: boolean };

/** One server a search of the MCP registry found (`GET /plugins/registry?q=`): who published it (the GitHub account or the domain its name proves), its own words, and
 *  whether it installs here, `why` not when it does not. `plugin` is the name it would have here, and `installed` whether it already is. */
export type RegistryHit = {
  name: string; source: string; title: string; publisher: string; description: string; version: string; repository: string;
  installable: boolean; why?: string; status?: string; plugin?: string; installed?: boolean;
};
export type RegistrySearch = { query: string; servers: RegistryHit[]; more: boolean };

/** What a tap on Update would change (`GET /plugins/{name}/update`): the version and image it moves between, and what the checked entry now lets it do over the
 *  accepted spec, in the card's own lines. `to` and `grows` are null where nothing can be told before the new build is fetched. */
export type UpdatePreview = {
  name: string; title: string; from: { version: string; image: ImageRef }; to: { version: string; image?: ImageRef } | null; grows: string[] | null;
};

export type Posture = "allow" | "ask" | "off";
export type Mode = "ro" | "rw";

/** The three legs of the lethal trifecta a tool has. */
export type Legs = { private: boolean; untrusted: boolean; exfil: boolean };

/** What a tool does, as the page groups tools (`core/plugins/domain/effects.py::does`): it only reads, changes something, sends something, or runs commands. */
export type Does = "read" | "change" | "send" | "run";

export type Tool = {
  name: string;
  /** The first line of the server's description, cut: the only part of its text the page repeats. */
  description: string;
  direction: string;
  /** The group the page draws it in; a read is the sealed direction's alone. Absent from a console older than the field: the page groups by direction then. */
  does?: Does;
  /** The four hints as booleans, and none of the server's text. */
  annotations: Record<string, boolean>;
  posture: Posture;
  default_posture: Posture;
  legs: Legs;
  /** The class lever the owner set to deny, which refuses this tool whatever its position. */
  refused_by?: string;
  /** Why the tool is off though the owner's position (`posture`) is not: the sign-in was not granted a permission it needs. The position comes back when the grant does. */
  not_granted?: string;
  /** The one tap that grants what this tool lacks, as the body of `POST /plugins/{name}/connect`: a named level above the owner's, or `add` after the provider cut the grant. */
  grant?: { level?: string; add?: string[] };
  /** Held Off for good by the checked list (`off_only`): no position but Off is ever written, so the page draws the lock and no switch. */
  off_only?: true;
  /** Held at Ask for good (`ask_only`: a send to people, or the checked list's own hold): the console refuses an Allow, so the switch offers Ask and Off. */
  ask_only?: true;
  /** A read at Allow: it has a Test (`POST /plugins/{name}/tools/{tool}/test`). Absent on every other tool. Its `form` is `fields` (`inputs`, every name an
   *  identifier) or `json` (the one JSON box: a name that is not an identifier, or too many fields or choices, is never drawn as a label). */
  testable?: true;
  form?: "fields" | "json";
  inputs?: TestInput[];
};

/** One field of a Test's form, from the tool's declared schema: its name and kind, never the server's words. `json` is a text box of any JSON value. */
export type TestInput = { name: string; kind: "string" | "number" | "integer" | "boolean" | "json"; required: boolean; choices?: (string | number)[] };

/** Text a tool's Test gives back, already written out by the card's character rules and cut at the answer's `limit`: `bytes` is its size before either. */
export type Outside = { text: string; bytes: number; truncated: boolean; lookalike?: true };

/** An answer as a person reads it (`core/plugins/domain/tooltest.py::outline`): a list's `count` and its first `rows`, or an object's `fields`, each a
 *  `[name, value]` pair already written out like the raw text. Outside text all the same. */
export type Outline = { count?: number; rows?: string[][][]; fields?: string[][]; more?: number };

/** `POST /plugins/{name}/tools/{tool}/test`'s answer: what the tool returned when it `worked` (with its `outline` when it was not plain words), else why not (`says`). */
export type Tested = { outcome: "worked" | "refused" | "failed" | "timed_out"; elapsed_ms: number; limit: number; result?: Outside; says?: Outside; outline?: Outline };

/** A path the plugin declared, with the owner's folder for it and the mode in force; `ceiling` is what it declared. A folder slot is a row with `many` (its
 *  `host_dir` is none: the slot is never a folder itself, and `max` is the most folders it takes), followed by one row for each folder the owner added to it,
 *  which names its `slot` and stands at `<slot>/<name>`. */
export type Folder = { path: string; mode: Mode; ceiling: Mode; host_dir: string | null; many?: boolean; max?: number; slot?: string };

/** The tier it was accepted at, the owner's override (null for none), the tier it is held to, and why: the server says each. */
export type Tier = { computed: string; override: string | null; in_force: string; reason: string };
/** The runtime its room asks for, the one it runs under now (null when the engine does not list it) and the engine's list (null: not asked). */
export type Runtime = { wanted: string; effective: string | null; listed: string[] | null };

/** A secret a plugin's spec names: a `token` is typed into the vault, an `oauth` grant is connected. `held` is the vault's own answer. */
export type Secret = { name: string; kind: "token" | "oauth"; held: boolean; optional?: boolean; label?: string; help?: string };

/** `GET /plugins/{name}`: the row, plus what the page draws. `tier` is the row's word on the list and an object here. */
export type PluginDetail = Omit<Plugin, "tier"> & {
  tier?: Tier;
  runtime?: Runtime;
  changes?: ChangeLine[];
  secrets?: Secret[];
  /** The services an `oauth` secret signs in to, by the provider's name: what the sign-in button is called by. `levels` are how far the owner may choose to sign in, narrowest first, each a part of the card (absent when the card has no choice to offer). */
  services?: { provider: string; scopes: string[]; levels?: { id: string; name: string; means: string; scopes: string[] }[] }[];
  tools: Tool[];
  /** The sign-in holds less than the card asked for: the sentence (`Limited: Google did not grant ...`, or `Read only (your choice)` when the grant is exactly the level the owner signed in at and Google granted all of it), the permissions left out and the secret a tap signs in again for. `needs_update`: this build of the plugin narrows nothing, so it is not usable on less (its state is `needs_reconnect`) until it is updated. */
  limited?: { says: string; scopes: string[]; secret: string; needs_update?: boolean; send?: string; level?: string };
  hosts?: string[];
  /** Hosts of the owner's own network its room may reach, each pinned to an address. Absent when it has none. */
  lan?: LanEntry[];
  skills?: { name: string; loaded: boolean }[];
  files?: Folder[];
  /** The update on offer is the one that gives the plugin a folder slot it lacks: it was installed before it could take more than one folder. */
  slot_on_offer?: boolean;
  card?: { can: string[]; cant: string[] };
  /** Why the rooms broker last refused to start it, since a start that worked: the broker keeps it and the page draws it. */
  last_refusal?: StartRefusal;
  /** The page's On/Off switch: false while every tool of it is Off (what `PUT /plugins/{name}/switch` writes, or the owner's own taps), true while any tool is Allow or Ask. */
  on?: boolean;
  /** Its image is being made ready again (`preparing`), or could not be (`failed`, with what to do). Absent when it is ready. */
  image?: ImageState;
};

/** `POST /plugins/{name}/prepare` and the page's `image`: a lost image being made ready again by the path an install uses. */
export type ImageState = { state: "preparing" | "failed"; says?: string };

/** One row of `GET /audit?plugin=`: the gateway's own record of a call as it wrote it, and on a refusal the sentence core adds for its rule. */
export type CallLine = {
  ts_ms?: number | null;
  trace_id?: string | null;
  /** The wire name, `mcp__<plugin>__<tool>`. */
  tool?: string | null;
  decision?: string | null;
  rule?: string | null;
  plain?: string | null;
  /** The call's arguments as a person reads them, cut at 240 bytes: written for a card and for a call a tap paid for. */
  input_digest?: string | null;
  approval_id?: string | null;
  /** Core recorded the turn this row names; false means a link to it would lead nowhere. */
  known?: boolean;
};
export type Calls = { lines?: CallLine[]; truncated?: boolean };

/** A line of what a removal does, written by core from fields and printed as it is. */
export type RemovalLine = { kind: string; name?: string; says: string };

/** `GET /plugins/{name}/removal`: what removing the plugin would do now, and why it cannot be done yet if a call of its is running. */
export type Removal = { name: string; blocked: { code: string; says: string } | null; goes: RemovalLine[]; stays: RemovalLine[] };

/** A step of the cleanup that did not happen, in a sentence for the owner. */
export type Left = { step: string; says: string };

/** `DELETE /plugins/{name}`: the page reads only what the cleanup left undone. */
export type Removed = { left: Left[] };

/** The broker's own words for a refused start: `at` is epoch milliseconds, `code` stays the same when the sentence is reworded, and
 *  `sentence` names the folder the owner gave. A plugin resting after repeated failed starts is `code: "resting"` and carries `until`, the
 *  time it rests to in epoch SECONDS (the wire's one time in seconds; `at` is milliseconds): the page draws it in the browser's own time. */
export type StartRefusal = { at: number; code: string; sentence: string; until?: number };

/** `PUT /plugins/{name}/switch {on}`: the plugin's tools as they now stand, and, when it was switched Off, a sentence on the rooms that were stopped or left to finish. */
export type SwitchAnswer = { on: boolean; says: string };

/** `POST /plugins/{name}/restart`: how many idle rooms were stopped and how many a running call was left to finish, in `says`'s own words. */
export type RestartAnswer = { stopped: number; busy: number; says: string };

/** `GET /folders?path=`: the names of the folders in `path` (the start for none) that a plugin may be given. `root` is where the picker starts and
 *  never goes above, `home` says it is the owner's home (drawn `~`), and `pickable` whether the folder itself may be taken: the broker lists them and
 *  judges each, so a name here is one a plugin may be given or a home to walk into, which is never taken. */
export type FolderList = { path: string; root: string; folders: string[]; truncated: boolean; pickable: boolean; home: boolean };
