"""`POST /plugins/{name}/connect`: the owner connects a plugin's Google grant from its page."""

from __future__ import annotations

import ast
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd
from core.plugins.adapters import policystore
from core.plugins.adapters.hostd import NO_CLIENT_SAYS
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from tests.doubles import fresh_db
from tests.plugins import widgets

TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "https://www.googleapis.com/auth/"
SCOPES = [API + "gmail.readonly", API + "gmail.compose", API + "gmail.send", API + "calendar.readonly"]
GOOGLE = {"name": "google", "kind": "oauth", "service": "google", "scopes": SCOPES}
CALLBACK = "http://testserver/api/v1/connect/callback"


class Hostd:
    """`POST /v1/connect/{slug}/start`: remembers who asked, and answers a link for `asks`."""

    def __init__(self) -> None:
        self.asks: tuple[str, ...] | None = None          # what the link asks for when it is not what was named (a hostd that went its own way)
        self.asked: list[tuple[str, str]] = []
        self.named: list[list[str] | None] = []
        self.refuses: Exception | None = None

    def __call__(self, slug, *, redirect_uri="", scopes=None):
        self.asked.append((slug, redirect_uri))
        self.named.append(scopes)
        if self.refuses:
            raise self.refuses
        asks = self.asks if self.asks is not None else tuple(SCOPES if scopes is None else scopes)
        return {"slug": slug, "url": "https://accounts.example/consent?" + urlencode({"scope": " ".join(asks)}), "expires_in_s": 600.0}


def install(name: str = "widgets", *secrets: dict) -> None:
    spec = WorkloadSpec.from_dict({**widgets.spec_dict(name), "secrets": list(secrets), "secret_names": [row["name"] for row in secrets]})
    policystore.files().install(spec, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)


@pytest.fixture
def asked(monkeypatch) -> Hostd:
    fake = Hostd()
    monkeypatch.setattr(hostd, "connector_start", fake)
    return fake


@pytest.fixture
def api(tmp_path, monkeypatch, asked):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def connect(api, name: str = "widgets", **body):
    return api.post(f"/api/v1/plugins/{name}/connect", json=body)


@pytest.mark.anonymous
def test_connecting_a_plugin_needs_the_owners_bearer(api, asked):
    install("widgets", GOOGLE)
    assert TestClient(api.app).post("/api/v1/plugins/widgets/connect").status_code == 401
    assert asked.asked == []


def test_the_owner_connects_the_plugins_grant_for_the_scopes_its_card_showed_and_gets_the_link(api, asked):
    install("widgets", GOOGLE)
    reply = connect(api)
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"name": "google", "url": "https://accounts.example/consent?" + urlencode({"scope": " ".join(SCOPES)}), "expires_in_s": 600}
    assert asked.asked == [("google", CALLBACK)], "the flow comes back to this console, whatever the page says"


def test_a_page_cannot_choose_where_google_sends_the_browser(api, asked):
    install("widgets", GOOGLE)
    connect(api, redirect_uri="http://evil.example.com/steal")
    assert asked.asked == [("google", CALLBACK)]


def test_a_link_that_asks_google_for_more_than_the_card_showed_is_withheld(api, asked):
    install("widgets", GOOGLE)
    asked.asks = (*SCOPES, API + "drive.readonly")
    reply = connect(api)
    assert reply.status_code == 502 and reply.json()["error"] == "link_differs" and "drive.readonly" in reply.json()["hint"]
    assert "accounts.example" not in reply.text


def test_a_card_that_is_not_the_consent_any_more_starts_nothing(api, asked):
    install("widgets", {**GOOGLE, "scopes": SCOPES[:2]})
    reply = connect(api)
    assert reply.status_code == 409 and reply.json()["error"] == "card_differs" and asked.asked == []


#: hostd's own hint for a machine with no OAuth client (`hostd/server.py::_oauth_client`), word for word: it is for whoever runs the machine.
HOSTDS_HINT = ("this build ships no Google client, so set OPENASSIST_GOOGLE_CLIENT_ID and OPENASSIST_GOOGLE_CLIENT_SECRET. `openassist connect google --setup` prints the fifteen minutes of Google Cloud Console this needs, and so does the Library page.")


def test_hostds_setup_step_reaches_the_page_as_one_in_words_the_owner_can_act_on(api, asked):
    install("widgets", GOOGLE)
    asked.refuses = hostd.HostdRefused("hostd answered 503", status=503, detail={"error": "no_oauth_client", "hint": HOSTDS_HINT})
    reply = connect(api)
    assert reply.status_code == 503 and reply.json()["error"] == "no_oauth_client", "the setup step keeps its code and its status"
    hint = reply.json()["hint"]
    assert hint == NO_CLIENT_SAYS and "Settings" in hint
    for dev in ("OPENASSIST_", "`", "openassist connect", "Library", "Cloud Console", "build ships"):
        assert dev not in hint and dev not in reply.text, f"{dev!r} is for whoever runs the machine, not for the owner"


def test_hostd_that_is_down_says_so_and_not_that_connecting_is_broken(api, asked):
    install("widgets", GOOGLE)
    asked.refuses = hostd.HostdUnavailable("hostd is not running")
    reply = connect(api)
    assert reply.status_code == 503 and reply.json()["error"] == "hostd_unreachable"


def test_a_plugin_with_two_grants_is_asked_which(api, asked):
    install("widgets", GOOGLE, {**GOOGLE, "name": "google-again"})
    assert connect(api).status_code == 400 and asked.asked == []
    assert connect(api, secret="google").status_code == 200 and asked.asked == [("google", CALLBACK)]


@pytest.mark.parametrize(("name", "body", "status", "code"), [
    ("no-such", {}, 404, "no_such_plugin"),
    ("widgets", {"secret": "widgets-token"}, 404, "no_such_secret"),       # a typed secret is no consent
    ("widgets", {"secret": 7}, 400, "bad_secret"),
])
def test_what_is_not_a_grant_of_an_installed_plugin_starts_nothing(api, asked, name, body, status, code):
    install("widgets", GOOGLE, {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"})
    reply = connect(api, name, **body)
    assert reply.status_code == status and reply.json()["error"] == code and asked.asked == []


def test_a_plugin_with_no_grant_has_nothing_to_connect(api, asked):
    install("widgets", {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"})
    reply = connect(api)
    assert reply.status_code == 409 and reply.json()["error"] == "nothing_to_connect" and asked.asked == []


def test_a_plugin_that_is_off_is_not_connected(api, asked):
    install("widgets", GOOGLE)
    (policystore.files().root / "widgets" / "settings.json").unlink()
    reply = connect(api)
    assert reply.status_code == 409 and reply.json()["error"] == "plugin_off" and asked.asked == []


READ, COMPOSE, SEND, CAL = SCOPES[0], SCOPES[1], SCOPES[2], SCOPES[3]


def granted(monkeypatch, *scopes: str, connected: bool = True, reconnect: bool = False) -> None:
    """hostd's account of the `google` grant: what Google granted, which is the vault's to say."""
    row = {"connected": connected, "scopes": list(scopes), **({"reconnect": True} if reconnect else {})}
    monkeypatch.setattr(hostd, "connector_status", lambda: {"google": row})


@pytest.mark.parametrize(("level", "asks"), [("read", [READ, CAL]), ("drafts", [READ, COMPOSE, CAL]), ("send", SCOPES)])
def test_a_level_chosen_before_googles_screen_asks_for_that_part_of_the_card_and_no_more(api, asked, level, asks):
    install("widgets", GOOGLE)
    reply = connect(api, level=level)
    assert reply.status_code == 200, reply.text
    assert asked.named == [asks]
    assert reply.json()["url"].endswith(urlencode({"scope": " ".join(asks)}).split("=", 1)[1]), "the link the page opens asks for exactly that"


@pytest.mark.parametrize("level", ["admin", "", 7])
def test_a_level_the_consent_does_not_offer_starts_nothing(api, asked, level):
    install("widgets", GOOGLE)
    reply = connect(api, level=level)
    assert reply.status_code == 400 and reply.json()["error"] == "no_such_level" and "send" in reply.json()["hint"] and asked.asked == []


def test_a_card_that_holds_one_level_only_offers_none_so_a_level_is_refused(api, asked):
    install("widgets", {**GOOGLE, "scopes": [READ, CAL]})
    assert connect(api, level="read").status_code == 400 and asked.asked == []


def test_grant_send_asks_for_what_is_granted_plus_send_as_an_explicit_list_and_nothing_else(api, asked, monkeypatch):
    install("widgets", GOOGLE)
    granted(monkeypatch, READ, CAL)
    reply = connect(api, add=[SEND])
    assert reply.status_code == 200, reply.text
    assert asked.named == [[READ, SEND, CAL]], "readonly and calendar, as granted, and send: compose was left out and stays out"


def test_grant_send_with_nothing_granted_or_a_grant_that_is_not_kept_starts_nothing(api, asked, monkeypatch):
    install("widgets", GOOGLE)
    granted(monkeypatch, connected=False)
    assert connect(api, add=[SEND]).status_code == 409
    granted(monkeypatch, READ, reconnect=True)
    assert connect(api, add=[SEND]).json()["error"] == "not_connected" and asked.asked == []


def test_grant_send_when_send_is_already_granted_starts_nothing(api, asked, monkeypatch):
    install("widgets", GOOGLE)
    granted(monkeypatch, READ, SEND)
    reply = connect(api, add=[SEND])
    assert reply.status_code == 409 and reply.json()["error"] == "already_granted" and asked.asked == []


@pytest.mark.parametrize("add", [[API + "drive.readonly"], [], "send", [7], [SEND, API + "gmail.modify"]])
def test_a_scope_the_card_never_showed_cannot_be_added_to_a_grant(api, asked, monkeypatch, add):
    """Refused at the route as `bad_add`, before hostd is asked what is granted and before any link is made: the card on the page is the ceiling here, not the door one layer down."""
    install("widgets", GOOGLE)
    monkeypatch.setattr(hostd, "connector_status", lambda: pytest.fail("hostd is asked only about a request that is the card's"))
    reply = connect(api, add=add)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_add" and asked.asked == []


def test_the_refusal_of_a_scope_beyond_the_card_names_it_and_says_what_may_be_added(api, asked, monkeypatch):
    install("widgets", {**GOOGLE, "scopes": [READ, CAL]})
    monkeypatch.setattr(hostd, "connector_status", lambda: pytest.fail("not asked"))
    hint = connect(api, add=[SEND]).json()["hint"]
    assert "gmail.send" in hint and "calendar.readonly" in hint, "it names the scope that is not on the card and the ones that are"


def test_a_level_and_an_add_together_are_not_a_request(api, asked, monkeypatch):
    install("widgets", GOOGLE)
    granted(monkeypatch, READ)
    reply = connect(api, level="read", add=[SEND])
    assert reply.status_code == 400 and reply.json()["error"] == "one_of_level_or_add" and asked.asked == []


def test_raising_to_send_from_read_lands_on_the_named_level_and_leaves_every_tools_setting_where_it_was(api, asked, monkeypatch):
    """Grant send from Read asks for read, draft and send: a named level, never read plus send. The grant and the tool's Ask are two things."""
    install("widgets", GOOGLE)
    granted(monkeypatch, READ, CAL)
    before = policystore.files().read("widgets").settings
    assert connect(api, level="send").status_code == 200
    assert asked.named == [SCOPES]
    assert policystore.files().read("widgets").settings == before


def test_only_the_owners_pages_start_a_sign_in_and_never_without_presence():
    """No agent tool, chat card or approval arm reaches the door: a page the agent read must not be able to nag for a wider grant."""
    from core.api.v1 import plugins_connect
    from core.api.v1.account import presence_always

    root = Path(plugins_connect.__file__).parents[3]
    callers = {path.relative_to(root).as_posix() for path in (root / "core").rglob("*.py")
               for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(node, ast.Call)
               and getattr(node.func, "attr", getattr(node.func, "id", "")) in {"begin_flow", "connect_plugin"}}
    assert callers == {"core/api/v1/connect.py", "core/api/v1/plugins_connect.py"}
    pages = {path.relative_to(root).as_posix() for path in (root / "frontend" / "src").rglob("*.ts*") if "}/connect`, {" in path.read_text(encoding="utf-8")}
    assert pages == {"frontend/src/surfaces/plugins/SignIn.tsx", "frontend/src/surfaces/vault/Row.tsx"}, "the connector page and the vault page, both the owner's"
    (route,) = [r for r in plugins_connect.guarded.routes if getattr(r, "path", "") == "/api/v1/plugins/{name}/connect" and "POST" in r.methods]
    assert presence_always in [dep.call for dep in route.dependant.dependencies]
