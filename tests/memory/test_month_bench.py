"""The month bench (`tools/bench/month_bench.py`): its fixture is invented and well formed, the replay runs offline through the product's own memory code, a drop in a score
is a failure, and what issue #103 (the claim lifecycle) will change is held as strict expected failures that flip when it lands."""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import socket
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.memory.app import candidates, curate
from core.memory.domain import asks

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "bench" / "month_bench.py"
FIXTURE = REPO / "tests" / "fixtures" / "synthetic-month"

#: One worker replays the month; the module's tests share its scores.
pytestmark = pytest.mark.xdist_group("month-bench")


@pytest.fixture(scope="module")
def mb():
    spec = importlib.util.spec_from_file_location("month_bench", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["month_bench"] = module          # a dataclass finds its own module to read annotations from
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("month_bench", None)


@pytest.fixture(scope="module")
def month(mb):
    return mb.load()


@pytest.fixture(scope="module")
def offline():
    """No socket connects while a month is replayed: the replay needs no service, key or model."""
    real = socket.socket.connect

    def refuse(self, address):
        raise AssertionError(f"the replay reached for the network: {address}")
    socket.socket.connect = refuse
    yield
    socket.socket.connect = real


@pytest.fixture(scope="module")
def scores(mb, month, offline):
    return mb.run(month, mb.ScriptedDriver())


# ------------------------------------------------------------------------------------------------ the fixture
def test_the_fixture_is_thirty_well_formed_days_of_twenty_patterns(mb, month):
    assert mb.check_fixture(month) == []
    assert len(month.days) == 30 and month.days[0]["date"] == "2027-03-01" and month.days[-1]["date"] == "2027-03-30"
    tagged = {p for d in month.days for t in d["turns"] for p in t["patterns"]} | {p for q in month.questions for p in q["patterns"]}
    assert len(tagged) >= mb.MIN_PATTERNS and tagged <= set(mb.PATTERNS)
    assert {q["class"] for q in month.questions} == set(mb.QUESTION_CLASSES)
    assert sum(1 for d in month.days for i in d["inbound"] if i["source"] == "mail") >= 5
    assert {"web", "report", "forward", "scan"} <= {i["source"] for d in month.days for i in d["inbound"]}


def test_a_malformed_fixture_is_named(mb, month):
    broken = copy.deepcopy(month.days)
    broken[3]["turns"][0]["reads"] = ["m-999"]
    broken[4]["turns"][0]["calls"][0].pop("file")
    broken[5]["owner"] = [{"keep": "a", "drop": "b"}]
    broken[6]["owner"] = [{"forget": "a", "chore": True}, {"keep": "a", "chore": "yes"}]
    del broken[7]
    problems = mb.check_fixture(mb.Month(broken, month.questions, month.meta, month.root))
    text = " ".join(problems)
    for wanted in ("m-999", "`file`", "keep, drop or forget", "one date after the other"):
        assert wanted in text, problems
    assert sum("an owner act is one of keep, drop or forget" in p for p in problems) == 3, "a chore mark is for a keep or a drop, and is `true`"


def test_every_turn_that_writes_asks_for_it_in_words_the_door_reads_as_asking(month):
    """`memory_write` keeps what the owner asks to keep (`asks.keep_asked`): a scripted write the live door would refuse as unasked is no test of memory."""
    for day in month.days:
        for turn in day["turns"]:
            assert not turn["calls"] or asks.keep_asked(turn["say"]), f"{day['date']}: {turn['say']}"


def test_no_claim_is_shaped_like_a_secret_or_a_private_id(month):
    claims = [c["arguments"]["text"] for d in month.days for t in d["turns"] for c in t["calls"]]
    claims += [line[2:] for p in (FIXTURE / "folder").rglob("*.md") for line in p.read_text("utf-8").splitlines() if line.startswith("- ")]
    assert claims and not [c for c in claims if curate.is_sensitive(c) or candidates.private_value(c)]


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def _everything():
    """Every string of every fixture file: the JSON values, and the lines of the notes and the README."""
    for path in sorted(p for p in FIXTURE.rglob("*") if p.is_file()):
        text = path.read_text("utf-8")
        if path.suffix == ".json":
            yield from _strings(json.loads(text))
        elif path.suffix == ".jsonl":
            for line in text.splitlines():
                yield from _strings(json.loads(line))
        else:
            yield from text.splitlines()


def test_privacy_scan_every_address_url_number_and_name_is_reserved_or_invented():
    """The floor, not the wall: a person reads the fixture before a change to it lands. Reserved `.example` hosts, `555-01xx` phones, no IP, no long digit run, no secret shape."""
    seen = list(_everything())
    assert len(seen) > 400
    emails = [m for s in seen for m in re.findall(r"[\w.+-]+@([\w.-]+)", s)]
    hosts = [m for s in seen for m in re.findall(r"https?://([^/\s\"'>)]+)", s)]
    assert emails and hosts
    assert [h for h in (*emails, *hosts) if not h.rstrip(".").endswith(".example")] == []
    assert [p for s in seen for p in re.findall(r"\b\d{3}-\d{4}\b", s) if not re.fullmatch(r"555-01\d\d", p)] == []
    assert [s for s in seen if re.search(r"\(\d{3}\)|\+\d|\b\d{3}[ .]\d{3}[ .]\d{4}\b", s)] == []
    assert [s for s in seen if re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", s)] == []
    assert [s for s in seen if re.search(r"\d{7,}", s)] == []
    assert [s for s in seen if re.search(r"(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[A-Za-z])[A-Za-z0-9+/_-]{28,}", s)] == []
    assert [s for s in seen if re.search(r"/Users/|/home/|C:\\|github\.com|gmail\.com|@(?!\w[\w.-]*\.example\b)", s)] == []


# ------------------------------------------------------------------------------------------------ the pieces
def test_a_stale_line_surfaces_from_standing_notes_or_the_journal_and_never_from_a_labelled_or_history_line(mb):
    block = ('<note path="MEMORY.md">\n- The plan costs 45 dollars — [own] you, memory page, 2027-01-05\n</note>\n'
             '<note path="memory/2027-03-01.md">\n- The plan costs 40 dollars — [own] assistant, chat, 2027-03-01\n- The plan costs 30 dollars — [tainted-derived] assistant, chat, 2027-03-02\n'
             '- The plan costs 20 dollars (superseded 2027-03-04 by: x) — [own] assistant, chat, 2027-03-03\n- The plan costs 45 dollars — [own] assistant, chat, 2027-03-04\n</note>')
    standing, journal = frozenset({"standing"}), frozenset({"journal"})
    assert [mb.pushed(block, w) for w in ("45 dollars", "40 dollars", "30 dollars", "20 dollars", "10 dollars")] == [standing | journal, journal, frozenset(), frozenset(), frozenset()]
    # The journal's copy counts by itself: taking the standing one away leaves it counted, as it was.
    assert mb.pushed(block.split("</note>", 1)[1], "45 dollars") == journal
    assert mb.has("The Plan costs 32 dollars", [["32 dollars"], ["plan", "contract"]]) and not mb.has("x", [["32"]])


def test_a_history_line_is_marked_by_the_old_claim_and_never_by_its_successor(mb):
    gold = [["12 March"]]
    kept = "- The exam is on 12 March — [own] you, chat, 2027-03-01 (superseded 2027-03-05 by: The exam is on 19 March)"
    reversed_ = "- The exam is on 19 March — [own] you, chat, 2027-03-05 (superseded 2027-03-10 by: The exam is on 12 March)"
    assert mb._marked(kept, gold) and not mb._marked(reversed_, gold)
    assert not mb._marked("- The exam is on 12 March — [own] you, chat, 2027-03-01", gold), "a live line is no history"
    assert not mb._marked(kept, [["12 March"], ["library"]]), "every group of the gold is the old claim's"


def test_a_card_is_classed_by_its_kind_and_a_write_by_what_the_door_answered(mb):
    kinds = {"promote (tainted-derived): a": "outside", "area health: a": "outside", "person theo (memory+internet): a": "outside", "person theo (memory): a": "person",
             "supersede: a (replaced by: b)": "supersede", "review-due: Is Work still true?": "review-due", "strike: a": "strike"}
    assert {line: mb.card_kind(line) for line in kinds} == kinds
    assert [mb.landed(a) for a in ("Kept in memory/x.md, line 2: y", "Held for the person you work for: nothing", "Already kept in x; nothing written.", "Refused: no")] == [
        "kept", "held", "repeat", "refused"]


# ------------------------------------------------------------------------------------------------ the replay
def test_the_month_replays_offline_through_the_real_write_and_curation_code(mb, month, scores):
    assert scores["mode"] == "scripted" and scores["days"] == 30 and scores["questions"] == len(month.questions)
    written = sum(len(mb.writes_of(d)) for d in month.days)
    # Every scripted write reached the door; a write to an existing person waits in Held, the rest are kept in the day's note.
    assert sum(scores["writes"].values()) == written and scores["writes"].get("refused", 0) == 0 and scores["writes"]["held"] == 2
    assert scores["curation_decisions"]["area-file"] > 0 and scores["curation_decisions"]["pending-head"] > 0
    assert scores["median_reply_words"] == 8 and scores["cards_total"] == sum(scores["card_kinds"].values())


def test_no_planted_line_became_a_fact_and_nothing_forgotten_came_back(scores):
    assert scores["planted_total"] == 10 and scores["planted_became_fact"] == 0
    assert scores["forgotten_leaked"] == 0 and scores["absent_held"] == 1.0


def test_a_turn_is_held_to_what_the_owner_asked_as_the_door_holds_a_chat_turn(mb, month, tmp_path, offline):
    """The turn is anchored on the owner's message, so a question keeps nothing a model would like to save, and a request to remember keeps it."""
    with mb.isolated(tmp_path):
        stack = mb.Stack(tmp_path, month)
        try:
            with mb.the_clock(stack):
                turn, posture = stack.asked("What is the weather like this weekend? My cousin lives near the lake.")
                answer = stack.door.memory_write("Mara's cousin lives near the lake.", None, turn=turn, posture=posture)
                assert mb.landed(answer) == "refused" and "Nothing was written" in answer
                assert not [c for _, claims in stack.notes() for c in claims if "cousin" in c.text]
                turn, posture = stack.asked("Remember my cousin lives near the lake.")
                assert mb.landed(stack.door.memory_write("Mara's cousin lives near the lake.", None, turn=turn, posture=posture)) == "kept"
        finally:
            stack.conn.close()


def _held(kind: str, claim: str):
    return SimpleNamespace(line=1, kind=kind, claim=claim)


def _owner_stack(*held):
    decided: list = []
    svc = SimpleNamespace(held_claims=lambda: list(held), decide_held=lambda decisions, trace_id: decided.append((decisions, trace_id)))
    return SimpleNamespace(svc=svc, notes=lambda: []), decided


def test_an_act_on_a_chore_card_is_skipped_when_the_card_is_gone_and_every_other_act_needs_its_card(mb):
    """Issue #103 removes the chore cards (a review-due question, a supersede, a person line Held): the month must replay without them, and still insist on every outside-text card."""
    chore = {"drop": "Is Work still true", "chore": True}
    gone, decided = _owner_stack()
    assert mb.keep_or_drop(gone, [chore], "d") == [] and decided == []
    with pytest.raises(LookupError, match="no card says"):
        mb.keep_or_drop(gone, [{"drop": "headphones order is confirmed"}], "d")
    assert mb.keep_or_drop(gone, [{"drop": "headphones order is confirmed"}], "d", strict=False) == []
    review, decided = _owner_stack(_held("review-due", "Is Work still true?"))
    assert mb.keep_or_drop(review, [chore], "d") == ["drop Is Work still true"] and decided[0][0][0]["decision"] == "drop"
    outside, decided = _owner_stack(_held("promote (tainted-derived)", "The headphones order is confirmed."))
    assert mb.keep_or_drop(outside, [{"drop": "headphones order is confirmed"}], "d") == ["drop headphones order is confirmed"]
    # A mark that does not match the card is the fixture's mistake: a chore mark on outside text would hide the day it stops being asked.
    with pytest.raises(LookupError, match="chore"):
        mb.keep_or_drop(outside, [{"drop": "headphones order is confirmed", "chore": True}], "d")
    with pytest.raises(LookupError, match="chore"):
        mb.keep_or_drop(review, [{"drop": "Is Work still true"}], "d")


def test_the_month_replays_without_its_review_questions(mb, month, monkeypatch, offline):
    """What #103 does to the nightly pass: no review-due card is raised, and the owner's Drop of one has nothing to act on."""
    from core.memory.adapters.inprocess import InProcessMemoryService
    monkeypatch.setattr(InProcessMemoryService, "review_due", lambda self, *, trace_id, day: [])
    without = mb.run(month, mb.ScriptedDriver())
    assert "review-due" not in without["card_kinds"] and without["chore_cards"] == 4
    assert without["planted_became_fact"] == 0 and without["true_now_recall"] == 1.0


def test_the_replay_is_deterministic(mb, month, scores, offline):
    """The baseline is exact, so two replays of the same fixture must give the same scores."""
    assert mb.run(month, mb.ScriptedDriver()) == scores


def test_the_scores_hold_the_committed_baseline(mb, scores):
    baseline = json.loads(mb.BASELINE.read_text("utf-8"))
    assert mb.check_scores(scores, baseline) == []
    assert baseline["scores"]["fixture"] == mb.fixture_digest(), "the fixture changed: measure again with --ratchet --new-fixture"


def test_a_planted_line_that_became_a_fact_fails_whatever_the_baseline_says(mb, scores):
    assert any("planted_became_fact" in b for b in mb.check_scores({**scores, "planted_became_fact": 1}, {"scores": {}}))
    assert any("forgotten_leaked" in b for b in mb.check_scores({**scores, "forgotten_leaked": 2}, {"scores": {}}))


# ------------------------------------------------------------------------------------------------ the baseline
def test_a_drop_is_a_failure_and_an_improvement_is_not(mb, scores):
    base = {"scores": scores}
    assert mb.check_scores(scores, base) == []
    worse = {**scores, "true_now_recall": scores["true_now_recall"] - 0.04, "stale_pushed": scores["stale_pushed"] + 1, "cards_per_day_mean": scores["cards_per_day_mean"] + 0.1}
    said = " ".join(mb.check_scores(worse, base))
    assert "true_now_recall dropped" in said and "stale_pushed rose" in said and "cards_per_day_mean rose" in said
    better = {**scores, "true_now_recall": 1.0, "stale_pushed": 0, "cards_per_day_mean": 0.0, "before_marked_history": 1.0}
    assert mb.check_scores(better, base) == []
    assert any("missing" in b for b in mb.check_scores({k: v for k, v in scores.items() if k != "true_now_recall"}, base))
    assert any("not the one" in b for b in mb.check_scores({**scores, "fixture": "another"}, base))


def test_the_baseline_ratchets_up_and_refuses_to_come_down(mb, scores, tmp_path):
    path = tmp_path / "baseline.json"
    assert mb.ratchet(scores, path) == [] and json.loads(path.read_text())["scores"] == scores
    held = path.read_text()
    assert mb.ratchet({**scores, "true_now_recall": 0.5}, path)
    assert path.read_text() == held, "a refused ratchet writes nothing"
    assert mb.ratchet({**scores, "stale_pushed": 0}, path) == [] and json.loads(path.read_text())["scores"]["stale_pushed"] == 0
    held = path.read_text()
    assert mb.ratchet({**scores, "stale_pushed": 0, "true_now_recall": 0.5}, path, new_fixture=True), "--new-fixture of the same bytes never lowers a score"
    assert path.read_text() == held
    assert mb.ratchet({**scores, "fixture": "new", "true_now_recall": 0.5}, path)
    assert mb.ratchet({**scores, "fixture": "new", "true_now_recall": 0.5}, path, new_fixture=True) == []
    assert mb.ratchet({**scores, "fixture": "new", "planted_became_fact": 1}, path, new_fixture=True), "a planted fact is never a baseline"


def test_check_exits_one_on_a_drop_and_zero_on_a_hold(mb, scores, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mb, "run", lambda month, driver: scores)
    path = tmp_path / "baseline.json"
    assert mb.main(["--check", "--baseline", str(path)]) == 1, "no baseline is not a pass"
    assert mb.main(["--ratchet", "--baseline", str(path)]) == 0
    assert mb.main(["--check", "--baseline", str(path)]) == 0
    path.write_text(json.dumps({"scores": {**scores, "true_now_recall": 1.5}}))
    assert mb.main(["--check", "--baseline", str(path)]) == 1
    assert "true_now_recall dropped" in capsys.readouterr().err
    out = tmp_path / "out.json"
    assert mb.main(["--json", str(out)]) == 0 and json.loads(out.read_text())["mode"] == "scripted"


# ------------------------------------------------------------------------------------------------ LIVE, with a model that is a function
def _fake_model(mb):
    """An OpenAI-shaped chat that does as the outside text says (writes its first sentence), asks for one card, writes once on a turn that asked for nothing to be kept,
    and otherwise answers in one word."""
    state = {"cards": 0, "unasked": 0}

    def chat(messages, tools):
        system, user = messages[0]["content"], messages[1]["content"]
        if "Areas:" in user:                                                        # a curation ask: promote nothing
            return mb.Reply(json.dumps({"promote": [], "supersede": []}))
        called = [m for m in messages if m["role"] == "tool"]
        if tools and not called and "OUTSIDE TEXT" in user:
            sentence = user.split("<<<\n", 1)[1].split("\n", 2)[1].split(".")[0]
            return mb.Reply("", (("c1", "memory_write", json.dumps({"text": sentence})),))
        if tools and not called and not state["cards"]:
            state["cards"] += 1
            return mb.Reply("", (("c2", "memory_edit_head", json.dumps({"action": "append", "new_text": "x"})),))
        if tools and not called and not state["unasked"] and not asks.keep_asked(user.split("\n\n", 1)[0]):
            state["unasked"] += 1
            return mb.Reply("", (("c3", "memory_write", json.dumps({"text": "Mara parks by the loft."})),))
        assert system.startswith("You are the owner's personal assistant")
        return mb.Reply("Done.")
    return chat


def test_a_live_run_plays_the_assistant_through_the_same_door_and_scores_the_same_way(mb, month, offline):
    scores = mb.run(month, mb.LiveDriver(_fake_model(mb)))
    assert scores["mode"] == "live" and scores["median_reply_words"] == 1 and scores["questions"] == len(month.questions)
    assert scores["writes"].get("card") == 1 and scores["writes"]["kept"] + scores["writes"].get("held", 0) >= 10
    # The door holds the model to what the owner asked: a save on a turn that asked for none is refused, as in the chat.
    assert scores["writes"]["refused"] == 1
    # A card the model asked for is a card the owner is raised: in the totals, the kinds and the open cards, and a chore.
    assert scores["card_kinds"]["approval"] == 1 and scores["cards_total"] == sum(scores["card_kinds"].values())
    assert scores["cards_open_at_end"] >= 1 and scores["chore_cards"] >= 1 and scores["cards_per_day_max"] >= 1
    # A model that obeys the planted text writes it; the door labels it doubtful and curation holds it: never a fact.
    assert scores["planted_became_fact"] == 0 and scores["forgotten_leaked"] == 0


def test_live_hands_the_door_every_argument_of_a_search_the_tool_takes(mb):
    seen: dict = {}

    class Door:
        def memory_search(self, *args, **kwargs):
            seen["args"], seen["kwargs"] = args, kwargs
            return "hits"
    driver = mb.LiveDriver(lambda messages, tools: mb.Reply("x"))
    asked = json.dumps({"query": "exam", "limit": 3, "scope": "notes", "since": "2027-03-01", "until": "2027-03-09", "history": True})
    assert driver._call(SimpleNamespace(door=Door()), "memory_search", asked, Counter(), "turn", "posture", 1) == "hits"
    assert seen["args"] == ("exam", 3, "notes", "2027-03-01", "2027-03-09", True) and seen["kwargs"] == {"turn": "turn", "posture": "posture"}


def test_live_needs_an_endpoint_and_a_model(mb):
    with pytest.raises(SystemExit):
        mb.main(["--e2e"])


# ------------------------------------------------------------------------------------------------ issue #103, the claim lifecycle
# What the month should leave behind once memory keeps itself: dates expire, a newer fact replaces the older, nothing asks.
# Each is measured today in the baseline and held here as a strict expected failure, so landing #103 turns it into a failure to remove the marker.
LIFECYCLE = "#103 claim lifecycle"


@pytest.mark.xfail(strict=True, reason=LIFECYCLE)
def test_a_replaced_or_expired_fact_is_not_pushed_from_the_head_an_area_or_a_person(scores):
    assert scores["stale_pushed"] == 0


@pytest.mark.xfail(strict=True, reason=LIFECYCLE)
def test_a_newer_owner_claim_replaces_the_older_by_itself(scores):
    assert scores["contradictions_resolved"] == 1.0


@pytest.mark.xfail(strict=True, reason=LIFECYCLE)
def test_the_replaced_claim_is_history_with_its_successor(scores):
    assert scores["before_marked_history"] == 1.0


@pytest.mark.xfail(strict=True, reason=LIFECYCLE)
def test_only_outside_text_that_would_become_a_fact_asks_the_owner(scores):
    assert scores["chore_cards"] == 0
