"""The watch runner (`app/watch.py`): each rule is read on its clock, only while its tool stands."""

from __future__ import annotations

import itertools
from collections.abc import Mapping
from typing import Any

import pytest

from core.db import migrate as migrations
from core.plugins.ports import Read, Standing
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app import watch
from core.spaces.domain.manifest import parse
from core.spaces.ports import Result
from tests.doubles import fresh_db
from tests.spaces.test_manifest import HOMELAB, MINIMAL

MINUTE = 60_000
LISTING = {"entries": ["notes.md", "todo.md"]}
#: The exit's example: a filesystem watch, on a 15 minute clock, and a second rule on a tool that asks.
FILES = {
    "name": "files", "title": "Files", "icon": "folder", "memory": {"area": "files"},
    "watch": [{"id": "listing", "plugin": "filesystem", "tool": "list_directory", "args": {"path": "/mnt/notes"}, "every": "15m"},
              {"id": "write", "plugin": "filesystem", "tool": "write_file", "args": {}, "every": "5m"}],
    "blocks": [{"id": "listing", "kind": "list", "from": "listing", "columns": ["entries"]}],
}


class Reads:
    """`Reads` as the plugins' adapter answers it: what stands, what a read answers, and every read it was asked for."""

    def __init__(self) -> None:
        self.off: dict[str, str] = {}
        self.answer: Read = Read(LISTING)
        self.asked: list[tuple[str, str, Mapping[str, Any], str]] = []

    def standing(self, plugin: str, tool: str) -> Standing:
        return Standing(False, self.off[tool]) if tool in self.off else Standing(True)

    def read(self, plugin: str, tool: str, args: Mapping[str, Any], *, on_behalf: str) -> Read:
        self.asked.append((plugin, tool, args, on_behalf))
        return self.answer


class Clock:
    def __init__(self, at: int = 100 * MINUTE) -> None:
        self.at = at

    def __call__(self) -> int:
        return self.at

    def pass_(self, minutes: int) -> None:
        self.at += minutes * MINUTE


@pytest.fixture()
def tables(tmp_path):
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return SqliteSpaces(lambda: migrations.connect(path)), SqliteResults(lambda: migrations.connect(path))


@pytest.fixture()
def spaces(tables):
    return tables[0]


@pytest.fixture()
def results(tables):
    return tables[1]


@pytest.fixture()
def reads() -> Reads:
    return Reads()


@pytest.fixture()
def clock() -> Clock:
    return Clock()


def good(rule: str, at: int) -> Result:
    return Result(rule, LISTING, "", at, at)


def run(spaces, results, reads, clock, **more):
    return watch.run_due(spaces, results, reads, clock=clock, **more)


def test_a_filesystem_watch_is_read_when_installed_and_again_each_time_its_clock_comes_round(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    first = run(spaces, results, reads, clock)
    assert first == [watch.Ran("files", "listing", "")]
    assert results.of("files")["listing"] == Result("listing", LISTING, "", clock.at, clock.at)
    assert reads.asked == [("filesystem", "list_directory", {"path": "/mnt/notes"}, "files:listing")]

    clock.pass_(14)
    assert run(spaces, results, reads, clock) == [] and len(reads.asked) == 1, "fourteen minutes in a fifteen minute rule: not yet"
    clock.pass_(1)
    reads.answer = Read({"entries": ["notes.md", "todo.md", "ideas.md"]})
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", "")]
    assert results.of("files")["listing"] == Result("listing", {"entries": ["notes.md", "todo.md", "ideas.md"]}, "", clock.at, clock.at)
    assert len(reads.asked) == 2


def test_a_rule_on_a_tool_that_is_off_is_not_read_and_leaves_no_row(spaces, results, reads, clock):
    reads.off["write_file"] = "write_file is not a read"
    spaces.save(parse(FILES), "checked:files")
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", "")]
    assert [row[1] for row in reads.asked] == ["list_directory"] and set(results.of("files")) == {"listing"}
    clock.pass_(60)
    run(spaces, results, reads, clock)
    assert [row[1] for row in reads.asked] == ["list_directory", "list_directory"], "an hour on, the off rule is still not asked for"


def test_a_result_the_owner_took_back_is_deleted_at_rest_and_not_only_withheld(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    run(spaces, results, reads, clock)
    assert "listing" in results.of("files")
    reads.off["list_directory"] = "list_directory is set to Ask"
    assert run(spaces, results, reads, clock) == [] and results.of("files") == {}, "the pass that finds the read taken back removes what it left"
    del reads.off["list_directory"]
    clock.pass_(1)
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", "")], "put back to Allow it is read again at once, not after an interval"


def test_a_rule_that_is_off_does_not_take_a_slot_from_one_that_is_on(spaces, results, reads, clock):
    """The longest-waiting rule goes first; an off rule is never queued, or two of them would starve every rule behind."""
    rules = [{"id": f"r{n}", "plugin": "p", "tool": f"t{n}", "args": {}, "every": "5m"} for n in range(4)]
    spaces.save(parse({**MINIMAL, "watch": rules}), "checked:notes")
    reads.off = {"t0": "no", "t1": "no"}
    assert [r.rule for r in run(spaces, results, reads, clock)] == ["r2", "r3"]


def test_the_longest_waiting_rule_goes_first_and_a_pass_reads_at_most_the_limit(spaces, results, reads, clock):
    rules = [{"id": f"r{n}", "plugin": "p", "tool": f"t{n}", "args": {}, "every": "5m"} for n in range(3)]
    spaces.save(parse({**MINIMAL, "watch": rules}), "checked:notes")
    results.keep("notes", good("r0", clock.at - 20 * MINUTE))
    results.keep("notes", good("r1", clock.at - 30 * MINUTE))
    assert watch.PER_PASS == 2
    assert [r.rule for r in run(spaces, results, reads, clock)] == ["r2", "r1"], "never read (r2), then the oldest (r1); r0 waits"
    assert [r.rule for r in run(spaces, results, reads, clock)] == ["r0"]


def test_a_read_that_failed_keeps_its_sentence_and_is_tried_again_after_twice_its_clock_and_not_sooner(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    reads.answer = Read(None, "list_directory on filesystem did not answer: the call took too long")
    sentence = "list_directory on filesystem did not answer: the call took too long"
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", sentence)]
    assert results.of("files")["listing"] == Result("listing", None, sentence, clock.at, None, 1)
    clock.pass_(5)
    assert run(spaces, results, reads, clock) == [] and len(reads.asked) == 1, "a connector that is down is not asked again on its own clock"
    clock.pass_(10)
    assert run(spaces, results, reads, clock) == [] and len(reads.asked) == 1, "fifteen minutes on a fifteen minute rule that failed: its wait is thirty"
    clock.pass_(15)
    reads.answer = Read(LISTING)
    run(spaces, results, reads, clock)
    assert results.of("files")["listing"] == Result("listing", LISTING, "", clock.at, clock.at)


def test_a_read_that_fails_after_a_good_one_leaves_the_last_good_data_standing_beside_its_sentence(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    run(spaces, results, reads, clock)
    good_at = clock.at
    clock.pass_(15)
    reads.answer = Read(None, "the call took too long")
    run(spaces, results, reads, clock)
    assert results.of("files")["listing"] == Result("listing", LISTING, "the call took too long", clock.at, good_at, 1), (
        "one transient failure does not blank the block: the data of the first run, the sentence and time of the second")
    clock.pass_(30)
    reads.answer = Read(None, "the call took too long again")
    run(spaces, results, reads, clock)
    assert results.of("files")["listing"].read_ms == good_at, "and the data keeps the time it was read, however many runs fail after it"


def test_a_read_that_answers_nothing_and_says_nothing_is_still_a_failure_with_a_sentence(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    reads.answer = Read(None, "")
    run(spaces, results, reads, clock)
    assert results.of("files")["listing"].data is None and "list_directory answered nothing a widget can read" in results.of("files")["listing"].error


def test_a_failure_sentence_is_cut_to_2_kib_so_a_plugins_megabyte_of_error_text_is_not_kept(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    reads.answer = Read(None, "x" * (1024 * 1024))
    run(spaces, results, reads, clock)
    assert len(results.of("files")["listing"].error.encode()) == watch.ERROR_MAX == 2048


def test_a_result_over_64_kib_is_kept_as_the_error_saying_so_and_the_last_good_data_stays(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    reads.answer = Read({"entries": ["x" * 1024] * 65})
    run(spaces, results, reads, clock)
    kept = results.of("files")["listing"]
    assert kept.data is None and "over the 64 KiB a space keeps of a result" in kept.error and "list_directory answered 65 KiB" in kept.error
    reads.answer = Read({"entries": ["x" * 1024] * 60})
    clock.pass_(30)                                       # the failed read waits twice its clock
    run(spaces, results, reads, clock)
    assert results.of("files")["listing"].data is not None, "just under the cap is kept"
    reads.answer = Read({"entries": ["x" * 1024] * 65})
    clock.pass_(15)
    run(spaces, results, reads, clock)
    assert results.of("files")["listing"].data == {"entries": ["x" * 1024] * 60}, "an oversize answer does not replace the last good one"


@pytest.mark.parametrize("number", [float("nan"), float("inf")], ids=["nan", "infinity"])
def test_an_answer_with_a_number_json_cannot_carry_is_a_failure_and_never_stored(spaces, results, reads, clock, number):
    """It would be stored and the blocks page would answer 500 for the whole space until the rule was read again."""
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    run(spaces, results, reads, clock)
    clock.pass_(15)
    reads.answer = Read({"entries": [number]})
    assert [r.says for r in run(spaces, results, reads, clock)] == ["list_directory answered a number or a character JSON cannot carry (NaN, infinity or a lone surrogate), so it was not kept."]
    assert results.of("files")["listing"].data == LISTING, "the last good data stays, beside the sentence"


def test_an_answer_with_a_lone_surrogate_is_a_failure_and_never_stored(spaces, results, reads, clock):
    """Its page would be a 500 on the response's own UTF-8 encode for as long as the row stayed."""
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    run(spaces, results, reads, clock)
    clock.pass_(15)
    reads.answer = Read({"entries": ["a\ud800b"]})
    (ran,) = run(spaces, results, reads, clock)
    assert "lone surrogate" in ran.says
    assert results.of("files")["listing"].data == LISTING


def test_a_read_that_raises_despite_its_contract_is_kept_as_a_failure_and_does_not_starve_the_rest(spaces, results, reads, clock):
    rules = [{"id": f"r{n}", "plugin": "p", "tool": f"t{n}", "args": {}, "every": "5m"} for n in range(3)]
    spaces.save(parse({**MINIMAL, "watch": rules}), "checked:notes")
    real = reads.read

    def read(plugin, tool, args, *, on_behalf):
        if tool == "t0":
            raise RuntimeError("connector words that do not belong in a table")
        return real(plugin, tool, args, on_behalf=on_behalf)

    reads.read = read                                                                             # type: ignore[method-assign]
    assert [r.rule for r in run(spaces, results, reads, clock)] == ["r0", "r1"]
    kept = results.of("notes")
    assert kept["r0"].error == "t0: the read stopped on an error (RuntimeError)." and "connector words" not in kept["r0"].error
    clock.pass_(1)
    assert [r.rule for r in run(spaces, results, reads, clock)] == ["r2"], "r0 is tried again after its interval, not at every tick ahead of the rest"


def test_no_second_read_starts_once_the_first_has_used_the_pass_budget(spaces, results, reads):
    rules = [{"id": f"r{n}", "plugin": "p", "tool": f"t{n}", "args": {}, "every": "5m"} for n in range(3)]
    spaces.save(parse({**MINIMAL, "watch": rules}), "checked:notes")
    ticks = itertools.count(1_000_000, 31_000)
    clock = lambda: next(ticks)                                                                   # noqa: E731
    ran = watch.run_due(spaces, results, reads, clock=clock, limit=3)
    assert [r.rule for r in ran] == ["r0"], "the first read took 31 s of a 30 s budget: the pass ends there"
    ticks = itertools.count(5_000_000, 100)
    assert len(watch.run_due(spaces, results, reads, clock=lambda: next(ticks), limit=3)) == 3, "quick reads go on, up to the other bound"


def test_a_read_in_flight_across_a_reinstall_is_not_kept_under_the_new_rule(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    real = reads.read

    def read_then_reinstall(plugin, tool, args, *, on_behalf):
        got = real(plugin, tool, args, on_behalf=on_behalf)
        spaces.save(parse({**FILES, "watch": [{**FILES["watch"][0], "tool": "list_directory_with_sizes"}]}), "checked:files")
        return got

    reads.read = read_then_reinstall                                                              # type: ignore[method-assign]
    assert run(spaces, results, reads, clock) == [] and results.of("files") == {}


def test_a_clock_that_moved_back_does_not_leave_a_result_waiting_for_the_future(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": FILES["watch"][:1]}), "checked:files")
    results.keep("files", good("listing", clock.at + 24 * 60 * MINUTE))
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", "")]


def test_the_rules_of_every_installed_space_are_read_each_as_its_own(spaces, results, reads, clock):
    spaces.save(parse(HOMELAB), "checked:homelab")
    spaces.save(parse({**FILES, "name": "garage", "memory": {"area": "garage"}, "watch": FILES["watch"][:1]}), "checked:garage")
    assert {(r.space, r.rule) for r in run(spaces, results, reads, clock)} == {("homelab", "hosts"), ("garage", "listing")}
    assert sorted(row[3] for row in reads.asked) == ["garage:listing", "homelab:hosts"]


def test_a_space_with_no_rules_and_an_install_with_no_spaces_read_nothing(spaces, results, reads, clock):
    assert run(spaces, results, reads, clock) == []
    spaces.save(parse(MINIMAL), "checked:notes")
    assert run(spaces, results, reads, clock) == [] and reads.asked == []


@pytest.mark.parametrize(("every", "last", "now", "is_due"), [
    ("15m", None, 0, True), ("15m", 0, 14 * MINUTE, False), ("15m", 0, 15 * MINUTE, True), ("5m", 100, 50, True), ("24h", 0, 23 * 60 * MINUTE, False),
])
def test_when_a_rule_is_due(every, last, now, is_due):
    rule = parse({**HOMELAB, "watch": [{**HOMELAB["watch"][0], "every": every}]}).watch[0]
    assert watch.due(rule, None if last is None else Result("hosts", LISTING, "", last), now) is is_due


def test_the_clock_stamps_each_result_when_its_read_ended_not_when_the_pass_began(spaces, results, reads):
    rules = [{"id": f"r{n}", "plugin": "p", "tool": f"t{n}", "args": {}, "every": "5m"} for n in range(2)]
    spaces.save(parse({**MINIMAL, "watch": rules}), "checked:notes")
    ticks = itertools.count(1_000_000, 7_000)
    run_clock = lambda: next(ticks)                                                                          # noqa: E731
    watch.run_due(spaces, results, reads, clock=run_clock)
    kept = results.of("notes")
    assert sorted(r.at_ms for r in kept.values()) == [1_007_000, 1_021_000], "the budget check between the two reads takes a tick of its own"


def _fail_until_due(spaces, results, reads, clock, rule_id="listing"):
    """Fail the rule once, then wait until it is read again and return how many minutes that took."""
    reads.answer = Read(None, "the call took too long")
    waited = 0
    asked = len(reads.asked)
    run(spaces, results, reads, clock)
    while len(reads.asked) == asked + 1 and waited < 24 * 60:
        clock.pass_(1)
        waited += 1
        run(spaces, results, reads, clock)
    return waited


def test_a_rule_that_keeps_failing_waits_twice_as_long_each_time_up_to_the_cap(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": [{**FILES["watch"][0], "every": "5m"}]}), "checked:files")
    reads.answer = Read(None, "the call took too long")
    waits = []
    for _ in range(9):
        run(spaces, results, reads, clock)
        fails = results.of("files")["listing"].fails
        before = len(reads.asked)
        minutes = 0
        while len(reads.asked) == before and minutes < 24 * 60:
            clock.pass_(1)
            minutes += 1
            run(spaces, results, reads, clock)
        waits.append((fails, minutes))
    assert waits[:5] == [(1, 10), (2, 20), (3, 40), (4, 80), (5, 160)]
    assert all(m == watch.BACKOFF_CAP_S // 60 for _, m in waits[-3:]), waits
    assert watch.BACKOFF_CAP_S == 6 * 3600


def test_one_good_read_puts_the_rule_back_on_its_own_clock(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": [{**FILES["watch"][0], "every": "5m"}]}), "checked:files")
    reads.answer = Read(None, "the call took too long")
    for _ in range(3):
        run(spaces, results, reads, clock)
        clock.pass_(24 * 60)
    assert results.of("files")["listing"].fails == 3
    reads.answer = Read(LISTING)
    run(spaces, results, reads, clock)
    assert results.of("files")["listing"].fails == 0
    clock.pass_(5)
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", "")], "five minutes on a five minute rule that works"


@pytest.mark.parametrize(("every", "fails", "seconds"), [
    ("5m", 0, 300), ("5m", 1, 600), ("5m", 3, 2400), ("5m", 12, 6 * 3600), ("5m", 500, 6 * 3600), ("24h", 3, 24 * 3600),
])
def test_how_long_a_rule_waits(every, fails, seconds):
    rule = parse({**HOMELAB, "watch": [{**HOMELAB["watch"][0], "every": every}]}).watch[0]
    assert watch.wait_s(rule, fails) == seconds


def test_a_failing_rule_says_when_it_is_read_next(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": [{**FILES["watch"][0], "every": "5m"}]}), "checked:files")
    reads.answer = Read(None, "the call took too long")
    run(spaces, results, reads, clock)
    last = results.of("files")["listing"]
    rule = spaces.installed()[0].space.watch[0]
    assert watch.retry_at_ms(rule, last) == last.at_ms + 10 * MINUTE
    assert watch.retry_at_ms(rule, good("listing", clock.at)) is None
    assert watch.retry_at_ms(rule, None) is None


def _failing(spaces, results, reads, clock, rule_every="5m"):
    """`files`' one rule, read well once and then failing, so it holds data and a wait of ten minutes."""
    spaces.save(parse({**FILES, "watch": [{**FILES["watch"][0], "every": rule_every}]}), "checked:files")
    run(spaces, results, reads, clock)
    reads.answer = Read(None, "the call took too long")
    clock.pass_(5)
    run(spaces, results, reads, clock)
    clock.pass_(1)
    reads.answer = Read(LISTING)
    assert run(spaces, results, reads, clock) == [], "ten minutes after a failure on a five minute rule: not yet"


def test_a_rearmed_rule_is_read_at_the_next_pass_keeps_its_last_good_data_and_says_no_wait(spaces, results, reads, clock):
    _failing(spaces, results, reads, clock)
    assert results.rearm("files", "listing") is True
    kept = results.of("files")["listing"]
    assert kept.data == LISTING and kept.error and kept.fails == 0 and kept.at_ms == 0
    assert watch.retry_at_ms(spaces.installed()[0].space.watch[0], kept) is None
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", "")]
    assert results.of("files")["listing"].error == ""


def test_rearming_leaves_a_rule_that_has_not_failed_and_every_rule_it_was_not_asked_for(spaces, results, reads, clock):
    spaces.save(parse(FILES), "checked:files")
    run(spaces, results, reads, clock)
    before = results.of("files")
    assert [results.rearm("files", "listing"), results.rearm("files", "no-such-rule"), results.rearm("no-such-space", "listing")] == [False, False, False]
    assert results.of("files") == before, "a rule that did not fail keeps its clock"


def test_every_failing_rule_of_a_plugin_is_rearmed_in_every_space_and_no_other(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": [FILES["watch"][0], {**FILES["watch"][0], "id": "other", "plugin": "elsewhere"}]}), "checked:files")
    spaces.save(parse({**FILES, "name": "more", "title": "More", "watch": [{**FILES["watch"][0], "id": "again"}],
                       "blocks": [{**FILES["blocks"][0], "from": "again"}]}), "checked:more")
    reads.answer = Read(None, "the call took too long")
    run(spaces, results, reads, clock, limit=9)
    assert watch.rearm_plugin(spaces, results, "filesystem") == 2, "the two rules that failed; the one on another connector is not asked"
    assert [(s, r) for s in ("files", "more") for r, k in results.of(s).items() if k.at_ms == 0] == [("files", "listing"), ("more", "again")]
    assert results.of("files")["other"].at_ms != 0


BAD_CREDENTIALS = "list_directory reported a failure: GET [link removed]: 401 Bad credentials []"


def test_a_rule_whose_key_is_rejected_twice_in_a_row_is_paused_until_rearmed_and_says_so_once(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": [{**FILES["watch"][0], "every": "5m"}]}), "checked:files")
    reads.answer = Read(None, BAD_CREDENTIALS)
    first = run(spaces, results, reads, clock)
    clock.pass_(24 * 60)
    second = run(spaces, results, reads, clock)
    assert [r.paused for r in first + second] == [False, True], "the second refusal in a row pauses the rule, and says it did"
    assert second[0].plugin == "filesystem" and second[0].tool == "list_directory"

    for _ in range(3):
        clock.pass_(24 * 60)
        assert run(spaces, results, reads, clock) == [], "a paused rule is not read again"
    assert len(reads.asked) == 2

    results.rearm("files", "listing")                    # a new key stored for the plugin (`rearm_rules_of`)
    reads.answer = Read(LISTING)
    assert run(spaces, results, reads, clock) == [watch.Ran("files", "listing", "", "filesystem", "list_directory")]


def test_a_slow_rule_is_never_paused_however_often_it_fails(spaces, results, reads, clock):
    spaces.save(parse({**FILES, "watch": [{**FILES["watch"][0], "every": "5m"}]}), "checked:files")
    reads.answer = Read(None, "the call took too long")
    for _ in range(4):
        assert not any(r.paused for r in run(spaces, results, reads, clock))
        clock.pass_(24 * 60)
    assert len(reads.asked) == 4
