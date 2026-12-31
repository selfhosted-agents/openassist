"""`core.memory.app.pending`: where an unattended curate run holds a head candidate instead of writing it."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.memory.adapters import folder
from core.memory.app import pending as pending_mod
from core.memory.adapters import safe_write as sw
from tests.security.attacks import attack

DAY = "2026-09-23"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def test_hold_lands_the_line_verbatim_and_reports_true(mem):
    landed = pending_mod.hold(mem, kind="promote", claim="The NAS is called wrenlow.",
                              day=DAY, source_path=folder.daily_path(DAY), trace_id="t1")
    assert landed is True
    assert "promote: The NAS is called wrenlow." in folder.read(folder.PENDING_FILE)


@attack("gh-581")
def test_hold_reports_false_when_the_write_loses_the_race(mem, monkeypatch):
    """`hold()`'s own contract, driven directly: a concurrent write that outlasts `folder.append_line`'s retries."""
    def _raise(*a, **k):
        raise sw.Diverged("lost the race", expected="a", found="b")

    monkeypatch.setattr(folder, "append_line", _raise)
    landed = pending_mod.hold(mem, kind="promote", claim="The NAS is called wrenlow.",
                              day=DAY, source_path=folder.daily_path(DAY), trace_id="t1")
    assert landed is False


def test_hold_twice_with_the_same_args_reports_true_then_false(mem):
    args = dict(kind="promote", claim="The NAS is called wrenlow.", day=DAY,
                source_path=folder.daily_path(DAY), trace_id="t1")
    assert pending_mod.hold(mem, **args) is True
    assert pending_mod.hold(mem, **args) is False
    held = [ln for ln in folder.read(folder.PENDING_FILE).splitlines()
            if ln.startswith("- promote: The NAS")]
    assert len(held) == 1


def test_place_does_not_count_an_already_held_claim_as_pending(mem):
    from core.memory.app import areas as areas_mod
    from core.memory.domain import lineage as lineage_mod
    from core.memory.app.curate import Curated
    report = Curated(day=DAY)
    for _ in range(2):
        areas_mod.place(mem, report, slug="money", claim="The mortgage is 410000", day=DAY,
                        label=lineage_mod.OUTSIDE, source_path=folder.daily_path(DAY),
                        trace_id="t1", attended=False)
    assert report.pending == 1
    assert report.diverged == 0


@pytest.mark.parametrize("again", ["The mortgage \u2014 fixed \u2014 is 410000",
                                   "the MORTGAGE \u2014 fixed \u2014 is 410000"])
def test_standing_matches_the_spelling_append_line_dedups_on(mem, again):
    args = dict(kind="promote", day=DAY, source_path=folder.daily_path(DAY), trace_id="t1")
    assert pending_mod.hold(mem, claim="The mortgage \u2014 fixed \u2014 is 410000", **args) is True
    assert pending_mod.hold(mem, claim=again, **args) is False
    assert pending_mod.standing(kind="promote", claim=again) is True


def _hold_an_outside_claim(mem, claim="The NAS is called wrenlow."):
    """The real path: an unattended curate run reads an `[outside]` day claim and holds it."""
    from core.memory.app import curate as curate_mod
    from core.memory.domain import lineage
    from tests.doubles import scripted_asker
    from tests.memory.test_curate import Scripted

    folder.append_claim(mem, DAY, "The NAS is called wrenlow", "mail", actor="owner:chat",
                        trace_id="t0", lineage=lineage.OUTSIDE)
    model = Scripted({"promote": [{"from": "D1", "claim": claim,
                                   "quote": "The NAS is called wrenlow"}], "supersede": []})
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(model),
                             attended=False)
    assert done.pending == 1
    (held,) = pending_mod.held()
    return held


def test_an_outside_claim_never_reaches_memory_md_without_a_keep(mem):
    from core.memory.adapters import store

    held = _hold_an_outside_claim(mem)
    assert held.lineage == "outside" and held.kind == "promote"
    assert held.source_path == folder.daily_path(DAY) and held.day == DAY
    assert not store.resolve(folder.MEMORY_FILE).exists()
    pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "hold"}],
                       trace_id="d1")
    assert not store.resolve(folder.MEMORY_FILE).exists()
    pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "keep"}],
                       trace_id="d2")
    assert [c.text for c in folder.claims(folder.MEMORY_FILE)] == [held.claim]


def test_decide_keep_writes_the_claim_to_the_head_with_its_outside_label_and_strikes_the_held_line(mem):
    held = _hold_an_outside_claim(mem)
    done = pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "keep"}],
                              trace_id="d1")
    (head,) = folder.claims(folder.MEMORY_FILE)
    assert head.lineage == "outside"
    assert head.source == f"[outside] curation, from {folder.daily_path(DAY)}, {DAY}"
    assert [(d["decision"], d["path"]) for d in done] == [("keep", folder.MEMORY_FILE)]
    assert done[0]["audit_id"]
    assert pending_mod.held() == []
    assert folder.claims(folder.PENDING_FILE)[0].struck


def test_decide_hold_leaves_pending_head_byte_identical(mem):
    from core.memory.adapters import store

    held = _hold_an_outside_claim(mem)
    before = store.resolve(folder.PENDING_FILE).read_bytes()
    done = pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "hold"}],
                              trace_id="d1")
    assert store.resolve(folder.PENDING_FILE).read_bytes() == before
    assert not store.resolve(folder.MEMORY_FILE).exists()
    assert [d["decision"] for d in done] == ["hold"]


def test_a_tainted_derived_hold_keeps_that_weaker_label_and_a_missing_origin_is_never_own(mem):
    folder.append_line(mem, folder.PENDING_FILE, "promote (tainted-derived): Fact A.",
                       f"curation, from {folder.daily_path(DAY)}, {DAY}", heading="# P",
                       actor="curation", trace_id="t")
    folder.append_line(mem, folder.PENDING_FILE, "promote: Fact B.",
                       f"curation, from {folder.daily_path(DAY)}, {DAY}", heading="# P",
                       actor="curation", trace_id="t")
    a, b = pending_mod.held()
    assert (a.lineage, b.lineage) == ("tainted-derived", "tainted-derived")


def test_keeps_over_the_head_cap_refuse_the_whole_batch_drops_included(mem, monkeypatch):
    from core.memory.adapters import store
    from core.memory.domain import memcap

    held = _hold_an_outside_claim(mem)
    before = store.resolve(folder.PENDING_FILE).read_text()
    monkeypatch.setattr(memcap, "would_exceed_cap_all", lambda *a: True)
    with pytest.raises(pending_mod.NoRoom):
        pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "keep"}],
                           trace_id="d1")
    assert store.resolve(folder.PENDING_FILE).read_text() == before
    assert pending_mod.held() == [held]


def test_a_batch_naming_a_line_that_is_not_held_applies_nothing(mem):
    from core.memory.adapters import store

    held = _hold_an_outside_claim(mem)
    with pytest.raises(ValueError):
        pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "keep"},
                                 {"line": 99, "text": "nope", "decision": "drop"}],
                           trace_id="d1")
    assert not store.resolve(folder.MEMORY_FILE).exists()
    assert pending_mod.held() == [held]


def _low_cap(monkeypatch, n):
    from core.memory.domain import caps as caps_mod

    live = caps_mod.caps()
    monkeypatch.setattr(caps_mod, "caps", lambda: {**live, "memory_md_bytes": n})


def test_a_drop_lands_on_a_head_already_over_its_cap(mem, monkeypatch):
    held = _hold_an_outside_claim(mem)
    folder.append_line(mem, folder.MEMORY_FILE, "x" * 300, "own", heading="# MEMORY",
                       actor="owner:chat", trace_id="t")
    _low_cap(monkeypatch, 100)
    pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "drop"}],
                       trace_id="d1")
    assert pending_mod.held() == []


def test_two_keeps_that_each_fit_alone_are_refused_together(mem, monkeypatch):
    from core.memory.adapters import store

    a = _hold_an_outside_claim(mem, "The NAS is called wrenlow.")
    folder.append_line(mem, folder.PENDING_FILE, "promote: The vet is Dr Marlowe.",
                       f"curation, from {folder.daily_path(DAY)}, {DAY}", heading="# P",
                       actor="curation", trace_id="t")
    a, b = pending_mod.held()
    size = len(store.resolve(folder.PENDING_FILE).read_bytes())
    _low_cap(monkeypatch, 120)
    both = [{"line": h.line, "text": h.claim, "decision": "keep"} for h in (a, b)]
    with pytest.raises(pending_mod.NoRoom):
        pending_mod.decide(mem, both, trace_id="d1")
    assert len(store.resolve(folder.PENDING_FILE).read_bytes()) == size
    assert not store.resolve(folder.MEMORY_FILE).exists()
    pending_mod.decide(mem, both[:1], trace_id="d2")
    assert [h.claim for h in pending_mod.held()] == [b.claim]


def test_strike_one_finds_a_held_claim_whose_em_dash_was_stored_as_a_hyphen(mem):
    claim = "The NAS — wrenlow — is in the loft."
    assert pending_mod.hold(mem, kind="promote", claim=claim, day=DAY,
                            source_path=folder.daily_path(DAY), trace_id="t1")
    assert pending_mod.strike_one(mem, "promote", claim, DAY, "t2") == 1
    assert all(c.struck for c in folder.claims(folder.PENDING_FILE))


OLD, NEW = "Mira's dentist is Dr. Hale", "Mira's dentist is now Dr. Park"


def _hold_a_supersede(mem, *, trace="c1", newer=(NEW,), by="D1", label="own"):
    """The real path: an unattended run proposes that the owner's newer day claim replaces a head line, and holds it for a yes."""
    from core.memory.app import curate as curate_mod
    from core.memory.domain import lineage
    from tests.doubles import scripted_asker, write_note
    from tests.memory.test_curate import Scripted

    if not folder.claims(folder.MEMORY_FILE):
        write_note("MEMORY.md", f"# MEMORY\n- {OLD} — {lineage.stamp('you, chat, 2026-09-01', lineage.OWN)}\n")
    for text in newer:
        if text not in [c.text for c in folder.claims(folder.daily_path(DAY))]:
            folder.append_claim(mem, DAY, text, "you, chat", actor="owner:chat", trace_id="t0", lineage=label)
    model = Scripted({"promote": [], "supersede": [{"memory": "M1", "by": by}]})
    curate_mod.curate(mem, trace_id=trace, day=DAY, asker=scripted_asker(model), attended=False)


def test_a_held_supersede_names_both_facts_and_wears_the_newer_claims_label(mem):
    """The old fact is in no day note, so reading its label there found none and tagged the owner's own fact "from a web page"."""
    _hold_a_supersede(mem)
    (held,) = pending_mod.held()
    assert (held.kind, held.claim, held.by, held.lineage) == ("supersede", OLD, NEW, "own")
    assert f"supersede: {OLD} (replaced by: {NEW})" in folder.read(folder.PENDING_FILE)


def test_a_held_supersede_of_a_fact_built_from_outside_still_wears_that_label(mem):
    _hold_a_supersede(mem, label="tainted-derived")
    assert [h.lineage for h in pending_mod.held()] == ["tainted-derived"]


def test_keep_on_a_held_supersede_strikes_the_old_line_for_the_day_claim_that_replaces_it(mem):
    from core.memory.domain import claimid, fate

    _hold_a_supersede(mem)
    (held,) = pending_mod.held()
    done = pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "keep"}], trace_id="d1")
    (old,) = folder.claims(folder.MEMORY_FILE)
    day_claim = folder.claims(folder.daily_path(DAY))[0]
    assert old.struck and old.text == OLD
    assert fate.superseded_by(old.struck_why) == claimid.claim_ids(folder.daily_path(DAY), [day_claim.text])[0]
    assert [(d["decision"], d["path"]) for d in done] == [("keep", folder.MEMORY_FILE)] and done[0]["audit_id"]
    assert pending_mod.held() == [] and folder.claims(folder.PENDING_FILE)[0].struck_why == "kept by the owner"


def test_discard_on_a_held_supersede_keeps_the_old_line(mem):
    _hold_a_supersede(mem)
    (held,) = pending_mod.held()
    pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "drop"}], trace_id="d1")
    assert [(c.text, c.struck) for c in folder.claims(folder.MEMORY_FILE)] == [(OLD, False)]
    assert pending_mod.held() == [] and folder.claims(folder.PENDING_FILE)[0].struck_why == "dropped by the owner"


def test_keep_on_a_held_supersede_whose_old_line_is_gone_strikes_only_the_question(mem):
    _hold_a_supersede(mem)
    (held,) = pending_mod.held()
    folder.supersede(mem, folder.MEMORY_FILE, 2, "forgotten by the owner", actor="owner:api", trace_id="t7", expect=OLD)
    done = pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "keep"}], trace_id="d1")
    assert done[0]["audit_id"] == "" and pending_mod.held() == []
    assert folder.claims(folder.MEMORY_FILE)[0].struck_why == "forgotten by the owner"


def test_a_second_run_holding_the_same_claim_replaces_the_waiting_line_instead_of_adding_one(mem):
    other = "Mira's dentist is now Dr. Okafor"
    _hold_a_supersede(mem)
    _hold_a_supersede(mem, trace="c2", newer=(NEW, other), by="D2")
    (held,) = pending_mod.held()
    assert (held.claim, held.by) == (OLD, other)
    assert [(c.struck, c.struck_why) for c in folder.claims(folder.PENDING_FILE)] == [(True, "replaced by a newer hold"), (False, "")]


def test_a_second_run_holding_the_very_same_replacement_adds_nothing(mem):
    _hold_a_supersede(mem)
    _hold_a_supersede(mem, trace="c2")
    assert len(folder.claims(folder.PENDING_FILE)) == 1 and len(pending_mod.held()) == 1


def test_a_replacing_hold_strikes_the_old_question_and_adds_the_new_one_in_one_write(mem, monkeypatch):
    _hold_a_supersede(mem)
    writes = []
    real = folder._replace
    monkeypatch.setattr(folder, "_replace", lambda *a, **k: writes.append(a[1]) or real(*a, **k))
    other = "Mira's dentist is now Dr. Okafor"
    landed = pending_mod.hold(mem, kind="supersede", claim=OLD, by=other, day=DAY, source_path=folder.daily_path(DAY), trace_id="c2")
    assert landed is True and writes == [folder.PENDING_FILE]
    assert [(c.struck, _split_by(c.text)) for c in folder.claims(folder.PENDING_FILE)] == [(True, NEW), (False, other)]


def _split_by(text):
    return text.rsplit("(replaced by: ", 1)[1].removesuffix(")")


def test_a_replacing_hold_that_cannot_land_leaves_the_old_question_waiting(mem, monkeypatch):
    """The strike and the new line are one write: a refused write used to leave the claim struck with no question in its place."""
    _hold_a_supersede(mem)

    other, real = "Mira's dentist is now Dr. Okafor", folder._replace

    def refuse_the_new_question(*a, **k):
        if other in a[2]:
            raise sw.Diverged("lost the race", expected="a", found="b")
        return real(*a, **k)

    monkeypatch.setattr(folder, "_replace", refuse_the_new_question)
    landed = pending_mod.hold(mem, kind="supersede", claim=OLD, by=other, day=DAY,
                              source_path=folder.daily_path(DAY), trace_id="c2")
    assert landed is False
    (held,) = pending_mod.held()
    assert (held.claim, held.by) == (OLD, NEW) and [c.struck for c in folder.claims(folder.PENDING_FILE)] == [False]


def test_keep_is_for_the_kinds_decide_keeps_and_the_digest_counts_by_the_same_list(mem):
    assert pending_mod.shapes.KEEPABLE_KINDS == ("promote", "supersede", pending_mod.PERSON_KIND, pending_mod.IMPORT_KIND)
    folder.append_line(mem, folder.PENDING_FILE, "area money: The mortgage is fixed", f"curation, from {folder.daily_path(DAY)}, {DAY}",
                       heading="# Pending head changes", actor="curation", trace_id="t1")
    (held,) = pending_mod.held()
    with pytest.raises(ValueError, match="judge it with"):
        pending_mod.decide(mem, [{"line": held.line, "text": held.claim, "decision": "keep"}], trace_id="d1")
