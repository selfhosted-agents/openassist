"""A task said in a sentence, and the owner's words about it kept beside it."""

from __future__ import annotations

import contextlib
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from core.jobs.scheduler import authored
from core.jobs.scheduler import sentence as s
from tests.doubles import fresh_db

TZ = "America/Los_Angeles"
NOW = datetime(2026, 11, 6, 10, 0, tzinfo=ZoneInfo(TZ))      # a Friday


def read(text: str) -> s.Reading:
    return s.read(text, tz=TZ, now=NOW)


@pytest.mark.parametrize("text, every, on, at, rest", [
    ("every Friday at 17:00, list PRs I still owe a review", "week", "fri", "17:00", "List PRs I still owe a review"),
    ("Every morning at 7, tell me what needs a reply", "day", "mon", "07:00", "Tell me what needs a reply"),
    ("weekdays at 08:30 sort new dependabot PRs", "weekday", "mon", "08:30", "Sort new dependabot PRs"),
    ("sort the inbox on Mondays at 6am", "week", "mon", "06:00", "Sort the inbox"),
    ("remind me on Dec 1 at 9am to renew the domain", "once", "2026-12-01", "09:00", "Remind me to renew the domain"),
    ("once on 2026-12-24 at 21:15, water the plants", "once", "2026-12-24", "21:15", "Water the plants"),
    ("tomorrow at 9pm check the backup", "once", "2026-11-07", "21:00", "Check the backup"),
    ("every day at noon, summarise the news", "day", "mon", "12:00", "Summarise the news"),
    ("daily at midnight prune the logs", "day", "mon", "00:00", "Prune the logs"),
    ("every weekday at 5:45 pm, close the day", "weekday", "mon", "17:45", "Close the day"),
])
def test_a_sentence_is_read_as_its_cadence_its_time_and_its_instruction(text, every, on, at, rest):
    assert read(text) == s.Reading(every=every, on=on, at=at, rest=rest)


@pytest.mark.parametrize("text, every, on, at, rest", [
    # The schedule the sentence opens with, not one in what it asks for.
    ("Every Monday at 9, summarise the hourly report", "week", "mon", "09:00", "Summarise the hourly report"),
    ("summarise the daily report every Monday at 9", "week", "mon", "09:00", "Summarise the daily report"),
    ("Daily standup notes every Monday at 9", "week", "mon", "09:00", "Daily standup notes"),
    ("every Friday at 9 list what is due on Monday", "week", "fri", "09:00", "List what is due on Monday"),
    ("remind me every day at 9 to check tomorrow's calendar", "day", "mon", "09:00", "Remind me to check tomorrow's calendar"),
    ("list tomorrow's meetings every day at 18:00", "day", "mon", "18:00", "List tomorrow's meetings"),
    # The time beside the schedule, before it or after it, not one in what it asks for.
    ("At 9am every day, list meetings after 5pm", "day", "mon", "09:00", "List meetings after 5pm"),
    ("at 9am check the mail every day", "day", "mon", "09:00", "Check the mail"),
    ("list meetings after 5pm every day at 9", "day", "mon", "09:00", "List meetings after 5pm"),
    # The time straight after the schedule wins over one before it, across a comma or a colon too, and the other stays in the instruction.
    ("remind me about dinner at 7pm every day, at 5pm", "day", "mon", "17:00", "Remind me about dinner at 7pm"),
    ("check the meeting at 3pm every Friday, at 9am", "week", "fri", "09:00", "Check the meeting at 3pm"),
    ("remind me to leave for the class at 6pm every Monday, at 5:15pm", "week", "mon", "17:15", "Remind me to leave for the class at 6pm"),
    ("list the calls I have at 3pm every weekday: at 9am", "weekday", "mon", "09:00", "List the calls I have at 3pm"),
    ("at 9 people arrive; every Friday, at 5pm", "week", "fri", "17:00", "At 9 people arrive"),
    ("at 2 sites stock runs low: every Friday morning, 8am, check both", "week", "fri", "08:00", "At 2 sites stock runs low: check both"),
    # Evening, night and afternoon say which 8 o'clock.
    ("Every evening at 8, remind me to take my pills", "day", "mon", "20:00", "Remind me to take my pills"),
    ("every evening remind me at 8:30 to read", "day", "mon", "20:30", "Remind me to read"),
    ("every night at 9 lock the door", "day", "mon", "21:00", "Lock the door"),
    ("every night at 12 lock the door", "day", "mon", "00:00", "Lock the door"),
    ("every afternoon at 3 stretch a bit", "day", "mon", "15:00", "Stretch a bit"),
    ("every afternoon at 12 stretch a bit", "day", "mon", "12:00", "Stretch a bit"),
    ("every Monday evening at 8, water the plants", "week", "mon", "20:00", "Water the plants"),
    ("tomorrow evening at 8 water the plants", "once", "2026-11-07", "20:00", "Water the plants"),
    ("every day at 8 in the evening water the plants", "day", "mon", "20:00", "Water the plants"),
    ("at 8 every evening water the plants", "day", "mon", "20:00", "Water the plants"),
    ("every evening at 20:00 read a page", "day", "mon", "20:00", "Read a page"),
    ("every night at 11pm back up the notes", "day", "mon", "23:00", "Back up the notes"),
    ("every night at 3, prune the logs", "day", "mon", "03:00", "Prune the logs"),
    ("daily 7:15 at night lock the doors", "day", "mon", "19:15", "Lock the doors"),
    # Two phrases that are one schedule.
    ("every morning at 7 on weekdays, brief me", "weekday", "mon", "07:00", "Brief me"),
    ("every Monday to Friday at 9 open the blinds", "weekday", "mon", "09:00", "Open the blinds"),
    # A year.
    ("on Jan 5 2028 at 9:00 renew my passport", "once", "2028-01-05", "09:00", "Renew my passport"),
    ("on February 29th, 2028 at 9:00 renew my passport", "once", "2028-02-29", "09:00", "Renew my passport"),
    ("on January 5th at 9:00 renew my passport", "once", "2027-01-05", "09:00", "Renew my passport"),
    ("on December 1 2000 steps at 9am", "once", "2026-12-01", "09:00", "2000 steps"),
])
def test_a_plain_sentence_is_read_as_a_person_means_it(text, every, on, at, rest):
    assert read(text) == s.Reading(every=every, on=on, at=at, rest=rest)


@pytest.mark.parametrize("text, rest", [
    ("every day at 7, 5 things to know", "5 things to know"),
    ("every day at 9am send the report to Bob and Ann", "Send the report to Bob and Ann"),
    ("every day at 9 check the 8am and 10am slots", "Check the 8am and 10am slots"),
    ("every Friday at 17:00 - Monday plan: write it", "Monday plan: write it"),
    ("finish what is due Sunday, every Monday at 9", "Finish what is due Sunday"),
    ("every Monday at 9 send the monthly report", "Send the monthly report"),
    ("on Jan 5 at 9, 10 things to pack", "10 things to pack"),
    ("every day at 9 and 3 facts about cats", "3 facts about cats"),
    ("every day at 7am and 5 minutes of stretching ideas", "5 minutes of stretching ideas"),
    ("every day at 7am, at 3 sites check the backups", "At 3 sites check the backups"),
    ("every Friday at 5pm and weekend plans", "Weekend plans"),
    ("every Friday, weekend plans at 5pm", "Weekend plans"),
    # What a refusal says to do, a colon before the instruction, is read.
    ("every weekday at 7: Sun exposure tips", "Sun exposure tips"),
    ("every Friday: Saturday chores list at 5pm", "Saturday chores list"),
    ("every day at 9am: 5pm meeting notes", "5pm meeting notes"),
    ("every day at 9: 3 other people get the report", "3 other people get the report"),
])
def test_what_only_looks_like_a_second_schedule_stays_in_the_instruction(text, rest):
    assert read(text).rest == rest


@pytest.mark.parametrize("text, said", [
    *((f"{when} at 9, water the plants", s.ONE_DAY) for when in (
        "every Monday and Wednesday", "Mondays, Wednesdays and Fridays", "Monday, Wednesday and Fridays", "every Tuesday/Thursday",
        "every Monday through Thursday", "every weekday and Saturday", "every day except Sunday", "tomorrow and Friday",
        "on Jan 5 and Jan 6", "on Jan 5 and 6")),
    ("every Monday at 9 and Wednesday at 10 water the plants", s.ONE_DAY),
    ("every day at 8am and 8pm remind me to take my pills", s.ONE_TIME),
    ("every day at 8 and 20 remind me to take my pills", s.ONE_TIME),
    ("every day at 8, 12 and 18 remind me to take my pills", s.ONE_TIME),
    ("At 8am and 8pm every day take my pills", s.ONE_TIME),
    ("At 8am every day and 8pm take my pills", s.ONE_TIME),
    ("every day at 9 and 5, water the plants", s.ONE_TIME),
    ("every Monday and weekends at 9, water the plants", s.ONE_DAY),
    ("every day at 9 but not on weekends water the plants", s.ONE_DAY),
    ("every weekday at 7 and Sun exposure tips", "“and Sun” reads as a second day"),
    ("every day at 9 and 3 other people get the report", "“and 3” reads as a second time"),
    ("every weekday at 7 and Sun exposure tips", "put a colon before it"),
    # Two times, and nothing that says which is the task's.
    ("at 9am every day at 5pm water the plants", s.ONE_TIME),
    ("at 9am every day, 5pm meeting notes", s.ONE_TIME),
    ("talk about dinner at 7pm every day and ping me at 5pm", s.WHICH_TIME),
    ("at 9 people arrive; every Friday check the doors at 5pm", s.WHICH_TIME),
    ("every 2 hours on weekdays check the queue", s.ONE_SCHEDULE),
    *((f"{when} water the plants", "is not a schedule a task can have. Say when it runs") for when in (
        "every 2 weeks on Monday at 9", "every two weeks on Monday at 9", "every Monday at 9 every 2 weeks", "every other Monday at 9",
        "biweekly on Monday at 9", "every 3 days at 9", "every month on Monday at 9", "twice a day at 9", "monthly at 9")),
    ("every Friday night at 12 lock the door", "either of two days"),
])
def test_what_a_task_cannot_hold_is_refused_and_not_half_read(text, said):
    with pytest.raises(s.Unclear) as refused:
        read(text)
    assert said in str(refused.value)


@pytest.mark.parametrize("text, on, at, rest", [
    ("in 20 minutes call mum", "2026-11-06", "10:20", "Call mum"),
    ("remind me to call mum in an hour", "2026-11-06", "11:00", "Remind me to call mum"),
    ("remind me in 2 hours to call mum", "2026-11-06", "12:00", "Remind me to call mum"),
    ("In 20 hours, check the dough", "2026-11-07", "06:00", "Check the dough"),
    ("today at 4:04pm call mum", "2026-11-06", "16:04", "Call mum"),
    ("call mum at 4:04pm today", "2026-11-06", "16:04", "Call mum"),
    ("at 8pm water the plants", "2026-11-06", "20:00", "Water the plants"),
    ("remind me to water the plants at 20:00", "2026-11-06", "20:00", "Remind me to water the plants"),
    ("at 9am water the plants", "2026-11-07", "09:00", "Water the plants"),
    ("at 10:00 water the plants", "2026-11-07", "10:00", "Water the plants"),
    ("at midnight lock the door", "2026-11-07", "00:00", "Lock the door"),
    ("tonight at 8 water the plants", "2026-11-06", "20:00", "Water the plants"),
    ("at 8 tonight, water the plants", "2026-11-06", "20:00", "Water the plants"),
    ("next Friday at 10 call the bank", "2026-11-13", "10:00", "Call the bank"),
    ("at 10am on next Friday call the bank", "2026-11-13", "10:00", "Call the bank"),
    ("on next Friday at 10am call the bank", "2026-11-13", "10:00", "Call the bank"),
    ("call the bank next Monday at 10", "2026-11-09", "10:00", "Call the bank"),
    # Manners around it are not the instruction's.
    ("could you please remind me in 2 hours to stretch?", "2026-11-06", "12:00", "Remind me to stretch"),
    ("remind me to call mum at 8pm, please.", "2026-11-06", "20:00", "Remind me to call mum"),
    # What follows a colon is the instruction's.
    ("at 8pm: send the Friday report", "2026-11-06", "20:00", "Send the Friday report"),
    ("next Friday at 10: list what is due today", "2026-11-13", "10:00", "List what is due today"),
    ("in 2 hours: book the dentist on Monday", "2026-11-06", "12:00", "Book the dentist on Monday"),
])
def test_an_everyday_time_is_a_one_off_at_the_next_time_it_names(text, on, at, rest):
    assert read(text) == s.Reading(every="once", on=on, at=at, rest=rest)


@pytest.mark.parametrize("text, every, on, at", [
    ("every day at 8pm water the plants", "day", "mon", "20:00"),
    ("water the plants at 8pm every Monday", "week", "mon", "20:00"),
    ("at 8pm send the daily report", "day", "mon", "20:00"),
    ("list what changed in 24 hours every day at 9", "day", "mon", "09:00"),
    ("list what is due today every day at 9", "day", "mon", "09:00"),
    ("list what is due today at 9 tomorrow", "once", "2026-11-07", "09:00"),
])
def test_an_everyday_time_never_takes_a_sentence_that_says_another_schedule(text, every, on, at):
    got = read(text)
    assert (got.every, got.on, got.at) == (every, on, at)


@pytest.mark.parametrize("text", [
    *(f"{other} at 9:00 call mum" for other in (
        "Friday", "Dec 5", "on the 5th", "5 December", "in December", "2026-12-24", "next week", "in 3 days", "this weekend", "on Christmas", "every 90 seconds",
        "every week", "nightly", "on weekends", "every weeknight", "in 2 hours and", "in 2 hours")),
    *(f"at 8pm {other} call mum" for other in ("Friday", "each evening", "every single day", "every 90 seconds", "twice a day", "and 10", "or 9:30", "until 10pm")),
    *(f"at 8pm call mum {other}" for other in ("every 90 seconds", "every month", "on the 5th", "and at 9pm", "in 2 hours")),
    *(f"in 2 hours {other} call mum" for other in ("and 30 minutes", "30 minutes", "and a half", "and in 4 hours", "and at 8pm", "and then every week")),
    "at 8pm list tomorrow's meetings", "list what is due today next Friday at 10", "cook in 20 minutes Friday at 8pm", "find a dinner I can cook in 20 minutes at 6pm",
    "talk about dinner at 7pm and ping me at 5pm",
])
def test_an_everyday_time_beside_anything_else_like_a_time_is_refused(text):
    with pytest.raises(s.Unclear):
        read(text)


@pytest.mark.parametrize("text, said", [
    ("at 8pm send the Friday report", "“Friday” reads as a second time beside “at 8pm”"), ("at 8pm send the Friday report", "“at 8pm: send the Friday report”"),
    ("Friday at 8pm call mum", "“next Friday at 10”"), ("every 3 days water the plants", "Say when it runs, at the start or the end"),
    ("in 0 minutes call mum", "“in 2 hours”"), ("at 8 call mum", "“tonight at 8”"), ("at 8pm", "Say what it should do"),
    ("today at 9am call mum", "09:00 has passed today. Say “tomorrow at 09:00”"), ("today at 4 call mum", "“at 4pm”"), ("at 13pm call mum", "Say a time of day"),
    ("tonight call mum", "“tonight at 8”"), ("on Monday call mum", "Say a time of day, like"),
])
def test_what_is_near_an_everyday_time_is_refused_and_says_what_to_write(text, said):
    with pytest.raises(s.Unclear) as refused:
        read(text)
    assert said in str(refused.value)


@pytest.mark.parametrize("now, text, on, at", [
    ("2026-11-06T23:30", "in 2 hours", "2026-11-07", "01:30"),
    ("2026-12-31T23:30", "at 8pm", "2027-01-01", "20:00"),
    ("2026-11-06T10:00:01", "in 1 minute", "2026-11-06", "10:02"),         # never sooner than was said, and still ahead when it is saved
    ("2026-11-06T19:59:59", "at 8pm", "2026-11-06", "20:00"),
    ("2027-03-14T01:30", "in 1 hour", "2027-03-14", "03:30"),              # the clocks go forward at 2
    ("2027-03-14T03:10", "at 2:30am", "2027-03-15", "02:30"),              # that night it ran at 3:00
    ("2026-11-01T00:30", "in 3 hours", "2026-11-01", "02:30"),             # the clocks go back at 2
])
def test_midnight_and_a_clock_change_are_counted_in_the_owners_zone(now, text, on, at):
    got = s.read(f"{text} call mum", tz=TZ, now=datetime.fromisoformat(now).replace(tzinfo=ZoneInfo(TZ)))
    assert (got.on, got.at) == (on, at)


def test_a_time_the_clock_shows_twice_is_refused_and_not_run_an_hour_early():
    with pytest.raises(s.Unclear, match="comes twice"):
        s.read("in 1 hour call mum", tz=TZ, now=datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo(TZ)))


@pytest.mark.parametrize("text, at, rest", [
    ("remind me to stretch the day after tomorrow at 9", "09:00", "Remind me to stretch"),
    ("remind me to stretch day after tomorrow at 9", "09:00", "Remind me to stretch"),
    ("at 9 the day after tomorrow remind me to stretch", "09:00", "Remind me to stretch"),
    ("remind me at 9pm day after tomorrow to stretch", "21:00", "Remind me to stretch"),
    ("on the day after tomorrow at 9, stretch", "09:00", "Stretch"),
    ("the day-after-tomorrow at 9, stretch", "09:00", "Stretch"),
    ("The day after tomorrow evening at 8 stretch", "20:00", "Stretch"),
])
def test_the_day_after_tomorrow_is_two_days_ahead(text, at, rest):
    assert read(text) == s.Reading(every="once", on="2026-11-08", at=at, rest=rest)


@pytest.mark.parametrize("text, said", [
    ("the day after tomorrow stretch", s.SAY_A_TIME), ("tomorrow stretch", s.SAY_A_TIME),
    *((f"remind me to stretch {when} at 9", "“the day after tomorrow at 9”") for when in (
        "two days after tomorrow", "2 days after tomorrow", "a week after tomorrow", "the day before tomorrow", "a week from tomorrow", "the morning after tomorrow",
        "tomorrow week", "after tomorrow", "before tomorrow", "a week after the day after tomorrow", "the second day after tomorrow",
        "two days after the day after tomorrow", "the day after the day after tomorrow")),
    # The time is today's, so the other day is the instruction's, or a second time.
    *((text, "put the time first and a colon after it") for text in (
        "at 5pm today remind me to pack for tomorrow", "can you remind me at 5pm today to pack for tomorrow", "today at 5pm pack for the day after tomorrow",
        "at 9pm tonight send the daily report", "at 5pm today list what I owe every Monday")),
])
def test_a_day_counted_from_tomorrow_or_beside_today_is_never_guessed(text, said):
    with pytest.raises(s.Unclear) as refused:
        read(text)
    assert said in str(refused.value)


def test_a_day_after_the_colon_of_a_time_today_is_the_instructions():
    assert read("at 5pm today: pack for tomorrow") == s.Reading(every="once", on="2026-11-06", at="17:00", rest="Pack for tomorrow")


@pytest.mark.parametrize("phrase", ["at 9, ", "1, ", "every ", "every monday and ", "on jan 1 ", "morning ", " ", "x times ", "daily ", "in 2 hours ", "at 8pm ", "every a ", "today "])
def test_a_long_hostile_sentence_is_read_or_refused_at_once(phrase):
    """A pattern that backtracks takes minutes here; the bound is loose so a slow machine passes."""
    start = time.perf_counter()
    for opening in ("", "every day at 9", "every monday"):
        with contextlib.suppress(s.Unclear):
            read(opening + phrase * (6000 // len(phrase)) + "!")
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize("year", [2026, 2031])
def test_the_example_date_in_a_refusal_can_be_copied(year):
    now = datetime(year, 12, 30, 10, 0, tzinfo=ZoneInfo(TZ))
    with pytest.raises(s.Unclear) as refused:
        s.read("check the backup", tz=TZ, now=now)
    example = re.findall("“(once on .*?)”", str(refused.value))[0]
    assert s.read(f"{example}, check the backup", tz=TZ, now=now).on > now.strftime("%Y-%m-%d")


def test_a_date_with_no_year_is_the_next_one_in_the_owners_zone():
    assert read("on Nov 6 at 18:00 do the thing").on == "2026-11-06"          # today is still ahead
    assert read("on Nov 5 at 18:00 do the thing").on == "2027-11-05"          # yesterday's is next year's
    assert s.read("tomorrow at 8 go check it", tz="Pacific/Auckland", now=datetime(2026, 11, 6, 23, 0, tzinfo=ZoneInfo("Pacific/Auckland"))).on == "2026-11-07"


@pytest.mark.parametrize("text, said", [
    ("", "Say when it runs"), ("check the backup", "Say when it runs"), ("overnight, file scans", "Say when it runs"),
    ("every day at 7", "Say what it should do"), ("every Friday, list PRs", "Say a time of day"), ("every day at 25:00 do x", "Say a time of day"),
    ("every day at 13pm do x", "Say a time of day"), ("once on 2026-02-30 at 9 do x", "is not a date"),
])
def test_what_it_cannot_read_it_refuses_and_says_what_to_say(text, said):
    with pytest.raises(s.Unclear, match=said):
        read(text)


def test_a_name_is_the_words_of_the_instruction_in_the_grammar_a_task_name_has_and_is_never_cut_inside_a_thought():
    assert s.slug("List PRs I still owe a review") == "list_prs_i_still_owe_a_review", "four words cut it after 'still'"
    assert s.slug("list PRs I still owe a review and draft a short note to the team") == "list_prs_i_still_owe_a_review", "it stops where a second thing starts"
    # An instruction that opens by naming its tool is named for what it does, not cut after the tool ("use_the_filesystem_write_file_tool" read as half a phrase).
    assert s.slug("use the filesystem write_file tool to write the file /mnt/docs/a.txt with one line") == "write_the_file"
    assert s.slug("Use the filesystem write file tool to write the notes") == "write_the_notes"
    assert s.slug("please use the github tool to list my open pull requests") == "list_my_open_pull_requests"
    assert s.slug("summarise /mnt/docs") == "summarise_mnt_docs", "a path ends a name only after the words that say what it is"
    assert s.slug("use the shovel to dig") == "use_the_shovel", "without the word tool it is no tool lead: the name is cut as before"
    assert s.slug("remind me to call Dana") == "remind_me_to_call_dana", "a 'to' that is part of the first thought is not a break"
    assert s.slug("Check the night-build pool and tell me if it passes ninety percent") == "check_the_night_build_pool"
    assert not s.slug("email the team about the plan for the quarter and the next one").endswith(("_the", "_a", "_and", "_of"))
    assert s.slug("give me a two-line summary of what is in my notes for today") == "give_me_a_two_line_summary", "a question word opens a second clause: the name is not cut inside it"
    assert s.slug("tell me what the weather is") == "tell_me_what_the_weather", "a question word inside the first thought is no break"
    assert s.slug("  ---  ") == "task"
    assert s.slug("2 forms by Friday") == "task_2_forms_by_friday"
    assert authored.NAME_GRAMMAR.match(s.slug("Ünïcode wörds and ¡punctuation! " * 5))
    assert len(s.slug("a" * 200)) <= 40


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return tmp_path / authored.STORE


def _fields(**over):
    return {"name": "brief", "task": "Tell me what needs a reply.", "tz": TZ, "ns": "work", **over}


def test_the_owners_words_are_kept_beside_the_task_and_read_back(store):
    authored.create(**_fields(space="work", deliver=["today"], said="every morning at 7, tell me what needs a reply", made_in="Morning triage · Nov 3"))
    kept = authored.read()[0]
    assert (kept["space"], kept["deliver"], kept["made_in"]) == ("work", ["today"], "Morning triage · Nov 3")
    assert authored.about(kept) == {"space": "work", "deliver": ["today"], "said": "every morning at 7, tell me what needs a reply",
                                    "made_in": "Morning triage · Nov 3"}
    assert authored.about(None) == {"space": "", "deliver": [], "said": "", "made_in": ""}
    assert authored.tasks()[0].name == "brief"                      # and the task still loads: nothing that runs it reads the words


def test_a_task_with_none_of_them_carries_none_and_a_blank_is_not_kept(store):
    authored.create(**_fields(space="  ", deliver=[], said="", made_in=""))
    kept = authored.read()[0]
    assert not {"space", "deliver", "said", "made_in"} & set(kept)


@pytest.mark.parametrize("over, said", [
    ({"deliver": ["push"]}, "this build delivers to today"), ({"deliver": "today"}, "must be a list"), ({"deliver": [3]}, "must be a list"),
    ({"space": "Not A Name!"}, "is not a space's name"), ({"said": "x" * 601}, "the most is 600"), ({"made_in": 7}, "must be text"),
])
def test_a_word_the_build_cannot_keep_is_refused_with_a_sentence(store, over, said):
    with pytest.raises(authored.TaskRefused, match=said):
        authored.create(**_fields(**over))
    assert authored.read() == []


def test_deliver_lists_each_place_once(store):
    authored.create(**_fields(deliver=["today", "today"]))
    assert authored.read()[0]["deliver"] == ["today"]


def test_a_task_that_names_no_place_is_delivered_to_today_and_one_that_asks_for_none_is_kept_so(store):
    authored.create(**_fields())
    assert authored.read()[0]["deliver"] == ["today"]
    authored.create(**_fields(name="quiet", deliver=[]))
    assert "deliver" not in next(t for t in authored.read() if t["name"] == "quiet")


def test_check_writes_nothing_and_refuses_a_name_that_is_taken(store):
    got = authored.check(**_fields())
    assert got["name"] == "brief" and not store.exists()
    authored.create(**_fields())
    with pytest.raises(authored.TaskRefused, match="already have a task called 'brief'"):
        authored.check(**_fields())


def test_the_schedule_read_carries_the_words_of_an_authored_task_and_none_for_a_shipped_job(store):
    from core.views import reads

    authored.create(**_fields(space="work", deliver=["today"], said="every day at 7, x", made_in="here"))
    conn = fresh_db(store.parent / "openassist.db")
    jobs = {j["name"]: j for j in reads.schedule_dict(conn)["jobs"]}
    assert (jobs["brief"]["space"], jobs["brief"]["deliver"], jobs["brief"]["said"], jobs["brief"]["made_in"]) == ("work", ["today"], "every day at 7, x", "here")
    shipped = next(j for j in jobs.values() if not j["authored"])
    assert (shipped["space"], shipped["deliver"], shipped["said"], shipped["made_in"]) == ("", [], "", "")
    assert all(len(j["recent"]) <= 12 for j in jobs.values())


def test_a_shipped_jobs_occurrence_is_marked_builtin_and_an_authored_tasks_is_not(store):
    """The mark and the tray's Working group leave upkeep alone and watch the owner's tasks (`docs/specs/feel.md`)."""
    from core.jobs.scheduler import queue as queue_mod
    from core.views import reads

    authored.create(**_fields())
    conn = fresh_db(store.parent / "openassist.db")
    queue_mod.claim(conn, "curate", 1)
    queue_mod.claim(conn, "brief", 1)
    assert {h["job"]: h["builtin"] for h in reads.schedule_dict(conn)["history"]} == {"curate": True, "brief": False}


def _api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    return client


def test_the_route_reads_a_sentence_into_the_fields_a_save_takes_and_writes_nothing(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    got = api.post("/api/v1/schedule/tasks/understand", json={"sentence": "every Friday at 17:00, list PRs I still owe a review", "tz": TZ})
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["when"] == "Fridays at 17:00 America/Los_Angeles"
    assert body["fields"] == {"name": "list_prs_i_still_owe_a_review", "task": "List PRs I still owe a review", "every": "week", "on": "fri", "at": "17:00",
                              "tz": TZ, "said": "every Friday at 17:00, list PRs I still owe a review", "deliver": ["today"]}
    assert not (tmp_path / authored.STORE).exists()
    # what it returned is what a save accepts, and the task is born off
    made = api.post("/api/v1/schedule/tasks", json=body["fields"])
    assert made.status_code == 201 and made.json()["enabled"] is False
    # the same sentence again finds its name taken and takes the next
    again = api.post("/api/v1/schedule/tasks/understand", json={"sentence": "every Friday at 17:00, list PRs I still owe a review", "tz": TZ})
    assert again.json()["fields"]["name"] == "list_prs_i_still_owe_a_review_2"


@pytest.mark.parametrize("body, status, error", [
    ({"sentence": "check the backup", "tz": TZ}, 400, "unclear"), ({"sentence": "every day at 7 x", "tz": ""}, 400, "bad_value"),
    ({"sentence": "every day at 7 do x", "tz": "Mars/Olympus"}, 400, "bad_value"), ({"sentence": "x" * 601, "tz": TZ}, 400, "too_long"),
    ({"tz": TZ}, 400, "unclear"),
])
def test_the_route_refuses_what_it_cannot_read_in_one_shape(tmp_path, monkeypatch, body, status, error):
    got = _api(tmp_path, monkeypatch).post("/api/v1/schedule/tasks/understand", json=body)
    assert got.status_code == status and got.json()["error"] == error and got.json()["detail"]


def test_a_runs_read_can_ask_for_one_jobs_runs(tmp_path, monkeypatch):
    import sqlite3

    api = _api(tmp_path, monkeypatch)
    conn = sqlite3.connect(tmp_path / "openassist.db")
    for i, job in enumerate(["brief", "brief", "other", None]):
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, job) VALUES (?,?,?,?,?,?,?,?)",
                     (f"t{i}", "x", "work", "cheap", "test", 1000 + i, "ok", job))
    conn.commit()
    conn.close()
    got = api.get("/api/v1/runs", params={"job": "brief"}).json()["items"]
    assert [r["trace_id"] for r in got] == ["t1", "t0"]
    assert len(api.get("/api/v1/runs").json()["items"]) == 4


def test_a_quoted_phrase_is_in_a_name_whole_or_not_at_all_and_a_clause_ends_a_name():
    """'write the line "note park a" to /mnt/...' was named `write_the_line_note_park`, which ends inside what was quoted."""
    assert s.slug('use the filesystem write_file tool to write the line "note park a" to /mnt/docs/note-park-a.txt') == "write_the_line_note_park_a"
    assert s.slug('send the "quarterly numbers for the whole of the team this time" to Dana') == "send_the", "a quote that does not fit is left out, not halved"
    assert s.slug("check the backup pool, then tell me if it fails") == "check_the_backup_pool", "a clause that ends in a comma is a thought of its own"
    assert s.slug("remind me, to call Dana") == "remind_me_to_call_dana", "a comma inside the first two words says nothing yet"
    assert authored.NAME_GRAMMAR.match(s.slug('say "Ünïcode wörds" and ¡punctuation! ' * 4))


def test_a_name_another_task_has_is_told_apart_by_what_the_instruction_goes_on_to_say_and_only_the_same_instruction_is_numbered():
    taken = s.slug("write the file /mnt/docs/a.txt with one line")
    assert taken == "write_the_file"
    other = s.names("write the file /mnt/docs/b.txt with one line")
    assert other[:2] == ["write_the_file", "write_the_file_b_txt_with_one_line"], "a path is its last part, and the words after it follow"
    assert [n for n in other if n.endswith("_2")] == ["write_the_file_2"]
    again = s.names("write the file /mnt/docs/a.txt with one line", distinct=False)
    assert again[:2] == ["write_the_file", "write_the_file_2"], "the same instruction filed again is a second copy, so it is numbered"
    assert s.names("list the open parity pull requests for me")[1] == "list_the_open_parity_pull_requests_2", "no longer name exists, so the number is all there is"
    assert all(authored.NAME_GRAMMAR.match(n) and len(n) <= 40 for n in other)


@pytest.mark.parametrize("rest, words, plain", [
    ("Remind me to call mum", "Call mum", True),
    ("remind me to renew the passport, it is in the drawer", "Renew the passport, it is in the drawer", True),
    ("Remind me to buy milk and eggs", "Buy milk and eggs", True),
    ("Remind me to call Dr. Park", "Call Dr. Park", True),
    ("Remind me to check my mail and summarise it", "Check my mail and summarise it", False),
    ("Remind me to leave, then tell me the weather", "Leave, then tell me the weather", False),
    ("Remind me to take an umbrella if it rains", "Take an umbrella if it rains", False),
    ("Remind me to pay the rent. List what else is due", "Pay the rent. List what else is due", False),
])
def test_remind_me_to_is_a_reminder_and_says_whether_the_words_alone_are_enough(rest, words, plain):
    assert s.reminder(rest) == (words, plain)


@pytest.mark.parametrize("rest", [
    "Remind me what is due and summarise it", "Remind me about dinner", "Remind me of the rent", "Remind me to", "List my open tasks",
    "Tell me to remind me to call mum", "Remind Dana to call mum",
])
def test_anything_else_is_no_reminder(rest):
    assert s.reminder(rest) is None


def _understood(api, sentence):
    got = api.post("/api/v1/schedule/tasks/understand", json={"sentence": sentence, "tz": TZ})
    assert got.status_code == 200, got.text
    return got.json()


def test_the_route_reads_a_typed_reminder_beside_the_ai_task_and_a_save_starts_it_with_no_card(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    body = _understood(api, "remind me to call mum tomorrow at 9am")
    assert body["fields"]["task"] == "Remind me to call mum" and "kind" not in body["fields"], "the AI task is still there to choose"
    reminder = body["reminder"]
    assert reminder["plain"] is True and reminder["when"] == body["when"]
    assert reminder["fields"] == {**body["fields"], "name": "call_mum", "task": "Call mum", "kind": "reminder"}
    assert not (tmp_path / authored.STORE).exists()
    made = api.post("/api/v1/schedule/tasks", json=reminder["fields"])
    assert made.status_code == 201 and made.json()["enabled"] is True and made.json()["approval"] is None
    job = next(j for j in api.get("/api/v1/schedule").json()["jobs"] if j["name"] == "call_mum")
    assert job["enabled"] is True and job["kind"] == "reminder" and "budget_usd" not in job, "it calls no model, so it has no budget to show"
    assert _understood(api, "remind me to call mum tomorrow at 9am")["reminder"]["fields"]["name"] == "call_mum_2"


def test_the_route_keeps_the_ai_task_when_the_words_alone_may_not_be_enough(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    assert "reminder" not in _understood(api, "every day at 8, remind me what is due and summarise it")
    assert _understood(api, "every day at 8, remind me to check my mail and summarise it")["reminder"]["plain"] is False
