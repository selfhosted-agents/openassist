"""gateway/vocabulary/words.json as the console reads it. gateway/testdata/vocabulary-cases.json holds both sides to one set of answers."""

from __future__ import annotations

import fnmatch
import json
import tomllib
from pathlib import Path

import pytest

from core import vocabulary
from core.inference import toolsummary
from core.plugins.domain import effects
from core.plugins.domain.workload_spec import Direction

ROOT = Path(__file__).resolve().parents[2]
WORDS = "gateway/vocabulary/words.json"
LISTS = json.loads((ROOT / WORDS).read_text(encoding="utf-8"))
CASES = json.loads((ROOT / "gateway/testdata/vocabulary-cases.json").read_text(encoding="utf-8"))


def _wrong_tools() -> list[str]:
    return [f"{how} {name}" for how, answers in CASES["tools"].items() for answer, names in answers.items() for name in names
            if effects.sends(name, Direction(how)) is not (answer == "sends")]


def test_the_console_answers_the_shared_cases():
    assert _wrong_tools() == []
    for key in CASES["recipients"]:
        assert toolsummary.summarise("send", {key: "a@x.example"}) == ("to a@x.example" if key in CASES["said_bare"] else f"to {key}: a@x.example")
    deep: object = "a@x.example"
    for _ in range(CASES["address_depth"]):
        deep = [deep]
    assert toolsummary.address_text(deep) == "a@x.example" and toolsummary.address_text([deep]) == ""


def test_every_word_has_a_case(monkeypatch):
    untested = []
    for name in ("_RUNS", "_SENDS", "_SENDS_UNLESS_READ", "_DRAFTED", "_PEOPLE", "_READS", "_CHANGES"):
        words = getattr(effects, name)
        for word in words:
            monkeypatch.setattr(effects, name, words - {word})
            untested += [] if _wrong_tools() else [word]
        monkeypatch.setattr(effects, name, words)
    assert untested == [], "add a tool name to vocabulary-cases.json that only this word decides"
    assert [LISTS["recipient_keys"], sorted(LISTS["bare_recipient_keys"]), LISTS["address_fields"]] == \
        [CASES["recipients"], sorted(CASES["said_bare"]), CASES["address_fields"]]


@pytest.mark.parametrize("text", [None, "", "{", "{}", json.dumps(LISTS | {"send_words": []}), json.dumps(LISTS | {"sned_words": ["send"]}),
                                  json.dumps(LISTS | {"recipient_keys": ["reply_to"]})],
                         ids=["no file", "empty file", "malformed", "missing list", "empty list", "unknown key", "a word that matches nothing"])
def test_bad_words_stop_the_start(text, tmp_path):
    if text is not None:
        (tmp_path / "words.json").write_text(text, encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"OpenAssist cannot start: its word lists \(.*words\.json\)"):
        vocabulary.load(tmp_path / "words.json")


def test_the_words_ship_in_the_wheel_and_the_image():
    wheel = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert wheel["force-include"].get(WORDS) == f"core/_shipped/{WORDS}"
    assert f"\nCOPY {WORDS} ./{WORDS}\n" in (ROOT / "deploy/openassist.Dockerfile").read_text(encoding="utf-8")
    ignored = [line.strip("/") for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if line and line[0] not in "#!"]
    assert [p for p in ignored if fnmatch.fnmatch(WORDS, p) or fnmatch.fnmatch(WORDS, f"{p}/*")] == []
