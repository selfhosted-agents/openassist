"""The local tool plane's catalog as pure data: every function a model may be offered. Imports nothing from `core`.

The memory verbs are declared in `looptools.py`; `toolbox.py` composes `TOOL_SPECS` from both.
`core/tools/catalog.py` holds each name's human line (`test_tool_catalog.py` keeps the sets equal). Every
description is one sentence, since schemas ride every call (`FIXED_PROMPT_TOKENS`). `get_settings` and
`set_setting` are absent: the levers are CLI-only.
"""

from __future__ import annotations

__all__ = ["TOOL_SPECS", "RECALL_SPEC"]


def _spec(name: str, description: str, properties: dict | None = None,
          required: tuple[str, ...] = ()) -> dict:
    parameters: dict = {"type": "object", "properties": properties or {}}
    if required:
        parameters["required"] = list(required)
    return {"type": "function",
            "function": {"name": name, "description": description, "parameters": parameters}}


_STR = {"type": "string"}

TOOL_SPECS: list[dict] = [
    _spec("load_skill", "Load a skill listed in your instructions.", {"name": _STR}, ("name",)),
    _spec("web_fetch", "Ask a reader model about one public page and get its answer, never the page; a URL with a query string asks first.",
          {"url": _STR, "prompt": _STR}, ("url", "prompt")),
    _spec("web_search", "Search the web.", {"query": _STR}, ("query",)),
    _spec("fetch_source", "Download untrusted code into /workspace: github:owner/repo[@ref], npm:name[@version] (unpacked) or pypi:name[==version] "
                          "(wheels and dependencies in sources/).", {"source": _STR}, ("source",)),
    _spec("bash", "Run a shell command in /workspace, your scratch folder; it cannot see the user's folders (/mnt; connector file tools can), so offer "
                  "to save what you make to a granted folder; irreversible commands are held; no OS sandbox on a host, the cell in containers.",
          {"command": _STR}, ("command",)),
    _spec("system_state", "This machine's models, who answers now, and this chat's tokens and cost."),
    _spec("history_read", "Your chats' turns, tool calls and cards on given days, not deleted chats or tasks.",
          {"since": {"type": "string", "description": "YYYY-MM-DD, today or yesterday"}, "until": {"type": "string", "description": "YYYY-MM-DD, inclusive"}}, ("since",)),
    _spec("save_report", "Show the user an HTML report or page, never via bash: no script.",
          {"title": _STR, "html": _STR}, ("title", "html")),
    _spec("create_standing_task", "Create a scheduled task, off until enabled; #! instructions run as a script.",
          {"name": _STR, "instructions": _STR,
           "every": {"type": "string", "description": "day, weekdays, monday, once [YYYY-MM-DD], every N minutes"},
           "at": {"type": "string", "description": "HH:MM, or in N minutes"}, "max_attempts": {"type": "integer"}},
          ("name", "instructions", "every", "at")),
    # Offered only to a foreground chat turn. `required` stays: a weaker model omits what is not required.
    _spec("spawn", "Run a task in the background; its report lands in this chat.",
          {"task": _STR, "title": _STR, "effort": {"type": "string", "enum": ["light", "standard"]},
           "web": {"type": "boolean", "description": "needs the web"}, "scope": {"type": "string", "description": "memory-read: notes only"},
           "kind": {"type": "string", "enum": ["task", "reader"], "description": "reader: reads one connector, no privileges"},
           "plugin": {"type": "string", "description": "a reader's connector, as in mcp__<plugin>__<tool>"}},
          ("task", "title")),
    # Offered only to a chat turn the owner flagged Heavy (`core/agent/subagents/heavy.py`), so a plain turn's prompt never carries it.
    _spec("heavy", "Ask several read-only helpers this question at once; join, then judge their reports.", {"question": _STR}, ("question",)),
    # OFFERED WHEREVER `spawn` IS (`core/agent/subagents/_shared.py::FOREGROUND_ONLY`).
    _spec("join", "Wait for this turn's background tasks and get their reports.",
          {"tasks": {"type": "array", "items": _STR, "description": "spawn's ids; omit for all"}}),
]

#: Rides every call, so the tool list never changes mid-run; not in `TOOL_SPECS`, but counted in the fixed-prompt budget.
RECALL_SPEC: dict = _spec("recall_output", "Read a kept tool output by its ref, 8000 characters from offset at a time.",
                          {"ref": _STR, "offset": {"type": "integer"}, "limit": {"type": "integer"}}, ("ref",))

