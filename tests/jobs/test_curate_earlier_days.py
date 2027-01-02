"""The nightly run goes back to an earlier day whose facts did not all fit its limit (#246)."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from core.inference.model import ChatResult
from core.jobs import builtin as builtin_mod
from core.memory.adapters import clock as clock_mod
from core.memory.adapters import folder
from tests.doubles import fresh_db, use_job_model, write_note

WORDS = "ant bee cat dog elk fox gnu hen ibis jay koi lark mole newt owl pig quail rat seal toad".split()
FACTS = [f"{word.title()} {word}house {word}field costs {i}" for i, word in enumerate(WORDS, start=10)]


class Files:
    """A model that proposes every fact it is shown, in `area` when one is given, but for the ones in `declines`; `asked` is the facts of each curation ask."""

    provider = "ollama-local"

    def __init__(self, area: str = "", declines: tuple[str, ...] = (), supersede: tuple[dict, ...] = ()):
        self.area, self.declines, self.supersede, self.asked = area, declines, supersede, []

    def chat(self, messages, **kwargs):
        told = str(messages[-1]["content"])
        shown = re.findall(r"^(D\d+): (.*)$", told.partition("The day's claims:")[2], re.M)
        if shown:
            self.asked.append([text for _, text in shown])
        plan = {"supersede": list(self.supersede), "promote": [
            {"from": ref, "claim": text, "quote": text, **({"area": self.area} if self.area else {})}
            for ref, text in shown if text not in self.declines]}
        return ChatResult(text=json.dumps(plan), model="scripted", provider=self.provider, tokens_in=10, tokens_out=10)


@pytest.fixture
def night(tmp_path, monkeypatch):
    """`night("2026-09-24", model)` is the clock's own run, unattended, on the night after that day."""
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")

    def run(yesterday: str, model):
        monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: yesterday)
        use_job_model(monkeypatch, model)
        model.asked = []
        return builtin_mod.run_curate_job(conn, SimpleNamespace(name=builtin_mod.CURATE_JOB, tier="cheap", task="curate"))

    run.conn = conn
    yield run
    conn.close()


def _day(day: str, *facts: str) -> None:
    write_note(folder.daily_path(day), f"# {day}\n" + "\n".join(f"- {f} — [own] you, chat, {day}" for f in facts))


def _filed(path: str = folder.MEMORY_FILE) -> list[str]:
    return [c.text for c in folder.claims(path) if not c.struck]


@pytest.mark.parametrize(("area", "path"), [("", folder.MEMORY_FILE), ("money", "memory/areas/money.md")])
def test_a_day_with_20_facts_is_fully_filed_after_two_nights(night, area, path):
    model = Files(area)
    _day("2026-09-23", *FACTS)
    first = night("2026-09-23", model)
    assert len(_filed(path)) == 12 and "8 more durable claim(s) of 2026-09-23 left for the next run" in first.detail
    second = night("2026-09-24", model)
    assert sorted(_filed(path)) == sorted(FACTS)
    assert second.status == "ok" and "nothing to curate in memory/2026-09-24.md · from memory/2026-09-23.md: promoted" in second.detail
    night("2026-09-25", model)
    assert model.asked == [], "a finished day is not read again"


def test_a_fact_the_model_turned_down_does_not_bring_its_day_back(night):
    model = Files(declines=(FACTS[0], FACTS[19]))
    _day("2026-09-23", *FACTS)
    night("2026-09-23", model)
    night("2026-09-24", model)
    assert sorted(_filed()) == sorted(FACTS[1:19])
    night("2026-09-25", model)
    assert model.asked == []


def test_a_quiet_install_asks_the_model_nothing_more(night):
    model = Files()
    _day("2026-09-23", *FACTS[:3])
    night("2026-09-23", model)
    assert sum(map(len, model.asked)) == 3
    assert night("2026-09-24", model).status == "ok" and model.asked == []


def test_yesterday_comes_first_and_both_days_share_one_nights_limit(night):
    model = Files()
    _day("2026-09-23", *FACTS[:14])
    night("2026-09-23", model)
    _day("2026-09-24", *FACTS[14:], *(f"{w.title()} {w}roof {w}lane weighs 9" for w in WORDS[:5]))
    second = night("2026-09-24", model)
    assert len(_filed()) == 12 + 11 + 1, "eleven of yesterday's, and the one place left goes to the day before"
    assert "1 more durable claim(s) of 2026-09-23 left for the next run" in second.detail
    night("2026-09-25", model)
    assert set(FACTS) <= set(_filed())


def test_a_full_night_reads_no_earlier_day_and_it_is_not_forgotten(night):
    model = Files()
    _day("2026-09-23", *FACTS[:13])
    night("2026-09-23", model)
    _day("2026-09-24", *(f"{w.title()} {w}roof {w}lane weighs 9" for w in WORDS[:12]))
    assert "2026-09-23" not in night("2026-09-24", model).detail.replace("2026-09-24", "")
    night("2026-09-25", model)
    assert len(_filed()) == 25


def test_an_earlier_day_is_looked_for_one_week_back_and_no_further(night):
    for last, asked in (("2026-09-30", True), ("2026-10-01", False)):
        write_note(folder.MEMORY_FILE, "# MEMORY\n")
        _day("2026-09-23", *FACTS[:13])
        model = Files()
        night("2026-09-23", model)
        night(last, model)
        assert bool(model.asked) is asked, last


def test_a_model_that_fails_on_the_earlier_day_costs_yesterday_nothing_and_it_is_read_again(night):
    model = Files()
    _day("2026-09-23", *FACTS[:13])
    night("2026-09-23", model)

    class Fails(Files):
        def chat(self, messages, **kwargs):
            if "Mole molehouse" in str(messages[-1]["content"]).partition("The day's claims:")[2]:
                raise RuntimeError("connection refused")
            return super().chat(messages, **kwargs)

    _day("2026-09-24", "The NAS is called wrenlow")
    outcome = night("2026-09-24", Fails())
    assert outcome.status == "ok" and "2026-09-23 not finished: " in outcome.detail
    assert "The NAS is called wrenlow" in _filed() and len(_filed()) == 13
    night("2026-09-25", model)
    assert len(_filed()) == 14


def test_a_fact_struck_since_stays_out_when_its_day_is_read_again(night):
    model = Files()
    _day("2026-09-23", *FACTS[:14])
    night("2026-09-23", model)
    path = folder.daily_path("2026-09-23")
    write_note(path, folder.read(path).replace(f"- {FACTS[13]} — [own] you, chat, 2026-09-23",
                                               f"- ~~{FACTS[13]} — [own] you, chat, 2026-09-23~~ superseded 2026-09-24"))
    night("2026-09-24", model)
    assert sorted(_filed()) == sorted(FACTS[:13])


OLDER, NEWER = "The mortgage is 410000 at Crestline", "The mortgage is 395000 at Crestline"


@pytest.mark.parametrize("area", ["", "money"])
def test_an_older_fact_read_late_does_not_replace_what_was_said_since(night, area):
    path = "memory/areas/money.md" if area else folder.MEMORY_FILE
    _day("2026-09-23", *FACTS[:12], OLDER)
    night("2026-09-23", Files(area))
    _day("2026-09-24", NEWER)
    supersede = () if area else tuple({"memory": f"M{i}", "by": "D1"} for i in range(1, 14))
    night("2026-09-24", Files(area, supersede=supersede))
    assert NEWER in _filed(path) and OLDER not in _filed(path) and len(_filed(path)) == 13
    if area:
        assert "as_of: 2026-09-24" in folder.read(path)


ROOFS = [f"{w.title()} {w}roof {w}lane weighs 9" for w in WORDS[:5]]


def test_the_one_day_command_reads_only_its_day_and_never_an_earlier_one(night, monkeypatch):
    """`openassist memory curate` is one day's work: the catch-up belongs to the clock's own run."""
    model = Files()
    _day("2026-09-23", *FACTS[:13])
    night("2026-09-23", model)
    _day("2026-09-24", "The NAS is called wrenlow")
    monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: "2026-09-24")
    model.asked = []
    outcome = builtin_mod.curate_now(night.conn, attended=True)
    assert outcome.status == "ok" and sum(map(len, model.asked)) == 1, model.asked
    assert FACTS[12] not in _filed()


def test_a_day_left_with_no_live_fact_is_finished_and_the_next_night_moves_on_to_an_older_one(night):
    """Its last line says nothing to curate, not `from` the day: read as unfinished, it would take the night's one catch-up slot until it aged out."""
    model = Files()
    _day("2026-09-22", *FACTS[:13])
    night("2026-09-22", model)
    _day("2026-09-23", *ROOFS, *(f"{w.title()} {w}pond {w}path weighs 7" for w in WORDS[5:13]))
    night("2026-09-23", model)
    write_note(folder.daily_path("2026-09-23"), "# 2026-09-23\n")             # nothing live in it any more
    assert "nothing to curate in memory/2026-09-23.md" in night("2026-09-24", model).detail
    night("2026-09-25", model)
    assert sum(map(len, model.asked)) == 1 and FACTS[12] in _filed()


def test_an_unrelated_proposal_against_a_newer_line_does_not_drop_a_fact_read_late(night):
    model = Files()
    _day("2026-09-23", *FACTS[:12], OLDER)
    night("2026-09-23", model)
    _day("2026-09-24", "The NAS is called wrenlow")
    night("2026-09-24", Files(supersede=({"memory": "M13", "by": "D1"},)))
    assert "The NAS is called wrenlow" in _filed() and OLDER in _filed()


def test_a_restatement_of_a_later_day_the_note_keeps_is_no_leftover_when_the_places_run_out(night):
    model = Files("money")
    _day("2026-09-23", *FACTS[:13], OLDER)
    night("2026-09-23", model)
    _day("2026-09-24", NEWER, *FACTS[13:20], *ROOFS[:3])
    second = night("2026-09-24", model)
    assert "left for the next run" not in second.detail, second.detail
    assert NEWER in _filed("memory/areas/money.md") and OLDER not in _filed("memory/areas/money.md")
