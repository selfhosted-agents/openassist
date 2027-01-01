/* Memory's words, in one place: the tabs, the labels and what each means, the tiers of the Stored page. The prototype's sentences where the
 * product can keep the promise they make; a sentence the product cannot keep is not here. */
export { LABELS, SOURCE_ICON, FORGET, SAID, dayWords, sourceLine } from "../../kernel/ui/claims/words";
import type { MemoryChange } from "../../contract/wire";
import { notSaved } from "../../kernel/ui/feedback";

export const PATH = { stored: "/memory", held: "/memory/held", changes: "/memory/changes", read: "/memory/read",
  persona: "/memory/persona", notes: "/memory/notes", import: "/memory/import", chat: "/chat", plugins: "/plugins" } as const;

export const HEAD = {
  sub: "What it knows, where each item came from, and what it was handed. Tidy memory now previews tonight's tidy-up (merge repeats, retire what is stale); nothing changes until you confirm.",
} as const;

/** The tiers of the Stored page, in the order the owner reads them. `view` is what `GET /memory/claims` takes. */
export const TIERS = [
  { id: "pinned", view: "pinned", title: "Pinned", hint: "Always remembered" },
  { id: "about", view: "head", title: "About you", hint: "" },
  { id: "people", view: "people", title: "People", hint: "" },
  { id: "areas", view: "areas", title: "Areas", hint: "Homes, machines, projects" },
  { id: "recent", view: "days", title: "Recent", hint: "From your days, newest first" },
] as const;
export type Tier = (typeof TIERS)[number];

export const STORED = {
  title: "What OpenAssist knows about you",
  promise: "Every item shows where it came from. Forget one and whatever was built from it goes too.",
  search: "Search memory",
  scope: "Scope", allSpaces: "All spaces", noSpace: "No space",
  add: "Add a fact",
  /** What Add a fact does, beside its button. */
  addWhat: "Saves one line of yours in today's note; the nightly tidy-up files what lasts.",
  nothing: "Nothing matches.",
  first: { title: "Nothing is remembered yet.", hint: "Tell it something in a chat, or add a fact here." },
  showMore: "Show more",
} as const;

/** Each row is a label KEY and what it means: `LabelTag` looks the shown word up by key
 *  (`own`, `outside`, `tainted-derived`), so passing the shown words draws no tag at all. */
export const LEGEND = [
  ["own", "you said it or it's in your files"],
  ["outside", "someone else's words"],
  ["tainted-derived", "built from a web page or other text you did not write, or the assistant's own words"],
] as const;

/** Whether a Changes row is a run with a page of its own: the overnight tidy-up, the extraction after a chat, or one the owner started by hand (it decided something or did not finish, which the owner's other rows never do). */
export const ranAsRun = (row: MemoryChange) => row.by === "curator" || row.by === "idle" || row.decisions.length > 0 || row.status !== "ok";

export const NOT_FOUND = (path: string) => `There is nothing at ${path}.`;


/** Who reads each area: sealing is per area, so an area no space owns (health, home, money) is sealed here and a space's own area the same way. */
export const SEALS = {
  title: "Who reads each area", group: (name: string) => `Who reads ${name}`,
  open: "Open", sealed: "Sealed",
  openHint: "Every chat can find this area",
  sealedHint: (space: string | null | undefined, title: string | null | undefined) =>
    space ? `Only chats started in the ${title || space} space read this area, and its chats stay out of other chats' search of past conversations`
      : "No chat reads the facts filed in this area. You still see them here. What was said in a chat stays findable in past conversations",
  advice: "Seal an area that holds health or money, so no other chat pulls its facts in by meaning. Facts filed in a sealed area stay out of other chats' search, notes and reads. "
    + "What was said in a chat stays findable in past conversations, filed or not, except the chats of a space that owns a sealed area.",
  said: (name: string, sealed: boolean) => (sealed ? `${name} is sealed.` : `${name} is open.`),
  /* A space was removed and left its area sealed with no fact in it: nothing owns it and nothing fills it, so it has no other way to be seen or to go. */
  left: "Its space was removed and no fact is filed here. It stays sealed, with the chats said in that space.",
  drop: "Drop", dropAsk: "Chats said in that space will be readable by every chat, and this seal is forgotten.", dropIt: "Drop it", keep: "Keep it sealed",
  dropped: (name: string) => `${name} is dropped.`,
  failed: (why: string) => notSaved(why),
} as const;
