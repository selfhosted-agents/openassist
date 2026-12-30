"""hostd's JSON API is typed once (`core/clients/hostd_api.py`): each non-streaming route answers one of its models, and each wrapper in
`core/clients/hostd.py` hands that model back, read through a real in-process hostd (`credentials_process`).

The wire is the one the routes wrote as dicts: a key an answer leaves out stays out. A model still reads as the dict it replaced, because
the callers that index one have not moved to attributes yet.
"""

from __future__ import annotations

from collections.abc import Mapping

import pydantic
import pytest
from fastapi.routing import APIRoute

from core.clients import hostd as hostd_client
from core.clients import hostd_api as api
from core.security import vault
from hostd import server

pytestmark = pytest.mark.anonymous

#: The routes outside the typed API, and why: a byte stream and the SDK's usage object, a room's and a channel's lent values, and a page.
UNTYPED = {"/v1/anthropic/{path:path}", "/v1/openai/{slug}/{path:path}", "/v1/spend/settle", "/v1/rooms/{room}/secrets",
           "/v1/connect/callback", "/v1/channels/{platform}/entry"}
VALUE = "sk-VALUE-THAT-MUST-NEVER-COME-BACK-0123456789"


@pytest.fixture
def hostd(tmp_path, monkeypatch, credentials_process):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield credentials_process
    vault.named("", "", "")


def _routes(routes):
    """Every route, a mounted router's included (FastAPI keeps one as a single entry holding the router it was given)."""
    for route in routes:
        inner = getattr(route, "original_router", None)
        yield from (_routes(inner.routes) if inner is not None else (route,))


def test_every_json_route_answers_a_model_of_the_one_api():
    app = server.create_app(token="api-models-test-token")
    routes = [route for route in _routes(app.routes) if isinstance(route, APIRoute) and route.path not in UNTYPED]
    assert len(routes) >= 19, "the walk reached into the mounted routers"
    untyped = [f"{sorted(route.methods)} {route.path}" for route in routes
               if not (isinstance(route.response_model, type) and issubclass(route.response_model, api.Answer))]
    assert not untyped, f"these hostd routes answer something other than a `core/clients/hostd_api.py` model: {untyped}"


def test_the_connector_wrappers_return_the_models(hostd):
    held = hostd_client.connector_client_setup("google", {"client_id": "an-id.apps.googleusercontent.com", "client_secret": VALUE})
    assert type(held) is api.ClientHeld and held.configured is True and VALUE not in held.model_dump_json()

    started = hostd_client.connector_start("google")
    assert type(started) is api.ConnectStarted and started.url.startswith("https://") and started.expires_in_s > 0

    live = hostd_client.connector_status()
    assert type(live["google"]) is api.ConnectorState
    assert live["google"].connected is False and live["google"].client_configured is True

    plan = hostd_client.connector_withdrawal("google")
    assert type(plan) is api.Withdrawal and plan.kept_for == []

    gone = hostd_client.connector_disconnect("google", only_if_last=True)
    assert type(gone) is api.Disconnected and gone.kept_for == []
    asked = hostd_client.connector_disconnect("google", acknowledge=True)
    assert type(asked) is api.Disconnected and "kept_for" not in asked, "a key the route leaves out stays out"


def test_the_account_wrappers_return_the_models(hostd):
    assert type(hostd_client.account_status()) is api.AccountStatus
    written = hostd_client.account_put("owner", "a-long-enough-password-for-the-rule")
    assert type(written) is api.AccountWritten and written.created is True and written.session_salt
    said = hostd_client.account_verify("owner", "a-long-enough-password-for-the-rule")
    assert type(said) is api.AccountVerified and said.ok is True and said.session_salt == written.session_salt
    assert hostd_client.account_verify("owner", "not-the-password").ok is False
    status = hostd_client.account_status()
    assert status.exists is True and status.username == "owner"


def test_the_provider_and_vault_wrappers_return_the_models(hostd):
    stored = hostd_client.provider_key_put("anthropic", VALUE)
    assert type(stored) is api.ProviderKeyStored and stored.version == 1
    held = hostd_client.providers_held()
    assert type(held["anthropic"]) is api.ProviderHeld and held["anthropic"].enrolled is True

    put = hostd_client.vault_put({"kind": "secret", "name": "payroll", "secret": VALUE})
    assert type(put) is api.VaultStored and put.stored is True
    replaced = hostd_client.vault_replace("secret", "payroll", VALUE + "-2")
    assert type(replaced) is api.VaultHeld and replaced.version == 2

    entries = hostd_client.vault_entries()
    assert {type(entry) for entry in entries} == {api.VaultEntry}
    assert {entry.id for entry in entries} == {"api_key:anthropic", "secret:payroll"}
    assert all("plugin" not in entry for entry in entries), "a secret kept for no connector answers no `connector`"

    audit = hostd_client.vault_audit(50)
    assert type(audit) is api.VaultAudit and audit.rows and {type(row) for row in audit.rows} == {api.AuditRow}
    trail = hostd_client.vault_trail(1)
    assert type(trail) is api.TrailHead and trail.lines >= 1 and trail.at_hash

    forgot = hostd_client.vault_forget("secret", "payroll")
    assert type(forgot) is api.VaultForgotten and forgot.forgotten is True
    assert type(hostd_client.provider_key_forget("anthropic")) is api.ProviderKeyForgotten

    everything = "".join(answer.model_dump_json() for answer in (stored, put, replaced, audit, trail, forgot, *entries))
    assert VALUE not in everything


def test_the_forwards_wrapper_returns_the_model(hostd):
    window = hostd_client.forwards(since_ms=0)
    assert type(window) is api.Forwards and window.forwards == [] and window.truncated is False
    assert type(hostd_client.forwards("a-trace")) is api.Forwards


def test_the_wire_is_the_dict_the_route_wrote(hostd):
    """The route's JSON is the model's dump, key for key: nothing added for a default, nothing dropped."""
    auth = {"Authorization": "Bearer conftest-credentials-bearer"}
    hostd.post("/v1/vault", headers=auth, json={"kind": "secret", "name": "payroll", "secret": VALUE})
    answer = hostd.get("/v1/vault", headers=auth).json()
    assert answer == {"entries": [{"id": "secret:payroll", "service": "payroll", "kind": "secret", "scoped_to": ["room:payroll"],
                                   "state": "held", "version": 1, "created_ms": answer["entries"][0]["created_ms"],
                                   "last_used_ms": None}]}
    assert api.VaultEntries.model_validate(answer).model_dump() == answer
    assert hostd.post("/v1/connect/google/disconnect", headers=auth).json() == {"slug": "google", "revoked_upstream": False}


def test_an_answer_reads_as_the_dict_it_replaced():
    row = api.Disconnected.model_validate({"slug": "google", "revoked_upstream": True, "later": 1})
    assert isinstance(row, Mapping)
    assert row["slug"] == "google" and row.get("later") == 1 and row.get("kept_for") is None and "kept_for" not in row
    assert dict(row) == {"slug": "google", "revoked_upstream": True, "later": 1} == {**row}
    with pytest.raises(KeyError):
        row["kept_for"]
    assert api.Disconnected.model_validate({"slug": "s", "revoked_upstream": False, "items": "an extra"})["items"] == "an extra"
    partial = api.Withdrawal.model_validate({"slug": "google"})
    assert partial == {"slug": "google"} and partial.kept_for == [] and "kept_for" not in partial, "no key is required, as no dict key was"


def test_a_validation_error_never_shows_the_value():
    with pytest.raises(pydantic.ValidationError) as caught:
        api.AccountVerify.model_validate({"username": "owner", "password": ["not", VALUE]})
    assert VALUE not in str(caught.value)
    with pytest.raises(pydantic.ValidationError):
        api.ProviderKeyPut.model_validate({"key": "k", "kee": "a misspelt field"})
