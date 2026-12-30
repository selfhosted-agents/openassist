/* The words a claim row is drawn with, on every page that lists claims: its label and what that means, where it came from, its day, what forgetting says, and the
 * line a verb is told in. Memory's own tabs and a space's Memory tab both read them from here, so a claim is worded once. */
import type { Claim, Remains } from "../../../contract/wire";

/** Where a chat a claim names is opened. */
export const CHAT = "/chat";

export const LABELS: Record<string, { word: string; why: string }> = {
  own: { word: "yours", why: "You said it, or it came from your own files" },
  outside: { word: "from others", why: "From someone else: mail, calendar, a message" },
  "tainted-derived": { word: "from a web page", why: "Built from a web page or other text you did not write" },
  imported: { word: "imported", why: "Carried in from a notes folder; where it came from was never measured" },
};

/** WHAT A CLAIM'S LABEL SAYS OF IT. `tainted-derived` measures what the run that wrote the claim had read, not where its words came from: a web page is the usual cause, but a claim built on another fact, or
 *  one memory upkeep or a notes folder wrote, took the label from a note that carried text its owner did not write, and "from a web page" would be a name for the wrong thing. A claim written in a chat keeps the
 *  label's own words: the run read outside text there, and a page is the likeliest. The one exception is a claim the server marked as the assistant's own reply in a chat that read none (`extract.ASSISTANT_WORDS`):
 *  nothing from outside was read there, so no page is named. The label itself is the same: it is not the owner's word until they keep it. */
export const NOTE_TAINT = { word: "from outside text", why: "Built from a note that held text you did not write" };
/** How the extraction writes it: its own source form and nothing looser, so a line that merely says so elsewhere is still "from a web page". */
const ASSISTANT_SOURCE = /^(?:\[[a-z-]+\]\s*)?(?:in area [a-z][a-z0-9_-]*,\s*)?extracted from conversation [\w-]+, assistant's reply\b/;
export const ASSISTANT_SAID = { word: "assistant's words", why: "The assistant said it in a chat that read no outside text. It is not yours until you keep it" };
export function labelWords(claim: Pick<Claim, "label" | "source" | "chat" | "parent">): { word: string; why: string } | undefined {
  const said = LABELS[claim.label];
  if (claim.label !== "tainted-derived") return said;
  if (ASSISTANT_SOURCE.test(claim.source)) return ASSISTANT_SAID;
  return claim.parent || ["note", "folder"].includes(sourceLine(claim).icon) ? NOTE_TAINT : said;
}

/** The kind of place a claim came from, as a word, and the glyph that goes with it. */
export const SOURCE_ICON = { chat: "chat", note: "doc", folder: "folder", you: "pen" } as const;

/** Each store a forget counts, as one and as many; the server's `claim_actions.STORES` names them. */
const UNITS: Record<string, [string, string]> = {
  chats: ["past chat", "past chats"], index: ["search entry", "search entries"], traces: ["run trace", "run traces"],
  snapshots: ["snapshot", "snapshots"], "undo log": ["undo record", "undo records"],
};
const listed = (parts: string[]) => (parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts[0] ?? "");
const counted = (store: string, n: number) => `${n} ${(UNITS[store] ?? [store, store])[n === 1 ? 0 : 1]}`;

export const FORGET = {
  title: "Forget this?",
  also: "Also forgotten, because they were built from it",
  nothing: "Nothing else was built from it.",
  stays: (source: string) => `Its source stays (${source}). Undo brings it back.`,
  cancel: "Cancel",
  confirm: (n: number) => (n ? `Forget ${n + 1} items` : "Forget"),
  phrases: "Words to look for, one a line",
  recount: "Count again",
  where: "Where these words still are",
  held: (store: string, n: number | null) => (n === null ? `${UNITS[store]?.[1] ?? store}: could not check` : counted(store, n)),
  literal: "Exact words in any case: other spellings are not found.",
  untouched: (names: string[]) => `Not searched, and never changed: ${listed(names)}.`,
  findable: "Forget takes it out of memory only: the assistant can still find these words by searching past chats.",
  /** The toast after a forget: never "forgotten" alone while a store still holds the words. */
  done: (remains?: Remains) => {
    if (!remains) return "Forgotten from memory. Where else its words are was not counted.";
    const still = remains.held.filter((h) => h.count).map((h) => counted(h.store, h.count as number));
    const unread = remains.held.filter((h) => h.count === null).map((h) => UNITS[h.store]?.[1] ?? h.store);
    return ["Forgotten from memory.", still.length ? `Still in ${listed(still)}.` : "Its words were found nowhere else searched.",
      unread.length ? `Could not check ${listed(unread)}.` : ""].filter(Boolean).join(" ");
  },
} as const;

export const SAID = {
  pinned: "Pinned. It goes with every turn.", unpinned: "Unpinned.", reworded: "Reworded.",
  moved: "Moved.", added: "Added.", already: "Already there.",
  undone: "Undone.", reverted: "Reverted.",
} as const;

/** The day a claim carries, as a person says it. */
export function dayWords(day: string | null, now = new Date()): string {
  if (!day) return "";
  const at = new Date(`${day}T12:00:00`);
  if (Number.isNaN(at.getTime())) return day;
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
    - new Date(at.getFullYear(), at.getMonth(), at.getDate()).getTime()) / 86_400_000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return at.toLocaleDateString(undefined, { month: "short", day: "numeric",
    ...(at.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
}

/** The marks a source carries after its label, in any order: the claim a pin copies or a promotion was built on, and the area of the space a line was written from. */
const MARK = /^(?:(?:pin of|built on) [0-9a-f]+|in area [a-z][a-z0-9_-]*),\s*/;

/** A claim's source as the row says it. A chat it names is a link; a note it was lifted from is a word. */
export function sourceLine(claim: Pick<Claim, "source" | "chat">): { icon: keyof typeof SOURCE_ICON; text: string; chat: string | null } {
  if (claim.chat) return { icon: "chat", text: claim.chat.title || "a chat", chat: claim.chat.id };
  let bare = claim.source.replace(/^\[[a-z-]+\]\s*/, "");
  for (let marks = 0; marks < 4 && MARK.test(bare); marks++) bare = bare.replace(MARK, "");
  const first = (bare.split(",")[0] ?? "").trim().toLowerCase();
  if (first.startsWith("extracted from conversation")) return { icon: "chat", text: "a past chat", chat: null };
  if (first.startsWith("you") && /memory page/.test(bare)) return { icon: "you", text: "you, here", chat: null };
  if (first.startsWith("you")) return { icon: "chat", text: "you, in a chat", chat: null };
  if (first.startsWith("curation")) return { icon: "note", text: "memory upkeep", chat: null };
  if (first.startsWith("compaction")) return { icon: "chat", text: "a long chat", chat: null };
  if (first.startsWith("export")) return { icon: "folder", text: "a notes folder", chat: null };
  return { icon: "note", text: /^[a-z][a-z ]{0,23}$/i.test(first) ? first : "a note", chat: null };
}
