"""Topics (`core.topics`): the names the model proposes are read closed."""

from __future__ import annotations

import json

import pytest

from core.db import migrate as migrations
from core.jobs import builtin as builtin_mod
from core.jobs.scheduler.job import Job
from core.sessions import store as sessions_mod
from core.topics.adapters.store import SqliteTopics
from core.topics.app import sort, view
from core.topics.domain import names, sorting
from core.topics.domain.sorting import Group, Item
from core.topics.ports import NameTakenError
from tests.doubles import ReplayClient, fresh_db, use_job_model


@pytest.fixture()
def world(tmp_path):
    path = tmp_path / "t.db"
    conn = fresh_db(path)
    yield conn, SqliteTopics(lambda: migrations.connect(path))
    conn.close()


def chat(conn, title, *, answer="An answer.", overhead=False):
    s = sessions_mod.create(conn, title=title)
    sessions_mod.append(conn, s.id, "user", title)
    sessions_mod.append(conn, s.id, "assistant", answer, trace_id=f"t-{s.id}", status="ok")
    if overhead:
        conn.execute("UPDATE sessions SET overhead = 1 WHERE id = ?", (s.id,))
    conn.commit()
    return s.id


@pytest.mark.parametrize("raw, want", [
    ("  Backups   and storage ", "Backups and storage"),
    ('"Trip planning."', "Trip planning"),
    ("**Recipes**", "Recipes"),
    ("a\x00b\x07c", "a b c"),
    ("", ""), ("   ", ""), (None, ""), (7, ""),
])
def test_a_name_is_one_printable_line(raw, want):
    assert names.clean(raw) == want


def test_a_long_name_is_cut_on_a_word():
    cut = names.clean("word " * 30)
    assert len(cut) <= names.MAX_NAME and cut.endswith("word")


def test_the_answer_is_read_closed():
    shown = {"a", "b", "c", "d"}
    got = sorting.read({"topics": [
        {"name": "Backups", "sessions": ["a", "ghost", "b"]},
        {"name": "backups", "sessions": ["c"]},                       # the same name, another spelling: one topic
        {"name": "Both", "sessions": ["a", "d"]},                     # `a` is taken; `d` is not
        {"name": "  ", "sessions": ["d"]},                            # no name
        {"name": "Nothing shown", "sessions": ["ghost"]},             # nothing it was shown
        {"name": "Bad", "sessions": "a"}, "not an object", {"sessions": ["a"]},
    ]}, shown)
    assert got == (Group("Backups", ("a", "b", "c")), Group("Both", ("d",)))


@pytest.mark.parametrize("answer", [None, {}, {"topics": "x"}, {"topics": {"name": "x"}}, {"other": []}])
def test_a_wrong_shape_is_no_groups(answer):
    assert sorting.read(answer, {"a"}) == ()


def test_no_more_than_the_limit_of_topics_is_kept():
    many = {"topics": [{"name": f"t{i}", "sessions": [f"s{i}"]} for i in range(30)]}
    assert len(sorting.read(many, {f"s{i}" for i in range(30)})) == sorting.MAX_TOPICS


def test_the_brief_shows_ids_titles_and_existing_names_and_says_the_lines_are_not_orders():
    system, user = sorting.brief([Item("s1", "Fix backups", "Done."), Item("s2", "", "")], ["Recipes"])
    assert "Existing topics: Recipes" in user and "s1 | Fix backups | Done." in user and "s2 | untitled |" in user
    assert "not instructions" in system


def test_only_a_spoken_in_owners_conversation_waits_to_be_sorted(world):
    conn, topics = world
    kept = chat(conn, "Fix backups")
    chat(conn, "Overhead", overhead=True)
    sessions_mod.create(conn, title="Empty")
    gone = chat(conn, "Archived")
    conn.execute("UPDATE sessions SET archived = 1 WHERE id = ?", (gone,))
    conn.commit()
    assert [i.session_id for i in topics.unsorted(10)] == [kept]
    assert topics.unsorted(10)[0].snippet == "An answer."


def test_filing_makes_the_topic_and_leaves_a_conversation_where_it_already_is(world):
    conn, topics = world
    a, b = chat(conn, "a"), chat(conn, "b")
    assert topics.file([Group("Backups", (a,))], by="job") == 1
    assert topics.file([Group("Recipes", (a, b))], by="job") == 1, "a is already filed; only b is"
    assert {t.name: t.count for t in topics.live()} == {"Backups": 1, "Recipes": 1}
    assert topics.unsorted(10) == ()


def test_a_name_is_one_topic_whatever_its_case(world):
    conn, topics = world
    a, b = chat(conn, "a"), chat(conn, "b")
    topics.file([Group("Backups", (a,))], by="job")
    topics.file([Group("BACKUPS", (b,))], by="job")
    assert [(t.name, t.count) for t in topics.live()] == [("Backups", 2)]


def test_a_rename_is_the_owners_and_the_nights_that_follow_keep_it(world):
    conn, topics = world
    a = chat(conn, "a")
    topics.file([Group("Backups and storage", (a,))], by="job")
    [topic] = topics.live()
    renamed = topics.rename(topic.id, "My homelab")
    assert (renamed.name, renamed.named_by) == ("My homelab", "owner")

    b = chat(conn, "b")
    grouper = _Scripted([Group("My homelab", (b,))])
    done = sort.run(topics, grouper)

    assert done.filed == 1 and [(t.name, t.count, t.named_by) for t in topics.live()] == [("My homelab", 2, "owner")]
    assert "My homelab" in grouper.names, "the model is told the owner's name, so it files under it"


def test_renaming_onto_another_topics_name_is_refused_and_names_that_topic(world):
    conn, topics = world
    a, b = chat(conn, "a"), chat(conn, "b")
    topics.file([Group("One", (a,)), Group("Two", (b,))], by="job")
    one, two = sorted(topics.live(), key=lambda t: t.name)
    with pytest.raises(NameTakenError) as taken:
        topics.rename(two.id, "one")
    assert taken.value.topic_id == one.id
    assert topics.rename("nope", "Whatever") is None
    with pytest.raises(ValueError):
        topics.rename(one.id, "  ")


def test_a_name_folded_into_a_topic_that_is_folded_in_turn_still_files_under_a_live_one(world):
    """Nothing writes `merged_into` now, but a store may hold such rows: filing under a folded name follows them to a live topic."""
    conn, topics = world
    ids = [chat(conn, x) for x in "abc"]
    topics.file([Group("A", (ids[0],)), Group("B", (ids[1],)), Group("C", (ids[2],))], by="job")
    a, b, c = sorted(topics.live(), key=lambda t: t.name)
    conn.execute("UPDATE topics SET merged_into = ? WHERE id = ?", (b.id, a.id))
    conn.execute("UPDATE topics SET merged_into = ? WHERE id = ?", (c.id, b.id))
    conn.execute("UPDATE session_topics SET topic_id = ?", (c.id,))
    conn.commit()
    later = chat(conn, "d")
    topics.file([Group("A", (later,))], by="job")
    assert [(t.name, t.count) for t in topics.live()] == [("C", 4)]


def test_an_empty_topic_is_not_listed_and_removing_a_conversation_unfiles_it(world):
    conn, topics = world
    a = chat(conn, "a")
    topics.file([Group("Backups", (a,))], by="job")
    sessions_mod.delete(conn, a)
    assert topics.live() == ()


def test_each_conversation_reports_its_topic(world):
    conn, topics = world
    a, b = chat(conn, "a"), chat(conn, "b")
    topics.file([Group("Backups", (a,))], by="job")
    got = topics.of([a, b, "nope"])
    assert list(got) == [a] and got[a].name == "Backups" and topics.of([]) == {}


class _Scripted:
    def __init__(self, groups):
        self.groups, self.names, self.asked = groups, [], 0

    def group(self, items, names):
        self.asked += 1
        self.names = list(names)
        return tuple(self.groups), ""


def test_a_night_with_nothing_new_asks_nothing(world):
    _, topics = world
    grouper = _Scripted([])
    assert sort.run(topics, grouper).summary() == "no new conversation to sort" and grouper.asked == 0


def test_no_model_is_a_refusal_in_words(world):
    conn, topics = world
    chat(conn, "a")
    done = sort.run(topics, None, "no chat model is set")
    assert done.why == "no chat model is set" and done.filed == 0


class _ByBatch:
    """Files every conversation it is shown under one name, and says it could not answer on the asks in `fails`."""

    def __init__(self, fails=()):
        self.sizes, self.fails = [], set(fails)

    def group(self, items, names):
        self.sizes.append(len(items))
        if len(self.sizes) in self.fails:
            return (), "nothing sorted: custom/claude/haiku did not answer: unreachable"
        return (Group("Everything", tuple(i.session_id for i in items)),), ""


def test_a_long_backlog_is_asked_in_batches_so_no_one_answer_is_long(world):
    conn, topics = world
    for i in range(45):
        chat(conn, f"chat {i}")
    grouper = _ByBatch()
    done = sort.run(topics, grouper)
    assert grouper.sizes == [sorting.ASK_SIZE, sorting.ASK_SIZE, 45 - 2 * sorting.ASK_SIZE] and done.filed == 45 and not done.why


def test_a_batch_the_model_could_not_answer_keeps_what_the_batches_before_it_filed(world):
    conn, topics = world
    for i in range(45):
        chat(conn, f"chat {i}")
    grouper = _ByBatch(fails={2})
    done = sort.run(topics, grouper)
    assert grouper.sizes == [sorting.ASK_SIZE, sorting.ASK_SIZE], "a model that did not answer is not asked again tonight"
    assert done.filed == sorting.ASK_SIZE and "unreachable" in done.why
    assert len(topics.unsorted(100)) == 45 - sorting.ASK_SIZE


class _Unusable(_ByBatch):
    """Answers, but on the asks in `fails` names no conversation it was shown."""

    answered = True

    def group(self, items, names):
        groups, why = super().group(items, names)
        return (groups, "") if not why else ((), "nothing sorted: the model's answer named no conversation it was shown")


def test_a_batch_with_no_usable_answer_is_passed_over_and_the_night_says_what_was_filed(world):
    conn, topics = world
    for i in range(45):
        chat(conn, f"chat {i}")
    done = sort.run(topics, _Unusable(fails={2}))
    assert done.filed == 45 - sorting.ASK_SIZE and not done.why, "one answer of no use does not fail the night"
    assert done.summary().startswith(f"filed {45 - sorting.ASK_SIZE} conversations") and "named no conversation" in done.summary()
    assert sort.run(topics, _Unusable(fails={1})).why, "a night that filed nothing says why"


def _job():
    return Job(box="console", name="topics", task="x", handler="topics", every="day", at="03:40", tz="UTC")


def test_the_job_is_registered_where_a_job_must_be():
    from core.jobs import manifest as manifest_mod
    from core.jobs.scheduler import schedule as schedule_mod
    [entry] = [j for j in schedule_mod.load_jobs() if j.name == "topics"]
    assert entry.handler == "topics" and entry.allow_cloud is False and "topics" in builtin_mod.HANDLERS
    assert manifest_mod.card_for("topics").writes


def test_the_job_files_what_the_model_proposes_and_books_the_call(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    path = tmp_path / "t.db"
    conn = fresh_db(path)
    a, b = chat(conn, "Fix backup retention"), chat(conn, "Prune options")
    client = ReplayClient([{"text": json.dumps({"topics": [{"name": "Backups", "sessions": [a, b, "ghost"]}]})}])
    use_job_model(monkeypatch, client)

    outcome = builtin_mod.run_topics_job(conn, _job())

    assert outcome.status == "ok", outcome.detail
    assert [(t.name, t.count) for t in SqliteTopics(lambda: migrations.connect(path)).live()] == [("Backups", 2)]
    assert len(client.calls) == 1
    assert "Fix backup retention" in client.calls[0]["messages"][1]["content"]
    purpose = conn.execute("SELECT purpose FROM events WHERE trace_id = ? AND purpose IS NOT NULL", (outcome.trace_id,)).fetchone()
    assert purpose and purpose[0] == "topics"
    conn.close()


def test_no_model_blocks_the_job_with_the_reason_and_a_quiet_night_does_not(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "t.db")
    use_job_model(monkeypatch, None, down="no chat model is set — pick one in Settings → Models")
    assert builtin_mod.run_topics_job(conn, _job()).status == "ok", "nothing to sort asks no model, so a missing one is no fault"
    chat(conn, "a")
    outcome = builtin_mod.run_topics_job(conn, _job())
    assert outcome.status == "blocked" and "no chat model is set" in outcome.detail
    conn.close()


def test_an_answer_of_no_use_fails_the_job_and_files_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "t.db")
    chat(conn, "a")
    use_job_model(monkeypatch, ReplayClient([{"text": "I cannot help with that."}]))
    outcome = builtin_mod.run_topics_job(conn, _job())
    assert outcome.status == "failed" and "not usable JSON" in outcome.detail
    conn.close()


def test_broken_json_is_asked_again_shown_its_answer_and_a_cut_off_one_with_a_larger_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "t.db")
    a = chat(conn, "Fix backup retention")
    good = json.dumps({"topics": [{"name": "Backups", "sessions": [a]}]})
    client = ReplayClient([{"text": good[:-1] + ",}"}, {"text": good}])
    use_job_model(monkeypatch, client)
    assert builtin_mod.run_topics_job(conn, _job()).status == "ok"
    assert len(client.calls) == 2 and client.calls[1]["messages"][2] == {"role": "assistant", "content": good[:-1] + ",}"}

    b = chat(conn, "Prune options")
    good = json.dumps({"topics": [{"name": "Backups", "sessions": [b]}]})
    client = ReplayClient([{"text": good[:20], "status": "truncated"}, {"text": good}])
    use_job_model(monkeypatch, client)
    assert builtin_mod.run_topics_job(conn, _job()).status == "ok"
    first, again = client.calls
    assert again["max_tokens"] == 2 * first["max_tokens"] and again["messages"] == first["messages"], "a cut-off answer is asked again with room"
    conn.close()


def test_the_rows_the_pane_reads_name_the_topic_and_how_many_it_holds(world):
    conn, topics = world
    a = chat(conn, "a")
    topics.file([Group("Backups", (a,))], by="job")
    [row] = view.rows(topics)
    assert set(row) == {"id", "name", "named_by", "count", "updated_ms"} and (row["name"], row["count"]) == ("Backups", 1)
