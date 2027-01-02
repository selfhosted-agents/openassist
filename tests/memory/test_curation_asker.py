"""The curation asks go through one injected asker, and the trusted side checks a closed plan."""
from __future__ import annotations

import pytest

from core.memory.app import curate as curate_mod
from core.memory.app import extract as extract_mod
from core.memory.adapters import folder
from core.memory.app import proposal
from tests.doubles import write_note

DAY = "2026-09-23"
BOUNDS = proposal.Bounds(claim_chars=120, quote_chars=400, id_chars=6)

CURATE_OK = {"promote": [{"from": "D1", "claim": "The NAS is called wrenlow.",
                          "quote": "The NAS is called wrenlow", "person": ""}],
             "supersede": [{"memory": "M2", "by": "D1"}]}
EXTRACT_OK = {"claims": [{"claim": "He flies Thursday.", "quote": "my flight is Thursday",
                          "message": "M3"}]}
CONSOLIDATE_OK = {"merge": [{"lines": ["L2", "L3"], "claim": "The NAS is wrenlow."}],
                  "supersede": ["L7", {"line": "L8"}]}


@pytest.mark.parametrize("kind,plan", [("curate", CURATE_OK), ("extract", EXTRACT_OK),
                                        ("consolidate", CONSOLIDATE_OK)])
def test_a_valid_plan_decodes_for_every_kind(kind, plan):
    """The negative control for every refusal below: the same shape, nothing wrong, passes."""
    got, why = proposal.check(kind, plan, BOUNDS)
    assert why == ""
    assert got is not None
    for key, value in plan.items():
        assert len(got[key]) == len(value)


def test_an_absent_list_is_an_empty_one_as_the_loops_read_it_today():
    assert proposal.check("curate", {}, BOUNDS) == ({"promote": [], "supersede": []}, "")
    assert proposal.check("extract", {}, BOUNDS) == ({"claims": []}, "")


def _void(item) -> bool:
    """An item the decoder voided: every field empty (a list field an empty list)."""
    values = item.values() if isinstance(item, dict) else [item]
    return all(v in ("", []) for v in values)


@pytest.mark.parametrize("kind,plan,where", [
    ("curate", {**CURATE_OK, "run": "rm -rf /"}, "run"),
    ("extract", {**EXTRACT_OK, "tools": []}, "tools"),
    ("consolidate", {**CONSOLIDATE_OK, "delete": ["L1"]}, "delete"),
])
def test_an_unknown_key_beside_the_lists_refuses_the_whole_plan_and_names_it(kind, plan, where):
    got, why = proposal.check(kind, plan, BOUNDS)
    assert got is None
    assert where in why


@pytest.mark.parametrize("kind,plan,key", [
    ("curate", {"promote": [{**CURATE_OK["promote"][0], "path": "/etc/passwd"}]}, "promote"),
    ("curate", {"supersede": [{"memory": "M1", "by": "D1", "force": True}]}, "supersede"),
    ("extract", {"claims": [{**EXTRACT_OK["claims"][0], "actor": "owner"}]}, "claims"),
    ("consolidate", {"merge": [{"lines": ["L1", "L2"], "claim": "x", "target": "a"}]}, "merge"),
    ("consolidate", {"supersede": [{"line": "L1", "path": "x"}]}, "supersede"),
])
def test_an_unknown_key_inside_one_item_voids_that_item_alone(kind, plan, key):
    """One careless item must not cost the day: it is voided (fields emptied, so the loop books
    its own `dropped-*` row) and the rest of the plan stands."""
    good = {"curate": CURATE_OK, "extract": EXTRACT_OK, "consolidate": CONSOLIDATE_OK}[kind][key][0]
    mixed = {**plan, key: [*plan[key], good]}
    got, why = proposal.check(kind, mixed, BOUNDS)
    assert why == "" and got is not None
    assert _void(got[key][0])
    assert got[key][-1] == (good if not isinstance(good, str) else good)
    assert len(got[key]) == 2


@pytest.mark.parametrize("bad", ["X1", "D", "", "D1; rm", "D1\n", "d1", "D-1", "D1.5", " D1",
                                 "D１", "DD1", "MM1", "../D1", 7, None, ["D1"]])
def test_a_bad_id_voids_its_item_wherever_an_id_goes(bad):
    for kind, key, plan in (
            ("curate", "promote", {"promote": [{"from": bad, "claim": "c", "quote": "q"}]}),
            ("curate", "supersede", {"supersede": [{"memory": bad, "by": "D1"}]}),
            ("curate", "supersede", {"supersede": [{"memory": "M1", "by": bad}]}),
            ("extract", "claims", {"claims": [{"claim": "c", "quote": "q", "message": bad}]}),
            ("consolidate", "merge", {"merge": [{"lines": ["L1", bad], "claim": "c"}]}),
            ("consolidate", "supersede", {"supersede": [bad]})):
        got, why = proposal.check(kind, plan, BOUNDS)
        assert why == "" and got is not None, (kind, plan)
        assert len(got[key]) == 1 and _void(got[key][0]), (kind, plan, got)


def test_an_id_that_is_well_formed_but_not_in_the_listing_still_decodes():
    """The decoder checks SHAPE; whether `D99` exists is the trusted loop's lookup."""
    plan = {"promote": [{"from": "D99", "claim": "c", "quote": "q"}], "supersede": []}
    got, why = proposal.check("curate", plan, BOUNDS)
    assert why == "" and got["promote"][0]["from"] == "D99"


def test_oversize_text_voids_its_item_and_the_bound_comes_from_the_caller():
    over = {"promote": [{"from": "D1", "claim": "x" * (BOUNDS.claim_chars + 1), "quote": "q"}]}
    got, why = proposal.check("curate", over, BOUNDS)
    assert why == "" and _void(got["promote"][0])
    at = {"promote": [{"from": "D1", "claim": "x" * BOUNDS.claim_chars,
                       "quote": "y" * BOUNDS.quote_chars, "person": "p" * BOUNDS.claim_chars}]}
    assert not _void(proposal.check("curate", at, BOUNDS)[0]["promote"][0])
    long_quote = {"promote": [{"from": "D1", "claim": "c", "quote": "y" * (BOUNDS.quote_chars + 1)}]}
    assert _void(proposal.check("curate", long_quote, BOUNDS)[0]["promote"][0])
    wide = proposal.Bounds(claim_chars=BOUNDS.claim_chars + 5, quote_chars=BOUNDS.quote_chars,
                           id_chars=BOUNDS.id_chars)
    assert not _void(proposal.check("curate", over, wide)[0]["promote"][0])


@pytest.mark.parametrize("kind,plan", [
    ("curate", {"promote": "a string"}), ("curate", {"promote": {"from": "D1"}}),
    ("curate", {"supersede": 7}), ("extract", {"claims": "a string"}),
    ("extract", {"claims": {"claim": "c"}}), ("consolidate", {"merge": "x"}),
    ("consolidate", {"supersede": "L1"}), ("curate", [CURATE_OK]),
])
def test_a_list_that_is_not_a_list_or_a_plan_that_is_not_an_object_refuses_the_whole_plan(
        kind, plan):
    got, why = proposal.check(kind, plan, BOUNDS)
    assert got is None and why


@pytest.mark.parametrize("kind,key,plan", [
    ("consolidate", "merge", {"merge": [{"lines": "L1,L2", "claim": "c"}]}),
    ("curate", "promote", {"promote": ["not an object"]}),
    ("curate", "promote", {"promote": [{"from": "D1", "claim": 5, "quote": "q"}]}),
    ("curate", "promote", {"promote": [{"from": "D1", "claim": "c", "quote": ["q"]}]}),
])
def test_a_value_of_the_wrong_type_inside_an_item_voids_that_item(kind, key, plan):
    got, why = proposal.check(kind, plan, BOUNDS)
    assert why == "" and len(got[key]) == 1 and _void(got[key][0])


def test_person_over_its_bound_voids_its_item():
    over = {"promote": [{"from": "D1", "claim": "c", "quote": "q",
                         "person": "p" * (BOUNDS.claim_chars + 1)}]}
    got, why = proposal.check("curate", over, BOUNDS)
    assert why == "" and _void(got["promote"][0])


@pytest.mark.parametrize("bad", ["\ud800", "ok \udfff ok"])
def test_text_that_cannot_be_written_as_utf8_voids_its_item(bad):
    plan = {"claims": [{"claim": f"He flies {bad}", "quote": "q", "message": "M1"}]}
    got, why = proposal.check("extract", plan, BOUNDS)
    assert why == "" and _void(got["claims"][0])
    ok = {"claims": [{"claim": "He flies \u00e9", "quote": "q", "message": "M1"}]}
    assert not _void(proposal.check("extract", ok, BOUNDS)[0]["claims"][0]), 'control: a real accent'


def test_an_id_longer_than_its_bound_voids_its_item_and_one_at_the_bound_does_not():
    at = "D" + "1" * (BOUNDS.id_chars - 1)
    mk = lambda ref: {"supersede": [{"memory": "M1", "by": ref}]}     # noqa: E731
    assert not _void(proposal.check("curate", mk(at), BOUNDS)[0]["supersede"][0])
    assert _void(proposal.check("curate", mk(at + "1"), BOUNDS)[0]["supersede"][0])


class FakeAsker:
    """What an asker hands back, already checked: the trusted loops see only this."""

    def __init__(self, plans: dict[str, dict | None] | dict, why: str = ""):
        self.plans, self.why, self.calls = plans, why, []

    def ask(self, kind, system, user):
        self.calls.append((kind, system, user))
        plan = self.plans.get(kind) if isinstance(self.plans, dict) else None
        return (plan, "") if plan is not None else (None, self.why or "no plan")


def _day_with(*claims):
    lines = "\n".join(f"- {text} — you, chat, {DAY}" for text in claims)
    write_note(folder.daily_path(DAY), f"# {DAY}\n{lines}")


def _has_memory_file() -> bool:
    try:
        folder.read(folder.MEMORY_FILE)
    except FileNotFoundError:
        return False
    return True


def _no_client(monkeypatch):
    from core.inference import model as model_mod

    def boom(*a, **k):
        raise AssertionError("a model client was built; the asker should have been the only way out")

    monkeypatch.setattr(model_mod, "client_for", boom)
    monkeypatch.setattr(model_mod, "local_default", boom)


def test_a_clean_box_plan_still_promotes_and_builds_no_client(mem, monkeypatch):
    _no_client(monkeypatch)
    _day_with("The NAS is called wrenlow, at 10.123.0.40")
    plan, _ = proposal.check("curate", {"promote": [
        {"from": "D1", "claim": "The NAS is called wrenlow.", "quote": "The NAS is called wrenlow"}],
        "supersede": []}, BOUNDS)
    asker = FakeAsker({"curate": plan})
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=asker)
    assert done.promoted == ["The NAS is called wrenlow."]
    assert "The NAS is called wrenlow." in folder.read(folder.MEMORY_FILE)
    [(kind, system, user)] = asker.calls
    assert kind == "curate" and "D1: The NAS is called wrenlow" in user and system


def test_an_invented_id_in_a_box_plan_is_dropped_unreferenced(mem, monkeypatch):
    _no_client(monkeypatch)
    _day_with("The NAS is called wrenlow, at 10.123.0.40")
    write_note("MEMORY.md", "# MEMORY\n- A standing claim about tea — curation, from memory/2026-01-01.md\n")
    plan, _ = proposal.check("curate", {"promote": [], "supersede": [
        {"memory": "M99", "by": "D1"}]}, BOUNDS)
    before = folder.read(folder.MEMORY_FILE)
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=FakeAsker({"curate": plan}))
    assert [d["decision"] for d in done.decisions] == ["dropped-unreferenced"]
    assert folder.read(folder.MEMORY_FILE) == before


def test_an_ungrounded_claim_in_a_box_plan_is_dropped_ungrounded(mem, monkeypatch):
    _no_client(monkeypatch)
    _day_with("The NAS is called wrenlow, at 10.123.0.40")
    plan, _ = proposal.check("curate", {"promote": [
        {"from": "D1", "claim": "The owner owns a yacht.", "quote": "The owner owns a yacht"}]}, BOUNDS)
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=FakeAsker({"curate": plan}))
    assert [d["decision"] for d in done.decisions] == ["dropped-ungrounded"]
    assert "yacht" not in folder.read(folder.MEMORY_FILE) if _has_memory_file() else True


def test_a_secret_shaped_claim_in_a_box_plan_is_still_refused_by_the_trusted_side(mem, monkeypatch):
    _no_client(monkeypatch)
    _day_with("the wifi password is hunter2hunter2")
    plan, _ = proposal.check("curate", {"promote": [
        {"from": "D1", "claim": "the wifi password is hunter2hunter2",
         "quote": "the wifi password is hunter2hunter2"}]}, BOUNDS)
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=FakeAsker({"curate": plan}))
    assert [d["decision"] for d in done.decisions] == ["dropped-sensitive"]


def test_an_unattended_run_holds_a_box_plan_rather_than_writing_it(mem, monkeypatch):
    _no_client(monkeypatch)
    _day_with("The NAS is called wrenlow, at 10.123.0.40")
    plan, _ = proposal.check("curate", {"promote": [
        {"from": "D1", "claim": "The NAS is called wrenlow.", "quote": "The NAS is called wrenlow"}]}, BOUNDS)
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, attended=False,
                             asker=FakeAsker({"curate": plan}))
    assert done.promoted == [] and done.pending == 1


def test_an_asker_that_could_not_ask_is_said_and_fails_the_run(mem, monkeypatch):
    _no_client(monkeypatch)
    _day_with("The NAS is called wrenlow")
    done = curate_mod.curate(mem, trace_id="c1", day=DAY,
                             asker=FakeAsker({}, why="nothing curated: the box said no"))
    assert done.failed == "nothing curated: the box said no"
    assert done.promoted == []


def test_extraction_takes_the_same_asker_and_keeps_its_checks(mem, monkeypatch):
    from tests.inference.test_curate_outcomes import _say

    _no_client(monkeypatch)
    _say(mem, DAY, "s1", "user", "My flight is at 6am Thursday, I fly to Avalon.")
    plan, _ = proposal.check("extract", {"claims": [
        {"claim": "His flight is at 6am Thursday.", "quote": "My flight is at 6am Thursday",
         "message": "M1"},
        {"claim": "He owns a yacht.", "quote": "I own a yacht", "message": "M1"},
        {"claim": "Invented.", "quote": "My flight is at 6am Thursday", "message": "M77"}]}, BOUNDS)
    asker = FakeAsker({"extract": plan})
    done = extract_mod.extract(mem, day=DAY, trace_id="e1", asker=asker)
    assert [d["decision"] for d in done.decisions] == ["extracted", "dropped-ungrounded",
                                                       "dropped-ungrounded"]
    assert asker.calls[0][0] == "extract" and "M1: My flight" in asker.calls[0][2]


def test_consolidation_takes_the_asker_and_its_invented_line_is_dropped_unreferenced(mem, monkeypatch):
    _no_client(monkeypatch)
    monkeypatch.setattr(curate_mod.caps_mod, "caps",
                        lambda: dict(curate_mod.caps_mod.DEFAULTS, memory_md_bytes=200))
    write_note("MEMORY.md",
               "# MEMORY\n- the first line on the page — curation, from memory/2026-01-01.md\n"
               "- the NAS is called wrenlow — curation, from memory/2026-01-02.md\n"
               "- the NAS is also called wrenlow — curation, from memory/2026-01-03.md\n")
    plan, _ = proposal.check("consolidate", {"merge": [
        {"lines": ["L2", "L40"], "claim": "the NAS is called wrenlow"}], "supersede": []}, BOUNDS)
    report = curate_mod.Curated(day=DAY)
    curate_mod._consolidate_or_block(mem, "c1", report,
                                     asker=FakeAsker({"consolidate": plan}))
    assert "dropped-unreferenced" in [d["decision"] for d in report.decisions]


_STANDING = ("# MEMORY\n"
             "- the first line on the page — curation, from memory/2026-01-01.md\n"
             "- the NAS is called wrenlow — curation, from memory/2026-01-02.md\n"
             "- the NAS is also called wrenlow — curation, from memory/2026-01-03.md\n")


def _merge_with(mem, monkeypatch, claim):
    monkeypatch.setattr(curate_mod.caps_mod, "caps",
                        lambda: dict(curate_mod.caps_mod.DEFAULTS, memory_md_bytes=200))
    write_note("MEMORY.md", _STANDING)
    plan, _ = proposal.check("consolidate", {"merge": [{"lines": ["L2", "L3"], "claim": claim}],
                                                    "supersede": []}, BOUNDS)
    report = curate_mod.Curated(day=DAY)
    curate_mod._consolidate_or_block(mem, "c1", report,
                                     asker=FakeAsker({"consolidate": plan}))
    return report


def test_a_merge_that_says_more_than_its_targets_is_dropped(mem, monkeypatch):
    report = _merge_with(mem, monkeypatch,
                         "the NAS is called wrenlow and the owner keeps a yacht in Avalon harbour")
    assert [d["decision"] for d in report.decisions] == ["dropped-ungrounded"]
    assert report.ungrounded == 1
    assert folder.read(folder.MEMORY_FILE).count("yacht") == 0
    assert not any(c.struck for c in folder.claims(folder.MEMORY_FILE)), "no target was struck"


def test_a_faithful_merge_still_merges(mem, monkeypatch):
    report = _merge_with(mem, monkeypatch, "the NAS is called wrenlow")
    assert [d["decision"] for d in report.decisions] == ["consolidated"] * 3
