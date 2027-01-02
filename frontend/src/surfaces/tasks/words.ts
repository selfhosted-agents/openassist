/* What the Tasks screen reads out of `GET /schedule`, and the sentences it says about it.
 * Every figure is the route's; nothing here is a second reading of the clock.
 */
import type { IconName } from "../../contract/icons";
import type { Price } from "../../contract/wire";
import { failedLine } from "../../kernel/lib/words";
import { cost } from "../../kernel/lib/format";
import { BAD, LIVE, OUTCOME, plainReason, runOutcome, UNFINISHED, type Bar, type Outcome, type OutcomeTone } from "../../kernel/lib/runOutcome";
import { clock, DAY_MS } from "../../kernel/ui/clock";

export { BAD, LIVE, plainReason, type Bar };

export type Job = {
  name: string;
  when?: string;
  every?: string;
  on?: string;
  at?: string;
  tz?: string;
  enabled: boolean;
  box: string;
  allow_cloud?: boolean;
  /** The model the owner pinned the task to, `<provider>/<model>`; empty when it runs on the chat chain (`core/scheduler/job.py`). */
  model?: string;
  manual_approve?: boolean;
  authored?: boolean;
  /** What the row says of the job, once on the server (`core/views/reads/schedule.py` `_facts`): a shipped job's from its card (`core/jobs/manifest.py`), a task's from itself.
   *  `model_use` is where its model asks go; `group` is a key of the schedule's `groups`, empty for a task the owner wrote; `icon` names a glyph. */
  title: string; summary: string; group: string; icon: IconName;
  touches: { reads: string; writes: string; sends: string[] };
  asks_model: boolean; model_use: "none" | "unset" | "here" | "cloud";
  /** The whole account of what a shipped job does, as its card has it; empty for a task the owner wrote. */
  how?: string;
  /** `tap`: no clock and no switch; it runs only when the owner taps it. */
  trigger: "schedule" | "tap";
  will_fire?: boolean;
  next_ms?: number | null;
  last_status?: string | null;
  last_reason?: string | null;
  /** Why the last firing failed, as the console worked it out (`unreachable`, `refused`, `tools_fill_window`, `not_on_this_machine`); absent for one that did not fail or whose cause it has no record of. */
  last_code?: string | null;
  /** The plugin whose tools filled the model's window, when that is why the last firing failed (`last_code` is `tools_fill_window`). */
  last_plugin?: string | null;
  last_occurrence?: number | null;
  last_finished_ms?: number | null;
  /** How many tool calls the last firing's run made (a held-back tool only loaded is none); absent when it has no trace. */
  last_tool_calls?: number | null;
  /** The owner's own words about a task they wrote (`authored.about`): empty for a job the product ships. */
  space?: string; deliver?: string[]; said?: string; made_in?: string;
  /** What one run of a task the owner wrote may spend on a model that bills you: the amount agreed to at the switch when it is on, else what a switch-on naming none agrees to.
   *  Absent for a job the product ships. */
  budget_usd?: number;
  /** Why no model is able to run the task, as a line; empty when one is (`taskmodel.why_not`). A task with a reason cannot be switched on. */
  no_model?: string;
  /** The task's instructions, for an authored task; and, newest first, how its last firings ended. */
  instructions?: string; recent?: string[];
  /** `script`: the instructions are a shell script run with no model; `reminder`: words shown as they stand; empty for an agent task. */
  kind?: string;
};
export type Occurrence = {
  id: number; job: string; started_ts?: number | null; finished_ts?: number | null;
  status?: string; trace_id?: string | null; reason?: string | null;
  scheduled_for?: number | null; cost_usd?: number | null;
  /** What `cost_usd` may say (`core/cost/pricestate.py`): `unpriced` its calls went to an endpoint declared free of charge, so it reads "not priced", never $0. */
  price?: Price;
  /** Why it ended as it did, as the console's code (`refused`, `unreachable`, `tools_fill_window`), and how many tool calls its run made: `GET /schedule`'s history row. */
  code?: string | null; tool_calls?: number | null;
  /** The plugin whose tools filled the window when that is why it failed, as the Tasks list's row names it (`last_plugin`). */
  plugin?: string | null;
  /** The job as a person reads its name, and whether the product ships it. */
  title?: string; builtin?: boolean;
};
export type Upcoming = { job: string; at_ms: number; allow_cloud?: boolean };
export type Schedule = {
  jobs: Job[];
  /** The groups the shipped jobs fold into, in order. */
  groups?: { key: string; label: string }[];
  error?: string | null;
  /** `tick_error` is the last failed pass's sentence (the policy key it names included) and `failed_ticks` the run of failures in a row; `last_ok_ms` is when a pass last went well (`core/scheduler/liveness.py`). */
  scheduler?: { alive?: boolean | null; detail?: string | null; tick_error?: string | null; failed_ticks?: number; last_ok_ms?: number | null };
  history?: Occurrence[];
  history_limit?: number;
  upcoming?: Upcoming[];
};


/** "today 08:00", "tomorrow 08:00", "Sep 21 08:00" — the day a person would say. */
export function dayAndTime(ms: number | null | undefined): string {
  if (!ms) return "—";
  const at = new Date(ms);
  const start = new Date();
  start.setHours(0, 0, 0, 0);
  const day = new Date(at);
  day.setHours(0, 0, 0, 0);
  // Midnight to midnight, rounded: a DST day is 23 or 25 hours long, not 24.
  const days = Math.round((day.getTime() - start.getTime()) / 86_400_000);
  const word = days === 0 ? "today" : days === 1 ? "tomorrow" : days === -1 ? "yesterday"
    : at.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return `${word} ${clock(ms)}`;
}

/** A stored "07:00" in the app's one clock (`clock`: the locale's own hour cycle), so a schedule reads like the runs and the next run beside it. */
function timeAt(at: string): string {
  const [h, m] = at.split(":").map(Number);
  return h === undefined || m === undefined || Number.isNaN(h) || Number.isNaN(m) ? at : clock(new Date(2000, 0, 1, h, m).getTime());
}

const DAY_NAMES: Record<string, string> = { mon: "Mondays", tue: "Tuesdays", wed: "Wednesdays", thu: "Thursdays", fri: "Fridays", sat: "Saturdays", sun: "Sundays" };

/** "Every day at 07:00 AM", "Weekdays at 08:30 AM", "Sundays at 06:00 PM", "Once, Dec 1 at 09:00 AM": a schedule as the prototype's rows say it. The
 *  zone is left for the task's own page; the route's `when` is the fallback for a cadence this does not know. */
export function whenWords(job: Job): string {
  const at = job.at ? ` at ${timeAt(job.at)}` : "";
  if (job.every === "interval") return (job.when || "").replace(/^e/, "E");
  if (!job.at) return job.when || "";
  if (job.every === "weekday") return `Weekdays${at}`;
  if (job.every === "week") return `${DAY_NAMES[job.on ?? ""] ?? "Weekly"}${at}`;
  if (job.every === "once") {
    const day = job.on ? new Date(`${job.on}T00:00:00`) : null;
    return `Once, ${day && !Number.isNaN(day.getTime()) ? day.toLocaleDateString(undefined, { month: "short", day: "numeric" }) : job.on ?? ""}${at}`;
  }
  return `Every day${at}`;
}

const DAY_SHORT: Record<string, string> = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };

/** A zone as a row has room for it, as it is on the day a run falls on ("PST" in winter, "PDT" in summer): "UTC", "PST", "GMT+9", or its own name where the runtime does not know it. */
function zoneShort(tz: string, on: Date): string {
  try {
    return new Intl.DateTimeFormat(undefined, { timeZone: tz, timeZoneName: "short" }).formatToParts(on).find((part) => part.type === "timeZoneName")?.value ?? tz;
  } catch { return tz; }
}

/** The day the zone is read on: a one-off's own date, else its next run, else today, because the abbreviation follows daylight saving and a run in July is not in January's. */
function runDay(job: Job): Date {
  if (job.every === "once" && job.on) {
    const day = new Date(`${job.on}T12:00:00Z`);
    if (!Number.isNaN(day.getTime())) return day;
  }
  return typeof job.next_ms === "number" ? new Date(job.next_ms) : new Date();
}

/** The zone a time is in, after it, when it is not the owner's own: a job at 07:30 UTC runs at another hour where the owner is, and the task's page says its zone beside the time too. */
const zoneAfter = (job: Job): string => (job.tz && job.tz !== "owner" ? ` ${zoneShort(job.tz, runDay(job))}` : "");

/** A schedule in the room a row has for it: "03:00 AM", "Sun 07:00 AM", "Weekdays 07:00 AM", "Dec 1 09:00 AM", each with its zone ("07:30 AM UTC") when it is not the owner's, "Every 30 minutes",
 *  and "On tap" for a job with no clock. */
export function whenShort(job: Job): string {
  if (job.trigger === "tap") return "On tap";
  if (!job.at || job.every === "interval") return whenWords(job);
  const at = timeAt(job.at);
  const said = job.every === "week" ? `${DAY_SHORT[job.on ?? ""] ?? "Weekly"} ${at}` : job.every === "weekday" ? `Weekdays ${at}`
    : job.every === "once" ? whenWords(job).replace(/^Once, /, "").replace(" at ", " ") : at;
  return `${said}${zoneAfter(job)}`;
}

/** The schedule as a clause of a sentence: "every day at 03:00 AM", "Sundays at 07:00 AM UTC", "on tap". */
export const whenSaid = (job: Job): string => (job.trigger === "tap" ? "on tap"
  : `${whenWords(job).replace(/^(Every|Weekdays|Once)/, (word) => word.toLowerCase())}${job.every === "interval" || !job.at ? "" : zoneAfter(job)}`);

/** The dot on a row: `none` for a job that is off and for one with no clock, a hollow ring for one that has not run, grey for one that is fine, and a colour only for an exception. */
export type Dot = keyof typeof TASKS.dot;
/** What a row says: its dot, its one line, and the tone of the line (red for a failure, amber for a step waiting on the owner). */
export type RowState = { dot: Dot; line: string; tone: "plain" | "stop" | "signal" };

/** A row's state from the job's own facts: how its last run ended (`lastParts`), whether one is going now, and how many cards it has waiting. The line is the job's summary
 *  unless something needs saying: a failure says why, a step waiting on the owner says so, a run going says it is running, and a task that is off says what switching it on agrees to. */
export function rowState(job: Job, running: boolean, waiting: number): RowState {
  const { summary } = job;
  const tapped = job.trigger === "tap";
  if (running) return { dot: "running", line: TASKS.running, tone: "plain" };
  if (!job.enabled && !tapped) {
    const agrees = job.authored && job.budget_usd !== undefined ? TASKS.whenOn(budgetWords(job.budget_usd, job.allow_cloud)) : "";
    return { dot: "off", line: agrees || summary, tone: "plain" };
  }
  if (waiting) return { dot: "wait", line: TASKS.waiting(waiting), tone: "signal" };
  if (!job.last_status) return { dot: tapped ? "none" : "never", line: summary, tone: "plain" };
  const { said, tone } = lastParts(job);
  const words = said[0]!.toUpperCase() + said.slice(1);
  if (tone === "stop") return { dot: "failed", line: words, tone: "stop" };
  if (tone === "signal") return { dot: "wait", line: words, tone: "signal" };
  return { dot: tapped ? "none" : "ok", line: summary, tone: "plain" };
}

/** The header's counts: the jobs that have a clock, how many are on, and which of those failed their last run. */
export function counts(jobs: Job[]): { on: number; total: number; failed: Job[] } {
  const clocked = jobs.filter((job) => job.trigger !== "tap");
  return { on: clocked.filter((job) => job.enabled).length, total: clocked.length,
           failed: clocked.filter((job) => job.enabled && job.last_status && lastOutcome(job).tone === "stop") };
}

/** Where a task's words show. Today reads the newest run of each task that delivers there, by the clock or by hand, day or night
 *  (`surfaces/today/reads.ts`), so the word is just "Today"; a task that lists nowhere is in Activity only, where every run is kept. */
export const deliverWords = (job: Job): string => (job.deliver?.length ? job.deliver.map((d) => (d === "today" ? "Today" : d)).join(" and ") : "Activity only");

/** The longest a failed run's reason runs on a task's row and in its history: a line, cut at a word. */
export const FAILED_ROW_CHARS = 100;

/** What a firing came to past its word: why it failed, was refused or did not finish (the console's plain reason for its code, else the first sentence of the occurrence's own), and for a
 *  run that only answered, the first line of what it said, which is all it did. Null where the word says it all. */
export function outcomeWhy(outcome: Outcome, status: string | null | undefined, reason: string | null | undefined, code?: string | null, plugin?: string | null): string | null {
  /* An unfinished run's reason opens with the console's own sentence (`core/scheduler/honest.py`), which is the plain reason; a failed one's code has its sentence here. */
  if (status === UNFINISHED) return failedLine(reason, FAILED_ROW_CHARS) || null;
  if (outcome.tone === "stop") return plainReason(code, plugin) ?? (failedLine(reason, FAILED_ROW_CHARS) || null);
  if (outcome.word === OUTCOME.answered) return failedLine(reason, FAILED_ROW_CHARS) || null;
  return null;
}

/** The outcome of a job's last firing, from the row's own facts. */
export const lastOutcome = (job: Job): Outcome => runOutcome({ status: job.last_status, code: job.last_code, tool_calls: job.last_tool_calls });

/** What the last firing came to, for a row, in two parts so the row can colour the second: when it finished, then its word (`runOutcome`, the word Today and History say, in the row's
 *  lower case) and why; or that it has not run. */
export function lastParts(job: Job): { when: string; said: string; tone: OutcomeTone } {
  if (!job.last_status) return { when: "", said: job.every === "once" ? "Not yet" : "Never run", tone: "neutral" };
  const outcome = lastOutcome(job);
  const why = outcomeWhy(outcome, job.last_status, job.last_reason, job.last_code, job.last_plugin);
  const word = outcome.word[0]!.toLowerCase() + outcome.word.slice(1);
  return { when: job.last_finished_ms ? `${dayAndTime(job.last_finished_ms)} · ` : "", said: `${word}${why ? `: ${why}` : ""}`, tone: outcome.tone };
}
/** The run of this job that is still going, if the schedule's history has one. */
export function liveRun(history: Occurrence[] | undefined, name: string): Occurrence | undefined {
  return (history || []).find((row) => row.job === name && LIVE.has(String(row.status)));
}

/** The most the route takes for one run's budget, in dollars. */
export const MAX_BUDGET = 100;

/** What one run cost, as History and the run's page say it: a script task and a reminder call no model, so their runs are local and free. */
export const runCost = (job: Pick<Job, "kind"> | undefined, run: Occurrence): string | null =>
  job?.kind === "script" || job?.kind === "reminder" ? "local · $0.00" : cost(run.cost_usd, run.price ?? "priced");

/** "$0.50", "$2.00", "$0.005": cents where they say it, more places only where the figure needs them. */
export const dollars = (usd: number): string => `$${Math.abs(usd * 100 - Math.round(usd * 100)) < 1e-9 ? usd.toFixed(2) : String(usd)}`;

/** A budget as the page says it: "$0.05", and "$0.00 · local" for a task that stays on this machine. A $0 task on a cloud model (`allow_cloud`, set by the server's
 *  own verdict on its model) cannot run, and says so rather than "local". */
export const budgetWords = (usd: number, cloud = false): string =>
  (usd !== 0 ? dollars(usd) : cloud ? `${dollars(0)} · cannot run, its model is not on this machine` : `${dollars(0)} · local`);

/** The amount in a field, or null when it is not a number of dollars from 0 to the most there is: no sign, no exponent, no empty field read as 0. */
export function budgetOf(text: string): number | null {
  const t = text.trim().replace(/^\$/, "");
  if (!/^\d+(\.\d{1,4})?$/.test(t)) return null;
  const n = Number(t);
  return n <= MAX_BUDGET ? n : null;
}

/** "Today 07:00", "Yesterday 07:00", "Jan 4 07:00": when a run was made, by the owner's calendar. */
export function dayOf(ms: number | null | undefined): string {
  if (!ms) return "—";
  const at = new Date(ms);
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(ms).setHours(0, 0, 0, 0)) / DAY_MS);
  const day = days <= 0 ? "Today" : days === 1 ? "Yesterday" : at.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return `${day} ${clock(ms)}`;
}

/* What the Tasks screen says that a read does not. */

export const TASKS = {
  title: "Tasks", newTask: "New task", yours: "Your tasks", builtIn: "Built in",
  none: "No task yet. Say one in plain words, like “every morning at 7, tell me what needs a reply”.",
  dead: "The scheduler is not running, so nothing here will start on its own.",
  /** Running, and failing every pass: what it names, and how long since a pass went well (`since`, "3h 0m"; null when none has). */
  stalled: (why: string, since: string | null): string => `The scheduler is running but cannot start anything: ${why}. ${since ? `It last went well ${since} ago.` : "It has not had a good pass since it started."}`,
  fileFailed: (why: string): string => `The schedule file did not load: ${why}`,
  noPage: "No such page.", noPageHint: "Tasks has a list and one page per task.",
  runStarted: (name: string): string => `${name} started now.`,
  /** What a switch-on from the list agrees to, said on the row of a task that is off. */
  whenOn: (amount: string): string => `${amount} a run when on`,
  /** The header's one line, and what a shut group says of itself: how many of the jobs that have a clock are on, and how many failed. */
  status: (on: number, total: number): string => `${on} of ${total} on`,
  failed: (n: number): string => `${n} failed`,
  waiting: (n: number): string => `${n} waiting for your OK`,
  running: "Running…",
  /** The dot on a row's schedule, in words: the row's name says it where the colour does not. An off row says off, and a job with no clock, nothing. */
  dot: { ok: "last run finished", failed: "last run failed", never: "not run yet", wait: "waiting for your OK", running: "running now", off: "off", none: "" },
  /** The name of a row's schedule button: "Tidy memory: last run finished. Runs every day at 03:00. Change". */
  chip: (title: string, dot: string, when: string): string => `${title}: ${dot ? `${dot}. ` : ""}Runs ${when}. Change`,
  runNow: (title: string): string => `Run ${title} now`,
} as const;

export const TASK = {
  youSaid: "You said", willDo: "What it will do", rules: "Rules for every task",
  rule: ["Changes wait for your OK in the morning.", "A task can't create another task."], runs: "Recent runs", deleteTask: "Delete task",
  /** The page's cards: when it runs, what the owner sets on a task of their own, and the full account behind the one sentence in the head. */
  schedule: "Schedule", runsAt: "Runs", settings: "Settings", howWorks: "How it works", builtIn: "Built in",
  /** The last line of a built-in job's account, and the only place its key is said. */
  source: (key: string): string => `Built in · core/jobs/manifest.py · ${key}`,
  /** The four cells under the head (`kernel/ui/Touches`): what it reads, writes and sends, and whether it asks a model and where. */
  touches: "What it touches", reads: "Reads", writes: "Writes", sends: "Sends", nothing: "Nothing", sendsAsk: "Web reads need no tap; nothing else without asking",
  model: "Model", modelNone: "None", modelUnset: "None set up", modelHere: "On this machine", modelCloud: "Cloud models",
  delivers: "Shows up in", space: "Space", modelHint: "Chosen here. A task can't switch its own model.",
  modelLocal: "Runs on your network, so what it reads stays home.", modelMore: "A cloud model lets this task use models that bill you, up to its budget.",
  modelTitle: "The model this task runs on", asks: "Before each run", instructions: "What it does", script: "Script", shows: "What it shows",
  asksOn: "Asks you first", asksOff: "Runs on its own",
  budget: "Budget per run", budgetLabel: "Budget per run in dollars", save: "Save", cancel: "Cancel", done: "Done", change: "Change", changeBudget: "Change the budget per run",
  budgetOn: "The most one run may spend on models that bill you. 0 keeps it on this machine.",
  budgetOff: "Agreed when you switch it on. 0 keeps it on this machine.",
  budgetBad: "Enter the most one run may spend, from $0 to $100, to switch it on.",
  delete: "Delete", deleteAsk: (name: string): string => `Delete “${name}”? It stops running; its runs and what they cost stay in Activity.`,
  never: "It has not run yet.", finished: "Finished just now", gone: "There is no such task.", gonePage: "It may have been deleted.", open: "Open Tasks", back: "Tasks",
  backTo: (task: string): string => `Back to ${task}`, answer: "What it said", saidNothing: "It finished without saying anything.", inChat: "It said it in a chat.", openChat: "Open the chat",
  seeWork: "See the work →", runGone: "No such run.", runGoneHint: "It may have been cleared.", runNoReason: "It did not say why.",
} as const;

export const NEW = {
  title: "New task", sub: "Say what and when. Check what it understood, then save. A task is saved switched off, and runs only once you turn it on; a reminder starts on.", label: "What and when",
  placeholder: "every Friday at 17:00, list my open tasks and draft a short note to the team",
  understood: "Understood as", schedule: "Schedule", does: "Does", delivers: "Shows up in", space: "Space", noSpace: "No space", starts: "Starts",
  budget: "Budget", preAllowed: "Pre-allowed", none: "None",
  model: "Model", pickModel: "Choose a model", modelTitle: "The model this task runs on. Any model you have set up, on this machine or not.",
  itsProvider: "its provider",
  cloudSpend: (to: string, usd: number): string => `A cloud model: what it reads is sent to ${to}, and it may bill you${usd > 0 ? `, up to $${usd.toFixed(2)} a run` : ""}.`,
  budgetWords: (usd: number): string => (usd > 0 ? `$${usd.toFixed(2)} per run` : "Stays on this machine"),
  startsOff: "Off, until you approve its card", reading: "Reading it…", cancel: "Cancel", save: "Save task",
  saved: (name: string): string => `${name} is saved, and off. One card is waiting for your tap to turn it on.`, notSaved: "That was not saved",
  kind: "Kind", shows: "Shows", reminds: "A reminder. Today shows these words; no model runs, and it costs nothing.", startsOn: "On, as soon as you save it",
  asTask: "Make it an AI task instead", asReminder: "Make it a reminder instead", saveReminder: "Save reminder",
  savedReminder: (name: string): string => `${name} is saved, and on. Its words show in Today at that time.`,
  made: (day: string): string => `New task · ${day}`,
} as const;
