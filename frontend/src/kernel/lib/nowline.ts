/* THE "NOW" LINE: what the mark is doing, in one short sentence (`docs/specs/feel.md`, "The now line"). A pure function over what the mark's view names, the turn store, the
 * tray's rows and the pending cards, so every place that draws it (the pill, the phone's bar, the panel, the mark's accessible name) says the same words.
 *
 * Nothing here is invented. A turn's own words come from the frames it holds (`busyWith`, `waitingFor`, `compacting`, `writing`); a card's title is the question its approval sheet asks (`cardHead`), never the server's sentence, which for a Manual-mode card is the mode's whole policy; a kept claim is
 * `savedWords`'; a tool is named by the server's `doing` (a checked connector's own verb, or "Using <title>"), then the built-in's word (`BUILTINS`), then its bare name. The line is
 * text: the caller draws it through `Shown`, because a tool's name, a card's title and a claim all came from outside.
 */
import type { Approval } from "./approvaltypes";
import { BUILTINS } from "./builtins";
import { bareTool, callsOf } from "./calls";
import { cardHead } from "./cardTitle";
import type { MarkView } from "./markstate";
import { CANT_REACH } from "./offline";
import { savedWords } from "./savedwords";
import { isPrivate, privateTitle } from "../shell/words";
import type { Row } from "./trayitems";
import type { Turn } from "./turntypes";

export type NowInput = {
  view: MarkView;
  turns: readonly Turn[];
  rows: readonly Row[];
  /** The pending cards, oldest first. */
  cards: readonly Approval[];
};

export const GOT_IT = "Got it";
export const OFFLINE = CANT_REACH;

/** What a call in hand is doing: the server's word, then the built-in's, then the tool's own name (which the caller draws in mono). */
export function verbOf(tool: string | undefined, doing: string | undefined): { words: string; bare: boolean } {
  if (doing) return { words: doing, bare: false };
  const builtin = tool && Object.hasOwn(BUILTINS, tool) ? BUILTINS[tool]!.doing : undefined;
  return builtin ? { words: builtin, bare: false } : { words: tool ? bareTool(tool) : "Working", bare: !!tool };
}

/** The turn named, from the store: the run the mark's view names. */
export const turnOf = (turns: readonly Turn[], by: string | undefined): Turn | undefined => (by ? turns.find((t) => t.traceId === by) : undefined);

/** How many calls the named turn has finished, as the chat counts them: where the working pane stands, and the count beside the verb. */
export const callsEnded = (turns: readonly Turn[], by: string | undefined): number => callsOf(turnOf(turns, by)?.steps).length;

/** What a card asks, as its approval sheet asks it: the short question, not the server's sentence. */
const waitingFor = (card: Approval): string => (isPrivate(card) ? privateTitle(card) : cardHead(card).question);

const firstLine = (text: string): string => text.split("\n").find((line) => line.trim())?.trim() ?? "";

/** The words of a model call, as the thread's line says them (`WorkingLine`, without its ellipsis), so one wait is never named two ways: the rate-limit wait, else the server's own `says`, else
 *  what the turn is doing before any tool has run (a request not yet routed, a model reading it, the answer arriving), else, once a tool has run, "Thinking". The thread alone says "Waiting for
 *  the model" for a cloud model that has been silent a while: that is a clock and a provider lookup, which the mark does not make. */
function thinking(turn: Turn | undefined, row: Row | undefined): string {
  if (!turn) return row ? `Working on: ${row.title}` : "Thinking";
  if (turn.waitingFor || turn.busyWith) return turn.waitingFor || turn.busyWith || "";
  if (turn.compacting) return "Tidying the earlier messages";
  if (turn.writing) return "Writing your answer";
  if (turn.stepCount || turn.toolUnder || callsOf(turn.steps).length > 0) return "Thinking";
  if (!(turn.model || turn.caps)) return "Getting ready";
  return turn.output || turn.thinking?.length ? "Writing your answer" : "Reading your request";
}

/** The line as pieces: a bare tool name is the one piece the caller draws in mono, as a step does. */
export type Line = readonly { text: string; mono?: boolean }[];

/** The line's words, as one string: the mark's accessible name, and what a test reads. */
export const wordsOf = (line: Line): string => line.map((part) => part.text).join("");

export function nowLine({ view, turns, rows, cards }: NowInput): Line {
  const turn = turnOf(turns, view.by);
  const row = view.by ? rows.find((r) => (r.trace ?? r.id) === view.by) : undefined;
  const more = view.more > 0 && view.state !== "rest" ? [{ text: ` · +${view.more} more` }] : [];
  const said = ((): Line => {
    switch (view.state) {
      case "heard": return [{ text: GOT_IT }];
      case "thinking": return [{ text: thinking(turn, row) }];
      case "working": {
        const { words, bare } = verbOf(view.tool, view.doing);
        const done = callsEnded(turns, view.by);
        return [{ text: words, mono: bare }, ...(done > 0 ? [{ text: ` · ${done} so far` }] : [])];
      }
      case "waiting": return [{ text: cards[0] ? `Waiting for you: ${waitingFor(cards[0])}` : "Waiting for you" }];
      case "done": {
        const asked = firstLine(turn?.prompt ?? row?.title ?? "");
        return [{ text: asked ? `Done: ${asked}` : "Done" }];
      }
      case "noted": return [{ text: view.text ? `Noted: ${savedWords([view.text])}` : "Noted" }];
      case "stopped": return [{ text: view.text || "Stopped" }];
      case "offline": return [{ text: OFFLINE }];
      case "rest": return [];
    }
  })();
  return [...said, ...more];
}
