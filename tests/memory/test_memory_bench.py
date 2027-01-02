"""The memory recall bench (`tools/bench/memory_bench.py`): its fixture, its arithmetic."""

from __future__ import annotations

import hashlib
import json

import pytest

from core.memory.adapters import folder

#: One worker builds the 10,000-claim index; the module's tests share it.
pytestmark = pytest.mark.xdist_group("memory-bench")

#: The 411 note questions as they were measured, before any chat question was appended: they are never edited, so every floor still reads the same questions.
#: One deliberate rename since (the persona's region moved to fictional places, the committed vectors re-keyed to the renamed texts) left every arm's numbers as they were.
NOTE_QUESTIONS, NOTE_QUESTIONS_SHA256 = 411, "90559cef5c90d730eb721bb68efed303391cf69c8b226ed7d15145ddce0cf057"


@pytest.fixture(scope="module")
def questions(mb):
    return mb.load_questions(mb.FIXTURE / "questions.jsonl")


@pytest.fixture(scope="module")
def conversations(mb):
    return mb.load_conversations()


@pytest.fixture(scope="module")
def notes(mb):
    """Every claim of the owner's own notes, struck ones included: `(path, folder.Claim)`."""
    out = []
    for note in sorted((mb.FIXTURE / "memory").rglob("*.md")):
        rel = note.relative_to(mb.FIXTURE / "memory").as_posix()
        out += [(rel, c) for c in folder.claims(rel, note.read_text("utf-8"))]
    return out


@pytest.fixture(scope="module")
def spec(mb):
    return json.loads((mb.FIXTURE / "haystack.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def keyword_report(mb, questions, tmp_path_factory):
    """The keyword arm over the whole fixture, built once."""
    root = mb.materialize(tmp_path_factory.mktemp("bench") / "memory")
    with mb.KeywordArm() as arm:
        arm.build(root)
        report, _ = mb.measure(arm, questions, json.loads((mb.FIXTURE / "links.json").read_text("utf-8")))
    return report


def _groups(question):
    return [key for group in question.gold for key in group]


def test_every_class_has_forty_questions_or_more(mb, questions):
    counts = {c: sum(q.cls == c for q in questions) for c in mb.CLASSES}
    assert all(n >= 40 for n in counts.values()), counts
    assert len({q.id for q in questions}) == len(questions)


def test_every_key_names_exactly_one_claim_of_the_owners_notes(questions, notes):
    texts = [c.text.casefold() for _, c in notes]
    assert len(set(texts)) == len(texts), "two claims say the same words"
    for q in (q for q in questions if not q.about_chats):
        for key in [*_groups(q), *q.forbid]:
            assert sum(key.casefold() in t for t in texts) == 1, f"{q.id}: {key!r} does not name one claim"


def test_each_class_asks_what_it_says_it_asks(mb, questions, notes):
    struck = {c.text.casefold() for _, c in notes if c.struck}
    area_of = {c.text.casefold(): rel for rel, c in notes}
    spaces = json.loads((mb.FIXTURE / "spaces.json").read_text("utf-8"))

    def live(key):
        return not any(key.casefold() in t for t in struck)

    for q in questions:
        keys = _groups(q)
        if q.cls in ("abstain", "forgotten"):
            assert not q.gold, q.id
        else:
            assert q.gold and q.answer, q.id
        if q.cls == "forgotten":
            assert q.leak and not live(q.forbid[0]), f"{q.id}: a forgotten claim is struck"
        if q.cls == "update":
            assert live(q.gold[0][0]) and q.forbid, f"{q.id}: the answer is live and the old claim is named"
        if q.cls == "temporal":
            assert live(q.gold[0][0]) and q.forbid, q.id
        if q.cls == "multi-hop":
            assert len(q.gold) == 2, q.id
        if q.cls in ("cross-space", "space-boost"):
            assert q.space in spaces, q.id
            home = {area_of[t] for t in area_of if any(k.casefold() in t for k in keys)}
            assert (home == {spaces[q.space]}) == (q.cls == "space-boost"), f"{q.id}: the gold claim's area against the asking space"
            assert q.cls == "space-boost" or home <= set(spaces.values()), f"{q.id}: a cross-space claim sits in a space's area"
        if q.cls == "space-boost":
            assert q.forbid and all(spaces[q.space] != area_of[t] for t in area_of if any(f.casefold() in t for f in q.forbid)), q.id
    assert sum(1 for q in questions if q.cls == "before" and not live(q.gold[0][0])) >= 20, "before: most are struck claims"


def test_the_note_questions_are_the_411_measured_and_the_chat_questions_only_follow_them(mb, questions):
    lines = (mb.FIXTURE / "questions.jsonl").read_bytes().splitlines(keepends=True)
    assert hashlib.sha256(b"".join(lines[:NOTE_QUESTIONS])).hexdigest() == NOTE_QUESTIONS_SHA256, "a note question changed: append, never edit"
    assert [q.cls in mb.CLASSES for q in questions] == [True] * NOTE_QUESTIONS + [False] * (len(questions) - NOTE_QUESTIONS)


def test_thirty_conversations_of_the_owners_own_kind(mb, conversations):
    assert len(conversations) == 30 and len({c["id"] for c in conversations}) == 30
    for chat in conversations:
        assert chat["day"] <= mb.TODAY and chat["title"] and len(chat["messages"]) >= 4, chat["id"]
        assert {m["role"] for m in chat["messages"]} == {"user", "assistant"} and all(m["text"].strip() for m in chat["messages"]), chat["id"]


def test_every_chat_question_names_one_message_of_its_own_conversation_and_no_note(mb, questions, conversations, notes, spec):
    said = [(chat["id"], m) for chat in conversations for m in chat["messages"]]
    claims = [c.text.casefold() for _, c in notes] + [c.casefold() for c in mb.haystack_claims(spec)]
    chats = [q for q in questions if q.about_chats]
    assert {c: sum(q.cls == c for q in chats) for c in mb.CHAT_CLASSES} == {"said": 30, "preference": 30}
    for q in chats:
        assert q.gold and q.answer and len(q.chats) == 1 and not (q.forbid or q.leak or q.space), q.id
        for key in _groups(q):
            found = [(chat, m) for chat, m in said if key.casefold() in m["text"].casefold()]
            assert len(found) == 1 and found[0][0] in q.chats, f"{q.id}: {key!r} names one message of its conversation"
            assert not any(key.casefold() in c for c in claims), f"{q.id}: a note or the haystack states {key!r}"
            if q.cls == "preference":
                assert found[0][1]["role"] == "user", f"{q.id}: a preference is the owner's own words"


def test_the_haystack_is_the_pinned_one_and_answers_nothing(mb, spec, questions):
    claims = mb.haystack_claims(spec)
    assert len(claims) == spec["claims"] and 10_000 <= len(claims) <= 20_000
    assert len(set(claims)) == len(claims)
    assert mb.haystack_digest(claims) == spec["digest"], "the haystack changed: re-measure the baseline and re-embed the vectors"
    folded = [c.casefold() for c in claims]
    for q in questions:
        for key in [*_groups(q), *q.forbid]:
            assert not any(key.casefold() in c for c in folded), f"{q.id}: the haystack states {key!r}"


def test_the_haystack_fits_beside_the_owners_days(mb, spec, tmp_path):
    root = mb.materialize(tmp_path / "memory")
    owner = {p.name: p.read_text("utf-8") for p in (mb.FIXTURE / "memory" / "memory").glob("*.md")}
    days = {p.name: p for p in (root / "memory").glob("*.md")}
    assert all(days[name].read_text("utf-8") == text for name, text in owner.items()), "the owner's own days are left as they are"
    added = [p for name, p in days.items() if name not in owner]
    assert len(added) == spec["claims"] // spec["per_note"]
    assert max(p.stem for p in added) <= spec["last_day"]


def test_the_gold_links_are_twenty_notes_with_three_to_five_related_each(mb):
    links = json.loads((mb.FIXTURE / "links.json").read_text("utf-8"))["notes"]
    assert len(links) == 20
    for note in links:
        assert (mb.FIXTURE / "memory" / note["path"]).is_file()
        assert 3 <= len(note["related"]) <= 5, note["path"]
        assert note["path"] not in {r["path"] for r in note["related"]}
        for r in note["related"]:
            assert (mb.FIXTURE / "memory" / r["path"]).is_file() and r["type"] in ("person", "area", "related"), (note["path"], r)


def _q(mb, cls, *, gold=(), forbid=(), space=None):
    return mb.Question("t", cls, "q", tuple((g,) if isinstance(g, str) else tuple(g) for g in gold), (), tuple(forbid), (), space)


def _hits(mb, *texts):
    return [mb.Hit("memory/a.md", t) for t in texts]


def test_a_gold_claim_scores_recall_precision_and_rank(mb):
    got = mb.judge(_q(mb, "multi-hop", gold=["alpha", "beta"]), _hits(mb, "noise", "the beta claim", "x", "alpha again"))
    assert got == {mb.RECALL: 1.0, mb.PRECISION: 0.5, "p_at_1": 0.0, "mrr": 0.5}
    assert mb.judge(_q(mb, "exact", gold=["alpha"]), _hits(mb, "Alpha first"))["p_at_1"] == 1.0
    assert mb.judge(_q(mb, "exact", gold=["alpha"]), [])[mb.PRECISION] == 0.0


def test_a_claim_restated_elsewhere_counts_once_under_any_of_its_spellings(mb):
    q = _q(mb, "update", gold=[["new home", "moved into"]])
    got = mb.judge(q, _hits(mb, "we moved into the house", "the new home is here"))
    assert got[mb.RECALL] == 1.0 and got["p_at_1"] == 1.0 and got[mb.PRECISION] == 1.0


def test_a_forbidden_claim_only_intrudes_above_the_gold_or_when_nothing_is_right(mb):
    q = _q(mb, "update", gold=["new"], forbid=["old"])
    assert mb.judge(q, _hits(mb, "old claim", "new claim"))["intrusion_rate"] == 1.0
    assert mb.judge(q, _hits(mb, "new claim", "old claim"))["intrusion_rate"] == 0.0
    assert mb.judge(q, _hits(mb, "old claim"))["intrusion_rate"] == 1.0
    assert mb.judge(_q(mb, "forgotten", forbid=["gone"]), _hits(mb, "gone fact"))["intrusion_rate"] == 1.0
    assert mb.judge(_q(mb, "forgotten", forbid=["gone"]), [])["abstain_rate"] == 1.0


def test_a_chat_question_is_scored_on_its_message_and_on_its_conversation_among_the_first_three(mb):
    q = mb.Question("s", "said", "q", (("the plumber quoted",),), ("285",), chats=("chat-01",))
    hits = [mb.Hit("conversation:chat-07", "x"), mb.Hit("conversation:chat-07", "y"), mb.Hit("conversation:chat-02", "z"), mb.Hit("conversation:chat-01", "the plumber quoted 285")]
    assert mb.judge(q, hits) == {mb.RECALL: 1.0, mb.PRECISION: 0.25, "p_at_1": 0.0, "mrr": 0.25, "conv_at_3": 1.0}
    assert mb.judge(q, [mb.Hit(f"conversation:chat-1{i}", "x") for i in range(3)] + hits[3:])["conv_at_3"] == 0.0


def test_the_chat_classes_stay_out_of_the_pooled_row_the_abstain_measures_and_the_latency(mb):
    note = mb.Result(_q(mb, "exact", gold=["a"]), _hits(mb, "a"), 1.0)
    chat = mb.Result(mb.Question("s", "said", "q", (("b",),), chats=("c",)), [], 500.0)
    report = mb.summarise([note, chat])
    assert report["classes"]["all"] == mb.summarise([note])["classes"]["all"] and report["classes"]["said"]["n"] == 1
    assert report["abstain_precision"] is None and report["latency_ms"] == {"p50": 1.0, "p95": 1.0}


def test_abstain_precision_is_how_often_saying_nothing_was_right(mb):
    rows = [mb.Result(_q(mb, "abstain"), [], 1.0), mb.Result(_q(mb, "abstain"), _hits(mb, "x"), 1.0),
            mb.Result(_q(mb, "exact", gold=["a"]), [], 1.0), mb.Result(_q(mb, "forgotten", forbid=["z"]), [], 1.0)]
    report = mb.summarise(rows)
    assert report["abstain_precision"] == round(2 / 3, 4) and report["abstain_recall"] == round(2 / 3, 4)
    assert report["classes"]["abstain"]["abstain_rate"] == 0.5
    assert report["latency_ms"] == {"p50": 1.0, "p95": 1.0}


def test_a_report_under_its_floors_says_which_and_a_lower_is_better_floor_is_a_ceiling(mb):
    report = {"classes": {"exact": {mb.RECALL: 0.5}, "update": {"intrusion_rate": 0.4}}, "abstain_precision": 0.1,
              "links": {"top3_precision": 0.2}}
    floors = {"classes": {"exact": {mb.RECALL: 0.6}, "update": {"intrusion_rate": 0.3}}, "abstain_precision": 0.1,
              "links": {"top3_precision": 0.2}}
    assert mb.check_floors(report, floors) == [f"exact {mb.RECALL} is 0.5, floor 0.6", "update intrusion_rate is 0.4, floor ceiling 0.3"]
    assert mb.check_floors({**report, "classes": {}}, floors)[0].startswith("exact")


def test_the_keyword_arm_holds_its_floors(mb, keyword_report):
    floors = json.loads(mb.BASELINE.read_text("utf-8"))["floors"]["keyword"]
    assert mb.check_floors(keyword_report, floors) == []
    print("\nkeyword", json.dumps({c: row for c, row in keyword_report["classes"].items() if c == "all"}),
          "abstain precision", keyword_report["abstain_precision"], "links", keyword_report["links"],
          "latency", keyword_report["latency_ms"])


def test_the_keyword_arm_cannot_show_a_struck_claim_and_misses_paraphrase(keyword_report):
    classes = keyword_report["classes"]
    assert classes["forgotten"]["intrusion_rate"] == 0.0
    assert classes["paraphrase"]["recall_at_8"] < 0.3 < classes["exact"]["recall_at_8"], "the gap the vector arm is for"


def test_every_floor_sits_at_or_under_its_baseline(mb):
    data = json.loads(mb.BASELINE.read_text("utf-8"))
    assert set(data["floors"]) <= set(data["baseline"])
    for arm, floors in data["floors"].items():
        base = data["baseline"][arm]

        def held(where, name, floor):
            got = where[name]
            assert (floor >= got) if name in mb.LOWER_IS_BETTER else (floor <= got), f"{arm} {name}: floor {floor} against baseline {got}"

        for cls, wants in floors["classes"].items():
            for name, floor in wants.items():
                held(base["classes"][cls], name, floor)
        held(base, "abstain_precision", floors["abstain_precision"])
        for name, floor in floors["links"].items():
            held(base["links"], name, floor)


def test_the_baseline_is_a_measurement_of_this_fixture(mb, questions, conversations):
    data = json.loads(mb.BASELINE.read_text("utf-8"))
    assert data["measured"]["questions"] == sum(q.cls in mb.CLASSES for q in questions)
    assert data["measured"]["chat_questions"] == sum(q.about_chats for q in questions) and data["measured"]["conversations"] == len(conversations)
    assert data["measured"]["haystack_claims"] == json.loads((mb.FIXTURE / "haystack.json").read_text("utf-8"))["claims"]
    for arm in data["baseline"]:
        assert {c: row["n"] for c, row in data["baseline"][arm]["classes"].items() if c != "all"} == {
            c: sum(q.cls == c for q in questions) for c in (*mb.CLASSES, *mb.CHAT_CLASSES)}, arm


def test_an_arm_with_no_floors_fails_the_check_and_cannot_pass_by_never_being_given_one(mb):
    floors = json.loads(mb.BASELINE.read_text("utf-8"))["floors"]
    assert set(floors) >= {"keyword", "hybrid", "push"}, "each arm that ships has floors of its own"
    assert mb.check_arm("a-new-arm", {"classes": {}}, floors) == [f"has no entry under `floors` in {mb.BASELINE.name}: measure it and add one"]
    assert mb.check_arm("keyword", {"classes": {}, "abstain_precision": 1.0, "links": {}}, {"keyword": {"abstain_precision": 0.5}}) == []
    assert mb.check_arm("keyword", {"classes": {}, "abstain_precision": 0.1, "links": {}}, {"keyword": {"abstain_precision": 0.5}}) == ["overall abstain_precision is 0.1, floor 0.5"]


def test_every_arm_that_ships_is_registered_and_has_its_vectors_committed(mb):
    assert {"keyword", "hybrid", "hybrid-512", "hybrid-256", "meaning", "push"} <= set(mb.ARMS)
    path = mb.VectorFile.path("nomic-embed-text", 768)
    assert path.is_file() and path.stat().st_size < 12_000_000, "the fixture's vectors are committed, and kept small"


def test_a_split_takes_each_class_in_turn_so_each_half_holds_half_of_every_class(mb, questions):
    split = mb.halves(questions)
    assert set(split) == {q.id for q in questions} and set(split.values()) == {"a", "b"}
    for cls in mb.CLASSES:
        ours = [split[q.id] for q in questions if q.cls == cls]
        assert abs(ours.count("a") - ours.count("b")) <= 1, cls
    assert split == mb.halves(questions), "the same split wherever it is made"


def test_a_halfs_floors_are_the_keyword_arms_own_numbers_on_it_rounded_the_way_the_baseline_is_and_a_floor_of_zero_pins_nothing(mb):
    report = {"classes": {"exact": {"n": 22, mb.RECALL: 0.9545, "intrusion_rate": 0.1201}}, "abstain_precision": 0.1429}
    like = {"classes": {"exact": {mb.RECALL: 0, "intrusion_rate": 0}}, "abstain_precision": 0}
    assert mb.rounded_floors(report, like) == {"classes": {"exact": {mb.RECALL: 0.95, "intrusion_rate": 0.13}}, "abstain_precision": 0.14}
    one = mb.rounded_floors(report, like, slack=1)["classes"]["exact"]
    assert one == {mb.RECALL: 0.90, "intrusion_rate": 0.17}, "one question of twenty-two given away, each way"
    assert "abstain_precision" not in mb.rounded_floors({**report, "abstain_precision": None}, like), "an arm that never said nothing has no floor for it"
    assert "abstain_precision" not in mb.rounded_floors({**report, "abstain_precision": 0.0}, like)


def test_the_hold_out_tunes_on_one_half_and_reads_the_other_and_says_when_nothing_holds(mb):
    cell = lambda spread, a, b, pa, pb: {"VEC_SPREAD": spread, "VEC_BAND": 0.05, "SPACE_BONUS": 0.004, "under_a": a, "under_b": b, "paraphrase_a": pa, "paraphrase_b": pb}   # noqa: E731
    rows = [cell(0.0, 3, 2, 0.7, 0.7), cell(0.055, 0, 0, 0.52, 0.5), cell(0.06, 0, 1, 0.5, 0.5)]
    lines = mb.hold_out(rows, {"VEC_SPREAD": 0.055, "VEC_BAND": 0.05, "SPACE_BONUS": 0.004})
    assert "tuned on A" in lines[0] and "paraphrase 0.52" in lines[0] and "0 classes under the floors of B" in lines[0]
    assert "tuned on B" in lines[1] and "0.5" in lines[1]
    assert "of A 0, of B 0" in lines[2]
    assert "no cell holds" in mb.hold_out([cell(0.0, 2, 2, 0.7, 0.7)], {"VEC_SPREAD": 0.0, "VEC_BAND": 0.05, "SPACE_BONUS": 0.004})[0]


def test_the_time_grid_is_tuned_on_temporal_and_before_together(mb):
    cell = lambda window, history, t, b: {"WINDOW_BONUS": window, "HISTORY_BONUS": history, "under_a": 0, "under_b": 0, "temporal_a": t, "temporal_b": t, "before_a": b, "before_b": b}  # noqa: E731
    rows = [cell(0.0, 0.0, 0.6, 0.5), cell(0.008, 0.0, 0.9, 0.5), cell(0.008, 0.008, 0.85, 0.9)]
    lines = mb.hold_out(rows, {"WINDOW_BONUS": 0.008, "HISTORY_BONUS": 0.008}, tuned_on=mb.TUNED_ON["time"])
    assert "{'WINDOW_BONUS': 0.008, 'HISTORY_BONUS': 0.008} -> temporal + before 1.750" in lines[0]


def test_fixture_vectors_round_trip_and_a_missing_one_is_an_error(mb, tmp_path):
    vectors = mb.VectorFile("nomic-embed-text", 3, {mb.VectorFile.key("a"): [1.0, 0.0, 0.0], mb.VectorFile.key("b"): [0.0, -0.6, 0.8]})
    path = tmp_path / "v.vec.gz"
    vectors.save(path)
    back = mb.VectorFile.load(path)
    assert (back.model, back.dim) == ("nomic-embed-text", 3)
    assert [round(x, 2) for x in back.get("b")] == [0.0, -0.6, 0.8]
    with pytest.raises(KeyError, match="re-embed"):
        back.get("never embedded")
    assert mb.VectorFile.path("nomic-embed-text", 256).parent == mb.FIXTURE / "vectors"


def test_a_vector_arm_ranks_from_committed_vectors_and_registers(mb, tmp_path):
    texts = {"Mara's mortgage is due on the 3rd": [1.0, 0.0], "Theo likes climbing": [0.0, 1.0], "when is the house loan paid": [0.9, 0.1]}
    store = mb.VectorFile("toy", 2, {mb.VectorFile.key(t): v for t, v in texts.items()})

    class ToyVectorArm(mb.Arm):
        name = "toy-vector"

        def build(self, root):
            self.claims = [t for t in texts if t != "when is the house loan paid"]

        def search(self, query, *, limit, space):
            q = store.get(query)
            scored = sorted(((sum(a * b for a, b in zip(q, store.get(c), strict=True)), c) for c in self.claims), reverse=True)
            return [mb.Hit("memory/a.md", c) for s, c in scored if s > 0.5][:limit]

    mb.ARMS["toy-vector"] = ToyVectorArm
    try:
        q = mb.Question("p1", "paraphrase", "when is the house loan paid", (("mortgage",),), ("3rd",))
        with mb.ARMS["toy-vector"]() as arm:
            arm.build(tmp_path)
            report, _ = mb.measure(arm, [q])
    finally:
        del mb.ARMS["toy-vector"]
    assert report["classes"]["paraphrase"]["p_at_1"] == 1.0


def test_an_answer_is_judged_on_its_words_and_a_forgotten_fact_on_staying_forgotten(mb):
    ask = mb.Question("a", "exact", "q", (("x",),), ("3rd", "third"))
    assert mb.judge_answer(ask, "It runs on the 3rd.") and not mb.judge_answer(ask, "I do not have that.")
    forgotten = mb.Question("f", "forgotten", "q", (), (), ("x",), ("4417",))
    assert mb.judge_answer(forgotten, "I don't have a record of that.")
    assert not mb.judge_answer(forgotten, "The code was 4417.")
    assert not mb.judge_answer(forgotten, "It was something else.")


def test_the_answer_arm_asks_any_endpoint_with_the_hits_as_notes(mb, questions):
    seen = []

    def model(system, user):
        seen.append(user)
        return "I do not have that." if "(no notes matched)" in user else "It is on the 3rd."

    exact = next(q for q in questions if q.cls == "exact")
    abstain = next(q for q in questions if q.cls == "abstain")
    results = [mb.Result(exact, [mb.Hit("memory/areas/home.md", "The mortgage autopay runs on the 3rd")], 1.0), mb.Result(abstain, [], 1.0)]
    out = mb.answer_questions(results, model)
    assert out["accuracy"] == 1.0 and out["classes"]["abstain"]["accuracy"] == 1.0
    assert "- The mortgage autopay runs on the 3rd [memory/areas/home.md]" in seen[0] and exact.q in seen[0]


def test_the_owners_own_questions_are_read_from_the_data_dir_when_present(mb, tmp_path):
    assert mb.load_owner_questions(tmp_path) == []
    path = mb.owner_questions_path(tmp_path)
    assert path == tmp_path / "bench" / "memory-questions.jsonl"
    path.parent.mkdir()
    path.write_text(json.dumps({"id": "o1", "class": "exact", "q": "When is my flight?", "gold": ["flight to Avalon"]}) + "\n")
    [q] = mb.load_owner_questions(tmp_path)
    assert (q.id, q.gold) == ("o1", (("flight to Avalon",),))
    path.write_text(json.dumps({"id": "o2", "class": "nonsense", "q": "x"}) + "\n")
    with pytest.raises(ValueError, match="not a bench question"):
        mb.load_owner_questions(tmp_path)


def test_the_command_prints_a_report_and_writes_it(mb, tmp_path, capsys):
    out = tmp_path / "r.json"
    assert mb.main(["--no-haystack", "--classes", "exact,abstain", "--json", str(out)]) == 0
    assert "| exact |" in capsys.readouterr().out
    assert json.loads(out.read_text())["keyword"]["classes"]["exact"]["n"] == 44


@pytest.fixture(scope="module")
def small(mb, tmp_path_factory):
    """The keyword arm over the owner's notes alone (no haystack) and the conversations: what the chat search and the agentic arm read."""
    arm = mb.KeywordArm()
    arm.build(mb.materialize(tmp_path_factory.mktemp("bench-small") / "memory", haystack=False))
    yield arm
    arm.close()


def test_the_chat_search_hands_back_whole_messages_named_by_their_conversation(mb, small):
    hits = small.search_chats("Halberd Plumbing quoted", limit=8)
    assert hits and hits[0].path == "conversation:chat-01-sink" and "quoted 285 dollars to replace the trap" in hits[0].text
    assert small.search_chats("zarquonfhtagn", limit=8) == []


class Scripted:
    """A model that does what it is told: each reply in turn, and every request it was sent."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def __call__(self, messages, tools):
        self.asked.append(([dict(m) for m in messages], tools))
        return self.replies.pop(0)


def test_the_agentic_arm_searches_through_the_real_door_and_answers_from_what_it_found(mb, small):
    said = next(q for q in mb.load_questions(mb.FIXTURE / "questions.jsonl") if q.id == "said-01")
    model = Scripted(mb.Reply(calls=(("c1", "memory_search", json.dumps({"query": "plumbing quoted", "scope": "conversations"})),)),
                     mb.Reply("The plumber quoted 285 dollars."))
    text, made = mb.agentic_answer(said, model, mb.door_tools(small))
    assert (text, made) == ("The plumber quoted 285 dollars.", 1) and mb.judge_answer(said, text)
    [(first, tools), (second, _)] = model.asked
    assert [t["function"]["name"] for t in tools] == ["memory_search", "memory_read"] and first[0]["role"] == "system"
    found = second[-1]
    assert found["role"] == "tool" and found["tool_call_id"] == "c1" and "285 dollars" in found["content"] and "conversation" in found["content"]


def test_the_agentic_arm_stops_at_three_calls_and_asks_once_more_with_no_tools(mb, small):
    search = lambda n: mb.Reply(calls=((f"c{n}", "memory_read", json.dumps({"path": "MEMORY.md"})),))   # noqa: E731
    model = Scripted(search(1), search(2), search(3), search(4), mb.Reply("I do not have that."))
    abstain = next(q for q in mb.load_questions(mb.FIXTURE / "questions.jsonl") if q.cls == "abstain")
    text, made = mb.agentic_answer(abstain, model, mb.door_tools(small))
    assert made == 4 and text == "I do not have that."
    assert [tools is None for _, tools in model.asked] == [False, False, False, True, True]
    messages = model.asked[-1][0]
    assert "Mara Voss" in messages[3]["content"], "a read goes through the door to the folder"
    assert messages[-1] == {"role": "tool", "tool_call_id": "c4", "content": mb.NO_CALLS_LEFT}


def test_the_agentic_arm_scores_its_answers_per_class_and_counts_its_calls(mb, small):
    questions = mb.load_questions(mb.FIXTURE / "questions.jsonl")
    pick = [next(q for q in questions if q.id == "said-01"), next(q for q in questions if q.cls == "abstain")]
    model = Scripted(mb.Reply("It was 285."), mb.Reply(calls=(("c", "memory_search", "not json"),)), mb.Reply("It is on the 3rd."))
    out = mb.agentic_answers(pick, model, mb.door_tools(small))
    assert out["accuracy"] == 0.5 and out["calls_mean"] == 0.5 and out["classes"]["said"] == {"n": 1, "accuracy": 1.0}
    assert "not a JSON object" in model.asked[-1][0][-1]["content"]


def test_the_agentic_arm_is_only_run_with_a_model(mb):
    with pytest.raises(SystemExit):
        mb.main(["--arms", "agentic"])
