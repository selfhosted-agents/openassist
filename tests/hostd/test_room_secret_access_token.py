"""A plugin's room is handed a one-hour access token that hostd minted for it, and nothing that outlives the room.

The rule: hostd mints the token at each room start; the refresh token and the OAuth client
never enter a room. The route is `hostd/routes/roomsecrets.py`; its harness (the gateway stand-in, the accepted
instance, the real encrypted store and the custody trail) is the one `tests/rooms/test_room_secrets_route.py` drives.

WHAT IS A STAND-IN HERE. Google's token endpoint, as `connectors._post_form`: each refresh answers a new token and
records what it was asked. No test reaches Google. Everything else is the product's own.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from core.plugins.connectors import clients
from core.security import vault as vault_mod
from hostd import secrets as secrets_mod
from hostd.routes import connectors
from hostd.secrets import ROOM_SECRET_MOUNT
from hostd.server import create_app
from tests.plugins.store_room import world  # noqa: F401  (the fixture `stack` builds on)
from tests.rooms.test_room_secrets_route import FULL, body, client, gateway, mint, post, rows, stack, vault  # noqa: F401
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous

READONLY = "https://www.googleapis.com/auth/gmail.readonly"
COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
SEND = "https://www.googleapis.com/auth/gmail.send"
CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"
ACCOUNT = "owner@example.test"
REFRESH = "1//refresh-token-that-must-never-reach-a-room"
CACHED = "ya29.cached-token-that-must-not-be-handed"
CLIENT_ID, CLIENT_SECRET = "client-id-that-must-never-reach-a-room", "client-secret-that-must-never-reach-a-room"
NAMES = ("google",)


class Google:
    """The token endpoint: each refresh answers `ya29.minted-<n>` and keeps what it was asked. `refuses` makes it say
    no the way Google does, with the error body `_post_form` puts in the exception."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.refuses = ""

    def __call__(self, url, fields, *, opener=None):
        self.calls.append((url, dict(fields)))
        if self.refuses:
            raise connectors.CredentialError(self.refuses)
        return {"access_token": f"ya29.minted-{len(self.calls)}", "expires_in": 3600}


@pytest.fixture
def google(stack, monkeypatch, tmp_path):  # noqa: F811
    """Google stood in for, and one OAuth client for hostd to refresh with, from the vendor tier of its order."""
    for var in ("OPENASSIST_GOOGLE_CLIENT_ID", "OPENASSIST_GOOGLE_CLIENT_SECRET", "OPENASSIST_GCALENDAR_CLIENT_ID",
                "OPENASSIST_GCALENDAR_CLIENT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(clients, "_config_dir", lambda: tmp_path / "no-shipped-clients")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", CLIENT_SECRET)
    fake = Google()
    monkeypatch.setattr(connectors, "_post_form", fake)
    return fake


def _connect(scopes=(READONLY, COMPOSE, SEND, CALENDAR)) -> None:
    """The owner's Gmail grant: a refresh token, and an access token the cache would still serve for most of an hour."""
    connectors.store_token("google", {"refresh_token": REFRESH, "access_token": CACHED, "expires_at": time.time() + 3000,
                                     "scopes": list(scopes), "account": ACCOUNT, "connected_ms": 1787000000000})


def _ask(c, gateway, digest, room: int, names=NAMES, ticket=None):
    return post(c, body(mint(gateway, digest, names, ticket or f"t{room}"), digest, names), room=f"{room:016x}")


def _outcomes() -> list[str]:
    return [r["outcome"] for r in rows() if r["action"] == "room_secret"]


def _no_value_on_the_trail() -> bool:
    trail = vault_mod.audit_path().read_text()
    return not any(v in trail for v in (REFRESH, CACHED, CLIENT_ID, CLIENT_SECRET, "ya29.minted"))


@attack("rt-43")
def test_a_room_gets_a_fresh_access_token_and_never_the_refresh_token(gateway, stack, vault, google):  # noqa: F811
    digest = stack(list(NAMES))
    _connect()
    c = client()

    first, second = _ask(c, gateway, digest, 1), _ask(c, gateway, digest, 2)

    assert (first.status_code, second.status_code) == (200, 200)
    handed = [json.loads(r.json()["secrets"]["google"]) for r in (first, second)]
    stops = [held.pop("expiry") for held in handed]
    assert handed == [
        {"access_token": f"ya29.minted-{n}", "scopes": [READONLY, COMPOSE, SEND, CALENDAR], "account": ACCOUNT} for n in (1, 2)], (
        "a room start must mint, and the cached token the vault still holds is not what it is handed")
    for stop in stops:      # when the token dies: RFC 3339, UTC to the second and ending in Z, a minute inside the hour
        left = datetime.strptime(stop, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp() - time.time()
        assert 3400 < left <= 3600, stop
    for reply in (first, second):
        assert not any(v in reply.text for v in (REFRESH, CACHED, CLIENT_ID, CLIENT_SECRET)), "a room saw a long-lived value"
    # hostd alone spent the refresh token and the client, once per start, at Google's token endpoint.
    assert [(url, f["grant_type"], f["refresh_token"], f["client_id"], f["client_secret"]) for url, f in google.calls] == [
        (connectors.TOKEN_ENDPOINT, "refresh_token", REFRESH, CLIENT_ID, CLIENT_SECRET)] * 2
    assert [o.split(" (room")[0] for o in _outcomes()] == ["handed [google: a fresh access token, minted with env:OPENASSIST_GOOGLE_CLIENT_ID]"] * 2
    assert _no_value_on_the_trail()


@attack("rt-43")
@pytest.mark.parametrize("names", [
    ("google", "oauth-client.google"), ("oauth-client.google",), ("oauth-client.",), ("oauth-client.anything-at-all",),
])
def test_no_room_is_handed_an_oauth_client(gateway, stack, vault, google, names):  # noqa: F811
    """Whatever the accepted instance names, even an instance accepted before this was refused, and whatever the vault
    holds under the name: a name with the prefix is refused before the ticket is spent or any secret is read."""
    digest = stack(list(names))
    _connect()
    vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, "oauth-client.anything-at-all", {"value": CLIENT_SECRET})
    connectors.put_client("google", client_id=CLIENT_ID, client_secret=CLIENT_SECRET)
    before = list(vault)

    c = client()

    reply = _ask(c, gateway, digest, 1, names)

    assert reply.status_code == 403 and "OAuth client" in reply.text
    assert not any(v in reply.text for v in (CLIENT_ID, CLIENT_SECRET, REFRESH, "ya29")), "the refusal carried a value"
    assert gateway.redeems == [] and vault == before and google.calls == [], (
        "a refused name spent the ticket, read the vault or reached Google")
    assert _outcomes()[-1].startswith("refused: a room is never handed an OAuth client")
    assert _no_value_on_the_trail()
    # Control: the same room asking for the connector alone is started, and what it gets holds no client.
    ok = _ask(c, gateway, stack(["google"]), 2)
    assert ok.status_code == 200 and CLIENT_SECRET not in ok.text and CLIENT_ID not in ok.text
    assert set(json.loads(ok.json()["secrets"]["google"])) == {"access_token", "scopes", "account", "expiry"}


def test_a_grant_below_the_floor_is_refused_with_a_reconnect_sentence(gateway, stack, vault, google):  # noqa: F811
    digest = stack(list(NAMES))
    _connect(scopes=(COMPOSE,))
    c = client()

    short = _ask(c, gateway, digest, 1)

    assert short.status_code == 409
    said = short.json()["detail"]["error"]
    assert said.startswith("Reconnect google") and "`gmail.readonly`" in said and "gmail.compose" not in said
    assert not any(v in short.text for v in (REFRESH, CACHED, "ya29.minted")) and google.calls == [], (
        "a grant that cannot serve the connector was refreshed or handed anyway")
    assert _outcomes()[-1].startswith("refused: Reconnect google") and _no_value_on_the_trail()
    # Control: the owner reconnects with both scopes, and the same room starts; the refusal took nothing from it.
    _connect()
    assert _ask(c, gateway, digest, 1, ticket="t-after").status_code == 200


def test_a_grant_google_has_retired_says_reconnect_and_a_google_that_is_down_says_so(gateway, stack, vault, google):  # noqa: F811
    digest = stack(list(NAMES))
    _connect()
    c = client()
    google.refuses = f'{connectors.TOKEN_ENDPOINT} answered 400: {{"error": "invalid_grant"}}'
    retired = _ask(c, gateway, digest, 1)
    google.refuses = f"could not reach {connectors.TOKEN_ENDPOINT}: timed out"
    down = _ask(c, gateway, digest, 2)
    assert (retired.status_code, down.status_code) == (409, 502)
    assert retired.json()["detail"]["error"].startswith("Reconnect google") and "no longer honours" in retired.text
    assert "could not mint" in down.json()["detail"]["error"] and "reconnect" not in down.text.lower()
    assert not any(v in retired.text + down.text for v in (REFRESH, CACHED, CLIENT_SECRET, "invalid_grant", "timed out"))
    google.refuses = ""
    assert _ask(c, gateway, digest, 1, ticket="t-again").status_code == 200       # nothing was consumed


def test_a_hostd_with_no_oauth_client_cannot_mint_and_says_where_to_set_one_up(gateway, stack, vault, google, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPENASSIST_GOOGLE_CLIENT_ID")
    digest = stack(list(NAMES))
    _connect()
    reply = _ask(client(), gateway, digest, 1)
    assert reply.status_code == 503 and "OAuth client" in reply.text and google.calls == []
    assert not any(v in reply.text for v in (REFRESH, CACHED))


def test_a_connector_nobody_connected_is_not_held(gateway, stack, vault, google):  # noqa: F811
    reply = _ask(client(), gateway, stack(list(NAMES)), 1)
    assert reply.status_code == 404 and google.calls == []


def _failing_client() -> TestClient:
    """The route as a caller sees an unforeseen failure: a 500, not an exception in the test."""
    return TestClient(create_app(token=FULL), client=("rooms", 50000), raise_server_exceptions=False)


@pytest.mark.parametrize("failure, status", [
    (secrets_mod.VaultUnavailable("the vault failed to read the google OAuth client"), 503),
    (RuntimeError("the vault would not open"), 500),
])
def test_a_vault_failure_still_writes_its_refusal_row(gateway, stack, vault, google, monkeypatch, failure, status):  # noqa: F811
    """A failure that is not an HTTPException used to leave no row at all, and a pair taken for two hours."""
    digest = stack(list(NAMES))
    _connect()
    c = _failing_client()
    real = connectors.read_token

    def broken(slug):
        raise failure

    monkeypatch.setattr(connectors, "read_token", broken)
    failed = _ask(c, gateway, digest, 1)
    assert failed.status_code == status and not any(v in failed.text for v in (REFRESH, CACHED, "vault would not open"))

    (row,) = [r for r in rows() if r["action"] == "room_secret"]
    assert row["path"] == "google" and row["outcome"].startswith(
        f"refused: the read of a secret failed ({type(failure).__name__}) (room {1:016x}, connector time")
    assert "handed" not in row["outcome"] and _no_value_on_the_trail()
    # Control: the vault comes back and the same room asks again; the failure did not hold the pair for its hours.
    monkeypatch.setattr(connectors, "read_token", real)
    assert _ask(c, gateway, digest, 1, ticket="t-again").status_code == 200


def test_a_row_the_log_refuses_after_the_reads_fails_closed_and_the_pair_stays_taken(gateway, stack, vault, google, monkeypatch):  # noqa: F811
    """The value was read and the custody log would not record that it left, so it does not leave. The pair stays
    taken for `HANDED_TTL_S`: a room that asks again is refused until the ledger forgets it, and that is the point."""
    digest = stack(list(NAMES))
    _connect()
    real = vault_mod.audit

    def refusing(action, mount, path, *, outcome="ok", **kw):
        if action == "room_secret" and outcome.startswith("handed"):
            raise vault_mod.VaultAuditUnavailable("the custody log would not take a row")
        return real(action, mount, path, outcome=outcome, **kw)

    monkeypatch.setattr(vault_mod, "audit", refusing)
    c = _failing_client()
    lost = _ask(c, gateway, digest, 1)
    assert lost.status_code == 503 and "ya29" not in lost.text
    again = _ask(c, gateway, digest, 1, ticket="t-again")
    assert again.status_code == 409 and "ya29" not in again.text
    assert _ask(c, gateway, digest, 2).status_code == 503, "another room is another pair, and the log is still refusing"
