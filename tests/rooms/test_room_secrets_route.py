"""hostd's room-secret route."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.plugins.connectors import clients
from core.plugins.app import roomspec
from core.plugins.domain import workload_spec
from core.security import vault as vault_mod
from core.util import hops
from hostd import identity
from hostd.routes import connectors, roomsecrets
from hostd.secrets import ROOM_SECRET_MOUNT
from hostd.server import ROUTE_SCOPES, create_app
from tests.doubles import google_consents
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)

pytestmark = pytest.mark.anonymous

ROOT = Path(__file__).resolve().parents[2]
FULL = "full-token-not-a-real-secret"
GATEWAY_TOKEN = "gateway-token-not-a-real-one"
VALUES = {"a": "fixture-value-of-a-not-real", "b": "fixture-value-of-b-not-real"}
ROOM = "0123456789abcdef"
TRACE = "turn-1"
#: What the stored spec offers, as the route names it: its tools that the owner has not turned off.
TIME_TOOLS = ["get_me", "create_issue"]


def _binding(slug: str, method: str, path: str) -> str:
    """`ticket.RoomStartBinding` in Go for the one slug and method a room start is redeemed under."""
    domain = "room-start" if (slug, method) == ("room-secret", "START") else f"connector\x00{slug}\x00{method}"
    return hashlib.sha256(f"{domain}\x00{path}".encode()).hexdigest()


class _Gateway(BaseHTTPRequestHandler):
    tickets: dict = {}
    redeems: list = []

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = self.headers.get("Authorization") == f"Bearer {GATEWAY_TOKEN}"
        self.redeems.append(body)
        if ok:
            want = self.tickets.pop(body.get("ticket"), None)   # burned whatever the binding says
            ok = want is not None and want == _binding(body["slug"], body["method"].upper(), body["path"])
        data = json.dumps({"ok": ok, "error": "" if ok else "no live ticket authorises this call"}).encode()
        self.send_response(200 if ok else 403)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def gateway(monkeypatch):
    _Gateway.tickets, _Gateway.redeems = {}, []
    server = HTTPServer(("127.0.0.1", 0), _Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", GATEWAY_TOKEN)
    yield _Gateway
    server.shutdown()


@pytest.fixture
def stack(world):  # noqa: F811
    """`accept(names)`: the console installing a plugin, `time`, whose spec holds exactly those secret names, answering the digest of the room that spec makes: the digest a start's ticket is on."""

    def accept(names: list[str]) -> str:
        spec, settings = world.write("time", secret_names=names)
        return roomspec.stored_room(spec, widgets.TOOLS, settings).spec.spec_digest

    return accept


@pytest.fixture
def vault(stack, monkeypatch):
    """The real encrypted store holding two room secrets, with every read counted."""
    for name, value in VALUES.items():
        vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, name, {"value": value})
    reads: list = []
    real = vault_mod.LocalEncryptedStore.get

    def counted(self, mount, path):
        reads.append((mount, path))
        return real(self, mount, path)

    monkeypatch.setattr(vault_mod.LocalEncryptedStore, "get", counted)
    return reads


def mint(gateway, digest: str, names=("a",), ticket="t1", trace: str = TRACE) -> str:
    path = roomsecrets.binding_path(trace, digest, list(names))
    gateway.tickets[ticket] = _binding(roomsecrets.SLUG, roomsecrets.METHOD, path)
    return ticket


def body(ticket: str, digest: str, names=("a",), plugin: str = "time", trace: str = TRACE) -> dict:
    """The ask. The ticket is on the turn `trace` and `digest` (the room's own spec), which hostd re-derives."""
    return {"ticket": ticket, "plugin": plugin, "trace": trace, "spec_digest": digest, "secret_names": list(names)}


def client(who: str = "rooms") -> TestClient:
    return TestClient(create_app(token=FULL), client=(who, 50000))


def post(c: TestClient, payload: dict, room: str = ROOM, **headers):
    return c.post(f"/v1/rooms/{room}/secrets", json=payload, headers=headers)


def rows() -> list[dict]:
    return [json.loads(line) for line in vault_mod.audit_path().read_text().splitlines()]


def test_the_named_secret_is_handed_and_only_that_one(gateway, stack, vault):
    digest = stack(["a"])
    reply = post(client(), body(mint(gateway, digest), digest))
    assert (reply.status_code, reply.json()) == (200, {"secrets": {"a": VALUES["a"]}, "tools": TIME_TOOLS})
    assert vault == [(ROOM_SECRET_MOUNT, "a")], "b was read although the spec does not name it"
    assert VALUES["b"] not in reply.text


def test_several_names_are_one_hand_off_whatever_order_they_are_asked_in(gateway, stack, vault):
    digest = stack(["a", "b"])
    reply = post(client(), body(mint(gateway, digest, ("a", "b")), digest, ("b", "a")))
    assert reply.json() == {"secrets": VALUES, "tools": TIME_TOOLS}


@pytest.mark.parametrize("what, asked_digest, asked_names", [
    ("another digest", "d" * 64, ("a",)),
    ("a name the ticket does not name", None, ("a", "b")),
    ("another name than the ticket's", None, ("b",)),
])
def test_a_ticket_for_one_start_buys_nothing_for_another(gateway, stack, vault, what, asked_digest, asked_names):
    digest = stack(["a"])
    ticket = mint(gateway, digest, ("a",))
    reply = post(client(), body(ticket, asked_digest or digest, asked_names))
    assert reply.status_code == 403, what
    assert not any(v in reply.text for v in VALUES.values()) and vault == [], f"{what}: the vault was read"
    # Control: that attempt burned the ticket; a new one for the ticket's own ask works.
    assert post(client(), body(mint(gateway, digest, ("a",), "t2"), digest, ("a",))).status_code == 200


def test_a_ticket_the_sentinel_minted_is_not_enough_without_a_stored_spec_that_holds_those_names(gateway, stack, vault):
    digest = stack(["a"])
    # The sentinel binds what it is told. A digest nobody stored, names beyond the stored ones and a plugin the store does
    # not hold all redeem, and none is the stored room's.
    for plugin, asked_digest, names in (("time", "e" * 64, ("a",)), ("time", digest, ("a", "b")), ("google", digest, ("a",))):
        reply = post(client(), body(mint(gateway, asked_digest, names), asked_digest, names, plugin))
        assert reply.status_code == 403 and ("not a room" in reply.text or "neither a connector" in reply.text), (plugin, names)
        assert vault == [] and not any(v in reply.text for v in VALUES.values())
    # Control: the accepted digest and its names.
    assert post(client(), body(mint(gateway, digest, ("a",), "t2"), digest)).status_code == 200


def test_a_spec_edited_by_hand_after_it_was_stored_is_not_a_room(gateway, stack, vault, tmp_path):
    digest = stack(["a"])
    path = tmp_path / "policy" / "plugins" / "time" / "spec.json"
    spec = json.loads(path.read_text())
    spec["secret_names"] = ["a", "b"]
    path.write_text(json.dumps(spec))
    reply = post(client(), body(mint(gateway, digest, ("a", "b")), digest, ("a", "b")))
    assert reply.status_code == 403 and vault == []


def test_a_name_with_no_ticket_is_never_read_from_the_vault(gateway, stack, vault):
    digest = stack(["a"])
    for ticket in ("never-minted", "x" * 8):
        assert post(client(), body(ticket, digest)).status_code == 403
    assert vault == []


def test_a_secret_is_handed_to_a_room_once_however_many_tickets_are_shown(gateway, stack, vault):
    digest = stack(["a"])
    c = client()
    assert post(c, body(mint(gateway, digest), digest)).status_code == 200
    again = post(c, body(mint(gateway, digest, ("a",), "t2"), digest))
    assert again.status_code == 409 and VALUES["a"] not in again.text
    assert len(vault) == 1, "the second hand-off reached the vault"
    # Control: another room is another pair.
    assert post(c, body(mint(gateway, digest, ("a",), "t3"), digest), room="f" * 16).status_code == 200


def test_the_ledger_forgets_a_pair_after_its_ttl_and_a_failed_read_gives_it_back():
    now = [1000.0]
    handed = roomsecrets._Handed(clock=lambda: now[0])
    keys = roomsecrets._keys(roomsecrets._Ask(ROOM, "time", TRACE, "d" * 64, ["a"], "t1"))
    assert handed.take(keys) and not handed.take(keys)
    now[0] += roomsecrets.HANDED_TTL_S + 1
    assert handed.take(keys)
    handed.give_back(keys)
    assert handed.take(keys)


def test_a_read_that_failed_hands_nothing_and_leaves_the_room_free_to_ask_again(gateway, stack, vault):
    digest = stack(["a", "ghost"])
    c = client()
    ghost = post(c, body(mint(gateway, digest, ("a", "ghost")), digest, ("a", "ghost")))
    assert ghost.status_code == 404 and VALUES["a"] not in ghost.text      # all or nothing
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, "ghost", {"value": "now-enrolled"})
    assert post(c, body(mint(gateway, digest, ("a", "ghost"), "t2"), digest, ("a", "ghost"))).status_code == 200


def test_a_secret_that_will_not_decrypt_is_a_503_not_a_missing_one(gateway, stack, vault, monkeypatch):
    digest = stack(["a"])

    def broken(self, mount, path):
        raise vault_mod.VaultError("will not decrypt")

    monkeypatch.setattr(vault_mod.LocalEncryptedStore, "get", broken)
    reply = post(client(), body(mint(gateway, digest), digest))
    assert reply.status_code == 503 and "re-enrol" in reply.text


def test_each_request_leaves_one_row_naming_room_digest_names_and_outcome_and_never_a_value(gateway, stack, vault):
    digest = stack(["a", "b"])
    c = client()
    post(c, body(mint(gateway, digest, ("a", "b")), digest, ("a", "b")))
    post(c, body(mint(gateway, digest, ("a",), "t2"), digest, ("a", "b")))             # outside the ticket
    ours = [row for row in rows() if row["action"] == "room_secret"]
    assert [r["path"] for r in ours] == ["a,b", "a,b"]
    assert ours[0]["outcome"] == f"handed (room {ROOM}, connector time, trace {TRACE}, spec {digest})"
    assert ours[1]["outcome"].startswith("refused: no live decision") and f"connector time, trace {TRACE}, spec {digest}" in ours[1]["outcome"]
    assert (ours[0]["actor"], ours[0]["grant"].endswith("hop:rooms")) == ("rooms", True)
    assert not any(v in vault_mod.audit_path().read_text() for v in VALUES.values())


@pytest.mark.parametrize("who, bearer, status", [
    ("agent", FULL, 401), ("agent", "", 401), ("console", FULL, 401), ("edge", "", 401), ("testclient", FULL, 401),
    ("rooms", "", 200),                                                  # control
])
def test_the_route_serves_the_rooms_broker_alone(gateway, stack, vault, who, bearer, status):
    digest = stack(["a"])
    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    reply = post(client(who), body(mint(gateway, digest), digest), **headers)
    assert reply.status_code == status and (VALUES["a"] in reply.text) == (status == 200)
    if status != 200:
        assert vault == [] and gateway.redeems == [], "a refused caller reached the ticket or the vault"


def test_the_broker_opens_no_other_route_even_with_a_bearer(gateway, stack, vault):
    for method, path in [("get", "/v1/providers"), ("get", "/v1/account")]:
        got = getattr(client("rooms"), method)(path, headers={"Authorization": f"Bearer {FULL}"})
        assert got.status_code in (401, 403), path


def test_the_policy_grants_the_broker_this_route_and_nothing_else_and_the_gate_names_the_caller(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(hops.HOP_DIR_ENV, str(tmp_path / "hops"))
    monkeypatch.setenv(hops.TABLE_ENV, str(ROOT / "deploy" / "uids.table"))
    grants = identity.load()
    assert grants.routes("rooms") == ["/v1/rooms/{room}/secrets"]
    for who, path, method, status in [("rooms", "/v1/providers", "get", 403), ("agent", "/v1/rooms/" + ROOM + "/secrets", "post", 401),
                                      ("edge", "/v1/rooms/" + ROOM + "/secrets", "post", 401)]:
        got = getattr(client(who), method)(path, headers={"Authorization": f"Bearer {FULL}"})
        assert got.status_code == status and "service-not-granted" in got.text, (who, path, got.status_code)


@pytest.mark.parametrize("change", [
    {"spec_digest": "short"}, {"trace": ""}, {"trace": None}, {"trace": "a b"}, {"trace": "a\nb"}, {"trace": "t" * 129},
    {"plugin": "Time"}, {"plugin": ""}, {"secret_names": ["A"]}, {"secret_names": [".hidden"]},
    {"secret_names": ["a", "a"]}, {"secret_names": "a"}, {"ticket": ""}, {"secret_names": ["a/b"]},
    {"secret_names": ["s" * 65]}, {"secret_names": [f"s{i}" for i in range(roomsecrets.MAX_NAMES + 1)]},
    {"secret_names": [[]]}, {"secret_names": [{}]}, {"secret_names": [None, "a"]}, {"secret_names": [1]},
])
def test_a_malformed_ask_is_a_400_before_the_gateway_is_asked(gateway, stack, vault, change):
    digest = stack(["a"])
    assert post(client(), {**body("t", digest), **change}).status_code == 400
    assert post(client(), body("t", digest), room="not-a-room").status_code == 400
    assert gateway.redeems == [] and vault == [], "a malformed ask spent a ticket or read the vault"


def test_the_binding_path_is_the_one_the_sentinel_writes():
    digest = "ab" * 32
    assert roomsecrets.binding_path("turn-1", digest, ["oauth-client.google", "gmail"]) == (
        f"turn-1\n{digest}\ngmail\noauth-client.google")
    assert roomsecrets.binding_path("turn-1", digest, []) == f"turn-1\n{digest}"


def test_every_name_an_accepted_spec_may_hold_is_one_the_route_takes():
    for name in ["a", "gmail", "oauth-client.google", "api_key.v2", "x" * 32, "a.b.c-d_e"]:
        assert re.fullmatch(workload_spec.SECRET, name) and roomsecrets.NAME.match(name), name


def test_the_route_is_in_the_scope_table_as_rooms():
    assert ROUTE_SCOPES[("POST", "/v1/rooms/{room}/secrets")] == "rooms"


def test_a_dotted_vault_slug_is_a_secret_name(gateway, stack, vault):
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, "api.key-1", {"value": "dotted-value"})
    digest = stack(["api.key-1"])
    assert post(client(), body(mint(gateway, digest, ("api.key-1",)), digest, ("api.key-1",))).json() == {
        "secrets": {"api.key-1": "dotted-value"}, "tools": TIME_TOOLS}


def test_the_ticket_is_on_the_rooms_own_digest_and_that_is_not_the_specs(gateway, stack, vault, world):  # noqa: F811
    room_digest = stack(["a"])
    spec_digest = world.store.read("time").spec.identity.digest
    assert room_digest != spec_digest
    assert post(client(), body(mint(gateway, room_digest), room_digest)).status_code == 200
    # The ticket minted for the spec's own digest is on a digest the broker never computes: hostd derives a room whose digest
    # is another, and refuses.
    wrong = post(client(), body(mint(gateway, spec_digest, ("a",), "t2"), spec_digest), room="f" * 16)
    assert wrong.status_code == 403 and "not a room" in wrong.text


GOOGLE = ("google",)
READONLY = "https://www.googleapis.com/auth/gmail.readonly"
COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
SEND = "https://www.googleapis.com/auth/gmail.send"
CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"


@pytest.fixture
def google(monkeypatch):
    """Google's token endpoint, stood in for: every refresh answers a new token and keeps what it was asked."""
    asked: list[dict] = []

    def post_form(url, fields, *, opener=None):
        asked.append(dict(fields))
        return {"access_token": f"ya29.minted-{len(asked)}", "expires_in": 3600}

    monkeypatch.setattr(connectors, "_post_form", post_form)
    return asked


def _mint(gateway, digest, room=0, names=GOOGLE):
    return post(client(), body(mint(gateway, digest, names, f"t{room}"), digest, names), room=f"{room:016x}").status_code


def _connected(account="me@example.com"):
    connectors.store_token("google", {"refresh_token": "rt-1", "access_token": "at-not-handed", "scopes": [READONLY, COMPOSE, SEND, CALENDAR],
                                     "account": account, "expires_at": 1.0})


def _shipped(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "oauth-clients.json").write_text(json.dumps({
        "clients": {"google": {"client_id": "shipped-id", "client_secret": "shipped-secret"}}}), encoding="utf-8")
    monkeypatch.setattr(clients, "_config_dir", lambda: tmp_path / "config")


def _tier() -> str:
    row = [r for r in rows() if r["action"] == "room_secret"][-1]["outcome"]
    return row.split("[")[1].split("]")[0]


def test_the_client_hostd_mints_with_is_resolved_for_the_connector_in_hostds_order(gateway, stack, vault, google, monkeypatch, tmp_path):
    google_consents(tmp_path, monkeypatch, "drive")
    digest = stack(list(GOOGLE))
    _connected()
    assert _mint(gateway, digest, 0) == 503 and google == []                  # nothing pasted, set or shipped
    _shipped(tmp_path, monkeypatch)
    assert _mint(gateway, digest, 1) == 200 and google[-1]["client_id"] == "shipped-id"
    assert _tier() == "google: a fresh access token, minted with shipped:google"
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "vendor-id")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "vendor-secret")
    assert _mint(gateway, digest, 2) == 200 and google[-1]["client_id"] == "vendor-id"
    assert _tier() == "google: a fresh access token, minted with env:OPENASSIST_GOOGLE_CLIENT_ID"
    # Another consent's pair is not the token's: drive sorts before google and its client did not mint the token.
    monkeypatch.setenv("OPENASSIST_DRIVE_CLIENT_ID", "drive-id")
    monkeypatch.setenv("OPENASSIST_DRIVE_CLIENT_SECRET", "drive-secret")
    assert _mint(gateway, digest, 3) == 200 and google[-1]["client_id"] == "vendor-id"
    connectors.put_client("google", client_id="pasted-id", client_secret="pasted-secret")
    assert _mint(gateway, digest, 4) == 200 and google[-1]["client_id"] == "pasted-id"
    assert _tier() == "google: a fresh access token, minted with stored"


def test_no_value_the_route_handled_is_in_any_log_line(gateway, stack, vault, google, caplog, monkeypatch, tmp_path):
    caplog.set_level(logging.DEBUG)
    digest = stack(["a", "google"])
    _shipped(tmp_path, monkeypatch)
    _connected()
    names = ("a", "google")
    good = post(client(), body(mint(gateway, digest, names), digest, names))
    assert good.status_code == 200
    post(client(), body(mint(gateway, digest, names, "t2"), digest, names))                  # a replay, refused
    post(client("agent"), body(mint(gateway, digest, names, "t3"), digest, names))           # a caller that is not the broker
    handed = [VALUES["a"], "ya29.minted-1", "me@example.com"]
    kept = ["rt-1", "at-not-handed", "shipped-secret"]                                       # hostd's own, spent but never handed
    assert all(value in good.text for value in handed) and not any(value in good.text for value in kept)
    assert google[0]["refresh_token"] == "rt-1" and google[0]["client_secret"] == "shipped-secret"
    assert not any(value in caplog.text for value in handed + kept), "a value reached a log line"
    assert not any(value in vault_mod.audit_path().read_text() for value in handed + kept)
