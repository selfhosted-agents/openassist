"""`PUT /v1/vault/{kind}/{name}` replaces what the vault holds under a name and `DELETE` forgets it.

The owner's two verbs on a typed secret (and on a model key, which the providers routes also reach). Driven through a real in-process
hostd, as `test_hostd_vault_write.py` is, so the route, the encrypted store and the custody trail are the product's own. Each refusal
has its control: the same request, differently placed, is taken. Synthetic values throughout.

What holds here: a replace is the new value and only the new value; a delete leaves the name revoked, not unknown, and a second delete
or one for a name never held is not an error; a name a room could never be handed, a kind with no free-form reader and a value no file
can hold are refused with nothing stored; a log that will not take the row stops the verb with the entry as it was; and only the
console's full bearer opens either, from the console's hop and from no other.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from core.security.admission import PROVIDER_MOUNT
from hostd import server
from hostd.routes import forward
from hostd.secrets import BOX_SECRET_MOUNT, ROOM_SECRET_MOUNT
from tests.hostd.test_vault_identity import FULL, REFUSED, as_service, behind_the_hop_gate  # noqa: F401 - fixture
from tests.security.attacks import attack

TOKEN = "vault-replace-test-token-not-a-real-secret"
ENGINE_TOKEN = "vault-replace-test-engine-token-not-a-real-secret"
FIRST = "first-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-0123456789"
SECOND = "second-VALUE-THAT-MUST-NEVER-LEAVE-the-vault-9876543210"
NAME = "widgets-token"

pytestmark = pytest.mark.anonymous


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN), raise_server_exceptions=False)
    vault.named("", "", "")


def auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def put(client, kind: str, name: str, value=FIRST, *, headers: dict | None = None):
    return client.put(f"/v1/vault/{kind}/{name}", headers=auth() if headers is None else headers, json={"value": value})


def forget(client, kind: str, name: str, *, headers: dict | None = None):
    return client.delete(f"/v1/vault/{kind}/{name}", headers=auth() if headers is None else headers)


def typed() -> dict | None:
    return vault.LocalEncryptedStore().get(ROOM_SECRET_MOUNT, NAME)


def listed(client) -> dict:
    return {e["id"]: e for e in client.get("/v1/vault", headers=auth()).json()["entries"]}


# ------------------------------------------------------------------------------------------------------ replace ----

def test_a_replace_is_the_new_value_and_only_the_new_value_and_answers_that_it_is_held(client):
    first = put(client, "secret", NAME, FIRST)
    second = put(client, "secret", NAME, f"  {SECOND}\n")

    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json() == {"id": f"secret:{NAME}", "kind": "secret", "service": NAME, "held": True, "version": 1}
    assert second.json()["version"] == 2 and second.json()["held"] is True
    assert typed() == {"value": SECOND}, "the old value is gone and the new one is held as typed, less the whitespace round it"
    entry = listed(client)[f"secret:{NAME}"]
    assert (entry["state"], entry["version"], entry["scoped_to"]) == ("held", 2, [f"room:{NAME}"])
    assert vault.LocalEncryptedStore().list(BOX_SECRET_MOUNT) == (), "a typed secret is a room's, not a box's"
    assert FIRST not in first.text + second.text and SECOND not in first.text + second.text


def test_a_model_key_is_replaced_where_the_forwarder_reads_it(client):
    assert put(client, "api_key", "custom", FIRST).status_code == 200
    assert put(client, "api_key", "custom", SECOND).json() == {
        "id": "api_key:custom", "kind": "api_key", "service": "custom", "held": True, "version": 2}

    assert forward._key_for("custom") == SECOND
    assert vault.LocalEncryptedStore().get(PROVIDER_MOUNT, "custom") == {"key": SECOND}


@pytest.mark.parametrize("body", [{}, {"value": ""}, {"value": "  \n"}, {"value": 7}, {"value": None}, {"value": ["a"]},
                                  {"value": "a\x00b"}, {"value": "x" * 16385}, {"secret": FIRST}, []])
def test_a_value_no_file_can_hold_is_refused_and_nothing_is_stored(client, body):
    refused = client.put(f"/v1/vault/secret/{NAME}", headers=auth(), json=body)

    assert refused.status_code == 400, refused.text
    assert typed() is None and FIRST not in refused.text
    assert put(client, "secret", NAME, "x" * 16384).status_code == 200, "control: the limit itself is taken"


def test_a_value_that_is_not_text_a_file_can_hold_is_refused_and_nothing_is_stored(client):
    """A lone surrogate is valid JSON and not valid UTF-8, so the broker could not write it as a file."""
    refused = client.put(f"/v1/vault/secret/{NAME}", headers={**auth(), "Content-Type": "application/json"},
                         content=b'{"value": "a\\udc80b"}')

    assert refused.status_code == 400, refused.text
    assert typed() is None


@pytest.mark.parametrize("name", ["Widgets", "9lives", "has space", "a" * 65, "oauth-client.google", "oauth-client.", "google",
                                  "x%0A", ".hidden", "-dash"])
def test_a_name_a_room_could_never_be_handed_is_refused_and_nothing_is_stored(client, name):
    refused = put(client, "secret", name)

    assert refused.status_code == 400, (name, refused.text)
    assert vault.LocalEncryptedStore().list(ROOM_SECRET_MOUNT) == () and FIRST not in refused.text
    assert put(client, "secret", "a" * 64).status_code == 200, "control: the grammar's own limit is taken"


@pytest.mark.parametrize("kind, door", [("oauth_token", "sign in"), ("password", "Settings"), ("nonsense", "use api_key or secret")])
def test_a_kind_with_no_free_form_reader_is_refused_naming_its_door_for_both_verbs(client, kind, door):
    for refused in (client.put(f"/v1/vault/{kind}/{NAME}", headers=auth(), json={"value": FIRST}),
                    client.delete(f"/v1/vault/{kind}/{NAME}", headers=auth())):
        assert refused.status_code == 400 and door in refused.json()["detail"], refused.text
    assert vault.LocalEncryptedStore().list(ROOM_SECRET_MOUNT) == vault.LocalEncryptedStore().list(PROVIDER_MOUNT) == ()


def test_a_box_credential_an_earlier_lane_stored_can_be_forgotten_and_never_written(client):
    """The list still shows what an earlier lane left in the box mount; forgetting is the one verb it takes."""
    vault.LocalEncryptedStore().put(BOX_SECRET_MOUNT, NAME, {"value": FIRST})

    refused = client.put(f"/v1/vault/box_credential/{NAME}", headers=auth(), json={"value": SECOND})
    assert refused.status_code == 400 and "use api_key or secret" in refused.json()["detail"]
    assert vault.LocalEncryptedStore().get(BOX_SECRET_MOUNT, NAME) == {"value": FIRST}, "control: the refused write changed nothing"

    gone = forget(client, "box_credential", NAME)
    assert gone.status_code == 200 and gone.json()["forgotten"] is True and FIRST not in gone.text
    assert vault.LocalEncryptedStore().status(BOX_SECRET_MOUNT, NAME)["present"] is False


# ------------------------------------------------------------------------------------------------------- forget ----

def test_a_delete_forgets_it_and_leaves_the_name_revoked_and_a_replace_holds_it_again(client):
    put(client, "secret", NAME)
    gone = forget(client, "secret", NAME)

    assert gone.status_code == 200 and gone.json() == {
        "id": f"secret:{NAME}", "kind": "secret", "service": NAME, "held": False, "forgotten": True}
    assert typed() is None
    assert vault.LocalEncryptedStore().status(ROOM_SECRET_MOUNT, NAME)["present"] is False
    assert listed(client)[f"secret:{NAME}"]["state"] == "revoked", "forgotten is not the same fact as never held"
    again = put(client, "secret", NAME, SECOND)
    assert again.json()["held"] is True and again.json()["version"] == 2 and typed() == {"value": SECOND}


def test_forgetting_twice_or_forgetting_what_was_never_held_is_said_and_is_not_a_failure(client):
    put(client, "secret", NAME)
    forget(client, "secret", NAME)

    for name in (NAME, "never-typed"):
        again = forget(client, "secret", name)
        assert again.status_code == 200, again.text
        assert again.json() == {"id": f"secret:{name}", "kind": "secret", "service": name, "held": False, "forgotten": False}


def test_a_model_key_is_forgotten_where_the_forwarder_reads_it(client):
    put(client, "api_key", "custom")

    assert forget(client, "api_key", "custom").json()["forgotten"] is True
    assert forward._key_for("custom") is None
    assert vault.LocalEncryptedStore().get(PROVIDER_MOUNT, "custom") is None


def test_a_name_that_climbs_out_of_the_store_is_refused_by_both_verbs(client):
    for path in ("/v1/vault/secret/..%2Faccount", "/v1/vault/secret/%2e%2e", "/v1/vault/secret/a%2Fb"):
        for refused in (client.put(path, headers=auth(), json={"value": FIRST}), client.delete(path, headers=auth())):
            assert refused.status_code in (400, 404), (path, refused.status_code)
    assert vault.mounts() == ()


# -------------------------------------------------------------------------------- the value goes nowhere else ----

def test_neither_value_is_in_any_answer_log_line_audit_row_or_error_body(client, tmp_path, caplog):
    caplog.set_level("DEBUG")
    bodies = [put(client, "secret", NAME, FIRST), put(client, "secret", NAME, SECOND), put(client, "secret", "Bad Name", FIRST),
              put(client, "password", "owner", FIRST), put(client, "secret", NAME, ""), forget(client, "secret", NAME),
              client.get("/v1/vault", headers=auth()), client.get("/v1/vault/audit?limit=50", headers=auth())]

    assert not any(value in b.text for b in bodies for value in (FIRST, SECOND))
    assert FIRST not in caplog.text and SECOND not in caplog.text
    trail = vault_audit.audit_path().read_text()
    assert "put" in trail and "delete" in trail and FIRST not in trail and SECOND not in trail
    assert not any(value.encode() in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() for value in (FIRST, SECOND)), (
        "a value is in a file under the data directory, sealed or not")


# --------------------------------------------------------------------------------------- the log is the gate ----

def test_a_log_that_will_not_write_stops_both_verbs_and_the_entry_is_as_it_was(client, monkeypatch):
    put(client, "secret", NAME, FIRST)
    with monkeypatch.context() as broken:
        broken.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
        replaced, forgotten = put(client, "secret", NAME, SECOND), forget(client, "secret", NAME)

    assert (replaced.status_code, replaced.json()) == (503, {"detail": "vault-audit-unavailable"})
    assert (forgotten.status_code, forgotten.json()) == (503, {"detail": "vault-audit-unavailable"})
    assert typed() == {"value": FIRST}, "a refused row left the new value, or the forgetting, on disk"
    assert vault.LocalEncryptedStore().status(ROOM_SECRET_MOUNT, NAME)["version"] == 1
    assert forget(client, "secret", NAME).json()["forgotten"] is True, "control: with the log back the delete is taken"


# ------------------------------------------------------------------------------- only the console's full bearer ----

@attack("idn-06")
def test_only_the_full_bearer_may_replace_or_forget_and_a_turn_capability_does_not_satisfy_it(client, monkeypatch):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_k: (True, "t-12345678", "svc:console"))
    put(client, "secret", NAME, FIRST)

    for verb in (lambda h: put(client, "secret", NAME, SECOND, headers=h), lambda h: forget(client, "secret", NAME, headers=h)):
        assert verb({}).status_code == 401
        assert verb(auth("wrong")).status_code == 401
        assert verb(auth(ENGINE_TOKEN)).status_code == 403
        assert verb(auth("a-live-turn-capability")).status_code == 401, "a turn's capability must not satisfy a `full` route"
    assert typed() == {"value": FIRST}, "a refused call changed the vault"
    assert server.ROUTE_SCOPES[("PUT", "/v1/vault/{kind}/{name}")] == server.ROUTE_SCOPES[("DELETE", "/v1/vault/{kind}/{name}")] == "full"
    assert put(client, "secret", NAME, SECOND).status_code == 200, "control: the full bearer"


@attack("idn-06")
@pytest.mark.parametrize("caller", ["agent", "rooms", "edge", "runner", "127.0.0.1", "172.18.0.5"])
def test_no_caller_but_the_console_reaches_either_verb_even_with_the_full_bearer(behind_the_hop_gate, caller):   # noqa: F811
    bearer = auth(FULL)
    console = as_service("console")
    assert console.put(f"/v1/vault/secret/{NAME}", headers=bearer, json={"value": FIRST}).status_code == 200, "control: the console is granted"
    refused = [as_service(caller).put(f"/v1/vault/secret/{NAME}", headers=bearer, json={"value": SECOND}),
               as_service(caller).delete(f"/v1/vault/secret/{NAME}", headers=bearer)]

    for got in refused:
        assert got.status_code in (401, 403) and (REFUSED in got.text or "unnamed peer" in got.text), (caller, got.status_code, got.text)
    assert typed() == {"value": FIRST}, "a caller outside the grants changed what the vault holds"
    assert console.delete(f"/v1/vault/secret/{NAME}", headers=bearer).json()["forgotten"] is True, "control: the console may forget"

