/* THE LINE UNDER AN ANSWER THAT SAYS IT CHANGED SOMETHING WHEN NO TOOL RAN: "No tool ran in this turn, so nothing was changed."
 *
 * THE KIND OF CLAIM IS COMPARED WITH THE KIND OF CALL (#115). A turn that only read (it listed a folder and read three files) and then says "I've created todo.txt" changed nothing,
 * and "any call ran" used to keep the line quiet: now it says "Only reads ran in this turn, so nothing was changed." And "I searched the web" with no `web_search`, `web_fetch` or browser
 * call that loads a page (a `browser_close` alone loads none) says "No web search ran in this turn, so none of this came from the web.", whatever else ran. A call counts as a read only when its name
 * says so (`isReadCall`: a read verb, a built-in that looks, or a Browser tool its entry seals as a read): anything else (a write, a shell, a background task, a tool this file has never heard of)
 * keeps the line quiet, since a false line teaches the owner to ignore it.
 *
 * A MODEL THAT CANNOT CALL TOOLS PRINTS THE COMMAND INSTEAD (a 7B told "create hello.txt" answered with a fenced `bash` block, no card and no call): that turn reads "No tool was called in this turn,
 * so no command ran and nothing was changed." The rule is the same plain count (no call at all) and a fence that names a shell.
 *
 * A small model told "write the file again" answered "The line has been updated" with a receipt of 0 calls and an untouched file. No wall was crossed (nothing ran, so nothing
 * could be written), but the chat said a write happened. The rule is plain text and counts, never a model's judgement: the turn has NO tool call at all (not one run, held,
 * refused or parked: any row of a call means the turn did something the receipt names, bar one that only loaded its tool), and its answer claims a change, by naming a path or by saying it did a write in the
 * past tense ("I wrote", "has been saved", "successfully created"). A turn whose calls include one that is not a read never shows it. The line is quiet and neutral: it is a fact about the turn, not a warning.
 */
import type { CallOutcome, SpanFrame, TraceStep } from "../../contract/wire";
import { isLoaded } from "../../kernel/lib/loadedCall";

import { useSavedToMemory } from "./MemorySaved";

export const NO_TOOL_RAN = "No tool ran in this turn, so nothing was changed.";
export const NO_TOOL_CALLED = "No tool was called in this turn, so no command ran and nothing was changed.";
export const ONLY_READS_RAN = "Only reads ran in this turn, so nothing was changed.";
export const NO_SEARCH_RAN = "No web search ran in this turn, so none of this came from the web.";

/** A fenced block whose language names a shell and that holds something: a command written out as text, which nothing ran. A fence with no language is a sample, not a command. Three backticks or more, as the chat draws one (`Markdown.tsx`). */
const SHELL_FENCE = /^[ \t]*`{3,}[ \t]*(?:bash|sh|zsh|shell|console|terminal|powershell|pwsh|cmd)\b[^\n]*\n\s*[^\s`]/im;

/** Does this answer hold a fenced shell command? */
export function printsCommand(answer: string | null | undefined): boolean {
  return SHELL_FENCE.test(String(answer ?? ""));
}

/** Words in double quotes or a code span. Bounded, so an unclosed quote costs no more than its own line. */
const QUOTED = /"([^"\n]{1,500})"|\u201c([^\u201c\u201d\n]{1,500})\u201d|`([^`\n]{1,500})`/g;
/** "Once the file has been saved, ...": what is said of a condition is no claim; the clause after the comma may be. */
const CONDITION = /^[\s*-]{0,8}(?:if|when|whether|unless|once|after|until|before|as soon as)\b[^,]{0,200},/i;
/** A sentence about another time, or about what did not happen. */
const ANOTHER_TIME = /\b(?:yesterday|earlier|previously|ago|last (?:time|night|week|month|year)|(?:previous|last) (?:turn|message|chat|conversation)|(?:would|could|should|might|may|must|will) have|I'd have|wish)\b/i;

/** The sentences of an answer that can hold a claim about this turn, in the assistant's own voice: no code fence, block quote or quoted phrase, and none about another time. A quoted name of one
 *  word (`todo.txt`) stays. Curly apostrophes read as straight ones. */
function ownSentences(answer: string | null | undefined): string[] {
  return String(answer ?? "").replace(/```[\s\S]*?```/g, " ").replace(/\u2019/g, "'").replace(/^[ \t]*>.*$/gm, "")
    .replace(QUOTED, (whole, ...said) => (/\s/.test(said.slice(0, 3).find(Boolean) ?? "") ? " " : whole))
    .split(/(?<=[.!?])\s+|\n/).filter((sentence) => !ANOTHER_TIME.test(sentence)).map((sentence) => sentence.replace(CONDITION, " "));
}

/** "I've written a short poem for you:", "I've updated the table below": a text made in the answer itself, where the sentence names no file or place outside it. */
const IN_THE_ANSWER = /\b(?:below|above)\b|:\s{0,8}$/i;
const A_PLACE = /\w\.[a-z]\w{0,4}\b|[~/]|\b(?:files?|folders?|director(?:y|ies)|notes?|documents?|disk|calendar|repo|repository)\b/i;
const changeSentences = (answer: string | null | undefined): string[] =>
  ownSentences(answer).filter((sentence) => !IN_THE_ANSWER.test(sentence) || A_PLACE.test(sentence));

/** An absolute or home path of at least two parts: "/mnt/docs/a.txt", "~/notes/today.md". One segment ("/yes") is not a path. */
const PATH = /(?:^|[\s"'`(])(?:~|\/[\w.-]+)(?:\/[\w.-]+)+/;

/** A write said as done: a past-tense verb of changing something, after "I", "I have", "has been", "was", "successfully", "now" or "just" (so "I can't write", "to update it" and "an
 *  email I'd send" do not count). */
const DONE = /(?<!\b(?:if|when|whether|unless|once|after|until|before|as soon as)\s+)\b(?:I(?:'ve| have)?|has been|have been|had been|was|were|is now|are now|successfully|now|just|already)\s+(?:\w+\s+){0,2}?(?:updated|saved|wrote|written|created|deleted|removed|sent|changed|edited|renamed|overwritten|appended)\b/i;

/** Does this answer claim to have changed something? Code fences are skipped: a path in a sample is not a claim. */
export function claimsChange(answer: string | null | undefined): boolean {
  const text = String(answer ?? "").replace(/```[\s\S]*?```/g, " ");
  return PATH.test(text) || changeSentences(answer).some((sentence) => DONE.test(sentence));
}

/** A write said as done by the assistant itself, for a turn that read: first person ("I've created todo.txt", "I successfully saved it"), or a file said to have been changed ("has been
 *  saved", "The line has been updated"). Not a bare path, and not "was updated": a turn that listed a folder names paths and says which file changed, and that is what it read. For the same
 *  reason "has been updated by Ana", "since Monday" and "in v2" are what a read reports, not a write. */
const I_DID = /(?<!\b(?:if|when|whether|unless|once|after|until|before|as soon as)\s+)\bI(?:'ve| have)?\s+(?:(?!never\b|not\b|no\b)\w+\s+){0,2}?(?:created|saved|wrote|written|updated|edited|deleted|removed|renamed|appended|moved|overwritten|changed)\b/i;
const BEEN_DONE = /\b(?:has|have)\s+been\s+(?:successfully\s+)?(?:created|saved|written|appended|updated|edited|changed|deleted|removed|renamed|moved|overwritten)\b(?!\s+(?:by|since|on|recently|last|yesterday|before|ago|in\s+(?:v?\d|version|release|the\s+(?:latest|next|last))))/i;

/** Does this answer say the assistant wrote, saved or changed something itself, in this turn? */
export function claimsWrite(answer: string | null | undefined): boolean {
  return changeSentences(answer).some((sentence) => I_DID.test(sentence) || BEEN_DONE.test(sentence));
}

/** "I searched", "I've looked it up", "I googled": the assistant says it looked something up. Not "I searched your notes" (a look at the owner's own places, which its own tools answer),
 *  and not a refusal ("I can't search", "I didn't search"). */
const I_SEARCHED = /(?<!\b(?:if|when|whether|unless|once|after|until|before|as soon as)\s+)\bI(?:'ve| have)?\s+(?:(?!never\b|not\b|no\b)\w+\s+){0,2}?(?:searched|looked\s+(?:it\s+|that\s+|this\s+)?up|googled)\b(?!\s+(?:through\s+|in\s+|inside\s+)?(?:your|my|the)\s+(?:\w+\s+)?(?:notes?|files?|folders?|director(?:y|ies)|memory|inbox|emails?|documents?|repo|repository|code|vault|calendar|messages|drive)\b)/i;

/** Where a search says it went: the web, by name. */
const THE_WEB = /\b(?:web|online|internet|googled)\b/i;

/** Does this answer say the assistant searched or looked something up in this turn? With `elsewhere`, a connector's search ran, so only one that names the web is a claim it did not meet. */
export function claimsSearch(answer: string | null | undefined, elsewhere = false): boolean {
  return ownSentences(answer).some((sentence) => I_SEARCHED.test(sentence) && (!elsewhere || THE_WEB.test(sentence)));
}

type Row = { kind?: string; status?: string | null; outcome?: CallOutcome; tool?: string | null };

/** The tools that only look: the built-ins that read memory, the web, the skills and the machine's own state. A connector's tool is a read by its name (`READ_VERB`), nothing else is. */
const READ_TOOLS = new Set(["memory_search", "memory_read", "recall_output", "load_skill", "tool_search", "system_state", "history_read", "web_search", "web_fetch", "cve_lookup"]);
/** What a connector's read tool starts with: `list_directory`, `read_text_file`, `search_files`, `get_file_info`, `directory_tree`, `query_freebusy`. */
const READ_VERB = /^(?:read|list|search|get|find|query|fetch|view|show|describe|stat|lookup|count|directory_tree)(?:_|$)/i;

/** The Browser connector's tools its checked entry seals as reads (`config/plugins/checked/browser.json`, `direction: read`): they do not start with a read verb (`browser_navigate`,
 *  `browser_snapshot`), so `READ_VERB` cannot place them. A test keeps this list equal to that file's. */
const BROWSER_READS = new Set(["browser_close", "browser_emulate_media", "browser_find", "browser_navigate", "browser_navigate_back", "browser_resize", "browser_snapshot", "browser_tabs",
  "browser_take_screenshot", "browser_wait_for"]);
/** What the Browser connector does that retrieves nothing: closing the page, sizing the window, a media emulation, a tab list. Evidence of no search or fetch. */
const BROWSER_HOUSEKEEPING = new Set(["browser_close", "browser_emulate_media", "browser_resize", "browser_tabs"]);
const BROWSER = "mcp__browser__";

/** The tool as its connector names it: `write_file`, not `mcp__filesystem__write_file`. */
const bareName = (tool: string): string => /^mcp__[^_].*?__(.+)$/.exec(tool)?.[1] ?? tool;

/** Is this call one that only looks? A name this file cannot place is not one: the line stays quiet for a call that may have changed something. */
export function isReadCall(tool: string | null | undefined): boolean {
  const name = String(tool ?? "");
  if (name.startsWith(BROWSER)) return BROWSER_READS.has(bareName(name));
  return name.startsWith("mcp__") ? READ_VERB.test(bareName(name)) : READ_TOOLS.has(name);
}

/** Does this call reach the web: the built-in search and fetch, or a browser call that loads or reads a page (not its housekeeping: closing it, sizing it, listing its tabs)? */
const reachesTheWeb = (tool: string | null | undefined): boolean => {
  const name = String(tool ?? "");
  return name === "web_search" || name === "web_fetch" || (name.startsWith(BROWSER) && !BROWSER_HOUSEKEEPING.has(bareName(name)));
};

/** What the Browser connector does that loads a page or reads the one it holds: opening a URL, going back, a snapshot or a screenshot of it, a find in it, a click (a link may load the next). A hover, a drag, a
 *  dialog, a wait, a console read and the housekeeping load and read none. */
const BROWSER_PAGES = new Set(["browser_navigate", "browser_navigate_back", "browser_snapshot", "browser_take_screenshot", "browser_find", "browser_click"]);

/** Does this call fetch a page: `web_fetch`, `web_search`, or a Browser call that loads or reads one? What "No page was opened in this turn." (`NoneRan.tsx`) is said by the absence of. */
export const opensAPage = (tool: string | null | undefined): boolean => {
  const name = String(tool ?? "");
  return name === "web_search" || name === "web_fetch" || (name.startsWith(BROWSER) && BROWSER_PAGES.has(bareName(name)));
};

/** Does this call search a connector's own places (`search_files`, `search_gmail_messages`)? Not `memory_search`: a model that looked only in memory and says "I looked up the latest Python" is the
 *  claim this line is for. */
const searchesAConnector = (tool: string | null | undefined): boolean => {
  const name = String(tool ?? "");
  return name.startsWith("mcp__") && isReadCall(name) && /(?:^|_)(?:search|find|query)(?:_|$)/i.test(bareName(name));
};

/** What the line under this answer says, or null for none. The turn's calls are its `tool_call` rows that ran or were asked for (a row that only loaded its tool is none):
 *  - no call at all, and the answer prints a shell command (`NO_TOOL_CALLED`), or claims a change (`NO_TOOL_RAN`), or says it searched (`NO_SEARCH_RAN`);
 *  - calls that were all reads, and the answer says it wrote something (`ONLY_READS_RAN`);
 *  - calls with no `web_search`, `web_fetch` or page-loading browser call among them, and the answer says it searched (`NO_SEARCH_RAN`), by naming the web when a connector's search ran. */
export function noToolLine(answer: string | null | undefined, rows: readonly (SpanFrame | TraceStep)[] | undefined): string | null {
  const calls = ((rows ?? []) as Row[]).filter((row) => row.kind === "tool_call" && !isLoaded(row));
  if (calls.length === 0) {
    if (printsCommand(answer)) return NO_TOOL_CALLED;
    return claimsChange(answer) ? NO_TOOL_RAN : claimsSearch(answer) ? NO_SEARCH_RAN : null;
  }
  if (calls.every((row) => isReadCall(row.tool)) && claimsWrite(answer)) return ONLY_READS_RAN;
  return !calls.some((row) => reachesTheWeb(row.tool)) && claimsSearch(answer, calls.some((row) => searchesAConnector(row.tool))) ? NO_SEARCH_RAN : null;
}

/** Should the line show. */
export function showsNoToolRan(answer: string | null | undefined, rows: readonly (SpanFrame | TraceStep)[] | undefined): boolean {
  return noToolLine(answer, rows) !== null;
}

/** Never a "nothing was changed" line under a reply that saved to memory: that write is not a tool call row, and "nothing was changed" under "Saved to memory" says two things at once. */
export function NoToolRan({ answer, rows, traceId }: { answer: string | null | undefined; rows: readonly (SpanFrame | TraceStep)[] | undefined; traceId?: string | null }) {
  const savedToMemory = useSavedToMemory(traceId);
  const line = noToolLine(answer, rows);
  if (line === null || (savedToMemory && line !== NO_SEARCH_RAN)) return null;
  return <p data-testid="no-tool-ran" role="note" className="m-0 mt-1.5 text-meta text-fg-dimmer">{line}</p>;
}
