"""What each tool DOES, in one line, for a person rather than for a model.

A vocabulary like `core/security/rulewords.py`: tool names to the sentence a permissions chip speaks. The
model-facing descriptions (`core/agent/toolbox.py`'s `TOOL_SPECS`) are the wrong sentence for a person. Not
derived and not allowed to drift: `tests/agent/test_tool_catalog.py` holds this table against every tool name
the policy document names and both tool-declaring modules.
"""

from __future__ import annotations

__all__ = ["WORDS", "DID"]

#: One line per tool, present tense, about what it can do on this machine, short enough for a chip on hover.
#: Uppercase names are a harness's builtins, lowercase the local loop's; a plugin's `mcp__` tools are
#: described by its own pinned list. `Bash` is the capitalised spelling of `bash`: no model is offered it and
#: nothing dispatches it, so its line stays defensive. `sh` and `shell` are never granted at all.
WORDS: dict[str, str] = {
    # --- a harness's builtins -----------------------------------------------------------
    "Agent": "Hands part of the task to a second assistant working on its own.",
    "Bash": "Another name for a shell command; this build never sends that one.",
    "Edit": "Changes part of a file that already exists.",
    "Glob": "Finds files by their name, without opening them.",
    "Grep": "Searches inside files for a word or a pattern.",
    "NotebookEdit": "Changes one cell of a Jupyter notebook.",
    "Read": "Opens one file and reads it.",
    "Skill": "Loads one of the skill bundles this machine has been granted.",
    "Task": "Hands part of the task to a second assistant and waits for its answer.",
    "TodoWrite": "Keeps the assistant's own checklist for the work in hand.",
    "ToolSearch": "Looks up which tools exist and how they are called.",
    "WebFetch": "Fetches one page or file from an address on the internet.",
    "WebSearch": "Searches the web and reads the results.",
    "Write": "Creates a file, or replaces one that is already there.",
    # --- the local loop's toolbox -------------------------------------------------------
    "bash": "Runs one shell command in the assistant's workspace, after the guard allows it.",
    "web_fetch": "Reads one public web page, checking where it really connects.",
    "web_search": "Sends one search query to the web search host, after you approve it.",
    "fetch_source": "Downloads code or a package from GitHub, PyPI or npm into the workspace.",
    "cve_lookup": "Checks a package against published security advisories.",
    "memory_search": "Searches the memory folder for lines that match.",
    "memory_read": "Opens one file of the memory folder and reads it.",
    "memory_write": "Keeps one dated claim in today's note, with where it came from.",
    "memory_edit_head": "Replaces or strikes one line of your curated memory or persona, "
                        "after approval.",
    "delete_note": "Removes one whole note from your memory folder, after approval.",
    "move_note": "Moves one whole note to another path in your memory folder, after approval.",
    "recall_output": "Brings back a tool result this task set aside to save room.",
    "create_standing_task": "Writes a standing task from your chat, off until you tap its card.",
    "load_skill": "Reads one of your installed skills, when the work matches what it is for.",
    "tool_search": "Finds the connector tool a job needs and adds it to the list.",
    "system_state": "Reads this machine's own state: models, and this chat's tokens and cost.",
    "history_read": "Reads what the assistant did on given days: counts, tool names, outcomes.",
    "save_report": "Saves an HTML page it wrote as a report you open from the chat.",
    "spawn": "Starts one task in the background; its report comes back to this chat.",
    "heavy": "Puts your question to several read-only helpers at once, then weighs their reports.",
    "join": "Waits for the background tasks this answer started and reads their reports.",
    "write_file": "Asks to write a file, which this room no longer offers a model.",
    # --- the other spellings of a shell -------------------------------------------------
    # Never granted; named so a refusal naming one has a sentence beside it.
    "sh": "Asks for a shell command, which nothing on this machine runs.",
    "shell": "Asks for a shell command, which nothing on this machine runs.",
    # --- over a server ------------------------------------------------------------------
}

#: The same vocabulary in the past tense, for the per-turn disclosure. Keyed identically to `WORDS` and pinned
#: equal, so a tool cannot ship with a description and no disclosure line.
DID: dict[str, str] = {
    "memory_search": "searched your memory",
    "memory_read": "read a memory file",
    "memory_write": "kept a claim in today's note",
    "recall_output": "brought back a set-aside result",
    "memory_edit_head": "changed one line of your curated memory or your persona file",
    "delete_note": "removed a note from your memory",
    "move_note": "moved a note in your memory",
    # write_file is no longer offered to a model: vocabulary for existing rows only.
    "write_file": "wrote a working file",
    "bash": "ran a shell command",
    "sh": "asked for a shell command",
    "shell": "asked for a shell command",
    "system_state": "checked this machine's own state",
    "history_read": "read its own history",
    "save_report": "saved an HTML report in this chat",
    "create_standing_task": "wrote a standing task, switched off",
    "load_skill": "read one of your skills",
    "tool_search": "looked for a connector's tools",
    "spawn": "started a background task",
    "heavy": "put the question to several helpers",
    "join": "waited for its background tasks",
    "cve_lookup": "asked the CVE feed",
    "web_fetch": "read a web page",
    "web_search": "searched the web",
    "fetch_source": "downloaded code or a package",
    "Read": "read a file",
    "Glob": "looked for files by name",
    "Grep": "searched inside files",
    "Bash": "asked for a shell command",
    "Write": "wrote a file",
    "Edit": "edited a file",
    "NotebookEdit": "edited a notebook",
    "WebSearch": "searched the web",
    "WebFetch": "fetched a page",
    "TodoWrite": "kept its working list",
    "Task": "ran a sub-task",
    "Agent": "ran a sub-agent",
    "ToolSearch": "looked up a tool",
    "Skill": "used a skill",
}
