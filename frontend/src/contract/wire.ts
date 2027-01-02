/* THE WIRE: every shape core sends this build, and nothing about how a surface draws it.
 *
 * Ring 0: it imports NOTHING; `eslint.config.js` refuses an import out of `contract/` (`tests/eslint-walls.test.ts`). The wire is
 * channel-neutral: nothing here may assume a browser.
 *
 * THE VERSION RULE. `CONTRACT` carries one integer per shape. Adding a field does NOT bump it (an older reader ignores it); removing a
 * field or changing what one means DOES. The server serves only the current version; the browser reloads when idle on a mismatch
 * (`kernel/lib/stream.tsx`'s `hello`); any other consumer must refuse a number higher than it knows. `TURN_CONTRACT` in
 * `core/loop/frames.py` states the same rule.
 *
 * WIRE PAYLOAD TYPES LIVE HERE; `kernel/lib/turntypes.ts` and `approvaltypes.ts` re-export them. `kernel/` keeps the
 * PRESENTATION shapes (`TraceLine`, `Turn`, `Message`, the fold state, `FrameSink`): how this UI draws a turn, not what core sent.
 */

/** The wire version this build speaks, one integer per shape. A new step KIND bumps `trace`: an older reader has no arm for it. */
export const CONTRACT = { turn: 1, trace: 2, approval: 1 } as const;

/** The turn-frame vocabulary, in emit order (a resumed turn re-enters at `routed`). `core/loop/frames.py`'s `TURN_FRAMES` is the same
 *  tuple; `tests/contract/test_wire_contract.py::test_the_turn_frame_names_agree` pins both to the server's publish sites. */
export const TURN_FRAMES = [
  "accepted", "queued", "routed", "span", "delta", "waiting", "done", "error", "lost",
  "resumed", "subagent", "tool_started", "tool_settled", "ping", "steered", "steer_taken", "reports_taken", "finishing", "compacting", "tool_progress",
] as const;

/** What this conversation has spent, as `sessions.cost_of` computes it. */
export type Cost = {
  runs?: number; cost?: number;
  /** Steps, not turns: every priced row this conversation's runs produced. */
  events?: number;
  tokens_in?: number; tokens_out?: number; cache_read?: number;
  /** Input written to the cache this turn, billed at a premium over a fresh token. */
  cache_write?: number;
  /** `cache_read / (tokens_in + cache_write + cache_read)`, or null when nothing was read. Computed server-side: never divide by
   *  `tokens_in` alone. */
  cache_efficiency?: number | null;
};

/** What a held plan carries, as the plan card renders it: a projection of `core.types.TaskSpec`, the owner's words and the plan's steps. */
export type TaskSpecView = {
  goal?: string;
  target_namespace?: string;
  raw?: string;
  /** The plan Plan mode's first leg wrote, one entry per step: `asks` why it will ask ("" when not), `tools` the offered tools it
   *  would call. Absent when the model could not write a plan. */
  steps?: { text: string; asks?: string; tools?: string[] }[];
};

/* THE FRAMES A TURN CAN EMIT. */

/** First, before the work starts: the run this turn watches, the handle to stop it and to reconnect from `/runs/{trace_id}/stream`. */
export type AcceptedFrame = {
  trace_id?: string; session?: string;
  /** The row the server wrote for what was said, so a live turn and its stored message are ONE identity (`runtime.toMessages`). */
  message_id?: number;
};

export type RoutedFrame = {
  ns?: string; model?: string; adapter?: string; local_only?: boolean;
  rules_fired?: string[]; allowed?: boolean; reason?: string;
  /** The owner's words as the model receives them. */
  goal?: string;
  /** The fired rules in the owner's words, composed server-side; the ids stay in `rules_fired`. */
  route_words?: string;
  /** `"private"` when the model returns its reasoning encrypted (there will never be a fold), `"shown"` when it sends readable thinking. */
  reasoning?: "private" | "shown";
  /** The ceilings this run is under, resolved per run (`Caps`: the dial, the conversation's override, the policy default). */
  cap_max_tokens?: number | null;
  cap_max_tool_calls?: number | null;
  cap_max_wall_s?: number | null;
  /** When the run's row started, by the server's clock (after routing, so seconds after the send under load). The working line counts
   *  from the send (`TurnParts.startedAt`) and reads this only where it is earlier. */
  started_ts?: number | null;
  /** What this LEG's step numbering picks up from — non-zero only on a resumed run. */
  steps_before?: number;
  /** What this turn read from memory, as `runs.memory_used` holds it and the trace's `memory` step carries back. Null or absent when
   *  it read nothing. */
  memory?: MemoryItem[] | null;
};

/** One claim line (or `MEMORY.md`'s head cut) a turn was handed: `core.memory.retrieval.memory_block`'s item, unchanged live, reopened
 *  and in `runs.memory_used`. `line_no`, `claim` and `bytes` are OPTIONAL: an old `"pinned"` row has only `path` and `reason`, and is
 *  shown as unknown, never as a zero-length claim at line zero. */
export type MemoryItem = {
  path: string;
  /** 1-based; `0` for `MEMORY.md`'s head cut. */
  line_no?: number;
  /** The claim's own words, verbatim — `""` for a head/digest cut that is not one claim. */
  claim?: string;
  bytes?: number;
  /** Present only on a `"hit"`: the other reasons are not ranked. */
  score?: number;
  /** The query terms a `"hit"` matched, so a wrong hit explains itself. */
  terms?: string[];
  /** `"head"` (MEMORY.md's prefix), `"hit"` (a search match), `"digest"` (the newest-claims fallback), or `"pinned"` (carried from an
   *  earlier turn because this conversation's prefix is frozen). */
  reason?: "head" | "hit" | "digest" | "pinned";
};

export type SpanFrame = {
  trace_id?: string;
  span_id?: string;
  parent_id?: string | null;
  /** `model_call` | `tool_call` | `thinking`. A thinking span carries `text` and no price: its tokens are on the turn's own event. */
  kind?: string;
  text?: string; model?: string;
  /** The routing tier this call ran under (`fast`, `hard`, …). */
  tier?: string;
  tool?: string; tokens_in?: number; tokens_out?: number;
  cache_read?: number; cost?: number; allowed?: number; /** A tool call only: what became of it, the one word every screen reads (`core/outcome.py`, worded in `kernel/lib/calls.ts`), live and reopened alike. */ outcome?: CallOutcome;
  latency_ms?: number; status?: string;
  /** The provider slug the call went to (`custom`, `ollama-local`) — which endpoint answered. */
  provider?: string;
  /** ON A STORED `spawn` LINE ONLY: where the background tasks that call started went (`core/sessions/transcript.reach_of_children`), as the
   *  fields of their model and tool calls a receipt reads. Absent on a live span (the tasks have not run) and on a spawn that started nothing. */
  reach?: ChildCall[];
  /** ON A STORED `spawn` LINE THAT RAN: how many of the tasks it started are not over (`core/sessions/transcript.unfinished_children`): waiting to start, going, or
   *  parked for the owner. `0` is a read that counted and found none, including a spawn that started nothing; absent is a line only watched (a live span), whose
   *  tasks nobody has counted. A receipt is partial while it is above 0. */
  unfinished?: number;
  /** The recorded waits (migration 077), the same object live (`span_frame`) or reopened (`steps_of`). `by` is `"chain"` on a wait the
   *  chain took on a rate limit; `hint_s` what the provider asked for. `string` is a defensive branch, not what either side sends. */
  timings?: string | {
    attempts?: {
      status?: string | number; waited_s?: number; by?: string; hint_s?: number;
    }[];
    /** How long the call took to say its first word, a thought or a piece of a tool call, in ms (`core/inference/sdk.py`'s `Deadline`); absent for a call nobody watched stream. */
    ttft_ms?: number;
    /** The window the receipt's "Context" is a share of, the request's size as the compaction trigger read it (the share's numerator), and that request by section, in tokens (`core/agent/turn.py`); on a model call, live and reloaded. */
    context_window?: number; context_size?: number; context_tokens?: Record<string, number>;
    /** `true` when no window was known for the model and `context_window` is the fallback compaction uses: the receipt says the tokens read, not a share. Absent when the window was known. */
    context_assumed?: true;
    /** `false` on a model call whose provider sent no usage (`core/inference/model.py`): its tokens are unknown, not zero. Absent when it reported, and the only value there is. */
    usage_reported?: false;
    /** The thinking inside `tokens_out`, as the provider counted it; `null` when it gave no count (never 0 for that), absent on a call from before the field. */
    thought_tokens?: number | null; sent?: false; // `sent: false`: the prompt never left, so the model named was not reached
  } | null;
  /** On a model call: the pass that made room for it, as the facts a receipt reads (`core/compaction/domain/record.receipt_facts`: `rung`, `outcome`, `caller`, `before`, `after`, `freed`, ...),
   *  live and on a reloaded turn's line, so "k rebuilds" draws the same watched or reopened. Never the checkpoint's words. Absent when no pass came before the call. */
  compaction?: Record<string, unknown>;
  /** When this span ENDED, in epoch ms (`events.ts`). */
  ts?: number;
  /** What the tool was asked to do, redacted and capped server-side; absent when nothing safe and short can be said. */
  input_summary?: string; /** What the call is doing, in words (`core/tools/doing.py`): a checked connector's own verb or "Using <title>"; absent on a built-in tool and an unlisted name, which the browser words itself (`BUILTINS`). */ doing?: string;
  /** Set on a reopened span written before migration 075; never on a live one. */
  summary_unkept?: boolean;
  /** The arguments (migration 086), parsed JSON, redacted and capped as `says` is; a `text`/`content` argument arrives as
   *  `{len, sha256}`. `null` on an older row; `undefined` on a span that is not a tool call. */
  input?: unknown;
  /** Whether this span ran on this machine — the fact the row recorded when the admission gate measured its endpoint (`events.on_machine`), carried rather than
   *  re-derived from the provider's name, which can be re-pointed. True it stayed, false it did not, absent when nobody recorded it: absent is never Stayed and never Cloud. */
  local?: boolean;
  /** Which step this is, counted against the rows `max_tool_calls` is enforced on. Tool calls only. */
  step?: number;
  /** The control plane's own work, told apart from the answer (migration 051); `says` is the owner's word for the job. */
  overhead?: boolean;
  purpose?: string;
  says?: string; /** On a refused call (`outcome` refused or sent_back): why it did not run, without the rule's id (`core/runs/toolrefused.why`), live and reopened alike. */ why?: string;
  /** Why a tool call failed (`status: "error"`): `exception`, `timeout`, `http_error`, `not_run`, `search_refused`, `malformed_call`
   *  or `runner_unavailable` (`looprecord.recorded`). */
  reason?: string; /** On a `web_fetch` whose page held instructions for an assistant (`fence.ignored`): the thread says so in one quiet line. */ ignored?: true;
  /** A `bash` call's exit code (non-zero is `status: "error"`) and how long the tool itself ran in ms, as recorded with the row (migration 167). An older row has
   *  no `ran_ms`, and its `exit` is read off its `exit N` line (`record.exit_of`); a call that never ran has neither. */ exit?: number; ran_ms?: number;
  /** A plugin's sign-in or folder failure, said by the platform (`core/runs/notices.py`) when `reason` is `credential_missing`,
   *  `credential_refused`, `folder_missing` or `folder_not_allowed`. Draw it as a system notice, not the model's words. */
  notice?: Notice;
  /** Whether a `bash` call ran behind a real isolation boundary (`core.sandbox`); absent on a tool that makes no such claim. */
  isolated?: boolean;
  /** The session box (16 hex digits) a `bash` call ran in (`core.sandbox`). */
  box?: string;
  /** THE HOSTS A PLUGIN CALL'S ROOM COULD REACH (migration 122), off the plugin's accepted spec when the call ran: `[]` for a room
   *  with no network, absent on a built-in tool, on a call that never ran and on a row older than the migration. */
  hosts?: string[];
};

/** One piece of one model's output (`runbus.delta_frame`). `label` `"answer"` is the run's own work; anything else is a metering
 *  purpose (`intent`, `critic`, `compaction`). `channel` splits thinking from answer. `block` changes when a new model call starts,
 *  so narration before a tool call and the answer after it are not joined. */
export type DeltaFrame = {
  label?: string;
  channel?: "answer" | "thinking";
  block?: string;
  text?: string;
  /** What a non-answer stream is doing, in the owner's words (`metered.PURPOSES`). */
  says?: string;
};

/** PERMISSION MODES (`core/loop/mode.py`; the sentinel enforces them, `policy/modes.go`): `manual` asks before every edit and command (read-only commands run), `accept_edits`
 *  (default) runs workspace edits in the runner without a card, `plan` stops on a plan card then is Accept edits, `auto` adds workspace deletes, fetched
 *  code and computed targets. No bypass. `mode` on the turn body (with `plan_approved: true`), `POST /sessions`, `PATCH /sessions/{id}`, every session
 *  row; `ask` and `act` read as `manual`. `tools: "memory"` (with `about`) or `"without:<plugin>"` narrows a turn. */
export type PermissionMode = "manual" | "accept_edits" | "plan" | "auto";
export const PERMISSION_MODES: readonly PermissionMode[] = ["manual", "accept_edits", "plan", "auto"];
export type ApprovalScope = "once" | "run" | "mark" | "chat" | "chat-prefix" | "always"; // `chat`: the card's mode-controlled case, or another space's plugin's reads (`SPACE:elsewhere`), `chat-prefix`: its prefixes, until Start clean
/** "Allow for this chat" (`modeverdict.chat_offer`): the case, its words, the prefixes `chat-prefix` grants; the sentinel works the grant out at the spend. */
export type ChatOffer = { class: "workspace-write" | "unread-code" | "workspace-destroy" | "fetched-code" | "computed-target" | "command"; words: string; prefixes: string[] };
/** A card's third line: the Guard's word and its source, `guard` (the sentinel's signed verdict) or `unverified` (`modeverdict.recommendation`). */
export type Recommendation = { text: string; source: "guard" | "unverified" };
/** A card's face (`core/security/cardlines.py`): four lines of at most twelve plain words, never filled from `reason`; the page works out nothing. */
export type CardLines = { what: string; why: string; risk: string; recommends: string };

/** A stop that says why: the plan card's Reject posts `{ reason: "plan-rejected" }` to `/runs/{id}/cancel` (`core/runs/cancel.py`);
 *  the run ends `cancelled` and keeps `says` on its row. `tests/contract/test_plan_reject_lockstep.py` keeps every spelling one. */
export const PLAN_REJECTED = { reason: "plan-rejected", says: "Plan rejected. Nothing ran." } as const;

/** WHY A TURN WAS REFUSED, as facts a page can act on (`core/runs/refusal.py`). `tools_fill_window`, on a `refused` ending: the tools offered this
 *  turn, with the answer kept back, fill the model's window, so nothing was sent. `plugin` is the slug of the plugin whose tools are the biggest
 *  share, null when no plugin's tools were offered; `window` and `tools` are token counts. `proxy_refused`, on an `error` ending: the vault's proxy
 *  refused `host`:`port`; `says` is the fix (`core/inference/proxy_refusal.py`). `key_refused`: the provider refused the model's key or sign-in
 *  (links to Models › Providers). `no_model_allowed`: the gate refused every model the turn could use, and the page links to Models, where one is allowed. Written by the room, so the server validates each field; a field it could not trust is null. */
export type Refusal = {
  reason: "tools_fill_window" | "proxy_refused" | "key_refused" | "no_model_allowed";
  plugin?: string | null; model?: string | null; window?: number | null; tools?: number | null;
  host?: string; port?: number; says?: string;
};

export type StoppedFacts = {
  /** `commands` and `rooms` carry the most each took at once (`count`); `in_flight` is a plugin call cut while it ran, named by `tool`, whose outcome is not known. */
  cut: { cut: "commands" | "rooms" | "in_flight" | string; count?: number; tool?: string }[];
  let_finish: string[];
  children: number;
  /** True when the Stop found a message the run had not read and the next run carries on with it (`continues`): `says` then opens "Interrupted to read your message." in place of "Stopped.". */
  interrupted?: boolean;
  /** The agent's drain for an update stopped it, not the owner (`core/runs/cancel.BY_RESTART`): `says` opens "Stopped: the assistant restarted for an update.". */ restart?: boolean;
  says: string;
};

export type DoneFrame = {
  trace_id?: string; status?: string; output?: string; approvals?: Approval[]; cost?: Cost;
  /** On a `status: "error"` ending, the words the turn had already written when it stopped (`core/runs/kept`): `output` is then only why it stopped. Absent when it had written none. */
  kept?: string; /** The step limit an `ok` chat turn reached (`core/runs/capped.py`): the tab offers Continue. */ capped?: number;
  /** On a `status: "refused"` ending the server can explain with facts: `reason` names it and `refusal` carries them. */
  refusal?: Refusal;
  /** The row the server wrote for the ANSWER (the pair `accepted` starts). */
  message_id?: number;
  /** WHAT THE RUN LEFT UNREAD, the next run: a Stop pressed with a message waiting ends this run and starts that one with it, and the tab
   *  follows it (`core/chat.py`, `bookkeeping`). Absent when nothing was waiting. */
  continues?: { trace_id: string; message_id: number; text: string };
  /** WHAT A STOP DID, on the `done` of a run that was stopped (`core/runs/stopfacts.py`): what it cut (`commands`, `rooms`, each with a count), the background tasks stopped with
   *  it, the calls it let finish because the owner had approved them and they were already executing, and `says`, the sentence the screen shows. */
  stopped?: StoppedFacts;
  /** The plan, on a `needs_spec` turn only. `spec_prompt` is what Send will send, composed by the server; `asked_id` the question
   *  it replaces. */
  spec?: TaskSpecView;
  spec_prompt?: string;
  asked_id?: number;
  /** The slug of the report this run filed; empty on an ordinary turn. */
  report?: string;
  /** What the turn did, in words, from the run's ledger rows. */
  did?: string[];
  /** The model that ANSWERED (`runs.model`): the chain may have moved past the one `routed` named. */
  model?: string | null;
  /** The run's wall time (`runs.ended_ts - runs.started_ts`); absent when it never settled. */
  took_ms?: number | null;
  /** Ledger rows THIS RUN produced; `cost.events` is the whole conversation's. */
  events?: number;
  /** A leg that DIED: the exception, for the log, never shown. An `error` ending also carries `output` (the sentence) and `reason`; a
   *  parked ending carries it with `resumed: false`, the pause still standing. */
  error?: string | null;
  /** Why a `status: "error"` ending happened: `crash` (a relay or resume thread died), `refused` (refused access, nothing ran),
   *  `model_unavailable`, `room_unreachable`, or `restarting` (the agent drained for an update and started nothing). A dropped stream is none (`relay._reconcile`). */
  reason?: string;
  /** On every ending of a RESUMED leg: `true` whether it finished, paused again or died; `false` only when the leg never started and
   *  the pause stands. Absent on a first leg's ending. */
  resumed?: boolean;
  /** `true` on a resumed leg's ending when a stop won the run before the leg could claim it: nothing ran, and the stop settles the thread. */
  stopped_underneath?: boolean;
  /** `true` on an ending read off the run's row, not a frame (`relay._reconcile`, `cell/api._from_the_durable_row`). */
  from_store?: boolean;
  /** The door's transcript write for this ending raised: the exception, for the log; `status` and `output` stand. */
  bookkeeping_error?: string;
  /** `false` on the room's durable fallback: not replayed from the ring. */
  replayed?: boolean;
};

export type ErrorFrame = {
  trace_id?: string;
  error?: string;
  /** `crash` (an unexpected error) or `refused` (the sentinel gave no access; nothing ran), from `runbus.launch`. */
  reason?: string;
  /** The sentence to show; `error` is the exception, for the log. */
  output?: string;
};

/** A rate limit being waited out (`frames.waiting_frame`): a status line until the next frame, never a step; the stored record is the
 *  `by: "chain"` attempt on the following call. */
export type WaitingFrame = {
  model?: string; seconds?: number; until_ms?: number; reason?: string;
};

/** A background task this turn started (`frames.subagent_frame`): the child's trace id, its title, its status and route. */
export type SubagentFrame = {
  subagent?: string; title?: string; status?: string; model?: string | null;
  why?: string | null;
};

/** A TOOL CALL BEGAN (`frames.tool_started_frame`): the one live fact a stored span cannot say, since a span is written when its call ends. Memory only, in the replay
 *  ring and nowhere else; the call's own `span` frame (the same `span_id`) ends it. A helper's open line draws it with its `summary` (`tracesteps.callUnderWay`); the Overview reads it through `OverviewFlying`. */
export type ToolStartedFrame = {
  trace_id: string; span_id: string; tool: string; plugin: string | null; ts: number; /** The call's one redacted line, as its span's `input_summary` will say it. */ summary?: string; /** What it is doing, in words: the same as its span's `doing`. */ doing?: string;
};

/** A RUNNING CALL'S LAST LINES (`frames.tool_progress_frame`): whole lines, cleaned and redacted as its stored output is, with what it has printed in all. Page only; the ring keeps the newest, its `span` ends it. */
export type ToolProgressFrame = { trace_id: string; span_id: string; tail: string[]; lines: number; bytes: number; ts: number };

/** A STOP LANDED WHILE AN APPROVED CALL WAS EXECUTING (`frames.finishing_frame`): the run lets it finish and records its result, since cutting an irreversible call mid-flight
 *  would leave an error over an effect that may have happened. Said once, so the screen is not silent until the call returns. */
export type FinishingFrame = { trace_id: string; tool: string; ts: number };

/** THE LOOP IS WRITING A CHECKPOINT OF THE CONVERSATION (`frames.compacting_frame`): `done: false` when it starts asking the summariser, `done: true` when it is over, so the wait before the
 *  first word has a name. A turn's own pass adds where the summariser runs and its budget (`on_machine`, `budget_s`), then whether that ran out and older steps were trimmed (`trimmed`). */
export type CompactingFrame = { trace_id: string; done: boolean; ts: number; on_machine?: boolean; budget_s?: number; trimmed?: boolean };

/** A TURN THAT IS NOT STARTING YET, and why (`runbus._hold_conversation`; the chat route's answer to a message the run cannot take). `turn_in_front`: it waits for the answer in
 *  front of it in this conversation. `agent_not_responding`: sent in answer to a message for a run nothing is reading; nothing was written, the words stay in the box. */
export type QueuedFrame = { trace_id: string; ts?: number; note?: string; reason?: "turn_in_front" | "agent_not_responding" };
/** `GET /sessions/{id}/sent/{client_msg_id}`: the message the conversation took under that id (404 when none), its run, its row, whether it started the run, and the run's state while live. */
export type SentMessage = { trace_id: string; message_id: number | null; started: boolean; live: "running" | "local" | "cloud" | "paused" | null };

/** THE DOOR TOOK A MESSAGE THE OWNER SENT WHILE THIS RUN WENT (`frames.steered_frame`): it is in the run's inbox and the thread, and the run reads it at its next step
 *  boundary. `message_id` is its thread row. Additive, so `CONTRACT.turn` stays 1. */
export type SteeredFrame = {
  trace_id: string; message_id: number | null; client_msg_id?: string | null; ts: number;
  /** What was said, so a tab that did not send it draws it inside the running turn. */
  text?: string;
  /** The conversation, and true on the answer to a retry the door had already taken. Both ride the POST's own first frame, which is `steered` where a new run's is `accepted`. */
  session?: string; duplicate?: boolean;
  /** False when the sentinel did not confirm the words as the owner's: the model still reads them, but an outbound string quoting them asks. */
  trusted?: boolean;
};

/** THE LOOP READ THOSE MESSAGES (`frames.steer_taken_frame`): `message_ids` are the thread rows it took, together, in the order sent, and `skipped_calls` the calls of the
 *  reply it was working through that the message overtook (each told "Not run"). The step list draws "Read your message" here. `answered` is true when the run had already given its
 *  answer and read the message after it: that answer goes on, the next words continue it, and the thread stores one answer after the message; false when it read the message
 *  between two tool calls, where what it had said is narration and no row. Additive. */
export type SteerTakenFrame = { trace_id: string; message_ids: number[]; skipped_calls: string[]; answered?: boolean; ts: number };

/** THE LOOP WAS HANDED ITS BACKGROUND TASKS' REPORTS (`frames.reports_taken_frame`): `tasks` are their runs. `answered` is true when it had already written its answer and
 *  writes it again with the reports in front of it: the new answer takes the old one's place under a quiet line, never beneath it. Additive. */
export type ReportsTakenFrame = { trace_id: string; tasks: string[]; answered: boolean; ts: number };

/** A TOOL START TAKEN BACK (`frames.tool_settled_frame`): the call `tool_started` named will not run (the gate held or refused it), so it is no longer under way, and its own `span` frame still lands
 *  when its row is written. Memory only, as `tool_started`; the chat draws nothing from it. */
export type ToolSettledFrame = { trace_id: string; span_id: string; ts: number };

/** A paused run's second leg starting (`frames.resumed_frame`), with the decision that lifted it: the same fields a reload attaches to
 *  the paused `TraceStep`. Absent, not null, on a crash-recovery resume. */
export type ResumedFrame = {
  trace_id?: string; ts?: number;
  approval_id?: number;
  decision?: "approved" | "denied" | "expired";
  decided_at?: number;
  decided_by?: string | null;
  decided_via?: DecidedVia;
  scope?: "once" | "run" | "mark" | "always" | null;
  /** Whether the door verified this decision's tag (`decision_mac.vouches`). `false` is a row nothing signed (the room can write
   *  `approvals`), never drawn as anybody's tap (`decidedAs`). */
  decision_verified?: boolean;
};

/** How a card was closed (`approvals.decided_via`): `single`/`bulk` a tap, `expired` the clock, `withdrawn` a run that moved past it,
 *  `stopped` a stop, `revoked` a standing grant's revoke, `null` a row older than migration 054. */
export type DecidedVia = "single" | "bulk" | "expired" | "withdrawn" | "stopped" | "revoked" | null;

/** One held call, as `GET /api/v1/approvals` serves it. */
export type Preview = {
  kind?: string | null;
  ns?: string | null;
  path?: string | null;
  expected_sha256?: string | null;
  why?: string | null;
  diff?: string | null;
  tool?: string | null;
  action?: string | null;
  /** The held call's raw arguments as JSON text, which the card's `content_sha256` is over (`approval_previews.arguments`); absent when the
   *  call was too large to spool or no spool exists. The draft card is drawn from it, only while `action` agrees (`kernel/shell/mailfields.ts`). */
  arguments?: string | null;
  /** Where the call was fingerprinted to run (`approval_card.card_view`, the cwd the card's `content_sha256` is over): the row the gateway ends the action's text
   *  with is this place, and only a row that says exactly this is the gateway's. Empty or absent when the call has none, and then the action's last row is the call's own. */
  cwd?: string | null;
  /** A private-data card's From, To and What-leaves (`approval_card.shown_private`), present only while the guard's preview tag covers it: a card
   *  whose stored block was rewritten serves none and can only be denied. Null on every other card. */
  private?: PrivateBlock | null;
  /** A `PLUGIN:install` or `PLUGIN:update` card: the plugin as the install proposes it, and the same card as plain text. */
  plugin?: PluginCard | null;
  card_text?: string | null;
};

/** What a private-data card says leaves, where it came from and where it goes. `match` is the sentinel's reading, never the value: `class` (a shape such as
 *  `ssn`, or a mark such as `name`), `source` (`shape`, or the note a mark came from), `would` and `masked` (a shape's last digits, "•••-••-6789"). `leaves` is one
 *  line per thing that leaves, `sources` the labels of what the session read before the call (`mcp__<plugin>__<tool>` for a plugin, else the tool and what it
 *  named), `host` where the call goes. */
export type PrivateBlock = {
  match: { class: string; source: string; would: string; masked: string } | null;
  leaves: string[];
  sources: string[];
  host: string;
};

/** A skill a package brings, as its install card shows it: the whole `SKILL.md` the tap grants, whether it loads (one with scripts never
 *  does), `always` (refused at install), and `allowed_tools` ([] for all of the plugin's own). An older card carries name and loaded only. */
export type CardSkill = { name: string; loaded: boolean; text?: string; always?: boolean; allowed_tools?: string[]; verdict?: string; findings?: string };

/** One tool of an install card (`core/plugins/domain/installcard.py::build`); `source` says where `default_posture` came from; `hid`, that its text hid characters; `ask_only`, that it is held at Ask for good. */
export type CardTool = {
  name: string; description: string; direction: string; default_posture: string; source: string;
  legs: { private: boolean; untrusted: boolean; exfil: boolean }; hid?: boolean; ask_only?: true;
};

/** A space as its install card carries it: the manifest in the console's canonical spelling (`core/spaces/domain/manifest.py`, `Space.to_dict`). */
export type SpaceCard = {
  name: string; title: string; icon: string; hue?: string; template?: string; memory: { area: string }; plugins: string[]; asks: string[];
  watch: { id: string; plugin: string; tool: string; args: Record<string, unknown>; every: string }[];
  /** `columns` is absent from a block that draws no rows of its own: a file widget, or a block that waits (`Block.to_dict` leaves an empty one out). */
  blocks: { id: string; kind?: string; from?: string; feed?: string; waits?: { on: string; says: string }; title?: string; columns?: string[]; today: boolean }[];
};

/** One installed space as `GET /spaces` and `GET /spaces/{name}` give it (`core/spaces/app/listing.py`): the header, what it suggests and offers, and the owner's layout of it.
 *  `title` is the one in force (the owner's name, else the manifest's), `hue` one of the series tokens `c1` to `c6`, `template` the name of the template it was made from. */
export type SpaceRow = {
  name: string; title: string; manifest_title: string; icon: string; hue: string | null; template: string | null;
  plugins: string[]; asks: string[]; files: string | null; memory: { area: string; sealed: boolean }; layout: { hide: string[]; title: string | null }; chats: number;
  source: string; installed_at: number;
};

/** The file index of a space that reads folders (`GET /spaces/{name}/files`, `core/fileindex/app/overview.py`). `percent` is none until every folder has been listed. */
export type FileFolder = { path: string; mode: string; files: number; done: number; percent: number | null; state: "waiting" | "indexing" | "indexed" | "failed" | "blocked"; says: string };
export type SpaceFiles = {
  plugin: string; folders: FileFolder[]; files: number; done: number; percent: number | null; indexing: boolean;
  types: { kind: string; label: string; count: number }[];
  never: { shipped: string[]; own: string[]; max: number };
  recent: { path: string; what: "new" | "changed"; at: number }[];
  attention: { kind: "tool" | "folder" | "file"; title: string; says: string; cause: "tool_off" | "not_listed" | "too_large" | "unreadable" }[];
};
/** `GET /spaces/{name}/files/search?q=`: the files the words are in. `excerpt` is a stranger's text, empty where only the name matched. */
export type FileSearch = { words: string[]; partial: boolean; hits: { path: string; name: string; kind: string; excerpt: string }[] };

/** What a template pre-picks. `source` is a `checked:` or `registry:` name when the pick can be started from the page, empty when it cannot. */
export type SpacePick = { name: string; kind: "checked" | "registry" | "package" | "github"; source: string };

/** A template of `GET /spaces/templates` (`core/spaces/domain/templates.py`): what the New space page offers, and the manifest a new space of it starts from. */
export type SpaceTemplate = {
  id: string; name: string; icon: string; blurb: string; widgets: string; picks: SpacePick[];
  /** The optional pack it belongs to: `homelab` when it brings a plugin that needs a service on your own network. Null: anyone can use it. */
  pack?: string | null;
  reads: { label: string; value: string; folders: boolean };
  space: SpaceCard;
};

/** `POST /spaces`: the name a requested space will have, and the source to start its one install card with. `made`: a space that runs nothing and installs
 *  nothing was made at once, with no card, and `source` is empty. */
export type SpaceAsked = { name: string; title: string; template: string; source: string; made?: boolean };

/** A first-run preset of `GET /spaces/presets` (`core/spaces/app/presets.py`): the spaces it brings, by the title a new one has and whether the owner holds one, the `checked:` sources
 *  it suggests, and `layout`, the line under it. `POST /spaces/presets/{id}` remembers the choice and answers the spaces still to start, each as `POST /spaces` does. */
export type SpacePreset = {
  id: string; name: string; icon: string; blurb: string; layout: string; picks: string[];
  spaces: { template: string; title: string; held: boolean }[];
  /** As a template's: `homelab` when a space it brings is in the homelab pack. */
  pack?: string | null;
};
export type PresetChosen = { preset: string; spaces: SpaceAsked[] };

/** A watch rule's state now (`core/spaces/app/blocks.py`): `off` when its tool is not a read at Allow, with no data; `stale` when the latest read failed and
 *  the last good data is shown, with `says` the failure and `at` when that data was read; `failed` when it failed and there is none; `waiting` before its first read. */
export type SpaceRuleState = "ready" | "stale" | "failed" | "waiting" | "off";

/** The one cause of a failed read the owner can act on (`core/spaces/domain/failure.py`). */
export type SpaceWhy = "signed_out" | "refused" | "not_started" | "slow" | "unreachable" | "other";

/** `data` is the tool's `structuredContent`, or `{"text": ...}` for a tool that answers in words. Both, and `says`, are a stranger's words. `why` is on a `failed` or `stale` rule only: it is
 *  what the page words for the owner, and `says` of such a rule is the record of what the room answered, which the page does not print. */
export type SpaceRule = {
  id: string; plugin: string; tool: string; every: string; state: SpaceRuleState; says: string; why?: SpaceWhy;
  /** On a `failed` or `stale` rule whose room would not start (`why` is `not_started`): the broker's own words for it, one line, which are the owner's to read and are what the plugin's page shows. */
  reason?: string;
  at: number | null; tried: number | null; data: Record<string, unknown> | null;
  /** On a `failed` or `stale` rule: when it is read next, in epoch ms (backing off, doubling up to 6 hours). `null` on a `failed` rule
   *  the owner asked to read again: it is read at the next pass. */
  retry_at?: number | null;
};

/** A block of the console's own that is not a watch rule's: rows it composes (`chats`, `memory`, `tasks`) or a widget of the space's file index (`files-*`). */
export type SpaceFeedName = "chats" | "memory" | "tasks" | "files-ask" | "files-folders" | "files-types" | "files-never" | "files-attention" | "files-recent";

/** A linked app (`core/spaces/domain/manifest.py` `App`): a service the owner runs that refuses to be framed, named with the address its button opens and the line under it. */
export type SpaceApp = { name: string; open: string; says: string };

/** A block has one source: a watch rule (`from`), a feed of the console's own (`feed`), a statement of what it waits on (`waits`), or a link out to an app that cannot be framed
 *  (`app`, which reads nothing). `kind` is absent on a file widget, which the page draws, and optional on a block that waits; `title` is absent when the block's id says it. */
export type SpaceBlockDef = {
  id: string; columns: string[]; today: boolean; kind?: "list" | "table" | "stats" | "status"; from?: string; feed?: SpaceFeedName;
  waits?: { on: string; says: string }; app?: SpaceApp; title?: string;
};

/** The rows of a data feed now (`state` is `failed` with `says` when its table could not be read), `note` a quiet line to draw beneath them, `data` the rows the block kit reads. */
export type SpaceFeed = { state: "ready" | "failed"; says: string; note: string; at: number; data: Record<string, unknown> | null };

/** What a space says of itself in numbers (`core/spaces/app/summary.py`), counted once on the server for every page that says it: `widgets` the blocks drawn and fed (not the ones the owner hid, not
 *  the ones that wait on a plugin that is not installed), `states` how many are in each state (a state with none is absent), `alerts` the failed and stale ones, `says` the first line of the newest
 *  read that answered in words, and `unfed` the plugins whose widgets wait on setup. */
export type SpaceSummary = { widgets: number; states: Partial<Record<"ready" | "stale" | "failed" | "waiting" | "off", number>>; alerts: number; says: string | null; unfed: string[] };

/** `GET /spaces/summary`: one row for each installed space; `summary` is null for a space whose blocks could not be read, which is not a quiet space. */
export type SpaceSummaryRow = { name: string; summary: SpaceSummary | null };

/** `GET /spaces/{name}/blocks`: the blocks, each naming its source, every rule with its state, (when a block names one) the rows of each data feed by block id, `missing`, the
 *  plugins a rule reads that are not installed at all, and the `summary` of the space as the pages say it. */
export type SpaceBlocks = { name: string; blocks: SpaceBlockDef[]; watch: SpaceRule[]; feeds?: Record<string, SpaceFeed>; missing?: string[]; summary?: SpaceSummary };

/** A block the build can give a space (`GET /spaces/{name}/blocks/catalog`): the plugin a rule of it reads and whether that plugin is installed. */
export type SpaceOffer = { id: string; title: string; kind?: string; feed?: SpaceFeedName; plugin?: string; installed?: boolean; waits?: { on: string; says: string }; app?: true };
export type SpaceOffers = { name: string; offers: SpaceOffer[] };

/** One host of the owner's own network that a plugin's room may reach, pinned to an address and a port (`core/rooms/domain/lan.py`). `tls.pin` is the sha256 of the
 *  leaf certificate it must present, or `tls.ca` the PEM of the CA that must have issued it, on an `https` entry. */
export type LanEntry = { host: string; address: string; port: number; scheme: "http" | "https" | "ssh"; tls?: { pin?: string; ca?: string } };

/** The `PLUGIN:install` approval's `preview.plugin` (`docs/specs/plugins.md`). `can` and `cant` are the console's lines over the fields below,
 *  never the server's text. `held` on a secret is the vault's answer when the card was filed: `false` is "not checked". `update` is on
 *  the card of a `PLUGIN:update` approval alone: the version the plugin was accepted at, and the lines of what the new pin can do
 *  that it could not. */
export type PluginCard = {
  name: string; version: string; source: string; publisher: string;
  image: { kind: string; ref: string; digest?: string; extra?: string[] };
  tier: string; tier_reason: string; inferred: string[];
  /** The risk row that set the tier (`checked`, `default`, `unmaintained`, `space`...). */
  tier_rule: string;
  /** What the plugin reaches beyond its hosts: our memory, and the paths it is given in its room. */
  capabilities: { memory: "none" | "read" | "write"; files: { path: string; mode: string; many?: boolean }[] };
  hosts: string[]; services: { provider: string; scopes: string[] }[];
  /** Hosts of the owner's own network the room may reach, each pinned to one address; absent when it has none and on an older card. */
  lan?: LanEntry[];
  /** The plugin's own one-line description (at most 100 characters), sealed by the spec; absent for a checked-list plugin and older cards. */
  summary?: string;
  /** `optional`: a token the plugin starts without, so Install does not wait for it. `label` and `help`: the checked list's words for its field. */
  secrets: { name: string; kind: string; held: boolean; optional?: boolean; label?: string; help?: string }[];
  files: { path: string; mode: string; host_dir: string | null; many?: boolean }[];
  tools: CardTool[]; skills: CardSkill[];
  can: string[]; cant: string[]; spec_digest: string;
  /** The hosts the sentinel did not admit when the card was filed: the plugin installs and stays off until it does. Absent on an older card. */
  unadmitted?: string[];
  update?: { from: string; grown: string[] };
  /** Set on the card of a space of the checked list (`docs/specs/spaces.md`): it brings no image, tool, host or secret, and the fields above are empty. */
  space?: SpaceCard;
};

export type Risk = "irreversible" | "unread" | "leaves-box" | "contained";

export type Approval = {
  id: number;
  trace_id?: string | null;
  task?: string | null;
  span_id?: string | null;
  ns?: string | null;
  tool?: string | null;
  rule?: string | null;
  reason?: string | null;
  /** `expires_at`: when the card closes unanswered and nothing runs (`approval_queue._deadline`); a tap after it is refused. */ requested_at?: number | null; expires_at?: number | null;
  input_digest?: string | null;
  preview?: Preview | null;
  run_status?: string | null; actionable?: boolean; moot?: string | null;
  decided_at?: number | null; decision?: string | null; decided_by?: string | null;
  run_task?: string | null;
  plain?: string | null;
  sentence?: string | null;
  risk?: Risk | null;
  decided_reason?: string | null;
  scope?: string | null;
  /** How a decided card was closed (`approvals.decided_via`); absent on a card still waiting. */
  decided_via?: DecidedVia;
  /** The fingerprint of the action this card shows; the tap sends it back, and the door refuses an approval whose action changed since (`approvals.shown_sha256`). */
  content_sha256?: string | null;
  /** False when the card's text is not bound to the action a tap would sign: it can then be denied and not approved (`approvals.card_view`). */
  preview_verified?: boolean | null;
  /** On a decided row (`approval_queue._decided_card`): `preview` is the one the decision bound, best-effort redacted (never a promise
   *  that no secret is left), else null. `amended` is the whole call the owner edited it into, when the decision's tag verifies over it. */
  amended?: Record<string, unknown> | null;
  /** The background task this card's run is, when it is one: the title its spawn gave it and the turn that started it
   * (`approvals._name_the_background_tasks`); null on both for any other card. The title is model-written: drawn as text, never markup. */
  run_title?: string | null;
  parent_trace_id?: string | null;
  /** The critic's raw advice (`approvals.critic_*`): `concur`, `challenge`, `unavailable` or `unreviewed`; a card draws `reviewer`. Never a verb. */
  critic_verdict?: string | null;
  critic_reason?: string | null;
  critic_model?: string | null;
  /** What the card holds, for the queue's filters (`approval_kind.KINDS`): `plugin_tool` is the only kind that takes the scope `always`. */
  kind?: "plugin_install" | "plugin_tool" | "task_run" | "task_create" | "endpoint" | "private_data" | "other";
  /** The plugin a `plugin_tool` call is for, or the one a `plugin_install` card proposes; null for every other card. */
  plugin?: string | null;
  /** What a plugin tool does, as its accepted spec seals it (`core/api/v1/approvals._with_effects`): the only source of the card's
   *  verb for a plugin tool. Null otherwise. */
  effect?: "read" | "write" | "send" | null;
  /** The plugin tool's server labels it destructive (`destructiveHint`), as installed; set beside `effect` on every reader
   *  (`approval_queue._seal_effects`). False for any other card. */
  destructive?: boolean;
  /** The conversation the card's run belongs to, and its name (`approval_queue._name_the_chats`); null for a card with none (a job's run, an install, a task, an endpoint). */
  session_id?: string | null; chat_title?: string | null;
  /** The `scope`s the decide route takes for this card, in the order a page lists them (`approval_kind.scopes_of`): `once` always, `run` for a
   *  held call that has a run, `chat`/`chat-prefix` where `chat_offer` is set, `always` for a plugin tool's call alone. `unreadable`: Deny only, why. */
  scopes?: ApprovalScope[]; chat_offer?: ChatOffer | null; unreadable?: string | null;
  /** The three lines: what (`sentence`), risk (`risk`), and `recommendation`. `reviewer` is "AI opinion · `model`", only when it objects on a
   *  card that leaves the sandbox: text, never a verb, and it never restates the request (`approval_queue._reviewer_line`). */
  /** `lines`: the face (`CardLines`), null for an install card; a `recommends` of "Couldn't be checked…" is drawn red. */
  recommendation?: Recommendation; reviewer?: { model: string; says: string } | null; lines?: CardLines | null;
  /** The scopes, of `scopes`, whose allow asks for the password (`presence.password_for`, at the owner's `approvals.reauth`); a card that
   *  lacks this and meets `403 presence_required` asks then. `password_acts` names each such allow, as the refusal does (`presenceacts.of_card`). */
  password_for?: ApprovalScope[]; password_acts?: Partial<Record<ApprovalScope, string>>;
  /** A MORNING CARD (`core/security/parks.py`): present when an open park the sentinel filed is this card's. Its `reason`, `rule` and `tool` are the
   *  sentinel's file's, `actionable` is true though its run finished, and `scopes` is `["once"]` (no "for this task", no "always", no edit).
   *  Null on every other card. */
  parked?: ParkedCardInfo | null;
};

/** What a morning card carries of its park (`core/security/parks.shown_of`). */
export type ParkedCardInfo = {
  id: string;
  task: string;
  plugin: string;
  tool: string;
  parked_ms: number;
  expires_ms: number;
  sources: string[];
  /** The run read something before it parked, even when the name of it was lost. */
  read_something: boolean;
  /** False when the sentinel could not keep the call's arguments (too large): such a card can be denied and not run. */
  runnable: boolean;
};

export type DecideResult = {
  id: number;
  decision?: string;
  /** On `resumed: true`, `"running"`: the route answers once the leg is taken up, not when it ends; the ending is on
   *  `/runs/{trace_id}/stream` and `output` is absent. A leg that ended first carries its own status and `output` here. */
  status?: string | null;
  ok?: boolean;
  resumed?: boolean;
  trace_id?: string | null;
  output?: string | null;
  note?: string | null;
  error?: string | null;
  /** Why a card was withdrawn (`status: "withdrawn"`): the row's `decided_reason`; `note` puts it in words. */
  reason?: string | null;
  /** A deny that let the run carry on: the call was skipped and the model told "refused by you". */
  skipped?: boolean;
  /** `"here"` when a send was refused and the question answered on this machine instead. */
  answered?: "here";
  /** An approve that carried an edit: the call that ran is the amended one. */
  amended?: boolean;
  /** A background task's card: its leg was started and the tap answered at once. */
  background?: boolean;
  /** `"performing"` on the tap of a morning card (`approvals._decide_a_park`): the decision is recorded and the agent is running that one step; the
   *  card's words follow on the next read of `/parked` ("Allowed; the agent reported: ..." or "Did not run: ..."). `"closed"` on its deny. */
  park?: string | null;
  /** What this tap recorded (`_decided_fields`): `span_id` is the paused call's; the rest are among the fields the paused step and the
   *  resumed frame carry. Absent on `withdrawn`, which this tap did not close. */
  span_id?: string | null;
  decided_at?: number | null;
  decided_via?: DecidedVia;
  scope?: "once" | "run" | "mark" | "always" | null;
  /** `decided: false` is an `always` tap that needs `confirm: true` (`apiv1/approvals_always.py`): nothing was written. `posture` is
   *  where the tool still stands, `warning.reason` the Plugins page's sentence for the same Allow. */
  decided?: boolean;
  posture?: "allow" | "ask" | "off";
  warning?: { reason: string };
  /** An install card's tap (`apiv1/plugins_accept.py`): one consent flow per `oauth` secret the vault did not hold. `says` is why a
   *  flow could not start; the plugin is installed either way. */
  connect?: { name: string; url?: string; says?: string; expires_in_s?: number; service?: string; scopes?: string[]; levels?: { id: string; name: string; means: string; scopes: string[] }[] }[];
};

export type HistoryPage = { items: Approval[]; total: number; limit: number; cursor: string | null };

export type CallOutcome = "ran" | "failed" | "not_run" | "refused" | "sent_back" | "held" | "parked" | "skipped" | "loaded";
/** One step of a persisted or live trace. `core/reads/trace.py`'s `STEP_KINDS` names the same seven and their order. Data plus the
 *  sentences core composes: nothing here says how a surface draws a step. */
export type TraceStepKind =
  "prompt" | "memory" | "model_call" | "model_skip" | "thinking" | "tool_call" | "answer";

/* NULLABILITY IS READ OFF THE PRODUCER (`core/reads/trace.py`): `x: T | null` is a key always carried whose column can be NULL;
 * `x?: T` a key added only when there is something to say. `allowed` is `events.allowed`, an INTEGER (0 denied, 1 allowed, NULL no
 * gateway decision), never a boolean. */
export type TraceStep =
  | {
      seq: number; kind: "prompt"; ts: number; text: string;
      /** The system prompt of the run's first model call, while the owner keeps text (`retention.days`). */
      system?: string;
      /** Why there is no `system`: `retention off: text not stored`, or `text no longer kept`. */
      retention?: string;
    }
  | {
      /** Right after `prompt`; one step per run, `items` the whole of `runs.memory_used`. */
      seq: number; kind: "memory"; ts: number | null;
      items: MemoryItem[];
      /** `null` when no item carries `bytes`: unsizable, not zero (`core/reads/runs.py`'s `memory_bytes`). */
      bytes: number | null;
      count: number;
    }
  | {
      seq: number; kind: "model_call" | "model_skip"; ts: number;
      span_id: string; parent_id: string | null;
      provider: string | null; model: string | null; tier: string | null;
      tokens_in: number; tokens_out: number; cache_read: number; cost: number;
      allowed: number | null; latency_ms: number; status: string;
      local?: boolean; overhead?: boolean; purpose?: string; says?: string;
      /** What would have been sent, on a `model_skip` only. */
      input_summary?: string;
      /** The recorded waits (migration 077), as `SpanFrame.timings`; absent when the call was never retried. */
      timings?: string | {
        attempts?: { status?: string | number; waited_s?: number; by?: string; hint_s?: number }[];
        ttft_ms?: number; context_window?: number; context_size?: number;
        context_assumed?: true; usage_reported?: false; thought_tokens?: number | null; sent?: false;
      } | null;
      /** The pass that made room for this `model_call` (migration 091). An OPEN object: `CompactionRecord` still grows, so a reader
       *  picks out what it needs defensively. */
      compaction?: Record<string, unknown>;
      /** What the call was sent (as JSON) and what the model said, while the owner keeps text; `retention` says why they are absent. */
      request?: string; response?: string; retention?: string;
    }
  | {
      /** The model call this reasoning belongs to — its `span_id` — never this step's own. */
      seq: number; kind: "thinking"; ts: number;
      parent_id: string; text: string;
      /** Order within that parent; unrelated to `seq`. */
      index: number;
    }
  | {
      seq: number; kind: "tool_call"; ts: number;
      span_id: string; parent_id: string | null; tool: string;
      /** Parsed JSON, the raw capped string, or `null`; never omitted. */
      input: unknown;
      /** The tool's output, capped server-side; `""` when it belongs to a later row or was never captured. */
      says: string;
      allowed: number | null; status: string; outcome: CallOutcome | null; latency_ms: number; step: number;
      input_summary?: string; /** As `SpanFrame.doing`, live and stored the same. */ doing?: string;
      /** Why the call failed, as `SpanFrame.reason` carried live (migration 096). */
      reason?: string; /** The wall that held or refused it and why, in its own words (`steps_of`: the card's row, or the policy's refusal); absent on a call no wall stopped. */ rule?: string; why?: string; ignored?: true;
      /** The platform's notice for a credential or folder failure, as `SpanFrame.notice` carries it live. */
      notice?: Notice;
      /** As `SpanFrame` carries them live: `exit` and `ran_ms` (167), `isolated` (migration 098), `box` (099) and `hosts` (122). */
      exit?: number; ran_ms?: number; isolated?: boolean; box?: string; hosts?: string[];
      /** On a `spawn` step only: the background tasks it started (`[]` on a spawn held on a card). Stored only; live, `SubagentFrame`. */
      subagents?: SpawnedTask[];
      /** ON A `spawn` STEP ONLY: where those tasks' calls went, for the receipt and the Left and Stayed blocks (`core/sessions/transcript.reach_of_children`). */
      reach?: ChildCall[];
      /** ON A `spawn` STEP THAT RAN: how many of those tasks are not over, `0` for none (`SpanFrame.unfinished`). */
      unfinished?: number;
      /** The decision that answered this pause, as `ResumedFrame` carries live: present only on a decided `needs_approval` row (a stop's
       *  close included), absent as a group otherwise. */
      approval_id?: number;
      decision?: "approved" | "denied" | "expired";
      decided_at?: number;
      decided_by?: string | null;
      decided_via?: DecidedVia;
      scope?: "once" | "run" | "mark" | "always" | null;
      /** As on `ResumedFrame`: `false` on a decision whose tag did not verify. */
      decision_verified?: boolean;
    }
  | {
      seq: number; kind: "answer"; ts: number | null;
      /** `runs.output` — `null` on a run that ended without one (a refusal, a crash). */
      text: string | null;
      status: string;
    };

/** A call a background task made, cut to what a turn's receipt reads: which endpoint a model call went to, which hosts a plugin call could reach (`[]` for a room with no
 *  network, absent where none were recorded), whether it ran, what it cost and the tokens that say whether that cost is a price. The same keys as the parent's own `work` lines. */
export type ChildCall = {
  kind: "model_call" | "tool_call"; span_id?: string; tool?: string | null; provider?: string | null; model?: string | null;
  local?: boolean; allowed?: number | null; status?: string; outcome?: CallOutcome; hosts?: string[]; cost?: number; tokens_in?: number | null; cache_read?: number | null; tokens_out?: number | null; timings?: { sent: false };
};

/** One background task as its spawn step names it; `model` is the one it runs (or will run) on. */
export type SpawnedTask = {
  trace_id: string; title: string | null; status: string; effort: string | null;
  model: string | null; why: string | null;
  /** Whether the task's own calls took in outside text; absent on an older door. */
  outside?: boolean;
  /** What it was narrowed to, as `SubagentNode.scope` reads it; absent on an older door. */
  scope?: SubagentNode["scope"];
};

/** One run in `GET /runs/{trace_id}/subagents` (`core/reads/subagents.py`): the root or a task it started. `pending_card` is the oldest
 *  card it waits on, `null` once the run cannot use an answer. */
export type SubagentNode = {
  trace_id: string; parent_trace_id: string | null; parent_span_id: string | null;
  title: string | null; effort: string | null; status: string; model: string | null;
  /** The provider slug, and whether every call stayed on this machine as recorded (`events.on_machine`), never as the slug reads.
   *  Null until a call says; null is never Local. */
  provider?: string | null; local?: boolean | null;
  why: string | null; started: number | null; ended: number | null;
  tokens_in: number; tokens_out: number; cost: number; depth: number;
  pending_card: { id: number; preview: string } | null;
  /** On a stuck light task's one retry: the sibling task it retries. */
  escalated_from: string | null;
  /** What the task was narrowed to, cut to its parent's `of` tools; null when unchanged; `known: false` is a name the policy no longer
   *  defines (it grants nothing). */
  scope?: { name: string; tools: string[]; of: number; known?: boolean } | null;
  /** The first session box one of its calls ran in; null before it has run in one. */
  box?: string | null;
  /** Whether its own calls took in outside text: its output stays labeled outside. */
  outside?: boolean;
};

/** A turn and its background tasks, in spawn order; `depth_max` is how deep a screen nests them (`agent.subagent_tree_depth_max`); `groups` its Heavy groups (helper trace → angle, units of the cap). */
export type SubagentTree = { root: SubagentNode; subagents: SubagentNode[]; groups?: { id: string; helpers: Record<string, string>; units: number; cap: number }[]; depth_max: number };

/** One source in `GET /runs/{trace_id}/sources` (`core/reads/citations.py`), numbered as the model was handed `[Source n]`: a mark
 *  `[n]` binds to that source only, and an `n` with none stays text. Every string here is untrusted. */
export type RunSource = {
  n: number; span_id: string; plugin: string | null; tool: string; about: string;
  says: string; truncated: boolean;
};

export type RunSources = { trace_id: string; sources: RunSource[] };

/** A persisted or in-flight trace, whole; `contract` makes the payload self-describing. */
export type Trace = {
  contract: "trace/2";
  trace_id: string;
  status: string;
  started_ts: number | null;
  ended_ts: number | null;
  model: string | null;
  steps: TraceStep[];
};

/* ONE CONVERSATION AS ONE RECORD — `GET /api/v1/sessions/{id}/trace`
 * (`core/reads/conversation.py`). A turn's `run` is a `Trace` whose model-call and prompt steps
 * no longer carry the words kept for them (`system`, `request`, `response`). */

/** A message on the head path. */
export type ConversationSaid = {
  message_id: number; kind: string | null; status: string | null; created_ms: number;
  content: string; trace_id: string | null;
};

/** A path row after the turn's answer: a terminal resume, a background task's report, a
 *  compaction. `run` is the trace it brings when that trace was not already read, else null. */
export type ConversationFollowup = {
  message_id: number; kind: string | null; status: string | null; created_ms: number;
  content: string; trace_id: string | null; run: Trace | null;
};

/** One approval of a turn's run. `decision_verified` is false for a row nothing vouches for and for one still pending; read `decided_at` to tell them apart. */
export type ConversationCard = {
  id: number; trace_id: string; span_id: string | null; tool: string | null;
  rule: string | null; reason: string | null; requested_at: number | null;
  critic_verdict: string | null; critic_reason: string | null; critic_model: string | null;
  decision: string | null; decided_at: number | null; decided_by: string | null;
  decided_via: DecidedVia; scope: string | null; decision_verified: boolean;
};

/** Totals over the stitched turns, NOT `sessions.cost_of` (`ledger` carries that one). */
export type ConversationTotals = {
  turns: number;
  states: Record<"unknown" | "running" | "answered" | "held" | "stopped" | "errored", number>;
  taps_asked: number; taps_given: number; taps_denied: number; closed_untapped: number;
  unverified: number; pending: number; owner_wait_ms: number; model_wait_ms: number;
  /** An upper bound: a skipped member is named by its configured model. */
  members_tried: number;
  tokens_in: number; tokens_out: number; cache_read: number; cost: number;
};

export type ConversationTurn = {
  n: number; asked: ConversationSaid; answer: ConversationSaid | null; run: Trace | null;
  followups: ConversationFollowup[]; cards: ConversationCard[];
};

export type ConversationTrace = {
  session_id: string; title: string; mode: string; head_id: number | null;
  /** The path was cut at the oldest row the read walks (`head_path`'s limit). */
  truncated: boolean;
  turns: ConversationTurn[]; totals: ConversationTotals; ledger: Cost;
};

/* MEMORY: what curation and extraction decided, and the undo per decision (`core/api/v1/notes.py`). */

/** One claim's fate out of a curation or extraction pass. `audit_id` is `""` for a decision that wrote nothing (`dropped-*`, `echo`)
 *  and for `pending-head`, a candidate held in `PENDING-HEAD.md`: worth promoting, never grouped with the drops. Any decision with an
 *  `audit_id` is revertible by it, until a LATER write changed `path` (`core.memory.adapters.revert.revert` refuses then); `reverted`
 *  once a later write's `reverts_audit_id` names it. `path` is absent with no write; `outside` is a tidy-up preview's: a `pending-head` built from something read outside, left out and not asked about. */
export type MemoryDecision = {
  claim: string;
  /** The known kinds plus `(string & {})`, which accepts an unknown kind without collapsing the union to `string`. */
  decision: "extracted" | "promoted" | "struck" | "person-file" | "area-file" | "area-rewrite" | "area-already-present" | "person-already-present" | "trimmed" | "pending-head"
    | "dropped-ungrounded" | "dropped-sensitive" | "dropped-struck" | "dropped-diverged"
    | "dropped-unrelated" | "dropped-unreferenced" | "dropped-beyond-cap" | "dropped-trivia" | "dropped-question" | "dropped-not-owner" | "echo" | (string & {});
  audit_id: string;
  revertible: boolean;
  reverted: boolean;
  path?: string; outside?: boolean;
};

/** One curation or extraction run, as `GET /memory/changes` lists it, newest first. `status` `blocked` (migration 090): no model was
 *  reachable, neither an error nor `ok`, and `what` carries the reason. */
export type MemoryChange = {
  when: number;
  /** One plain sentence ("Kept 2 new things about you, dropped 1"); a run's own output stays on its page. */
  what: string;
  run: string;
  status: string;
  decisions: MemoryDecision[];
  /** Who made it: the nightly upkeep, the owner (the page, "remember" in chat, or a tidy-up they ran by hand), the extraction made after a chat went quiet (`idle`), the assistant in a turn, or the system. */
  by: "curator" | "idle" | "you" | "assistant" | "system";
  /** The claims the retained diffs took out and put in, in words; `forgot` is those of `removed` the owner's own "forget …" in a chat struck, absent on a run's row. */
  removed: string[]; forgot?: string[];
  added: string[];
  /** One tap undoes the row (`POST /memory/changes/{run}/revert`), or already has. */
  revertible: boolean;
  reverted: boolean;
};

/** `POST /memory-writes/{audit_id}/revert`'s reply: a revert is itself a write, with its OWN `audit_id`. */
export type RevertResult = {
  path: string;
  sha256_before: string;
  sha256_after: string;
  audit_id: string;
};

/** `POST /memory/changes/{trace_id}/revert`'s reply: the run undone newest-first, stopping at the first refusal (a 409 says how far);
 *  each undone write has its own new `audit_id`. */
export type RunRevertResult = {
  trace_id: string;
  undone: { path: string; audit_id: string }[];
};

/* CLAIMS — the owner's page lists claims, not files (`core/api/v1/claims.py`). */

/** One claim line, as `GET /memory/claims` lists it. `id` hashes the claim's path, so an edit or a
 *  move answers a new one; `sha256` is the note's digest as the index last read it, the value an
 *  edit sends back as `expect_sha256`. `label` is `own`, `outside`, `tainted-derived` or
 *  `imported`, and `""` on an old line that carries none: unmeasured, which is not `own`. */
export type Claim = {
  id: string; text: string; source: string; label: string; day: string | null;
  kind: string; area: string | null; person: string | null; pinned: boolean;
  state: "live" | "superseded" | "held" | (string & {}); tainted: boolean; sha256: string;
  /** The claim this one was built on, how many live claims were built on this one, and the live pin that copies it. */
  parent: string | null; derived: number; pin: string | null;
  /** The conversation the source names, when it still exists, and the installed space whose area the claim stands in. */
  chat: { id: string; title: string } | null; space: string | null;
  /** The claims built on this one, nearest first, on a listing's rows that have any. */
  built?: Claim[];
};

/** `GET /memory/totals`: the live claims of the page's tiers by the label each carries, and the lines held. */
export type MemoryTotals = {
  claims: number; own: number; outside: number; tainted: number; imported: number; unlabeled: number; held: number;
};

/** `GET /memory/turns`: the runs that were handed memory. */
export type MemoryTurn = {
  run: string; at: number; title: string; turn: number | null; session: string | null; items: number; tokens: number;
};

/** `GET /memory/turns/{run}`: one turn's memory against its budget, in tokens. `match` is a claim's score as a share of the turn's best. */
export type MemoryTurnRead = {
  run: string; at: number; title: string; turn: number | null; session: string | null;
  /** What the session had read when the turn began; a session that had read either is not a clean one. */
  posture: { memory: boolean; internet: boolean };
  used: number; cap: number; always: number; matched: number;
  items: { kind: "note" | "pinned" | "claim"; text: string; path: string; label: string; bytes: number; match: number | null }[];
};

/** `GET /memory/persona`: the four fields, the note they compile to, and what the next conversation opens with. */
export type PersonaRead = {
  name: string; you: string; tone: string; rules: string; text: string; tokens: number;
  sha256: string | null; assembled: string; bytes_used: number; bytes_budget: number; cut: boolean;
};

/** `POST /memory/persona/preview`: the same, for fields not yet saved. */
export type PersonaPreview = Pick<PersonaRead, "assembled" | "tokens" | "bytes_used" | "bytes_budget" | "cut">;

/** One line of what the owner changed on a plugin (`GET /plugin-changes`, newest first; `next` is the cursor of the following page, null on the last). */
export type PluginChange = { id: number; plugin: string; at: number; says: string };
export type PluginChangePage = { items: PluginChange[]; next: number | null };

/** `next` is the cursor of the following page, null on the last. */
export type ClaimPage = { claims: Claim[]; next: string | null };

/** An area or a person with a live claim: what `GET /memory/areas` and `/memory/people` list,
 *  and what `view=area:<name>` and `view=person:<name>` take. `banner`, `sealed` and `space` are on an area's row only:
 *  the server's "last confirmed <day>" for a `fast` area, `""` for any other; whether only chats of its own space read it (none, when no space
 *  owns it); and the installed space that owns it, or `null`. `PUT /memory/areas/{name}` `{sealed}` seals or opens one, a space's own through its layout; it answers
 *  `{name, sealed, space}` (400 for anything but one boolean, 404 for an area nothing knows). */
export type RosterEntry = { name: string; count: number; as_of: string | null; banner?: string; sealed?: boolean; space?: string | null };

/** The five verbs on one claim: edit is `PATCH /memory/claims/{id}`, the rest are
 *  `POST /memory/claims/{id}/<verb>`. Each is one write under one `trace_id`. */
export const CLAIM_VERBS = ["edit", "pin", "unpin", "forget", "move"] as const;

/** Where `POST /memory/claims` writes a new claim the owner typed: under the head's `## Pinned`, or
 *  at the end of an area's or a person's note. An unknown area slug, an empty or over-long text or
 *  name, and a text shaped like a secret are each a 400 `bad_value`. */
export type ClaimTarget = { head: true } | { day: true } | { area: string } | { person: string };

/** What every verb answers, `POST /memory/claims` too: the claim as it stands afterwards, under the
 *  id the verb gave it, and the trace `POST /memory/changes/{trace_id}/revert` undoes, `null` when
 *  the verb wrote nothing (an edit to the same wording, a pin of a pin, a move to where the claim
 *  already stands, a new claim that already stands word for word).
 *  Refusals: 409 `changed` (the note moved since the listing), 409 `not_pinned` (an unpin of a
 *  claim that is no pin), 404 `gone` (no live claim has that id), 400 `no_room` (a pin or a longer
 *  wording that does not fit in `MEMORY.md`), 500 `index_behind` (the index is behind the note: the hint's trace undoes any write).
 *  A forget's `remains` (as `POST /memory/remains`) counts where words still are; a null count could not be read. */
export type ClaimAnswer = { claim: Claim; trace_id: string | null; also: { id: string; text: string }[]; remains?: Remains };
export type Remains = { phrases: string[]; held: { store: string; count: number | null }[]; untouched: string[] };
/** One call through the memory door, as `GET /memory/access` lists it, newest first. `posture` is
 *  the sentinel's reading when the call was made, and `null` where the loop passed none: unknown,
 *  which is not clean. The log keeps no text, so a read or a write names its `path` and a digest
 *  or a search lists the notes it handed over in `paths`. `call` is the model's tool-call id, empty
 *  for the digest. */
export type MemoryAccess = {
  at: number; run: string; call: string; tool: string;
  posture: { memory: boolean; internet: boolean } | null;
  namespace: string; bytes: number; path?: string; paths?: string[];
};

/** `next` is the `cursor` of the following page, null on the last. */
export type MemoryAccessPage = { rows: MemoryAccess[]; next: number | null };

/** `POST /sessions/{id}/compact`'s reply, in the ladder's token estimate. `trace_id` is absent on a chat too short to compact;
 *  `message_id` only on a real shrink; `reason` only on `compacted: false`; `folded` (tokens a summary would replace) on `"too short"`. */
export type CompactResult = {
  compacted: boolean;
  before: number;
  after: number;
  trigger: "manual";
  trace_id?: string;
  message_id?: number;
  reason?: "nothing to compact" | "too short" | "no summariser" | "not-smaller";
  folded?: number;
};

/* ACCOUNT: `GET /api/v1/account` answers exactly `{"username": ...}`, and the UI shows nothing beyond it. */
export type Account = {
  username: string;
};

/** One model's share of a `Ledger` window (`core.eval.ledger.ModelSpend`), biggest spender first. */
export type LedgerModelSpend = {
  model: string;
  calls: number;
  tokens_in: number;
  tokens_out: number;
  cost: number; price: Price;
};

/** What a figure may say about its dollars (`core/cost/pricestate.py`): `none` nothing ran, `local` it stayed on this machine, `unpriced` a call has no
 *  price (it left for an endpoint declared free of charge, recorded no place, or ran a model the price book does not list: tokens only, and the page
 *  says "not priced"), `priced` the price book priced it. */
export type Price = "none" | "local" | "unpriced" | "priced";
export type LedgerTask = { name: string; tokens: number; cost_usd: number | null; price: Price };
export type LedgerAgent = { agent: string; label: string; calls: number; tokens: number; cost: number; price: Price; cache_efficiency: number | null;
  /** The thinking its calls reported inside their output; null when none reported a count. */
  thought?: number | null };
export type LedgerPlugin = { plugin: string; calls: number; failed: number; refused: number; tokens_back: number };

/* LEDGER: `GET /api/v1/ledger` (`core.eval.ledger.Ledger` plus `core.reads.charts.ledger_dict`). THE OWNER'S SPEND: `cost` excludes
 * `overhead_cost` (`core/eval/ledger.py` says why). */
export type Ledger = {
  window_start_ms: number;
  window_end_ms: number;
  window_days: number;
  runs: number;
  model_calls: number;
  tool_calls: number;
  tokens_in: number;
  tokens_out: number;
  cache_read: number;
  cache_write: number;
  cost: number;
  local_runs: number;
  overhead_calls: number;
  overhead_cost: number;
  /** `overhead_cost / cost`, or null when nothing has been spent yet. */
  overhead_share: number | null;
  /** `tokens_in + cache_read + cache_write`. */
  total_input: number;
  /** `cache_read / total_input`, or null when there is no input yet. */
  cache_efficiency: number | null;
  by_model: LedgerModelSpend[];
  /** Per job, from its runs' events. */
  by_task?: LedgerTask[];
  /** Who spent it (`core/reads/usage.py`): `agent` is `chat`, `helpers`, `job:<name>` or `purpose:<what>`; `label` is the words. `cache_efficiency` is null when it read nothing. Absent on an older server. */
  by_agent?: LedgerAgent[];
  /** Per plugin: its calls, those that failed or were refused, and the tokens its answers put back in front of the model (an estimate, four characters to a token). No cost: nothing records which plugin a model call's tokens were for. */
  by_plugin?: LedgerPlugin[];
  /** Model-call rows that name no model and carried no tokens: a run that stopped before any model was asked. Not a model's calls, so not in `by_model`. */
  unanswered_calls?: number;
  narrative: string;
  tasks_yesterday: {
    count: number;
    cost_usd: number;
    since_ms: number;
    until_ms: number;
    human: { count: number; cost_usd: number };
    automation: { count: number; cost_usd: number };
  };
  pricebook_age_days: number | null;
  pricebook_stale: boolean;
};

/* ---- What the night parked (`GET /parked`, `core/reads/parked.py`; docs/specs/park-resume.md) --------------------------------------------------- */

/** One call a task's run kept for the owner's morning, as the sentinel's own file says it: the file makes the card, the approval row only supplies
 *  the id the tap goes to. Group by `task`. */
export type ParkedCard = {
  /** The sentinel's id for the park (`park-<hex>`). */
  id: string;
  /** The approval row to decide with `POST /approvals/{approval_id}/decide`; null until the row is filed (the next ingest does it). */
  approval_id: number | null;
  task: string;
  run_trace: string;
  plugin: string;
  /** The bare tool name, and the wire name `mcp__<plugin>__<tool>`. */
  tool: string;
  wire_tool: string;
  /** The exact call, as the card shows it. */
  action: string;
  /** The working directory the sentinel kept the park at (its own file, not the agent's): the place the call's fingerprint was taken, which the card's last row says. */
  cwd?: string;
  /** The sentinel's reason it asked, and the rule that asked. The model's own account is never kept. */
  why: string;
  rule: string;
  /** What the run had read when it parked, by name; `read_something` is true when it read anything even if the names were lost. */
  sources: string[];
  read_something: boolean;
  parked_ms: number;
  expires_ms: number;
  age_ms: number;
  state: "waiting";
  /** The owner turned this tool off (or removed its plugin) since the night: a tap would be refused. */
  off_now: boolean;
  /** False when the arguments were too large to keep: deny only. */
  runnable: boolean;
  /** What the agent said the last time this step was tried and did not run ("Did not run: ..."); null otherwise. */
  report: string | null;
  /** The owner denied this card and the sentinel has not confirmed closing it (it was down at the tap): nothing will run, the card has no row to tap, and
   *  a read of the night asks the sentinel again. Absent on an older door. */
  closing?: boolean;
};

/** A card decided or closed in the last three days. `allowed`: the sentinel said yes and `says` is "Allowed; the agent reported: ..." (the
 *  agent's words, never a bare "Done"); `failed`: the owner allowed it and the step ran into an error ("Allowed, but it failed: ..."); `tried`: it did not run and the card is back; `denied`; `left`: it lapsed or its task was stopped;
 *  `running`: decided and being run now. */
export type ParkedOutcome = {
  approval_id: number;
  run_trace: string;
  plugin: string;
  tool: string;
  state: "allowed" | "failed" | "tried" | "denied" | "left" | "running";
  decided_ms: number;
  says: string;
  action: string;
};

/** What task principals were refused in the sentinel's audit log since `since_ms`: the parks its bounds turned away, the searches and page reads
 *  that carried private data (refused, never parked), and any other pause refused for want of someone to ask. */
export type ParkedRefused = {
  since_ms: number;
  bounds: number;
  private: number;
  other: number;
  count: number;
  items: { ts_ms: number; task: string; tool: string; rule: string; kind: "bounds" | "private" | "other"; run_trace: string; span_id: string; why: string }[];
  unreadable?: string;
};

export type ParkedRead = {
  version: number;
  /** False, with `says`, when the sentinel's folder could not be listed: no cards are shown and Today says the read failed. */
  readable: boolean;
  says: string;
  waiting: number;
  cards: ParkedCard[];
  recent: ParkedOutcome[];
  refused: ParkedRefused;
};

/** A run's parked line (`core/reads/parked.run_parks`), on `GET /runs/{trace_id}`: `open` is the files' count, `line` the words under a finished
 *  run ("Finished · 1 step parked for you", then "Finished · 1 card parked" once dealt with); empty for a run that is not a task's. */
export type RunParks = { open: number; total: number; line: string };

/** One night of a standing task made in a conversation (`core/sessions/rail.task_runs_of`), on `GET /sessions/{id}/children` as `task_runs` and on a list
 *  row. `task` is the task's name (the screens title it), `trace_id` an occurrence (`task-leg:…`). `parked.open` is how many cards the SENTINEL'S FILES
 *  hold open for it and `total` that or what the run's own log says it parked, whichever is more; `waiting` is a card open or the run itself paused. */
export type TaskRun = {
  trace_id: string; task: string; status: string; started: number | null; ended: number | null; cost: number; waiting: boolean;
  parked: { open: number; total: number };
};

/* POLICY — `GET /api/v1/policy` (`core/settings/bounds.py`): the platform's limits as a Limits page prints them. READ ONLY. `label`, `display` and
 * `range_display` are the words ("Longest command it may run", "10 min", "1 min to 24 hours"): a page prints them and never formats `key` or `value`.
 * `floor` is a hard line (shown locked); `source` is `the file`, `you` (the owner's overlay) or `environment` (a row with no file, `file` ""). `range` is
 * null for a switch and for a bound the file gives no range. `running` is set when another service's environment picks the value in force under this
 * ceiling: `display` is its built-in default and `service` the service (`agent`, `edge`, `vault`); the console cannot read that environment. */
export type PolicyBound = {
  key: string; value: number | boolean | string; kind: "number" | "bool" | "text" | "list";
  range: [number, number] | null; source: "the file" | "you" | "environment"; floor: boolean;
  /** The Limits page's group (`core/settings/surface.GROUPS`) and the file that holds the row. */
  group: string; file: string; running: { display: string; service: string } | null;
  label: string;
  unit: "seconds" | "words" | "levels" | "count" | "switch" | "bytes" | "days" | "hours" | "percent" | "characters" | "share" | "mode";
  display: string; note: string;
  range_display: { low: string; high: string } | null;
};

/* PROPOSALS — `GET /api/v1/proposals[?state=all]`, `POST /proposals/{id}/accept` and `/dismiss` (`core/api/v1/proposals.py`, `core/proposals/inbox.py`): what the system
 * drafted overnight and the owner's decision. `kind` is `skill` (a task the owner keeps repeating) or `preference` (a way the owner said they want work done). `state` is `new`,
 * `accepted` or `dismissed`. Accepting a skill adds it switched on and granted (it still waits for the daily safety check, which `says` names); accepting a preference adds its line to `PERSONA.md`
 * (`installed` is null). The answer's `says` is the sentence to show. A draft that cannot be added answers 409 and stays `new`.
 * `body` is the whole `SKILL.md` that accepting a skill adds, byte for byte (the server refuses a draft whose staged bytes are not it), "" for a preference; `written_by` is `model` (the jobs
 * model wrote the steps), `code` (a census of what ran) or "" for a draft older than the field and for a preference. */
export type Proposal = {
  id: number; kind: string; title: string; why: string; said: string; tools: string[]; uses: string; body: string; written_by: "model" | "code" | "";
  /** The digest of `body` as the skill's one `SKILL.md`; Add it sends it back as `{sha256}`, and a draft that is not those bytes is refused. "" when there is no text. */
  sha256?: string;
  state: "new" | "accepted" | "dismissed"; created_ms: number; decided_ms: number | null; note: string;
};
export type ProposalAccepted = { proposal: Proposal; installed: { name: string; enabled: boolean } | null; says: string };

/* SKILLS — `GET /api/v1/skills[?source=<source>]` and `PUT /skills/{sha}/enabled {enabled}` (`core/api/v1/skills.py`): the skills the owner added, a learned draft
 * (`source` `authored`) or a plugin's (`plugin:<name>`), each with the owner's switch, which grants or takes back exactly its bytes. `waiting` is, for a skill that
 * is on, the plain sentences of what it still waits for (the daily safety check and when it next runs, a flag, its files); empty when a run is offered it, and for one
 * that is off. A switch that is on with a `waiting` line is a skill not in use, and a surface says so. */
export type Skill = { sha: string; name: string; source: string; enabled: boolean; waiting: string[];
  /** Why a switch that is off cannot be turned on (no card of the owner's added it, it carries scripts, the daily check flagged it), else null. */
  held?: string | null };

/* NOTICES (`core/runs/notices.py`): a plugin tool's sign-in or folder failure, drawn as a SYSTEM NOTICE in place of the model's words.
 * `what` is one sentence, `fix` the one tap (a console path). Built from the reason and the tool's name alone, never the plugin's text;
 * a surface may show it once per plugin and `code`. */
export type NoticeCode = "credential_missing" | "credential_refused" | "folder_missing" | "folder_not_allowed" | "folder_read_only" | "folder_read_only_outside" | "folder_not_given";
export type Notice = {
  kind: "credential" | "folder"; code: NoticeCode; plugin: string; tool: string; what: string; fix: { label: string; href: string };
  /** On `folder_read_only` or `folder_read_only_outside` (a denied write; the second after outside text), when the owner may widen it: the folder the refused call named,
   *  from the plugin's settings (`core.tools.folders.refused_folder`), never the model's words; `path` in the room, `host_dir` on this machine. A surface widens exactly
   *  this one on the owner's click, via `PUT /plugins/{name}/settings` (behind the password); on the second code `warning` (`notices.OUTSIDE_WARNING`) is drawn beside it. */
  folder?: { path: string; host_dir: string };
  warning?: string;
  /** On a read-only folder's notice: what was tried, apart from the sentence, which is the server's words only. `tool` is the name the plugin's spec
   *  declares; `file` a path-typed argument (by name, never a written text), its first line, cut near 160 characters with a marked "…". The model's
   *  arguments may be a page's words: a surface draws these as marked values, escaped, never as part of a sentence. */
  tried?: { tool: string; file?: string };
};

/* OVERVIEW — `GET /api/v1/overview/live[?since=<event id>][&trace=<id>]` (`core/api/v1/overview.py`, `core/reads/overview.py`): what the machine did in the last hour, as marks a
 * page can draw. A SPAN is one `events` row of a model or tool call; `cursor` is the newest event id there is, and the next read passes it back as `since` to get only what came after.
 * `trace` asks for one run's own newest spans, whatever their age (a replay), and is not asked together with `since`. `verdict` is what the sentinel did with the call; `rule` and `host` are the gateway's audit line for that span
 * (null when it wrote none or named no host). `origin` is the door a tool call went out of: a plugin's name, `edge` (the two web tools) or `built-in`. Every field is a fact the
 * server read; nothing is drawn that is not in here. `rooms_read` is false when the rooms broker was named and could not be asked, so no plugin reads `live` for that reason.
 * `skips` are the members the chain went past (a `skipped` one was never asked, a `failed` one was sent the prompt), apart from the spans; `decided` the approvals the owner
 * answered in the hour (the whole list on every read, not only what came after `since`), newest first, with the wait; `spend` what today's calls cost by the console's own ledger beside the console's own daily cap (`hint_ceiling`), which it checks before each metered call; hostd enforces a separate cap that this does not read.
 * `hint_ceiling` is 0 when the console would refuse every metered call whatever the cap says (a cap of zero, or `ask.spend` set to deny): nothing is left, and the page never says otherwise.
 *
 * WHAT CROSSED THE WALLS comes from two witnesses, each read for the day from local midnight (`spend.since`) and kept for two seconds, and each false in `egress_read` and `forwards_read` where it could not be asked:
 * the rooms broker's rows of each connection a plugin room made through its own smokescreen, and hostd's record of each model call it forwarded. A span's `crossed` is a list (empty: the room was seen
 * and nothing crossed) or null (not a plugin call, not one the sentinel allowed and the broker ran, no witness, older than the window, or begun before a cut window's oldest row). A model span's `key` is
 * `core/security/keyproof.proof`'s row (null is "not proven": unread, cut, a label two forwards share, a failed or pending forward). `between_calls` are connections no call owns, and `unwitnessed` the
 * plugin rooms with a stretch of their proxy's log nobody saw: what crossed in them is not all here. `wall_marks` are the day's newest `WALL_MARKS_DAY` (5) marks on each wall, the newest refusal
 * always kept; the sentinel's are spans and so open the same line a span does. `next_job` is the clock's next run, null when nothing will fire. */
export type OverviewSpan = {
  id: number; trace_id: string | null; span_id: string | null; parent_id: string | null; ts: number;
  kind: "model_call" | "tool_call"; provider: string | null; model: string | null; tool: string | null; origin: string | null;
  tokens_in: number; tokens_out: number; cache_read: number; cache_write: number; latency_ms: number;
  status: string | null; came_to: CallOutcome | null /* a tool call: what it came to (`core/outcome.py`), so a send-back reads as one */; verdict: "allowed" | "held" | "denied"; purpose: string | null; rule: string | null; host: string | null; plain: string | null;
  /** USD, on a model call; null on a tool call. 0 is no price unless `on_machine` is true (it stayed here): false it left for an endpoint declared free, null nobody recorded. */
  cost: number | null; on_machine: boolean | null;
  /** What the gateway's line for this verdict says, and the rest of that line: when the sentinel ruled (ms; not the owner's tap, which `OverviewDecided.decided_at` is), how long it took (microseconds),
   *  whether a signed ticket went out (null when no decision line was joined: unknown, not "no ticket"), and who performed the call: the rule of the `executed` line that followed an allow, such as
   *  `runner-exec` or `broker-fetched` (null for a call it did not perform or whose ticket the runner refused; it does not say how the call ended). `not_run` is why an allowed call was not performed
   *  (the gateway's own words), null when it was. Null when the gateway wrote no line. */
  reason: string | null; sentinel_at: number | null; sentinel_us: number | null; ticket: boolean | null; outcome: string | null; not_run: string | null;
  /** The connections the plugin's room made inside this call, through its own smokescreen (null: not known, see above). */
  crossed: OverviewCrossed[] | null;
  /** hostd's forward row for this model call, which proves the key rode exactly this call (null: not proven). */
  key: OverviewKey | null;
};
/** One connection a room made through its smokescreen: where (`host` has no port), whether the proxy let it and why (its own words), what it counted each way (null: not known, a tunnel the proxy never closed),
 *  when it opened and closed (null: still open or never said), whether it outlived the call that opened it (a client that kept it for a later call) and `error`, what failed once the proxy let it through
 *  (a DNS or dial failure, so nothing crossed), empty when nothing did. */
export type OverviewCrossed = {
  host: string; allowed: boolean; reason: string; error: string; bytes_in: number | null; bytes_out: number | null; opened_ms: number; closed_ms: number | null; outlived: boolean;
};
/** A connection with where it came from: its `room` and that room's `plugin`, and the call whose window held it (`trace_id`, `span_id` and `tool` are null for a connection between calls). */
export type OverviewCrossing = {
  host: string; allowed: boolean; reason: string; error: string; bytes_in: number | null; bytes_out: number | null; opened_ms: number; closed_ms: number | null; outlived: boolean;
  room: string; plugin: string | null; trace_id: string | null; span_id: string | null; tool: string | null;
};
/** What hostd recorded of the forward that carried a model call: `gate` is smokescreen's answer to its CONNECT (200: it crossed hostd's own proxy slot; null: no CONNECT was made), `status` the provider's HTTP
 *  status and the two timings (ms from the forward's start) when the answer's head arrived and when its body ended. */
export type OverviewKey = {
  gate: number | null; status: string; head_ms: number | null; end_ms: number | null;
};
/** A plugin room whose proxy log has a stretch nobody saw, and how many lines of it could not be read. */
export type OverviewUnwitnessed = {
  room: string; plugin: string; unreadable: number;
};
/** What the clock will run next. */
export type OverviewNextJob = {
  title: string; at: number;
};
/** The newest marks of the day on each wall, oldest first, a refusal always among them. */
export type OverviewWallMarks = {
  sentinel: OverviewSpan[]; smokescreen: OverviewCrossing[];
};
/** One place the day reached, from evidence and not from a decision: a room's host (`via` room, `name` its plugin) is an allowed tunnel that did not fail, summed from the proxy's rows; a host the edge
 *  fetched (`via` edge) is a call the gateway performed itself, whose bytes nobody counts; a provider (`via` model, `name` its slug) is one hostd put a key on and forwarded with a 2xx answer through its
 *  proxy slot (`host` is its catalog host, null for an endpoint the owner names). Bytes are null where nobody counted them. */
export type OverviewReached = {
  host: string | null; via: "room" | "edge" | "model"; name: string; calls: number; bytes_in: number | null; bytes_out: number | null;
};
export type OverviewRun = {
  trace_id: string; title: string; status: string; model: string | null; source: string | null;
  state: "waiting" | "running" | "ok" | "refused" | "cancelled" | "failed" | "unknown"; live: boolean;
  started_ts: number; ended_ts: number | null; depth: number; parent_trace_id: string | null; parent_span_id: string | null;
  /** Present on a run held at its plan: it has no card, and the shell's one number counts it as a plan (`HeldPlan`), so a page does not say it a second time as "a run waiting". */
  waits_on?: "plan";
};
/** A run held at its plan, from `GET /waiting/plans` (`core/reads/waiting.py`): it waits on the owner's Accept, Change or Reject and files no card. `card` is false when the plan can no
 *  longer be drawn, so Reject is the answer left. `session_id` is null for a run with no conversation. */
export type HeldPlan = { kind: "plan"; trace_id: string; session_id: string | null; title: string; since_ms: number; card: boolean };
/** A card waiting on the owner, with the fields `kernel/lib/askTitle` names it from: the same names and types `Approval` has, so the one title function serves both. */
export type OverviewCard = {
  id: number; trace_id?: string | null; span_id?: string | null; tool?: string | null; plugin?: string | null; rule?: string | null;
  kind?: Approval["kind"]; sentence?: string | null; plain?: string | null; requested_at?: number | null;
  run_title?: string | null; parent_trace_id?: string | null;
};
/** The last 24 hours. `allowed`, `held` and `denied` count tool calls (`denied` is every refusal, a call the critic sent back included), and `model_calls` the calls to a provider;
 *  `hosts` is how many the gateway let a call go to (a call it did not perform is not counted); `cache_pct` is the share of input the cache served, null with no input. */
export type OverviewFacts = {
  /** A call counts once: `allowed + held + denied = tool_calls`. `held` is still waiting; `approved` is how many of `allowed` were first held. */
  runs: number; model_calls: number; tool_calls: number; allowed: number; held: number; approved: number; denied: number;
  tokens_in: number; tokens_out: number; cache_read: number; cache_write: number; cache_pct: number | null; hosts: number;
  /** When the newest top-level run began (ms; a person's or a clock job's, not a reader or sub-agent a run spawned), whatever its age: null on a machine that has never run one. */
  last_run_ts: number | null;
  /** What today reached (see `OverviewReached`), busiest first. `reached_partial` says the evidence is not all here: a window unread or cut, or the gateway's lines cut. */
  reached: OverviewReached[]; reached_partial: boolean;
  /** The counts a "Today" line says, from local midnight (`spend.since`): the fields above are of the last 24 hours. */
  today: OverviewToday;
  /** The runs `today.runs` counts, newest first, cut at the server's `RUN_CAP`: what "earlier · n runs" opens. */
  today_runs: OverviewDayRun[];
};
/** One top-level run begun since local midnight. `state` is `OverviewRun`'s word for it. */
export type OverviewDayRun = {
  trace_id: string; title: string; state: OverviewRun["state"]; started_ts: number; ended_ts: number | null;
};
/** Since local midnight: the top-level runs started (never a reader or sub-agent) and the tool calls refused (the critic's send-back included); a call counts once, as `OverviewFacts` counts it. */
export type OverviewToday = {
  runs: number; refused: number;
};
export type OverviewProvider = {
  slug: string; name: string; in_chain: boolean; calls: number;
};
/** A host of the owner's own network a plugin is pinned to: `tls` says whether `pin` (a sha256) is the leaf certificate's or the CA's, null for a scheme that carries none. */
export type OverviewLan = {
  host: string; address: string; port: number; scheme: "http" | "https" | "ssh"; tls: "leaf" | "ca" | null; pin: string | null;
};
/** `secrets` are the names of what the room holds, never a value. */
export type OverviewPlugin = {
  name: string; title: string; installed: boolean; live: boolean; busy: boolean; up_s: number | null; hosts: string[]; secrets: string[]; lan: OverviewLan[]; trace: string | null;
};
export type OverviewHost = {
  host: string; calls: number; last_ms: number; via: string[];
};
/** A run still going and the kind of its last frame: `routed` and `delta` are a model call under way, `waiting` a rate-limit pause, `tool_started` a tool call begun, `tool_settled` one taken back (held or refused, so none is under way).
 *  `tool` (with its `plugin`, `tool_span` and start time `tool_ts`) is the call the run is in, null when it is in none. */
export type OverviewFlying = {
  trace_id: string; last: string | null; model: string | null;
  tool: string | null; plugin: string | null; tool_span: string | null; tool_ts: number | null;
};
/** A member the chain went past. `reason` is the chain's own words, null when it gave none. */
export type OverviewSkip = {
  id: number; trace_id: string | null; span_id: string | null; ts: number; provider: string | null; model: string | null;
  status: "skipped" | "failed"; reason: string | null; latency_ms: number;
};
/** An approval the owner answered; `wait_ms` runs from the card filed to the tap. */
export type OverviewDecided = {
  id: number; trace_id: string | null; span_id: string | null; tool: string | null; origin: string | null; rule: string | null;
  requested_at: number | null; decided_at: number; decision: "approved" | "denied"; wait_ms: number | null;
};
/** Today's metered cost since local midnight (null when the ledger could not be read), and the console's own daily cap on metered calls (null when it could not be read): the console
 *  checks it before each one. hostd enforces a separate cap, from its own environment, that this does not read. */
export type OverviewSpend = {
  spent: number | null; hint_ceiling: number | null; since: number;
};
export type OverviewLive = {
  now: number; cursor: number; since: number | null; trace: string | null; window_ms: number;
  /** The most spans one read returns and a page keeps. */
  span_cap: number;
  /** The gateway's lines of the day were cut at the reader's cap, so the hosts and the hour's verdicts are of the newest lines. */
  audit_partial: boolean;
  /** A `trace` replay was cut at the cap on runs (the run, its readers and sub-agents), so some runs under it are not here. Always false on a live read. */
  tree_partial: boolean;
  runs: OverviewRun[]; spans: OverviewSpan[]; needs: OverviewCard[]; facts: OverviewFacts;
  skips: OverviewSkip[]; decided: OverviewDecided[]; spend: OverviewSpend;
  providers: OverviewProvider[]; plugins: OverviewPlugin[]; hosts: OverviewHost[]; flying: OverviewFlying[]; rooms_read: boolean;
  /** False when the rooms broker could not be asked for the day's connections, so no span's `crossed` is known. */
  egress_read: boolean;
  /** False when hostd could not be asked for the day's forwards, so no model span's `key` is proven. */
  forwards_read: boolean;
  unwitnessed: OverviewUnwitnessed[]; between_calls: OverviewCrossing[]; wall_marks: OverviewWallMarks; next_job: OverviewNextJob | null;
};
