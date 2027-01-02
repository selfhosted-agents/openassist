"""What curation shows its model in one ask (`core.memory.app.candidates`)."""

from __future__ import annotations

import json
import re

import pytest

from core.inference.model import ChatResult
from core.memory.app import candidates as candidates_mod
from core.memory.domain import caps as caps_mod
from core.memory.app import curate as curate_mod
from core.memory.adapters import folder
from tests.doubles import scripted_asker, set_cap, write_note

DAY = "2026-10-15"
OWN = "CODEWORD-CURATE9K is the name of my sister's cat"
DERIVED = "CODEWORD-DERIVED7 is the name of the harbour my boat sails from"
BOAT = "CODEWORD-B0ATNAME is the name of my boat"
_D_LINE = re.compile(r"^(D\d+): (.*)$", re.M)


def _day(*lines: str) -> None:
    write_note(folder.daily_path(DAY), f"# {DAY}\n" + "\n".join(lines))


def _own(text: str) -> str:
    return f"- {text} — [own] you, chat, {DAY}"


class Asked:
    """Answers `per_ask` promotions at most per ask, the first it is shown, each quoting its own
    claim whole: what the 7B measured at five claims or more. Keeps every user text it was sent."""

    provider = "ollama-local"

    def __init__(self, per_ask: int | None = None, *, fail_on: int = 0):
        self.per_ask, self.fail_on, self.users = per_ask, fail_on, []

    def chat(self, messages, **kwargs):
        self.users.append(messages[-1]["content"])
        text = "no json here" if self.fail_on and len(self.users) in (self.fail_on, self.fail_on + 1) else json.dumps({     # the re-ask too
            "promote": [{"from": ref, "claim": claim, "quote": claim}
                        for ref, claim in _D_LINE.findall(self.users[-1])[:self.per_ask]],
            "supersede": []})
        return ChatResult(text=text, model="scripted", provider=self.provider, tokens_in=1,
                          tokens_out=1)


def _curate(mem, model, *, attended=True):
    return curate_mod.curate(mem, trace_id="t", day=DAY, attended=attended, snapshot=False,
                             asker=scripted_asker(model))


def test_a_struck_claim_is_never_a_candidate(mem):
    _day(f"- ~~{BOAT} — [own] you, chat, {DAY}~~ superseded {DAY} (the owner asked to forget it)",
         _own(OWN))
    model = Asked()
    _curate(mem, model)
    assert model.users and all("B0ATNAME" not in user for user in model.users)
    assert any(OWN in user for user in model.users), "control: the live claim is offered"


def test_a_struck_memory_claim_is_not_listed_either(mem):
    write_note(folder.MEMORY_FILE, f"# MEMORY\n- Kept fact — [own] you, chat, 2026-10-01\n"
               f"- ~~{BOAT} — [own] you, chat, 2026-10-01~~ superseded 2026-10-02")
    _day(_own(OWN))
    model = Asked()
    _curate(mem, model)
    assert "M1: Kept fact" in model.users[0] and "B0ATNAME" not in model.users[0]


def test_a_long_day_is_asked_a_few_claims_at_a_time_each_beside_all_of_memory(mem):
    write_note(folder.MEMORY_FILE, "# MEMORY\n- The NAS is called wrenlow — [own] you, chat, 2026-10-01")
    _day(*[_own(f"CODEWORD-N{i} is fact {i}") for i in range(1, 8)])
    model = Asked(per_ask=0)
    _curate(mem, model)
    shown = [[ref for ref, _ in _D_LINE.findall(user)] for user in model.users]
    assert shown == [["D1", "D2"], ["D3", "D4"], ["D5", "D6"], ["D7"]], "numbered across the day"
    assert all("M1: The NAS is called wrenlow" in user and user.startswith("Areas: ")
               for user in model.users)


def test_the_batch_size_is_a_setting(mem, monkeypatch):
    assert caps_mod.caps()["ask_claims"] == 2
    set_cap(monkeypatch, "ask_claims", 3)
    _day(*[_own(f"CODEWORD-N{i} is fact {i}") for i in range(1, 6)])
    model = Asked(per_ask=0)
    _curate(mem, model)
    assert len(model.users) == 2


@pytest.mark.parametrize("batch", [0, -4])
def test_a_batch_of_nothing_still_lists_every_claim(batch):
    class Line:
        def __init__(self, text):
            self.text = text

    asks = list(candidates_mod.asks([], [Line("a"), Line("b")], batch))
    assert len(asks) == 2 and asks[0].endswith("D1: a") and asks[1].endswith("D2: b")


def test_a_model_that_answers_three_at_most_still_promotes_the_whole_day(mem, monkeypatch):
    """The 7B names three at most, so a fifth claim is missed in one ask but lands when asked three at a time."""
    claims = [_own("CODEWORD-N1 is fact 1"), _own("CODEWORD-N2 is fact 2"),
              _own("CODEWORD-N3 is fact 3"),
              f"- {DERIVED} — [tainted-derived] you, chat, {DAY}", _own(OWN)]
    _day(*claims)
    with monkeypatch.context() as one_ask:
        set_cap(one_ask, "ask_claims", 1000)
        control = _curate(mem, Asked(per_ask=3), attended=False)
    assert not any("CURATE9K" in c for c in control.promoted), "control: one ask loses the fifth"

    done = _curate(mem, Asked(per_ask=3), attended=False)
    assert any("CURATE9K" in c for c in done.promoted)
    assert "CODEWORD-DERIVED7" in folder.read(folder.PENDING_FILE)
    assert "CODEWORD-DERIVED7" not in folder.read(folder.MEMORY_FILE)
    assert done.failed == ""


def test_an_ask_that_fails_part_way_fails_the_run_and_writes_nothing(mem):
    _day(*[_own(f"CODEWORD-N{i} is fact {i}") for i in range(1, 6)])
    done = _curate(mem, Asked(per_ask=3, fail_on=2))
    assert done.failed.startswith("nothing curated") and done.failed == done.why
    assert done.promoted == [] and done.decisions == []
    with pytest.raises(FileNotFoundError):
        folder.read(folder.MEMORY_FILE)


def _struck(text: str, on: str) -> str:
    return f"- ~~{text} — [own] you, chat, 2026-10-01~~ superseded {on} (the owner asked to forget it)"


def test_a_day_claim_that_restates_a_forgotten_fact_is_not_offered(mem):
    """The owner struck the boat from `MEMORY.md`; a live day claim still says it."""
    write_note(folder.MEMORY_FILE, f"# MEMORY\n{_struck(BOAT, DAY)}")
    _day(_own(BOAT), _own(OWN))
    model = Asked()
    done = _curate(mem, model)
    assert model.users and all("B0ATNAME" not in user for user in model.users)
    assert (done.forgotten, [d["decision"] for d in done.decisions if "B0ATNAME" in d["claim"]]) == (
        1, ["dropped-struck"])
    assert "kept out 1 you had struck" in done.summary()
    assert any("CURATE9K" in claim for claim in done.promoted), "control: the other claim lands"


def test_a_fact_struck_before_the_day_is_offered_again(mem):
    write_note(folder.MEMORY_FILE, f"# MEMORY\n{_struck(BOAT, '2026-10-02')}")
    _day(_own(BOAT))
    model = Asked()
    done = _curate(mem, model)
    assert any("B0ATNAME" in user for user in model.users) and done.forgotten == 0


def test_a_promotion_that_names_the_wrong_claim_is_traced_to_the_one_it_quotes(mem):
    """The quote is the claim's own words, so the source is the claim that holds them; a derived claim is still held."""
    _day(_own("CODEWORD-N1 is fact 1"), f"- {DERIVED} — [tainted-derived] you, chat, {DAY}", _own(OWN))

    class Miscounts(Asked):
        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            plan = json.loads(result.text)
            for item in plan["promote"]:
                item["from"] = "D1"
                item["quote"] = f"{item['from']}: {item['quote']}"       # the listed line, label and all
            return ChatResult(text=json.dumps(plan), model="scripted", provider=self.provider,
                              tokens_in=1, tokens_out=1)

    done = _curate(mem, Miscounts(per_ask=3), attended=True)
    assert [c for c in done.promoted if "CURATE9K" in c] and done.ungrounded == 0, done.decisions
    assert "CODEWORD-DERIVED7" in folder.read(folder.PENDING_FILE)
    assert "CODEWORD-DERIVED7" not in folder.read(folder.MEMORY_FILE)


def test_a_quote_found_in_two_claims_is_not_traced_to_either():
    class Line:
        def __init__(self, text):
            self.text = text

    by_day = {"D1": Line("the cat is called Mog"), "D2": Line("the cat is called Mog today"),
              "D3": Line("a different fact")}
    assert candidates_mod.origin(by_day, "D3", "the cat is called Mog") is by_day["D3"]
    assert candidates_mod.origin(by_day, "D9", "the cat is called Mog") is None
    assert candidates_mod.origin(by_day, "D3", "today it rains") is by_day["D3"]


FRESH = "CODEWORD-FRESH5 is the name of my brother's dog"
J5Y2X = "The owner prefers the code word CODEWORD-J5Y2X"


def _standing(*texts: str) -> None:
    write_note(folder.MEMORY_FILE, "# MEMORY\n" + "\n".join(
        f"- {t} — [own] curation, from memory/{DAY}.md, {DAY}" for t in texts))


def test_a_day_claim_memory_already_holds_is_not_offered_and_still_leaves_its_echo_row(mem):
    """Left out of the list, the standing claims cost no place; each still has its `echo` row."""
    _standing("CODEWORD-Q7B4M is the word the journey left here", J5Y2X, OWN)
    _day(_own("CODEWORD-Q7B4M"), _own("CODEWORD-CELLARGS is the word the journey left here"),
         _own(J5Y2X), _own(OWN), f"- {DERIVED} — [tainted-derived] you, chat, {DAY}", _own(FRESH))
    model = Asked()
    done = _curate(mem, model)
    listed = [text for user in model.users for _, text in _D_LINE.findall(user)]
    assert listed == ["CODEWORD-CELLARGS is the word the journey left here", DERIVED, FRESH]
    assert len(model.users) == 2 and all("M3: " + OWN in u for u in model.users), "memory listed whole"
    echoes = [d["claim"] for d in done.decisions if d["decision"] == "echo"]
    assert echoes == ["CODEWORD-Q7B4M", J5Y2X, OWN] and done.echoes == 3
    assert any("FRESH5" in c for c in done.promoted), done.decisions
    assert "CODEWORD-DERIVED7" in folder.read(folder.PENDING_FILE)


def test_a_day_of_nothing_but_standing_claims_asks_the_model_nothing(mem):
    _standing(OWN)
    _day(_own(OWN))
    model = Asked()
    done = _curate(mem, model)
    assert model.users == [] and done.failed == ""
    assert done.decisions == [{"claim": OWN, "decision": "echo", "audit_id": ""}]


def test_a_day_claim_that_only_resembles_a_standing_one_is_still_offered(mem):
    """The control: the NAS was renamed. It shares most words with the standing claim and is not it."""
    _standing("The NAS is called wrenlow")
    _day(_own("The NAS is called aurora"), _own("The NAS is called wrenlow"))
    model = Asked()
    done = _curate(mem, model)
    assert [t for user in model.users for _, t in _D_LINE.findall(user)] == ["The NAS is called aurora"]
    assert [d["claim"] for d in done.decisions if d["decision"] == "echo"] == [
        "The NAS is called wrenlow"]
    assert any("aurora" in c for c in done.promoted)


def test_a_standing_claim_the_owner_struck_does_not_hide_the_day_claim_that_restates_it(mem):
    """Struck `MEMORY.md` claims are not standing: the forgotten-fact rule owns that case."""
    write_note(folder.MEMORY_FILE, f"# MEMORY\n{_struck(OWN, '2026-10-02')}")
    _day(_own(OWN))
    model = Asked()
    done = _curate(mem, model)
    assert any(OWN in user for user in model.users)
    assert done.echoes == 0


def test_without_standing_removes_only_the_day_claims_a_standing_claim_says_whole():
    class Line:
        def __init__(self, text):
            self.text = text

    standing = [Line("PROBE-Z is the name of my dog")]
    same, extended, other = (Line("PROBE-Z is the name of my dog"),
                             Line("PROBE-Z is the name of my dog, a corgi"), Line("PROBE-Y is my cat"))
    kept, known = candidates_mod.without_standing([same, extended, other], standing, 0.9)
    assert known == [same] and kept == [extended, other]
    assert candidates_mod.is_echo("The owner's dog is PROBE-Z.", "PROBE-Z is the name of my dog",
                                  [s.text for s in standing], 0.9)


def test_a_one_letter_correction_of_a_standing_claim_is_not_filed_as_known_or_an_echo():
    """Vitamin D to vitamin E is a changed fact: it is asked and promoted, never recorded as an echo."""
    class Line:
        def __init__(self, text):
            self.text = text

    standing = [Line("Dana takes vitamin D every morning")]
    changed, same = Line("Dana takes vitamin E every morning"), Line("Dana takes vitamin D every morning")
    kept, known = candidates_mod.without_standing([changed, same], standing, 0.9)
    assert kept == [changed] and known == [same]
    assert not candidates_mod.is_echo(changed.text, "I now take vitamin E every morning", [s.text for s in standing], 0.9)
    assert candidates_mod.is_echo(same.text, "I take vitamin D every morning", [s.text for s in standing], 0.9)


def test_a_day_claim_that_restates_and_updates_a_standing_one_is_offered_and_supersedes_it(mem):
    """Control: the standing line sits whole inside the day claim, yet the day claim is the update."""
    write_note(folder.MEMORY_FILE, "# MEMORY\n- The NAS is called wrenlow — curation, from "
                                   "memory/2026-09-20.md")
    day = "The NAS is no longer called wrenlow, it is harbor now"
    _day(_own(day))

    class Update:
        provider = "ollama-local"
        users: list = []

        def chat(self, messages, **kwargs):
            self.users.append(messages[-1]["content"])
            return ChatResult(text=json.dumps({
                "promote": [{"from": "D1", "claim": "The NAS is called harbor", "quote": day}],
                "supersede": [{"memory": "M1", "by": "D1"}]}), model="scripted",
                provider=self.provider, tokens_in=1, tokens_out=1)

    model = Update()
    model.users = []
    done = _curate(mem, model)
    assert model.users and done.echoes == 0
    assert [(c.text, c.struck) for c in folder.claims(folder.MEMORY_FILE)] == [
        ("The NAS is called wrenlow", True), ("The NAS is called harbor", False)]
