"""Settings › Models shows, for each role, what the owner set, which model answers it right now."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import capability, modelcache, resolve as resolve_mod
from core.types import Capabilities
from tests.doubles import fresh_db

ROLES = ["chat", "reader", "reviewer", "summariser", "background", "utility"]


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    overlay = tmp_path / "routing-overlay.json"
    overlay.write_text(json.dumps({"models": {"chain": ["custom/claude-haiku-4-5"]}}))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    monkeypatch.delenv("OPENASSIST_REVIEWER_MODEL", raising=False)
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=64.0))
    modelcache.remember("ollama-local", ["qwen2.5:7b"])
    from core.inference import chosen as chosen_mod
    chosen_mod.mirror([{"slug": "ollama-local", "model": m} for m in modelcache.models_for("ollama-local")])     # the owner chose them all
    modelcache.remember("custom", ["claude-haiku-4-5"])
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    with conn:
        conn.execute("INSERT INTO events (trace_id, span_id, kind, ts, model, provider, purpose, status) VALUES "
                     "('t1', 's1', 'model_call', 1763400000000, 'qwen2.5:7b', 'ollama-local', 'reader', 'ok')")
    conn.close()
    return TestClient(create_app(db_path))


def _table(api) -> dict[str, dict]:
    got = api.get("/api/v1/models/resolved")
    assert got.status_code == 200, got.text
    rows = got.json()
    assert [r["role"] for r in rows] == ROLES
    return {r["role"]: r for r in rows}


def test_every_row_is_what_resolve_says_now(api):
    rows = _table(api)
    for role in ("chat", "reader", "background", "utility"):
        got = resolve_mod.resolve(role)
        assert rows[role]["answers"] == ["/".join(m) for m in got.members], role
        assert rows[role]["why"] == got.why, role
    assert rows["reader"]["answers"] == ["custom/claude-haiku-4-5"], "auto reads with the chat model (design 7a)"
    assert rows["background"]["answers"] == ["ollama-local/qwen2.5:7b"] and "attacker" in rows["background"]["why_more"], \
        "the background role stays on this machine by default, and the table says why"


def test_the_reviewer_and_the_summariser_follow_the_chat_model_alone_until_set(api):
    rows = _table(api)
    assert rows["reviewer"]["answers"] == ["custom/claude-haiku-4-5"] and rows["reviewer"]["setting"] == "auto"
    assert "your chat model" in rows["reviewer"]["why"]
    assert rows["summariser"]["answers"] == ["custom/claude-haiku-4-5"]


def test_a_row_says_when_its_role_was_last_used_and_by_which_model(api):
    rows = _table(api)
    assert rows["reader"]["last_used"] == {"model": "qwen2.5:7b", "ts": 1763400000000}
    assert rows["chat"]["last_used"] is None


def test_the_table_has_no_writer(api):
    assert api.put("/api/v1/models/resolved", json={}).status_code == 405


def test_a_backup_the_owner_never_kept_is_named_as_held_back(api, tmp_path):
    import os

    with open(os.environ["OPENASSIST_ROUTING_OVERLAY"], "w") as f:
        json.dump({"models": {"chain": ["custom/claude-haiku-4-5", "ollama-local/qwen2.5:7b"]}}, f)
    from core.config import routing as dial_mod

    dial_mod._read.cache_clear()
    rows = _table(api)
    assert rows["chat"]["answers"] == ["custom/claude-haiku-4-5"] and rows["chat"]["held_back"] == ["ollama-local/qwen2.5:7b"]


def test_a_roles_thinking_round_trips_through_the_settings_write(api, tmp_path):
    """The select writes `models.effort.<role>` beside the role's models; the table reads it back, and Auto takes the key away."""
    assert _table(api)["chat"]["effort"] == {"key": "models.effort.chat", "value": "auto", "auto_means": "low", "refused": False}
    assert _table(api)["reviewer"]["effort"] is None
    assert api.put("/api/v1/settings", json={"values": {"models.effort.chat": "high"}}).status_code == 200
    assert _table(api)["chat"]["effort"]["value"] == "high"
    overlay = json.loads((tmp_path / "routing-overlay.json").read_text())["models"]
    assert overlay["effort"] == {"chat": "high"} and overlay["chain"] == ["custom/claude-haiku-4-5"]
    assert api.put("/api/v1/settings", json={"values": {"models.effort.chat": "auto"}}).status_code == 200
    assert "effort" not in json.loads((tmp_path / "routing-overlay.json").read_text())["models"]
    assert api.put("/api/v1/settings", json={"values": {"models.effort.chat": "max"}}).status_code == 400


def test_with_nothing_set_no_row_shows_a_rule_name(tmp_path, monkeypatch):
    """A fresh install: no chat chain and no model on this machine. The setting is one of the words the page knows, never the resolver's own rule."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing-overlay.json"))
    monkeypatch.delenv("OPENASSIST_REVIEWER_MODEL", raising=False)
    fresh_db(tmp_path / "openassist.db").close()
    rows = _table(TestClient(create_app(tmp_path / "openassist.db")))
    assert {role: row["setting"] for role, row in rows.items()} == {
        "chat": "none", "reader": "auto", "reviewer": "auto", "summariser": "auto", "background": "auto", "utility": "auto"}


def test_a_page_reader_the_owner_pinned_is_set_even_when_it_cannot_answer(tmp_path, monkeypatch):
    overlay = tmp_path / "routing-overlay.json"
    overlay.write_text(json.dumps({"models": {"reader_class": "local"}}))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    fresh_db(tmp_path / "openassist.db").close()
    reader = _table(TestClient(create_app(tmp_path / "openassist.db")))["reader"]
    assert reader["answers"] == [] and reader["setting"] == "set"
