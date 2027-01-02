"""Goals and ideas (`core.jobs.goals`): a goal is the owner's, an idea only ever leads to a place the code listed."""

from __future__ import annotations

import json
import time

import pytest

from core.db import migrate as migrations
from core.jobs.goals.store import SqliteGoals
from core.jobs.goals.store import SqliteIdeas
from core.jobs.goals import nightly, strip
from core.jobs.goals import ideas as ideas_domain
from core.jobs.goals import titles
from core.jobs.goals.ideas import Idea, Place
from core.jobs import builtin as builtin_mod
from core.jobs.scheduler.job import Job
from core.sessions import store as sessions_mod
from core.settings import store as settings_mod
from tests.doubles import ReplayClient, fresh_db, use_job_model

PLACES = (Place("page:tasks", "/tasks", "Tasks"), Place("chat:s1", "/chat/s1", "Your conversation: Backups"))


@pytest.fixture()
def world(tmp_path):
    path = tmp_path / "t.db"
    conn = fresh_db(path)
    yield conn, SqliteGoals(lambda: migrations.connect(path)), SqliteIdeas(lambda: migrations.connect(path))
    conn.close()


def chat(conn, title="chat"):
    s = sessions_mod.create(conn, title=title)
    sessions_mod.append(conn, s.id, "user", title)
    conn.commit()
    return s.id


@pytest.mark.parametrize("raw, want", [("  Fix  backups ", "Fix backups"), ("", ""), (None, ""), ("a\x00b", "a b")])
def test_a_title_is_one_printable_line(raw, want):
    assert titles.clean(raw, 80) == want


def test_a_long_title_is_cut_with_an_ellipsis():
    cut = titles.clean("word " * 40, 30)
    assert len(cut) <= 30 and cut.endswith("…")


def test_an_idea_leads_only_where_the_list_says_and_the_model_never_writes_an_address():
    got = ideas_domain.read({"ideas": [
        {"title": "Weekly report", "why": "You ask about backups often", "to": "page:tasks"},
        {"title": "Evil", "why": "x", "to": "https://evil.example/"},           # not a key it was given
        {"title": "Also evil", "why": "x", "to": "/tasks", "href": "https://evil.example/"},
        {"title": "No reason", "why": "", "to": "page:tasks"},
        {"title": "Back to it", "why": "You left this open", "to": "chat:s1"},
        {"title": "weekly report", "why": "again", "to": "page:tasks"},         # the same title twice
    ]}, PLACES)
    assert got == (Idea("Weekly report", "You ask about backups often", "/tasks"), Idea("Back to it", "You left this open", "/chat/s1"))


def test_an_idea_already_on_the_strip_is_not_filed_again_and_at_most_three_are_kept():
    many = {"ideas": [{"title": f"Idea {i}", "why": "w", "to": "page:tasks"} for i in range(9)]}
    assert len(ideas_domain.read(many, PLACES)) == ideas_domain.MAX_IDEAS
    assert ideas_domain.read(many, PLACES, taken=["idea 0"])[0].title == "Idea 1"


@pytest.mark.parametrize("answer", [None, {}, {"ideas": "x"}, {"ideas": {"title": "x"}}])
def test_a_wrong_shape_is_no_ideas(answer):
    assert ideas_domain.read(answer, PLACES) == ()


def test_the_database_itself_refuses_an_idea_that_leads_out_of_the_app(world):
    conn, _, _ = world
    for href in ("https://evil.example/", "//evil.example/", "tasks"):
        with pytest.raises(Exception):
            conn.execute("INSERT INTO ideas (id, title, why, href, made_ms) VALUES ('x', 't', 'w', ?, 1)", (href,))


def test_a_goal_is_the_owners_title_and_the_conversation_that_works_toward_it(world):
    conn, goals, _ = world
    s = chat(conn, "Fix retention")
    goal = goals.create("  Fix backup   retention ", s)
    assert (goal.title, goal.chats, goal.session_id) == ("Fix backup retention", 1, s)
    assert goals.of_session(s).id == goal.id and goals.of_session("nope") is None


def test_a_goal_needs_a_title_and_a_conversation_that_exists(world):
    conn, goals, _ = world
    with pytest.raises(ValueError):
        goals.create("   ", None)
    with pytest.raises(LookupError):
        goals.create("Fix", "nope")
    assert goals.open() == ()


def test_linking_a_second_conversation_counts_it_and_the_goal_opens_the_one_worked_in_last(world):
    conn, goals, _ = world
    a, b = chat(conn, "a"), chat(conn, "b")
    goal = goals.create("Move house", a)
    conn.execute("UPDATE sessions SET updated_ms = 1 WHERE id = ?", (a,))
    conn.execute("UPDATE sessions SET updated_ms = 2 WHERE id = ?", (b,))
    conn.commit()
    linked = goals.link(goal.id, b)
    assert (linked.chats, linked.session_id) == (2, b)
    assert goals.open()[0].session_id == b
    assert goals.link("nope", a) is None
    with pytest.raises(LookupError):
        goals.link(goal.id, "nope")


def test_a_finished_goal_leaves_the_strip_for_good(world):
    conn, goals, _ = world
    done, dropped, kept = goals.create("Done", None), goals.create("Dropped", None), goals.create("Kept", None)
    assert goals.finish(done.id, "done") and goals.finish(dropped.id, "dropped")
    assert goals.finish(done.id, "done") is False and goals.finish("nope", "done") is False
    assert [g.title for g in goals.open()] == ["Kept"]
    assert goals.link(done.id, chat(conn)) is None
    with pytest.raises(ValueError):
        goals.finish(kept.id, "paused")


def test_the_most_recently_worked_goal_comes_first(world):
    conn, goals, _ = world
    old, new = chat(conn, "old"), chat(conn, "new")
    first, second = goals.create("First", old), goals.create("Second", new)
    conn.execute("UPDATE goals SET updated_ms = 1"), conn.execute("UPDATE sessions SET updated_ms = 5 WHERE id = ?", (old,))
    conn.execute("UPDATE sessions SET updated_ms = 9 WHERE id = ?", (new,))
    conn.commit()
    assert [g.title for g in goals.open()] == ["Second", "First"]
    assert first.id != second.id


def test_removing_a_conversation_takes_it_off_its_goal(world):
    conn, goals, _ = world
    s = chat(conn)
    goal = goals.create("G", s)
    sessions_mod.delete(conn, s)
    assert goals.open()[0].chats == 0 and goals.open()[0].session_id is None and goal.id


def test_ideas_are_filed_and_expire(world):
    _, _, store = world
    assert store.add([Idea("A", "why", "/tasks"), Idea("B", "why", "/memory")]) == 2
    assert len(store.open()) == 2
    assert store.expire(int(time.time() * 1000) + 1000) == 2 and store.open() == ()


def test_the_strip_is_the_goals_then_the_ideas_with_the_address_each_leads_to(world):
    conn, goals, ideas = world
    s = chat(conn)
    goals.create("Fix retention", s)
    ideas.add([Idea("Weekly report", "You ask often", "/tasks")])
    cards = strip.strip(goals, ideas)
    assert [(c["kind"], c["title"], c["href"]) for c in cards] == [("goal", "Fix retention", f"/chat/{s}"), ("idea", "Weekly report", "/tasks")]
    assert "progress" not in cards[0], "nothing records a plan step as done yet, so no bar is drawn"


class _Asker:
    def __init__(self, found=(), why=""):
        self.found, self.why, self.calls = found, why, []

    def ask(self, places, recent, open_titles):
        self.calls.append((list(places), list(recent), list(open_titles)))
        return tuple(self.found), self.why


def test_a_quiet_dial_looks_for_nothing(world):
    _, _, store = world
    asker = _Asker([Idea("A", "w", "/tasks")])
    done = nightly.run(store, asker, dial="quiet", places=PLACES, recent=["x"], now_ms=0)
    assert done.filed == 0 and "Quiet" in done.summary() and asker.calls == []


@pytest.mark.parametrize("dial", ["balanced", "proactive"])
def test_balanced_and_proactive_file_ideas_up_to_the_room_left(world, dial):
    _, _, store = world
    store.add([Idea("Already", "w", "/memory"), Idea("Also", "w", "/tasks")])
    asker = _Asker([Idea("New", "w", "/tasks"), Idea("Newer", "w", "/tasks")])
    done = nightly.run(store, asker, dial=dial, places=PLACES, recent=["x"], now_ms=int(time.time() * 1000))
    assert done.filed == 1 and len(store.open()) == 3
    assert sorted(asker.calls[0][2]) == ["Already", "Also"], "the model is told what is already on the strip"


def test_a_full_strip_asks_nothing_and_an_old_idea_makes_room(world):
    _, _, store = world
    store.add([Idea("A", "w", "/tasks"), Idea("B", "w", "/tasks"), Idea("C", "w", "/tasks")])
    asker = _Asker([Idea("D", "w", "/tasks")])
    assert nightly.run(store, asker, dial="balanced", places=PLACES, recent=["x"], now_ms=0).summary() == "the strip is full"
    far = int(time.time() * 1000) + nightly.SHELF_MS + 10_000
    assert nightly.run(store, asker, dial="balanced", places=PLACES, recent=["x"], now_ms=far).filed == 1


def test_no_model_is_a_refusal_in_words(world):
    _, _, store = world
    done = nightly.run(store, None, dial="balanced", places=PLACES, recent=["x"], now_ms=0, why_not="no chat model is set")
    assert done.why == "no chat model is set"


def _job():
    return Job(box="console", name="ideas", task="x", handler="ideas", every="day", at="03:50", tz="UTC")


def test_the_job_is_registered_where_a_job_must_be():
    from core.jobs import manifest as manifest_mod
    from core.jobs.scheduler import schedule as schedule_mod
    [entry] = [j for j in schedule_mod.load_jobs() if j.name == "ideas"]
    assert entry.handler == "ideas" and entry.allow_cloud is False and "ideas" in builtin_mod.HANDLERS
    assert manifest_mod.card_for("ideas").how


def test_the_job_files_ideas_from_the_list_it_made_and_books_the_call(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    path = tmp_path / "t.db"
    conn = fresh_db(path)
    s = chat(conn, "Fix backup retention")
    client = ReplayClient([{"text": json.dumps({"ideas": [
        {"title": "Weekly report", "why": "You ask about backups", "to": "page:tasks"},
        {"title": "Back to it", "why": "Left open", "to": f"chat:{s}"},
        {"title": "Evil", "why": "x", "to": "https://evil.example/"}]})}])
    use_job_model(monkeypatch, client)

    outcome = builtin_mod.run_ideas_job(conn, _job())

    assert outcome.status == "ok", outcome.detail
    got = SqliteIdeas(lambda: migrations.connect(path)).open()
    assert sorted((i.title, i.href) for i in got) == [("Back to it", f"/chat/{s}"), ("Weekly report", "/tasks")]
    sent = client.calls[0]["messages"][1]["content"]
    assert "Fix backup retention" in sent and f"chat:{s}" in sent
    assert conn.execute("SELECT purpose FROM events WHERE trace_id = ? AND purpose IS NOT NULL", (outcome.trace_id,)).fetchone()[0] == "ideas"
    conn.close()


def test_a_quiet_job_asks_no_model_and_a_missing_one_blocks_only_a_night_that_needed_it(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "t.db")
    chat(conn, "Fix backups")
    use_job_model(monkeypatch, None, down="no chat model is set — pick one in Settings → Models")
    settings_mod.set_value(conn, "assistant.proactivity", "quiet")
    assert builtin_mod.run_ideas_job(conn, _job()).status == "ok"
    settings_mod.set_value(conn, "assistant.proactivity", "balanced")
    outcome = builtin_mod.run_ideas_job(conn, _job())
    assert outcome.status == "blocked" and "no chat model is set" in outcome.detail
    conn.close()
