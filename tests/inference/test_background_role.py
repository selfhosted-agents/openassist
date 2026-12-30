"""The background role: the models that work nobody is watching runs on (light tasks, curation, flush, the analyst)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core.config import routing as dial_mod
from core.inference import autos, capability, modelcache, resolve as resolve_mod
from core.inference import model as model_mod
from core.jobs import asker as asker_mod
from core.memory.adapters.asker import ClientAsker
from core.settings import store as settings_mod
from core.types import Capabilities
from tests.doubles import fresh_db

KEY = "models.background"
CHAT = (("anthropic", "claude-x"),)


@pytest.fixture(autouse=True)
def overlay(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing-overlay.json"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))


@pytest.fixture(autouse=True)
def every_local_model_is_chosen(monkeypatch):
    """The owner chose every model this machine lists: which ones auto may pick is `tests/inference/test_resolve.py`'s."""
    from core.inference import chosen as chosen_mod

    monkeypatch.setattr(chosen_mod, "held", lambda: {("ollama-local", m) for m in modelcache.models_for("ollama-local")})


@pytest.fixture
def conn(tmp_path):
    db = fresh_db(tmp_path / "t.db")
    yield db
    db.close()


def _machine(monkeypatch, *, local: tuple[str, ...] = (), ram_gb: float = 32.0, chat=None) -> None:
    """A machine with these local models listed, this much memory and this head of the chat chain."""
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: local if slug == "ollama-local" else ())
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=ram_gb))
    overlay = Path(os.environ["OPENASSIST_ROUTING_OVERLAY"])
    chain = [f"{s}/{m}" for s, m in (chat or ())]
    overlay.write_text(json.dumps({"models": {"chain": chain, "chain_kept": chain}}))          # the owner kept it (`Dial.chain_kept`)
    dial_mod._read.cache_clear()          # the dial caches a file by its mtime; two writes inside one filesystem tick read as one


def _auto():
    return resolve_mod.resolve("background")


def test_auto_is_the_chat_chain_when_the_machine_cannot_hold_the_local_model(monkeypatch):
    """Auto passes over a local model this machine's memory cannot hold."""
    _machine(monkeypatch, local=("llama3.3:70b",), ram_gb=16, chat=CHAT)
    assert _auto().members == CHAT


@pytest.mark.parametrize("ram_gb, name", [(0.0, "llama3.3:70b"), (8.0, "gemma-unsized")])
def test_a_machine_whose_memory_is_unread_or_a_name_with_no_size_is_not_held_against_the_model(monkeypatch, ram_gb, name):
    """Unread memory or an unsized name keeps the local model."""
    _machine(monkeypatch, local=(name,), ram_gb=ram_gb)
    assert _auto().members == (("ollama-local", name),)


def test_an_explicit_choice_is_followed_even_where_auto_would_differ(conn, monkeypatch):
    """The model the owner set is the one a job runs on, even where auto would pass it by."""
    monkeypatch.setattr(model_mod, "client_for", lambda *a, **k: object())
    _machine(monkeypatch, local=("llama3.3:70b",), ram_gb=16, chat=CHAT)
    assert _auto().members == CHAT, "auto would pass the model by: this machine cannot hold it"
    settings_mod.set_value(conn, KEY, ["ollama-local/llama3.3:70b"])
    asker, _ = asker_mod.for_run(conn, "t")
    assert asker.model == "llama3.3:70b"


def test_auto_asks_the_local_model_contained_and_the_chat_head_when_there_is_none(conn, monkeypatch):
    built = []

    def fake_client_for(role="chat", *, provider=None, model="", contained=False, budget_remaining_usd=None, **k):
        built.append((provider, model, contained, budget_remaining_usd))
        return object()

    monkeypatch.setattr(model_mod, "client_for", fake_client_for)
    _machine(monkeypatch, local=("qwen2.5:14b",), chat=CHAT)
    asker, why = asker_mod.for_run(conn, "t1")
    assert why == "" and isinstance(asker, ClientAsker) and asker.model == "qwen2.5:14b"
    assert built == [("ollama-local", "qwen2.5:14b", True, 5.0)], "the local lane is contained"
    built.clear()
    _machine(monkeypatch, local=(), chat=CHAT)
    asker, why = asker_mod.for_run(conn, "t2")
    assert why == "" and asker.model == "claude-x"
    provider, model, contained, budget = built[0]
    assert (provider, model, contained) == ("anthropic", "claude-x", False)
    assert budget == 5.0, "the daily ceiling the owner set travels as the admission hint"


def test_no_model_at_all_is_a_reason_not_a_guess(conn, monkeypatch):
    _machine(monkeypatch, local=(), chat=None)
    asker, why = asker_mod.for_run(conn, "t")
    assert asker is None and why == model_mod.NO_CHAT_MODEL


def test_the_job_never_borrows_a_model_the_owner_did_not_enrol(conn, monkeypatch):
    """Auto answers only from what is installed here or in the chat chain; nothing else is ever a member."""
    _machine(monkeypatch, local=("qwen2.5:14b",), chat=CHAT)
    members = _auto().members + resolve_mod.resolve("background", dial=dial_mod.Dial({})).members
    assert set(members) <= {("ollama-local", "qwen2.5:14b"), *CHAT}
    assert autos.local_model() == "qwen2.5:14b"


# ----------------------------------------------- a job the owner kept on this machine stays there ----


def _pinned_here(monkeypatch, tmp_path, *, local: tuple[str, ...], chat=CHAT):
    """An overlay an older build wrote: `job_class: local`, a cloud `light` chain, and a chat chain with a cloud head."""
    overlay = Path(os.environ["OPENASSIST_ROUTING_OVERLAY"])
    overlay.write_text(json.dumps({"models": {"chain": [f"{s}/{m}" for s, m in chat], "job_class": "local",
                                              "light": ["openai/gpt-4o-mini"]}}))
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: local if slug == "ollama-local" else ())
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=64.0))


def test_a_job_kept_on_this_machine_runs_on_whichever_model_the_machine_has(conn, monkeypatch, tmp_path):
    """A job kept here runs on the local model installed now."""
    _pinned_here(monkeypatch, tmp_path, local=("qwen2.5:14b",))
    got = _auto()
    assert got.members == (("ollama-local", "qwen2.5:14b"),) and got.rule == resolve_mod.RULE_ROLE_CHAIN
    assert dial_mod.current().model_chain("background") == (("ollama-local", "*"),)
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ("llama3:8b",) if slug == "ollama-local" else ())
    assert _auto().members == (("ollama-local", "llama3:8b"),), "the model is read now, not the one installed when it migrated"


def test_a_chain_that_also_names_other_models_keeps_them_when_the_local_model_goes(monkeypatch, tmp_path):
    """What the owner listed beside the local pin still answers when the local model goes."""
    overlay = Path(os.environ["OPENASSIST_ROUTING_OVERLAY"])
    overlay.write_text(json.dumps({"models": {"chain": ["anthropic/claude-x"],
                                              "background": ["ollama-local/*", "openai/gpt-4o-mini"]}}))
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ())
    assert _auto().members == (("openai", "gpt-4o-mini"),)


def test_a_job_kept_on_this_machine_is_refused_when_the_local_model_goes_and_never_moves_to_chat_or_cloud(
        conn, monkeypatch, tmp_path):
    _pinned_here(monkeypatch, tmp_path, local=())
    reason = "your background jobs are set to stay on this machine and no model on it is chosen"
    got = _auto()
    assert got.members == () and got.why == reason == resolve_mod.NO_LOCAL_BACKGROUND
    assert got.rule == resolve_mod.RULE_ROLE_CHAIN, "the owner's chain decided, and it has nobody"

    built = []
    monkeypatch.setattr(model_mod, "client_for", lambda *a, **k: built.append((a, k)) or object())
    asker, why = asker_mod.for_run(conn, "t")
    assert asker is None and why == reason
    assert asker_mod.client_for_run(conn) == (None, reason)
    with pytest.raises(model_mod.ModelUnavailable, match="stay on this machine"):
        model_mod.client_for_role("background")
    assert built == [], "a client was built for a model the owner kept the jobs away from"


def test_a_light_task_never_rides_the_chat_chain_when_the_jobs_were_kept_on_this_machine(monkeypatch, tmp_path):
    from core.agent.subagents import route as subagentroute

    _pinned_here(monkeypatch, tmp_path, local=())
    spec = type("S", (), {"effort": "light"})()
    route = subagentroute.resolve(spec, None, dial=dial_mod.current())
    assert route.role == "background" and route.why == subagentroute.WHY_BACKGROUND
    kept = resolve_mod.task_chain("background", dial=dial_mod.current())
    assert kept.members == () and kept.pinned_here and kept.why == resolve_mod.NO_LOCAL_BACKGROUND


def test_a_job_that_followed_the_chat_chain_follows_it_as_it_is_now(monkeypatch):
    """`job_class=chat` migrates to the chat chain itself, not a copy of what it was: a later edit of the chat chain reaches the jobs."""
    overlay = Path(os.environ["OPENASSIST_ROUTING_OVERLAY"])
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ("qwen2.5:14b",) if slug == "ollama-local" else ())
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=64.0))
    overlay.write_text(json.dumps({"models": {"chain": ["anthropic/claude-x"], "job_class": "chat"}}))
    dial_mod._read.cache_clear()
    got = _auto()
    assert got.members == (("anthropic", "claude-x"),) and got.rule == resolve_mod.RULE_ROLE_CHAIN and not got.pinned_here
    overlay.write_text(json.dumps({"models": {"chain": ["openai/gpt-4o", "anthropic/claude-x"], "chain_kept": ["openai/gpt-4o", "anthropic/claude-x"],
                                              "job_class": "chat"}}))
    dial_mod._read.cache_clear()
    assert _auto().members == (("openai", "gpt-4o"), ("anthropic", "claude-x")), "the chat chain is read each time"
    overlay.write_text(json.dumps({"models": {"chain": [], "job_class": "chat"}}))
    dial_mod._read.cache_clear()
    got = _auto()
    assert got.members == () and got.why == model_mod.NO_CHAT_MODEL, "an empty chat chain is the chat refusal, not a local model's answer"


def test_a_light_chain_on_the_cloud_leaves_the_jobs_on_this_machine_when_one_fits(conn, monkeypatch):
    overlay = Path(os.environ["OPENASSIST_ROUTING_OVERLAY"])
    overlay.write_text(json.dumps({"models": {"chain": ["anthropic/claude-x"], "light": ["openai/gpt-4o-mini"]}}))
    dial_mod._read.cache_clear()
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ("qwen2.5:14b",) if slug == "ollama-local" else ())
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=64.0))
    got = _auto()
    assert got.members == (("ollama-local", "qwen2.5:14b"),) and got.rule == resolve_mod.RULE_AUTO
    assert ("openai", "gpt-4o-mini") not in got.members


# ------------------------------------------ the job asks the next member of its chain when the first cannot answer


class _Scripted:
    """A model a job may be handed: `down` raises hostd's "could not be reached", else it answers with its own name."""

    def __init__(self, slug: str, name: str, *, down: bool = False):
        self.provider, self.name, self.down, self.asked = slug, name, down, 0

    def chat(self, messages, *, model, **_kw):
        self.asked += 1
        if self.down:
            raise model_mod.ModelUnavailable("the call did not complete", status=502, by_hostd=True, before_send=True,
                                             human=f"{model} did not answer: the provider could not be reached")
        return model_mod.ChatResult(text="{}", model=model, provider=self.provider)


def _two_models(monkeypatch, *, head_down: bool):
    made = {}

    def client_for(role="chat", *, provider=None, model="", **_k):
        made[model] = _Scripted(provider, model, down=head_down and model == "head")
        return made[model]

    monkeypatch.setattr(model_mod, "client_for", client_for)
    _machine(monkeypatch, local=(), chat=(("custom", "head"), ("custom", "second")))
    return made


def _head_fails_with(monkeypatch, status):
    """The two-model chain with the head raising `status` and the second answering."""
    made = {}

    class Failing(_Scripted):
        def chat(self, messages, *, model, **_kw):
            if model == "head":
                self.asked += 1
                raise model_mod.ModelUnavailable("the call did not complete", status=status, before_send=False, human=f"{model} did not answer")
            return super().chat(messages, model=model)

    def client_for(role="chat", *, provider=None, model="", **_k):
        made[model] = Failing(provider, model)
        return made[model]

    monkeypatch.setattr(model_mod, "client_for", client_for)
    _machine(monkeypatch, local=(), chat=(("custom", "head"), ("custom", "second")))
    return made


def test_a_job_whose_first_model_is_down_asks_the_next_one_of_its_chain_as_chat_does(conn, monkeypatch):
    """A job whose head is down is answered by the next member."""
    made = _two_models(monkeypatch, head_down=True)
    asker, why = asker_mod.for_run(conn, "t")
    assert why == "" and asker.model == "head"
    result = asker.client.chat([{"role": "user", "content": "x"}], model=asker.model)
    assert result.model == "second" and (made["head"].asked, made["second"].asked) == (1, 1)


def test_a_job_whose_first_model_answers_never_touches_the_rest(conn, monkeypatch):
    """A head that answers means nothing behind it is asked."""
    made = _two_models(monkeypatch, head_down=False)
    asker, _ = asker_mod.for_run(conn, "t")
    assert asker.client.chat([{"role": "user", "content": "x"}], model=asker.model).model == "head"
    assert made["head"].asked == 1 and ("second" not in made or made["second"].asked == 0)


def test_a_job_that_waited_too_long_for_a_model_does_not_cool_it_for_the_chat(conn, monkeypatch):
    """A job's own deadline does not cool the model in the chat's chain."""
    from core.inference import chain as chain_mod

    _head_fails_with(monkeypatch, model_mod.SLOW)
    asker, _ = asker_mod.for_run(conn, "t")
    assert asker.client.chat([{"role": "user", "content": "x"}], model=asker.model).model == "second"
    assert "custom/head" not in chain_mod.health(conn)


def test_a_job_the_provider_refused_leaves_the_providers_word_for_the_chat_too(conn, monkeypatch):
    """A provider's refusal of a job cools the model for the chat as well."""
    from core.inference import chain as chain_mod
    from core.types import now_ms

    _head_fails_with(monkeypatch, 503)
    asker, _ = asker_mod.for_run(conn, "t")
    assert asker.client.chat([{"role": "user", "content": "x"}], model=asker.model).model == "second"
    row = chain_mod.health(conn)["custom/head"]
    assert row["reason"] == "failing (503)" and row["unavailable_until_ms"] > now_ms()


def _asked_with(monkeypatch, *, head_on_machine: bool) -> dict[str, float | None]:
    """The first-token deadline each model of a two-model background chain is asked with, by model name (the head answers; nothing is asked of the second)."""
    seen: dict[str, float | None] = {}

    class Recording(_Scripted):
        def chat(self, messages, *, model, **kw):
            seen[model] = kw.get("first_token_s")
            return super().chat(messages, model=model)

    def client_for(role="chat", *, provider=None, model="", **_k):
        client = Recording(provider, model)
        client.on_machine = head_on_machine and model == "head"
        return client

    monkeypatch.setattr(model_mod, "client_for", client_for)
    _machine(monkeypatch, local=(), chat=(("custom", "head"), ("custom", "second")))
    return seen


def test_a_job_on_a_chain_is_held_to_the_chats_first_token_limits_as_a_whole_answers_wait(conn, monkeypatch):
    """A job's cloud head waits no longer for a first word than a chat's would."""
    from core import runtime as runtime_mod
    from core.inference import attempt as attempt_mod

    seen = _asked_with(monkeypatch, head_on_machine=False)
    asker, _ = asker_mod.for_run(conn, "t")
    asker.client.chat([{"role": "user", "content": "x"}], model=asker.model, timeout_s=180.0)
    assert seen == {"head": min(runtime_mod.chain_first_s(), attempt_mod.attempt_s())}


def test_a_cold_local_head_of_a_jobs_chain_is_given_the_load_deadline_and_not_the_chats_share(conn, monkeypatch):
    from core import runtime as runtime_mod
    from core.inference import cold as cold_mod

    for name in ("_WARM", "_LOADING", "_ASKING"):
        monkeypatch.setattr(cold_mod, name, {})
    seen = _asked_with(monkeypatch, head_on_machine=True)
    asker, _ = asker_mod.for_run(conn, "t")
    asker.client.chat([{"role": "user", "content": "x"}], model=asker.model, timeout_s=180.0)
    assert seen == {"head": runtime_mod.load_first_token_s()}


def test_a_job_kept_on_this_machine_never_falls_to_a_model_off_it(conn, monkeypatch, tmp_path):
    """The owner's pin (`ON_THIS_MACHINE`) is the one thing a fallback does not cross: its chain holds only what this machine has."""
    _pinned_here(monkeypatch, tmp_path, local=("qwen2.5:14b",))
    built = []
    monkeypatch.setattr(model_mod, "client_for", lambda role="chat", **k: built.append((k["provider"], k["model"], k["contained"])) or _Scripted(k["provider"], k["model"]))
    asker, _ = asker_mod.for_run(conn, "t")
    assert built == [("ollama-local", "qwen2.5:14b", True)] and asker.model == "qwen2.5:14b"
