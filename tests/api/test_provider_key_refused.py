"""A provider that refuses its key is said so everywhere the owner looks, and a router is never the owner's machine."""

from __future__ import annotations

import argparse
import contextlib
import importlib

import pytest
from fastapi.testclient import TestClient

from core import runtime
from core.api import create_app
from core.clients import hostd as hostd_mod
from core.cli import providers as cli_mod
from core.inference import chain as chain_mod
from core.inference import listing as listing_mod
from core.inference import refusal as refusal_mod
from core.security import admission, hoststore
from tests.doubles import fresh_db, shown

# `core.api.v1` re-exports the route function under the module's own name, so the module is looked up by path.
providers_api = importlib.import_module("core.api.v1.providers")
TOKEN = "key-refused-test-token"
ROUTER = "http://host.docker.internal:3001/v1"
SENTENCE = "inside OpenAssist, localhost is the container"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", "localhost,127.0.0.1,::1,[::1]")
    fresh_db(tmp_path / "openassist.db").close()
    return TestClient(create_app(tmp_path / "openassist.db"))


def _auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def _row(client, slug):
    body = client.get("/api/v1/providers", headers=_auth()).json()
    return next(r for r in body["providers"] if r["slug"] == slug)


def _db(tmp_path):
    from core.db import migrate as migrations
    return migrations.connect(tmp_path / "openassist.db")


def _refuse(tmp_path, slug="custom", models=("a", "b")):
    with contextlib.closing(_db(tmp_path)) as conn:
        refusal_mod.mark(conn, slug, list(models), line="did not answer (401)")


def test_a_provider_that_refused_its_key_reads_refused_and_one_nobody_asked_reads_unknown(client, tmp_path):
    assert _row(client, "custom")["last_auth"] == "unknown"
    _refuse(tmp_path)
    assert _row(client, "custom")["last_auth"] == "refused"
    assert _row(client, "openai")["last_auth"] == "unknown", "a refusal is one provider's"
    with contextlib.closing(_db(tmp_path)) as conn:
        chain_mod.mark_ok(conn, chain_mod.Member("openai", "gpt-4o"))
    assert _row(client, "openai")["last_auth"] == "ok"


def test_a_new_key_lifts_the_refusal_and_forgets_the_answers_the_old_one_gave(client, tmp_path, credentials_process):
    with contextlib.closing(_db(tmp_path)) as conn:
        chain_mod.mark_ok(conn, chain_mod.Member("custom", "a"))
    _refuse(tmp_path)
    assert _row(client, "custom")["last_auth"] == "refused"

    stored = client.post("/api/v1/providers/custom/enrol", json={"key": "sk-new"}, headers=_auth())
    assert stored.status_code == 200, stored.text
    assert _row(client, "custom")["last_auth"] == "unknown", "the new key has answered nothing yet"


def test_forgetting_a_provider_forgets_its_refusal(client, tmp_path, credentials_process):
    _refuse(tmp_path)
    assert client.delete("/api/v1/providers/custom", headers=_auth()).status_code == 200
    assert _row(client, "custom")["last_auth"] == "unknown"


def test_approving_a_new_host_lifts_the_refusal(client, tmp_path, monkeypatch, credentials_process):
    monkeypatch.setattr(listing_mod, "list_models", lambda slug, **kw: {"provider": slug, "wire": "openai-compat", "models": []})
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": "https://box.example/v1"}, headers=_auth()).json()
    _refuse(tmp_path)
    assert _row(client, "custom")["last_auth"] == "refused"

    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed["approval"], _auth()), "decision": "approve"},
                          headers=_auth())
    assert decided.status_code == 200, decided.text
    assert _row(client, "custom")["last_auth"] == "unknown"


def _listing_says(monkeypatch, *, refused: int | None, by_hostd: bool = False):
    def listed(slug, **kw):
        if refused:
            raise hostd_mod.HostdRefused(f"the provider answered {refused}: nope", status=refused,
                                         detail={"http_status": refused, "by_hostd": by_hostd})
        return {"provider": slug, "wire": "openai-compat", "models": [{"id": "m"}]}
    monkeypatch.setattr(listing_mod, "list_models", listed)


@pytest.mark.parametrize("status", [401, 403])
def test_a_listing_the_provider_refused_marks_the_key_and_one_it_accepts_lifts_it(client, tmp_path, monkeypatch, status):
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    _listing_says(monkeypatch, refused=status)
    assert client.get("/api/v1/providers/custom/models", headers=_auth()).status_code == 400
    assert _row(client, "custom")["last_auth"] == "refused"
    with contextlib.closing(_db(tmp_path)) as conn:
        assert chain_mod.health(conn)["custom/"]["last_error"] == f"the provider answered {status} to a listing", "no provider body is kept"

    _listing_says(monkeypatch, refused=None)
    assert client.get("/api/v1/providers/custom/models", headers=_auth()).status_code == 200
    assert _row(client, "custom")["last_auth"] == "ok"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_hostd_made_itself_says_nothing_of_the_key(client, monkeypatch, status):
    """A closed gate or a lapsed bearer is hostd's word (it tags it), not the provider's on a key."""
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    _listing_says(monkeypatch, refused=status, by_hostd=True)
    assert client.get("/api/v1/providers/custom/models", headers=_auth()).status_code == 400
    assert _row(client, "custom")["last_auth"] == "unknown"


def test_a_listing_that_failed_for_another_reason_marks_nothing(client, monkeypatch):
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    _listing_says(monkeypatch, refused=502)
    client.get("/api/v1/providers/custom/models", headers=_auth())
    assert _row(client, "custom")["last_auth"] == "unknown"


@pytest.mark.parametrize("hosts", ["localhost,127.0.0.1,::1,[::1]", ""])
@pytest.mark.parametrize("slug,url", [("freellmapi", "http://localhost:3001/v1"), ("freellmapi", ROUTER)])
def test_a_router_is_never_on_this_machine_at_any_url(monkeypatch, hosts, slug, url):
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", hosts)
    assert admission.on_machine_here(slug, url) is False


def test_a_custom_endpoint_on_loopback_is_still_this_machine(monkeypatch):
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", "localhost,127.0.0.1")
    assert admission.on_machine_here("custom", "http://127.0.0.1:1234/v1") is True


@pytest.mark.parametrize("url", ["http://localhost:3001/v1", "http://127.0.0.1:3001/v1", "http://LOCALHOST:3001", "http://[::1]:3001/v1"])
def test_inside_a_container_a_localhost_url_is_refused_with_the_way_out_and_stores_nothing(client, monkeypatch, url, credentials_process):
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    refused = client.post("/api/v1/providers/freellmapi/enrol", json={"key": "sk-x", "base_url": url}, headers=_auth())
    assert refused.status_code == 422
    assert SENTENCE in refused.text and "host.docker.internal" in refused.text
    assert _row(client, "freellmapi")["has_key"] is False, "the key was stored although the URL was refused"
    assert client.get("/api/v1/approvals", headers=_auth()).json() == [], "a card was filed for a URL that cannot work"


def test_on_a_host_localhost_is_the_owners_machine_and_files_its_card(client, monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    filed = client.post("/api/v1/providers/custom/enrol", json={"base_url": "http://localhost:1234/v1"}, headers=_auth())
    assert filed.status_code == 200 and filed.json()["approval"]


def test_a_card_filed_for_localhost_before_the_door_refused_it_is_not_granted_inside_a_container(client, tmp_path, monkeypatch, credentials_process):
    """The tap is where a card already on the queue is caught."""
    approvals_arm = importlib.import_module("core.api.v1.approvals")

    monkeypatch.setattr(runtime, "in_container", lambda: False)
    filed = client.post("/api/v1/providers/freellmapi/enrol",
                        json={"key": "sk-x", "base_url": "http://localhost:3001/v1", "free": True}, headers=_auth()).json()
    with contextlib.closing(_db(tmp_path)) as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id = ?", (filed["approval"],)).fetchone()
        monkeypatch.setattr(runtime, "in_container", lambda: True)
        out = approvals_arm._grant_the_endpoint(row, conn=conn, db_path=tmp_path / "openassist.db",
                                                approval_id=filed["approval"], decided_by="test")

    assert out["status"] == "failed" and SENTENCE in out["output"] and "Deny this card" in out["output"]
    assert hoststore.endpoint_for("freellmapi") is None, "a loopback endpoint was granted inside a container"


def test_the_container_URL_is_not_refused(client, monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    filed = client.post("/api/v1/providers/freellmapi/enrol", json={"base_url": ROUTER, "free": True}, headers=_auth())
    assert filed.status_code == 200 and filed.json()["approval"]


def test_the_cli_refuses_it_the_same_way(monkeypatch, capsys):
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    code = cli_mod._cmd_providers(argparse.Namespace(action="enrol", slug="freellmapi", base_url="http://localhost:3001/v1", free=True))
    assert code == 2 and SENTENCE in capsys.readouterr().err


def test_the_freellmapi_preset_suggests_the_container_url_and_auto_without_shipping_either(client):
    row = _row(client, "freellmapi")
    assert (row["suggest_base_url"], row["suggest_chain_head"]) == (ROUTER, "auto")
    assert row["base_url"] is None and row["state"] == "needs-endpoint", "a suggestion is a hint, never an endpoint"
    assert _row(client, "custom")["suggest_base_url"] is None


def test_a_custom_row_on_the_routers_host_and_port_is_labelled_as_the_router(client):
    hoststore.grant("custom", ROUTER, approval_id=1, by="test", free=True)
    assert _row(client, "custom")["known_as"] == "freellmapi"
    assert _row(client, "freellmapi")["known_as"] is None
    hoststore.grant("custom", "http://host.docker.internal:3002/v1", approval_id=2, by="test", free=True)
    assert _row(client, "custom")["known_as"] is None


def test_the_cli_says_key_refused_in_the_key_column_and_the_chain_says_it_too(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    fresh_db(tmp_path / "openassist.db").close()
    monkeypatch.setattr(cli_mod, "_enrolled", lambda slug: True)
    monkeypatch.setattr("core.inference.enrolment._enrolled_through_credentials", lambda slug: (True, ""))
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    monkeypatch.setattr("core.inference.resolve.resolve", lambda role: type("R", (), {"members": [("custom", "a"), ("ollama-local", "q")]})())
    _refuse(tmp_path)

    cli_mod._cmd_providers(argparse.Namespace(action="list"))
    custom = next(line for line in capsys.readouterr().out.splitlines() if line.strip().startswith("custom"))
    assert "key refused" in custom

    cli_mod._cmd_providers(argparse.Namespace(action="chain"))
    out = capsys.readouterr().out
    assert "custom/a" in out and "key refused" in out
    assert "answers now" in out, "the local member behind it still answers"


def _in_the_chain(*members):
    from core.tools import overlay as overlay_mod

    overlay_mod.write_key("routing", "chain", list(members), nest="models")


def test_a_provider_that_failed_its_last_try_says_so_and_one_that_answered_since_does_not(client, tmp_path):
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    _in_the_chain("custom/claude/haiku")
    assert _row(client, "custom")["trouble"] is None
    with contextlib.closing(_db(tmp_path)) as conn:
        chain_mod.mark_failed(conn, chain_mod.Member("custom", "claude/haiku"), reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway")
    assert _row(client, "custom")["trouble"] == {"reason": "failing (502)", "said": "bad gateway"}
    assert _row(client, "custom")["last_auth"] == "unknown", "the key was not refused: the provider is not answering"
    with contextlib.closing(_db(tmp_path)) as conn:
        chain_mod.mark_ok(conn, chain_mod.Member("custom", "claude/haiku"))
    assert _row(client, "custom")["trouble"] is None


def test_a_model_dropped_from_every_role_no_longer_holds_its_provider_at_not_answering(client, tmp_path):
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    with contextlib.closing(_db(tmp_path)) as conn:
        chain_mod.mark_failed(conn, chain_mod.Member("custom", "claude/haiku"), reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway")
    _in_the_chain("custom/claude/haiku")
    assert _row(client, "custom")["trouble"] is not None
    _in_the_chain("ollama-local/qwen3.8")
    assert _row(client, "custom")["trouble"] is None


def test_a_model_named_only_by_the_summariser_still_shows_its_providers_failure(client, tmp_path):
    """The summariser is a role like the others: the one model that writes a long chat's checkpoint keeps its provider's pill honest."""
    from core.tools import overlay as overlay_mod

    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    with contextlib.closing(_db(tmp_path)) as conn:
        chain_mod.mark_failed(conn, chain_mod.Member("custom", "claude/haiku"), reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway")
    _in_the_chain("ollama-local/qwen3.8")
    assert _row(client, "custom")["trouble"] is None, "no role asks it yet"
    overlay_mod.write_key("routing", "summariser", "custom/claude/haiku", nest="models")
    assert _row(client, "custom")["trouble"] == {"reason": "failing (502)", "said": "bad gateway"}


def test_a_provider_stays_at_not_answering_when_no_role_can_be_read(client, tmp_path, monkeypatch):
    """No role resolving says nothing of which models are still asked, so it is not "none are": the pill is shown, and hidden only on an answer."""
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    with contextlib.closing(_db(tmp_path)) as conn:
        chain_mod.mark_failed(conn, chain_mod.Member("custom", "claude/haiku"), reason="failing (502)", dead=False, retry_after_s=None, line="bad gateway")

    def unreadable(_role):
        raise RuntimeError("the settings are not readable")

    monkeypatch.setattr(providers_api.resolve_mod, "resolve", unreadable)
    assert providers_api._in_use() is None
    assert _row(client, "custom")["trouble"] is not None


def test_a_listing_the_provider_answered_with_a_server_error_is_a_bad_gateway_that_says_so_not_a_400(client, monkeypatch):
    """The owner's request was fine; the endpoint behind it failed. A 400 told the screen it had asked wrongly."""
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    _listing_says(monkeypatch, refused=502)
    answered = client.get("/api/v1/providers/custom/models", headers=_auth())
    assert answered.status_code == 502
    assert "custom" in answered.json()["detail"] and "502" in answered.json()["detail"]
    assert "the provider answered 502" not in answered.json()["detail"], "no provider body: the sentence is ours"


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_listing_the_provider_refused_for_another_reason_stays_a_400(client, monkeypatch, status):
    hoststore.grant("custom", "https://box.example/v1", approval_id=1, by="test", free=True)
    _listing_says(monkeypatch, refused=status)
    assert client.get("/api/v1/providers/custom/models", headers=_auth()).status_code == 400
