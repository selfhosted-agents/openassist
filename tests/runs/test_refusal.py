"""The facts of a refusal are written by the room, so they are read as untrusted (`core/runs/refusal`)."""

from __future__ import annotations

import json

import pytest

from core.agent.loop import replay as replay_mod
from core.runs import refusal as refusal_mod

GOOD = {"reason": "tools_fill_window", "plugin": "github", "model": "qwen2.5:7b-instruct", "window": 16384, "tools": 17367}


def test_a_refusal_reads_back_as_it_was_written(db):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, GOOD)

    assert refusal_mod.read(db, "t1") == GOOD
    assert refusal_mod.read(db, "other") is None


@pytest.mark.parametrize("payload", [
    {**GOOD, "reason": "anything_the_room_likes"}, [GOOD], "tools_fill_window", None, {}, {"reason": 7}])
def test_a_reason_nobody_knows_is_no_refusal(db, payload):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, payload)

    assert refusal_mod.read(db, "t1") is None


@pytest.mark.parametrize("plugin", ["../../etc", "GitHub", "has space", "x" * 80, "", 7, "a/b", "javascript:alert(1)"])
def test_a_plugin_name_that_is_not_one_is_dropped_and_the_refusal_stands(db, plugin):
    """The page links to `/plugins/<name>`; a name that is not a plugin's slug must not become a path."""
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {**GOOD, "plugin": plugin})

    assert refusal_mod.read(db, "t1")["plugin"] is None


@pytest.mark.parametrize("count", [True, -1, 10**12, "16384", 1.5, None])
def test_a_count_that_is_not_a_plain_count_is_dropped(db, count):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {**GOOD, "window": count, "tools": count})

    found = refusal_mod.read(db, "t1")
    assert found["window"] is None and found["tools"] is None


def test_an_unparseable_payload_is_skipped_and_the_newest_good_one_wins(db):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, GOOD)
    with db:
        db.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES ('t1', 99, ?, '{not json', 1)", (refusal_mod.KIND,))
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {**GOOD, "plugin": "files"})
    with db:
        db.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES ('t1', 200, ?, '{not json', 1)", (refusal_mod.KIND,))

    assert refusal_mod.read(db, "t1")["plugin"] == "files"


def test_read_many_is_one_statement_for_a_whole_thread(db):
    replay_mod.checkpoint(db, "a", refusal_mod.KIND, GOOD)
    replay_mod.checkpoint(db, "b", refusal_mod.KIND, {**GOOD, "plugin": "files"})

    assert {t: r["plugin"] for t, r in refusal_mod.read_many(db, ["a", "b", "c"]).items()} == {"a": "github", "b": "files"}
    assert refusal_mod.read_many(db, []) == {}
    assert json.loads(json.dumps(refusal_mod.read(db, "a"))) == GOOD


def test_a_refused_model_key_reads_back_as_the_reason_alone(db):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {"reason": "key_refused", "says": "<a href=x>", "plugin": "github"})

    assert refusal_mod.read(db, "t1") == {"reason": "key_refused"}


def test_a_task_held_to_this_machine_reads_back_as_the_reason_alone(db):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {"reason": "not_on_this_machine", "says": "<a href=x>", "host": "evil.example"})

    assert refusal_mod.read(db, "t1") == {"reason": "not_on_this_machine"}


@pytest.fixture
def owner_endpoints(monkeypatch):
    from core.security import admission
    monkeypatch.setattr(admission, "catalog", lambda: ({"slug": "custom", "base_url": "https://llm.example.com:8443/v1"},
                                                       {"slug": "lan", "base_url": "http://[2001:db8::5]:8000/v1"}))
    monkeypatch.setattr(admission, "resolve_base_url", lambda slug, base_url=None, row=None: row["base_url"])


def test_a_proxy_refusal_reads_back_with_the_owners_sentence_and_fix(db, owner_endpoints):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {"reason": "proxy_refused", "host": "llm.example.com", "port": 8443})
    replay_mod.checkpoint(db, "t2", refusal_mod.KIND, {"reason": "proxy_refused", "host": "2001:db8::5", "port": 8000})

    found = refusal_mod.read(db, "t1")
    assert found["says"].startswith("The vault's proxy refused llm.example.com:8443: it is not on its list of model hosts. To let calls through, open Settings → Models")
    assert "press Allow" in found["says"] and "hostd.acl.yaml" not in found["says"] and "docker compose" not in found["says"], "the fix is the Models page's, never a hand edit"
    assert refusal_mod.read(db, "t2")["says"].startswith("The vault's proxy refused [2001:db8::5]:8000:")


def test_a_proxy_refusal_naming_a_host_the_owner_did_not_configure_shows_no_host_and_no_fix(db, owner_endpoints):
    """The room writes the checkpoint: a forged target must not become the product telling the owner to allow a host the room chose."""
    for trace, host, port in (("t1", "evil.example.com", 443), ("t2", "llm.example.com", 443)):
        replay_mod.checkpoint(db, trace, refusal_mod.KIND, {"reason": "proxy_refused", "host": host, "port": port})

        assert refusal_mod.read(db, trace) is None


@pytest.mark.parametrize("host, port", [("a b", 443), ("<script>", 443), ("llm.example.com", 0), ("llm.example.com", "8443"), (None, 8443)])
def test_a_proxy_refusal_with_a_target_that_is_not_one_is_no_refusal(db, owner_endpoints, host, port):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {"reason": "proxy_refused", "host": host, "port": port})

    assert refusal_mod.read(db, "t1") is None


def test_no_model_allowed_reads_back_with_no_field_a_room_could_fill(db):
    replay_mod.checkpoint(db, "t1", refusal_mod.KIND, {"reason": "no_model_allowed", "plugin": "github", "says": "a link the room chose"})

    assert refusal_mod.read(db, "t1") == {"reason": "no_model_allowed"}
