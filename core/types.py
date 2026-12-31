"""Frozen vocabulary for the control plane.

DESIGN.md's section on getting the base architecture right the first time: the seams and
the event schema are the load-bearing decisions.
Changing a field here is a schema change — it needs a numbered migration and a
human sign-off, not a quiet edit.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from core.config.roles import LOCAL_PROVIDER_SLUG

# THE ONE MEMORY LABEL. Memory is one folder (`core/memory/adapters/folder.py`); there are no brains and
# nothing chooses between folders. The value survives only where a column or a wire field
# still carries it: `notes.ns`, `memory_writes.ns`, `runs.ns`, `sessions.ns`, `messages.ns`, `events.ns`
# and the gateway's `ns` (from which it derives the memory root) — removing those is a
# migration, not this constant's job. Nothing may branch on it.
MEMORY_NS = "memory"
Namespace = str

#: The `events.status` of a `tool_call` row for a plugin tool the run held back, which only loaded it and ran nothing (`Attached.heal`).
#: It is no call that was decided: its `allowed` is NULL, the sentinel was never asked, and no surface counts it as run, refused or held.
#: The loop writes it (`core.runs.record` re-exports it beside `TOOL_FAILURES`); every reader that leaves it out of a count
#: (`core.proposals.reports`, `core.jobs.scheduler.honest`, `core.views.reads.overview`, `core.views.reads.usage`, `core.skills.learn`, `core.skills.draft`)
#: imports it from here, beneath them all.
LOADED = "loaded"

#: The `events.status` of a `tool_call` row that is a wait, not a try: held for the owner's card (`needs_approval`) or parked for their morning (`parked`, which writes `allowed = 0`).
#: Neither ran, was refused nor failed, so a count of what a turn's calls came to leaves them out (`core.jobs.scheduler.honest`, `core.runs.toolrefused`,
#: `core.views.reads.overview`); `frontend/src/kernel/lib/calls.ts` keeps the same two (`tests/api/test_events_refusals.py`).
WAITS = ("needs_approval", "parked")

# Widened here rather than left at the two that ever hit the `events` table: the adapter
# emits "thinking" for a reasoning block and "answer_text" for a text block of the
# model's own words, and neither mypy nor pyright checks this module, so a Literal that omits
# a kind in use is silent drift rather than an enforced contract. Both are written to
# somewhere OTHER than `events` (see `Event.text` and `core/db/events.py::emit`); this is
# the vocabulary, not a claim about the table.
#: `model_skip` is the chain passing over a member (`core/inference/chain.py`): a switch the
#: owner can see, never a silent branch.
EventKind = Literal["model_call", "tool_call", "thinking", "answer_text", "model_skip"]
#: A `model_skip` row's status. `PASSED_OVER_STATUS`: the chain went past the member WITHOUT asking it (cooling, not admitted, its endpoint down, the pool spent).
#: `SENT_STATUS`: the member WAS SENT THE PROMPT and failed. That prompt left for the member's endpoint whatever came of the call, so the receipt, a task's
#: Local or Cloud and a turn's own ending count it as a call (`receiptFacts.ts`, `reads/subagents.py`, `chain.ChainClient.reached_on_machine`).
PASSED_OVER_STATUS = "skipped"
SENT_STATUS = "failed"


#: The prefix of every adapter name: `provider:custom`, `provider:ollama-local`. The SLUG is
#: part of the adapter because "which provider answered" is the fact the ledger, the run page
#: and every refusal message need.
#:
#: HOME HERE, and the six-layers contract is why: `core.views.eval.ledger` counts local runs off
#: `runs.adapter`, and the bottom layer reaching up to `core.inference.router` for the
#: spelling breaks `lint-imports`. The router re-exports the vocabulary names, so its
#: consumers — `router_mod.*` and `from core.inference.router import ...` — keep working
#: unchanged.
PROVIDER_ADAPTER_PREFIX = "provider:"


def provider_adapter(slug: str) -> str:
    """`provider:<slug>` — spelled once so nothing has to reconstruct it from a format string."""
    return f"{PROVIDER_ADAPTER_PREFIX}{slug}"


#: A plugin's name spelt as its maker spells it, where capitalising its first letter is wrong.
_PLUGIN_BRANDS = {"github": "GitHub", "gitlab": "GitLab", "openai": "OpenAI", "mcp": "MCP", "sqlite": "SQLite", "postgresql": "PostgreSQL", "youtube": "YouTube"}


def plugin_title(name: str) -> str:
    """A plugin by the name its page gives it: `github` is "GitHub", `google-workspace` is "Google Workspace". Here, at the bottom, because the
    plugins' pages draw it and so does a sentence the agent's loop writes for the owner (the refusal that names the plugin whose tools filled
    the window); the browser keeps its own copy for a slug with no row (`frontend/src/kernel/lib/pluginName.ts`)."""
    return " ".join(_PLUGIN_BRANDS.get(word.lower()) or word.capitalize() for word in name.split("-"))


def provider_of(adapter: str | None) -> str | None:
    """The slug inside a provider adapter name, or None."""
    text = adapter or ""
    return (text[len(PROVIDER_ADAPTER_PREFIX):]
            if text.startswith(PROVIDER_ADAPTER_PREFIX) else None)


#: The adapters whose model runs on this machine. An ALLOWLIST: a lane added tomorrow is off
#: the machine by default, and joining this set is the deliberate act a reviewer sees.
#: Derived from the same `LOCAL_PROVIDER_SLUG` the router has always used. It says which route to PIN to this machine (a resumed run with no route of its own);
#: it never says where a run's calls went, which is what each recorded (`core/util/stayed.py`).
ON_MACHINE_ADAPTERS = frozenset({provider_adapter(LOCAL_PROVIDER_SLUG)})


def new_id() -> str:
    return uuid.uuid4().hex


class FailedAnswer(str):
    """A tool's own sentence for a call it could not carry out, carrying WHY as a value.

    A `str`, so every caller that reads a tool's answer as text still does; `reason` is one
    of `core.runs.record.TOOL_FAILURES`, set at the return site that knows it, and
    `core.agent.toolbox.perform` records it rather than parsing the sentence. For the
    in-process tools that answer in sentences and never raise (the memory tools,
    `recall_output`, `load_skill`), whose failures used to be recorded `ok`.
    """

    reason: str

    def __new__(cls, text: str, reason: str) -> "FailedAnswer":
        answer = super().__new__(cls, text)
        answer.reason = reason
        return answer


def principal_for(job: str | None) -> str:
    """Who a run is acting as: unattended jobs are their own principals; everything with a
    human present (chat, CLI, API) is the owner's interactive seat.

    It has nothing to do with the cloud dial (ADR-031 deleted the grants that once keyed on
    it): the approval chokepoint and the audit log both ask the same question.
    """
    return f"job:{job}" if job else "owner:interactive"


def now_ms() -> int:
    return int(time.time() * 1000)


#: A background task's model calls (`core.agent.subagents._shared.CAPS`), the last one its report (`core.agent.budget.calls_wrap`): one helper made 23 for one brief.
TASK_MODEL_CALLS = 12


@dataclass(frozen=True)
class Caps:
    """Per-run budget and loop caps (DESIGN.md's durable-execution design).

    Present in the `run_task` signature from the start even though the *policy* that
    populates them lands later — retrofitting a seam signature is the expensive
    mistake DESIGN.md's section on getting the architecture right warns about. Adapters
    enforce these mid-stream.
    """

    #: The run's budget in UNITS (`core.cost.metering.units_of`: output + fresh input + a tenth of the cached read), the name kept because checkpoints and the policy
    #: files carry it. A notice at 80%, a wrap-up call at 100%, a hard stop at 120% after it (`core/agent/budget`).
    max_tokens: int = 200_000
    max_tool_calls: int = 50
    max_wall_clock_s: float = 600.0
    # Marginal spend, in dollars. None on a flat-rate plan, where marginal cost
    # really is zero and a dollar cap would be a cap on nothing. Set it and the
    # `claude` CLI enforces it natively (`--max-budget-usd`) alongside our own
    # mid-stream counters — the first metered provider gets this for free.
    max_budget_usd: float | None = None
    # Calls to the provider client in one leg of a run, retries included. Last, so a positional
    # `Caps(tokens, tools, wall)` keeps its meaning. A reply carrying several tool calls is one
    # model call, so this binds before `max_tool_calls` only when set below it; keep it above
    # `max_tool_calls` and the tool budget stays the one that ends a run.
    max_model_calls: int = 100


#: The call the system makes for the model before it begins (`core.agent.prompt.initial_messages`): what a turn is handed besides the question is the RESULT of it. A name no tool carries,
#: so no model is offered it; the Anthropic dialect writes the pair as a fenced text part after the question, since a seeded `tool_use` is refused there under thinking
#: (`core.inference.sdk_anthropic.turns`), and the OpenAI-style dialects keep the pair.
CONTEXT_CALL = "turn_context"
#: The call a background task's report is replayed as the result of (`core.sessions.compacthistory.report_messages`). Like `CONTEXT_CALL`, no tool carries it.
REPORT_CALL = "background_report"
#: The first line of `CONTEXT_CALL`'s result: the lookup alone, or with what the console said beside the question first (`Task.framed`).
CONTEXT_LABEL = "What the system looked up for this turn: the notes a search found, and what is going on in the background."
CONTEXT_FRAMED_LABEL = ("What the console said beside the question, then what the system looked up for this turn: the notes a search found, and what is going on in the "
                        "background.")


@dataclass(frozen=True)
class Task:
    """What to do. The Intent Compiler (DESIGN.md's Intent Compiler design) produces the
    richer spec; at the outset a task is the raw prompt plus its routing tags."""

    prompt: str
    ns: Namespace = MEMORY_NS
    tags: tuple[str, ...] = ()
    #: Where `prompt`'s words came from (`core.security.provenance`): the receipt the console holds for the question, or `NO_ORIGIN` for words nothing vouches for. It rides the question's
    #: message and is never rendered; None where no sentinel is configured.
    origin: dict | None = None
    #: What the system looked up for this turn and hands the model beside the question (the notes a search found, the background tasks going): one tool result after the
    #: question, never part of it, so the owner's message holds the owner's words and what came from elsewhere is read as a result (`core.agent.prompt.initial_messages`).
    context: str = ""
    #: `context` opens with what the console said beside the question (`RunRequest.framing`): a Today card, an edited turn's preamble, the remember/forget line.
    framed: bool = False
    #: The ids of the images the owner sent with the question (`core.sessions.images`): they ride its message, and the bytes go in only at a call.
    images: tuple[int, ...] = ()


@dataclass(frozen=True)
class Context:
    """What the loop is allowed to see. Memory retrieval fills this in."""

    trace_id: str = field(default_factory=new_id)
    parent_span_id: str | None = None
    cwd: str | None = None
    system_prompt: str | None = None
    #: WHO the run is, without what it knows — the copy written into the scratch dir as
    #: CLAUDE.md (the adapter repo's `claude_code._claude_md`, ADP-5b). It is carried rather than
    #: re-rendered there because the two documents must not disagree: the cloud lane sends
    #: BOTH, and `persona.system_prompt`'s own docstring names a disagreement between them
    #: as worse than the bug it was written for — the model would have to pick, and nothing
    #: would say which it picked. That became real once the persona got a style dial:
    #: re-rendering here with no arguments wrote "answer at conversational length" into the
    #: file while the system prompt asked for one or two sentences, and the answers stayed
    #: long. `None` means "render the default", which is right for callers with no dial.
    persona: str | None = None
    #: The memory block this turn was handed (a pinned prefix's, or the turn's own), kept to count it.
    memory: str | None = None


@dataclass
class Event:
    """One row of the canonical event table (CLAUDE.md EVENT SCHEMA).

    Field names and types match `core/db/schema/001_init.sql` exactly. Adding a
    column requires a numbered migration + a bump of the schema_version table.
    """

    trace_id: str
    span_id: str
    kind: EventKind
    parent_id: str | None = None
    ts: int = field(default_factory=now_ms)
    provider: str | None = None
    model: str | None = None
    tier: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    #: What the call weighs against the run's budget (`core.cost.metering.units_of`, migration 149): output + fresh input + a tenth of the cached read. None on a row that is
    #: no model call.
    units: int | None = None
    #: WHAT THIS CALL COST: tokens multiplied by what the model that ran it charges. One
    #: number (migration 074, ADR-033). It was two — `actual_cost`, the
    #: MARGINAL price, zero on a flat-rate plan and zero for a local model; and
    #: `baseline_cost`, the same work at a reference model's price — and their ratio was the
    #: efficiency multiplier. That was an honest design while two lanes existed. This product
    #: does not model a subscription, so there is one lane, and a ratio of a number to itself
    #: is 1.0 forever. A local model charges nothing, so a local row is 0.0.
    cost: float = 0.0
    tool: str | None = None
    ns: str | None = None
    # 1 allowed, 0 denied, None = no gateway decision was recorded for this call.
    # NULL is a real state, not a missing value: it is what an unpoliced tool call
    # looks like, and the dashboard shows it as such rather than implying consent.
    allowed: int | None = 1
    latency_ms: int = 0
    status: str = "ok"
    # NOT A COLUMN — and the reason it is here rather than there.
    #
    # `events` has twenty-six columns and grows only by a numbered migration; it is the hot
    # table behind every ledger query, and a multi-kilobyte TEXT
    # field present on one row kind in a hundred would be paid for by all of them. So
    # `Event` is the wire type for "something happened" and the SINK decides which table
    # it lands in: a `kind="thinking"` event is written to `thinking` and never to
    # `events`, which keeps that table's two kinds exactly as the schema declares them.
    #
    # Carried on the Event rather than reported at the end of the run because reasoning is
    # worth watching while it happens — it is most of the wait on a deep turn.
    text: str | None = None

    # NOT A COLUMN OF `events`, for the same twenty-six-column reason `text` above is not —
    # and no longer narrow to one tool either. It used to be
    # populated for the safe-write tool alone, on the argument that raw model input never
    # needed to leave the room; that was overturned: a call's own arguments are now
    # every `tool_call` emit's business, kept beside the row exactly as `says` (the tool's
    # output) already is. `core/db/events.SqliteEventSink` is the one place that turns this
    # into the durable, redacted, capped `tool_inputs` row (migration 086) — a `text` or
    # `content` argument becomes `{len, sha256}` there rather than itself, for the same
    # reason the answer is not stored twice. `None` on the rare emit that never had
    # arguments to give; `{}` for a call that genuinely took none.
    tool_input: dict | None = None

    # A COLUMN SINCE MIGRATION 075, and the SHORT counterpart to the field above rather than
    # a substitute for it (that distinction has ended) — one capped, redacted line saying what
    # the call was asked to do, computed host-side where the arguments already are, for the
    # collapsed row every tool call gets whether or not `tool_input` was also worth a table.
    #
    # IT WAS NOT A COLUMN, deliberately, and this comment argued that for as long as it was
    # true. The trace panel rendered it live and the ledger dropped it, so the same turn
    # reopened after a reload was thinner than the turn watched — two accounts of one run,
    # the durable one being the poorer. That was reversed. Rows written
    # before the change hold NULL and always will: it was never durable anywhere, so there is
    # nothing to backfill from, and a reader must tell that from an empty summary.
    input_summary: str = ""

    # A COLUMN SINCE MIGRATION 077. Where the wait went, for the one producer that can say:
    # Ollama decomposes every call into load, prompt-read and answer-write legs, and all
    # three were discarded, so a slow local turn and a model being swapped into VRAM left
    # identical records. Only the legs a response actually reported appear — an absent leg
    # is omitted rather than written as zero, because zero would claim it was measured.
    #
    # Empty for both provider dialects, neither of which decomposes its own latency, and for
    # the CLI lane. Empty therefore means "this producer does not say", never "it was free".
    timings: dict = field(default_factory=dict)

    # A COLUMN SINCE MIGRATION 136. Whether a model call ran on this machine, as the admission gate measured the endpoint when the client was built
    # (`ProviderClient.on_machine`), never as the provider slug reads: `ollama-local` can be re-pointed at another host. None says nobody recorded it, and
    # every reader treats None as not Stayed.
    on_machine: bool | None = None

    # NOT A COLUMN: the tool's result exactly as the model saw it (each source caps its own;
    # `core/db/tool_input.INPUT_CAP`'s comment says which), on a `tool_call` event only. It
    # rides the live `span` frame so the Steps row can show the output as it streams, and the
    # sink files it, redacted, in `tool_outputs` (migration 085), which the run tree reads back.
    # Untrusted text — data on a row and a frame, never interpreted.
    says: str = ""

    # NOT A COLUMN, for `says`'s reason: WHY an executed call failed, one of
    # `core/runs/record.TOOL_FAILURES`, on a `tool_call` whose status is `error` —
    # `looprecord.recorded` sets both together — and None on every other event. The sink
    # files it on the call's own `tool_outputs` row, beside `says` (migration 096).
    reason: str | None = None

    # NOT A COLUMN of `events`: whether a `bash` call ran inside a real isolation boundary
    # (`core.sandbox`). The compose lane always says False; None for every other tool. Filed on
    # the call's `tool_outputs` row beside `reason` (migration 098).
    isolated: bool | None = None

    # NOT A COLUMN of `events`: which session box ran a `bash` call that ran in one (the box's id,
    # `core.sandbox`), None on every other event. Filed on the call's `tool_outputs` row beside
    # `isolated` (migration 099).
    box: str | None = None

    # NOT A COLUMN of `events`: the hosts the room that took a plugin call could reach, as the spec that room was started from names
    # them (`core.tools.mcp.Attached.hosts_of`), `()` for a room with no network and None on every other event, including a call no
    # room took. Where the call could have gone, not what it sent. Filed on the call's `tool_outputs` row beside `box` (migration 122).
    hosts: tuple[str, ...] | None = None

    # NOT A COLUMN of `events`: the number a tool result that worked was handed to the model under (`[Source n]`,
    # `core/agent/citations.py`), None on every call that was not numbered. Filed on the call's `tool_outputs` row beside
    # `hosts` (migration 123) and read back from there, never recounted from `events`.
    source: int | None = None

    # NOT COLUMNS of `events`: a `bash` call's exit code (`ToolResult.exit`) and the wall time the tool itself ran, in ms, None
    # on a call that never ran. Filed on the call's `tool_outputs` row beside `source` (migration 167); a row older than it is
    # read by `core/runs/record.exit_of`.
    exit: int | None = None
    ran_ms: int | None = None

    # NOT A COLUMN, for the same reason `says` above is not: `core/compaction/domain/record.
    # CompactionRecord` is an open, growing JSON object,
    # and `events` does not want a column list that shifts with it. Set on a `model_call`
    # event only — the pass that made room for THIS call
    # — by `core/agent/turn.py`, which is the one place that knows which pass preceded
    # which call; the sink files it in `compaction_records` (migration 091), which the trace
    # read joins back onto the step, the same way `tool_outputs` joins onto `tool_call`.
    # `None` on every ordinary call, which is almost all of them.
    compaction: dict | None = None

    # NOT A COLUMN: `{system, request, response}` of this call, on a `model_call` only and only
    # while the owner keeps text (`retention.days`); the sink files it in `call_text`
    # (migration 109), redacted. `None` on every call otherwise, which is the default.
    call_text: dict | None = None

    @property
    def total_input(self) -> int:
        """Every input token, cached or not. `tokens_in` alone is the *uncached*
        remainder — the distinction the whole cost argument rests on (DESIGN.md's
        cost-and-caching design)."""
        return self.tokens_in + self.cache_read + self.cache_write


# --------------------------------------------------------------------------- the router's inputs
# The three things that sit in front of the loop seam: what was asked, what the capability detector
# observes, and what the router decides.


@dataclass(frozen=True)
class TaskSpec:
    """What was asked, as the run carries it. The model receives the owner's words as typed: nothing rewrites them
    (`goal` is `raw`; `steps` is the plan Plan mode's first leg wrote)."""

    goal: str
    raw: str
    target_namespace: Namespace = MEMORY_NS
    #: The plan Plan mode's first leg wrote: `{"text", "asks"}` per step, `asks` saying why it
    #: will ask ("" when it will not). Empty is every other turn, and a plan the model could not
    #: write — the card then shows the goal alone.
    steps: tuple[dict, ...] = ()

    def to_dict(self) -> dict:
        return {
            "goal": self.goal,
            "raw": self.raw,
            "target_namespace": self.target_namespace,
            "steps": [dict(step) for step in self.steps],
        }

    def to_prompt(self) -> str:
        """What the model receives: the owner's words."""
        return self.goal


@dataclass(frozen=True)
class Capabilities:
    """What this machine is right now — hardware, load, battery — as a timestamped
    snapshot. It decides nothing about which model answers."""

    ts: int = field(default_factory=now_ms)
    platform: str = "unknown"
    arch: str = "unknown"
    cpu_count: int = 1
    ram_gb: float = 0.0
    on_battery: bool = False
    load1: float = 0.0

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "platform": self.platform,
            "arch": self.arch,
            "cpu_count": self.cpu_count,
            "ram_gb": self.ram_gb,
            "on_battery": self.on_battery,
            "load1": self.load1,
        }


@dataclass(frozen=True)
class Route:
    """The router's decision, with its reasoning attached.

    `rules_fired` is not decoration. DESIGN.md's routing design says it outright: *"You
    cannot fix a misroute you cannot see."* Every decision carries the ordered list of
    rules that produced it, it is persisted on the run, and `--explain` prints it.

    `allowed=False` is a refusal, not an exception — a refused run is still recorded
    (the guard set that precedent from the start: audited, never silent).
    """

    adapter: str
    ns: Namespace
    caps: Caps
    model: str | None = None
    local_only: bool = False
    needs_approval: bool = False
    allowed: bool = True
    rules_fired: tuple[str, ...] = ()
    reason: str = ""
    #: The ordered `<slug>/<model>` members this turn may answer on (`models.chain`). Empty
    #: for a pick, which answers on `adapter`/`model` alone with no fallback.
    chain: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "adapter": self.adapter,
            "ns": self.ns,
            "model": self.model,
            "chain": list(self.chain),
            "local_only": self.local_only,
            "needs_approval": self.needs_approval,
            "allowed": self.allowed,
            "rules_fired": list(self.rules_fired),
            "reason": self.reason,
            "caps": {
                "max_tokens": self.caps.max_tokens,
                "max_tool_calls": self.caps.max_tool_calls,
                "max_wall_clock_s": self.caps.max_wall_clock_s,
            },
        }


def like_literal(text: str) -> str:
    """A search box's text as a SQL `LIKE` pattern that means only itself.

    `%` and `_` are literal characters to the person typing them and wildcards to SQLite,
    so a search for `100%` would otherwise match every row — which reads as a broken search
    rather than a clever one. Callers pair this with `ESCAPE '\\'`.
    """
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def holds_phrase(text: str | None, phrases: Sequence[str]) -> bool:
    """Whether `text` holds one of `phrases` literally and without case, as written or as JSON escapes it (a trace keeps JSON)."""
    folded = (text or "").casefold()
    return bool(folded) and any(p.casefold() in folded or json.dumps(p)[1:-1].casefold() in folded for p in phrases if p)


# --------------------------------------------- who started a conversation ----
#
# HOME HERE, and the header's own rule is why: `sessions.attribution` is a column (migration
# 062, widened) and changing this vocabulary is a schema change. It is read by the
# store, by the native door and by the usage meter — three packages — and keeping it inside
# one of them meant `core.views.eval` importing `core.views.surfaces` for four strings.

#: The only values `attribution` may hold. `unverified` is an earlier pass's, and it is a FOURTH
#: bucket rather than a shade of `owner` for one reason: most owner-tagged sessions
#: came through the native door, which passed no attribution at all,
#: so their tag is a DEFAULT and not a signal. A bucket that says "a real browser, on an
#: instance where the owner and a build session are the same shape" is the honest home for
#: that traffic, and it is printed everywhere `owner` is printed — never folded back in.
ATTRIBUTIONS = ("owner", "smoke", "test_poke", "unverified")

#: What a CALLER is allowed to say about itself, and the whole of the safety argument.
#:
#: `navigator.webdriver` — the browser signal this exists to carry — is supplied by the
#: caller, which is structurally the same weakness as the source allowlist that let the
#: release smoke test wear a human's `source` for a long time. The asymmetry that makes
#: this one safe is a RULE, not a hope: **a declaration may only ever move a session OUT of
#: `owner`, never into it.** A caller may declare itself a machine; nothing may declare
#: itself the owner. `owner` is therefore absent from this tuple on purpose, and
#: `tests/sessions/test_session_attribution.py` pins the difference between the two tuples as
#: exactly `{"owner"}` so that adding a value to one and not the other is a red test rather
#: than a silent hole.
DECLARABLE = ("smoke", "test_poke", "unverified")

#: What a door records when it learned nothing — and the reason that is no longer `owner`.
#:
#: THE ARGUMENT WAS ALREADY MADE ONE LAYER OVER, and this only makes the two agree.
#: `core/api/v1/_base.py::_decider` had to answer the same question for the approvals ledger
#: and answered it honestly: this system is single-tenant behind ONE bearer token, so a real
#: browser and a `curl` present the identical credential and the truthful record is "the
#: holder of this API token, arriving from here" — "not 'the owner', which is what every
#: approval row used to claim regardless of caller". There is no server-side signal that can
#: establish the owner at request time, because there is nothing to distinguish the owner from
#: anything else holding the token. The sessions table was making the stronger claim on the
#: weaker evidence.
#:
#: Read-only, over a live database: most sessions wore
#: `owner`, and every one was this default rather than a signal — including ad-hoc
#: drives whose distilled output reached the vault with a provenance line naming the ruler.
#:
#: SO `owner` IS NOT A BIRTH STATE. Nothing a request can say or omit reaches it; migration
#: 068 enforces that in the schema rather than trusting this comment. It is reachable by
#: exactly one road — `core.sessions.store.claim`, an explicit act taken after the fact and
#: carrying an audit row — which is a different kind of event from a caller describing
#: itself, and that difference is what keeps the asymmetry rule above intact rather than
#: bent.
DEFAULT_ATTRIBUTION = "unverified"


def declared(value: object) -> str | None:
    """What a caller's own declaration is allowed to establish, or None for "nothing".

    Three outcomes, and the middle one is the rule:

    - a value in `DECLARABLE` is honoured — the caller has moved itself out of `owner`;
    - `'owner'`, or nothing at all, returns **None**: this door learned nothing, so the
      caller's word decides nothing and `DEFAULT_ATTRIBUTION` stands. `'owner'` is not an
      error, because mission control sends it on every ordinary load and a 400 there would
      break the one door this function exists to instrument — but it buys the caller
      nothing, and IT NO LONGER COINCIDES WITH THE DEFAULT EITHER. That
      coincidence is the whole of what went wrong: "the caller said owner" and "the caller
      said nothing" collapsed to the same None, and the None then landed on `owner`, so a
      declaration the front end took trouble to send and a total silence produced the same
      row. They still collapse here — correctly, because neither is evidence — but what
      they collapse ONTO is now the bucket that says so;
    - anything else raises `ValueError`, because a value no reader understands is a bug in
      the caller and must not degrade quietly into "the owner's".
    """
    if value is None:
        return None
    text = str(value)
    if text == "owner":
        return None
    if text not in DECLARABLE:
        raise ValueError(f"attribution must be one of {ATTRIBUTIONS}, got {text!r}")
    return text
