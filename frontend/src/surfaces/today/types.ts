/* The reads Today composes, as far as the page uses them. Each is an existing route: the page
 * adds no backend, and a field a read does not carry is absent here too. Types only: nothing in
 * this file is a value, so the census over this folder has nothing to find in it. */
import type { Approval, Ledger, ParkedRead, Refusal, Remains } from "../../contract/wire";

export type { Approval, ParkedRead };

/** `GET /plugins`, the fields the page reads: a plugin whose state is `needs_secret` waits on a token, one with `needs_folder` on a folder. */
export type Plugin = { name: string; title: string; state: string; job?: string; source?: string;
  /** It reads folders and was given none: a needs-you row that opens its page on the folder picker. */
  needs_folder?: boolean };

/** `GET /audit?since=…&decision=allow&limit=…`: `total` is every call the gateway let run that day, `lines` the newest of them
 *  (`truncated` when there are more than were sent) and `host` the destination a network call names. */
export type RanRead = { total?: number; note?: string; truncated?: boolean; lines?: { host?: string | null }[] };

/** `GET /memory/changes/summary?since=…`: `changes` is the rows the Changes feed lists since then, by whoever made them. */
export type MemoryChanges = { since: number; changes: number };

/** `GET /ledger?days=…` over the hours since midnight: `cost` is what today's calls cost on their endpoints. */
export type Spent = Pick<Ledger, "cost">;

/** `GET /settings`, the one lever the quiet line reads: the day's cap on endpoints that bill. */
export type Levers = { settings: { key: string; value: unknown }[] };

/** `GET /models/chain`, the one field the ask box's chip reads. */
export type Chain = { answers_now?: string | null };

/** `GET /analyst/findings`, as far as the card reads it. `tier` and `source` are closed on the server (`critical` | `warning` | `note`,
 *  `A` for a rule and `B` for the model); `page` is what became of the push a critical earned. `run` is the newest finished run. */
export type AnalystFinding = { id: number; rule: string; what: string; tier: string; source: string; page: string | null };
export type AnalystRead = { state: string; run: { started_ms: number; finished_ms: number | null } | null; findings: AnalystFinding[] };

/** A task that delivers to Today and the newest run of it, from `GET /schedule` and `GET /runs?job=`: what a morning card is drawn from. */
export type Brief = {
  /** False for a run the server says was not the night's (a daytime run, a Run now): the section is then "Since you last looked". */
  overnight?: boolean;
  /** The task's other runs that ended in the same window, which the card counts and does not draw. */
  more?: number;
  /** The task only shows its words (`Job.kind`): the card says Reminder, not Finished. */
  reminder?: boolean;
  /** Kept from an earlier look until it is dismissed (`heldRuns`). */
  held?: boolean;
  name: string; run: { trace_id: string; status?: string; started_ts?: number | null; ended_ts?: number | null; output?: string | null; cost?: number | null;
    /** From the schedule, for the occurrence the clock closed on this run: the console's code for why it ended (`refused`) and the plugin it names, its own sentence of why, and how many tool calls the run made. */
    code?: string | null; plugin?: string | null; reason?: string | null; tool_calls?: number | null;
    /** On a run that ended `refused`, the facts behind it when the room wrote them (`GET /runs?job=`, `core/runs/refusal.py`). */
    refusal?: Refusal;
    /** How many of its steps wait for the owner's tap (the sentinel's files): a run still going with one is waiting on the owner. */
    parked_open?: number;
  } | null;
};
/** The night "While you slept" covers (`GET /today/slept`) and what the tasks that deliver to Today ran in it: `briefs` holds each such task's run of that night, and `unread` the tasks whose run could not be read, with why. */
export type NightRead = { from_ms: number; to_ms: number; briefs: Brief[]; unread: { name: string; error: string }[];
  /** When this read began: what ended before it was on screen once it is drawn (`useSeenMark`). */
  read_ms: number };
/** An installed space and what is wrong in it, from `GET /spaces` and the rule states of `GET /spaces/{name}/blocks`; `alerts` is null when its blocks could not be read. `named` is the plugins
 *  the space names (sources, as `GET /spaces` gives them), of which only the INSTALLED ones are counted (`kernel/lib/spaces` `installedOf`): a plugin that is only named is not one the space has. */
export type SpaceLine = {
  name: string; title: string; icon: string; named: string[]; chats: number; alerts: number | null;
  /** The first line of what the space's newest good watch read said in words (a stranger's words), or null: the row then says its counts. */
  says: string | null;
};

/** `GET /today/strip`: the owner's open goals, then the ideas the nightly job filed. A goal opens the chat worked in last; an idea opens an address inside the app. */
export type StripCard =
  | { kind: "goal"; id: string; title: string; chats: number; worked_ms: number; href: string }
  | { kind: "idea"; id: string; title: string; why: string; href: string; made_ms: number };
export type StripRead = { items: StripCard[] };

/** `GET /today/digest`: the night's memory changes as at most five lines (`core/views/reads/digest.py`). `state` is the claim now against how the night left it; `was` is what an Updated line replaced.
 *  `more` counts the lines past the five, `held` the changes that wait for a yes, and `agreement` the last days' learned and marked-wrong, null until something was learned. `night.newest` is the id of
 *  the line made last, which a close is kept under so a later line reopens the card. */
export type DigestKind = "learned" | "updated" | "let_go" | "stopped";
export type DigestState = "open" | "undone" | "wrong" | "restored" | "changed";
export type DigestLine = { id: string; kind: DigestKind; text: string; where: string; by: string; run: string; claim_id: string | null; state: DigestState; was?: string };
export type Digest = { night: { from_ms: number; to_ms: number; newest?: string }; lines: DigestLine[]; more: number; held: number; agreement: { days: number; learned: number; wrong: number } | null };
export type DigestAct = "undo" | "wrong";
/** `POST /today/digest/act`: the line as it now stands, the trace `POST /memory/changes/{trace}/revert` undoes (null when nothing was written), and for "wrong" where its words still are. */
export type DigestDone = { line: DigestLine; trace_id: string | null; remains?: Remains };
