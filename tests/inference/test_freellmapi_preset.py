"""The `freellmapi` catalog row: a `custom`-group preset for a router the owner runs."""

from __future__ import annotations

import importlib

import pytest

from core.security import admission, hoststore

# `core.api.v1` re-exports the route function under the module's own name, so the module is looked up by path.
providers_api = importlib.import_module("core.api.v1.providers")

URL = "http://host.docker.internal:3001/v1"
#: What docker-compose.yml gives the console and hostd: `host.docker.internal` is not this machine there.
COMPOSE_ON_MACHINE = "localhost,127.0.0.1,::1,[::1]"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", COMPOSE_ON_MACHINE)
    return tmp_path


def _admit(**kw):
    return admission.assert_provider_admitted("freellmapi", model="auto", **kw)


def test_the_preset_loads_as_an_off_machine_openai_compat_row_that_needs_a_key():
    row = admission.provider("freellmapi")
    assert row is not None, "the shipped catalog has no freellmapi row"
    assert (row["name"], row["group"], row["kind"], row["wire"]) == (
        "FreeLLMAPI (free models, one endpoint)", "custom", "api", "openai-compat")
    assert row["needs_key"] is True and row["on_machine"] is False
    assert row["base_url"] is None and row["env_key"] is None and row["think_control"]["off"] == [{"model": ".*", "send": {"reasoning_effort": "none"}}]


def test_the_models_screen_lists_it_after_custom_and_waits_for_a_host():
    slugs = [r["slug"] for r in admission.catalog()]
    assert slugs.index("custom") < slugs.index("freellmapi"), (
        "the Add form defaults to the first custom row, and that stays `custom`")
    shown = providers_api._row(admission.provider("freellmapi"), {}, {})
    assert (shown["group"], shown["state"], shown["base_url"]) == ("custom", "needs-endpoint", None)


def test_it_is_refused_until_a_host_is_approved(store):
    with pytest.raises(admission.NotAdmitted, match="no endpoint"):
        _admit(enrolled=True, budget_remaining_usd=None)


@pytest.mark.parametrize("free,enrolled,refusal", [
    (True, True, None),
    (True, False, "needs a key"),
    (False, True, "has no price for"),
])
def test_an_approved_host_admits_the_routers_auto_only_with_a_key_and_a_free_declaration(
        store, free, enrolled, refusal):
    hoststore.grant("freellmapi", URL, approval_id=1, by="test", free=free)
    assert admission.on_machine_here("freellmapi", URL) is False
    if refusal:
        with pytest.raises(admission.NotAdmitted, match=refusal):
            _admit(enrolled=enrolled, budget_remaining_usd=None)
    else:
        assert _admit(enrolled=enrolled, budget_remaining_usd=None)[1] == URL
