"""The console's doors to hostd for a plugin's `oauth` secrets: `held` for the card."""

from __future__ import annotations

import json
import re
from urllib.parse import urlencode

import pytest

from core.clients import hostd
from core.plugins.adapters.hostd import NO_CLIENT_SAYS, HostdConnect, HostdGrants, HostdVault
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.ports import Consent, Grant, Unavailable, VaultUnavailable
from tests.security.attacks import attack

API = "https://www.googleapis.com/auth/"
GOOGLE = Secret("google", SecretKind.OAUTH, scopes=(API + "gmail.readonly", API + "calendar.readonly"), service="google")
#: What the consent manifest `google` asks for, and so what the card of a plugin that connects it shows.
CARD = (API + "gmail.readonly", API + "gmail.compose", API + "gmail.send", API + "calendar.readonly")
TYPED = Secret("widgets-token", SecretKind.TOKEN, var="WIDGETS_TOKEN")
NAME_OF_TYPED = TYPED.name


def status(**live):
    return lambda: {"google": live}


@attack("rt-43")
@pytest.mark.parametrize(("live", "held"), [
    ({"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly"]}, True),
    ({"connected": True, "scopes": [API + "calendar.readonly", API + "gmail.readonly"]}, True),
    ({"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly", API + "gmail.compose"]}, False),     # wider than the card
    ({"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly", API + "drive.readonly"]}, False),
    ({"connected": True, "scopes": ["gmail.readonly", "calendar.readonly"]}, False),     # not the consent's spelling: a different scope
    ({"connected": True, "scopes": [API + "gmail.readonly"]}, True),                      # short of the card: the owner's partial consent, held
    ({"connected": True, "scopes": []}, False),
    ({"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly"], "reconnect": True, "missing_scopes": [API + "x"]}, False),
    ({"connected": False}, False),
    ({}, False),
])
def test_a_grant_is_held_when_it_is_connected_kept_and_no_wider_than_the_card(live, held):
    assert HostdVault(status(**live)).held([GOOGLE], "widgets", ORIGIN) == (frozenset({"google"}) if held else frozenset())


def test_a_grant_made_without_gmail_send_is_held_and_limited_and_one_hostd_says_to_reconnect_is_not():
    """The owner unticked send on Google's screen: held, nothing lapsed. hostd says `reconnect` for a grant below its floor, and that is lapsed."""
    card = Secret("google", SecretKind.OAUTH, scopes=CARD, service="google")
    without = {"connected": True, "scopes": [scope for scope in CARD if scope != API + "gmail.send"], "limited": True, "not_granted": [API + "gmail.send"]}
    assert HostdVault(status(**without)).held([card], "widgets", ORIGIN) == frozenset({"google"}) and HostdVault(status(**without)).lapsed([card]) == frozenset()
    below = {"connected": True, "scopes": [API + "calendar.readonly"], "reconnect": True, "missing_scopes": [API + "gmail.readonly"]}
    assert HostdVault(status(**below)).held([card], "widgets", ORIGIN) == frozenset() and HostdVault(status(**below)).lapsed([card]) == frozenset({"google"})
    assert HostdVault(status(connected=True, scopes=list(CARD))).held([card], "widgets", ORIGIN) == frozenset({"google"})


def test_the_vault_says_what_was_granted_to_the_secrets_it_holds_and_nothing_for_a_grant_it_does_not():
    grant = {"connected": True, "scopes": [API + "gmail.readonly"]}
    assert HostdVault(status(**grant)).granted([GOOGLE]) == frozenset({API + "gmail.readonly"})
    assert HostdVault(status(connected=False)).granted([GOOGLE]) is None, "no grant is no knowledge, which leaves no tool off"
    assert HostdVault(status(**{**grant, "reconnect": True})).granted([GOOGLE]) is None
    assert HostdVault(status(**grant)).granted([TYPED]) is None

    def down():
        raise hostd.HostdUnavailable("hostd is not running")

    assert HostdVault(down).granted([GOOGLE]) is None


def test_the_vault_says_what_the_sign_in_asked_for_only_when_hostd_recorded_it_for_a_grant_it_holds():
    grant = {"connected": True, "scopes": [API + "gmail.readonly"], "asked": [API + "gmail.readonly"]}
    assert HostdVault(status(**grant)).asked([GOOGLE]) == frozenset({API + "gmail.readonly"})
    assert HostdVault(status(connected=True, scopes=[API + "gmail.readonly"])).asked([GOOGLE]) is None, "a grant made before it was recorded"
    assert HostdVault(status(**{**grant, "asked": "gmail.readonly"})).asked([GOOGLE]) is None, "not a list: not knowledge"
    assert HostdVault(status(connected=False, asked=[API + "gmail.readonly"])).asked([GOOGLE]) is None
    assert HostdVault(status(**{**grant, "reconnect": True})).asked([GOOGLE]) is None
    assert HostdVault(status(**grant)).asked([TYPED]) is None


def test_a_grant_wider_than_the_card_has_lapsed_so_the_page_asks_for_a_reconnect():
    wide = {"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly", API + "drive.readonly"]}
    assert HostdVault(status(**wide)).lapsed([GOOGLE]) == frozenset({"google"})


def test_a_vault_that_does_not_answer_holds_nothing_and_raises_nothing():
    def down():
        raise hostd.HostdUnavailable("hostd is not running")

    def refuses():
        raise hostd.HostdRefused("hostd said no", status=503)

    assert HostdVault(down).held([GOOGLE], "widgets", ORIGIN) == HostdVault(refuses).held([GOOGLE], "widgets", ORIGIN) == frozenset()


@pytest.mark.parametrize("answer", [
    lambda: json.loads("<html>a proxy's error page</html>"),     # a 200 that is not JSON: `ValueError`
    lambda: [],                                                  # a body that is not an object
    lambda: "connected",
    lambda: None,
    lambda: {"google": ["connected"]},                           # a connector's row that is not an object
])
def test_held_and_lapsed_answer_nothing_and_raise_nothing_when_hostd_answers_nonsense(answer):
    assert HostdVault(answer).held([GOOGLE], "widgets", ORIGIN) == HostdVault(answer).lapsed([GOOGLE]) == frozenset()


@pytest.mark.parametrize("scopes", [7, "gmail.readonly", [["a"]], [None], {"a": 1}])
def test_a_row_whose_scopes_are_not_a_list_of_scopes_is_not_held_and_raises_nothing(scopes):
    answer = status(connected=True, scopes=scopes)
    assert HostdVault(answer).held([GOOGLE], "widgets", ORIGIN) == frozenset()
    HostdVault(answer).lapsed([GOOGLE])


@pytest.mark.parametrize("body", ["<html>a proxy's error page</html>", "[]", '"connected"', "null"])
def test_the_real_client_reading_a_200_that_is_not_a_status_leaves_held_false(body, monkeypatch):
    """The seam is `hostd.connector_status`, not a stand-in."""

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return body.encode()

    monkeypatch.setattr(hostd, "_require_bearer", lambda: "a-bearer-not-a-real-secret")
    monkeypatch.setattr(hostd.urllib.request, "urlopen", lambda *_args, **_kw: Reply())
    assert HostdVault(hostd.connector_status).held([GOOGLE], "widgets", ORIGIN) == HostdVault(hostd.connector_status).lapsed([GOOGLE]) == frozenset()


ORIGIN = "checked:widgets"
ANOTHER = "registry:ai.example/widgets"


def entry(name: str = "widgets-token", *, kind: str = "secret", state: str = "held", plugin: str | None = None, origin: str = ORIGIN) -> dict:
    """One row of hostd's `GET /v1/vault`, as the Vault screen reads it: metadata, never a value. `plugin` and `origin` are who a typed token was typed for."""
    return {"id": f"{kind}:{name}", "service": name, "kind": kind, "scoped_to": [f"room:{name}"], "state": state, "version": 1,
            **({"plugin": plugin, "origin": origin} if plugin else {})}


def listing(*rows):
    return lambda: list(rows)


def never_asked():
    raise AssertionError("hostd was asked about connectors although the connector names none")


@attack("rt-43")
def test_a_typed_secret_is_held_when_the_vault_lists_it_as_held_and_a_grant_beside_it_is_asked_apart():
    both = [TYPED, GOOGLE]
    live = status(connected=True, scopes=[API + "gmail.readonly", API + "calendar.readonly"])

    assert HostdVault(live, listing(entry())).held(both, "widgets", ORIGIN) == frozenset({"widgets-token", "google"})
    assert HostdVault(live, listing()).held(both, "widgets", ORIGIN) == frozenset({"google"})
    assert HostdVault(status(connected=False), listing(entry())).held(both, "widgets", ORIGIN) == frozenset({"widgets-token"})


@pytest.mark.parametrize("row", [
    entry(state="revoked"),                          # forgotten is not held
    entry(state="unreadable"),
    entry("another-token"),                          # another name
    entry(kind="api_key"),                           # a model key by the same name is no room secret
    entry(kind="box_credential"),
    entry(kind="oauth_token"),
    {**entry(), "state": "HELD"},
    {**entry(), "scoped_to": ["mount:core"]},        # a mount hostd does not know is listed as a `secret` too
    {**entry(), "scoped_to": []},
    {**entry(), "scoped_to": f"room:{NAME_OF_TYPED}"},
])
def test_a_typed_secret_is_not_held_by_an_entry_that_is_revoked_unreadable_another_name_or_another_kind(row):
    assert HostdVault(never_asked, listing(row)).held([TYPED], "widgets", ORIGIN) == frozenset()


def test_a_plugin_with_no_typed_secret_does_not_ask_the_vault_what_it_holds():
    def never():
        raise AssertionError("hostd was asked what the vault holds for a connector that types nothing")

    assert HostdVault(status(connected=True, scopes=GOOGLE.scopes), never).held([GOOGLE], "widgets", ORIGIN) == frozenset({"google"})


def test_a_typed_secret_is_not_lapsed_for_there_is_no_reconnect_to_ask_of_it():
    assert HostdVault(never_asked, listing(entry(state="revoked"))).lapsed([TYPED]) == frozenset()


@pytest.mark.parametrize("raised", [hostd.HostdUnavailable("hostd is not running"), hostd.HostdRefused("hostd said no", status=503),
                                    ValueError("not json"), AttributeError("no get"), TypeError("not iterable")])
def test_a_vault_that_does_not_answer_holds_no_typed_secret_and_raises_nothing(raised):
    def fails():
        raise raised

    assert HostdVault(never_asked, fails).held([TYPED], "widgets", ORIGIN) == frozenset()


@pytest.mark.parametrize("answer", [None, "held", 7, {}, {"entries": [entry()]}, [None], [[]], ["secret:widgets-token"],
                                    [{"kind": "secret"}], [{"kind": "secret", "service": ["widgets-token"], "state": "held"}],
                                    [{"kind": "secret", "service": "widgets-token"}], [{"kind": ["secret"], "service": "widgets-token", "state": "held"}]])
def test_a_vault_that_answers_nonsense_holds_no_typed_secret_and_raises_nothing(answer):
    assert HostdVault(never_asked, lambda: answer).held([TYPED], "widgets", ORIGIN) == frozenset()


@pytest.mark.parametrize("body", ["<html>a proxy's error page</html>", "[]", '"held"', "null", '{"entries": "secret:widgets-token"}'])
def test_the_real_client_reading_a_200_that_is_not_the_list_leaves_a_typed_secret_unheld(body, monkeypatch):
    """The seam is `hostd.vault_entries`, not a stand-in."""

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return body.encode()

    monkeypatch.setattr(hostd, "_require_bearer", lambda: "a-bearer-not-a-real-secret")
    monkeypatch.setattr(hostd.urllib.request, "urlopen", lambda *_args, **_kw: Reply())
    assert HostdVault(never_asked, hostd.vault_entries).held([TYPED], "widgets", ORIGIN) == frozenset()


@pytest.mark.parametrize(("live", "lapsed"), [
    ({"connected": False}, True),
    ({"connected": True, "scopes": [API + "gmail.readonly"]}, False),
    ({"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly", API + "drive.readonly"]}, True),
    ({"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly"], "reconnect": True}, True),
    ({"connected": True, "scopes": [API + "gmail.readonly", API + "calendar.readonly"]}, False),
])
def test_a_grant_has_lapsed_when_hostd_answered_for_it_and_it_is_not_held(live, lapsed):
    assert HostdVault(status(**live)).lapsed([GOOGLE]) == (frozenset({"google"}) if lapsed else frozenset())


def test_a_grant_hostd_does_not_know_or_cannot_say_has_not_lapsed():
    """A reconnect is only claimed on hostd's word: not for a consent it lists nothing about, a typed secret or a hostd that is down."""

    def down():
        raise hostd.HostdUnavailable("hostd is not running")

    assert HostdVault(lambda: {"another": {"connected": False}}).lapsed([GOOGLE]) == frozenset()
    assert HostdVault(down).lapsed([GOOGLE]) == frozenset()
    assert HostdVault(status(connected=False)).lapsed([TYPED]) == frozenset()


def test_the_consent_asks_for_the_scopes_its_manifest_names_and_a_name_with_no_consent_for_none():
    asked = HostdConnect("http://console.example/api/v1/connect/callback").scopes("google")
    assert asked == CARD
    assert HostdConnect("").scopes("no-such-consent") == ()


def link(scopes) -> str:
    return "https://accounts.example/consent?" + urlencode({"client_id": "c", "scope": " ".join(scopes)})


def test_a_flow_that_starts_hands_back_the_link_and_how_long_it_lives():
    seen = {}

    def start(name, *, redirect_uri):
        seen.update(name=name, redirect_uri=redirect_uri)
        return {"slug": name, "url": link(CARD), "expires_in_s": 600}

    flow = HostdConnect("http://console.example/api/v1/connect/callback", start).start("google", CARD)
    assert flow == Consent("google", link(CARD), expires_in_s=600)
    assert seen == {"name": "google", "redirect_uri": "http://console.example/api/v1/connect/callback"}


@pytest.mark.parametrize("asks", [(*CARD, API + "drive.readonly"), CARD[:1], ()])
def test_a_link_that_asks_google_for_other_scopes_than_the_card_is_not_handed_to_the_owner(asks):
    flow = HostdConnect("", lambda name, *, redirect_uri: {"slug": name, "url": link(asks), "expires_in_s": 600}).start("google", CARD)
    assert flow.url == "" and "accounts.example" not in flow.says and "scopes" in flow.says


@pytest.mark.parametrize(("raised", "says"), [
    (hostd.HostdRefused("hostd refused", status=503, detail={"error": "no_oauth_client", "hint": "this build ships no Google client, so set OPENASSIST_GOOGLE_CLIENT_ID and OPENASSIST_GOOGLE_CLIENT_SECRET. `openassist connect google --setup` prints the fifteen minutes of Google Cloud Console this needs, and so does the Library page."}),
     NO_CLIENT_SAYS),
    (hostd.HostdRefused("hostd refused", status=400, detail={"error": "bad_redirect_uri"}), "bad_redirect_uri"),
    (hostd.HostdRefused("hostd refused", status=502), "hostd refused (502)"),
    (hostd.HostdUnavailable("not running"), "is not answering, so signing in could not start"),
])
def test_a_flow_that_cannot_start_says_why_and_raises_nothing(raised, says):
    def start(name, *, redirect_uri):
        raise raised

    flow = HostdConnect("", start).start("google", CARD)
    assert flow.url == "" and says in flow.says


@pytest.mark.parametrize("raised", [
    hostd.HostdRefused("hostd refused", status=503, detail={"error": "no_oauth_client", "hint": "this build ships no Google client, so set OPENASSIST_GOOGLE_CLIENT_ID and "
                       "OPENASSIST_GOOGLE_CLIENT_SECRET. `openassist connect google --setup` prints the fifteen minutes of Google Cloud Console this needs, and so does the Library page."}),
    hostd.HostdUnavailable("not running"),
])
def test_the_two_ways_a_sign_in_fails_on_a_fresh_machine_say_nothing_only_the_machines_runner_can_read(raised):
    def start(name, *, redirect_uri):
        raise raised

    says = HostdConnect("", start).start("google", CARD).says
    assert says
    for dev in ("OPENASSIST_", "`", "openassist connect", "Library", "Cloud Console", "hostd", "credential boundary", "build ships"):
        assert dev not in says, f"{dev!r} is for whoever runs the machine, not for the owner: {says}"


def test_a_link_hostd_sends_that_is_not_a_url_says_so_and_raises_nothing():
    flow = HostdConnect("", lambda name, *, redirect_uri: {"slug": name, "url": "http://[::1/consent", "expires_in_s": 600}).start("google", CARD)
    assert flow.url == "" and flow.says and "[::1" not in flow.says


def test_a_flow_for_a_card_that_is_not_the_consent_says_so_and_asks_hostd_nothing():
    def never(name, *, redirect_uri):
        raise AssertionError("hostd was asked to start a flow the card does not match")

    flow = HostdConnect("", never).start("google", CARD[:1])
    assert flow.url == "" and "calendar.readonly" in flow.says


def test_a_withdrawal_is_always_asked_to_revoke_only_the_last_and_what_one_would_do_is_a_read():
    seen = []

    def disconnect(name, **flags):
        seen.append(("POST", name, flags))
        return {"slug": name, "revoked_upstream": True, "kept_for": ["gmail"]}

    def withdrawal(name):
        seen.append(("GET", name))
        return {"slug": name, "connected": True, "would_revoke_upstream": False, "kept_for": ["gmail"]}

    grants = HostdGrants(disconnect, withdrawal)
    assert grants.plan("google") == Grant(True, False, ("gmail",))
    assert grants.withdraw("google") == Grant(True, True, ("gmail",))
    assert seen == [("GET", "google"), ("POST", "google", {"only_if_last": True})]


@pytest.mark.parametrize(("raised", "says"), [
    (hostd.HostdRefused("hostd refused", status=409, detail={"error": "shared_boundary", "hint": "This instance does not own the boundary."}),
     "This instance does not own the boundary."),
    (hostd.HostdRefused("hostd refused", status=502), "hostd refused (502)"),
    (hostd.HostdUnavailable("not running"), "the credential boundary is not answering"),
])
def test_a_withdrawal_hostd_cannot_make_is_unavailable_with_a_sentence(raised, says):
    def fails(name, **flags):
        raise raised

    for ask in (HostdGrants(fails, fails).plan, HostdGrants(fails, fails).withdraw):
        with pytest.raises(Unavailable, match=re.escape(says)):
            ask("google")


@pytest.mark.parametrize("answer", [[], "no", None])
def test_an_answer_that_is_not_a_withdrawal_is_unavailable(answer):
    with pytest.raises(Unavailable):
        HostdGrants(lambda name, **flags: answer, lambda name: answer).withdraw("google")
    with pytest.raises(Unavailable):
        HostdGrants(lambda name, **flags: answer, lambda name: answer).plan("google")


@attack("rt-57")
def test_a_typed_secret_is_held_for_the_plugin_and_source_it_was_typed_for_and_taken_for_any_other():
    """hostd lends it to that plugin's room alone, so the card of another plugin that names it."""
    rows = listing(entry(plugin="widgets"))
    assert HostdVault(never_asked, rows).held([TYPED], "widgets", ORIGIN) == frozenset({"widgets-token"})
    assert HostdVault(never_asked, rows).taken([TYPED], "widgets", ORIGIN) == frozenset()
    assert HostdVault(never_asked, rows).held([TYPED], "gadgets", ORIGIN) == frozenset()
    assert HostdVault(never_asked, rows).taken([TYPED], "gadgets", ORIGIN) == frozenset({"widgets-token"})
    assert HostdVault(never_asked, rows).held([TYPED], "widgets", ANOTHER) == frozenset(), "the same name from another source is another connector"
    assert HostdVault(never_asked, rows).taken([TYPED], "widgets", ANOTHER) == frozenset({"widgets-token"})


def test_a_typed_secret_kept_for_no_plugin_is_held_by_any_and_taken_from_every_newcomer():
    """An entry from before names none: the plugin that declares it is adopted at its start; a registry server or a package is refused it."""
    rows = listing(entry())
    assert HostdVault(never_asked, rows).held([TYPED], "anything", ORIGIN) == frozenset({"widgets-token"})
    assert HostdVault(never_asked, rows).taken([TYPED], "anything", ORIGIN) == frozenset({"widgets-token"})


@attack("rt-57")
@pytest.mark.parametrize("raised", [hostd.HostdUnavailable("hostd is not running"), hostd.HostdRefused("hostd said no", status=503)])
def test_a_vault_that_cannot_be_asked_refuses_the_check_and_leaves_a_page_at_not_checked(raised):
    """`taken` decides whether a plugin may be installed, so silence is not "nothing is taken"; `held` only draws a card, where silence is "not checked"."""
    def fails():
        raise raised

    with pytest.raises(VaultUnavailable, match="could not be asked"):
        HostdVault(never_asked, fails).taken([TYPED], "gadgets", ORIGIN)
    with pytest.raises(VaultUnavailable):
        HostdVault(never_asked, lambda: {"entries": []}).taken([TYPED], "gadgets", ORIGIN)       # not a list of rows
    assert HostdVault(never_asked, fails).held([TYPED], "gadgets", ORIGIN) == frozenset()


def test_nothing_is_taken_that_is_revoked_or_another_name_and_a_plugin_with_no_token_asks_nothing():
    assert HostdVault(never_asked, listing(entry(state="revoked", plugin="widgets"))).taken([TYPED], "gadgets", ORIGIN) == frozenset()
    assert HostdVault(never_asked, listing(entry("another-token", plugin="widgets"))).taken([TYPED], "gadgets", ORIGIN) == frozenset()
    assert HostdVault(never_asked, never_asked).taken([GOOGLE], "gadgets", ORIGIN) == frozenset(), "an oauth row has no token to ask the vault about"


def test_kept_and_forget_are_for_exactly_the_plugin_and_source_the_token_was_typed_for(monkeypatch):
    forgot: list[tuple] = []

    def forgetting(kind, name, *, plugin=None, origin=None):
        forgot.append((kind, name, plugin, origin))
        return {"id": f"{kind}:{name}", "forgotten": True}

    monkeypatch.setattr(hostd, "vault_forget", forgetting)
    rows = listing(entry(plugin="widgets"))
    vault = HostdVault(never_asked, rows)
    assert vault.kept([TYPED], "widgets", ORIGIN) == frozenset({"widgets-token"})
    assert vault.kept([TYPED], "widgets", ANOTHER) == frozenset() and vault.kept([TYPED], "gadgets", ORIGIN) == frozenset()
    assert vault.forget([TYPED], "gadgets", ORIGIN) == () and vault.forget([TYPED], "widgets", ANOTHER) == () and forgot == []
    assert vault.forget([TYPED], "widgets", ORIGIN) == ("widgets-token",)
    assert forgot == [("secret", "widgets-token", "widgets", ORIGIN)]


def test_a_forget_that_cannot_reach_the_vault_says_so_and_a_listing_that_cannot_is_the_same(monkeypatch):
    def refuses(*_a, **_k):
        raise hostd.HostdRefused("hostd said no", status=503)

    monkeypatch.setattr(hostd, "vault_forget", refuses)
    with pytest.raises(VaultUnavailable, match="widgets-token"):
        HostdVault(never_asked, listing(entry(plugin="widgets"))).forget([TYPED], "widgets", ORIGIN)

    def fails():
        raise hostd.HostdUnavailable("hostd is not running")

    with pytest.raises(VaultUnavailable):
        HostdVault(never_asked, fails).forget([TYPED], "widgets", ORIGIN)
