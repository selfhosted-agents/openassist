"""A custom endpoint on a model router's port is the router, whichever page asks: the gate, the Models page, the menu and the receipt read one rule."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import modelcache
from core.inference.model import client_for
from core.security import admission, hoststore
from tests.doubles import fresh_db

TOKEN = "one-on-machine-rule-token"
MODEL = "qwen3:8b"
ROUTER, HERE = "http://127.0.0.1:3001/v1", "http://127.0.0.1:1234/v1"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    fresh_db(db_path).close()
    modelcache.remember("custom", [MODEL])
    return TestClient(create_app(db_path), headers={"Authorization": f"Bearer {TOKEN}"})


def test_a_route_pinned_to_this_machine_refuses_a_custom_endpoint_at_a_routers_port():
    with pytest.raises(admission.NotOnThisMachine, match="pinned to this machine"):
        admission.assert_provider_admitted("custom", model=MODEL, base_url=ROUTER, local_only=True, env={})
    row, endpoint = admission.assert_provider_admitted("custom", model=MODEL, base_url=HERE, local_only=True, env={})
    assert endpoint == HERE, "control: a custom endpoint on another port is still this machine"


@pytest.mark.parametrize(("endpoint", "here"), [(ROUTER, False), (HERE, True)], ids=["at-the-router", "elsewhere-on-this-machine"])
def test_the_gate_the_page_the_menu_and_the_receipt_agree(api, endpoint, here):
    hoststore.grant("custom", endpoint, approval_id=1, by="test", free=True)

    page = next(p for p in api.get("/api/v1/providers").json()["providers"] if p["slug"] == "custom")
    menu = next(m for m in api.get("/api/v1/models").json()["data"] if m["id"] == f"custom/{MODEL}")
    receipt = client_for("chat", provider="custom", model=MODEL, enrolled=True).on_machine

    assert (admission.on_machine_here("custom", endpoint), page["on_machine"], menu["local"], "local" in menu["tags"], receipt) == (here,) * 5


def test_a_custom_endpoint_at_the_port_a_router_was_granted_is_the_router(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    router = next(r for r in admission.catalog() if r.get("forwards") and r.get("suggest_base_url"))
    elsewhere = "http://127.0.0.1:4567/v1"
    assert admission.on_machine_here("custom", elsewhere), "control: nothing listens there yet"
    hoststore.grant(router["slug"], elsewhere, approval_id=1, by="test")
    assert not admission.on_machine_here("custom", elsewhere), "a custom row at the router's granted port is the router"
