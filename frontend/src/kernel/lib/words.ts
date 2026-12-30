/* Sentences the product writes with a tool's wire name in them, in the words a person says.
 *
 * The guard's sentences name the tool the way the model calls it: `tool "mcp__filesystem__write_file" is set to Ask, so it waits for you each time`. The title above a
 * card says whose tool it is, so the sentence says what the tool does: `Write file is set to Ask, so it waits for you each time`. Only the sentence is touched: the
 * exact call a tap signs is drawn as it is (an owner who wants the wire name has the call, and the trace). */
import { AUTO_MODEL, groupOf, type Listed } from "./modelchoice";

/** `write_file` is "write file"; `mcp__filesystem__write_file` is "write file" too. */
export const wireWords = (name: string): string => {
  const bare = /^mcp__[^_].*?__(.+)$/.exec(name)?.[1] ?? name;
  return bare.replace(/[-_]+/g, " ").trim();
};

/** A sentence that opens with the tool: `tool "mcp__a__b" is set to Ask`. */
const OPENS = /(^|[.!?]\s+)(?:the )?tool\s+["'`]?(mcp__[A-Za-z0-9-]+__[A-Za-z0-9_-]+)["'`]?/gi;
const IRREVERSIBLE = /\b(?:the )?tool\s+["'`]?([A-Za-z0-9_-]+)["'`]?\s+is irreversible,\s+and this machine pauses irreversible actions for a person/gi;
const UNREAD = /\b(?:the )?tool\s+["'`]?([A-Za-z0-9_-]+)["'`]?\s+runs code this machine cannot read,\s+and this machine pauses that for a person/gi;
const BARE = /\bmcp__[A-Za-z0-9-]+__[A-Za-z0-9_-]+\b/g;

/** A sentence with each plugin tool's wire name turned into what it does. A sentence the tool opens drops the word "tool" and starts with what it does, capitalised
 *  (`Write file is set to Ask`); a name anywhere else is just its words, in whatever quotes the sentence put round it. Nothing else is touched. */
export function plainWire(text: string): string {
  const cap = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);
  /* THE SENTINEL'S HOLD ON A CALL THAT CANNOT BE UNDONE, in the builder's sentence: `tool "bash" is irreversible, and this machine pauses irreversible actions for a
     person`. The owner reads what the tool is and why it waits for them, not the rule. */
  text = text.replace(IRREVERSIBLE, (_all, name: string) => `${cap(wireWords(name))} can't be undone, so it waits for your yes`)
    .replace(UNREAD, (_all, name: string) => `${cap(wireWords(name))} runs code this machine can't read, so it waits for your yes`);
  return text.replace(OPENS, (_all, lead: string, name: string) => lead + cap(wireWords(name)))
    .replace(BARE, (name) => wireWords(name));
}

/** What an agent reported, without its envelope. The room answers `{"text": "Successfully wrote to /a/b.txt"}` (or a list of such parts), and a person reads the words in
 *  it. A report that is not one of those shapes is left exactly as it came: nothing is guessed at. */
export function plainReport(text: string): string {
  const at = text.search(/[{[]/);
  if (at < 0) return text;
  let parsed: unknown;
  try { parsed = JSON.parse(text.slice(at)); } catch { return text; }
  const parts = (Array.isArray(parsed) ? parsed : [parsed]).map((part) => {
    if (typeof part === "string") return part;
    const one = part as { text?: unknown; content?: unknown; error?: unknown; message?: unknown } | null;
    const words = one && typeof one === "object" ? (one.text ?? one.error ?? one.message ?? one.content) : undefined;
    return typeof words === "string" ? words : null;
  });
  if (!parts.length || parts.some((part) => part === null)) return text;
  return `${text.slice(0, at)}${parts.join(" ").trim()}`;
}

/** What the card says for a step the owner allowed once that then ran into an error (`core.security.parks.ALLOWED_FAILED`): who allowed it, that it failed, and the
 *  reason in a sentence a person reads. The tool's own envelope ("write_file reported a failure: Error: ") is dropped, and the one refusal every filesystem plugin
 *  makes, a path outside its folders, is said as that. Anything else is left in the tool's words after the failure. */
export function plainFailure(says: string): string {
  const body = plainReport(says.replace(/^Allowed, but it failed:\s*/i, "")).replace(/^[\w.-]+ reported a failure:\s*/i, "").replace(/^Error:\s*/i, "").trim();
  const outside = /^Access denied\s*[-\u2013\u2014]\s*path outside allowed directories:\s*(\S+)\s+not in\b/i.exec(body);
  const why = outside ? `${outside[1]} is outside the folders this connector can reach.` : body;
  return `You allowed this once, but it failed${why ? `: ${why}` : "."}`;
}

/* What a run no chat's mode widens or narrows (a task's) runs without asking and what it asks about; no surface draws them while
 * Manual asks before every command (`policy/manual.go`). These strings are `gateway/testdata/act-promise.json`'s, held equal by `tests/act-promise.test.ts`, and every
 * clause there is run through the sentinel with the shipped policy (`gateway/internal/policy/act_promise_test.go`): change a sentence
 * here and its cases there together, or the words drift from what the rails do. */

/** What runs with no card, and the box it runs in. */
export const ACT_FREE = "Without asking, it reads its workspace and its notes, searches the web, keeps notes, and makes, edits and builds files in its own workspace. Its commands run in a box with no network and none of your files, and that workspace is emptied when the box restarts.";

/** What raises a card: the rules that always hold, the shell checker that can miss spellings (a heuristic, SECURITY.md), and what a web read adds. */
export const ACT_ASKS = "It asks before a connector changes or sends something or one of its notes is deleted or moved. In its workspace, a checker also asks before commands it recognises as deleting files or running scripts; it can miss some spellings, so keep nothing there you would miss. Once it has read a web page, it can also ask before saving, searching, or fetching.";

/* A failed run's one line, for the places that have room for a line (a task's row, Today's card, a run's history): what the run said first, in
 * words, and never the whole account. A refusal's account is three paragraphs (the lead sentence, the numbers, the old advice with its settings
 * written as code), and the lead is the first line, the sentence a person reads; the rest is on the run's own page. The line is cut at a word with an ellipsis,
 * never inside one. */

/** The one-paragraph account the window guard wrote before it led with a sentence ("qwen2.5:7b-instruct's window here is 16,384 tokens, and the tools offered this turn (about
 *  17,095) with the 2,048 kept back for its answer already fill it..."): runs stored then still read so on Today and the Tasks page, with numbers and a setting's name in the
 *  first line. They are said as the lead the guard writes now, which names no number. */
const OLD_WINDOW_ACCOUNT = /^[^\n]*window here is [\d,]+ tokens, and the tools offered this turn/;
export const TOOLS_FILL_LEAD = "The tools offered this turn fill this model's window, so nothing was sent.";

/** A provider's body quoted at the end of a line (`... refused the key (401) — {"detail":"bad or missing bearer token"}`, as a run stored it before the body was cut): the
 *  sentence the body holds in its `detail`, `message` or `error`, or nothing, never its braces. */
const JSON_TAIL = /\s*(?:[\u2014\u2013-]\s*)?(\{.*\})\s*$/;
function withoutJson(line: string): string {
  const found = JSON_TAIL.exec(line);
  if (!found) return line;
  try {
    const body = JSON.parse(found[1]!) as Record<string, unknown>;
    const error = body.error as { message?: unknown } | string | undefined;
    const said = [body.detail, body.message, typeof error === "string" ? error : error?.message].find((v) => typeof v === "string");
    const head = line.slice(0, found.index).trim();
    return [head, said].filter(Boolean).join(head.endsWith(":") ? " " : " \u2014 ");
  } catch {
    return line;                                  // braces that are not a body are the run's own words
  }
}

/** The first sentence of the first line of `text`, plain: a code span loses its marks, a quoted JSON body is said in its own words. `limit` bounds it. */
export function failedLine(text: string | null | undefined, limit = 120): string {
  const line = withoutJson(String(text ?? "").split("\n").find((l) => l.trim()) ?? "");
  const flat = OLD_WINDOW_ACCOUNT.test(line) ? TOOLS_FILL_LEAD : line.replace(/`/g, "").replace(/\s+/g, " ").trim();
  /* A full stop ends a sentence only before a space or the end: "qwen2.5:7b" and "16,384" are not ends. */
  const sentence = /^.+?[.!?](?=\s|$)/.exec(flat)?.[0] ?? flat;
  if (sentence.length <= limit) return sentence;
  const room = sentence.slice(0, limit);
  const at = room.lastIndexOf(" ");
  return `${(at > 0 ? room.slice(0, at) : room).replace(/[\s,;:.\-–—]+$/, "")}…`;
}

/* How a chain member and a provider read in a sentence, shared by the chain row (`ui/ChainRow`), its picker and the Models page. */

/** A provider as the owner says it: the catalog's name cut at its dash or bracket ("Anthropic — your own API key" is "Anthropic"). */
export const providerWord = (p: { slug: string; name?: string }) => (p.name || p.slug).replace(/\s*[—(].*$/, "");

/** What the two markers a background chain can hold say in plain words, or null for an ordinary `<provider>/<model>`: `ollama-local/*` is the one a job
 *  kept on this machine migrates to, `chat/*` the one a job that followed the chat chain migrates to (`core/config/roles.py`). */
export function markerWords(member: string): { name: string; note: string } | null {
  if (member === "ollama-local/*") return { name: "This machine's model", note: "only a model on this machine" };
  if (member === "chat/*") return { name: "Your chat models", note: "follows your chat chain" };
  return null;
}

export function memberSlug(member: string): [string, string] {
  const cut = member.indexOf("/");
  return cut < 0 ? ["", member] : [member.slice(0, cut), member.slice(cut + 1)];
}

/** Past this many ms to its first word, a model is slow enough to stall a turn that falls through to it. */
const SLOW_START_MS = 30_000;

/** The warning a chain member earns when it usually takes long to say its first word (`typical_ms` of `GET /models/chain`), or null: a model nobody has watched, or a quick one, says nothing. */
export function slowStartWords(ms?: number | null): string | null {
  return typeof ms === "number" && ms > SLOW_START_MS ? `slow to start: about ${Math.round(ms / 1000)} s` : null;
}

/** What a provider's pill says when its endpoint will not answer the host this machine reaches it as (`core/inference/refusal.py`, `HOST_REFUSED`). */
const HOST_REFUSED = "Endpoint refused this machine";

/** The fields of a provider's row (`GET /providers`) that say whether it answers: one reading for the Models page and the first-run steps, so the two never disagree about "Connected". */
export type Standable = { state: string; last_auth?: "ok" | "refused" | "unknown"; trouble?: { reason: string; said?: string | null } | null };

/** What a held provider can do now, in the catalog's own state, and the hue that says so: only `ready`, not refused and not failing its own listing is Connected, drawn as the prototype draws it
 *  (`tag here`, green, with the check, and not shown on a phone); a ready provider whose key was refused says to replace it. A host that waits on the owner says so
 *  only while its card does (`waits`); `null` is a read of the cards not back yet, which says nothing rather than guess. */
export function standing(p: Standable, waits: boolean | null, asked?: "checking" | "silent" | "unreachable" | "unasked" | "refused-host"): { word: string; tone: "here" | "signal" | "neutral" } | null {
  if (p.state === "ready") {
    /* AN ENDPOINT THAT REFUSED THIS MACHINE'S HOST (a 403 that names it): the key is not the trouble, so it is not told to replace it. */
    if (asked === "refused-host") return { word: HOST_REFUSED, tone: "signal" };
    if (p.last_auth === "refused") return { word: "Key refused — replace the key", tone: "signal" };
    /* CONNECTED IS A CLAIM ABOUT ANSWERING: a provider that returned an error to every try is set up, and it is not answering. */
    if (p.trouble) return { word: troubleWords(p.trouble.reason), tone: "signal" };
    /* `asked` is the page's own question to the provider, what it serves (`GET /providers/{slug}/models`): a provider that has not answered it yet is not called Connected,
       and one that did not answer is not either, whatever its key says. A caller with no question of its own about a row passes `unasked`. */
    if (asked === "silent") return { word: "Not answering", tone: "signal" };
    if (asked === "unreachable") return { word: "Not reachable", tone: "signal" };
    /* NOTHING ASKED, NOTHING CLAIMED: a row no call has answered (`last_auth` is not `ok`) and no question of the caller's is about says nothing, so a stopped Ollama
       with its shipped address is never Connected on the first-run steps. */
    if (asked === "unasked" && p.last_auth !== "ok") return null;
    if (asked === "checking") return { word: "Checking\u2026", tone: "neutral" };
    return { word: "Connected", tone: "here" };
  }
  if (p.state === "needs-key") return { word: "Needs a key", tone: "signal" };
  if (waits === null) return null;
  return { word: waits ? "Waiting for approval" : "Needs an approved host", tone: "signal" };
}


/** A failed call's reason as the pill says it: the status when there is one ("Not answering · 502"). */
export function troubleWords(reason: string): string {
  const code = /\((\d{3})\)/.exec(reason)?.[1];
  if (reason === "host refused") return HOST_REFUSED;
  if (reason === "unreachable") return "Not reachable";
  if (reason === "timed out") return "Timed out";
  if (reason === "slow") return "Too slow";
  return code ? `Not answering · ${code}` : "Not answering";
}

/** What a listed model's row says of its window (`core/api/v1/windowfacts.py`): `tokens` is what its turns are held to (null while nobody here knows), `source` where that came from,
 *  `assumed` what compaction uses while nobody says, `owner` what the owner wrote. Absent for a row on this machine, whose window is the daemon's and the install's. */
export type WindowFacts = { tokens: number | null; source: "owner" | "listed" | "assumed"; assumed: number; owner: number | null };

const count = (n: number) => n.toLocaleString("en-US");

/** The words for a model's window: which one is in force and who said it. "Assumed" is the number a chat compacts against while the endpoint says nothing and the owner has not. */
export function windowWords(facts: WindowFacts): string {
  if (facts.source === "owner" && facts.tokens !== null) return `window ${count(facts.tokens)} · set by you`;
  if (facts.source === "listed" && facts.tokens !== null) return `window ${count(facts.tokens)} · from the endpoint`;
  return `window not published · assumed ${count(facts.assumed)}`;
}

/* WHICH MODEL DOES THE SECOND SAFETY CHECK, said from the one lever that decides it (`models.reviewer`), for both places that speak of it: Settings › Safety's row and Models › Utility's.
 * The two pages disagreed: one said the chat's models do it, the other the Utility model, and each was half the truth.
 *
 * THE LEVER IS READ TWICE (`core/security/critic.py`). Before a call's card shows, `reviewer_for` objects on the chat's own models while the lever is Auto (`chain`), or on the model it names
 * (a model off this machine falls back to the chat's own in a chat kept on this machine). After the answer ends, `review_pending` checks the card and writes the verdict the card shows: on the
 * named model when it runs on this machine, else on the Utility model. "On this machine" is the model menu's own fact (`groupOf`), the one the rest of the page shows. */

/** The lever's value for Auto: the chat's own models. */
export const REVIEWER_AUTO = "chain";

/** Where the lever's pick runs, from the models the menu lists: `auto` for the chat's own models, `gone` for a model no provider lists now. */
export type ReviewerPlace = "auto" | "local" | "cloud" | "gone";
export function reviewerPlace(value: unknown, models: readonly Listed[]): ReviewerPlace {
  if (typeof value !== "string" || value === "" || value === REVIEWER_AUTO || value === AUTO_MODEL) return "auto";
  const row = models.find((m) => m.id === value);
  return !row ? "gone" : groupOf(row) === "Local" ? "local" : "cloud";
}

const ADVISES = "It only advises; you still decide.";
const CHORES = "Small chores: sorting what you say into memory notes";

/** The two sentences: `safety` under Settings' row, `utility` under the Models page's Utility job. */
export function reviewerWords(place: ReviewerPlace): { safety: string; utility: string } {
  const utility = place === "local" ? `${CHORES}.` : `${CHORES}, and the second safety check that each approval card shows (Settings › Safety).`;
  switch (place) {
    case "auto": return { utility, safety: `Auto: the chat's own models look at a call before its card shows, and your Utility model does the check the card shows. ${ADVISES}` };
    case "local": return { utility, safety: `It looks at a call before its card shows and does the check the card shows, on your network, so what it reads stays home. ${ADVISES}` };
    case "cloud": return { utility, safety: `It looks at a call before its card shows, in the cloud, so what it reads is sent there; a chat kept on this machine uses its own models. Your Utility model does the check the card shows. ${ADVISES}` };
    case "gone": return { utility, safety: "Not one of your models now." };
  }
}
