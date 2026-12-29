"""The model seam: one client, through the credentials process, for the roles that name one model."""

from __future__ import annotations

import pytest

from core.config import routing as dial_mod
from core.inference import model as model_mod
from core.inference import modelcache
from core.inference.model import ModelClient, ModelUnavailable, ProviderClient


@pytest.fixture
def chat_is_off_box(monkeypatch):
    monkeypatch.setattr(dial_mod, "current",
                        lambda: dial_mod.Dial({"models": {"chain": ["custom/gemini-3.6-flash"]}}))


@pytest.fixture(autouse=True)
def every_local_model_is_chosen(monkeypatch):
    """The owner chose every model this machine lists: which ones auto may pick is `tests/inference/test_resolve.py`'s."""
    from core.inference import chosen as chosen_mod

    monkeypatch.setattr(chosen_mod, "held", lambda: {("ollama-local", m) for m in modelcache.models_for("ollama-local")})


def _listing(monkeypatch, *names):
    monkeypatch.setattr(modelcache, "models_for",
                        lambda slug, *a, **k: tuple(names) if slug == "ollama-local" else ())


def test_utility_never_resolves_to_an_off_box_chat_model(chat_is_off_box, monkeypatch):
    _listing(monkeypatch, "nomic-embed-text:latest", "qwen2.5:7b-instruct")
    assert model_mod.local_default() == "qwen2.5:7b-instruct"
    client = model_mod.client_for("utility")
    assert isinstance(client, ProviderClient)
    assert client.provider == "ollama-local" and client.local_only and not client.metered


def test_a_utility_pick_on_a_metered_provider_builds_a_client_with_the_budget_and_is_refused_without_it(monkeypatch, tmp_path):
    from core import runtime
    from core.clients import hostd as hostd_client
    from core.inference import enrolment as enrolment_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(enrolment_mod, "_enrolled_seen", {})
    monkeypatch.setattr(runtime, "_role", None)
    monkeypatch.setattr(hostd_client, "providers_held", lambda **_kw: {"anthropic": {"enrolled": True}})
    monkeypatch.setattr(dial_mod, "current", lambda: dial_mod.Dial({"models": {"utility": "anthropic/claude-sonnet-5"}}))

    assert model_mod.local_default() == "claude-sonnet-5"
    client = model_mod.client_for("utility", budget_remaining_usd=5.0)
    assert client.provider == "anthropic" and client.metered and not client.local_only
    with pytest.raises(ModelUnavailable, match="budget"):
        model_mod.client_for("utility")


def test_no_local_model_is_a_refusal_not_the_chat_model(chat_is_off_box, monkeypatch):
    _listing(monkeypatch, "nomic-embed-text:latest")
    assert model_mod.local_default() is None
    with pytest.raises(ModelUnavailable) as exc:
        model_mod.client_for("utility")
    assert str(exc.value) == "no model on this machine is chosen for utility work"


def test_with_no_chat_model_a_turn_is_refused_in_words(monkeypatch):
    monkeypatch.setattr(dial_mod, "current", lambda: dial_mod.Dial({}))
    with pytest.raises(ModelUnavailable) as exc:
        model_mod.client_for("chat")
    assert "Settings → Models" in str(exc.value)


def test_a_role_nobody_defined_is_a_programming_error():
    with pytest.raises(ValueError):
        model_mod.client_for("critic")


def test_the_client_satisfies_the_seam():
    assert isinstance(ProviderClient("custom"), ModelClient)
