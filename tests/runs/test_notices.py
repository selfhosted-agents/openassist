"""A plugin tool that failed on a sign-in or a folder is said by the platform: the reason names it, a surface draws the notice, and the model is handed one fixed sentence."""

from __future__ import annotations

import pytest

from core.agent.loop.frames import span_frame
from core.runs import notices
from core.runs.record import TOOL_FAILURES
from core.tools import folders
from core.types import Event

GITHUB = "mcp__github__search_pull_requests"
FILES = "mcp__filesystem__list_directory"


ROOTS = ("/mnt/receipts", "/mnt/notes")


@pytest.mark.parametrize(("tool", "text", "reason"), [
    (GITHUB, "search_pull_requests reported a failure: failed to search: GET [link removed]: 401 Bad credentials []", notices.CREDENTIAL_REFUSED),
    (GITHUB, "github: its sign-in is no longer good (its proxy refused the token), so its room was stopped.", notices.CREDENTIAL_REFUSED),
    ("mcp__google-workspace__get_events", "google-workspace: its room could not be started: the vault refused: secret google is not held", notices.CREDENTIAL_MISSING),
    (FILES, "Error: ENOENT: no such file or directory, scandir '/mnt/receipts'", notices.FOLDER_MISSING),
    (FILES, "Directory does not exist: /mnt/receipts/", notices.FOLDER_MISSING),
    (FILES, "Error: ENOENT: no such file or directory, open '/mnt/notes/meeting-notes-2027.md'", None),    # a file under a granted folder: the folder is fine
    (FILES, "Error: ENOENT: no such file or directory, scandir '/mnt/notes/2027'", None),
    (FILES, "Error: ENOENT: no such file or directory, scandir '/mnt/elsewhere'", None),                  # not a folder the owner gave: the model is told as it is
    (FILES, "The directory does not exist", None),                                                       # no path to say which
    (FILES, "Access denied - path outside allowed directories: /Users/x/Documents not in /mnt/notes", notices.FOLDER_NOT_ALLOWED),
    (FILES, "the receipts are stored in a directory that is not within the allowed paths", notices.FOLDER_NOT_ALLOWED),
    (FILES, "the call took too long", None),
    (FILES, "list_directory answered 70 KiB, over the 64 KiB a space keeps", None),
    ("memory_read", "ENOENT: no such file or directory", None),                       # a built-in tool is the loop's own sentence already
    ("bash", "401 Unauthorized", None),
])
def test_a_failure_sentence_is_named_by_its_cause_or_not_at_all(tool, text, reason):
    assert notices.classify(tool, text, lambda: ROOTS) == reason


def test_a_missing_path_is_a_missing_folder_only_where_the_plugin_has_been_given_that_folder():
    said = "Error: ENOENT: no such file or directory, scandir '/mnt/receipts'"
    assert notices.classify(FILES, said) is None, "no folders known: no notice"
    assert notices.classify(FILES, said, lambda: ("/mnt/receipts",)) == notices.FOLDER_MISSING
    assert notices.classify(FILES, said, lambda: ("/mnt/receipts/",)) == notices.FOLDER_MISSING
    asked = []
    assert notices.classify(FILES, "the call took too long", lambda: asked.append(1) or ROOTS) is None and asked == [], "the folders are asked of a missing path only"


@pytest.mark.parametrize(("tool", "text", "hint"), [
    (FILES, "Error: ENOENT: no such file or directory, open '/mnt/notes/meeting-notes-2027.md'", True),
    (FILES, "The directory does not exist", True),
    (FILES, "Error: ENOENT: no such file or directory, scandir '/mnt/receipts'", True),
    (FILES, "the call took too long", False),
    (GITHUB, "401 Bad credentials", False),
    ("bash", "ENOENT: no such file or directory", False),
])
def test_a_failure_that_names_a_missing_path_carries_a_way_on_for_the_model(tool, text, hint):
    said = notices.hint_for(tool, text)
    assert bool(said) is hint
    assert not said or ("list the folder" in said.lower() and "nearest" in said and "different file" in said and "already" not in said)


def test_a_ref_from_an_older_page_tells_the_model_to_take_a_fresh_snapshot():
    """A past defect: after navigate_back the model clicked `e55` from the page before and spent an approved card on it."""
    said = notices.hint_for("mcp__browser__browser_click", "### Error\nError: Ref e55 not found in the current page snapshot. Try capturing new snapshot.")
    assert "browser_snapshot" in said and "list the folder" not in said.lower()
    assert notices.hint_for("bash", "Ref e55 not found") == ""
    assert "browser_snapshot" not in notices.hint_for("mcp__github__get_file_contents", "Ref main not found"), "a git ref is no page ref"


def test_a_sign_in_fix_lands_on_the_plugins_sign_in_and_a_folder_fix_on_its_folders():
    signin = notices.notice_of("mcp__google-workspace__search_gmail_messages", notices.CREDENTIAL_MISSING)
    assert signin["fix"] == {"label": "Sign in", "href": "/plugins/google-workspace#plugin-sign-in"}
    for reason in (notices.FOLDER_MISSING, notices.FOLDER_NOT_ALLOWED):
        assert notices.notice_of(FILES, reason)["fix"]["href"] == "/plugins/filesystem?pick=folder#plugin-files"
    assert notices.notice_of(FILES, notices.FOLDER_NOT_GIVEN)["fix"]["href"] == "/plugins/filesystem?pick=folder#plugin-files"


def test_every_reason_is_a_word_the_ledger_of_failures_keeps():
    assert set(notices.REASONS) <= set(TOOL_FAILURES)


def test_a_notice_says_what_failed_and_where_the_fix_is_without_the_plugins_own_words():
    n = notices.notice_of(GITHUB, notices.CREDENTIAL_REFUSED)
    assert n == {"kind": "credential", "code": "credential_refused", "plugin": "github", "tool": "search_pull_requests",
                 "what": "github rejected its key or sign-in: it may have expired or been taken back, so this could not run.",
                 "fix": {"label": "Replace", "href": "/vault?replace=github"}}
    folder = notices.notice_of(FILES, notices.FOLDER_NOT_ALLOWED)
    assert folder["kind"] == "folder" and folder["fix"] == {"label": "Choose folders", "href": "/plugins/filesystem?pick=folder#plugin-files"}
    assert notices.notice_of(FILES, "exception") is None and notices.notice_of("bash", notices.FOLDER_MISSING) is None and notices.notice_of(FILES, None) is None


def test_the_model_is_handed_the_platforms_sentence_and_asked_not_to_explain_it():
    told = notices.for_the_model(notices.notice_of(FILES, notices.FOLDER_MISSING))
    assert "could not run" in told and "Do not explain this error" in told and "ENOENT" not in told


def test_the_live_span_carries_the_notice_beside_the_reason():
    event = Event(trace_id="t", span_id="s", kind="tool_call", tool=GITHUB, status="error", allowed=1, says="401 Bad credentials", reason=notices.CREDENTIAL_REFUSED)
    frame = span_frame(event)
    assert frame["reason"] == "credential_refused" and frame["notice"]["fix"]["href"] == "/vault?replace=github"
    plain = span_frame(Event(trace_id="t", span_id="s", kind="tool_call", tool=GITHUB, status="error", allowed=1, says="boom", reason="exception"))
    assert "notice" not in plain


def test_a_reopened_trace_carries_the_same_notice_on_the_step(tmp_path):
    from core.db.events import SqliteEventSink
    from core.views.reads.trace import steps_of
    from tests.doubles import fresh_db

    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'look', 'work', 'cheap', 'x', 1, 'ok')")
    sink = SqliteEventSink(conn)
    sink.emit(Event(trace_id="t", span_id="a", kind="tool_call", tool=FILES, ns="work", ts=2, allowed=1, status="error", says="ENOENT: no such file or directory",
                    reason=notices.FOLDER_MISSING))
    sink.emit(Event(trace_id="t", span_id="b", kind="tool_call", tool=FILES, ns="work", ts=3, allowed=1, status="error", says="boom", reason="exception"))
    steps = {s["span_id"]: s for s in steps_of(conn, "t")["steps"] if s.get("kind") == "tool_call"}
    assert steps["a"]["reason"] == "folder_missing" and steps["a"]["notice"]["fix"] == {"label": "Choose a folder", "href": "/plugins/filesystem?pick=folder#plugin-files"}
    assert "notice" not in steps["b"]


def test_a_folder_given_under_another_name_is_no_notice_and_the_model_is_told_where_it_is():
    """The model asked for `~/Downloads`, the server answered "/Downloads not in /mnt"."""
    said = "list_directory reported a failure: Error: Access denied - path outside allowed directories: /Downloads not in /mnt"
    roots = ("/mnt/downloads", "/mnt/notes")
    assert notices.classify(FILES, said, lambda: roots) is None
    assert notices.granted_at(FILES, said, lambda: roots) == "/mnt/downloads"
    assert notices.FOLDER_ELSEWHERE in TOOL_FAILURES and notices.FOLDER_ELSEWHERE not in notices.REASONS
    assert notices.notice_of(FILES, notices.FOLDER_ELSEWHERE) is None
    told = notices.elsewhere_hint("/mnt/downloads")
    assert "/mnt/downloads" in told and "again" in told
    # A folder the owner did not give stays the notice it was.
    assert notices.classify(FILES, said, lambda: ("/mnt/notes",)) == notices.FOLDER_NOT_ALLOWED
    assert notices.granted_at(FILES, said, lambda: ("/mnt/notes",)) == ""
    assert notices.granted_at("bash", said, lambda: roots) == "", "a built-in tool's failure is the loop's own sentence"


@pytest.mark.parametrize(("arguments", "bare"), [
    ({"path": "todo.txt", "content": "x"}, True), ({"path": "Projects/todo.txt"}, True), ({"path": "./todo.txt"}, True), ({"path": "."}, True),
    ({"paths": ["a.txt", "b/c.txt"]}, True), ({"source": "a.txt", "destination": "b.txt"}, True),
    ({"path": "/Users/example/elsewhere/todo.txt"}, False), ({"path": "~/todo.txt"}, False), ({"path": "$HOME/todo.txt"}, False),
    ({"source": "a.txt", "destination": "/tmp/b.txt"}, False), ({"paths": ["a.txt", "/tmp/b.txt"]}, False),
    ({"content": "hello.txt"}, False), ({"path": ""}, False), ({}, False), ("todo.txt", False),
])
def test_a_call_names_only_bare_paths_when_every_path_it_names_has_no_folder_in_front(arguments, bare):
    """The owner is shown "Choose folders" only for an absolute path outside every folder given; `content` is the model's words, never a path."""
    assert folders.only_bare(arguments) is bare


def test_a_name_with_no_folder_in_front_is_told_where_to_call_again_and_never_asks_the_owner_to_add_a_folder():
    said = "write_file reported a failure: Error: Access denied - path outside allowed directories: /app/todo.txt not in /mnt/projects"
    roots = ("/mnt/projects", "/mnt/docs")
    assert notices.classify(FILES, said, lambda: roots) == notices.FOLDER_NOT_ALLOWED, "the words alone cannot tell it from a folder the owner left out: the call's own arguments do"
    told = notices.bare_hint(roots)
    assert "/mnt/docs" in told and "/mnt/projects" in told and "full path" in told and "do not ask the user to add a folder" in told
    many = notices.bare_hint([f"/mnt/f{n}" for n in range(9)])
    assert many.count("/mnt/f") == notices.HINT_ROOTS and "and 5 more" in many, "a long list of folders is counted, not said"
    assert notices.FOLDER_ELSEWHERE in TOOL_FAILURES and notices.notice_of(FILES, notices.FOLDER_ELSEWHERE) is None, "the row's reason draws no notice"


def test_a_notice_told_to_the_owner_is_in_the_bell_once_a_day_with_where_to_look(tmp_path):
    from core.views.surfaces.activity.operations import _failed
    from tests.doubles import fresh_db

    conn = fresh_db(tmp_path / "t.db")
    assert notices.tell_owner(conn, "job:topics", "topics (scheduled job)", "the model it runs on did not answer", where="/tasks")
    assert not notices.tell_owner(conn, "job:topics", "topics (scheduled job)", "again", where="/tasks"), "one notice per key per day"
    assert notices.tell_owner(conn, "job:curate", "curate (scheduled job)", "its answer was not usable", where="/tasks")

    shown = {item.title: item for item in _failed(conn)}
    assert set(shown) == {"topics (scheduled job) — failed", "curate (scheduled job) — failed"}, shown
    told = shown["topics (scheduled job) — failed"]
    assert "did not answer" in told.detail and told.href == "/tasks" and told.next.label == "Dismiss"
