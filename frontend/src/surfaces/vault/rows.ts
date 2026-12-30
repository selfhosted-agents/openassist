/* What the Vault lists: every secret the vault holds, set against what the installed plugins name. A typed token a plugin names is a row even when
 * the vault holds none (it reads Missing and offers Add); a held name no installed plugin names is still listed, because it is the only place its
 * owner can forget it. The vault keeps one entry per name, so two plugins that name the same secret share it, and a forget stops both. A plugin whose
 * page could not be read is `Unread`: it may name a secret this list cannot attribute, so while there is one, what a forget stops is said to be
 * unknown and never "nothing". A value is never read: the vault's answer is a state and a time. */
import { when } from "../../kernel/lib/format";
import { visible } from "../../kernel/lib/visible";
import type { KeyRefused } from "../../kernel/lib/keyRefused";
import type { PluginDetail } from "../plugins/types";

export type Kind = "secret" | "api_key" | "oauth" | "oauth_token" | "password" | "box_credential" | "channel";

/** The fields of one `GET /vault` entry this list reads. */
export type Held = { kind: string; service: string; scoped_to: string[]; state: "held" | "revoked" | "unreadable"; last_used_ms: number | null };

export type Who = { name: string; title: string };

/** A plugin whose page did not read, and the server's sentence for it. */
export type Unread = { plugin: Who; says: string };

export type SecretRow = {
  key: string;
  kind: Kind;
  secret: string;
  /** The plugin this row is under; null for a held name no installed plugin names. */
  plugin: Who | null;
  /** Every installed plugin that names the secret: the ones a forget stops. */
  users: Who[];
  state: "held" | "unreadable" | "missing";
  lastUsedMs: number | null;
  /** A plugin could not be read, so `users` may be short: it is the plugins known to name the secret. */
  unsure: boolean;
  /** The plugin's latest call found this key refused (`PluginDetail.key_refused`, the field its row and page read too). Only on a held row of a plugin. */
  refused?: KeyRefused;
};

/** The word on a row's tag, per kind of entry. */
export const KIND_WORD: Record<Kind, string> = {
  secret: "token", api_key: "API key", oauth: "sign-in", oauth_token: "sign-in", password: "password", box_credential: "box credential",
  channel: "chat bot",
};

/** The kinds the vault replaces by name (`PUT /vault/{kind}/{name}`); a sign-in and the password have a door of their own. */
export const EDITABLE: readonly Kind[] = ["secret", "api_key"];

/** A plugin's sign-in is connected and not typed, so its row offers Reconnect (`POST /plugins/{name}/connect`) and no Replace or Forget. */
export const CONNECTABLE: readonly Kind[] = ["oauth"];

/** The kinds it forgets by name (`DELETE`): those, and a box's credential an earlier lane stored, which nothing reads or writes now, so Forget is the owner's way to clear it. */
export const FORGETTABLE: readonly Kind[] = [...EDITABLE, "box_credential"];

/** What an entry that is not a plugin's token is for, and where it is managed. */
export const OTHER_SAYS: Record<Exclude<Kind, "secret">, string> = {
  api_key: "Models · added to model calls for you",
  oauth: "a sign-in · connected here, never typed",
  oauth_token: "a sign-in · connected and disconnected in Settings",
  password: "the account password · changed in Settings",
  box_credential: "a box's credential from an earlier lane · nothing reads it now",
  channel: "a chat app's bot token · enrolled and removed in Settings, under Notifications",
};

/** The vault's kind for a token a plugin's room is lent, and the scope hostd gives the room mount: an unknown mount is also labelled `secret`. */
const ROOM = "room:";

export function secretRows(plugins: PluginDetail[], entries: Held[], unsure = false): SecretRow[] {
  const live = entries.filter((e) => e.state !== "revoked");
  const held = new Map(live.filter((e) => e.kind === "secret" && e.scoped_to.some((s) => s.startsWith(ROOM))).map((e) => [e.service, e]));
  const named = plugins.flatMap((p) =>
    (p.secrets ?? []).filter((s) => s.kind === "token").map((s) => ({ secret: s.name, plugin: { name: p.name, title: p.title } })));
  const users = (secret: string) => named.filter((n) => n.secret === secret).map((n) => n.plugin);
  const refusedOf = new Map(plugins.flatMap((p) => (p.key_refused ? [[p.name, p.key_refused] as const] : [])));
  const row = (secret: string, plugin: Who | null): SecretRow => {
    const entry = held.get(secret);
    const refused = plugin && entry?.state === "held" ? refusedOf.get(plugin.name) : undefined;
    return { key: `${plugin?.name ?? ""}:${secret}`, kind: "secret", secret, plugin, users: users(secret), lastUsedMs: entry?.last_used_ms ?? null, unsure,
      state: entry ? (entry.state === "held" ? "held" : "unreadable") : "missing", ...(refused ? { refused } : {}) };
  };
  const orphans = [...held.keys()].filter((secret) => !named.some((n) => n.secret === secret));
  /* A plugin's sign-in is a row of its own, held or not; the vault's own entry for the same grant is the same sign-in, so it is not listed twice. */
  const grants = plugins.flatMap((p) => (p.secrets ?? []).filter((s) => s.kind === "oauth").map((s) => ({ plugin: { name: p.name, title: p.title }, grant: s.name, held: s.held })));
  const signins = grants.map((g): SecretRow => ({ key: `oauth:${g.plugin.name}:${g.grant}`, kind: "oauth", secret: g.grant, plugin: g.plugin, users: [g.plugin],
    lastUsedMs: live.find((e) => e.kind === "oauth_token" && e.service === g.grant)?.last_used_ms ?? null, unsure, state: g.held ? "held" : "missing",
    ...(g.held && refusedOf.has(g.plugin.name) ? { refused: refusedOf.get(g.plugin.name)! } : {}) }));
  /* THE VAULT LISTS WHAT PLUGINS AND MODELS ARE LENT: the account password is no plugin's secret and is changed in Settings, so it is not a row here. */
  const others = live.filter((e): e is Held & { kind: Exclude<Kind, "secret"> } => Object.prototype.hasOwnProperty.call(OTHER_SAYS, e.kind) && e.kind !== "password")
    .filter((e) => !(e.kind === "oauth_token" && grants.some((g) => g.grant === e.service)))
    .map((e): SecretRow => ({ key: `${e.kind}:${e.service}`, kind: e.kind, secret: e.service, plugin: null, users: [], lastUsedMs: e.last_used_ms, unsure,
      state: e.state === "held" ? "held" : "unreadable" }));
  return [...named.map((n) => row(n.secret, n.plugin)), ...signins, ...orphans.map((secret) => row(secret, null)), ...others];
}

const list = (titles: string[]) => (titles.length < 2 ? titles.join("") : `${titles.slice(0, -1).join(", ")} and ${titles[titles.length - 1]}`);

/** What a forget stops, named from the plugins that name the secret; a running room keeps the file it was lent until it stops. */
export function forgetSays(row: SecretRow): string {
  if (row.kind === "box_credential") return "Nothing reads it now, so nothing stops working.";
  if (row.kind === "oauth") return `${visible(row.plugin?.title ?? row.secret)} cannot start until it is connected again.`;
  if (row.kind === "api_key") return `Chat cannot use ${visible(row.secret)} until you add its key again. Its approved host stays.`;
  if (!row.users.length) return row.unsure ? "A connector that could not be read may name it, so something may stop working." : "No installed connector names it, so nothing stops working.";
  return `${list(row.users.map((u) => visible(u.title)))} cannot start until you add it again.${row.unsure ? " A connector that could not be read may need it too." : ""}`
    + " A sandbox that is running keeps its copy until it stops.";
}

export const SCOPE = "a file in its sandbox, lent when it starts";
export const scopeNone = (unsure: boolean) => (unsure ? "a connector that could not be read may name it" : "no installed connector names it");

/** When it was last read, in the words the line uses. */
export const lastUsed = (ms: number | null) => (ms ? `last used ${when(ms)}` : "never used");
