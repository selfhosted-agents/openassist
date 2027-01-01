""""on this machine" is decided per model, not only per endpoint. An Ollama model whose name
ends in `-cloud` or `:cloud` is relayed by the local daemon to Ollama's cloud, so it is never
labelled, picked, admitted or receipted as local, and hostd refuses it (402) to a run held to
this machine.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from core.inference import autos, modelcache
from core.inference import rows as rows_mod
from core.security import admission, hoststore
from hostd import server
from hostd.routes import forward
from tests.hostd.streamed import streamed

# Forwarding, not choosing: the vault holds an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

CLOUD, LOCAL = "gpt-oss:120b-cloud", "qwen3:8b"
CAPABILITY = "a-capability-not-a-real-one"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "OPENASSIST_DATA_DIR", "OPENASSIST_MEMORY_DIR", "OPENASSIST_AUDIT_DIR", "OPENASSIST_VAULT_AUDIT_DIR",
                 "OPENASSIST_MEMWRITE_DIR", "OPENASSIST_POLICY_DIR"):
        (tmp_path / name).mkdir()
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "100")
    modelcache.remember("ollama-local", [CLOUD, "glm-4.6:cloud", LOCAL])
    from core.inference import chosen as chosen_mod
    chosen_mod.mirror([{"slug": "ollama-local", "model": m} for m in modelcache.models_for("ollama-local")])     # the owner chose them all
    return tmp_path


def test_the_rule_reads_the_model_as_well_as_the_endpoint():
    endpoint = admission.resolve_base_url("ollama-local")
    assert admission.on_machine_here("ollama-local", endpoint), "the shipped Ollama endpoint is this machine"
    assert admission.model_on_machine_here("ollama-local", LOCAL, endpoint)
    for name in (CLOUD, "glm-4.6:cloud", "Kimi-K2-CLOUD"):
        assert admission.remote_model(name) and not admission.model_on_machine_here("ollama-local", name, endpoint), name


def test_a_cloud_model_on_the_local_row_is_grouped_and_worded_cloud():
    from core.api.v1.models import model_where

    rows = rows_mod.provider_rows()
    cloud, local = rows[f"ollama-local/{CLOUD}"], rows[f"ollama-local/{LOCAL}"]
    assert (cloud["group"], local["group"]) == ("cloud", "local")
    assert "on this machine" not in cloud["why"] and "on this machine" in local["why"]
    assert model_where(cloud)["local"] is False and model_where(local)["local"] is True


@pytest.mark.parametrize(("slug", "base_url", "model", "local"), [
    ("custom", "http://127.0.0.1:1234/v1", "qwen3:8b", True),
    ("custom", "http://host.docker.internal:1234/v1", "qwen3:8b", True),
    ("custom", "https://models.example/v1", "qwen3:8b", False),
    ("custom", "http://192.168.1.20:1234/v1", "qwen3:8b", False),
    ("custom", "http://127.0.0.1:1234/v1", CLOUD, False),
    ("custom", "http://127.0.0.1:3001/v1", "qwen3:8b", False),
    ("freellmapi", "http://127.0.0.1:3001/v1", "qwen3:8b", False),
    ("ollama-local", "https://ollama.example/v1", LOCAL, False),
    ("ollama-local", None, LOCAL, True),
    ("anthropic", None, "claude-sonnet-5", False),
    ("custom", None, "qwen3:8b", False),
], ids=["custom-here", "custom-docker-host", "custom-remote", "custom-lan", "custom-relaying", "custom-at-the-router", "router",
        "ollama-re-pointed", "ollama", "hosted", "custom-with-no-address"])
def test_the_picker_says_where_the_endpoint_is_not_which_group_the_row_ships_in(slug, base_url, model, local):
    from core.api.v1.models import model_where, model_words

    modelcache.remember(slug, [model])
    if base_url:
        hoststore.grant(slug, base_url, approval_id=1, by="test", free=True)
    name = f"{slug}/{model}"
    spec = rows_mod.provider_rows()[name]
    assert model_where(spec) == {"local": local, "provider": slug}
    assert model_words(name, spec, local)["tags"] == (["local"] if local else [])


def test_an_endpoint_store_that_cannot_be_read_calls_nothing_local(monkeypatch):
    from core.api.v1.models import model_where

    def unreadable(_slug):
        raise hoststore.StoreError("malformed")

    monkeypatch.setattr(hoststore, "endpoint_for", unreadable)
    assert model_where(rows_mod.provider_rows()[f"ollama-local/{LOCAL}"])["local"] is False


def test_a_custom_endpoint_on_this_machine_still_sets_a_tasks_spending_rule(monkeypatch):
    """`allow_cloud` goes by the row's group: the label changing does not change what a task may spend."""
    from core.api.v1 import owner

    modelcache.remember("custom", ["qwen3:8b"])
    hoststore.grant("custom", "http://127.0.0.1:1234/v1", approval_id=1, by="test", free=True)
    asked = {}

    def update(name, **changes):
        asked.update(changes)
        return SimpleNamespace(name=name, **changes)

    monkeypatch.setattr(owner.authored_mod, "update", update)
    monkeypatch.setattr(owner.chosen_mod, "owner_chose", lambda *a, **k: None)
    owner.set_task_model("brief", {"model": "custom/qwen3:8b"})
    assert asked == {"model": "custom/qwen3:8b", "allow_cloud": True}


def test_auto_and_the_on_this_machine_pin_never_pick_a_cloud_model():
    from core.config import routing as dial_mod
    from core.config.roles import ON_THIS_MACHINE
    from core.inference import resolve as resolve_mod

    assert autos.local_model() == LOCAL, "the first model by name was a cloud one"
    got = resolve_mod.resolve("background", dial=dial_mod.Dial({"models": {"background": [ON_THIS_MACHINE]}}))
    assert got.members == (("ollama-local", LOCAL),)


def test_a_contained_route_refuses_a_cloud_model_and_a_receipt_never_says_it_stayed():
    from core.inference.model import client_for

    with pytest.raises(admission.NotAdmitted, match="cloud model"):
        admission.assert_provider_admitted("ollama-local", model=CLOUD, local_only=True)
    with pytest.raises(Exception, match="cloud model"):
        client_for("chat", provider="ollama-local", model=CLOUD, contained=True)
    assert client_for("chat", provider="ollama-local", model=CLOUD).on_machine is False
    assert client_for("chat", provider="ollama-local", model=LOCAL, contained=True).on_machine is True


def test_the_turn_line_does_not_tell_the_model_it_runs_here():
    from core.agent.context.persona import this_turn_for

    assert "Ollama's cloud, off this machine" in this_turn_for("ollama-local", CLOUD)
    assert "Ollama on this machine" in this_turn_for("ollama-local", LOCAL)


# ------------------------------------------------------------------ hostd, the wall ----


@pytest.fixture
def hostd(monkeypatch):
    seen: list[httpx.Request] = []

    def provider(request):
        seen.append(request)
        return streamed(httpx.Response(200, json={"id": "x", "input_tokens": 3, "usage": {"prompt_tokens": 3}}))

    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(provider), timeout=httpx.Timeout(5.0)))
    from core.security import vault
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": "not-a-real-key"})
    budget = {"usd": 0.0}
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn",
                        lambda token, **_: (True, "t-12345678", "task:digest", "run-7", budget["usd"]))
    return TestClient(server.create_app(token="full-token-not-a-real-secret")), seen, budget


def _post(client, path, body):
    return client.post(path, content=json.dumps(body), headers={"Authorization": f"Bearer {CAPABILITY}", "content-type": "application/json",
                                                                "anthropic-version": "2023-06-01"})


def test_hostd_refuses_a_cloud_model_to_a_run_held_to_this_machine(hostd):
    client, seen, budget = hostd
    messages = [{"role": "user", "content": "a private note"}]
    refused = _post(client, "/v1/openai/ollama-local/chat/completions", {"model": CLOUD, "messages": messages})
    assert refused.status_code == 402 and "stays on this machine" in refused.json()["detail"], refused.text
    assert seen == [], "the prompt left for a cloud model under a $0 task"

    assert _post(client, "/v1/openai/ollama-local/chat/completions", {"model": LOCAL, "messages": messages}).status_code == 200
    budget["usd"] = 1.0
    assert _post(client, "/v1/openai/ollama-local/chat/completions", {"model": CLOUD, "messages": messages}).status_code == 200, \
        "a run that may use the cloud keeps the owner's cloud model"


def test_hostd_refuses_count_tokens_to_a_run_held_to_this_machine(hostd):
    client, seen, _ = hostd
    body = {"model": "claude-sonnet-5", "system": "s", "messages": [{"role": "user", "content": "a private note"}]}
    refused = _post(client, "/v1/anthropic/v1/messages/count_tokens", body)
    assert refused.status_code == 402, refused.text
    assert seen == [], "count_tokens carried the prompt off this machine for a $0 task"
