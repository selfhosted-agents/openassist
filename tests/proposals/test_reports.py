"""What a long run leaves behind."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.proposals import reports as reports_mod
from core.api import create_app
from tests.doubles import fresh_db

TOKEN = "reports-token"

#: Twelve paragraphs that each say something of their own: the same paragraph twelve times is an answer said again, which the cleaner stores once
#: (`core.runs.markup._again`).
LONG = ("# The efficiency multiplier, explained\n\n"
        + "".join(f"The ledger prices call {n} twice: once at the market rate for the model that "
                  "answered, and once at what it actually cost.\n\n" for n in range(1, 13)))


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    return tmp_path


def test_a_substantial_interactive_answer_that_did_work_earns_a_report():
    assert reports_mod.should_report(LONG, status="ok", interactive=True, tool_calls=2)


def test_a_long_answer_that_ran_nothing_is_a_long_message():
    """THE RECALIBRATION, and the reason it is a tool count rather than a length."""
    assert not reports_mod.should_report(LONG, status="ok", interactive=True, tool_calls=0)


def test_time_and_money_were_measured_and_are_not_the_signal():
    """Recorded as a test because the obvious rule names three signals and two of them do nothing."""
    import inspect

    params = set(inspect.signature(reports_mod.should_report).parameters)
    assert params == {"output", "status", "interactive", "tool_calls"}, 'should_report grew or lost a signal'


@pytest.fixture()
def executing(tmp_path, monkeypatch):
    """A real `execute_task` on a scripted model, so the WIRE is under test."""
    from tests.doubles import ReplayClient, use_scripted_model

    def scripted():
        return ReplayClient(list(scripted.replies))

    scripted.replies = []
    use_scripted_model(monkeypatch, scripted)

    conn = fresh_db(tmp_path / "openassist.db")
    yield conn, scripted
    conn.close()


def _answer(text: str, tools: list | None = None) -> dict:
    reply = {"text": text, "tokens_in": 40, "tokens_out": 200}
    if tools:
        reply["tool_calls"] = tools
    return reply


def test_a_conversation_that_ran_nothing_files_nothing(executing):
    """A turn that only talked, driven end to end."""
    import asyncio

    from core.agent.loop.run import RunRequest, execute_task

    conn, scripted = executing
    scripted.replies = [_answer(LONG)]

    outcome = asyncio.run(execute_task(
        conn, RunRequest(text="hey whats up, what can you do for me", ns="work",
                         interactive=True)))

    assert outcome.status.startswith("ok"), outcome.status
    assert len((outcome.output or "").strip()) >= reports_mod.MIN_REPORT_CHARS, (
        "the scripted answer is under the length floor, so this would pass against the old "
        "rule too and proves nothing about the new one")
    assert outcome.report == "", f'a plain conversational turn filed itself as {outcome.report!r}'


def test_a_conversation_that_did_work_still_files(executing):
    """The other arm, and the one that keeps this from being a feature deletion."""
    import asyncio

    from core.agent.loop.run import RunRequest, execute_task

    conn, scripted = executing
    scripted.replies = [
        _answer("", tools=[{"name": "memory_search", "arguments": {"query": "roof repair"}}]),
        _answer(LONG),
    ]

    outcome = asyncio.run(execute_task(
        conn, RunRequest(text="what do my notes say about the roof", ns="work",
                         interactive=True)))

    ran = conn.execute(
        "SELECT COUNT(*) AS n FROM events WHERE trace_id = ? AND kind = 'tool_call'",
        (outcome.trace_id,)).fetchone()["n"]
    assert ran > 0, 'the scripted tool call never reached the ledger'
    assert outcome.report, "a turn that ran a tool and wrote a document filed nothing"


@pytest.mark.parametrize("output,status,interactive,tools,why", [
    ("two sentences.", "ok", True, 3, "a short answer is a message however much work ran"),
    (LONG, "ok", False, 3, "a job's output belongs in the job's own record"),
    (LONG, "needs_approval", True, 3, "a paused run has not finished saying anything"),
    (LONG, "error", True, 3, "a failed run's half-answer is not a document"),
    ("", "ok", True, 3, "nothing to file"),
    (LONG, "ok", True, 0, "a long answer that ran nothing is a longer message"),
])
def test_what_does_not_earn_a_report(output, status, interactive, tools, why):
    assert not reports_mod.should_report(output, status=status, interactive=interactive,
                                         tool_calls=tools), why


def test_a_run_that_only_loaded_a_held_back_tool_is_not_counted_as_work(tmp_path):
    """A `loaded` tool_call row is a tool made callable, not a tool run: a long answer behind it is still a long message."""
    conn = fresh_db(tmp_path / "openassist.db")
    conn.execute("INSERT INTO events (trace_id, ts, kind, tool, status, outcome) VALUES ('t-load', 1, 'tool_call', 'mcp__notes__search', 'loaded', 'loaded')")
    conn.commit()
    assert reports_mod.file_if_earned(conn, trace_id="t-load", question="q", output=LONG, status="ok", interactive=True) == ""
    conn.execute("INSERT INTO events (trace_id, ts, kind, tool, allowed, status, outcome) VALUES ('t-load', 2, 'tool_call', 'mcp__notes__search', 1, 'ok', 'ran')")
    conn.commit()
    assert reports_mod.file_if_earned(conn, trace_id="t-load", question="q", output=LONG, status="ok", interactive=True)
    conn.close()


def test_a_report_keeps_its_provenance(here):
    filed = reports_mod.write(question="how does the multiplier work?", output=LONG,
                              trace_id="t1", ns="work", model="opus")
    assert filed.trace_id == "t1"
    read_back = reports_mod.read(filed.slug)
    assert read_back is not None
    assert read_back.trace_id == "t1" and read_back.ns == "work" and read_back.model == "opus"
    assert read_back.question.startswith("how does the multiplier")
    assert "efficiency multiplier" in read_back.body, "the answer itself was not kept"
    assert not read_back.body.startswith("---"), 'the front matter leaked into the rendered body'


def test_the_title_comes_from_the_answers_own_heading(here):
    """The question is what was asked; the heading is what was found, and the second is a better name for a document."""
    filed = reports_mod.write(question="tell me about costs", output=LONG)
    assert filed.title == "The efficiency multiplier, explained"


def test_a_report_with_no_heading_falls_back_to_the_question(here):
    filed = reports_mod.write(question="what did I spend on opus last week?",
                              output="You spent $4.12.\n" + "detail. " * 300)
    assert filed.title.startswith("what did I spend on opus")


def test_the_slug_is_date_first_so_a_directory_listing_reads_chronologically(here):
    filed = reports_mod.write(question="q", output=LONG, created_ms=1786000000000)
    assert filed.slug.startswith("2026-")
    assert "the-efficiency-multiplier" in filed.slug


def test_two_different_runs_on_one_day_do_not_overwrite_each_other(here):
    """Losing yesterday's research to today's identically-titled question is the kind of
    data loss nobody notices until they go looking for it."""
    first = reports_mod.write(question="q", output=LONG, trace_id="t1")
    second = reports_mod.write(question="q", output=LONG + "\n\nand more.", trace_id="t2")
    assert first.slug != second.slug
    assert len(reports_mod.listing()) == 2
    kept = reports_mod.read(first.slug)
    assert kept is not None and "and more." not in kept.body


def test_re_filing_the_same_run_replaces_its_own_report(here):
    """A resumed or retried run is the same document, not a second one."""
    first = reports_mod.write(question="q", output=LONG, trace_id="t1")
    again = reports_mod.write(question="q", output=LONG + "\n\nrevised.", trace_id="t1")
    assert first.slug == again.slug
    assert len(reports_mod.listing()) == 1


def test_chart_fences_are_counted_so_the_list_can_say_so(here):
    body = LONG + "\n```chart\n{\"kind\":\"bar\"}\n```\n\n```chart\n{}\n```\n"
    filed = reports_mod.write(question="q", output=body)
    assert filed.charts == 2


def test_since_answers_what_the_briefing_needs(here):
    reports_mod.write(question="old", output=LONG, created_ms=1_000_000)
    recent = reports_mod.write(question="new", output=LONG, created_ms=9_000_000)
    found = reports_mod.since(5_000_000)
    assert [r.slug for r in found] == [recent.slug]


@pytest.mark.parametrize("slug", ["../../../etc/passwd", "..", "", "a/b", "x" * 200,
                                  "-leading", "with space"])
def test_a_slug_that_is_not_a_slug_is_refused_rather_than_sanitised(slug, here):
    """Silently rewriting a caller-supplied path component is how you read a file you did not intend to."""
    with pytest.raises(ValueError):
        reports_mod.read(slug)


def test_reading_a_report_that_does_not_exist_is_none_not_an_error(here):
    assert reports_mod.read("2026-01-01-nothing") is None


@pytest.fixture
def client(here):
    db_path = here / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    return TestClient(create_app(db_path))


def test_a_traversal_slug_is_a_400_and_a_missing_one_is_a_404(client):
    assert client.get("/api/v1/reports/..%2F..%2Fetc%2Fpasswd").status_code in (400, 404)
    assert client.get("/api/v1/reports/2026-01-01-nope").status_code == 404


def test_reports_are_not_served_from_a_static_mount(client):
    """The refusal this design is built around."""
    for path in ("/data/reports/x.md", "/reports/x.md", "/static/reports/x.md"):
        assert client.get(path).status_code in (404, 405), f'{path} is served'


def test_a_report_is_filed_under_the_day_the_owner_was_living_in():
    """The slug used to stamp UTC, which is a different calendar day for some owners."""
    from datetime import datetime

    evening = datetime(2026, 8, 11, 21, 30, 0)          # local, deliberately in the evening
    created_ms = int(evening.timestamp() * 1000)

    slug = reports_mod.slug_for("Weekly status", created_ms)

    assert slug.startswith("2026-08-11"), (
        f"filed as {slug!r} — a report made on the evening of the 11th must not be named "
        f"for the 12th")


def test_the_slug_matches_the_local_calendar_at_any_hour():
    """The general property, since the specific case above only proves one hour."""
    from datetime import datetime, timedelta

    start = datetime(2026, 8, 11, 0, 30, 0)
    for hour in range(0, 24):
        moment = start + timedelta(hours=hour)
        slug = reports_mod.slug_for("x", int(moment.timestamp() * 1000))
        assert slug.startswith(moment.strftime("%Y-%m-%d")), (
            f"at local {moment:%H:%M} the slug said {slug[:10]}, calendar said "
            f"{moment:%Y-%m-%d}")
