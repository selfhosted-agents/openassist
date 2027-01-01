"""Saving an endpoint on the Models page puts its host on the vault's proxy, through the vault."""

from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1.account import PRESENCE_HEADER
from core.security import hoststore
from hostd import proxylist
from hostd.routes import account as hostd_account
from tests.doubles import fresh_db

TOKEN = "providers-proxy-test-token"
PASSWORD = "a-password-not-a-real-one"
URL = "https://llm.example.com/v1"


@pytest.fixture
def client(tmp_path, monkeypatch, credentials_process):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv(proxylist.LIST_ENV, str(tmp_path / "proxylist"))
    fresh_db(tmp_path / "openassist.db").close()
    hostd_account.put("owner", PASSWORD)
    return TestClient(create_app(tmp_path / "openassist.db"))


def _headers(password: str | None = PASSWORD) -> dict:
    proof = {PRESENCE_HEADER: base64.urlsafe_b64encode(password.encode()).decode()} if password else {}
    return {"Authorization": f"Bearer {TOKEN}", **proof}


def _carried(tmp_path) -> list[str]:
    copy = tmp_path / "proxylist" / proxylist.LIST_NAME
    return [r["host"] for r in json.loads(copy.read_text())["hosts"]] if copy.exists() else []


def _row(client, slug: str = "custom") -> dict:
    return next(r for r in client.get("/api/v1/providers", headers=_headers(None)).json()["providers"] if r["slug"] == slug)


def test_a_saved_and_approved_endpoint_is_carried_by_the_proxy_and_forgetting_it_takes_it_off(client, tmp_path):
    saved = client.post("/api/v1/providers/custom/enrol", json={"base_url": URL}, headers=_headers())
    assert saved.status_code == 200, saved.text
    assert "proxy" not in saved.json(), saved.json().get("proxy")
    assert [r["host"] for r in proxylist.rows()] == ["llm.example.com"]
    assert _row(client)["proxy_listed"] is False, "saved but not approved: the proxy does not carry it yet"
    assert _carried(tmp_path) == []

    hoststore.grant("custom", URL, approval_id=saved.json()["approval"], by="test")
    assert _row(client)["proxy_listed"] is True
    assert _carried(tmp_path) == ["llm.example.com"]

    assert client.delete("/api/v1/providers/custom", headers=_headers(None)).status_code == 200
    assert proxylist.rows() == []
    assert _carried(tmp_path) == []


def test_a_save_that_carries_no_password_widens_nothing_and_says_how_to_fix_it(client, tmp_path):
    saved = client.post("/api/v1/providers/custom/enrol", json={"base_url": URL}, headers=_headers(None))
    assert saved.status_code == 200, saved.text
    assert "takes your account password" in saved.json()["proxy"]
    assert "Settings → Models" in saved.json()["note"]
    hoststore.grant("custom", URL, approval_id=saved.json()["approval"], by="test")
    assert proxylist.rows() == []
    assert _row(client)["proxy_listed"] is None
    assert _carried(tmp_path) == []


@pytest.mark.parametrize("password, says", [
    (PASSWORD, "Waiting in Approvals: the card shows llm.example.com, and nothing reaches it until you allow it."),
    (None, "Waiting in Approvals: the card shows llm.example.com, and nothing reaches it until you allow it. The vault's proxy was not told about this address: ")])
def test_the_note_is_whole_sentences_even_when_the_proxy_has_something_to_add(client, password, says):
    """"…until you tap The vault's proxy was not told" ran two sentences into one."""
    note = client.post("/api/v1/providers/custom/enrol", json={"base_url": URL}, headers=_headers(password)).json()["note"]
    assert note.startswith(says) and ".." not in note and note.endswith(".")
    again = client.post("/api/v1/providers/custom/enrol", json={"base_url": URL}, headers=_headers(password)).json()["note"]
    assert again.startswith("Already waiting for a decision on llm.example.com.") and ".." not in again and again.endswith(".")


def test_saving_the_approved_address_again_is_how_it_is_allowed(client, tmp_path):
    """The Models row's Allow: an endpoint approved before the vault was told (the bearer saved it, or an older build) is put on the proxy."""
    hoststore.grant("custom", URL, approval_id=1, by="test")
    again = client.post("/api/v1/providers/custom/enrol", json={"base_url": URL, "free": False}, headers=_headers())
    assert again.status_code == 200, again.text
    assert again.json()["approval"] is None, "the same URL files no second card"
    assert "carries llm.example.com" in again.json()["note"]
    assert _carried(tmp_path) == ["llm.example.com"]


def test_an_address_the_proxy_can_never_carry_files_no_card(client, tmp_path):
    refused = client.post("/api/v1/providers/custom/enrol", json={"base_url": "http://169.254.169.254/v1"}, headers=_headers())
    assert refused.status_code == 400
    assert "cannot carry this address" in refused.json()["detail"] and "link-local" in refused.json()["detail"]
    assert client.get("/api/v1/approvals", headers=_headers(None)).json() == []
    assert proxylist.rows() == []
