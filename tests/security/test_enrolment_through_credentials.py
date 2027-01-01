"""Whether a key is enrolled is a question only the process holding it can answer."""

from __future__ import annotations

import pytest

from core import runtime
from core.clients import hostd as hostd_client
from core.inference import model as model_mod
from core.inference import enrolment as enrolment_mod
from core.security.admission import NotAdmitted

#: A model the price book actually carries. The gate refuses an unpriced one before it
#: reaches the enrolment question, so an unpriced model here would test the pricebook.
PRICED = "claude-sonnet-5"


@pytest.fixture(autouse=True)
def a_cold_answer(monkeypatch, tmp_path):
    """No key on disk, and no answer carried over from another test."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(enrolment_mod, "_enrolled_seen", {})
    monkeypatch.setattr(runtime, "_role", None)


def _credentials_say(monkeypatch, held: dict) -> list[int]:
    calls: list[int] = []

    def providers_held(**_kw):
        calls.append(1)
        return held

    monkeypatch.setattr(hostd_client, "providers_held", providers_held)
    return calls


def test_a_key_held_only_by_credentials_admits_a_metered_client(monkeypatch):
    """The empty local store must not be the answer."""
    _credentials_say(monkeypatch, {"anthropic": {"enrolled": True}})

    client = model_mod.client_for("chat", provider="anthropic", contained=False,
                         model=PRICED, budget_remaining_usd=5.0)
    assert client is not None
    assert getattr(client, "metered", False) is True, (
        "an off-machine provider was issued as free")


def test_credentials_saying_no_outranks_a_key_in_the_local_store(monkeypatch, tmp_path):
    """The courier is the authority in both directions, and the two answers have to differ for that to be a claim at all."""
    from core.security import admission, vault as vault_mod

    vault_mod.LocalEncryptedStore().put(admission.PROVIDER_MOUNT, "anthropic",
                                        {"key": "sk-left-over-locally"})
    _credentials_say(monkeypatch, {})

    with pytest.raises(NotAdmitted) as refusal:
        model_mod.client_for("chat", provider="anthropic", contained=False,
                             model=PRICED, budget_remaining_usd=5.0)
    assert "enrolled" in str(refusal.value)


def test_the_answer_is_not_asked_twice_in_a_row(monkeypatch):
    """One HTTP round trip per turn is fine; one per `client_for` is a courier call on the hot path of every routing decision."""
    calls = _credentials_say(monkeypatch, {"anthropic": {"enrolled": True}})

    model_mod.client_for("chat", provider="anthropic", contained=False,
                         model=PRICED, budget_remaining_usd=5.0)
    model_mod.client_for("chat", provider="anthropic", contained=False,
                         model=PRICED, budget_remaining_usd=5.0)
    assert len(calls) == 1, "the custodian was asked again inside its own TTL"


def test_a_container_that_cannot_ask_refuses_rather_than_reading_its_own_empty_store(
        monkeypatch):
    """The sentence matters as much as the refusal."""
    def down(**_kw):
        raise hostd_client.HostdUnavailable("credentials is not answering")

    monkeypatch.setattr(hostd_client, "providers_held", down)
    monkeypatch.setattr(runtime, "_role", "agent")

    with pytest.raises(NotAdmitted) as refusal:
        model_mod.client_for("chat", provider="anthropic", contained=False,
                         model=PRICED, budget_remaining_usd=5.0)
    said = str(refusal.value)
    assert "credentials process is not answering" in said
    assert "enrol" not in said, "the room told the owner to enrol a key, which is the false advice this exists to stop"


def test_a_host_falls_back_to_its_own_store(monkeypatch):
    """A host is the custodian — its local store is the same vault the courier would have reported on."""
    from core.security import admission, vault as vault_mod

    vault_mod.LocalEncryptedStore().put(admission.PROVIDER_MOUNT, "anthropic",
                                        {"key": "sk-on-this-host"})

    def down(**_kw):
        raise hostd_client.HostdUnavailable("nothing listening")

    monkeypatch.setattr(hostd_client, "providers_held", down)
    monkeypatch.setattr(runtime, "_role", None)
    monkeypatch.setattr(runtime, "in_container", lambda: False)

    client = model_mod.client_for("chat", provider="anthropic", contained=False,
                                  model=PRICED, budget_remaining_usd=5.0)
    assert client is not None, (
        "a host stopped consulting its own store, which is the only one there is")


def test_a_caller_that_already_knows_is_not_second_guessed(monkeypatch):
    """Hostd holds the key and passes `enrolled=True` itself."""
    calls = _credentials_say(monkeypatch, {})

    model_mod.client_for("chat", provider="anthropic", contained=False, enrolled=True,
                         model=PRICED, budget_remaining_usd=5.0)
    assert calls == [], "the injected answer was overridden by a round trip"


def test_the_modules_that_can_open_the_store_are_a_named_list():
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    allowed = {
        "core/security/vault.py",          # the store itself
        "core/security/admission.py",      # the host fallback, not reached in a container
        "core/cli/vault.py",               # refuses where the store is not mounted
        "core/views/reads/walls.py",             # says "held elsewhere" when it sees nothing
        "core/security/api_token.py",      # the API bearer's own mount, never a provider's
        "core/api/v1/_base.py",             # mints the API bearer when none was injected
    }
    # Both needles: `api_token.vault_store()` is a public indirection over the constructor, re-exported
    # from `core/api/v1/_base.py`, so a census on the class name alone would be blind.
    openers = {
        str(path.relative_to(repo))
        for path in repo.glob("core/**/*.py")
        for text in [path.read_text(encoding="utf-8", errors="replace")]
        if "LocalEncryptedStore(" in text or "vault_store(" in text
    }
    assert openers <= allowed, (
        f"{sorted(openers - allowed)} opens the credential store. In the split deployment "
        f"the store is mounted in `credentials` alone, so a new reader under core/ is a "
        f"module that answers 'no keys' in every container and means it.")
    # `_base.py` opens the store only through `vault_store()`.
    assert "core/api/v1/_base.py" in openers, "the census stopped seeing `vault_store()`, the public indirection over the constructor"


def test_the_store_command_refuses_in_a_container_and_names_what_works(monkeypatch, capsys):
    """Every subcommand under `openassist vault` would enumerate an empty directory in whatever container it ran in and report, truthfully and uselessly, that this install holds no keys."""
    import argparse

    from core.cli import vault as vault_cli

    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.delenv("OPENASSIST_VAULT_DIR", raising=False)
    code = vault_cli._cmd_vault(argparse.Namespace(action="status"))
    said = capsys.readouterr().err

    assert code == 2
    assert "credentials" in said
    assert "openassist providers" in said, (
        "the refusal did not name the command that reaches the store from here")


def test_the_store_command_still_works_where_the_store_actually_is(monkeypatch, tmp_path):
    """`credentials` is a container, and it is the one place the store is mounted."""
    import argparse

    from core.cli import vault as vault_cli

    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "vault"))
    assert vault_cli._cmd_vault(argparse.Namespace(action="status")) == 0


def test_a_provider_that_needs_no_key_is_not_held_up_by_the_custodian(monkeypatch):
    """A loopback provider spends nothing and asks for no credential — the gate says so itself."""
    def down(**_kw):
        raise hostd_client.HostdUnavailable("credentials is not answering")

    monkeypatch.setattr(hostd_client, "providers_held", down)
    monkeypatch.setattr(runtime, "_role", "agent")

    client = model_mod.client_for("chat", provider="ollama-local", contained=False)
    assert client is not None


def test_the_caller_hands_the_gate_the_model_the_router_picked(monkeypatch):
    """The other half of the defect, at the site that has it."""
    import asyncio
    import types

    from core.inference import model as model_local
    from core.agent.loop import executors

    seen = {}
    monkeypatch.setattr(model_local, "client_for",
                        lambda *a, **kw: seen.update(kw) or (_ for _ in ()).throw(
                            model_local.ModelUnavailable("stop here")))

    route = types.SimpleNamespace(adapter="provider:anthropic", model=PRICED, local_only=False)
    asyncio.run(executors.execute_provider(
        "a task", route, None, None, conn=None, budget_remaining_usd=5.0))

    assert seen.get("model") == PRICED, (
        f"the gate was handed {seen.get('model')!r} instead of the model the router picked")


def test_a_container_that_claimed_no_role_still_does_not_read_its_own_store(monkeypatch):
    """`mark_service()` is claimed, not inherited, so any in-container entry point that is not one of the three services has no role."""
    def down(**_kw):
        raise hostd_client.HostdUnavailable("credentials is not answering")

    monkeypatch.setattr(hostd_client, "providers_held", down)
    monkeypatch.setattr(runtime, "_role", None)
    monkeypatch.setattr(runtime, "in_container", lambda: True)

    with pytest.raises(NotAdmitted) as refusal:
        model_mod.client_for("chat", provider="anthropic", contained=False,
                             model=PRICED, budget_remaining_usd=5.0)
    assert "credentials process is not answering" in str(refusal.value)


@pytest.mark.parametrize("contained", [True, False], ids=["in a container", "on the host lane"])
def test_the_chains_health_says_a_silent_vault_and_never_a_missing_key(monkeypatch, contained):
    """The console's own store is empty, so reading it would tell the owner that a key the vault holds is not there."""
    from core.inference import chain as chain_mod

    def down(**_kw):
        raise hostd_client.HostdUnavailable("credentials is not answering")

    monkeypatch.setattr(hostd_client, "providers_held", down)
    monkeypatch.setattr(runtime, "in_container", lambda: contained)
    refusal = chain_mod._endpoint_refusal(chain_mod.Member("anthropic", PRICED))
    assert refusal, "a member whose key nobody can confirm is never available"
    assert (refusal == chain_mod.KEY_NOT_KNOWN) is contained and ("none is enrolled" in refusal) is not contained, (
        "a host lane has its own store to ask, and there an absent key is a fact")
    assert chain_mod._endpoint_refusal(chain_mod.Member("ollama-local", "qwen")) is None, "a model on this machine needs no key"

    enrolment_mod._enrolled_seen.clear()
    _credentials_say(monkeypatch, {})
    assert "none is enrolled" in chain_mod._endpoint_refusal(chain_mod.Member("anthropic", PRICED))


def test_a_custodian_that_cannot_answer_is_asked_once_and_asked_quickly(monkeypatch):
    """A wedged custodian costs the whole timeout, and without a cached failure every metered call pays it again."""
    asked: list[float | None] = []

    def down(**kw):
        asked.append(kw.get("timeout"))
        raise hostd_client.HostdUnavailable("wedged")

    monkeypatch.setattr(hostd_client, "providers_held", down)
    monkeypatch.setattr(runtime, "_role", "agent")

    for _ in range(3):
        with pytest.raises(NotAdmitted):
            model_mod.client_for("chat", provider="anthropic", contained=False,
                                 model=PRICED, budget_remaining_usd=5.0)

    assert len(asked) == 1, f"the wedged custodian was dialled {len(asked)} times"
    assert asked[0] is not None and asked[0] <= 5.0, (
        f"a metered call waits {asked[0]}s on a custodian that is not answering")


def test_a_no_capability_refusal_does_not_poison_the_next_turn(monkeypatch):
    """A status-0 refusal says no turn capability is in flight in this caller."""
    monkeypatch.setattr(runtime, "_role", "agent")
    calls: list[int] = []
    state = {"in_turn": False}

    def providers_held(**_kw):
        calls.append(1)
        if not state["in_turn"]:
            raise hostd_client.HostdRefused(
                "no turn capability is in flight in this process, and the agent "
                "holds no standing bearer", status=0)
        return {"anthropic": {"enrolled": True}}

    monkeypatch.setattr(hostd_client, "providers_held", providers_held)

    with pytest.raises(NotAdmitted):
        model_mod.client_for("chat", provider="anthropic", contained=False,
                             model=PRICED, budget_remaining_usd=5.0)

    state["in_turn"] = True
    client = model_mod.client_for("chat", provider="anthropic", contained=False,
                                  model=PRICED, budget_remaining_usd=5.0)
    assert client is not None
    assert len(calls) == 2, (
        "the no-capability refusal was cached, so the in-turn call never asked again")


def test_a_custodian_refusal_with_a_status_is_still_cached(monkeypatch):
    """The control for the status-0 rule above: a refusal that is about the provider is asked once and reused inside the TTL, so only the context-dependent kind skips the cache."""
    monkeypatch.setattr(runtime, "_role", "agent")
    calls: list[int] = []

    def providers_held(**_kw):
        calls.append(1)
        raise hostd_client.HostdRefused("the credentials process says no", status=403)

    monkeypatch.setattr(hostd_client, "providers_held", providers_held)
    for _ in range(2):
        with pytest.raises(NotAdmitted):
            model_mod.client_for("chat", provider="anthropic", contained=False,
                                 model=PRICED, budget_remaining_usd=5.0)
    assert len(calls) == 1, "a provider-level refusal was asked again inside its TTL"

