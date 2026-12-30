"""The `google` consent: what the owner agrees to for the Google Workspace plugin, and how it is withdrawn."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.plugins.connectors import clients
from core.plugins.connectors import manifest as consent
from hostd import server as hostd_server
from hostd.routes import connectors
from hostd.server import create_app
from tests.doubles import google_consents

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "config" / "connectors"
API = "https://www.googleapis.com/auth/"
THE_FOUR = [API + "gmail.readonly", API + "gmail.compose", API + "gmail.send", API + "calendar.readonly"]
TOKEN = "test-bearer"


def google() -> dict:
    return json.loads((CONFIG / "google.json").read_text(encoding="utf-8"))


def test_the_consent_asks_for_gmail_readonly_compose_and_send_and_calendar_readonly_and_nothing_wider():
    raw = google()
    assert raw["scopes"] == THE_FOUR, "the consent is these four, in this order, and nothing wider: the connector's send tool fails without `gmail.send`"
    assert raw["scopes_verbatim"] is True


def test_the_floor_is_a_scope_of_the_card_and_says_what_a_grant_may_be_short_of():
    """Google's screen lets the owner untick scopes; `required` is what a grant must still hold to be kept (`connectors.required_scopes`), and each of it is asked for."""
    raw = google()
    assert raw["required"] == [THE_FOUR[0]] and set(raw["required"]) <= set(raw["scopes"])
    assert "untick" in raw["required_means"] and "tools that need a scope it lacks are off" in raw["required_means"]
    assert connectors.required_scopes("google") == tuple(raw["required"])


def _levels_of(tmp_path, monkeypatch, **fields):
    """The levels `consent_levels` reads from a manifest of a card of a, b and c with `fields` (a `required` and some `levels`) written beside them."""
    (tmp_path / "vendor.json").write_text(json.dumps({"scopes": ["a", "b", "c"], **fields}), encoding="utf-8")
    monkeypatch.setattr(consent, "manifest_dir", lambda: tmp_path)
    return [level["id"] for level in consent.consent_levels("vendor")]


def _level(name: str, *scopes: str) -> dict:
    return {"id": name, "name": name.title(), "means": f"{name} means", "scopes": list(scopes)}


def test_a_level_that_lacks_a_required_scope_is_dropped_when_the_manifest_is_read_and_not_left_for_hostd_to_refuse(tmp_path, monkeypatch):
    """hostd refuses a part of the card that leaves the floor out (`connectors.part_of_card`, `bad_scopes`); a level like that is not offered, so the owner is never handed a choice that cannot be signed in."""
    levels = [_level("low", "b"), _level("read", "a", "b"), _level("all", "a", "b", "c")]
    assert _levels_of(tmp_path, monkeypatch, required=["a"], levels=levels) == ["read", "all"]


def test_the_floor_is_read_as_hostd_reads_it(tmp_path, monkeypatch):
    """No `required`, or one that names nothing on the card, makes the whole card the floor, so only the whole card is a level."""
    levels = [_level("part", "a", "b"), _level("all", "a", "b", "c")]
    assert _levels_of(tmp_path, monkeypatch, levels=levels) == ["all"]
    assert _levels_of(tmp_path, monkeypatch, required=["z"], levels=levels) == ["all"]
    assert _levels_of(tmp_path, monkeypatch, required=["z", "a"], levels=levels) == ["part", "all"], "a required scope the card does not ask for is not part of the floor"
    assert _levels_of(tmp_path, monkeypatch, required="a", levels=levels) == ["all"], "a floor that is not a list is no floor"


def test_the_floor_is_what_consent_floor_says_and_the_levels_are_cut_from(tmp_path, monkeypatch):
    (tmp_path / "vendor.json").write_text(json.dumps({"scopes": ["a", "b", "c"], "required": ["a", "z"]}), encoding="utf-8")
    monkeypatch.setattr(consent, "manifest_dir", lambda: tmp_path)
    assert consent.consent_floor("vendor") == ("a",), "a required scope the card does not ask for is not part of it"
    (tmp_path / "vendor.json").write_text(json.dumps({"scopes": ["a", "b", "c"]}), encoding="utf-8")
    assert consent.consent_floor("vendor") == ("a", "b", "c"), "no floor named: the whole card"
    assert consent.consent_floor("no-such-consent") == ()


def test_the_levels_are_parts_of_the_card_that_hold_the_floor_and_each_holds_the_one_before():
    """The picker before Google's screen offers these and no others: a level that asked for a scope off the card, or under the floor, would be a consent the card never showed."""
    raw = google()
    levels = raw["levels"]
    assert [level["id"] for level in levels] == ["read", "drafts", "send"]
    assert levels[-1]["scopes"] == raw["scopes"], "the top level is the whole card"
    for before, level in itertools.pairwise(levels):
        assert set(before["scopes"]) < set(level["scopes"])
    for level in levels:
        assert set(level["scopes"]) <= set(raw["scopes"]) and set(raw["required"]) <= set(level["scopes"])
        assert level["name"] and level["means"]
    assert consent.consent_levels("google") == tuple(levels)
    assert consent.consent_levels("no-such-consent") == ()


def test_the_card_text_says_compose_can_send_and_that_the_plugins_approval_not_the_scope_decides_it():
    """The owner agrees to what the token can do, not to a smaller promise: `gmail.compose` sends through Google's API."""
    raw = google()
    means = raw["scope_means"]
    assert "drafts" in means and "send" in means and "Google's API" in means
    assert "per tool" in means and "does not decide" in means, "the card must say what does decide whether a send waits"
    assert "It cannot send" not in means
    widening = "\n".join(raw["widening_triggers"])
    for wider in ("`gmail.compose`", "`gmail.send`", "`gmail.modify`", "`calendar`"):
        assert wider in widening, f"{wider} is not named among what needs a new consent"
    assert "new consent" in widening


def test_the_card_text_keeps_the_refresh_token_and_the_client_out_of_the_room():
    custody = "\n".join(google()["custody"])
    assert "refresh token" in custody and "hostd" in custody and "an hour" in custody
    assert "never enter a room" in custody and "OAuth client" in custody and "fails closed" in custody


def test_every_field_a_consent_card_renders_is_present():
    raw = google()
    for field in ("vendor", "name", "tier", "scopes", "scope_means", "egress_hosts", "custody", "widening_triggers", "disconnect",
                  "api_host"):
        assert raw.get(field) not in (None, "", []), f"google.json says nothing in {field}"
    assert raw["api_host"] in raw["egress_hosts"]


def test_every_host_it_reaches_is_on_the_machines_allowlist_and_none_on_the_send_list():
    policy = json.loads((REPO / "config" / "policy.json").read_text(encoding="utf-8"))
    for host in google()["egress_hosts"]:
        assert host in policy["egress_allowlist"], f"{host} is not on the machine's allowlist"
        assert host not in policy["model_provider_hosts"], f"{host} is on the send list"


def test_hostd_asks_google_for_the_scopes_the_card_shows_and_reads_the_account_from_the_host_it_names(monkeypatch):
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("OPENASSIST_GOOGLE_CLIENT_SECRET", "sec")
    assert tuple(hostd_server._oauth_client("google")["scopes"]) == tuple(google()["scopes"])
    assert connectors.API_HOSTS["google"] == f"https://{google()['api_host']}"
    assert "google" in connectors.ACCOUNT_PROBE, "the connector's credentials file is named by the account, which is probed on connect"


def test_it_is_the_one_consent_and_syncs_nothing():
    """No sync job, note origin or corpus card is made for it: the manifest carries no field of a sync."""
    assert [m.slug for m in consent.load_all()] == ["google"]
    assert consent.load("google").name == "Google Workspace"
    assert not {"syncs", "landing_namespace", "cadence", "cloud"} & set(google())


def test_it_is_a_consent_hostd_can_mint_a_room_token_from():
    assert consent.connector_name("google") == "Google Workspace", "a secret named google is a consent, so it is minted and not read as typed"
    assert clients.vendor_of("google") == "Google"
    assert connectors.asked_scopes("google") == tuple(google()["scopes"])


def test_the_consents_share_one_oauth_client_and_name_one_another(tmp_path, monkeypatch):
    google_consents(tmp_path, monkeypatch, "google-drive", "google-photos")
    assert clients.env_names("google")[-1] == clients.env_names("google-drive")[-1] == clients.env_names("google-photos")[-1]
    assert [s for s, _ in clients.siblings_of("google")] == ["google-drive", "google-photos"]
    assert [s for s, _ in clients.siblings_of("google-drive")] == ["google-photos", "google"], "sorted by file name"


def test_the_shipped_consent_has_no_sibling():
    assert clients.siblings_of("google") == ()


class Wire:
    """Google's endpoints: what was revoked is what it was asked, and `fails` makes the revoke fail as a dead network does."""

    def __init__(self) -> None:
        self.revoked: list[str] = []
        self.fails = False

    def __call__(self, url, fields, *, opener=None):
        if url == connectors.REVOKE_ENDPOINT:
            if self.fails:
                raise connectors.CredentialError("could not reach the endpoint")
            self.revoked.append(fields["token"])
        return {}


@pytest.fixture
def wire(tmp_path, monkeypatch) -> Wire:
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    google_consents(tmp_path, monkeypatch, "google-drive", "google-photos")
    fake = Wire()
    monkeypatch.setattr(connectors, "_post_form", fake)
    return fake


def connect(*slugs: str) -> None:
    for slug in slugs:
        connectors.store_token(slug, {"refresh_token": f"1//refresh-of-{slug}", "scopes": THE_FOUR, "account": "owner@example.test",
                                      "connected_ms": 1787000000000})


def held(slug: str) -> bool:
    return connectors.read_token(slug) is not None


def test_a_grant_is_revoked_when_the_consent_withdrawn_is_the_only_one(wire):
    connect("google")

    assert connectors.withdraw("google") == (True, ())

    assert wire.revoked == ["1//refresh-of-google"] and not held("google")


def test_a_grant_another_consent_still_holds_is_not_revoked_and_that_consent_keeps_working(wire):
    connect("google", "google-drive")

    assert connectors.withdraw("google") == (False, ("google-drive",))

    assert wire.revoked == [], "Google was told to forget a grant Drive still signs in with"
    assert not held("google") and held("google-drive"), "the credential withdrawn is gone and the other is untouched"
    # The last one out revokes it, with the token it holds.
    assert connectors.withdraw("google-drive") == (True, ())
    assert wire.revoked == ["1//refresh-of-google-drive"] and not held("google-drive")


@pytest.mark.parametrize("order", list(itertools.permutations(["google", "google-drive", "google-photos"])), ids="-".join)
def test_three_consents_withdrawn_in_any_order_revoke_exactly_once_and_at_the_last(wire, order):
    connect("google", "google-drive", "google-photos")

    revoked_by = [slug for slug in order if connectors.withdraw(slug)[0]]

    assert revoked_by == [order[-1]], f"the grant was revoked by {revoked_by}, not by the last of {order}"
    assert wire.revoked == [f"1//refresh-of-{order[-1]}"]
    assert not any(held(slug) for slug in order)


def test_a_sibling_that_holds_nothing_does_not_hold_the_grant(wire):
    connect("google")      # the other consents are set up in the build and connected by nobody

    assert connectors.withdraw("google") == (True, ())


def test_a_revoke_that_fails_for_the_last_consent_still_forgets_the_credential(wire):
    connect("google")
    wire.fails = True

    assert connectors.withdraw("google") == (False, ())

    assert not held("google"), "a credential nobody could revoke is one to stop holding"


@pytest.fixture
def hostd():
    with TestClient(create_app(token=TOKEN)) as c:
        yield c


def test_the_disconnect_route_withdraws_without_a_409_when_asked_to_only_revoke_the_last(wire, hostd):
    connect("google", "google-drive")
    auth = {"Authorization": f"Bearer {TOKEN}"}

    kept = hostd.post("/v1/connect/google/disconnect?only_if_last=true", headers=auth)

    assert (kept.status_code, kept.json()) == (200, {"slug": "google", "revoked_upstream": False, "kept_for": ["google-drive"]})
    assert wire.revoked == []
    last = hostd.post("/v1/connect/google-drive/disconnect?only_if_last=true", headers=auth)
    assert last.json() == {"slug": "google-drive", "revoked_upstream": True, "kept_for": []} and wire.revoked == ["1//refresh-of-google-drive"]


def test_the_plain_disconnect_asks_first_and_names_only_the_consents_that_hold_a_credential(wire, hostd):
    """A plain disconnect revokes the whole grant after the owner acknowledges."""
    auth = {"Authorization": f"Bearer {TOKEN}"}
    connect("google")
    alone = hostd.post("/v1/connect/google/disconnect", headers=auth)
    assert alone.status_code == 200 and wire.revoked == ["1//refresh-of-google"], "nothing else holds the grant, so there is nothing to ask"

    connect("google", "google-drive")
    named = hostd.post("/v1/connect/google/disconnect", headers=auth)
    assert named.status_code == 409
    assert [s["slug"] for s in named.json()["detail"]["siblings"]] == ["google-drive"]
    assert "Google-Drive" in named.json()["detail"]["says"] and wire.revoked == ["1//refresh-of-google"], "nothing more is revoked before it is acknowledged"


def test_disconnecting_one_consent_names_the_other_before_it_kills_it(wire):
    """Google revokes the GRANT, not one token of it: one client id, one consent, one thing to withdraw."""
    connect("google", "google-drive")

    with pytest.raises(connectors.SharedGrant) as caught:
        connectors.revoke("google")

    assert [slug for slug, _name in caught.value.siblings] == ["google-drive"]
    assert "Google-Drive" in str(caught.value)


def test_an_unacknowledged_disconnect_revokes_nothing_at_all(wire):
    """The refusal is BEFORE the upstream call, not beside it."""
    connect("google", "google-drive")

    with pytest.raises(connectors.SharedGrant):
        connectors.revoke("google")
    assert wire.revoked == [] and held("google") and held("google-drive"), "an unacknowledged disconnect touched the credential"

    assert connectors.revoke("google", acknowledge=True) is True
    assert wire.revoked == ["1//refresh-of-google"] and not held("google"), "acknowledged, it revokes upstream and then forgets locally"


def test_a_consent_nobody_else_shares_a_client_with_needs_no_acknowledgement(wire):
    """The guard must not become a prompt on every disconnect: a consent whose siblings hold nothing, or that has none, goes at once."""
    connect("google")      # google-drive and google-photos are set up in the build and connected by nobody

    assert connectors.revoke("google") is True and wire.revoked == ["1//refresh-of-google"]


def connect_as(slug: str, account: str | None) -> None:
    connectors.store_token(slug, {"refresh_token": f"1//refresh-of-{slug}", "scopes": THE_FOUR, "connected_ms": 1787000000000,
                                  **({"account": account} if account else {})})


def test_a_consent_on_another_google_account_does_not_keep_this_accounts_grant(wire):
    """Google revokes the grant of one account to one client."""
    connect_as("google", "owner@example.test")
    connect_as("google-drive", "someone-else@example.test")

    assert connectors.withdraw("google") == (True, ())

    assert wire.revoked == ["1//refresh-of-google"] and held("google-drive")


@pytest.mark.parametrize(("mine", "theirs"), [("owner@example.test", None), (None, "owner@example.test"), (None, None), ("OWNER@example.test", "owner@example.test")])
def test_a_consent_whose_account_is_not_known_to_differ_is_assumed_to_hold_the_same_grant(wire, mine, theirs):
    connect_as("google", mine)
    connect_as("google-drive", theirs)

    assert connectors.withdraw("google") == (False, ("google-drive",)) and wire.revoked == []


def test_the_withdrawal_read_says_what_a_withdrawal_would_do_and_does_nothing(wire, hostd):
    auth = {"Authorization": f"Bearer {TOKEN}"}
    connect("google", "google-drive")
    shared = hostd.get("/v1/connect/google/withdrawal", headers=auth)
    assert (shared.status_code, shared.json()) == (200, {"slug": "google", "connected": True, "would_revoke_upstream": False,
                                                          "kept_for": ["google-drive"]})
    assert held("google") and held("google-drive") and wire.revoked == []

    connectors.forget_token("google-drive")
    alone = hostd.get("/v1/connect/google/withdrawal", headers=auth)
    assert alone.json() == {"slug": "google", "connected": True, "would_revoke_upstream": True, "kept_for": []}
    nothing = hostd.get("/v1/connect/google-drive/withdrawal", headers=auth)
    assert nothing.json() == {"slug": "google-drive", "connected": False, "would_revoke_upstream": False, "kept_for": ["google"]}
    assert held("google") and wire.revoked == []


def test_the_withdrawal_read_is_the_owners_alone_and_a_read(hostd):
    """A GET that the room's or the agent's turn bearer cannot reach (scope `full`, like the disconnect it describes), and one that has no verb to mistake."""
    assert hostd.get("/v1/connect/google/withdrawal").status_code == 401
    assert hostd_server.ROUTE_SCOPES[("GET", "/v1/connect/{slug}/withdrawal")] == "full"
    assert ("POST", "/v1/connect/{slug}/withdrawal") not in hostd_server.ROUTE_SCOPES


def test_the_disconnect_route_has_no_dry_run_mode_so_a_read_cannot_become_a_withdrawal_by_a_dropped_flag(wire, hostd):
    """The first reading of what a removal would do rode this route as `?dry_run=true`."""
    auth = {"Authorization": f"Bearer {TOKEN}"}
    route = next(r for r in hostd.app.routes if getattr(r, "path", "") == "/v1/connect/{slug}/disconnect")
    assert {f.name for f in route.dependant.query_params} == {"acknowledge", "only_if_last"}, "the route takes a flag it should not"
    connect("google")

    done = hostd.post("/v1/connect/google/disconnect?only_if_last=true&dry_run=true", headers=auth)

    assert done.status_code == 200 and done.json()["revoked_upstream"] is True
    assert not held("google") and wire.revoked == ["1//refresh-of-google"]
