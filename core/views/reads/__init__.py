"""Read-side queries over the event store, one module per subject (`push`, `runs`,
`schedule`, `charts`, `subagents`, `trace`, …).

Deliberately separate from every writer: the dashboard, `openassist trace` and the eval
harness all need the same shapes, and SQLite is single-writer — a reader that can
accidentally write is a reader that can block the loop. Nothing here opens a transaction or
mutates a row. Does not own a screen's rendering of what it returns — `core.views.surfaces` does.
"""

from core.views.reads.agents import agents_dict
from core.views.reads.analyst import analyst_dict, status_dict as analyst_status
# NO FUNCTION HERE IS NAMED AFTER ITS OWN MODULE: `from core.views.reads.x import x` rebinds the
# package attribute from the MODULE to the callable, and a later `from core.views.reads import x
# as mod` silently hands the caller a function.
from core.views.reads.cards import (asks_since, card, card_state, decided_card, decided_fields, plugin_tool_outcomes, waiting_ids,
                                    waiting_plugin_tools)
from core.views.reads.charts import day_costs, events_page, ledger_dict
from core.views.reads.conversation import conversation_trace, session_title, sessions_by_short, space_installed
from core.views.reads.memory import (decisions_of, memory_changes, memory_changes_since, memory_turn_row, memory_turn_rows,
                                     reverted_of, same_sha, turn_number)
from core.views.reads import overview_rev  # noqa: F401  (registers the `live` revision)
from core.views.reads.overview import live as overview_live
from core.views.reads.push import revisions
from core.views.reads.runs import chat_traces, known_traces, list_runs, run_status, run_tree, stored_run
from core.views.reads.schedule import job_run_count, schedule_dict, tasks_on, title_of
from core.views.reads.store import opened_file, plugin_change_rows, schema_version, ui_layout
from core.views.reads.subagents import steps_of, subagent_tree

__all__ = [
    "asks_since", "card", "card_state", "chat_traces", "day_costs", "decided_card", "decided_fields", "decisions_of",
    "events_page", "job_run_count", "known_traces", "memory_changes", "memory_changes_since", "memory_turn_row",
    "memory_turn_rows", "opened_file", "plugin_change_rows", "plugin_tool_outcomes", "reverted_of", "run_status", "same_sha", "schema_version", "session_title",
    "sessions_by_short", "space_installed", "stored_run", "turn_number", "ui_layout", "waiting_ids", "waiting_plugin_tools",
    "agents_dict", "analyst_dict", "analyst_status", "conversation_trace",
    "ledger_dict", "list_runs", "overview_live",
    "revisions", "run_tree", "schedule_dict", "steps_of", "subagent_tree", "tasks_on", "title_of",
    "agents", "analyst", "cards", "citations", "contributed", "conversation", "digest", "memory", "overview", "overview_rev", "parked", "reviewer_shadow", "schedule", "slept", "store", "toolwhere", "trace", "usage", "waiting",
]
