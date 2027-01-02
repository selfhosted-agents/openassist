"""The versioned HTTP surface. Importing it registers every route on the four routers, so the
imports below are not unused; `app.openapi()` is the route census, this file is not. `courier`
carries the routes the room calls (a task, a report, a change to memory, the ledger's fold), on a live turn capability, never a standing bearer.
"""
from __future__ import annotations

from core.api.v1._base import (  # noqa: F401
    MODELS, TokenUnavailable, _conn, _decider, _loads, _sse, _writable, api_token, guarded,
    cookie_proves_it, courier, model_catalog, model_why, public,
    require_the_cell_bearer, require_token, same_origin,
    resolve_model, router, supplied_token, token_for, token_hint,
    token_path, tokens_match
)
from core.api.v1.roomdoor import (  # noqa: F401
    file_a_report, file_a_standing_task, ingest_the_guards_ledger
)
from core.api.v1.roomdoor_memory import change_memory  # noqa: F401
from core.api.v1.connect import (  # noqa: F401
    connect_callback, connect_disconnect, connect_start, connect_status
)
from core.api.v1.plugins_connect import connect_plugin  # noqa: F401
from core.api.v1.plugins_accept import sends_always_ask, unvouched_reads  # noqa: F401
from core.api.v1.plugins_folders import list_folders  # noqa: F401
from core.api.v1.plugins_install import install_job, install_plugin, sweep_staged  # noqa: F401
from core.api.v1.plugins_resolve import resolve_name, search_registry  # noqa: F401
from core.api.v1.plugins_pages import checked_plugins, list_plugins, plugin_detail  # noqa: F401
from core.api.v1.plugins_remove import plugin_removal, remove_plugin  # noqa: F401
from core.api.v1.plugins_secrets import provide_secret  # noqa: F401
from core.api.v1.plugins_settings import put_plugin_settings, put_plugin_switch, put_plugin_tool, restart_plugin, try_plugin_now  # noqa: F401
from core.api.v1.plugins_slot import add_plugin_folder, take_back_plugin_folder  # noqa: F401
from core.api.v1.plugins_update import update_plugin  # noqa: F401
from core.api.v1.plugins_tooltest import run_tool_test  # noqa: F401
from core.api.v1.plugin_changes import plugin_changes  # noqa: F401
from core.api.v1.parked import parked  # noqa: F401
from core.api.v1.waiting import plans_waiting  # noqa: F401
from core.api.v1.proposals import accept_proposal, dismiss_proposal, list_proposals  # noqa: F401
from core.api.v1.skills import list_skills, switch_skill  # noqa: F401
from core.api.v1.rooms import live_rooms  # noqa: F401
from core.api.v1.overview import overview_live  # noqa: F401
from core.api.v1 import overview_sources  # noqa: F401
from core.api.v1.tokens import list_tokens, make_token, revoke_token  # noqa: F401
from core.api.v1.spaces import list_spaces, remove_space  # noqa: F401
from core.api.v1.chat_plugins import chat_plugins, set_every_chat  # noqa: F401
from core.api.v1.fileindex import file_exclusions, file_search, space_files  # noqa: F401
from core.api.v1.topics import list_topics, rename_topic  # noqa: F401
from core.api.v1.backup import backup_now, backup_state, discard_stage, stage_restore, stage_state  # noqa: F401
from core.api.v1.goals import finish_goal, link_goal, make_goal, today_strip  # noqa: F401
from core.api.v1.channels import (  # noqa: F401
    channel_check, channel_enrol, channel_forget, channels, pump_for
)
from core.api.v1.vault import (  # noqa: F401
    vault_audit_rows, vault_entries, vault_forget, vault_replace
)
from core.api.v1.chat import (  # noqa: F401
    chat, create_session, delete_session, get_session, list_sessions, patch_session,
    start_clean_session
)
from core.api.v1.chat_folders import (  # noqa: F401
    list_chat_folders, make_chat_folder, remove_chat_folder, rename_chat_folder
)
from core.api.v1.compact import (  # noqa: F401
    compact_session
)
from core.api.v1.session_trace import (  # noqa: F401
    session_trace
)
from core.api.v1.account import (  # noqa: F401
    attach_session, change_password, login, setup, setup_needed
)
from core.api.v1.models import (  # noqa: F401
    model_where, models
)
from core.api.v1.notes import (  # noqa: F401
    memory_changes, memory_curate, memory_note, memory_note_write, memory_notes,
    memory_import, memory_import_plan, memory_pending, memory_pending_decide, memory_search,
    memory_write_list, memory_write_one
)
from core.api.v1.persona import (  # noqa: F401
    memory_persona, memory_persona_preview, memory_persona_save
)
from core.api.v1.claims import (  # noqa: F401
    memory_area_seal, memory_areas, memory_claim_derived, memory_claim_edit, memory_claim_forget, memory_claim_move,
    memory_claim_pin, memory_claim_unpin, memory_claims, memory_people, memory_totals
)
from core.api.v1.memory_turns import memory_turn, memory_turns  # noqa: F401
from core.api.v1.ops import (  # noqa: F401
    health, record_client_error
)
from core.api.v1.approval_grants import (  # noqa: F401  before approvals: /approvals/grants
    approval_grants, revoke_approval_grant
)
from core.api.v1.approvals import (  # noqa: F401
    _record_assistant_turn, _stated_decision, _stated_reason, approvals,
    decide_approval, get_approval
)
from core.api.v1.owner import (  # noqa: F401
    delete_setting, get_layout, get_settings, put_layout, put_settings, run_job_now,
    schedule, set_job_enabled
)
from core.api.v1.runs import (  # noqa: F401
    _schema_version, acknowledge_operation, cancel_run, events_stream, get_run, list_events, list_runs, stream_run
)
from core.api.v1.agents import list_agents  # noqa: F401
from core.api.v1.memory_access import memory_access  # noqa: F401
from core.api.v1.today import today_asks  # noqa: F401
from core.api.v1.analyst import analyst_findings, analyst_status, run_analyst  # noqa: F401
from core.api.v1.ledger import (  # noqa: F401
    AUDIT_FILE_WINDOW, audit_log, ledger,
)
from core.api.v1.export import export_everything  # noqa: F401
# The provider door (ADR-034), its own module: `models.py` is about the models installed on THIS
# machine, not about which endpoints this install may reach or holds a credential for.
from core.api.v1.providers import (  # noqa: F401
    providers, providers_enrol, providers_forget, providers_models, providers_test
)

__all__ = [
    "MODELS", "TokenUnavailable", "_conn", "_decider", "_loads", "_sse", "_writable",
    "api_token", "guarded", "cookie_proves_it", "courier", "model_catalog", "model_why",
    "public", "require_the_cell_bearer", "require_token", "same_origin", "resolve_model",
    "router", "supplied_token", "token_for", "token_hint", "token_path", "tokens_match",
    "ingest_the_guards_ledger", "connect_callback", "connect_disconnect", "connect_start",
    "connect_status", "sweep_staged", "sends_always_ask", "unvouched_reads",
    "chat", "create_session", "delete_session", "get_session", "list_sessions",
    "start_clean_session", "patch_session", "compact_session", "attach_session", "change_password", "login",
    "setup", "setup_needed", "model_where", "models", "memory_changes", "memory_curate",
    "memory_note", "memory_note_write", "memory_notes", "memory_import", "memory_import_plan",
    "memory_pending",
    "memory_pending_decide", "memory_search",
    "memory_write_list", "memory_write_one", "memory_persona", "memory_areas", "memory_area_seal", "memory_claims",
    "memory_claim_edit", "memory_claim_pin", "memory_claim_unpin", "memory_claim_forget",
    "memory_claim_move", "memory_people", "health", "record_client_error",
    "approval_grants", "revoke_approval_grant",
    "_record_assistant_turn", "_stated_decision", "_stated_reason", "approvals",
    "decide_approval", "get_approval", "delete_setting", "get_layout", "get_settings",
    "put_layout", "put_settings", "run_job_now", "schedule", "set_job_enabled",
    "_schema_version", "acknowledge_operation", "cancel_run", "events_stream", "get_run", "list_events",
    "list_runs", "stream_run", "list_agents", "today_asks", "analyst_findings", "analyst_status", "run_analyst", "AUDIT_FILE_WINDOW",
    "audit_log", "ledger", "export_everything",
    "providers", "providers_enrol", "providers_forget", "providers_models", "providers_test",
    "openai_compat", "overview_sources", "list_spaces", "remove_space", "space_files", "file_search", "file_exclusions", "list_topics", "rename_topic", "backup_now", "backup_state", "discard_stage", "stage_restore", "stage_state",
    "finish_goal", "link_goal", "make_goal", "today_strip",
]
