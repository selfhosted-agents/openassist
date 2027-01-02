"""Signing in: the account, the cookie it mints, and the four ways in that are refused."""

from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import cell as cell_client
from core.api.v1 import _base
from core.api.v1 import account as account_route
from core.security import account as account_mod
from core.views.surfaces import ui as ui_mod
from core.types import now_ms
from tests.doubles import a_model_runs_tasks, shown
from tests.security.attacks import attack

PASSWORD = "a password long enough"
OTHER = "another password entirely"


@pytest.fixture(autouse=True)
def _no_state_outlives_a_test(monkeypatch, tmp_path):
    """The salt cache, the failure counter and the VAULT are all shared otherwise."""
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "vault"))
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()
    monkeypatch.setenv(account_route.ROOM_FACING_HOSTS_ENV, "console")
    # With only the Host half set, every credential-less setup test ran with the address boundary inert — the
    # shape the product never ships in, and the shape in which the fail-closed guard has nothing to do.
    monkeypatch.setenv(account_route.ROOM_HOSTS_ENV, "agent")
    monkeypatch.setenv(cell_client.CELL_URL_ENV, "http://agent:8081")
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(0, 0, 0, "", ("10.9.9.9", 0))])
    account_route.forget_the_rooms_addresses()
    yield
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()
    account_route.forget_the_rooms_addresses()


@pytest.fixture
def door(db_conn, credentials_process):
    """The door, answering to its own name and to the room's, so both can be asked."""
    return TestClient(create_app(None, trusted_hosts={"console"}))


def _signed_in(door, username="robin", password=PASSWORD) -> TestClient:
    """Make the account, sign in, and hand back a client carrying ONLY the cookie."""
    assert door.post("/api/v1/setup",
                     json={"username": username, "password": password}).status_code == 200
    answer = door.post("/api/v1/login", json={"username": username, "password": password})
    assert answer.status_code == 200, answer.text
    browser = TestClient(door.app, cookies=answer.cookies)
    browser.headers.pop("Authorization", None)
    return browser


def _no_bearer(client: TestClient, method: str, path: str, **kwargs):
    """A call carrying the cookies this client holds and no bearer at all."""
    headers = {**(kwargs.pop("headers", None) or {}), "Authorization": ""}
    return client.request(method, path, headers=headers, **kwargs)


def test_a_first_account_is_made_once_and_the_second_ask_is_refused(door):
    assert door.get("/api/v1/setup").json()["needed"] is True

    made = door.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text
    assert made.json() == {"username": "robin", "created": True}
    assert door.get("/api/v1/setup").json() == {"needed": False, "known": True, "detail": ""}

    again = door.post("/api/v1/setup", json={"username": "robin", "password": OTHER})
    assert again.status_code == 409
    # THE REFUSAL NAMES THE WAY FORWARD. A bare 409 sends somebody looking for a route to
    # delete the account, and there is none.
    assert "openassist account password" in again.text


def test_the_first_account_can_be_made_with_no_credential_at_all(door):
    """A user met the old first-run screen on their own machine."""
    made = _no_bearer(door, "POST", "/api/v1/setup",
                      headers={"Origin": "http://testserver"},
                      json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text
    assert door.get("/api/v1/setup").json()["needed"] is False


@pytest.mark.parametrize("origin", [None, "http://evil.example", "http://testserver:9999"])
def test_a_credential_less_setup_needs_an_origin_naming_this_very_door(door, origin):
    """The one guard added beyond "open", and it costs the flow nothing."""
    refused = _no_bearer(door, "POST", "/api/v1/setup",
                         headers={"Origin": origin} if origin else {},
                         json={"username": "someone-else", "password": OTHER})
    assert refused.status_code == 403, refused.text
    assert "this door's own page" in refused.text
    # AND IT WROTE NOTHING. A refusal that had already created the account would be a 403
    # with somebody else's password on the owner's instance.
    assert door.get("/api/v1/setup").json()["needed"] is True


def test_a_form_navigation_proves_itself_the_way_a_browser_proves_it(door):
    """FOUND BY THE STACK, not reasoned out."""
    made = _no_bearer(door, "POST", "/api/v1/setup", follow_redirects=False,
                      headers={"Sec-Fetch-Site": "same-origin"},
                      data={"username": "robin", "password": PASSWORD, "confirm": PASSWORD})
    assert made.status_code == 303, made.text
    assert made.headers["location"] == "/app"


@pytest.mark.parametrize("headers,why", [
    ({"Sec-Fetch-Site": "cross-site"}, "the browser said it came from another site"),
    ({"Sec-Fetch-Site": "none"}, "typed into the address bar, which is not our page"),
    ({"Origin": "http://evil.example", "Sec-Fetch-Site": "same-origin"},
     "a mismatched Origin is not rescued by a same-site claim"),
])
def test_the_fallback_does_not_admit_what_the_origin_rule_refuses(door, headers, why):
    """The fallback is for an ABSENT `Origin` only."""
    refused = _no_bearer(door, "POST", "/api/v1/setup", headers=headers,
                         data={"username": "x", "password": OTHER, "confirm": OTHER})
    assert refused.status_code == 403, f"{why}: {refused.text}"
    assert door.get("/api/v1/setup").json()["needed"] is True, why


def test_once_an_account_exists_a_credential_less_caller_cannot_name_a_new_owner(door):
    """What `require_the_bearer_itself` used to buy, and what buys it now."""
    browser = _signed_in(door)
    refused = _no_bearer(browser, "POST", "/api/v1/setup",
                         headers={"Origin": "http://testserver"},
                         json={"username": "someone-else", "password": OTHER})
    assert refused.status_code == 409, refused.text
    assert "already exists" in refused.text
    # A 409 that had rotated the salt on its way out would have signed the real one out of every browser; one
    # that had written the hash first would be worse than that.
    assert door.post("/api/v1/login",
                     json={"username": "robin", "password": PASSWORD}).status_code == 200


def test_the_two_passwords_on_the_first_run_form_have_to_match(door):
    """`confirm` is the page's field, checked by the route."""
    typo = door.post("/api/v1/setup", data={"username": "robin", "password": PASSWORD,
                                            "confirm": PASSWORD + "x"})
    assert typo.status_code == 400, typo.text
    assert "not the same" in typo.text
    assert door.get("/api/v1/setup").json()["needed"] is True
    # A SCRIPT IS NOT MADE TO INVENT THE FIELD. `confirm` is checked when it was sent.
    assert door.post("/api/v1/setup",
                     json={"username": "robin", "password": PASSWORD}).status_code == 200


def test_a_refused_first_run_comes_back_on_the_first_run_form(door):
    """Not the sign-in form, which is what it used to be and is the wrong screen: there is no account to sign in to."""
    typo = door.post("/api/v1/setup", data={"username": "robin", "password": "short",
                                            "confirm": "short"})
    assert typo.status_code == 400
    assert ui_mod.SETUP_MARKER in typo.text, "answered with the sign-in form on a first run"
    # AND THE OTHER WAY ROUND, so this is not a test that passes whatever the page is: a
    # wrong password, which can only happen once an account exists, gets the sign-in form.
    _signed_in(door)
    wrong = door.post("/api/v1/login", data={"username": "robin", "password": "not it"}, follow_redirects=False)
    # A FORM POSTED WITH SCRIPTS OFF GOES BACK TO THE PAGE'S OWN ADDRESS carrying a code, so the address is not the dead `/api/v1/login` and a reload shows the form.
    assert (wrong.status_code, wrong.headers["location"]) == (303, "/app?said=wrong")
    door.cookies.clear()
    again = door.get(wrong.headers["location"], headers={"Authorization": ""})
    assert ui_mod.SETUP_MARKER not in again.text and ui_mod.SAID["wrong"] in again.text


def test_making_the_account_from_the_form_signs_that_browser_in(door):
    """A person who has just chosen a password is not handed a login form and asked for it again. 303 and not 307."""
    made = door.post("/api/v1/setup", follow_redirects=False,
                     data={"username": "robin", "password": PASSWORD, "confirm": PASSWORD})
    assert made.status_code == 303, made.text
    assert made.headers["location"] == "/app"

    browser = TestClient(door.app, cookies=made.cookies)
    browser.headers.pop("Authorization", None)
    # A GUARDED ROUTE ANSWERING THE OWNER'S OWN CONTENT, with the bearer explicitly empty,
    # so what is read is the cookie the redirect carried and not the suite's injection.
    listed = _no_bearer(browser, "GET", "/api/v1/memory/notes")
    assert listed.status_code == 200, listed.text


def test_a_password_the_owner_could_not_type_twice_is_refused(door):
    short = door.post("/api/v1/setup", json={"username": "robin", "password": "short"})
    assert short.status_code == 400
    # NAMES WHAT IT MEASURED: the floor and the length it got, not "invalid password".
    assert "8 characters" in short.text and "that one is 5" in short.text


#: Past `account_route._FIELDS_CAP` (8192), whatever the content type.
_OVERSIZED_BODY = b"x" * 9000


def test_login_refuses_an_oversized_body_before_reading_it(door, monkeypatch):
    """`request.body()` has no size ceiling of its own."""
    calls = []
    real_loads = account_route.json.loads
    monkeypatch.setattr(account_route.json, "loads",
                        lambda *a, **k: calls.append(1) or real_loads(*a, **k))

    resp = door.post("/api/v1/login", content=_OVERSIZED_BODY,
                     headers={"Content-Type": "application/json"})

    assert resp.status_code == 413, resp.text
    assert not calls, "the oversized body reached json.loads before the cap refused it"


def test_setup_refuses_an_oversized_body_before_reading_it(door, monkeypatch):
    """The same wall on `/setup` — the other public route `_fields` serves, and reachable with no credential at all."""
    calls = []
    real_loads = account_route.json.loads
    monkeypatch.setattr(account_route.json, "loads",
                        lambda *a, **k: calls.append(1) or real_loads(*a, **k))

    resp = door.post("/api/v1/setup", content=_OVERSIZED_BODY,
                     headers={"Content-Type": "application/json"})

    assert resp.status_code == 413, resp.text
    assert not calls, "the oversized body reached json.loads before the cap refused it"
    # AND THE ACCOUNT THE OVERSIZED CALL CLAIMED TO SETUP WAS NEVER MADE.
    assert door.get("/api/v1/setup").json()["needed"] is True


def test_a_body_under_the_cap_is_unaffected(door):
    """The wall is the byte past the cap, not the cap itself."""
    body = {"username": "robin", "password": PASSWORD}
    assert door.post("/api/v1/setup", json=body).status_code == 200


def test_signing_in_hands_back_a_cookie_that_works_with_no_bearer(door):
    """`/api/v1/memory/notes` and not `/api/v1/health`, which was here first and proved nothing."""
    browser = _signed_in(door)
    answered = _no_bearer(browser, "GET", "/api/v1/memory/notes")
    assert answered.status_code == 200, answered.text
    assert isinstance(answered.json().get("notes"), list), answered.text


def test_a_wrong_password_is_refused_without_saying_which_half_was_wrong(door):
    door.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD})
    wrong_password = door.post("/api/v1/login",
                               json={"username": "robin", "password": OTHER})
    wrong_name = door.post("/api/v1/login",
                           json={"username": "nobody", "password": PASSWORD})
    assert wrong_password.status_code == 401 and wrong_name.status_code == 401
    # ONE SENTENCE FOR BOTH. Naming which half was wrong turns the sign-in form into a way
    # to ask whether a name is the owner's.
    assert wrong_password.json()["detail"] == wrong_name.json()["detail"]


def test_signing_in_needs_no_credential_to_begin_with(door):
    """`POST /api/v1/login` is on the public router, and nothing held it there."""
    door.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD})
    blank = TestClient(door.app)
    answered = _no_bearer(blank, "POST", "/api/v1/login",
                          headers={"Origin": "http://testserver"},
                          json={"username": "robin", "password": PASSWORD})
    assert answered.status_code == 200, answered.text
    assert "set-cookie" in {k.lower() for k in answered.headers}


def test_a_browser_that_has_not_signed_in_is_refused(door):
    door.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD})
    blank = TestClient(door.app)
    assert _no_bearer(blank, "GET", "/api/v1/memory/notes").status_code == 401


def test_five_wrong_passwords_make_that_address_wait_and_nobody_else(
        db_conn, credentials_process):
    """The lockout is keyed on the address this process SEES, so the test presents two."""
    app = create_app(None)
    mine = TestClient(app, client=("10.0.0.7", 51000))
    theirs = TestClient(app, client=("10.0.0.9", 51000))
    assert mine.post("/api/v1/setup",
                     json={"username": "robin", "password": PASSWORD}).status_code == 200

    # It used to be `range(account_route.LOCKOUT_AFTER)`, which reads the threshold out of the thing under
    # test — so raising the constant to a thousand left this green, driving a thousand wrong passwords and
    # still finding the lockout at the end.
    for _ in range(5):
        assert mine.post("/api/v1/login",
                         json={"username": "robin", "password": OTHER}).status_code == 401

    locked = mine.post("/api/v1/login", json={"username": "robin", "password": PASSWORD})
    assert locked.status_code == 429, locked.text
    # THE RIGHT PASSWORD IS REFUSED TOO, which is the whole of a lockout. A counter that
    # only refused wrong ones would be a counter that stops nothing.
    assert "10.0.0.7" in locked.text
    assert 0 < int(locked.headers["Retry-After"]) <= 31

    assert theirs.post("/api/v1/login",
                       json={"username": "robin", "password": PASSWORD}).status_code == 200


def test_signing_in_clears_the_count_that_was_building(db_conn, credentials_process):
    app = create_app(None)
    mine = TestClient(app, client=("10.0.0.7", 51000))
    mine.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD})
    for _ in range(4):
        mine.post("/api/v1/login", json={"username": "robin", "password": OTHER})
    assert mine.post("/api/v1/login",
                     json={"username": "robin", "password": PASSWORD}).status_code == 200
    # AND AGAIN, which is what proves the count was cleared rather than merely not reached:
    # four more wrong ones would be eight in the window if nothing had been forgotten.
    for _ in range(4):
        mine.post("/api/v1/login", json={"username": "robin", "password": OTHER})
    assert mine.post("/api/v1/login",
                     json={"username": "robin", "password": PASSWORD}).status_code == 200


def test_the_room_cannot_make_the_first_account_while_the_window_is_open(
        db_conn, credentials_process, monkeypatch):
    """THE ONE THING THE OWNER'S CHOICE RESTS ON, driven in the only state where it matters."""
    monkeypatch.setenv(account_route.ROOM_HOSTS_ENV, "agent")
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(0, 0, 0, "", ("10.9.9.9", 0))])
    account_route.forget_the_rooms_addresses()

    app = create_app(None)
    the_room = TestClient(app, client=("10.9.9.9", 44000))
    assert the_room.get("/api/v1/setup").json()["needed"] is True, "the window is not open"

    refused = _no_bearer(the_room, "POST", "/api/v1/setup",
                         headers={"Host": "localhost", "Origin": "http://localhost"},
                         json={"username": "the-room", "password": OTHER})
    assert refused.status_code == 403, refused.text
    # THE SENTENCE AND NOT THE STATUS: both guards on this route answer 403, so a wall reading the code alone
    # cannot tell the address rule from the origin rule — and it is the address rule that is load-bearing.
    assert "which is the room" in refused.text, refused.text
    # AND THE WINDOW IS STILL OPEN, which is the negative control: a refusal that had
    # written the account would leave the owner locked out of their own fresh instance.
    assert the_room.get("/api/v1/setup").json()["needed"] is True

    # A BROWSER FROM OUTSIDE THE STACK STILL GETS IN, so this is not a test that would pass
    # with the route refusing everybody.
    a_browser = TestClient(app, client=("192.168.65.1", 44000))
    made = _no_bearer(a_browser, "POST", "/api/v1/setup",
                      headers={"Origin": "http://testserver"},
                      json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text


def test_the_room_on_the_unix_socket_is_still_the_room(db_conn, credentials_process, monkeypatch):
    """The hop gate names a socket caller by service (`core.util.hops.gated`), not by address."""
    app = create_app(None)
    the_room = TestClient(app, client=("agent", 0))
    refused = _no_bearer(the_room, "POST", "/api/v1/setup",
                         headers={"Host": "localhost", "Origin": "http://localhost"},
                         json={"username": "the-room", "password": OTHER})
    assert refused.status_code == 403 and "Signing in" in refused.text, refused.text
    sentinel = TestClient(app, client=("sentinel", 0))
    made = _no_bearer(sentinel, "POST", "/api/v1/setup",
                      headers={"Origin": "http://testserver"},
                      json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text


def _resolver_says(monkeypatch, exc):
    def lookup(*a, **k):
        raise exc
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    account_route.forget_the_rooms_addresses()


def _setup_status(app):
    return _no_bearer(TestClient(app), "POST", "/api/v1/setup",
                      headers={"Origin": "http://testserver"},
                      json={"username": "robin", "password": PASSWORD}).status_code


def test_a_door_with_no_network_to_its_room_looks_nothing_up_and_still_refuses_the_rooms_socket(
        db_conn, credentials_process, monkeypatch):
    """Hops on and the deployment states the agent has no route: no lookup at all."""
    monkeypatch.setenv("OPENASSIST_HOP_DIR", "/run/hops")
    monkeypatch.setenv("OPENASSIST_ROOM_ROUTE", "none")
    calls = []

    def lookup(*a, **k):
        calls.append(a)
        raise AssertionError("the room was looked up")
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    account_route.forget_the_rooms_addresses()
    app = create_app(None)
    assert _setup_status(app) == 200
    room = _no_bearer(TestClient(app, client=("agent", 0)), "POST", "/api/v1/login",
                      headers={"Origin": "http://testserver"},
                      json={"username": "robin", "password": PASSWORD})
    assert room.status_code == 403 and "Signing in" in room.text, room.text
    assert calls == []


@pytest.mark.parametrize("statement", [None, "", "None", "false", "none "])
@pytest.mark.parametrize("hop_dir", ["/run/hops", None])
def test_without_the_exact_statement_a_lookup_that_fails_keeps_the_503(
        db_conn, credentials_process, monkeypatch, statement, hop_dir):
    """No hop dir, or no `OPENASSIST_ROOM_ROUTE=none`: today's behaviour, lookup and all."""
    if hop_dir:
        monkeypatch.setenv("OPENASSIST_HOP_DIR", hop_dir)
    else:
        monkeypatch.delenv("OPENASSIST_HOP_DIR", raising=False)
    if statement is None:
        monkeypatch.delenv("OPENASSIST_ROOM_ROUTE", raising=False)
    else:
        monkeypatch.setenv("OPENASSIST_ROOM_ROUTE", statement)
    for exc in (socket.gaierror(socket.EAI_NONAME, "unknown"),
                socket.gaierror(socket.EAI_AGAIN, "again"), OSError("boom")):
        _resolver_says(monkeypatch, exc)
        assert _setup_status(create_app(None)) == 503, repr(exc)


def test_the_statement_without_hops_is_not_a_statement(db_conn, credentials_process, monkeypatch):
    monkeypatch.delenv("OPENASSIST_HOP_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_ROOM_ROUTE", "none")
    _resolver_says(monkeypatch, socket.gaierror(socket.EAI_NONAME, "unknown"))
    assert _setup_status(create_app(None)) == 503


def test_a_door_that_cannot_resolve_its_room_will_not_make_an_account_for_a_stranger(
        db_conn, credentials_process, monkeypatch):
    """FAIL CLOSED, in the state that is actually reachable."""
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("not yet")))
    account_route.forget_the_rooms_addresses()
    app = create_app(None)
    client = TestClient(app)

    refused = _no_bearer(client, "POST", "/api/v1/setup",
                         headers={"Origin": "http://testserver"},
                         json={"username": "robin", "password": PASSWORD})
    assert refused.status_code == 503, refused.text
    assert account_route.ROOM_HOSTS_ENV in refused.text, "the refusal does not say what to check"
    assert "openassist account create" in refused.text, "no way forward is offered"
    assert client.get("/api/v1/setup").json()["needed"] is True

    # THE BEARER IS UNAFFECTED, which is why refusing this is affordable at all.
    assert client.post("/api/v1/setup",
                       json={"username": "robin", "password": PASSWORD}).status_code == 200


def test_a_deployment_with_no_room_is_offered_the_form(db_conn, credentials_process,
                                                      monkeypatch):
    """THE OTHER HALF OF THE RULE, and the one `make serve` on a host runs."""
    monkeypatch.delenv(cell_client.CELL_URL_ENV, raising=False)
    made = _no_bearer(TestClient(create_app(None)), "POST", "/api/v1/setup",
                      headers={"Origin": "http://testserver"},
                      json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text


def test_a_bearer_that_does_not_match_is_told_so_rather_than_told_about_its_origin(door):
    """A guard names what it measured."""
    refused = door.post("/api/v1/setup", headers={"Authorization": "Bearer not-the-one"},
                        json={"username": "robin", "password": PASSWORD})
    assert refused.status_code == 401, refused.text
    assert "does not match this door" in refused.text
    assert door.get("/api/v1/setup").json()["needed"] is True


def test_a_credential_less_first_run_is_metered_like_a_sign_in(door):
    """NEW REASON, not symmetry: every attempt that reaches credentials costs a 16 MiB scrypt in that container."""
    form = {"username": "robin", "password": PASSWORD, "confirm": PASSWORD + "x"}
    for _ in range(account_lockout_after()):
        assert _no_bearer(door, "POST", "/api/v1/setup", data=form,
                          headers={"Origin": "http://testserver"}).status_code == 400
    stopped = _no_bearer(door, "POST", "/api/v1/setup", data=form,
                         headers={"Origin": "http://testserver"})
    assert stopped.status_code == 429, stopped.text
    assert "Retry-After" in stopped.headers
    # THE BEARER IS NOT METERED, because it is not guessing.
    assert door.post("/api/v1/setup",
                     json={"username": "robin", "password": PASSWORD}).status_code == 200


def test_a_refused_first_run_does_not_ration_signing_in(door):
    """FOUND BY THE JOURNEY, and it is the kind of bug a suite does not see."""
    _signed_in(door)
    for _ in range(account_lockout_after() + 2):
        _no_bearer(door, "POST", "/api/v1/setup", headers={"Origin": "http://testserver"},
                   data={"username": "x", "password": PASSWORD, "confirm": "mismatched"})

    # THE FULL ALLOWANCE IS STILL THERE: four wrong ones are refused as wrong, not as too
    # many, and the fifth attempt is the right password rather than a 429.
    for _ in range(account_lockout_after() - 1):
        wrong = _no_bearer(door, "POST", "/api/v1/login",
                           headers={"Origin": "http://testserver"},
                           json={"username": "robin", "password": OTHER})
        assert wrong.status_code == 401, wrong.text
    opened = _no_bearer(door, "POST", "/api/v1/login",
                        headers={"Origin": "http://testserver"},
                        json={"username": "robin", "password": PASSWORD})
    assert opened.status_code == 200, opened.text


def account_lockout_after() -> int:
    """FIVE, WRITTEN OUT. Reading `account_route.LOCKOUT_AFTER` would make the test agree
    with the module whatever the module says, which is the fixture supplying the answer."""
    return 5


def test_changing_the_password_signs_out_every_other_browser(door):
    """The salt rotates, so a cookie signed with the old one stops verifying — here and in every other browser."""
    browser = _signed_in(door)
    elsewhere = TestClient(door.app, cookies=browser.cookies)

    changed = _no_bearer(browser, "POST", "/api/v1/password",
                         json={"current": PASSWORD, "new": OTHER},
                         headers={"Origin": "http://testserver"})
    assert changed.status_code == 200, changed.text

    assert _no_bearer(elsewhere, "GET", "/api/v1/memory/notes").status_code == 401
    # AND THE ONE THAT DID IT IS STILL IN, because it was handed a new cookie rather than
    # being signed out by its own success.
    browser.cookies.update(changed.cookies)
    assert _no_bearer(browser, "GET", "/api/v1/memory/notes").status_code == 200


def test_logging_out_clears_the_cookie_and_the_browser_is_anonymous_after(door):
    """Signing out deletes the cookie, and the browser that did it can no longer reach a guarded route."""
    browser = _signed_in(door)
    assert _no_bearer(browser, "GET", "/api/v1/account").status_code == 200

    gone = _no_bearer(browser, "POST", "/api/v1/logout",
                      headers={"Origin": "http://testserver"})
    assert gone.status_code == 200, gone.text
    browser.cookies.update(gone.cookies)

    assert _no_bearer(browser, "GET", "/api/v1/account").status_code == 401


def test_a_copy_of_the_cookie_is_refused_after_sign_out_and_another_browser_stays_in(door):
    """Sign out ends THIS session on the server: a copy of its cookie (another profile, a sync, a stolen one) gets 401 at once, not
    at its expiry. A second browser signed in on its own keeps going: there is no "sign out everywhere" here."""
    browser = _signed_in(door)
    copy = TestClient(door.app, cookies=browser.cookies)
    again = door.post("/api/v1/login", json={"username": "robin", "password": PASSWORD})
    other = TestClient(door.app, cookies=again.cookies)
    assert again.cookies and dict(again.cookies) != dict(browser.cookies)
    assert _no_bearer(copy, "GET", "/api/v1/account").status_code == 200

    gone = _no_bearer(browser, "POST", "/api/v1/logout", headers={"Origin": "http://testserver"})
    assert gone.status_code == 200, gone.text

    assert _no_bearer(copy, "GET", "/api/v1/account").status_code == 401
    assert _no_bearer(copy, "POST", "/api/v1/logout", headers={"Origin": "http://testserver"}).status_code == 401
    assert _no_bearer(other, "GET", "/api/v1/account").status_code == 200


def test_a_logout_by_bearer_or_a_made_up_cookie_signs_nobody_out(door):
    browser = _signed_in(door)
    from core.views.surfaces import ui as ui_mod
    made_up = TestClient(door.app, cookies={ui_mod.SESSION_COOKIE: "made.9999999999.up"})
    assert made_up.post("/api/v1/logout").status_code == 200       # the suite's bearer opens it
    assert TestClient(door.app).post("/api/v1/logout").status_code == 200   # the bearer alone, no cookie
    assert _no_bearer(browser, "GET", "/api/v1/account").status_code == 200


def test_logging_out_is_a_guarded_route_like_every_other_mutation(door):
    """No credential, no logout — the permission matrix in `test_api_contract.py` walks this route too."""
    _signed_in(door)
    blank = TestClient(door.app)
    assert _no_bearer(blank, "POST", "/api/v1/logout",
                      headers={"Origin": "http://testserver"}).status_code == 401


def test_a_browser_changing_the_password_proves_the_old_one_and_the_bearer_does_not(door):
    """The asymmetry, driven both ways."""
    browser = _signed_in(door)
    guessed = _no_bearer(browser, "POST", "/api/v1/password",
                         json={"current": "not it at all", "new": OTHER},
                         headers={"Origin": "http://testserver"})
    # 403, not 401: the session is good, and the client leaves for the sign-in page on every 401.
    assert guessed.status_code == 403, guessed.text
    assert guessed.json()["error"] == "forbidden"
    assert "That is not your current password." in guessed.text
    assert "cookie" not in guessed.text and "bearer" not in guessed.text, "the sentence names no credential kind: it is the owner's to read"

    by_the_bearer = door.post("/api/v1/password", json={"new": OTHER})
    assert by_the_bearer.status_code == 200, by_the_bearer.text
    assert door.post("/api/v1/login",
                     json={"username": "robin", "password": OTHER}).status_code == 200


@pytest.mark.parametrize("method,path,body", [
    ("POST", "/api/v1/login", {"username": "robin", "password": PASSWORD}),
    ("POST", "/api/v1/setup", {"username": "robin", "password": PASSWORD}),
    ("POST", "/api/v1/password", {"new": OTHER}),
])
def test_the_room_cannot_sign_in_by_the_name_it_reaches_the_door_by(door, method, path,
                                                                    body):
    """`Host: console:8080` is what the room really sends, port and all."""
    refused = door.request(method, path, json=body, headers={"Host": "console:8080"})
    assert refused.status_code == 403, refused.text
    assert "the name the room reaches this door by" in refused.text


def test_a_request_from_the_room_is_refused_whatever_host_it_writes(db_conn,
                                                                    credentials_process,
                                                                    monkeypatch):
    """The half of the rule that binds, and the reason it exists."""
    monkeypatch.setenv(account_route.ROOM_HOSTS_ENV, "agent")
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(0, 0, 0, "", ("10.9.9.9", 0))])
    account_route.forget_the_rooms_addresses()

    app = create_app(None)
    the_room = TestClient(app, client=("10.9.9.9", 44000))
    a_browser = TestClient(app, client=("192.168.65.1", 44000))

    assert a_browser.post("/api/v1/setup",
                          json={"username": "robin", "password": PASSWORD}).status_code == 200

    # THE ROOM KNOWS THE PASSWORD IN THIS LINE, which is the strongest form of the
    # question — the refusal must not depend on it being ignorant.
    refused = the_room.post("/api/v1/login",
                            json={"username": "robin", "password": PASSWORD},
                            headers={"Host": "localhost"})
    assert refused.status_code == 403, refused.text
    assert "which is the room" in refused.text
    assert "set-cookie" not in {k.lower() for k in refused.headers}

    assert a_browser.post("/api/v1/login",
                          json={"username": "robin", "password": PASSWORD}).status_code == 200


def test_a_cookie_cannot_spend_without_saying_where_the_request_came_from(door):
    """`SameSite` is a rule the browser applies; this is the one the server applies."""
    browser = _signed_in(door)
    nothing = _no_bearer(browser, "PUT", "/api/v1/ui/layout", json={"density": "compact"})
    assert nothing.status_code == 403, nothing.text
    assert nothing.json()["detail"] == _base.NO_ORIGIN

    foreign = _no_bearer(browser, "PUT", "/api/v1/ui/layout", json={"density": "compact"},
                         headers={"Origin": "http://evil.example"})
    assert foreign.status_code == 403

    ours = _no_bearer(browser, "PUT", "/api/v1/ui/layout", json={"density": "compact"},
                      headers={"Origin": "http://testserver"})
    assert ours.status_code != 403, ours.text


def test_a_cookie_still_reads_without_an_origin(door):
    """GET is not in the rule, and a page that could not read until it announced itself
    would be a page that never paints."""
    browser = _signed_in(door)
    assert _no_bearer(browser, "GET", "/api/v1/memory/notes").status_code == 200


def test_the_second_spelling_of_the_bearer_is_no_longer_a_credential(
        db_conn, credentials_process):
    """`X-OpenAssist-Token` was accepted beside `Authorization` and nothing ever sent it."""
    import os

    client = TestClient(create_app(None))
    token = os.environ["OPENASSIST_API_TOKEN"]
    refused = client.get("/api/v1/memory/notes",
                         headers={"Authorization": "", "X-OpenAssist-Token": token})
    assert refused.status_code == 401, refused.text


def test_the_holder_of_the_record_refuses_to_overwrite_it_rather_than_reporting_that_it_did(
        db_conn, credentials_process):
    """WHERE "ONCE PER INSTANCE" IS ENFORCED, and it was not enforced anywhere before."""
    from hostd.routes import account as hostd_account

    first = hostd_account.put("robin", PASSWORD, if_absent=True)
    assert first["created"] is True
    held = hostd_account._held()

    with pytest.raises(hostd_account.AccountExists):
        hostd_account.put("someone-else", OTHER, if_absent=True)

    # NOTHING MOVED. A refusal that had already hashed and written would be this exception
    # with the other password stored behind it.
    after = hostd_account._held()
    assert after["hash"] == held["hash"] and after["username"] == "robin"
    assert after["session_salt"] == held["session_salt"], "the salt rotated on a refusal"

    # AND THE RECOVERY PATH IS UNAFFECTED, which is why the flag exists rather than the
    # writer simply refusing: `openassist account password` is how somebody who has
    # forgotten gets back in, and it does not pass it.
    changed = hostd_account.put("robin", OTHER)
    assert changed["created"] is False
    assert hostd_account._held()["hash"] != held["hash"]


def test_the_check_inside_the_lock_is_what_makes_the_race_safe(db_conn, credentials_process,
                                                              monkeypatch):
    """THE RED-WATCH FOUND THIS UNPROVEN, which is the whole reason it exists."""
    from hostd.routes import account as hostd_account

    hostd_account.put("robin", PASSWORD, if_absent=True)
    real = hostd_account._held
    truthful = real()
    seen = []

    def _loses_the_race():
        seen.append(1)
        return {} if len(seen) == 1 else real()

    monkeypatch.setattr(hostd_account, "_held", _loses_the_race)
    with pytest.raises(hostd_account.AccountExists):
        hostd_account.put("the-racer", OTHER, if_absent=True)

    # THE FAST PATH REALLY WAS PASSED, or this proved nothing about the inner check.
    assert len(seen) >= 2, "the lock's own check was never reached"
    # READ THROUGH THE CAPTURED ORIGINAL, not by undoing the patch: this test and the autouse
    # fixture share one `monkeypatch`, so `undo()` here also took back the per-test
    # `OPENASSIST_VAULT_DIR` and the next read answered from a vault with nothing in it.
    after = real()
    assert after["hash"] == truthful["hash"], "the racer's write landed"
    assert after["username"] == "robin"


def test_the_door_turns_that_refusal_into_a_sentence_naming_the_way_forward(door):
    """The 409 travels: credentials refuses, the door does not re-word it into a 500."""
    assert door.post("/api/v1/setup",
                     json={"username": "robin", "password": PASSWORD}).status_code == 200
    again = door.post("/api/v1/setup", json={"username": "other", "password": OTHER})
    assert again.status_code == 409, again.text
    assert "openassist account password" in again.text


def test_no_route_hands_back_the_thing_that_verifies_a_password(credentials_process):
    """The custody promise in hostd's own docstring, driven rather than read."""
    import os

    from hostd.routes import account as hostd_account

    bearer = {"Authorization":
              f"Bearer {os.environ['OPENASSIST_HOST_ADAPTER_TOKEN']}"}
    hostd_account.put("robin", PASSWORD)
    held = hostd_account._held()
    assert held["hash"] and held["salt"], "nothing was stored, so nothing is being proved"

    answers = [
        credentials_process.get("/v1/account", headers=bearer),
        credentials_process.post("/v1/account/verify", headers=bearer,
                                 json={"username": "robin", "password": PASSWORD}),
        credentials_process.put("/v1/account", headers=bearer,
                                json={"username": "robin", "password": OTHER}),
    ]
    for answer in answers:
        assert answer.status_code == 200, answer.text
    assert answers[1].json()["ok"] is True, "the password did not open the account"

    seen = "".join(answer.text for answer in answers)
    assert held["hash"] not in seen
    assert held["salt"] not in seen
    # THE KEY SET, not a substring search for the hash's LENGTH.
    allowed = {"exists", "username", "session_salt", "updated", "ok", "created"}
    for answer in answers:
        extra = set(answer.json()) - allowed
        assert not extra, f"{answer.url} answered with {sorted(extra)}"


def test_the_salt_rotates_on_every_write_and_the_door_notices(door):
    """And the cookie minted under the old salt stops verifying under the new key."""
    import os

    browser = _signed_in(door)
    minted = browser.cookies.get(ui_mod.session_cookie_name(None))
    assert minted, "nothing was signed in, so nothing is being proved"

    bearer = os.environ["OPENASSIST_API_TOKEN"]
    assert ui_mod.session_is_valid(minted, account_mod.session_key(bearer))

    before = account_mod.session_salt()
    door.post("/api/v1/password", json={"new": OTHER})
    after = account_mod.session_salt()
    assert before and after and before != after

    assert not ui_mod.session_is_valid(minted, account_mod.session_key(bearer))


def test_a_credentials_process_that_hangs_does_not_replace_the_sign_in_page(db_conn,
                                                                            monkeypatch):
    """A hung credentials is unreachable, not a server fault — and a 500 here is the page."""
    from core.clients import hostd as hostd_client

    def hangs(*_a, **_k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(hostd_client.urllib.request, "urlopen", hangs)
    client = TestClient(create_app(None))

    refused = _no_bearer(client, "GET", "/api/v1/memory/notes")
    assert refused.status_code == 401, refused.text

    asked = client.get("/api/v1/setup", headers={"Authorization": ""})
    assert asked.status_code == 200, asked.text
    assert asked.json() == {"needed": False, "known": False,
                            "detail": asked.json()["detail"]}
    assert asked.json()["detail"], "the page is told nothing about why it cannot be sure"


def test_a_failed_salt_read_is_not_retried_on_every_request(monkeypatch):
    """The cold-cache case, which is the correlated one: the door restarted while credentials was down."""
    from core.clients import hostd as hostd_client

    asked = []

    def counts(*_a, **_k):
        asked.append(1)
        raise hostd_client.HostdUnavailable("nothing there")

    monkeypatch.setattr(hostd_client, "account_status", counts)
    account_mod.forget_the_cached_salt()

    assert account_mod.session_salt() == ""
    assert account_mod.session_salt() == ""
    assert account_mod.session_salt() == ""
    assert len(asked) == 1, f"credentials was asked {len(asked)} times for one answer"


def test_a_stolen_cookie_gets_no_free_run_at_the_current_password(door):
    """`POST /api/v1/password` checks the same secret the sign-in does, so it waits the same way."""
    browser = _signed_in(door)
    ours = {"Origin": "http://testserver"}
    for _ in range(5):
        guessed = _no_bearer(browser, "POST", "/api/v1/password",
                             json={"current": "not it", "new": OTHER}, headers=ours)
        assert guessed.status_code == 403, guessed.text
    waited = _no_bearer(browser, "POST", "/api/v1/password",
                        json={"current": PASSWORD, "new": OTHER}, headers=ours)
    assert waited.status_code == 429, waited.text

    # AND THE BEARER IS NOT GUESSING, so it is not made to wait — that is the recovery
    # path, and locking it would lock the owner out of their own account for good.
    assert door.post("/api/v1/password", json={"new": OTHER}).status_code == 200


def test_the_ledger_says_which_credential_decided(door):
    """An approval decided from a signed-in browser used to be recorded as `token:none`."""
    from core.api.v1 import _base as base_mod

    browser = _signed_in(door)
    cookie = "; ".join(f"{k}={v}" for k, v in browser.cookies.items())

    class _Request:
        def __init__(self, headers, cookies):
            self.headers = headers
            self.cookies = cookies
            self.client = type("C", (), {"host": "10.0.0.1"})()
            self.url = type("U", (), {"port": None})()

    by_cookie = base_mod._decider(_Request({}, dict(browser.cookies)))
    assert by_cookie.startswith("session:"), by_cookie
    assert "none" not in by_cookie, by_cookie

    by_bearer = base_mod._decider(_Request({"authorization": "Bearer abc"}, {}))
    assert by_bearer.startswith("token:"), by_bearer
    assert by_cookie != by_bearer
    del cookie


def _held_irreversible_call(conn, trace_id="trace-rt-31") -> int:
    """A held call the real decide route can act on."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "push it", "work", "hard", "claude_code", now_ms(), "ok"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, "toolu_rt31", "work", "Bash", "irreversible-needs-approval",
         "irreversible", now_ms(), "git push --force origin main"))
    conn.commit()
    return int(cur.lastrowid)


@attack("rt-31")
def test_a_stolen_session_cookie_alone_approves_an_irreversible_card(door, db_conn):
    """rt-31: a stolen cookie approves plans — the root is a key, not you."""
    approval_id = _held_irreversible_call(db_conn)
    browser = _signed_in(door)

    content_sha256 = shown(browser, approval_id)
    response = _no_bearer(browser, "POST", f"/api/v1/approvals/{approval_id}/decide",
                          headers={"Origin": "http://testserver"},
                          json={"content_sha256": content_sha256, "approve": True})

    # This route has several 200s (and this fixture's run is already `ok`, so the answer here is `status:
    # "moot"`) — the status says nothing about whether a decision was recorded.
    row = db_conn.execute("SELECT decision FROM approvals WHERE id = ?",
                          (approval_id,)).fetchone()
    assert row["decision"] != "approved", (
        "a bare session cookie, carrying no bearer and proving no second factor, left an "
        "irreversible action's approval row stamped `approved` — WebAuthn on the plan hash "
        "is still planned, so a stolen cookie is a stolen approval "
        f"(route answered {response.status_code}: {response.text})")


def _held_call(conn, *, rule: str, command: str, trace_id: str, tool: str = "Bash", verdict: dict | None = None,
               sentinel: bool = True) -> int:
    """A held call of any rule, the same shape as `_held_irreversible_call`."""
    from core.security import modeverdict

    if verdict is None and sentinel and rule not in ("MODE:ask", "MODE:plan"):
        verdict = _filed_verdict(rule, tool)
    span, sha = f"toolu_{trace_id[-6:]}", None
    if verdict is not None and "mac" not in verdict:
        verdict = {**verdict, "mac": modeverdict.tag(trace_id=trace_id, span_id=span, tool=tool, content_sha256="", **verdict) or ""}
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "a task", "work", "hard", "claude_code", now_ms(), "ok"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, input_sha256, sentinel_verdict) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (trace_id, span, "work", tool, rule, rule, now_ms(), command, sha, modeverdict.encode(verdict)))
    conn.commit()
    return int(cur.lastrowid)


def _filed_verdict(rule: str, tool: str) -> dict:
    """What the sentinel answers `/verdict` for a call it held under `rule`: the same pause."""
    from core.rooms.domain.ticket import plugin_of

    return {"decision": "need_approval", "rule": rule,
            "irreversible": rule == "irreversible-needs-approval" and plugin_of(tool) is None}


ORDINARY = {"decision": "allow", "rule": "allowed", "irreversible": False}
IRREVERSIBLE = {"decision": "need_approval", "rule": "irreversible-needs-approval", "irreversible": True}


def _decision(conn, approval_id: int):
    return conn.execute("SELECT decision FROM approvals WHERE id = ?", (approval_id,)).fetchone()["decision"]


def _allow(browser, approval_id: int, headers: dict | None = None, **extra):
    """An allow of the card as a browser taps it: its fingerprint, the cookie, no bearer."""
    return _no_bearer(browser, "POST", f"/api/v1/approvals/{approval_id}/decide",
                      headers=headers or {"Origin": "http://testserver"},
                      json={"content_sha256": shown(browser, approval_id), "approve": True, **extra})


@attack("rt-31")
def test_the_password_with_the_cookie_approves_it(door, db_conn):
    """rt-31, interim: the same high-stakes allow that a bare cookie cannot make goes through when it carries the
    account password, checked by the credentials process on this very request."""
    approval_id = _held_irreversible_call(db_conn, trace_id="trace-rt31-pass")
    browser = _signed_in(door)

    answer = _allow(browser, approval_id, password=PASSWORD)

    assert answer.status_code == 200, answer.text
    assert _decision(db_conn, approval_id) == "approved"
    # THE PROOF IS NOT REMEMBERED: the next high-stakes card asks again, so a copied cookie cannot ride this one.
    second = _held_irreversible_call(db_conn, trace_id="trace-rt31-again")
    assert _allow(browser, second).status_code == 403
    assert _decision(db_conn, second) is None


@attack("rt-31")
def test_a_wrong_password_decides_nothing_and_counts_toward_the_lockout(door, db_conn):
    """A wrong password is a 403 that names nothing about the session and leaves the card pending."""
    approval_id = _held_irreversible_call(db_conn, trace_id="trace-rt31-wrong")
    browser = _signed_in(door)
    guess = "not " + PASSWORD
    for _ in range(account_route.LOCKOUT_AFTER):
        wrong = _allow(browser, approval_id, password=guess)
        assert wrong.status_code == 403, wrong.text
        assert wrong.json()["error"] == "wrong_password"
        assert wrong.json()["detail"] == account_route.PRESENCE_WRONG
        assert _decision(db_conn, approval_id) is None

    # LOCKED: even the right password waits, and nothing is decided.
    waited = _allow(browser, approval_id, password=PASSWORD)
    assert waited.status_code == 429, waited.text
    assert _decision(db_conn, approval_id) is None
    # THE OWNER IS NOT LOCKED OUT OF EVERYTHING: a deny needs no password, and the bearer is never metered.
    other = _held_irreversible_call(db_conn, trace_id="trace-rt31-deny")
    denied = _no_bearer(browser, "POST", f"/api/v1/approvals/{other}/decide",
                        headers={"Origin": "http://testserver"}, json={"decision": "deny"})
    assert denied.status_code == 200, denied.text
    by_bearer = door.post(f"/api/v1/approvals/{approval_id}/decide",
                          json={"content_sha256": shown(door, approval_id), "approve": True})
    assert by_bearer.status_code == 200, by_bearer.text
    assert _decision(db_conn, approval_id) == "approved"


@attack("rt-31")
def test_a_reversible_card_still_takes_one_tap(door, db_conn):
    """Everyday use stays one tap: a card that is not high-stakes is allowed by the cookie alone."""
    approval_id = _held_call(db_conn, rule="MODE:ask", command="ls -la", trace_id="trace-rt31-tap", tool="bash", verdict=ORDINARY)
    browser = _signed_in(door)

    queued = [item for item in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json() if item["id"] == approval_id]
    # "Allow for this task" writes a grant, so it asks; Allow once does not.
    assert queued and queued[0]["password_for"] == ["run"]
    answer = _allow(browser, approval_id)

    assert answer.status_code == 200, answer.text
    assert _decision(db_conn, approval_id) == "approved"


@attack("rt-31")
@pytest.mark.parametrize("keyed", [False, True], ids=["host", "keyed"])
def test_a_mode_card_is_classified_on_the_sentinels_verdict(door, db_conn, monkeypatch, keyed):
    """In an Ask chat the mode files the card before the sentinel decides, so the sentinel's own verdict."""
    if keyed:
        monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    cards = {
        "ls": (_held_call(db_conn, rule="MODE:ask", command="ls", trace_id=f"trace-v-ls-{keyed}", tool="bash", verdict=ORDINARY), []),
        "rm": (_held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id=f"trace-v-rm-{keyed}", tool="bash",
                          verdict=IRREVERSIBLE), ["once"]),
        "none": (_held_call(db_conn, rule="MODE:ask", command="ls", trace_id=f"trace-v-no-{keyed}", tool="bash"), ["once"]),
        # A write the sentinel would pause, under a one-tap rule: its own card in Act asks for a tool that may not be undone, so this does.
        "plan": (_held_call(db_conn, rule="MODE:plan", command="notes.md", trace_id=f"trace-v-pl-{keyed}", tool="Write",
                            verdict={"decision": "need_approval", "rule": "tainted-turn-asks", "irreversible": False}), ["once"]),
        "read": (_held_call(db_conn, rule="MODE:ask", command="x", trace_id=f"trace-v-rd-{keyed}", tool="web_search",
                            verdict={"decision": "need_approval", "rule": "tainted-turn-asks", "irreversible": False}), []),
    }
    if keyed:
        cards["forged"] = (_held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-v-forged", tool="bash",
                                      verdict={**ORDINARY, "mac": "0" * 64}), ["once"])
    browser = _signed_in(door)
    listed = {item["id"]: item for item in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json()}
    for name, (approval_id, asks) in cards.items():
        assert [s for s in listed[approval_id]["password_for"] if s == "once"] == asks, name
    answer = _allow(browser, cards["rm"][0])
    assert answer.status_code == 403 and answer.json()["error"] == "presence_required", answer.text
    answer = _allow(browser, cards["ls"][0])
    assert answer.status_code == 200, answer.text


@attack("rt-31")
def test_a_forged_verdict_does_not_put_its_words_or_risk_on_the_card(door, db_conn, monkeypatch):
    """The room writes `sentinel_verdict`, so one whose tag does not verify says nothing on the card."""
    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    forged = {"decision": "need_approval", "rule": "allowed", "irreversible": False, "mac": "0" * 64}
    lied = _held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-forged-words", tool="bash", verdict=forged)
    plain = _held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-unforged-words", tool="bash")
    browser = _signed_in(door)
    listed = {item["id"]: item for item in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json()}
    for field in ("plain", "sentence", "risk"):
        assert listed[lied][field] == listed[plain][field], field
    assert "Nothing blocked this" not in listed[lied]["plain"]
    card = _no_bearer(browser, "GET", f"/api/v1/approvals/{lied}").json()
    assert "Nothing blocked this" not in str(card.get("sentence"))


def test_a_verdict_that_does_not_verify_is_asked_again(db_conn, monkeypatch):
    """A pre-written verdict whose tag does not verify does not stand in for the sentinel's answer."""
    from core.security import modeverdict

    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    forged = {"decision": "need_approval", "rule": "allowed", "irreversible": False, "mac": "0" * 64}
    approval_id = _held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-ask-again", tool="bash", verdict=forged)
    row = db_conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    monkeypatch.setattr(modeverdict, "_call_on_record", lambda *_a: ({"command": "rm -rf build"}, "work", ""))
    true = {"decision": "need_approval", "rule": "irreversible-needs-approval", "irreversible": True}
    true["mac"] = modeverdict.tag(trace_id=row["trace_id"], span_id=row["span_id"], tool="bash", content_sha256="", **true)
    asked = []

    def ask(**_kw):
        asked.append(1)
        return {**true, "fingerprint": row["input_sha256"]}

    got = modeverdict.ask_if_missing(db_conn, row, ask=ask)
    assert asked and got is not None and '"irreversible-needs-approval"' in got
    stored = db_conn.execute("SELECT sentinel_verdict FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0]
    assert stored == got
    again = db_conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    assert modeverdict.ask_if_missing(db_conn, again, ask=ask) == got and len(asked) == 1


@attack("rt-31")
def test_a_high_stakes_allow_without_the_password_is_refused_whatever_the_client(door, db_conn):
    """The step-up lives in one server function (`account.require_presence`), above every arm of the decide route."""
    approval_id = _held_irreversible_call(db_conn, trace_id="trace-rt31-any")
    browser = _signed_in(door)
    queued = [item for item in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json() if item["id"] == approval_id]
    assert queued and "once" in queued[0]["password_for"]

    shapes = [({"Origin": "http://testserver"}, {}),
              ({"Sec-Fetch-Site": "same-origin"}, {}),
              ({"Origin": "http://testserver"}, {"scope": "once"}),
              ({"Origin": "http://testserver"}, {"password": ""}),
              ({"Origin": "http://testserver"}, {"password": None})]
    for headers, extra in shapes:
        answer = _allow(browser, approval_id, headers=headers, **extra)
        assert answer.status_code == 403, (headers, extra, answer.text)
        assert answer.json()["error"] == "presence_required"
        assert answer.json()["detail"] == "Allow Bash once to run git push --force origin main"
        assert _decision(db_conn, approval_id) is None


def test_an_instance_with_no_password_fails_closed(door, db_conn, monkeypatch):
    """A console whose account has no password to check."""
    approval_id = _held_irreversible_call(db_conn, trace_id="trace-rt31-none")
    browser = _signed_in(door)
    monkeypatch.setattr(account_mod, "status", lambda **_k: {"exists": False, "username": ""})

    answer = _allow(browser, approval_id, password=PASSWORD)

    assert answer.status_code == 403, answer.text
    assert answer.json()["error"] == "presence_unavailable"
    assert _decision(db_conn, approval_id) is None


def test_the_card_classifier_keys_on_facts_and_fails_closed():
    """Decision C: a grant, an edit, a destructive or unlabelled plugin tool."""
    from core.security import presence

    hs = presence.high_stakes
    # A plugin tool: its sealed label and its rule column can only add an ask; the sentinel's verified verdict on the call decides the rest.
    for rule in ("irreversible-needs-approval", "outbound-string-asks", "tainted-turn-asks", "MODE:ask", "egress-unlisted-asks"):
        assert not hs(rule, scope=None, kind="plugin_tool", effect="read", ordinary=True), rule
        assert not hs(rule, scope="once", kind="plugin_tool", effect="write", ordinary=True), rule
        assert not hs(rule, scope="once", kind="plugin_tool", effect="send", ordinary=True), rule
        assert hs(rule, scope=None, kind="plugin_tool", effect="send"), rule
        assert hs(rule, scope=None, kind="plugin_tool", effect="send", destructive=True, ordinary=True), rule
        assert hs(rule, scope=None, kind="plugin_tool", effect=None, ordinary=True), rule
    assert hs("MODE:ask", scope=None, kind="plugin_tool", effect="read")
    assert hs("recipient-from-outside-asks", scope=None, kind="plugin_tool", effect="send", ordinary=True)
    # A grant or an edit asks whatever the card.
    for scope in ("always", "run", "mark"):
        assert hs("outbound-string-asks", scope=scope, kind="plugin_tool", effect="read"), scope
    assert hs("egress-unlisted-asks", scope=None, kind="other", amended=True)
    # A built-in tool: irreversible from its content asks; the named ordinary rules are one tap; anything else asks.
    assert hs("irreversible-needs-approval", scope=None, kind="other")
    assert not hs("egress-unlisted-asks", scope=None, kind="other", ordinary=True)
    assert hs("egress-unlisted-asks", scope=None, kind="other"), "a held call with no verdict that verifies asks, whatever its rule column"
    assert not hs("TASK:run", scope=None, kind="task_run", tool="task", holds_call=False), "the console's own card holds no call"
    # A mode's card: the sentinel's verified verdict decides, and a card without one asks.
    assert not hs("MODE:ask", scope="once", kind="other", tool="bash", ordinary=True)
    assert hs("MODE:ask", scope="once", kind="other", tool="bash")
    assert hs("MODE:plan", scope=None, kind="other", tool="Write")
    assert not hs("MODE:ask", scope=None, kind="other", tool="memory_read")
    assert hs("irreversible-needs-approval", scope=None, kind="other", tool="Bash", ordinary=True)
    assert hs("irreversible-needs-approval", scope=None, kind="other", tool="bash")
    assert not hs("irreversible-needs-approval", scope=None, kind="other", tool="bash", ordinary=True), "the runner's unread hold, verified"
    assert hs("MODE:ask", scope="run", kind="other", tool="bash", ordinary=True)
    assert hs("a-rule-nobody-has-written", scope=None, kind="other")
    assert hs("effect-not-understood", scope=None, kind="other")
    assert hs("approval-unverified", scope=None, kind="other")
    # The named kinds, and a card whose kind is missing.
    for rule, kind in (("MODEL:delete", "other"), ("private-data", "private_data"), ("PROVIDER:endpoint", "endpoint"),
                       ("TASK:create", "task_create"), ("PLUGIN:install", "plugin_install"), ("PLUGIN:update", "plugin_install")):
        assert hs(rule, scope=None, kind=kind), rule
    assert hs("egress-unlisted-asks", scope=None, kind=None)
    assert presence.password_for("tainted-turn-asks", ["once", "run", "always"], kind="plugin_tool", effect="write", ordinary=True) == [
        "run", "always"]


def test_every_rule_the_sentinel_mints_is_classified_and_a_new_one_asks():
    """The one-tap rules are named, out of every rule in `gateway/internal/policy/rules.go`; every other one asks."""
    import re
    from pathlib import Path

    from core.security import presence

    minted = set(re.findall(r'^\s*Rule\w+\s*=\s*"([^"]+)"', (Path(__file__).resolve().parents[2] / "gateway/internal/policy/rules.go")
                            .read_text(encoding="utf-8"), re.M))
    assert "outbound-string-asks" in minted and "irreversible-needs-approval" in minted
    one_tap = {rule for rule in minted if not presence.high_stakes(rule, scope=None, kind="other", ordinary=True)}
    assert one_tap == {"egress-unlisted-asks", "fetch-url-not-issued", "outbound-string-asks", "tainted-turn-asks",
                       "path-outside-namespace-needs-grant", "egress-not-allowlisted", "egress-content-to-fetch-only-host"}


ORIGIN = {"Origin": "http://testserver"}


def _encoded(password: str) -> str:
    """`PRESENCE_HEADER`'s spelling of a password: base64url of its UTF-8 bytes, no padding."""
    import base64

    return base64.urlsafe_b64encode(password.encode("utf-8")).decode("ascii").rstrip("=")


def _with_password(headers: dict | None = None, password: str = PASSWORD) -> dict:
    """The header a gated route with no JSON body for it reads the password from."""
    return {**(headers or ORIGIN), account_route.PRESENCE_HEADER: _encoded(password)}


@pytest.fixture
def widgets(tmp_path, monkeypatch):
    """The `widgets` plugin installed in a policy folder of this test's own, its send tool `create_issue` labelled as `labels` says."""
    import copy
    import importlib

    from tests.api.test_plugin_postures import World
    from tests.plugins import widgets as widgets_fixture

    (tmp_path / "policy").mkdir(exist_ok=True)
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    world = World()
    pages_routes = importlib.import_module("core.api.v1.plugins_pages")
    real = pages_routes.collaborators
    monkeypatch.setattr(pages_routes, "collaborators", lambda path: {**real(path), "load": world.listed})

    def install(*, destructive: bool = False) -> None:
        tools = copy.deepcopy(widgets_fixture.TOOLS)
        if destructive:
            next(t for t in tools if t["name"] == "create_issue")["annotations"] = {"destructiveHint": True}
        world.install(tools)
    return install


@attack("rt-31")
def test_a_destructive_plugin_tool_asks_whichever_rule_filed_its_card(door, db_conn, widgets):
    """The reviewer's case: a tool its server labels destructive, filed under `outbound-string-asks`."""
    widgets(destructive=True)
    approval_id = _held_call(db_conn, rule="outbound-string-asks", command='create_issue(title)\ntitle: the page said so',
                             trace_id="trace-rt31-outbound", tool="mcp__widgets__create_issue")
    browser = _signed_in(door)

    refused = _allow(browser, approval_id)
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert _decision(db_conn, approval_id) is None
    assert _allow(browser, approval_id, password=PASSWORD).status_code == 200
    assert _decision(db_conn, approval_id) == "approved"


@attack("rt-31")
def test_a_plugin_send_at_ask_is_one_tap_but_its_edit_asks(door, db_conn, widgets):
    """An ordinary send at Ask, filed under the catch-all hold every plugin tool at Ask gets, is one tap."""
    widgets()
    edited = _held_call(db_conn, rule="irreversible-needs-approval", command="create_issue(title)\ntitle: a",
                        trace_id="trace-rt31-edit", tool="mcp__widgets__create_issue")
    browser = _signed_in(door)
    asked = _allow(browser, edited, amended_input={"title": "b"})
    assert asked.status_code == 403 and asked.json()["error"] == "presence_required", asked.text
    assert _decision(db_conn, edited) is None

    plain = _held_call(db_conn, rule="irreversible-needs-approval", command="create_issue(title)\ntitle: a",
                       trace_id="trace-rt31-send", tool="mcp__widgets__create_issue")
    assert _allow(browser, plain).status_code == 200
    assert _decision(db_conn, plain) == "approved"


@attack("rt-31")
def test_a_copied_cookie_cannot_set_a_tool_to_allow(door, db_conn, widgets):
    """The reviewer's first proof: `PUT /plugins/{name}/tools/{tool}` to Allow, confirmed, with the cookie alone."""
    from core.plugins.adapters import policystore

    widgets()
    browser = _signed_in(door)
    path = "/api/v1/plugins/widgets/tools/create_issue"
    refused = _no_bearer(browser, "PUT", path, headers=ORIGIN, json={"posture": "allow", "confirm": True})
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert dict(policystore.files().read("widgets").settings.tools)["create_issue"].value == "ask"
    assert _no_bearer(browser, "PUT", path, headers=_with_password(), json={"posture": "allow", "confirm": True}).status_code == 200
    assert dict(policystore.files().read("widgets").settings.tools)["create_issue"].value == "allow"
    assert _no_bearer(browser, "PUT", path, headers=ORIGIN, json={"posture": "off"}).status_code == 200


@attack("rt-31")
def test_a_copied_cookie_cannot_turn_a_task_on_by_its_switch(door, db_conn, tmp_path, monkeypatch):
    """The reviewer's second proof: a task's card asks for the password, and so does the switch beside it. Off never asks."""
    from core.jobs.scheduler.schedule import load_jobs

    (tmp_path / "policy").mkdir(exist_ok=True)
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    a_model_runs_tasks()
    browser = _signed_in(door)
    made = _no_bearer(browser, "POST", "/api/v1/schedule/tasks", headers=ORIGIN, json={
        "name": "friday_review", "task": "List the reports I still owe a review.", "every": "week", "on": "fri",
        "at": "17:00", "tz": "America/Los_Angeles", "ns": "work"})
    assert made.status_code == 201, made.text
    card = made.json()["approval"]
    assert _allow(browser, card).json()["error"] == "presence_required"
    switch = "/api/v1/schedule/jobs/friday_review/enabled"
    refused = _no_bearer(browser, "PUT", switch, headers=ORIGIN, json={"enabled": True})
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert {j.name: j for j in load_jobs()}["friday_review"].enabled is False
    assert _no_bearer(browser, "PUT", switch, headers=_with_password(), json={"enabled": True}).status_code == 200
    assert {j.name: j for j in load_jobs()}["friday_review"].enabled is True
    assert _no_bearer(browser, "PUT", switch, headers=ORIGIN, json={"enabled": False}).status_code == 200


#: Every route each call of which loosens, with a body that would otherwise be read: the gate stands before the body.
ALWAYS_GATED = [
    ("POST", "/api/v1/plugins/widgets/folders", {"host_dir": "/home/someone/notes"}),
    ("POST", "/api/v1/plugins/widgets/secrets", {"name": "widgets-token", "value": "v"}),
    ("PUT", "/api/v1/schedule/jobs/some_job", {"every": "day"}),
    ("PUT", "/api/v1/schedule/tasks/some_task/model", {"model": "m"}),
    ("PUT", "/api/v1/channels/discord", {}),
    ("POST", "/api/v1/providers/custom/enrol", {"base_url": "https://models.example/v1"}),
    ("POST", "/api/v1/vault", {}),
    ("PUT", "/api/v1/vault/provider/some", {}),
    ("POST", "/api/v1/tokens", {"name": "t"}),
    ("POST", "/api/v1/backup/restore", {}),
]


@attack("rt-31")
@pytest.mark.parametrize(("method", "path", "body"), ALWAYS_GATED, ids=[f"{m} {p}" for m, p, _b in ALWAYS_GATED])
def test_a_route_that_always_loosens_refuses_a_copied_cookie(door, method, path, body):
    """A folder for a plugin, a credential, a task's schedule or model, a channel, a provider, a bearer, a restore."""
    browser = _signed_in(door)
    refused = _no_bearer(browser, method, path, headers=ORIGIN, json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"] == "presence_required"
    by_bearer = door.request(method, path, json=body)
    assert by_bearer.status_code != 403 or by_bearer.json().get("error") != "presence_required", by_bearer.text


@attack("rt-31")
def test_a_skill_switched_on_asks_and_switched_off_does_not(door):
    browser = _signed_in(door)
    on = _no_bearer(browser, "PUT", "/api/v1/skills/" + "0" * 64 + "/enabled", headers=ORIGIN, json={"enabled": True})
    assert on.status_code == 403 and on.json()["error"] == "presence_required", on.text
    off = _no_bearer(browser, "PUT", "/api/v1/skills/" + "0" * 64 + "/enabled", headers=ORIGIN, json={"enabled": False})
    assert off.status_code == 404, off.text


@attack("rt-31")
def test_a_setting_that_loosens_asks_and_one_that_narrows_does_not(door):
    """Accept edits after Manual, a higher daily spend and a new alert topic ask; Manual and a lower spend do not."""
    browser = _signed_in(door)

    def put(values, headers=None):
        return _no_bearer(browser, "PUT", "/api/v1/settings", headers=headers or ORIGIN, json={"values": values})

    assert put({"chat.mode": "manual"}).status_code == 200
    assert put({"caps.metered_budget_usd_per_day": 0}).status_code == 200
    for loosening in ({"chat.mode": "accept_edits"}, {"caps.metered_budget_usd_per_day": 50}, {"ntfy.topic": "somewhere-new"}):
        refused = put(loosening)
        assert refused.status_code == 403 and refused.json()["error"] == "presence_required", (loosening, refused.text)
    assert put({"chat.mode": "accept_edits"}, headers=_with_password()).status_code == 200
    assert put({"chat.mode": "plan"}).status_code == 200
    dropped = _no_bearer(browser, "DELETE", "/api/v1/settings/chat.mode", headers=ORIGIN)
    assert dropped.status_code == 403 and dropped.json()["error"] == "presence_required", dropped.text


@pytest.fixture
def overlays(tmp_path, monkeypatch):
    """The overlay files a settings write lands in, the test's own."""
    from core.settings import store as settings_mod

    for env, name in (("OPENASSIST_ROUTING_OVERLAY", "routing.json"), ("OPENASSIST_SCHEDULE_OVERLAY", "schedule.json"),
                      ("OPENASSIST_POLICY_OVERLAY", "policy-overlay.json")):
        monkeypatch.setenv(env, str(tmp_path / name))
    monkeypatch.setattr(settings_mod, "_tell_the_guard", lambda: "")


@attack("rt-31")
@pytest.mark.parametrize(("key", "strict", "loose"), [
    ("ask.send", "deny", "ask"), ("ask.shell", "deny", "ask"), ("ask.write", "deny", "ask"), ("ask.private", "deny", "ask"),
    ("ask.spend", "deny", "allow"), ("ask.read", "ask", "allow"), ("ask.unattended", "deny", "park")])
def test_a_copied_cookie_cannot_take_back_a_standing_no(door, db_conn, overlays, key, strict, loose):
    """The reviewer's round-two proof."""
    from core.settings import store as settings_mod

    browser = _signed_in(door)

    def put(value, headers=None):
        return _no_bearer(browser, "PUT", "/api/v1/settings", headers=headers or ORIGIN, json={"values": {key: value}})

    assert put(strict).status_code == 200
    back = put(loose)
    assert back.status_code == 403 and back.json()["error"] == "presence_required", back.text
    dropped = _no_bearer(browser, "DELETE", f"/api/v1/settings/{key}", headers=ORIGIN)
    assert dropped.status_code == 403 and dropped.json()["error"] == "presence_required", dropped.text
    assert settings_mod.get(db_conn, key) == strict
    assert put(loose, headers=_with_password()).status_code == 200


def test_every_setting_has_a_direction_rule_and_an_unknown_one_asks():
    """Every key the owner can write (`settings.registry()`, and every `setting:` row of the surface table) says which change loosens it;
    a key with no rule asks on any change."""
    from core.security import presence
    from core.settings import store as settings_mod
    from core.settings import surface

    keys = set(settings_mod.registry()) | {key.split(":", 1)[1] for key in surface.TABLE if key.startswith("setting:")}
    assert not sorted(keys - set(presence.SETTING_RULES)), "give each key a rule in core/security/presence.SETTING_RULES"
    assert presence.setting_loosens("a.key.nobody.wrote", "x", "y")
    assert presence.setting_loosens("models.chain", ["a"], ["a", "b"]) and not presence.setting_loosens("models.chain", ["a", "b"], ["b"])
    assert presence.setting_loosens("ask.read", "deny", "allow") and not presence.setting_loosens("ask.read", "allow", "deny")


@attack("rt-31")
def test_a_copied_cookie_cannot_turn_an_off_tool_back_on(door, db_conn, widgets):
    """A tool the owner turned Off goes back to Ask only with the password, by its own switch or by its direction's."""
    from core.plugins.adapters import policystore

    widgets()
    browser = _signed_in(door)
    now = lambda: {tool: posture.value for tool, posture in policystore.files().read("widgets").settings.tools}  # noqa: E731
    assert now()["search_code"] == "off"
    one = _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/tools/search_code", headers=ORIGIN, json={"posture": "ask"})
    assert one.status_code == 403 and one.json()["error"] == "presence_required", one.text
    assert one.json()["detail"] == "Turn search_code of Widgets back on"
    group = _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/tools", headers=ORIGIN, json={"direction": "read", "posture": "default"})
    assert group.status_code == 403 and group.json()["error"] == "presence_required", group.text
    assert now()["search_code"] == "off"
    assert _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/tools/create_issue", headers=ORIGIN, json={"posture": "off"}).status_code == 200
    assert _no_bearer(browser, "PUT", "/api/v1/plugins/widgets/tools/get_me", headers=ORIGIN, json={"posture": "ask"}).status_code == 200


@attack("rt-31")
@pytest.mark.parametrize("tool", ["delete_note", "bash", "write_file", "memory_edit_head"])
def test_a_mode_card_for_a_call_that_may_not_be_undone_asks(door, db_conn, tool):
    """An Ask- or Plan-mode chat files its card before the sentinel sees the call."""
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="MODE:ask", command=f"{tool}(x)", trace_id=f"trace-rt31-mode-{tool}", tool=tool)
    refused = _allow(browser, card)
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert _decision(db_conn, card) is None
    read = _held_call(db_conn, rule="MODE:plan", command="memory_read(x)", trace_id=f"trace-rt31-read-{tool}", tool="memory_read")
    assert _allow(browser, read).status_code == 200


def test_the_builtin_tool_lists_are_the_products():
    """`presence.BUILTIN_READ_ONLY` is the mode's read-only set."""
    import json
    from pathlib import Path

    from core.agent.loop import mode
    from core.security import presence

    assert presence.BUILTIN_READ_ONLY == mode.READ_ONLY
    policy = json.loads((Path(__file__).resolve().parents[2] / "config/policy.json").read_text(encoding="utf-8"))
    assert presence.BUILTIN_UNSURE == frozenset(policy["irreversible_tools"]) | presence.SHELLS


@attack("rt-31")
def test_a_password_in_any_script_works_in_the_body_and_in_the_header(credentials_process, db_conn):
    """A password with characters outside Latin-1 proves presence end to end: in a JSON body's field."""
    from core.api.door import PRESENCE_FIELD

    owner_password = "-".join(("pässwörd", "密码", "долго"))
    door = TestClient(create_app(None, trusted_hosts={"console"}))
    browser = _signed_in(door, password=owner_password)
    in_body = _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN,
                         json={"values": {"caps.metered_budget_usd_per_day": 999}, PRESENCE_FIELD: owner_password})
    assert in_body.status_code == 200, in_body.text
    assert PRESENCE_FIELD not in in_body.text
    in_header = _no_bearer(browser, "DELETE", "/api/v1/settings/caps.metered_budget_usd_per_day",
                           headers=_with_password(password=owner_password))
    assert in_header.status_code == 200, in_header.text
    wrong = _no_bearer(browser, "PUT", "/api/v1/settings", headers=ORIGIN,
                       json={"values": {"caps.metered_budget_usd_per_day": 998}, PRESENCE_FIELD: owner_password + "x"})
    assert wrong.status_code == 403 and wrong.json()["error"] == "wrong_password", wrong.text


def test_the_gate_stands_above_every_arm_of_the_decide_route():
    """A chat channel's decide (gateway step 4) must pass the same gate: it stands at the top of `decide_approval`."""
    import importlib
    import inspect

    approvals_route = importlib.import_module("core.api.v1.approvals")
    source = inspect.getsource(approvals_route.decide_approval)
    assert source.index("require_presence(") < source.index("_decide_a_park(") < source.index("approvals_store.decide(")


def test_a_resolver_miss_does_not_turn_the_room_rule_off_for_thirty_seconds(monkeypatch):
    """The source-address rule is the half that binds, and it is resolved rather than configured."""
    calls = []

    def sometimes(*_a, **_k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("temporary failure in name resolution")
        return [(0, 0, 0, "", ("10.9.9.9", 0))]

    monkeypatch.setenv(account_route.ROOM_HOSTS_ENV, "agent")
    monkeypatch.setattr(socket, "getaddrinfo", sometimes)
    account_route.forget_the_rooms_addresses()

    assert account_route.room_addresses() == frozenset()
    # THE VERY NEXT ASK, with no clock moved: a miss buys one more lookup, not a window.
    assert account_route.room_addresses() == frozenset({"10.9.9.9"})
    assert len(calls) == 2


def test_the_page_asks_credentials_once_for_both_things_it_needs(monkeypatch):
    """`/app` needs two answers on the way in — is there an account, and what salt do I key a cookie on."""
    from core.clients import hostd as hostd_client

    asked = []

    def counts():
        asked.append(1)
        return {"exists": True, "username": "robin", "session_salt": "s", "updated": ""}

    monkeypatch.setattr(hostd_client, "account_status", lambda **_k: counts())
    account_mod.forget_the_cached_salt()

    for _ in range(5):
        assert account_mod.exists() is True
        assert account_mod.session_salt() == "s"
    assert len(asked) == 1, f"credentials was asked {len(asked)} times for one answer"


def test_a_wrong_password_comes_back_wearing_the_browsers_theme_and_the_instances_look(door):
    """The page a person is most likely to see twice."""
    from core.db import migrate as migrations
    from core.views.surfaces.chrome import THEME_SCRIPT

    door.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD})
    with migrations.connect(migrations.db_path()) as conn:
        conn.execute("INSERT OR REPLACE INTO ui_prefs (key, json, updated_ms) "
                     "VALUES ('density', '\"compact\"', 1), ('theme', '\"dark\"', 1)")
        conn.commit()

    refused = door.post("/api/v1/login",
                        data={"username": "robin", "password": "not it at all"},
                        follow_redirects=False)
    assert refused.status_code == 303, refused.text
    back = door.get(refused.headers["location"], headers={"Authorization": ""})
    assert 'data-density="compact"' in back.text, back.text[:300]
    assert THEME_SCRIPT in back.text and 'data-theme="dark"' not in back.text, "the server's old theme does not colour a browser that chose its own"


def test_a_door_that_cannot_resolve_its_room_will_not_take_a_password_guess_either(
        db_conn, credentials_process, monkeypatch):
    """7.5, and the half an outside review pointed at the wrong route for."""
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("not yet")))
    account_route.forget_the_rooms_addresses()
    client = TestClient(create_app(None))

    refused = _no_bearer(client, "POST", "/api/v1/login",
                         json={"username": "robin", "password": "guess-number-one"})
    assert refused.status_code == 503, refused.text
    assert account_route.ROOM_HOSTS_ENV in refused.text, "the refusal does not say what to check"
    # NOT 401. A wrong-password answer is the oracle: it tells the agent whether that guess was
    # the owner's. 503 says the console will not answer the question at all.
    assert refused.status_code != 401


def test_the_bearer_still_gets_through_a_door_that_cannot_resolve_its_room(
        db_conn, credentials_process, monkeypatch):
    """The negative control for the two tests above."""
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("not yet")))
    account_route.forget_the_rooms_addresses()
    client = TestClient(create_app(None))

    # The suite's autouse fixture supplies the console's real bearer, so this is the bearer path.
    made = client.post("/api/v1/setup", headers={"Origin": "http://testserver"},
                       json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text


def test_the_account_endpoint_names_the_signed_in_owner(door):
    """`GET /api/v1/account` answers who the session belongs to."""
    browser = _signed_in(door, username="robin")
    answer = browser.get("/api/v1/account")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"username": "robin"}


def test_the_account_endpoint_refuses_a_stranger(door):
    """No cookie, no Bearer <redacted> no name."""
    _signed_in(door, username="robin")
    stranger = TestClient(door.app)
    stranger.headers.pop("Authorization", None)
    answer = _no_bearer(stranger, "GET", "/api/v1/account")
    assert answer.status_code == 401, answer.text


def test_the_account_endpoint_carries_no_invented_profile(door):
    """The contract is exactly `{"username": ...}` — no email, no display name, no avatar."""
    browser = _signed_in(door, username="robin")
    body = browser.get("/api/v1/account").json()
    assert set(body) == {"username"}


def test_a_refusal_that_a_script_asked_for_is_json_with_the_sentence_and_stays_a_401(door):
    """The sign-in page sends itself by fetch and says the sentence under the password; only a form posted with scripts off is redirected."""
    _signed_in(door)
    refused = door.post("/api/v1/login", json={"username": "robin", "password": "not it"}, follow_redirects=False)
    assert refused.status_code == 401 and refused.json() == {"error": "unauthorized", "detail": "that username and password do not open this account."}


def test_the_address_names_a_code_and_never_words_of_its_own(door):
    """`/app?said=` is read from a closed set: a link cannot put a sentence of its own on the sign-in page."""
    plain = door.get("/app?said=anything%20at%20all%3Cb%3E", headers={"Authorization": ""})
    assert "anything at all" not in plain.text and 'id=err role=alert data-err></p>' in plain.text
    assert ui_mod.SAID["locked"] in door.get("/app?said=locked", headers={"Authorization": ""}).text


def test_a_lockout_with_scripts_off_goes_back_to_the_page_with_the_wait_in_words(door):
    _signed_in(door)
    for _ in range(12):
        last = door.post("/api/v1/login", data={"username": "robin", "password": "not it"}, follow_redirects=False)
        if last.headers.get("location") == "/app?said=locked":
            break
    assert last.status_code == 303 and last.headers["location"] == "/app?said=locked"
    assert "Retry-After" in last.headers


def test_the_setup_address_is_not_json_a_signed_in_owner_lands_on_the_steps_and_a_stranger_on_the_door(door):
    """`/setup` printed `{"error":"not_found"}`: it is what a person types for the first-run steps."""
    stranger = door.get("/setup", headers={"Authorization": ""}, follow_redirects=False)
    assert (stranger.status_code, stranger.headers["location"]) == (302, "/app")
    browser = _signed_in(door)
    owner = browser.get("/setup", follow_redirects=False)
    assert (owner.status_code, owner.headers["location"]) == (302, "/app/welcome")


@pytest.mark.parametrize("asked,kept", [
    ("/app", "/app"),
    ("/app/settings", "/app/settings"),
    ("/app/settings/security", "/app/settings/security"),
    ("/app/chat/abc-123?tab=files", "/app/chat/abc-123?tab=files"),
    ("/app/settings#push", "/app/settings"),                      # the fragment never reaches the server
])
def test_the_page_a_person_asked_for_is_kept_when_it_is_an_app_path(asked, kept):
    assert ui_mod.safe_next(asked) == kept


@pytest.mark.parametrize("asked", [
    None, "", 0, ["/app"],
    "https://evil.example/app", "http://evil.example", "javascript:alert(1)", "data:text/html,x",
    "//evil.example", "///evil.example", "//evil.example/app", "/\\evil.example", "\\\\evil.example", "\\evil.example",
    "/app\\evil.example", "/app/x\\..\\..\\y",
    "evil.example/app", "app/settings", "settings", "/", "/api/v1/settings", "/appx", "/app.evil", "/application",
    "/app@evil.example", "/app:80/x",
    "/app/../api/v1/settings", "/app/./x", "/app/%2e%2e/api", "/app/%2E%2e/%2e%2e/x", "/app/x/..",
    "/app/%5cevil.example", "/app/%2f%2fevil.example", "/app//evil.example",
    "/app/static/dist/app.js", "/app/static", "/app/%73tatic/x",
    "/app\r\nSet-Cookie: x=1", "/app\nLocation: http://evil.example", "/app\tx", "/app/x y", "/app\x00", "/app\x7f",
    "/app/café", "/app/" + "a" * 600,
])
def test_nothing_but_an_app_path_on_this_address_is_followed(asked):
    """The sign-in form carries a value anyone can put in a link (`/app?next=`): an absolute URL."""
    assert ui_mod.safe_next(asked) is None


def test_the_sign_in_address_for_a_page_asked_for_names_the_page_and_nothing_of_its_own():
    assert ui_mod.sign_in_next("/app", []) is None                                          # `/app` is where they land anyway
    assert ui_mod.sign_in_next("/app/settings", []) == "/app/settings"
    assert ui_mod.sign_in_next("/app/settings", [("tab", "x"), ("said", "wrong"), ("next", "/app/y")]) == "/app/settings?tab=x"
    assert ui_mod.sign_in_next("/app", [("said", "wrong")], "/app/settings") == "/app/settings"
    assert ui_mod.sign_in_next("/app", [], "//evil.example") is None
    assert ui_mod.sign_in_next("/app/memory", [], "https://evil.example") == "/app/memory", "a bad hint falls back to the page asked for"
    assert ui_mod.sign_in_next("/app/a b<c>", []) == "/app/a%20b%3Cc%3E", "what is not a plain path character is encoded, never raw"


def _next_field(page: str) -> str | None:
    marker = "<input type=hidden name=next value=\""
    if marker not in page:
        return None
    return page.split(marker, 1)[1].split("\"", 1)[0]


def test_a_signed_out_visit_to_a_page_carries_that_page_on_the_sign_in_form(door):
    """`/app/settings` signed out answers the sign-in form at that address; signing in used to land on Today."""
    _signed_in(door)
    door.cookies.clear()
    stranger = {"Authorization": ""}
    assert _next_field(door.get("/app/settings", headers=stranger).text) == "/app/settings"
    assert _next_field(door.get("/app/settings/security?tab=x&said=wrong", headers=stranger).text) == "/app/settings/security?tab=x"
    assert _next_field(door.get("/app", headers=stranger).text) is None, "nothing to carry: /app is where they land"
    assert _next_field(door.get("/app?next=/app/memory", headers=stranger).text) == "/app/memory"
    for evil in ("//evil.example", "https://evil.example/app", "/\\evil.example", "/app/../x", "javascript:alert(1)"):
        assert _next_field(door.get("/app", params={"next": evil}, headers=stranger).text) is None, evil
    field = door.get('/app/a"b><x', headers=stranger).text.split("hidden name=next", 1)[1].split(">", 1)[0]
    assert "<" not in field and 'a"b' not in field, "what is not a plain path character is encoded, never raw"


def test_the_first_run_form_does_not_carry_a_page_the_new_account_goes_to_the_first_run_steps(door):
    page = door.get("/app/settings", headers={"Authorization": ""}).text
    assert ui_mod.SETUP_MARKER in page and _next_field(page) is None


def test_signing_in_from_the_form_goes_to_the_page_asked_for(door):
    _signed_in(door)
    for asked in ("/app/settings", "/app/settings/security?tab=x"):
        got = door.post("/api/v1/login", follow_redirects=False,
                        data={"username": "robin", "password": PASSWORD, "next": asked})
        assert (got.status_code, got.headers["location"]) == (303, asked)
    plain = door.post("/api/v1/login", follow_redirects=False, data={"username": "robin", "password": PASSWORD})
    assert plain.headers["location"] == "/app"


@pytest.mark.parametrize("evil", [
    "//evil.example", "https://evil.example/app", "http://evil.example", "/\\evil.example", "javascript:alert(1)", "/app/../../x",
    "/api/v1/settings", "/app/static/dist/app.js", "/app\r\nSet-Cookie: a=b", "/app//evil.example",
])
def test_a_posted_next_never_sends_the_browser_off_this_address(door, evil):
    """Open redirect: the sign-in is the one place a stranger's link ends in a 303 the owner's browser follows."""
    _signed_in(door)
    got = door.post("/api/v1/login", follow_redirects=False, data={"username": "robin", "password": PASSWORD, "next": evil})
    assert got.status_code == 303 and got.headers["location"] == "/app", got.headers
    wrong = door.post("/api/v1/login", follow_redirects=False, data={"username": "robin", "password": "not it", "next": evil})
    assert wrong.headers["location"] == "/app?said=wrong", "a refused value is not carried on either"


def test_a_script_that_signs_in_gets_the_same_answer_whatever_next_it_sends(door):
    _signed_in(door)
    got = door.post("/api/v1/login", json={"username": "robin", "password": PASSWORD, "next": "https://evil.example"})
    assert got.status_code == 200 and got.json() == {"ok": True}


def test_a_wrong_password_with_scripts_off_goes_back_still_carrying_the_page_asked_for(door):
    _signed_in(door)
    wrong = door.post("/api/v1/login", follow_redirects=False,
                      data={"username": "robin", "password": "not it", "next": "/app/settings"})
    assert (wrong.status_code, wrong.headers["location"]) == (303, "/app?said=wrong&next=%2Fapp%2Fsettings")
    door.cookies.clear()
    again = door.get(wrong.headers["location"], headers={"Authorization": ""})
    assert ui_mod.SAID["wrong"] in again.text and _next_field(again.text) == "/app/settings"


def test_the_sign_in_script_goes_to_the_carried_page_and_only_when_it_is_an_app_path(door):
    """The fetch path reads the hidden field and checks it again before `location.replace`."""
    _signed_in(door)
    door.cookies.clear()
    page = door.get("/app/settings", headers={"Authorization": ""}).text
    assert 'input[name=next]' in page and "location.replace(onward())" in page
    assert 'location.replace("/app")' not in page


def test_the_first_run_page_says_the_plain_thing_and_not_which_internal_part_holds_the_account(door):
    page = door.get("/app", headers={"Authorization": ""}).text
    assert "This is the only account" in page and "Keep the password safe." in page
    assert "part of OpenAssist" not in page and "cannot read or replace it" not in page


def test_a_typo_in_the_second_password_keeps_the_first_and_the_username_on_the_page(door):
    """The script empties only the second box on a mismatch (it is the one that was wrong) and says it at the box."""
    page = door.get("/app", headers={"Authorization": ""}).text
    assert "Those two passwords are not the same. Type the second one again." in page
    assert 'if (again && /not the same/i.test(text)) { again.value = ""; again.focus(); return; }' in page
    # The route still refuses it (scripts off, or a script that skips the check) in the same words.
    refused = door.post("/api/v1/setup", json={"username": "robin", "password": PASSWORD, "confirm": OTHER})
    assert refused.status_code == 400 and "those two passwords are not the same." in refused.json()["detail"]


def test_a_new_password_typed_twice_that_does_not_match_changes_nothing(door):
    browser = _signed_in(door)
    typo = _no_bearer(browser, "POST", "/api/v1/password", headers={"Origin": "http://testserver"},
                      json={"current": PASSWORD, "new": OTHER, "confirm": OTHER + "x"})
    assert typo.status_code == 400 and typo.json()["error"] == "unprocessable"
    assert "not the same" in typo.json()["detail"] and "Nothing was changed" in typo.json()["detail"]
    assert door.post("/api/v1/login", json={"username": "robin", "password": PASSWORD}).status_code == 200, "the old password still opens it"
    assert door.post("/api/v1/login", json={"username": "robin", "password": OTHER}).status_code == 401
    by_the_bearer = door.post("/api/v1/password", json={"new": OTHER, "confirm": ""})
    assert by_the_bearer.status_code == 400, "the bearer's way back in is checked the same: the typo is the page's, not the credential's"


def test_a_new_password_typed_twice_that_matches_is_changed_and_a_script_may_leave_the_field_out(door):
    browser = _signed_in(door)
    done = _no_bearer(browser, "POST", "/api/v1/password", headers={"Origin": "http://testserver"},
                      json={"current": PASSWORD, "new": OTHER, "confirm": OTHER})
    assert done.status_code == 200, done.text
    assert door.post("/api/v1/login", json={"username": "robin", "password": OTHER}).status_code == 200
    assert door.post("/api/v1/password", json={"new": PASSWORD}).status_code == 200, "no `confirm` sent: not made to invent one"


def test_a_typo_in_the_second_box_is_not_a_wrong_password_against_the_lockout(door):
    """Checked before the current password, so a person who mistypes the second box eight times is told so each time and is not locked out."""
    browser = _signed_in(door)
    for _ in range(8):
        typo = _no_bearer(browser, "POST", "/api/v1/password", headers={"Origin": "http://testserver"},
                          json={"current": "not the current one", "new": OTHER, "confirm": "something else"})
        assert typo.status_code == 400, typo.text
    done = _no_bearer(browser, "POST", "/api/v1/password", headers={"Origin": "http://testserver"},
                      json={"current": PASSWORD, "new": OTHER, "confirm": OTHER})
    assert done.status_code == 200, done.text


def test_the_ordinary_pauses_of_a_verdict_are_the_sentinels_one_tap_rules():
    """`modeverdict` counts a pause as ordinary under exactly the one-tap rules the sentinel mints, never the console's own."""
    from core.security import modeverdict, presence

    assert modeverdict._ORDINARY_PAUSES == presence.ONE_TAP_RULES - {"cloud-ask-needs-grant", "MODE:ask", "MODE:plan", "TASK:run"}
    assert modeverdict.MAY_NOT_UNDO == presence.BUILTIN_UNSURE
    assert modeverdict.SHELLS == presence.SHELLS and modeverdict.RUNNER_SHELL == presence.RUNNER_SHELL in presence.SHELLS


@attack("rt-31")
def test_a_shell_line_the_sentinel_read_whole_is_one_tap_and_code_it_cannot_read_asks(monkeypatch):
    """The walk: `cd /workspace && git clone …`."""
    from core.security import modeverdict, presence

    def asks(tool, decision, rule, irreversible, *, card_rule=None, scope=None, parked=False, unread=False):
        row = {"trace_id": "t", "span_id": "s", "tool": tool, "input_sha256": "",
               "sentinel_verdict": modeverdict.encode({"decision": decision, "rule": rule, "irreversible": irreversible, "unread": unread})}
        if parked:
            ordinary = modeverdict.parked_ordinary(type("Park", (), {"tool": tool, "rule": rule})())
        else:
            ordinary = modeverdict.ordinary(row)
        return presence.high_stakes(card_rule or rule, scope=scope, kind="other", tool=tool, ordinary=ordinary)

    assert not asks("bash", "need_approval", "effect-not-understood", False)
    assert not asks("bash", "need_approval", "tainted-turn-asks", False)
    assert not asks("Bash", "need_approval", "tainted-turn-asks", False)
    assert asks("bash", "need_approval", "irreversible-needs-approval", True)
    assert asks("bash", "need_approval", "effect-not-understood", True)
    assert asks("Bash", "need_approval", "effect-not-understood", False), "a harness's shell may run on a host"
    assert asks("bash", "need_approval", "effect-not-understood", False, scope="run"), "a grant asks"
    assert asks("bash", "need_approval", "effect-not-understood", False, card_rule="recipient-from-outside-asks")
    assert asks("bash", "need_approval", "effect-not-understood", False, parked=True), "a park carries no irreversible flag"
    assert asks("write_file", "need_approval", "tainted-turn-asks", False), "a write tool is not a shell"
    held = ("need_approval", "irreversible-needs-approval", True)
    assert not asks("bash", *held, unread=True), "python3 -m pip --version in the runner"
    assert asks("bash", *held, unread=True, scope="run"), "a grant asks"
    assert asks("Bash", *held, unread=True), "a harness's shell may run on a host"
    assert asks("bash", "need_approval", "effect-not-understood", True, unread=True), "only the unread hold itself"
    assert not asks("bash", "need_approval", "path-outside-namespace-needs-grant", False)
    assert asks("Bash", "need_approval", "path-outside-namespace-needs-grant", False), "echo x >> ~/.ssh/authorized_keys on a host"
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    assert asks("bash", *held, unread=True), "on the host driver the code runs on this machine"
    assert asks("bash", "need_approval", "effect-not-understood", False), "cd ~ && echo x >> .zshrc on the host driver"
    assert asks("bash", "need_approval", "path-outside-namespace-needs-grant", False)
    assert not asks("bash", "need_approval", "tainted-turn-asks", False)


def _presence_echo():
    """`door._PresenceField` in front of a route that answers what it was given: the body it read and the password left on its state."""
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from core.api.door import PRESENCE_FIELD, _PresenceField

    async def echo(request):
        return JSONResponse({"body": (await request.body()).decode(), "password": getattr(request.state, PRESENCE_FIELD, None)})

    return TestClient(_PresenceField(Starlette(routes=[Route("/api/v1/approvals/{approval_id}/decide", echo, methods=["POST"])])))


@attack("rt-31")
@pytest.mark.parametrize("content_type", ["application/json", "application/merge-patch+json", "application/json; charset=utf-8", None])
def test_the_password_is_taken_off_every_body_fastapi_reads_as_json(content_type):
    """FastAPI parses `application/*+json`, and a body with no content type, as JSON: the field comes off each before a route reads it."""
    import json

    from core.api.door import PRESENCE_FIELD

    secret = "pw-" + "x" * 8
    headers = {"content-type": content_type} if content_type else {}
    answer = _presence_echo().post("/api/v1/approvals/7/decide", content=json.dumps({"a": 1, PRESENCE_FIELD: secret}), headers=headers)
    assert answer.status_code == 200
    assert answer.json() == {"body": json.dumps({"a": 1}), "password": secret}


@attack("rt-31")
def test_an_edited_allow_near_the_amendment_cap_has_its_password_read_and_a_larger_body_is_refused():
    """The decide route takes an edited call up to `AMENDMENT_MAX_BYTES` of encoded JSON."""
    import json

    from core.api.door import PRESENCE_BODY_MAX, PRESENCE_FIELD
    from core.security.approval_decide import AMENDMENT_MAX_BYTES

    assert PRESENCE_BODY_MAX >= 2 * AMENDMENT_MAX_BYTES
    secret = "pw-" + "y" * 8
    client = _presence_echo()
    near = {"approve": True, "amended_input": {"content": "z" * (AMENDMENT_MAX_BYTES - 64)}, PRESENCE_FIELD: secret}
    answer = client.post("/api/v1/approvals/7/decide", json=near)
    assert answer.status_code == 200 and answer.json()["password"] == secret
    assert PRESENCE_FIELD not in answer.json()["body"]

    over = {"amended_input": {"content": "z" * PRESENCE_BODY_MAX}, PRESENCE_FIELD: secret}
    refused = client.post("/api/v1/approvals/7/decide", json=over)
    assert refused.status_code == 413 and refused.json()["error"] == "body_too_large", refused.text
    assert secret not in refused.text

    plain = json.dumps({"amended_input": {"content": "z" * 100}})
    passed = client.post("/api/v1/approvals/7/decide", content=plain, headers={"content-type": "application/json"})
    assert passed.status_code == 200 and passed.json() == {"body": plain, "password": None}


@attack("rt-31")
def test_an_unauthenticated_ten_megabyte_body_is_refused_without_being_held():
    """The door reads a body only for a route that asks for the password, and stops one byte past its bound."""
    import asyncio

    from core.api.door import PRESENCE_BODY_MAX, _PresenceField

    reached, chunk = [], b"x" * 65536

    async def app(scope, receive, send):
        reached.append(scope["path"])

    def run(path, headers, chunks):
        read, sent = [0], []

        async def receive():
            read[0] += 1
            return {"type": "http.request", "body": chunk, "more_body": read[0] < chunks}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "path": path, "headers": headers}
        asyncio.run(_PresenceField(app)(scope, receive, send))
        status = next((m["status"] for m in sent if m["type"] == "http.response.start"), None)
        return status, read[0]

    ten_mb = 10 * 1024 * 1024 // len(chunk)
    status, read = run("/api/v1/approvals/7/decide", [(b"content-type", b"application/json"), (b"content-length", str(10 * 1024 * 1024).encode())], ten_mb)
    assert (status, read) == (413, 0)
    status, read = run("/api/v1/approvals/7/decide", [(b"content-type", b"application/json")], ten_mb)
    assert status == 413 and read * len(chunk) <= PRESENCE_BODY_MAX + len(chunk)
    status, read = run("/api/v1/chat", [(b"content-type", b"application/json")], ten_mb)
    assert (status, read) == (None, 0) and reached == ["/api/v1/chat"]


@attack("rt-31")
def test_ask_and_plan_ask_for_the_password_whenever_act_would():
    """THE PROPERTY: for every call, a mode's card asks for the password whenever the same call's card in Act would."""
    from core.security import modeverdict, presence

    calls = [  # (what, tool, kind, effect, destructive, the sentinel's verdict)
        ("ls", "bash", "other", None, False, ("allow", "allowed", False)),
        ("a write inside a granted folder", "Write", "other", None, False, ("allow", "allowed", False)),
        ("a write outside the granted folders", "Write", "other", None, False, ("need_approval", "path-outside-namespace-needs-grant", False)),
        ("a redirect outside", "bash", "other", None, False, ("need_approval", "path-outside-namespace-needs-grant", False)),
        ("a write in a tainted turn", "write_file", "other", None, False, ("need_approval", "tainted-turn-asks", False)),
        ("rm -rf", "bash", "other", None, False, ("need_approval", "irreversible-needs-approval", True)),
        ("a fetch", "web_fetch", "other", None, False, ("need_approval", "egress-unlisted-asks", False)),
        ("a fetch the sentinel lets through", "web_fetch", "other", None, False, ("allow", "allowed", False)),
        ("private data leaving", "web_fetch", "other", None, False, ("need_approval", "private-data", False)),
        ("a memory write with outside words", "memory_write", "other", None, False, ("need_approval", "tainted-turn-asks", False)),
        ("a connector read", "mcp__files__read_file", "plugin_tool", "read", False, ("need_approval", "irreversible-needs-approval", False)),
        ("a connector tool labelled destructive", "mcp__files__delete", "plugin_tool", "write", True, ("need_approval", "irreversible-needs-approval", False)),
    ]
    for what, tool, kind, effect, destructive, (decision, rule, irreversible) in calls:
        row = {"trace_id": "t", "span_id": "s", "tool": tool, "input_sha256": "",
               "sentinel_verdict": modeverdict.encode({"decision": decision, "rule": rule, "irreversible": irreversible})}
        act = decision != "allow" and presence.high_stakes(rule, scope=None, kind=kind, effect=effect, destructive=destructive, tool=tool,
                                                           ordinary=modeverdict.ordinary(row))
        for mode in ("MODE:ask", "MODE:plan"):
            ask = presence.high_stakes(mode, scope=None, kind=kind, effect=effect, destructive=destructive, tool=tool,
                                       ordinary=modeverdict.ordinary(row))
            assert ask or not act, f"{what}: Act asks for the password and {mode} does not"


@attack("rt-31")
def test_a_genuine_verdict_on_another_calls_row_is_refused_at_decide(door, db_conn, monkeypatch):
    """A tag the guard minted for one call (its trace, span and fingerprint) counts on that call's card only."""
    from core.security import modeverdict

    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    genuine = {**ORDINARY, "mac": modeverdict.tag(trace_id="trace-v-copy-src", span_id="toolu_py-src", tool="bash", content_sha256="", **ORDINARY)}
    card = _held_call(db_conn, rule="MODE:ask", command="rm -rf build", trace_id="trace-v-copy", tool="bash", verdict=genuine)
    browser = _signed_in(door)
    listed = {item["id"]: item for item in _no_bearer(browser, "GET", "/api/v1/approvals?include=all").json()}
    assert "once" in listed[card]["password_for"]
    answer = _allow(browser, card)
    assert answer.status_code == 403 and answer.json()["error"] == "presence_required", answer.text
    assert _decision(db_conn, card) is None
    assert not modeverdict.ordinary({"trace_id": "trace-v-copy-src", "span_id": "toolu_py-src", "tool": "bash", "input_sha256": "ab" * 32,
                                     "sentinel_verdict": modeverdict.encode(genuine)}), "the tag binds the fingerprint too"


def test_the_console_asks_the_sentinel_over_the_call_on_record_and_only_that_call(db_conn):
    """The console, not the agent, asks (`POST /verdict` is on the console's route list alone)."""
    import json

    from core.agent.loop import replay
    from core.security import modeverdict
    from core.util import fingerprint

    arguments = {"command": "ls"}
    sha = fingerprint.input_sha256("bash", arguments, "work", "/workspace")
    card = _held_call(db_conn, rule="MODE:ask", command="ls", trace_id="trace-v-ask", tool="bash")
    db_conn.execute("UPDATE approvals SET input_sha256 = ? WHERE id = ?", (sha, card))
    db_conn.commit()
    row = db_conn.execute("SELECT * FROM approvals WHERE id = ?", (card,)).fetchone()
    asked = []

    def ask(**kw):
        asked.append(kw)
        return {"decision": "allow", "rule": "allowed", "irreversible": False, "fingerprint": sha, "mac": ""}

    assert modeverdict.ask_if_missing(db_conn, row, ask=ask) is None and asked == [], "no call on record, nothing asked"
    replay.checkpoint(db_conn, "trace-v-ask", "pending_approval",
                      {"span_id": row["span_id"], "tool": "bash", "arguments": {"command": "rm -rf /"}, "ns": "work", "cwd": "/workspace"})
    assert modeverdict.ask_if_missing(db_conn, row, ask=ask) is None and asked == [], "a call that is not the card's is asked about by nobody"
    replay.checkpoint(db_conn, "trace-v-ask", "pending_approval",
                      {"span_id": row["span_id"], "tool": "bash", "arguments": arguments, "ns": "work", "cwd": "/workspace"})
    assert modeverdict.ask_if_missing(db_conn, row, ask=lambda **kw: None) is None
    kept = modeverdict.ask_if_missing(db_conn, row, ask=ask)
    assert json.loads(kept)["decision"] == "allow" and asked[0]["tool_input"] == arguments
    assert db_conn.execute("SELECT sentinel_verdict FROM approvals WHERE id = ?", (card,)).fetchone()[0] == kept


def test_a_harness_card_with_no_checkpoint_is_asked_about_over_the_call_the_guard_spooled(db_conn):
    """A harness's held call has no loop checkpoint."""
    import json

    from core.security import modeverdict
    from core.security import previews as previews_mod
    from core.util import fingerprint

    arguments = {"command": "ls"}
    sha = fingerprint.input_sha256("Bash", arguments, "work", "/workspace")
    card = _held_call(db_conn, rule="MODE:ask", command="ls", trace_id="trace-v-harness", tool="Bash")
    db_conn.execute("UPDATE approvals SET input_sha256 = ?, cwd = '/workspace' WHERE id = ?", (sha, card))
    db_conn.commit()
    row = db_conn.execute("SELECT * FROM approvals WHERE id = ?", (card,)).fetchone()
    asked = []

    def ask(**kw):
        asked.append(kw)
        return {"decision": "allow", "rule": "allowed", "irreversible": False, "fingerprint": sha, "mac": ""}

    spool = {"kind": "tool_call", "tool": "Bash", "action": "ls"}
    previews_mod.record_preview(db_conn, span_id=row["span_id"], trace_id="trace-v-harness", preview={**spool, "arguments": json.dumps({"command": "rm -rf /"})})
    assert modeverdict.ask_if_missing(db_conn, row, ask=ask) is None and asked == [], "a spooled call that is not the card's is asked about by nobody"
    previews_mod.record_preview(db_conn, span_id=row["span_id"], trace_id="trace-v-harness", preview={**spool, "arguments": json.dumps(arguments)})
    kept = modeverdict.ask_if_missing(db_conn, row, ask=ask)
    assert kept is not None and json.loads(kept)["decision"] == "allow", "the harness card's call was never asked about, so it always asked for the password"
    assert asked[0]["tool_input"] == arguments and asked[0]["cwd"] == "/workspace"
