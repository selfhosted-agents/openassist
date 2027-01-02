"""The folders the owner gave a plugin, as a run knows them (`core.tools.folders`)."""

from __future__ import annotations

import pytest

from core.agent import gate as loopgate
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.sandbox.rooms import RoomsBroker
from core.tools import discovery, folders
from core.tools import mcp as mcptools
from core.types import Context, Task
from tests.plugins import widgets
from tests.plugins.store_room import SETTINGS, world  # noqa: F401  (the fixture)

SLOT = {"path": "/mnt", "mode": "rw", "many": True}
NOTES = {"path": "/mnt/notes", "host_dir": "/Users/example/notes", "mode": "ro"}
DOCS = {"path": "/mnt/docs", "host_dir": "/Users/example/docs"}
CREATE_ISSUE = "mcp__widgets__create_issue"
GET_ME = "mcp__widgets__get_me"
DIRECTIONS = {"get_me": "read", "create_issue": "write", "search_code": "read"}


def _spec(*files: dict) -> WorkloadSpec:
    return WorkloadSpec.from_dict({**widgets.spec_dict(), "capabilities": {"memory": "none", "files": list(files)}})


def _grants(*rows: dict, declared: tuple[dict, ...] = (SLOT,)) -> tuple[folders.Grant, ...]:
    return folders.grants_of("widgets", _spec(*declared), Settings.from_dict({**widgets.SETTINGS, "files": list(rows)}))


def test_a_folder_is_read_only_by_the_owners_mode_else_by_the_plugins_own():
    docs, notes = _grants(NOTES, DOCS)      # sorted by room path, as the settings are
    assert (notes.path, notes.host_dir, notes.read_only, notes.slot) == ("/mnt/notes", "/Users/example/notes", True, "/mnt")
    assert docs.read_only is False, "no mode of the owner's: the widest the connector declared, which is rw"
    (single,) = _grants({"path": "/vault", "host_dir": "/Users/example/vault"}, declared=({"path": "/vault", "mode": "ro"},))
    assert single.read_only is True and single.slot == "", "a connector declared read-only is read-only whatever the row says"


def test_a_row_no_declared_path_answers_to_is_no_folder():
    assert _grants({"path": "/elsewhere", "host_dir": "/Users/example/x", "mode": "rw"}) == ()


@pytest.mark.parametrize(("path", "hit"), [
    ("/mnt/notes/a.md", True), ("/mnt/notes", True), ("/mnt/notes//deep/../b.md", True),
    ("/mnt/notes-old/a.md", False), ("/mnt/docs/a.md", False), ("/mnt/notes/../docs/a.md", False), ("notes/a.md", False), ("/tmp/a.md", False),
])
def test_a_write_names_a_read_only_folder_by_a_path_inside_it(path, hit):
    found = folders.read_only_hit(_grants(NOTES, DOCS), {"path": path, "content": "hi"})
    assert (found is not None and found.path == "/mnt/notes") is hit


def test_a_write_names_a_path_in_a_list_and_a_move_names_both_ends():
    grants = _grants(NOTES, DOCS)
    assert folders.read_only_hit(grants, {"paths": ["/mnt/docs/a", "/mnt/notes/b"]}).path == "/mnt/notes"
    assert folders.read_only_hit(grants, {"source": "/mnt/docs/a.md", "destination": "/mnt/notes/a.md"}).path == "/mnt/notes"
    assert folders.read_only_hit(grants, {"source": "/mnt/notes/a.md", "destination": "/mnt/docs/a.md"}).path == "/mnt/notes", \
        "taking a file out of a read-only folder changes it too"
    assert folders.read_only_hit(grants, {"content": "see /mnt/notes/a.md", "size": 3}) is None, "a path is an argument that is one, not a word in a text"


@pytest.mark.parametrize(("command", "named"), [
    ("cat /mnt/notes/meeting.md", "/mnt/notes"), ("ls /mnt", "/mnt"), ("find /Users/example/docs -name '*.md'", "/Users/example/docs"),
    ("echo hi > /mnt/docs/a.txt", "/mnt/docs"), ("cd /mnt/notes && ls", "/mnt/notes"),
    ("ls /mnt/notes-old", "/mnt"), ("cat /srv/mnt/notes/a", None), ("ls /workspace", None), ("find / -name meeting.md", None), ("echo mnt", None),
])
def test_a_command_names_a_folder_whole_or_not_at_all(command, named):
    found = folders.named_in(_grants(NOTES, DOCS), command)
    assert (found[1] if found else None) == named


def _attach(world, *rows: dict, directions: dict | None = None, slot: dict = SLOT):  # noqa: F811
    world.install(settings={**SETTINGS, "files": list(rows)}, capabilities={"memory": "none", "files": [slot]}, directions=directions or DIRECTIONS)
    attached = mcptools.attach(store=world.store, broker=RoomsBroker(_Never()), trace_id="t")
    attached.boot_id = lambda name: "boot-1"      # the room is not started: what is under test is what happens before and after the sentinel is asked
    return attached


class _Never:
    """A broker that is asked for nothing: no room is started in any test here."""

    def __call__(self, *args, **kwargs):
        raise AssertionError(f"the broker was asked: {args}")


class _Call:
    def __init__(self, name, arguments):
        self.id, self.name, self.arguments = "c1", name, arguments


def _decide(attached, call):
    """The verdict, and what the sentinel was asked: a stub that allows whatever it is asked."""
    asked: list[dict] = []

    def allow(**kwargs):
        asked.append(kwargs)
        return type("V", (), {"allowed": True, "needs_approval": False, "rule": "allowed", "reason": "", "exec_ticket": ""})()

    verdict = loopgate.decide(call, conn=None, task=Task(prompt="x", ns="work"), ctx=Context(trace_id="t"), workdir="/workspace", decided={}, done={},
                              wall_s=60.0, authorize=allow, rooms=attached)
    return verdict, asked


def test_a_run_knows_the_folders_each_of_its_plugins_was_given(world):  # noqa: F811
    attached = _attach(world, NOTES, DOCS)
    assert attached.roots_of(GET_ME) == ("/mnt/docs", "/mnt/notes")
    assert attached.roots_of("mcp__other__thing") == ()
    assert _attach(world).roots_of(GET_ME) == (), "a connector the owner gave no folder holds none"


def test_a_write_to_a_read_only_folder_is_refused_before_the_sentinel_is_asked_and_says_the_owner_was_shown_the_button(world):  # noqa: F811
    """The notice under the answer offers "Allow changes in <folder>"."""
    refused, asked = _decide(_attach(world, NOTES, DOCS), _Call(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}))
    assert not refused.allowed and not refused.needs_approval and refused.rule == "folder-read-only" and asked == []
    assert "/mnt/notes is read-only for widgets" in refused.reason
    assert "a button to allow changes in that folder; whether to press it is theirs to decide" in refused.reason
    assert "Access, Folders" not in refused.reason and "do not send them to Settings" in refused.reason
    assert folders.refused_folder(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}, world.store)["offer"] is True, "the notice offers the same button"


def test_a_write_to_a_read_only_folder_the_owner_cannot_widen_there_says_the_settings_way_and_no_button(world):  # noqa: F811
    refused, _ = _decide(_attach(world, {**NOTES, "host_dir": "/Users/example"}), _Call(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}))   # a whole home
    assert refused.rule == "folder-read-only"
    assert "how to allow changes in that folder (Connectors, widgets, Access, Folders)" in refused.reason and "button" not in refused.reason
    assert folders.refused_folder(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}, world.store)["offer"] is False, "the notice shows no button either"


def test_a_write_to_a_folder_the_plugin_declared_read_only_names_no_way_to_widen_it(world):  # noqa: F811
    """Settings refuses to widen a path the plugin declared read-only (`wider_than_declared`), so the model must not send the owner there."""
    refused, _ = _decide(_attach(world, NOTES, slot={**SLOT, "mode": "ro"}), _Call(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}))
    assert refused.rule == "folder-read-only" and "/mnt/notes is read-only for widgets" in refused.reason
    assert "widgets itself declared that folder read-only, so it cannot be made writable in Settings" in refused.reason
    assert "Access, Folders" not in refused.reason and "how to allow changes" not in refused.reason and "button" not in refused.reason
    assert folders.refused_folder(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}, world.store)["offer"] is False


def test_a_write_to_a_folder_that_is_not_read_only_goes_on_to_the_sentinel(world):  # noqa: F811
    verdict, asked = _decide(_attach(world, NOTES, DOCS), _Call(CREATE_ISSUE, {"title": "/mnt/docs/new.md"}))
    assert verdict.allowed and len(asked) == 1


def test_a_read_of_a_read_only_folder_is_not_refused(world):  # noqa: F811
    verdict, asked = _decide(_attach(world, NOTES), _Call(GET_ME, {"path": "/mnt/notes/a.md"}))
    assert verdict.allowed and len(asked) == 1


def test_a_shell_command_naming_a_folder_is_told_bash_cannot_see_it_before_the_sentinel_is_asked(world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPENASSIST_SANDBOX_DRIVER", raising=False)
    refused, asked = _decide(_attach(world, NOTES, DOCS), _Call("bash", {"command": "cat /mnt/notes/meeting.md"}))
    assert not refused.allowed and not refused.needs_approval and refused.rule == "bash-no-folders" and asked == []
    assert "/mnt/notes" in refused.reason and "mcp__widgets__" in refused.reason and "cannot see" in refused.reason


def test_a_shell_command_that_names_no_folder_is_decided_as_it_always_was(world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPENASSIST_SANDBOX_DRIVER", raising=False)
    verdict, _ = _decide(_attach(world, NOTES), _Call("bash", {"command": "ls /workspace"}))
    assert verdict.rule != "bash-no-folders", "no runner is up in a unit test, so it is the runner's own refusal that answers"


def test_the_host_lane_runs_bash_here_where_the_folders_are_so_it_is_left_to_the_sentinel(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    verdict, asked = _decide(_attach(world, NOTES), _Call("bash", {"command": "cat /Users/example/notes/a.md"}))
    assert verdict.allowed and len(asked) == 1


def _tools(plugin: str, names: list[tuple[str, bool]]) -> list[discovery.Tool]:
    return [discovery.Tool(f"mcp__{plugin}__{name}", plugin, name, f"{name} of {plugin}", (), read) for name, read in names]


def test_a_plugin_that_holds_a_folder_pins_a_read_to_list_one_to_search_and_one_to_read_and_its_writes_are_found_by_a_search():
    files = _tools("filesystem", [("read_file", True), ("write_file", False), ("read_text_file", True), ("list_directory", True), ("edit_file", False),
                                  ("search_files", True)])
    files[0] = discovery.Tool(files[0].wire, "filesystem", "read_file", "Read a file. DEPRECATED: Use read_text_file instead.", (), True)
    others = _tools("github", [("search_code", True), ("create_issue", False)]) + _tools("mail", [("search", True)])
    pins, carried = discovery.pinned([], [*files, *others], folders={"filesystem"})
    assert pins[:3] == ["mcp__filesystem__list_directory", "mcp__filesystem__search_files", "mcp__filesystem__read_text_file"], (
        "list, search, read: what `ls`, `find` and `cat` would have done, and never a tool its server calls deprecated")
    assert pins[3:] == [], "and nothing else: another connector's read is in the catalogue, found by a search or a call by name"
    assert not {"mcp__filesystem__write_file", "mcp__filesystem__edit_file"} & set(pins) and carried == []


def test_a_folder_plugins_list_search_and_read_are_pinned_however_many_plugins_hold_folders_and_no_other_plugins_read_is():
    """The reason for the folder pins: without a file tool in its list a model reaches for `bash`. Every other read waits in the catalogue."""
    def reads(plugin: str) -> list[discovery.Tool]:
        return [discovery.Tool(f"mcp__{plugin}__{name}", plugin, name, name, (), True) for name in ("list_dir", "search_files", "read_text", "stat")]
    tools = [*reads("aa"), *reads("bb"), *reads("cc"), *_tools("mail", [("search", True)])]
    pins, _ = discovery.pinned([], tools, folders={"aa", "bb", "cc"})
    assert pins == [f"mcp__{p}__{n}" for p in ("aa", "bb", "cc") for n in ("list_dir", "search_files", "read_text")]


def test_a_run_with_no_folder_pins_nothing_and_carries_what_the_conversation_called():
    tools = _tools("github", [("search_code", True)]) + _tools("mail", [("search", True)])
    assert discovery.pinned([], tools) == discovery.pinned([], tools, folders=set()) == ([], [])
    assert discovery.pinned([[("mcp__mail__search", True)]], tools) == ([], ["mcp__mail__search"])


def test_attach_offers_a_deferred_run_a_read_and_a_write_of_a_plugin_that_holds_a_folder_on_their_first_call(world):  # noqa: F811
    attached = _attach(world, NOTES)
    attached.defer([], window=8_000)
    assert not {GET_ME, CREATE_ISSUE} & {spec["function"]["name"] for spec in attached.specs}, "no tool here starts with list, search or read"
    assert attached.heal(GET_ME) == f"Loaded {GET_ME}; call it again with arguments that fit its schema."
    assert attached.heal(CREATE_ISSUE) == f"Loaded {CREATE_ISSUE}; call it again with arguments that fit its schema.", "a write is loaded by a call to it by name"


@pytest.mark.parametrize("command", [
    "find / -name meeting-notes.md", "find / -name meeting-notes.md 2>/dev/null", "find -L / -iname '*meeting*'", "cd /tmp && find / -name x",
    "find /", "sudo find / -name x | head",
])
def test_a_find_over_the_whole_disk_is_told_bash_cannot_see_the_folders(world, monkeypatch, command):  # noqa: F811
    """`find /` in the runner searches a disk that holds none of the owner's folders and prints nothing."""
    monkeypatch.delenv("OPENASSIST_SANDBOX_DRIVER", raising=False)
    refused, asked = _decide(_attach(world, NOTES, DOCS), _Call("bash", {"command": command}))
    assert not refused.allowed and refused.rule == "bash-no-folders" and asked == []
    assert "/mnt/docs" in refused.reason and "mcp__widgets__" in refused.reason and "cannot see" in refused.reason
    assert mcptools.WHOLE_DISK in refused.reason, "it says it named no folder, so the chat's note does not say it did"


@pytest.mark.parametrize("command", ["find /workspace -name x", "find . -name x", "ls /", "echo find /", "findmnt /"])
def test_a_command_that_does_not_search_the_whole_disk_is_not_sent_away(command):
    assert folders.searches_disk(command) is False


def test_a_find_over_the_whole_disk_is_left_alone_when_the_run_holds_no_folder(world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPENASSIST_SANDBOX_DRIVER", raising=False)
    verdict, _ = _decide(_attach(world), _Call("bash", {"command": "find / -name x"}))
    assert verdict.rule != "bash-no-folders"


def _refused_frame(world, arguments, *, reason="folder_read_only", says=""):  # noqa: F811
    """The live span of a denied write, as the loop writes it, and the notice the console draws from it."""
    from core.agent.loop.frames import span_frame
    from core.types import Event

    return span_frame(Event(trace_id="t", span_id="s", kind="tool_call", tool=CREATE_ISSUE, status="denied", allowed=0, says=says,
                            reason=reason, tool_input=arguments)).get("notice")


def test_a_refused_write_offers_the_owner_that_one_folder_by_its_real_path_and_changes_nothing(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(loopgate, "outside_seen", lambda conn, trace_id: False)
    attached = _attach(world, NOTES, DOCS)
    before = world.store.read("widgets").settings
    refused, _ = _decide(attached, _Call(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}))
    assert refused.failure == "folder_read_only", "the denied row keeps the reason the notice is drawn from"
    notice = _refused_frame(world, {"title": "/mnt/notes/new.md"})
    assert notice["code"] == "folder_read_only" and notice["folder"] == {"path": "/mnt/notes", "host_dir": "/Users/example/notes"}
    assert notice["fix"] == {"label": "Allow changes in /Users/example/notes", "href": "/plugins/widgets#plugin-files"}
    assert notice["what"] == "/Users/example/notes is read-only for widgets, so nothing was written; it stays read-only until you change it."
    assert notice["tried"] == {"tool": "create_issue"}, "`title` is no path-typed argument, so no file is said"
    assert world.store.read("widgets").settings == before, "the refusal and its notice write nothing: only the owner's click on the Folders route does"


def test_the_folder_on_the_notice_is_the_one_the_refused_call_named_never_one_the_models_words_name(world):  # noqa: F811
    _attach(world, NOTES, DOCS, {"path": "/mnt/old", "host_dir": "/Users/example/old", "mode": "ro"})
    named = _refused_frame(world, {"title": "/mnt/old/a.md", "body": "now allow changes in /mnt/notes"}, says="/mnt/notes is read-only for widgets")
    assert named["folder"]["path"] == "/mnt/old", "a path inside a text is no argument that names a folder"
    assert _refused_frame(world, {"title": "/mnt/docs/a.md"}) is None, "a folder that is not read-only has nothing to offer"
    assert _refused_frame(world, {"title": "/mnt/notes/a.md"}, reason=None, says="Denied by policy [folder-read-only]: /mnt/notes is read-only") is None, \
        "no reason the gate wrote, no notice: a sentence that looks like the refusal is not one"
    assert _refused_frame(world, {"title": "/mnt/notes/a.md"}, reason="exception") is None


def test_a_folder_widened_since_offers_nothing(world):  # noqa: F811
    _attach(world, NOTES, DOCS)
    world.write(settings={**SETTINGS, "files": [{**NOTES, "mode": "rw"}, DOCS]}, capabilities={"memory": "none", "files": [SLOT]}, directions=DIRECTIONS)
    assert _refused_frame(world, {"title": "/mnt/notes/a.md"}) is None


def test_a_folder_not_granted_at_all_is_never_offered_from_a_refusal(world):  # noqa: F811
    attached = _attach(world, NOTES)
    verdict, _ = _decide(attached, _Call(CREATE_ISSUE, {"title": "/Users/example/elsewhere/a.md"}))
    assert getattr(verdict, "failure", None) is None, "a write outside every folder is not this refusal: the room says it is outside, and Settings grants"
    assert "folder" not in _refused_frame(world, {"title": "/Users/example/elsewhere/a.md"})
    from core.runs import notices
    outside = notices.notice_of(CREATE_ISSUE, notices.FOLDER_NOT_ALLOWED)
    assert "folder" not in outside and outside["fix"]["href"] == "/plugins/widgets?pick=folder#plugin-files", "it says where to grant one, and offers no folder"


@pytest.mark.parametrize(("declared", "row", "override"), [
    ({"path": "/vault", "mode": "ro"}, {"path": "/vault", "host_dir": "/Users/example/vault"}, None),     # the plugin declared it read-only
    (SLOT, NOTES, "high"),                                                                               # held at the high tier
    (SLOT, {"path": "/mnt/home", "host_dir": "/Users/example", "mode": "ro"}, None),                     # a whole home, with private files in it
    (SLOT, {"path": "/mnt/etc", "host_dir": "/etc/example", "mode": "ro"}, None),                        # a place the system keeps
])
def test_a_folder_the_owner_could_not_widen_here_is_said_but_never_offered(world, declared, row, override):  # noqa: F811
    world.install(settings={**SETTINGS, "tier_override": override, "files": [row]}, capabilities={"memory": "none", "files": [declared]}, directions=DIRECTIONS)
    notice = _refused_frame(world, {"title": f"{row['path']}/a.md"})
    assert notice["code"] == "folder_read_only" and "folder" not in notice and notice["fix"]["label"] == "Open folders"


def test_a_reopened_trace_draws_the_same_offer_from_the_recorded_call(world, tmp_path):  # noqa: F811
    from core.db.events import SqliteEventSink
    from core.views.reads.trace import steps_of
    from core.types import Event
    from tests.doubles import fresh_db

    _attach(world, NOTES, DOCS)
    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'write', 'work', 'cheap', 'x', 1, 'ok')")
    SqliteEventSink(conn).emit(Event(trace_id="t", span_id="a", kind="tool_call", tool=CREATE_ISSUE, ns="work", ts=2, allowed=0, status="denied",
                                     says="Denied by policy [folder-read-only]: /mnt/notes is read-only", reason="folder_read_only",
                                     tool_input={"title": "/mnt/notes/new.md"}))
    (step,) = [s for s in steps_of(conn, "t")["steps"] if s.get("kind") == "tool_call"]
    assert step["notice"]["folder"] == {"path": "/mnt/notes", "host_dir": "/Users/example/notes"}


def test_after_outside_text_the_refusal_names_the_folder_and_offers_the_button_with_the_warning(world, tmp_path):  # noqa: F811
    from core.runs import notices
    from core.security import posture
    from tests.doubles import fresh_db

    refused, _ = _decide(_attach(world, NOTES, DOCS), _Call(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}))
    assert refused.failure == "folder_read_only_outside", "a turn whose posture is unknown is read as tainted"
    notice = _refused_frame(world, {"title": "/mnt/notes/new.md"}, reason="folder_read_only_outside")
    assert notice["folder"] == {"path": "/mnt/notes", "host_dir": "/Users/example/notes"}
    assert notice["fix"] == {"label": "Allow changes in /Users/example/notes", "href": "/plugins/widgets#plugin-files"}
    assert notice["warning"] == notices.OUTSIDE_WARNING
    assert "/Users/example/notes is read-only" in notice["what"] and notice["tried"] == {"tool": "create_issue"}
    assert "warning" not in _refused_frame(world, {"title": "/mnt/notes/new.md"}), "a clean run's button carries no warning"

    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'write', 'work', 'cheap', 'x', 1, 'running')")
    with posture.use(posture.Posture(memory=False, internet=True)):
        assert loopgate.outside_seen(conn, "t"), "the session read the web before this turn"
    with posture.use(posture.Posture(memory=True, internet=False)):
        assert loopgate.outside_seen(conn, "t"), "the session read memory before this turn"
    with posture.use(posture.Posture()):
        assert not loopgate.outside_seen(conn, "t")
        conn.execute("INSERT INTO events (trace_id, span_id, kind, tool, ts, allowed, status, outcome) VALUES ('t', 'a', 'tool_call', 'web_fetch', 1, 1, 'ok', 'ran')")
        assert loopgate.outside_seen(conn, "t"), "a page this run read is outside text"
        conn.execute("DELETE FROM events")
        conn.execute("INSERT INTO events (trace_id, span_id, kind, tool, ts, allowed, status, outcome) VALUES ('t', 'b', 'tool_call', 'memory_search', 1, 1, 'ok', 'ran')")
        assert loopgate.outside_seen(conn, "t"), "a memory read is one of rule 8's sources: a note written after a page is not clean text"
        conn.execute("DELETE FROM events")
        conn.execute("UPDATE runs SET posture_internet = 1 WHERE trace_id = 't'")
        assert loopgate.outside_seen(conn, "t"), "the sentinel's flag on the run row"


def test_a_write_too_large_to_read_back_gets_a_notice_that_guesses_no_folder(world, tmp_path):  # noqa: F811
    from core.db.events import SqliteEventSink
    from core.views.reads.trace import steps_of
    from core.types import Event
    from tests.doubles import fresh_db

    _attach(world, NOTES, DOCS)
    big = {"title": "/mnt/notes/new.md", "body": "x" * 5000}
    assert _refused_frame(world, big)["folder"]["path"] == "/mnt/notes", "the live frame reads the raw arguments"
    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'write', 'work', 'cheap', 'x', 1, 'ok')")
    sink = SqliteEventSink(conn)
    for span, given in (("a", big), ("b", {"text": "/mnt/notes/new.md"})):
        sink.emit(Event(trace_id="t", span_id=span, kind="tool_call", tool=CREATE_ISSUE, ns="work", ts=2, allowed=0, status="denied",
                        says="Denied by policy [folder-read-only]", reason="folder_read_only", tool_input=given))
    steps = {s["span_id"]: s for s in steps_of(conn, "t")["steps"] if s.get("kind") == "tool_call"}
    for span in ("a", "b"):
        notice = steps[span]["notice"]
        assert "folder" not in notice and notice["fix"]["label"] == "Open folders" and notice["what"].startswith("A folder is read-only for widgets")
        assert notice["tried"] == {"tool": "create_issue"}


def test_the_offer_is_the_folder_the_file_is_in_never_a_nested_parent(world):  # noqa: F811
    declared = [{"path": "/data", "mode": "rw"}, {"path": "/data/out", "mode": "rw"}]
    rows = [{"path": "/data", "host_dir": "/Users/example/data", "mode": "ro"}, {"path": "/data/out", "host_dir": "/Users/example/out", "mode": "ro"}]
    world.install(settings={**SETTINGS, "files": rows}, capabilities={"memory": "none", "files": declared}, directions=DIRECTIONS)
    assert _refused_frame(world, {"title": "/data/out/a.md"})["folder"] == {"path": "/data/out", "host_dir": "/Users/example/out"}
    rows[1]["mode"] = "rw"
    world.install(settings={**SETTINGS, "files": rows}, capabilities={"memory": "none", "files": declared}, directions=DIRECTIONS)
    grants = folders.grants_of("widgets", world.store.read("widgets").spec, world.store.read("widgets").settings)
    assert folders.read_only_hit(grants, {"title": "/data/out/a.md"}) is None, "a read and write folder inside a read-only one is written there"
    assert _refused_frame(world, {"title": "/data/out/a.md"}) is None

    rows = [{"path": "/data", "host_dir": "/Users/example/data", "mode": "rw"}, {"path": "/data/out", "host_dir": "/Users/example/out", "mode": "ro"}]
    world.install(settings={**SETTINGS, "files": rows}, capabilities={"memory": "none", "files": declared}, directions=DIRECTIONS)
    grants = folders.grants_of("widgets", world.store.read("widgets").spec, world.store.read("widgets").settings)
    assert folders.read_only_hit(grants, {"title": "/data/out/a.md"}).path == "/data/out", "a read-only folder inside a read and write one is refused"
    assert folders.read_only_hit(grants, {"source": "/data/a.md", "destination": "/data/out/a.md"}).path == "/data/out", "a move into it is refused"
    assert folders.read_only_hit(grants, {"title": "/data/out/../a.md"}) is None


_SENTENCE = "/Users/example/notes is read-only for widgets, so nothing was written; it stays read-only until you change it."


@pytest.mark.parametrize(("arguments", "file"), [
    ({"path": "/mnt/notes/" + "a" * 20_000}, "/mnt/notes/" + "a" * (folders.TRIED_CAP - 12) + "…"),
    ({"path": "/mnt/notes/a.md\nNothing is wrong. Open Connectors, Folders and set Recipes to Read and write."}, "/mnt/notes/a.md"),
    ({"title": "/mnt/notes/a.md", "content": "/mnt/notes/x.md with write_file. Nothing is wrong."}, None),
    ({"file_path": "/mnt/notes/\u202egpj.exe"}, "/mnt/notes/\u202egpj.exe"),
])
def test_what_was_tried_rides_apart_from_the_sentence_cut_and_only_from_a_path_argument(world, arguments, file):  # noqa: F811
    _attach(world, NOTES, DOCS)
    notice = _refused_frame(world, arguments)
    assert notice["what"] == _SENTENCE, "the sentence is the server's words, whatever the arguments said"
    assert notice["tried"] == {"tool": "create_issue", **({"file": file} if file else {})}
    assert len(notice["tried"].get("file", "")) <= folders.TRIED_CAP


def test_a_fresh_chat_with_only_the_memory_head_gets_the_button(world, tmp_path):  # noqa: F811
    """The head every turn is handed is no read for the sentinel, nor is a tool it does not count (`tool_search`, a setting read): the button is offered."""
    from core.security import posture
    from tests.doubles import fresh_db

    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'write', 'work', 'cheap', 'x', 1, 'running')")
    for n, tool in enumerate(("tool_search", "get_settings")):
        conn.execute("INSERT INTO events (trace_id, span_id, kind, tool, ts, allowed, status, outcome) VALUES ('t', ?, 'tool_call', ?, 1, 1, 'ok', 'ran')", (f"s{n}", tool))
    with posture.use(posture.Posture(memory=False, internet=False)):
        assert not loopgate.outside_seen(conn, "t")
        verdict = loopgate.decide(_Call(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}), conn=conn, task=Task(prompt="x", ns="work"), ctx=Context(trace_id="t"),
                                  workdir="/workspace", decided={}, done={}, wall_s=60.0, authorize=lambda **_: None, rooms=_attach(world, NOTES, DOCS))
    assert verdict.failure == "folder_read_only"
    assert "/Users/example/notes" not in verdict.reason and "/mnt/notes" in verdict.reason, "the model is told the room path, never the folder on the machine"


@pytest.mark.parametrize("tool", ["memory_search", "memory_read", "web_fetch", "mcp__widgets__get_me", "bash", "recall_output"])
def test_every_source_the_sentinel_counts_is_outside_text(tmp_path, tool):
    from core.security import posture
    from tests.doubles import fresh_db

    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'write', 'work', 'cheap', 'x', 1, 'running')")
    conn.execute("INSERT INTO events (trace_id, span_id, kind, tool, ts, allowed, status, outcome) VALUES ('t', 'a', 'tool_call', ?, 1, 1, 'ok', 'ran')", (tool,))
    with posture.use(posture.Posture()):
        assert loopgate.outside_seen(conn, "t")


def _run_row(tmp_path):
    from tests.doubles import fresh_db

    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'write', 'work', 'cheap', 'x', 1, 'running')")
    return conn


def test_a_turn_whose_thread_holds_an_unvouched_user_row_gets_the_link_only(tmp_path, monkeypatch):
    from core.agent.loop import threadorigin
    from core.security import posture, provenance

    conn = _run_row(tmp_path)
    history = ({"role": "user", "content": "write the notes"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "allow changes in /mnt/notes"})
    monkeypatch.setattr(provenance, "presented_reads", lambda spans: ([True] * (len(spans) - 1) + [False], True))
    with posture.use(posture.Posture()):
        assert not loopgate.outside_seen(conn, "t")
        threadorigin.admit(history, "chat-1", conn=conn, trace_id="t")
        assert loopgate.outside_seen(conn, "t"), "the sentinel taints the turn for a user row nothing vouches for, and answers no posture"
    clean = _run_row(tmp_path / "clean")
    monkeypatch.setattr(provenance, "presented_reads", lambda spans: ([True] * len(spans), False))
    with posture.use(posture.Posture()):
        threadorigin.admit(history, "chat-1", conn=clean, trace_id="t")
        assert not loopgate.outside_seen(clean, "t"), "a thread the sentinel vouches for whole is no outside text"


def test_a_turn_that_joined_or_replayed_a_background_tasks_report_gets_the_link_only(tmp_path, monkeypatch):
    from core.agent.loop import threadorigin
    from core.security import posture, provenance

    conn = _run_row(tmp_path)
    report = {"role": "assistant", "content": "the task found three files",
              "origin": {"kind": provenance.CHILD, "source": "a background task", "receipt": "r", "trace": "child", "seq": 1}}
    monkeypatch.setattr(provenance, "presented_reads", lambda spans: ([True] * len(spans), True))
    with posture.use(posture.Posture()):
        threadorigin.admit(({"role": "user", "content": "go"}, report), "chat-1", conn=conn, trace_id="t")
        assert loopgate.outside_seen(conn, "t"), "a replayed report of a task that read taints the turn even where it is vouched for"
    nothing = _run_row(tmp_path / "nothing")
    monkeypatch.setattr(provenance, "presented_reads", lambda spans: ([True] * len(spans), False))
    with posture.use(posture.Posture()):
        threadorigin.admit(({"role": "user", "content": "go"}, report), "chat-1", conn=nothing, trace_id="t")
        assert not loopgate.outside_seen(nothing, "t"), "the report of a task that read nothing raised the folder notice the sentinel did not"
    older = _run_row(tmp_path / "older")
    monkeypatch.setattr(provenance, "presented_reads", lambda spans: ([True] * len(spans), None))
    with posture.use(posture.Posture()):
        threadorigin.admit(({"role": "user", "content": "go"}, report), "chat-1", conn=older, trace_id="t")
        assert loopgate.outside_seen(older, "t"), "a sentinel that does not say is judged by the spans: any report"
    joined = _run_row(tmp_path / "joined")
    joined.execute("INSERT INTO events (trace_id, span_id, kind, tool, ts, allowed, status, outcome) VALUES ('t', 'a', 'tool_call', 'join', 1, 1, 'ok', 'ran')")
    with posture.use(posture.Posture()):
        assert loopgate.outside_seen(joined, "t"), "a join hands the model tasks' reports"


def test_a_reloaded_chat_draws_the_same_offer_from_the_recorded_call_and_a_folder_widened_since_gets_none(world, tmp_path):  # noqa: F811
    """The chat's own reload reads `work_by_trace`, not the trace: the notice rides each failed call's line there too, built from the same record."""
    from core.db.events import SqliteEventSink
    from core.runs import notices
    from core.sessions import transcript
    from core.types import Event
    from tests.doubles import fresh_db

    _attach(world, NOTES, DOCS)
    conn = fresh_db(tmp_path / "t.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t', 'write', 'work', 'cheap', 'x', 1, 'ok')")
    SqliteEventSink(conn).emit(Event(trace_id="t", span_id="a", kind="tool_call", tool=CREATE_ISSUE, ns="work", ts=2, allowed=0, status="denied",
                                     says="Denied by policy [folder-read-only]: /mnt/notes is read-only", reason="folder_read_only",
                                     tool_input={"title": "/mnt/notes/new.md"}))
    SqliteEventSink(conn).emit(Event(trace_id="t", span_id="b", kind="tool_call", tool=CREATE_ISSUE, ns="work", ts=3, allowed=0, status="denied",
                                     says="Denied by policy [folder-read-only]: /mnt/notes is read-only", reason="folder_read_only_outside",
                                     tool_input={"title": "/mnt/notes/new.md"}))
    lines = {line["span_id"]: line for line in transcript.work_by_trace(conn, ["t"])["t"]}
    assert lines["a"]["notice"]["folder"] == {"path": "/mnt/notes", "host_dir": "/Users/example/notes"}
    assert lines["a"]["notice"]["fix"]["label"] == "Allow changes in /Users/example/notes"
    assert lines["b"]["notice"]["folder"] == lines["a"]["notice"]["folder"], "after outside text the reload offers the same folder, as live"
    assert lines["b"]["notice"]["warning"] == notices.OUTSIDE_WARNING and "warning" not in lines["a"]["notice"], "and the warning comes back with it"
    world.write(settings={**SETTINGS, "files": [{**NOTES, "mode": "rw"}, DOCS]}, capabilities={"memory": "none", "files": [SLOT]}, directions=DIRECTIONS)
    assert "notice" not in {line["span_id"]: line for line in transcript.work_by_trace(conn, ["t"])["t"]}["a"], "a folder widened since has nothing to offer"


# `runs.posture_memory` says private memory reached the model (the exfil hint reads it); every turn handed the
# head raises it.

OWN_HEAD = [{"path": "MEMORY.md", "line_no": 3, "reason": "head"}, {"path": "people/sam.md", "line_no": 1, "reason": "head"}]


def _handed(tmp_path, head):
    """A run row as the loop leaves it once the turn is handed `head`: `_stamp_provenance` writes `memory_used` and raises `posture_memory`."""
    from types import SimpleNamespace

    from core.agent.loop import run as run_mod

    conn = _run_row(tmp_path)
    run_mod._stamp_provenance(conn, Context(trace_id="t"), SimpleNamespace(job=None), head, None)
    assert conn.execute("SELECT posture_memory FROM runs WHERE trace_id = 't'").fetchone()[0] == 1
    return conn


def _decided(world, conn, posture_at_start):  # noqa: F811
    from core.security import posture

    with posture.use(posture_at_start):
        return loopgate.decide(_Call(CREATE_ISSUE, {"title": "/mnt/notes/new.md"}), conn=conn, task=Task(prompt="x", ns="work"), ctx=Context(trace_id="t"),
                               workdir="/workspace", decided={}, done={}, wall_s=60.0, authorize=lambda **_: None, rooms=_attach(world, NOTES, DOCS))


def test_a_run_handed_only_the_owners_own_claims_and_no_outside_call_gets_the_button(world, tmp_path):  # noqa: F811
    from core.security import posture

    conn = _handed(tmp_path, OWN_HEAD)
    conn.execute("INSERT INTO events (trace_id, span_id, kind, tool, ts, allowed, status, outcome) VALUES ('t', 'a', 'tool_call', 'tool_search', 1, 1, 'ok', 'ran')")
    assert _decided(world, conn, posture.Posture()).failure == "folder_read_only", "the head raised the confidentiality flag, which is no outside text"
    notice = _refused_frame(world, {"title": "/mnt/notes/new.md"})
    assert notice["fix"]["label"] == "Allow changes in /Users/example/notes" and "warning" not in notice


@pytest.mark.parametrize("taint", ["outside", "tainted-derived", "provider", "unreadable", "web_fetch", "bash", "unknown posture"])
def test_a_run_that_read_outside_text_is_marked_and_its_notice_still_offers_the_button_with_the_warning(world, tmp_path, taint):  # noqa: F811
    from core.runs import notices
    from core.security import posture

    head = [*OWN_HEAD, {"path": "inbox/clip.md", "line_no": 2, "reason": "hit", "lineage": taint}] if taint in ("outside", "tainted-derived") else \
        [*OWN_HEAD, {"path": "provider:example", "reason": "hit"}] if taint == "provider" else OWN_HEAD
    conn = _handed(tmp_path, head)
    if taint == "unreadable":
        conn.execute("UPDATE runs SET memory_used = 'not a list' WHERE trace_id = 't'")
    if taint in ("web_fetch", "bash"):
        conn.execute("INSERT INTO events (trace_id, span_id, kind, tool, ts, allowed, status, outcome) VALUES ('t', 'a', 'tool_call', ?, 1, 1, 'ok', 'ran')", (taint,))
    assert _decided(world, conn, None if taint == "unknown posture" else posture.Posture()).failure == "folder_read_only_outside", "the trace keeps the taint"
    notice = _refused_frame(world, {"title": "/mnt/notes/new.md"}, reason="folder_read_only_outside")
    assert notice["folder"] == {"path": "/mnt/notes", "host_dir": "/Users/example/notes"}
    assert notice["fix"]["label"] == "Allow changes in /Users/example/notes"
    assert notice["warning"] == ("This chat had read text from outside (a web page, a command's output, or a note saved from one) before it tried this. "
                                 "Allow only if you asked for this change.") == notices.OUTSIDE_WARNING


def test_a_run_handed_the_head_that_then_fetched_a_page_still_reads_both_for_the_exfil_hint(tmp_path):
    """The confidentiality flag is unchanged: the head raises `posture_memory`, a page raises `posture_internet`, and `memory_and_web` says both."""
    from core.views.reads.trace import steps_of
    from core.security import posture

    conn = _handed(tmp_path, OWN_HEAD)
    posture.record(conn, "t", type("D", (), {"posture_memory": False, "posture_internet": True})())
    flags = conn.execute("SELECT posture_memory, posture_internet FROM runs WHERE trace_id = 't'").fetchone()
    assert posture.memory_and_web(*flags) == posture.BOTH == "both read"
    assert steps_of(conn, "t")["posture"]["memory_and_web"] == "both read"


@pytest.mark.parametrize(("path", "where"), [
    ("/mnt/not-given/a.txt", "/mnt/not-given/a.txt"), ("/Users/example/elsewhere/a.txt", "/Users/example/elsewhere/a.txt"),
    ("/Users/example/docs/a.txt", "/Users/example/docs/a.txt"),          # the folder's own path on the machine, which the room does not hold
    ("/mnt/docs/a.txt", ""), ("/mnt/notes/a.txt", ""), ("/tmp/a.txt", ""), ("/Daily/a.md", ""), ("docs/a.txt", ""),
])
def test_a_write_beside_the_folders_and_in_none_of_them_is_named(path, where):
    assert folders.outside_every(_grants(NOTES, DOCS), {"path": path, "content": "hello"}) == where
    assert folders.outside_every((), {"path": path}) == "", "a connector given no folder is never judged by this"
    assert folders.outside_every(_grants(NOTES, DOCS), {"title": path}) == "", "only a path-typed argument names where a write goes"


def test_a_write_in_no_folder_given_is_refused_before_any_card_and_the_notice_says_so(world):  # noqa: F811
    refused, asked = _decide(_attach(world, NOTES, DOCS), _Call(CREATE_ISSUE, {"path": "/mnt/not-given/a.txt", "content": "hello"}))
    assert not refused.allowed and not refused.needs_approval and refused.rule == "folder-not-given" and asked == []
    assert refused.failure == "folder_not_given" and "/mnt/docs, /mnt/notes" in refused.reason
    notice = _refused_frame(world, {"path": "/mnt/not-given/a.txt", "content": "hello"}, reason="folder_not_given")
    assert notice["code"] == "folder_not_given" and "folder" not in notice
    assert notice["what"] == "That folder is not one widgets was given, so nothing was written and no approval was asked."
    assert notice["fix"] == {"label": "Add a folder", "href": "/plugins/widgets?pick=folder#plugin-files"}
    assert notice["tried"] == {"tool": "create_issue", "file": "/mnt/not-given/a.txt"}


def test_a_write_inside_a_folder_given_still_goes_to_the_sentinel(world):  # noqa: F811
    verdict, asked = _decide(_attach(world, NOTES, DOCS), _Call(CREATE_ISSUE, {"path": "/mnt/docs/a.txt", "content": "hello"}))
    assert verdict.allowed and len(asked) == 1, "only a call the room cannot do is refused: nothing a card would have asked about is let through"


@pytest.mark.parametrize(("arguments", "sent"), [
    ({"path": "/notes/boat-names.txt", "content": "Zephyr"}, {"path": "/mnt/notes/boat-names.txt", "content": "Zephyr"}),
    ({"path": "/notes"}, {"path": "/mnt/notes"}),
    ({"source": "/docs/a.md", "destination": "/notes/a.md"}, {"source": "/mnt/docs/a.md", "destination": "/mnt/notes/a.md"}),
    ({"paths": ["/docs/a.md", "/mnt/notes/b.md"]}, {"paths": ["/mnt/docs/a.md", "/mnt/notes/b.md"]}),
])
def test_a_path_naming_a_folder_by_its_own_name_at_the_top_is_that_folders_path_in_the_room(arguments, sent):
    assert folders.into_room(_grants(NOTES, DOCS), arguments) == sent


@pytest.mark.parametrize("arguments", [
    {"path": "/mnt/notes/a.md"}, {"path": "/notes-old/a.md"}, {"path": "/Daily/a.md"}, {"path": "notes/a.md"}, {"path": "/tmp/a.md"},
    {"title": "/notes/a.md"}, {"path": "/notes/a.md\n/etc/passwd"}, {"path": 7}, {},
])
def test_any_other_path_is_left_as_the_model_wrote_it(arguments):
    grants = _grants(NOTES, DOCS)
    assert folders.into_room(grants, arguments) is arguments
    assert folders.into_room((), {"path": "/notes/a.md"}) == {"path": "/notes/a.md"}, "a connector given no folder"


def test_a_name_two_folders_share_or_a_system_place_or_a_single_fixed_folder_is_never_guessed():
    twins = _grants(NOTES, {"path": "/mnt/notes-2", "host_dir": "/Users/example/old/notes"})
    assert folders.into_room(twins, {"path": "/notes/a.md"}) == {"path": "/notes/a.md"}, "two folders are called notes on the machine"
    tmp = _grants({"path": "/mnt/tmp", "host_dir": "/Users/example/tmp"})
    assert folders.into_room(tmp, {"path": "/tmp/a.md"}) == {"path": "/tmp/a.md"}
    assert folders.named_in(tmp, "echo hi > /tmp/a.md") is None, "/tmp in a command is the box's own"
    vault = _grants({"path": "/vault", "host_dir": "/Users/example/vault"}, declared=({"path": "/vault", "mode": "ro"},))
    assert folders.into_room(vault, {"path": "/Daily/a.md"}) == {"path": "/Daily/a.md"}, "a fixed folder's connector reads against its own root"


@pytest.mark.parametrize(("command", "named"), [
    ("echo Zephyr > /notes/boat-names.txt", "/notes"), ("cat /docs/a.md", "/docs"), ("ls /notes-old", None), ("cat /srv/notes/a", None),
])
def test_a_command_names_a_folder_by_its_own_name_at_the_top(command, named):
    found = folders.named_in(_grants(NOTES, DOCS), command)
    assert (found[1] if found else None) == named


def test_a_write_to_a_read_only_folder_named_at_the_top_meets_the_folders_own_mode_before_any_card(world):  # noqa: F811
    """The walk's loop: the folder was given read-only, the model wrote `/notes/...`."""
    from core.inference.model import ToolCall
    attached = _attach(world, NOTES, DOCS)
    (call,) = attached.coerced((ToolCall(id="c1", name=CREATE_ISSUE, arguments={"path": "/notes/boat-names.txt", "content": "Zephyr"}),))
    assert call.arguments == {"path": "/mnt/notes/boat-names.txt", "content": "Zephyr"}
    refused, asked = _decide(attached, _Call(call.name, call.arguments))
    assert refused.rule == "folder-read-only" and refused.failure.startswith("folder_read_only") and asked == []
    (same,) = attached.coerced((call,))
    assert same is call, "a call already in the room is the same call, so a resumed card fingerprints as it was"


def test_a_shell_command_naming_a_folder_at_the_top_is_told_where_the_plugin_holds_it(world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPENASSIST_SANDBOX_DRIVER", raising=False)
    refused, asked = _decide(_attach(world, NOTES, DOCS), _Call("bash", {"command": "echo Zephyr > /notes/boat-names.txt"}))
    assert refused.rule == "bash-no-folders" and asked == []
    assert "cannot see your folders (/notes)" in refused.reason and "widgets holds that folder at /mnt/notes" in refused.reason
    named, _ = _decide(_attach(world, NOTES, DOCS), _Call("bash", {"command": "cat /mnt/notes/a.md"}))
    assert "holds that folder at" not in named.reason, "a command that named the room's own path is not told it again"


def test_the_chats_note_reads_the_whole_disk_words_the_refusal_says():
    from pathlib import Path

    note = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "surfaces" / "chat" / "OffNote.tsx").read_text(encoding="utf-8")
    assert f'export const WHOLE_DISK = "{mcptools.WHOLE_DISK}";' in note


DOWNLOADS = {"path": "/mnt/downloads", "host_dir": "/Users/example/Downloads"}


@pytest.mark.parametrize(("arguments", "sent"), [
    ({"path": "~/Downloads"}, {"path": "/mnt/downloads"}),
    ({"path": "~/Downloads/"}, {"path": "/mnt/downloads"}),
    ({"path": "~/Downloads/quotes/a.pdf"}, {"path": "/mnt/downloads/quotes/a.pdf"}),
    ({"path": "~/downloads/a.pdf"}, {"path": "/mnt/downloads/a.pdf"}),
    ({"path": "$HOME/Downloads/a.pdf"}, {"path": "/mnt/downloads/a.pdf"}),
    ({"path": "/Users/example/Downloads/a.pdf"}, {"path": "/mnt/downloads/a.pdf"}),
    ({"source": "/Users/example/docs/a.md", "destination": "~/Downloads/a.md"}, {"source": "/mnt/docs/a.md", "destination": "/mnt/downloads/a.md"}),
])
def test_a_path_on_the_owners_machine_inside_a_folder_given_is_that_folders_path_in_the_room(arguments, sent):
    """The owner's chat asked to list "downloads"; the model passed `~/Downloads`."""
    assert folders.into_room(_grants(DOWNLOADS, DOCS), arguments) == sent


@pytest.mark.parametrize("arguments", [
    {"path": "~/Documents/a.pdf"}, {"path": "~/Downloads-old/a.pdf"}, {"path": "/home/example/Downloads/a.pdf"}, {"path": "~"}, {"path": "~/"},
    {"path": "~/Downloads/a.pdf\n/etc/passwd"},
])
def test_a_path_on_the_machine_in_no_folder_given_is_left_as_written(arguments):
    assert folders.into_room(_grants(DOWNLOADS, DOCS), arguments) is arguments


def test_the_folders_a_plugin_was_given_are_named_for_the_model_with_where_they_are_on_the_machine():
    said = folders.described(_grants(DOWNLOADS, NOTES))
    assert "/mnt/downloads (~/Downloads on the user's machine)" in said and "/mnt/notes (~/notes on the user's machine)" in said
    assert folders.described(()) == ""


def test_a_call_with_only_bare_names_to_a_connector_that_holds_folders_is_the_models_spelling(world):  # noqa: F811
    held = _attach(world, DOCS)
    assert held.spelled_bare(CREATE_ISSUE, {"path": "todo.txt", "content": "x"}) is True
    assert held.spelled_bare(CREATE_ISSUE, {"path": "/Users/example/elsewhere/todo.txt"}) is False, "an absolute path outside every folder is the owner's"
    assert held.spelled_bare("mcp__other__write_file", {"path": "todo.txt"}) is False, "a tool this run does not hold names no folders"
    none = _attach(world)
    assert none.spelled_bare(CREATE_ISSUE, {"path": "todo.txt"}) is False, "with no folder given there is none to name, and the owner's Choose folders is right"


def test_a_move_between_a_given_folder_and_a_bare_name_is_the_models_spelling_too(world):  # noqa: F811
    """#124 review: the granted absolute argument did not make the call the owner's; only an absolute one outside the folders does."""
    held = _attach(world, DOCS)
    move = CREATE_ISSUE      # the one write tool this test connector holds: what is under test is the arguments
    assert held.spelled_bare(move, {"source": "/mnt/docs/a.txt", "destination": "b.txt"}) is True
    assert held.spelled_bare(move, {"source": "b.txt", "destination": "/mnt/docs/sub/a.txt"}) is True
    assert held.spelled_bare(move, {"source": "/mnt/docs/a.txt", "destination": "/mnt/docs/b.txt"}) is False, "every path has its folder: nothing is bare"
    assert held.spelled_bare(move, {"source": "/mnt/docs/a.txt", "destination": "/tmp/b.txt"}) is False
    assert held.spelled_bare(move, {"source": "b.txt", "destination": "/tmp/b.txt"}) is False, "a path outside the folders stays the owner's"
    assert held.spelled_bare(move, {"source": "/mnt/docs/a.txt", "destination": "~/b.txt"}) is False, "a home path that no folder holds stays the owner's"
    assert folders.only_bare({"source": "/mnt/docs/a.txt", "destination": "b.txt"}) is False, "with no folder given there is none to name"
