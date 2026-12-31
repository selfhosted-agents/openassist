"""Every backend setting is exactly one of three things, and this table says which.

- `Control(where)`: the owner turns it in the UI; `where` (a `data-spec` region id or literal) must appear in
  `frontend/src` (`tests/settings/test_parity.py`).
- `Limit(group, label, unit, ...)`: a read-only row on the Limits page; `core/settings/bounds.py` serves these
  rows.
- `Internal(why)`: not user-facing, with the reason; `Internal(no_control_yet(...))` marks a missing control.

Keys name their source: `setting:` a lever of `settings.registry()`, `policy:` a dotted leaf of
`config/policy.json` (a list is one leaf), `env:` an `OPENASSIST_*` name in the code or compose files,
`routing:` a dotted leaf of `config/routing.json` (served on Limits; not a parity source).

Every name is listed, never matched by a pattern, so a new member is reviewed. A key that matches nothing
fails; a name shaped TOKEN, KEY, SECRET or PASSWORD is only ever `Internal`. A `Limit` set by a service's
environment carries `running`, never a value read from the console's own environment.

Pure data: imports nothing of the product.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Control", "Limit", "Running", "Internal", "TABLE", "GROUPS", "SERVICES", "NO_CONTROL_YET",
           "no_control_yet", "limits"]


@dataclass(frozen=True)
class Control:
    """A control the UI draws; `where` is its `data-spec` id or the marker the surface carries."""
    where: str


@dataclass(frozen=True)
class Running:
    """The value in force is the `env` knob of `service`'s own environment (`SERVICES`), else `default`, held under the row's ceiling.
    `tests/settings/test_parity.py` holds `default` to the code that owns it."""
    env: str
    default: int | float
    service: str


@dataclass(frozen=True)
class Limit:
    """A Limits row. `unit` is how `bounds.say` speaks the value; `range_at` is a dotted path to the `[lowest, highest]` pair when it
    is not the file's own `ranges[key]`. An `env:` row has no file value: it is its `running` knob alone."""
    group: str
    label: str
    unit: str
    note: str = ""
    range_at: str | None = None
    running: Running | None = None


@dataclass(frozen=True)
class Internal:
    """Not user-facing, and why."""
    why: str


NO_CONTROL_YET = "no control yet"


def no_control_yet(follow_up: str) -> str:
    return f"{NO_CONTROL_YET}: {follow_up}"


def _each(rule: Internal, *keys: str) -> dict[str, Internal]:
    return dict.fromkeys(keys, rule)


#: The Limits page's groups, in its order.
GROUPS: tuple[str, ...] = ("Agent", "Memory and compaction", "Skills and tasks", "Analyst", "Network and safety", "Data")
#: The services whose environment can hold a running value, as the page names them ("the agent's environment").
SERVICES: tuple[str, ...] = ("agent", "edge", "vault")

_AGENT, _MEMORY, _TASKS, _ANALYST, _NET, _DATA = GROUPS
_FOLLOW = "a later change adds the control"

_PATH = Internal("a path the deploy sets for one process")
_ADDR = Internal("an address or port the deploy wires between services")
_EXPOSE = Internal("an exposure switch: lets a service listen beyond this machine; the deploy sets it")
_CRED = Internal("a credential or the file that holds one; never shown")
_PROC = Internal("a process switch the deploy or the launcher sets")
_TUNE = Internal("an operator tuning knob with a safe default; not a product setting")
_EDGE = Internal("the edge's own transport knob, clamped to its `edge.*` ceiling in the policy file")
_EDGE_POLICY = Internal("edge transport plumbing beyond the web limits shown on Limits")
_RULES = Internal("the rails: which tools, hosts, commands and routes the gateway allows; security plumbing, never served")
_JOB = Internal("a scheduled job's scope, reads and token lifetime; security plumbing")
_SCOPE = Internal("a job scope's tool grants; security plumbing")
_RANGE = Internal("the range a Limits row shows beside its value")


TABLE: dict[str, Control | Limit | Internal] = {
    # ------------------------------------------------------------------ levers (settings.registry())
    "setting:assistant.name": Control("Assistant name"),
    "setting:assistant.owner": Control("What it calls you"),
    "setting:assistant.avatar": Internal(no_control_yet(f"the avatar; {_FOLLOW}")),
    "setting:assistant.proactivity": Control("assistant.proactivity"),
    "setting:setup.state": Control("setup.state"),
    "setting:setup.preset": Control("setup.preset"),
    "setting:caps.metered_budget_usd_per_day": Control("caps.metered_budget_usd_per_day"),
    "setting:chat.mode": Control("chat.mode"),
    "setting:approvals.reauth": Control("approvals.reauth"),
    "setting:subagents.slots": Control("subagents.slots"),
    "setting:assistant.tz": Control("assistant.tz"),
    "setting:retention.days": Control("settings.retention"),
    "setting:retention.logs_days": Control("retention.logs_days"),
    "setting:ntfy.topic": Control("ntfy.topic"),
    "setting:models.chain": Control("models.chain"),
    "setting:models.background": Control("models.background"),
    "setting:models.utility": Control("models.utility"),
    "setting:models.summariser": Control("models.summariser"),
    "setting:models.reader_class": Control("models.reader_class"),
    "setting:models.reviewer": Control("models.reviewer"),
    "setting:models.embedder_on": Control("models.embedder_on"),
    "setting:models.embedder": Control("models.embedder"),
    **{f"setting:models.effort.{role}": Control("role-table") for role in ("chat", "background", "reader", "utility", "summariser")},
    "setting:ask.read": Control("ask.read"),
    "setting:ask.write": Control("ask.write"),
    "setting:ask.send": Control("ask.send"),
    "setting:ask.spend": Control("ask.spend"),
    "setting:ask.shell": Control("ask.shell"),
    "setting:ask.private": Control("ask.private"),
    "setting:ask.unattended": Control("ask.unattended"),

    # ------------------------------------------------------------------ Limits rows, in page order
    "policy:max_bash_seconds": Limit(_AGENT, "Longest command it may run", "seconds",
                                     running=Running("OPENASSIST_BASH_SECONDS", 600, "agent")),
    "policy:turn_ttl_secs_max": Limit(_AGENT, "Longest one answer may take", "seconds"),
    "policy:agent.max_answer_tokens": Limit(_AGENT, "Longest answer", "words"),
    "policy:agent.local_window_tokens": Limit(_AGENT, "How much a model on this machine can read at once", "words", "Used when the model does not say."),
    "policy:agent.max_chain_attempt_seconds": Limit(_AGENT, "Time one model is given before the next is tried", "seconds",
                                                    running=Running("OPENASSIST_CHAIN_ATTEMPT_S", 30, "agent")),
    "policy:agent.max_chain_strikes": Limit(_AGENT, "Slow answers before a provider is skipped for the turn", "count",
                                            running=Running("OPENASSIST_CHAIN_STRIKES", 2, "agent")),
    "routing:interactive_caps.max_tokens": Limit(_AGENT, "Reading budget for one chat answer", "words"),
    "routing:interactive_caps.max_tool_calls": Limit(_AGENT, "Tool calls in one chat answer", "count"),
    "routing:interactive_caps.max_wall_clock_s": Limit(_AGENT, "Time one chat answer may work", "seconds"),

    "policy:agent.compaction_window_percent": Limit(_MEMORY, "How full the conversation gets before older turns are summarised", "percent"),
    "policy:agent.compaction_max_prompt_tokens": Limit(_MEMORY, "Largest conversation sent before it is summarised", "words"),
    "policy:agent.compaction_summary_cap_percent": Limit(_MEMORY, "Longest a summary may run past its target", "percent"),
    "policy:agent.max_compaction_summary_seconds": Limit(_MEMORY, "Time a summary may take", "seconds",
                                                        "While you wait for an answer, past it older steps are trimmed without the model instead."),
    "policy:agent.max_compaction_wait_seconds": Limit(_MEMORY, "Longest a message waits for a summary already being written", "seconds",
                                                     "Past it the message goes on without the summary, unless the conversation no longer fits without one."),
    "policy:agent.persona_bytes": Limit(_MEMORY, "Longest note about how you like things done", "characters"),
    "policy:agent.max_memory_snapshots": Limit(_MEMORY, "Memory backups it keeps", "count"),

    "policy:max_subagent_depth": Limit(_TASKS, "Helpers that may start their own helpers", "levels"),
    "policy:max_subagent_slots": Limit(_TASKS, "Helpers working at once", "count"),
    "policy:agent.max_spawned_tasks": Limit(_TASKS, "Tasks a task may start", "count"),
    "policy:agent.max_task_tokens": Limit(_TASKS, "Reading budget for one background task", "words"),
    "policy:agent.max_task_tool_calls": Limit(_TASKS, "Tool calls in one background task", "count"),
    "policy:agent.max_task_wall_clock_seconds": Limit(_TASKS, "Time one background task may work", "seconds"),
    "policy:agent.max_task_wait_seconds": Limit(_TASKS, "Time a background task may wait out a busy provider", "seconds"),
    "policy:agent.max_join_seconds": Limit(_TASKS, "Longest it waits for a background task's answer", "seconds"),
    "policy:agent.skill_repeats": Limit(_TASKS, "Times you repeat a task before it is offered as a skill", "count"),
    "policy:agent.skill_days": Limit(_TASKS, "Days it looks back for repeated tasks", "days"),
    "policy:agent.skill_weekly_cap": Limit(_TASKS, "New skills offered in a week", "count"),
    "policy:agent.preference_weekly_cap": Limit(_TASKS, "Ways of working it proposes in a week", "count"),
    "env:OPENASSIST_JOBS_SHARE_OF_DAY": Limit(_TASKS, "Share of the daily spending ceiling scheduled work may use", "share",
                                              "So a night of tasks cannot leave your morning chat with nothing.",
                                              running=Running("OPENASSIST_JOBS_SHARE_OF_DAY", 0.5, "vault")),

    "policy:analyst.window_hours": Limit(_ANALYST, "Hours each nightly check looks back", "hours", range_at="analyst.bounds.window_hours"),
    "policy:analyst.silent_days": Limit(_ANALYST, "Days without a sync before a connection is flagged", "days", range_at="analyst.bounds.silent_days"),
    "policy:analyst.pages_per_night": Limit(_ANALYST, "Alerts it may send in one night", "count", range_at="analyst.bounds.pages_per_night"),
    "policy:analyst.digest_rows_max": Limit(_ANALYST, "Log lines it reads in one check", "count", range_at="analyst.bounds.digest_rows_max"),
    "policy:analyst.model_rows_max": Limit(_ANALYST, "Log lines it hands the model", "count", range_at="analyst.bounds.model_rows_max"),

    "policy:pause_irreversible": Limit(_NET, "Stop and ask before anything that can't be undone", "switch", "Fixed: it always stops and asks."),
    "policy:private_check.mode": Limit(_NET, "Check for private data leaving in a request", "mode",
                                       "Enforcing stops the request; watching only notes it."),
    "policy:read_check.mode": Limit(_NET, "Check for text it read leaving in a request", "mode",
                                    "Enforcing stops the request; watching only notes it."),
    "policy:recipient_from_outside": Limit(_NET, "A send to an address you did not type, after reading outside text", "mode",
                                           "Asks first names the address and covers that one send; refuses never sends it."),
    "policy:approval_max_age_secs": Limit(_NET, "How long a yes you gave stays good", "seconds"),
    "policy:agent.approval_card_ttl_secs": Limit(_NET, "How long a question waits for you before it closes", "seconds",
                                                 "Past it the card closes, nothing runs, and the chat says to ask again."),
    "policy:run_grant_ttl_secs": Limit(_NET, "Longest an “Allow for this task” lasts in a chat", "seconds",
                                       "It ends sooner when the answer it was given in ends. A background task's lasts until the task ends. Settings › Safety says this row's value."),
    "policy:edge.fetch_timeout_secs_max": Limit(_NET, "Longest wait for a web page", "seconds",
                                                running=Running("OPENASSIST_EDGE_FETCH_TIMEOUT_SECS", 30, "edge")),
    "policy:edge.body_bytes_max": Limit(_NET, "Largest web page it reads", "bytes",
                                        running=Running("OPENASSIST_EDGE_BODY_BYTES", 200_000, "edge")),
    "policy:edge.redirect_hops_max": Limit(_NET, "Redirects it follows", "count",
                                           running=Running("OPENASSIST_EDGE_REDIRECT_HOPS", 5, "edge")),
    "policy:edge.search_results_max": Limit(_NET, "Results from one web search", "count",
                                            running=Running("OPENASSIST_EDGE_SEARCH_RESULTS", 8, "edge")),

    "policy:agent.retention_days_max": Limit(_DATA, "Longest prompt and response text may be kept", "days"),
    "policy:security.client_errors_days_max": Limit(_DATA, "Days the page's own error reports are kept", "days"),
    "policy:agent.export_bytes_max": Limit(_DATA, "Largest export", "bytes"),

    # ------------------------------------------------------------------ policy plumbing
    "policy:version": Internal("the file's format version"),
    **_each(_RULES, "policy:network_tools", "policy:irreversible_tools", "policy:irreversible_bash_patterns", "policy:allow",
            "policy:deny", "policy:network_bash_patterns", "policy:egress_allowlist", "policy:model_provider_hosts",
            "policy:skills", "policy:namespaces.memory", "policy:outbound_arguments",
            "policy:services.sentinel.agent", "policy:services.sentinel.console", "policy:services.sentinel.vault",
            "policy:services.sentinel.sentinel", "policy:services.sentinel.edge",
            "policy:services.vault.agent", "policy:services.vault.console", "policy:services.vault.rooms", "policy:services.vault.channels",
            "policy:tool_hosts.ntfy_post", "policy:tool_hosts.registry_get", "policy:tool_hosts.registry_search", "policy:tool_hosts.npm_get", "policy:tool_hosts.pypi_get",
            "policy:tool_hosts.web_search"),
    **_each(_RANGE, "policy:ranges.max_bash_seconds", "policy:ranges.max_subagent_depth", "policy:ranges.max_subagent_slots",
            "policy:ranges.turn_ttl_secs_max", "policy:ranges.agent.max_answer_tokens", "policy:ranges.agent.local_window_tokens",
            "policy:ranges.agent.max_memory_snapshots", "policy:ranges.agent.max_spawned_tasks",
            "policy:analyst.bounds.silent_days", "policy:analyst.bounds.pages_per_night", "policy:analyst.bounds.digest_rows_max",
            "policy:analyst.bounds.window_hours", "policy:analyst.bounds.model_rows_max"),
    **_each(_SCOPE, *(f"policy:scopes.{scope}.tools" for scope in (
        "chain-verify", "audit-read", "analyst-read", "analyst-controls-read", "skill-learn", "curate", "memory-read", "room-start",
        "space-watch", "heavy-read")), "policy:scopes.space-watch.plugin_reads", "policy:scopes.heavy-read.never_asks"),
    **_each(_JOB, *(f"policy:jobs.{job}.{leaf}" for job in (
        "verify-chain", "security-reader", "analyst", "analyst-controls", "skill-learn", "ntfy-test", "curate", "topics", "ideas",
        "plugin-install", "space-watch") for leaf in ("scope", "ttl_secs_max")),
            "policy:jobs.verify-chain.outbound", "policy:jobs.security-reader.reads", "policy:jobs.analyst.outbound",
            "policy:jobs.analyst.reads", "policy:jobs.analyst-controls.reads", "policy:jobs.ntfy-test.outbound",
            "policy:jobs.plugin-install.outbound",
            "policy:jobs.plugin-install.root_only", "policy:jobs.space-watch.root_only"),
    "policy:max_live_caller_keys": Internal("gateway queueing; a reload cannot change it"),
    "policy:per_caller_queue_depth": Internal("gateway queueing; a reload cannot change it"),
    "policy:max_action_len": Internal("the largest action the gateway parses"),
    **_each(_EDGE_POLICY, "policy:edge.drain_bytes_max", "policy:edge.source_bytes_max", "policy:edge.source_secs_max", "policy:edge.request_bytes_max", "policy:edge.dial_secs_max",
            "policy:edge.tls_handshake_secs_max", "policy:edge.request_secs_max", "policy:edge.reply_grace_secs_max",
            "policy:edge.shutdown_grace_secs_max", "policy:edge.search_title_chars_max", "policy:edge.search_snippet_chars_max"),
    "policy:boxes.turn_grace_secs_max": Internal("grace the gateway gives a finishing turn"),
    **_each(Internal("the security verdict's age and the client-error log's intake bounds"),
            "policy:security.verdict_max_age_secs", "policy:security.client_errors_per_window_max",
            "policy:security.client_errors_window_secs", "policy:security.client_errors_rows_max"),
    "policy:agent.max_reviewer_min_words": Internal("the security reviewer's floor on a goal's words; a tuning ceiling"),
    **_each(Internal("the audit chain check's timing and the sizes of its alert"),
            "policy:agent.verify_chain_interval_secs_max", "policy:agent.verify_chain_alert_secs_max",
            "policy:agent.verify_chain_name_chars_max", "policy:agent.verify_chain_topic_chars_max",
            "policy:agent.verify_chain_reason_chars_max"),
    **_each(Internal("when the self-watch calls something stale"),
            "policy:agent.watch_verify_chain_stale_secs_max", "policy:agent.watch_scheduler_failed_ticks"),
    **_each(Internal("the vault access log's read sizes"),
            "policy:agent.vault_trail_fetch_secs_max", "policy:agent.vault_audit_rows_max", "policy:agent.vault_audit_rows_ceiling"),
    **_each(Internal("the chat list's page sizes"),
            "policy:agent.sessions_list_default", "policy:agent.sessions_list_max", "policy:agent.sessions_query_chars_max"),
    "policy:agent.run_label_chars_max": Internal("how long a run's label may be"),
    "policy:agent.news_done_window_secs": Internal("how long a finished item stays in the news"),
    "policy:agent.max_report_defer_seconds": Internal("when a watched turn counts as stuck"),
    "policy:agent.catch_up_window_ms": Internal("how far back a missed schedule tick is caught up"),
    "policy:agent.follower_patience_seconds": Internal("how long a follower waits on a leader's run"),
    "policy:agent.settle_margin_seconds": Internal("spend settlement margin"),
    **_each(Internal("join polling plumbing"), "policy:agent.join_poll_ms", "policy:agent.join_reserve_seconds"),
    **_each(Internal("a choice the retention control offers; drawn by that control"),
            "policy:agent.retention_days_short", "policy:agent.retention_days_long"),
    **_each(Internal("the telemetry mirror's timing"),
            "policy:agent.otlp_poll_seconds", "policy:agent.otlp_batch_rows", "policy:agent.otlp_settle_seconds",
            "policy:agent.otlp_hold_max_seconds", "policy:agent.otlp_timeout_seconds", "policy:agent.otlp_backoff_max_seconds"),
    **_each(Internal("how much schedule history a page reads"),
            "policy:agent.schedule_history_limit", "policy:agent.schedule_recent_rows_max"),
    "policy:agent.subagent_tree_depth_max": Internal("how deep the task tree is drawn"),
    **_each(Internal("Heavy's helper count and budgets, fixed in its first phase"),
            "policy:agent.heavy_helpers", "policy:agent.max_heavy_task_tokens", "policy:agent.max_heavy_group_tokens"),
    **_each(Internal("link-handle bookkeeping"), "policy:handles.mode", "policy:handles.urls_per_body_max",
            "policy:handles.urls_per_begin_max", "policy:handles.per_trace_max"),
    "policy:task_terms.path": _PATH,
    "policy:private_check.path": _PATH,
    **_each(Internal("which tool argument the private-data check reads"),
            "policy:private_arguments.web_search.query", "policy:private_arguments.web_fetch.url", "policy:private_arguments.fetch_source.url",
            "policy:private_arguments.WebSearch.query", "policy:private_arguments.WebFetch.url"),
    "policy:read_check.words": Internal("how many words in a row make a print for the read check"),
    **_each(Internal("how outside text is marked in a trace"), "policy:outside_spans.memory_write", "policy:outside_spans.web"),
    "policy:shell_reader": Internal("the shell reader's rollout mode"),
    "policy:analyst._doc": Internal("a comment in the file"),

    # ------------------------------------------------------------------ environment
    "env:OPENASSIST_TZ": Control("assistant.tz"),   # the default under the Settings zone (`core.settings.tz`)
    "env:OPENASSIST_SCHEDULE_OVERLAY": Control("task.schedule"),   # where the task schedule editor's choice is kept
    "env:OPENASSIST_OWNER": Internal("the deploy's default under the owner field"),
    "env:OPENASSIST_REVIEWER_MODEL": Internal("the deploy's default under the reviewer model control"),
    "env:OPENASSIST_METERED_BUDGET_USD_PER_DAY": Internal("the deploy's default under the Daily ceiling control"),
    **_each(_TUNE, "env:OPENASSIST_REVIEWER_MIN_WORDS", "env:OPENASSIST_CRITIC_GOAL_MIN_WORDS", "env:OPENASSIST_CRITIC_LOAD_WAIT_S",
            "env:OPENASSIST_CHAIN_POOL_S", "env:OPENASSIST_CHAIN_FIRST_S", "env:OPENASSIST_CHAIN_FLOOR_S",
            "env:OPENASSIST_FIRST_TOKEN_S", "env:OPENASSIST_LOAD_FIRST_TOKEN_S", "env:OPENASSIST_DEFAULT_WAIT_S",
            "env:OPENASSIST_MAX_WAIT_S", "env:OPENASSIST_WARM_FOR_S", "env:OPENASSIST_CAPS_TTL",
            "env:OPENASSIST_KEPT_OUTPUT_CHARS", "env:OPENASSIST_RUNNER_REAP_SECONDS", "env:OPENASSIST_TURN_GRACE_S",
            "env:OPENASSIST_STREAM_IDLE_S"),
    **_each(_EDGE, "env:OPENASSIST_EDGE_DRAIN_BYTES", "env:OPENASSIST_EDGE_SOURCE_BYTES", "env:OPENASSIST_EDGE_SOURCE_SECS", "env:OPENASSIST_EDGE_REQUEST_BYTES", "env:OPENASSIST_EDGE_DIAL_SECS",
            "env:OPENASSIST_EDGE_TLS_HANDSHAKE_SECS", "env:OPENASSIST_EDGE_REQUEST_SECS", "env:OPENASSIST_EDGE_REPLY_GRACE_SECS",
            "env:OPENASSIST_EDGE_SHUTDOWN_GRACE_SECS", "env:OPENASSIST_EDGE_SEARCH_TITLE_CHARS",
            "env:OPENASSIST_EDGE_SEARCH_SNIPPET_CHARS"),
    **_each(_CRED, "env:OPENASSIST_API_TOKEN", "env:OPENASSIST_API_TOKEN_PATH", "env:OPENASSIST_BRIDGE_TOKEN_FILE",
            "env:OPENASSIST_CELL_TOKEN", "env:OPENASSIST_GATEWAY_ADMIN_TOKEN", "env:OPENASSIST_GATEWAY_TOKEN",
            "env:OPENASSIST_GATEWAY_TOKEN_FILE", "env:OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN", "env:OPENASSIST_HOST_ADAPTER_TOKEN",
            "env:OPENASSIST_APPROVAL_KEY", "env:OPENASSIST_EXEC_PUBLIC_KEY", "env:OPENASSIST_EXEC_SIGNING_KEY",
            "env:OPENASSIST_VAULT_KEY_FILE", "env:OPENASSIST_VAULT_SALT_FILE", "env:OPENASSIST_VAULT_PASSPHRASE"),
    **_each(_PATH, "env:OPENASSIST_ANCHOR_DIR", "env:OPENASSIST_AUDIT_DIR", "env:OPENASSIST_BACKUP_DIR", "env:OPENASSIST_BRAINS_DIR",
            "env:OPENASSIST_DATA_DIR", "env:OPENASSIST_DOCUMENTS_DIR", "env:OPENASSIST_FILEINDEX_DIR", "env:OPENASSIST_HOP_DIR",
            "env:OPENASSIST_MEMORY_DIR", "env:OPENASSIST_MEMORY_SNAPSHOT_DIR", "env:OPENASSIST_MEMWRITE_DIR",
            "env:OPENASSIST_POLICY_DIR", "env:OPENASSIST_PROPOSALS_DIR", "env:OPENASSIST_PROXY_LIST_DIR", "env:OPENASSIST_REPORTS_DIR", "env:OPENASSIST_ROOMS_DIR",
            "env:OPENASSIST_SECRETS_DIR", "env:OPENASSIST_SKILLS_DIR", "env:OPENASSIST_VAULT_AUDIT_DIR", "env:OPENASSIST_VAULT_DIR",
            "env:OPENASSIST_POLICY_PATH", "env:OPENASSIST_ROUTING_PATH", "env:OPENASSIST_SCHEDULE_PATH",
            "env:OPENASSIST_POLICY_OVERLAY", "env:OPENASSIST_ROUTING_OVERLAY", "env:OPENASSIST_DB", "env:OPENASSIST_HOME",
            "env:OPENASSIST_WORKSPACE", "env:OPENASSIST_LAB_FILE", "env:OPENASSIST_UID_TABLE", "env:OPENASSIST_DOCKER_SOCKET",
            "env:OPENASSIST_RUNNER_SOCKET", "env:OPENASSIST_GATEWAY_BIN", "env:OPENASSIST_GATEWAY_CACHE",
            "env:OPENASSIST_GATEWAY_CONFIG"),
    **_each(_ADDR, "env:OPENASSIST_CELL_URL", "env:OPENASSIST_EDGE_URL", "env:OPENASSIST_GATEWAY_URL", "env:OPENASSIST_HOSTD_URL",
            "env:OPENASSIST_HOST_ADAPTER_URL", "env:OPENASSIST_MCP_URL", "env:OPENASSIST_ROOMS_URL", "env:OPENASSIST_CHANNELS_URL", "env:OPENASSIST_SENTINEL_URL",
            "env:OPENASSIST_VAULT_URL", "env:OPENASSIST_WEB_URL", "env:OPENASSIST_CELL_PORT", "env:OPENASSIST_HOST_ADAPTER_PORT",
            "env:OPENASSIST_OLLAMA_PORT", "env:OPENASSIST_PORT", "env:OPENASSIST_BIND_ADDR",
            "env:OPENASSIST_GATEWAY_ADDR", "env:OPENASSIST_ON_MACHINE_HOSTS", "env:OPENASSIST_ROOM_FACING_HOSTS",
            "env:OPENASSIST_ROOM_HOSTS", "env:OPENASSIST_TRUSTED_HOSTS", "env:OPENASSIST_TRUSTED_PROXIES", "env:OPENASSIST_PUBLISHED_BIND",
            "env:OPENASSIST_ROOM_ROUTE", "env:OPENASSIST_OTLP_ENDPOINT",
            "env:OPENASSIST_EGRESS_PROXY", "env:OPENASSIST_MACHINE_HOST_IP",
            "env:OPENASSIST_DOCKER_GID", "env:OPENASSIST_OLLAMA_BIND_IP"),
    **_each(_EXPOSE, "env:OPENASSIST_ALLOW_REMOTE_GATEWAY", "env:OPENASSIST_ALLOW_REMOTE_HOSTD", "env:OPENASSIST_ALLOW_REMOTE_UI"),
    **_each(Internal("a test journey's stand-in address; never set in a deploy"),
            "env:OPENASSIST_JOURNEY_GOOGLE_BASE", "env:OPENASSIST_JOURNEY_PRIVATE_HOST"),
    **_each(_PROC, "env:OPENASSIST_ALLOW_SHARED_BOUNDARY", "env:OPENASSIST_ENV", "env:OPENASSIST_IN_CONTAINER",
            "env:OPENASSIST_INSTANCE", "env:OPENASSIST_ROLE", "env:OPENASSIST_NO_GATEWAY", "env:OPENASSIST_NO_SCHEDULER",
            "env:OPENASSIST_SCHEDULER", "env:OPENASSIST_GATEWAY_EXECUTE", "env:OPENASSIST_SINGLE_PROCESS",
            "env:OPENASSIST_HOPS_OFF", "env:OPENASSIST_SANDBOX_DRIVER"),
    "env:OPENASSIST_VERSION": Internal("the build's stamp"),
    "env:OPENASSIST_PROJECT": Internal("the compose project name backups and the commands a page prints address"),
    "env:OPENASSIST_PREFIX": Internal("the telemetry attribute prefix"),
    "env:OPENASSIST_ROOMS_PROXY_IMAGE": Internal("the image a room's proxy runs"),
    "env:OPENASSIST_RUN_TRACE": Internal("a debug trace switch"),
    "env:OPENASSIST_DATAMARK": Internal("the fence mark around outside text; plumbing"),
}


def limits() -> list[tuple[str, Limit]]:
    """Every Limits row, grouped in `GROUPS` order and in table order inside a group. Keys are as served: a policy
    key without its `policy:` prefix; a routing or env key with its own."""
    rows = [(key.removeprefix("policy:"), rule) for key, rule in TABLE.items() if isinstance(rule, Limit)]
    return sorted(rows, key=lambda row: GROUPS.index(row[1].group))
