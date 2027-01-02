"""The dashboard: a run, its steps and its cost are fully visible."""

from __future__ import annotations

import sqlite3

import pytest

from fastapi.testclient import TestClient

from core.api import create_app
from core.api import v1 as apiv1
from core.views.surfaces import ui as ui
from core.db.events import SqliteEventSink
from core.db.migrate import open_readonly
from core.types import Caps, Event, now_ms

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture
def seeded(tmp_path):
    """One realistic run: a turn span with two tool children, plus an unattributed remainder."""
    from tests.doubles import fresh_db

    # Anchored near now so the ledger's time window actually contains these rows.
    base = now_ms() - 60_000
    path = tmp_path / "dash.db"
    conn = fresh_db(path)
    sink = SqliteEventSink(conn)

    sink.start_run(
        "trace-1", "Summarise the router", "work", "mid", "claude_code", Caps(), base,
        raw_prompt="um could you kinda summarise the router bit",
        compiled_spec='{"goal": "Summarise the router", "compiler": "ollama:qwen2.5:7b-instruct"}',
        route='{"adapter": "claude_code", "tier": "mid", "rules_fired": ["tier-from-spec(mid)",'
              ' "cloud-model(sonnet)"], "reason": "work at tier mid"}',
        model="sonnet",
    )
    sink.emit(Event(trace_id="trace-1", span_id="turn-1", kind="model_call", model="claude-sonnet-5",
                    tier="mid", tokens_in=10, tokens_out=20, cache_read=900, cache_write=100,
                    cost=0.01, ns="work", ts=base + 100))
    sink.emit(Event(trace_id="trace-1", span_id="tool-1", parent_id="turn-1", kind="tool_call",
                    tool="Read", ns="work", ts=base + 150, latency_ms=40))
    sink.emit(Event(trace_id="trace-1", span_id="tool-2", parent_id="turn-1", kind="tool_call",
                    tool="Grep", ns="work", ts=base + 160, latency_ms=12))
    sink.emit(Event(trace_id="trace-1", span_id="rest", kind="model_call", model="claude-sonnet-5",
                    tier="mid", tokens_in=500, tokens_out=200, tool="unattributed",
                    cost=0.02, ns="work", ts=base + 200))
    sink.finish_run("trace-1", "ok", base + 1_000, "the router routes")

    # A refusal: recorded, zero events. It must not disappear from the dashboard.
    sink.start_run("trace-2", "check my reading list", "records", "cheap", "ollama", Caps(), base + 2_000,
                   raw_prompt="check my reading list",
                   route='{"allowed": false, "rules_fired": ["local-only-namespace(records)",'
                         ' "refuse-no-local-model"], "reason": "no local model available"}')
    sink.finish_run("trace-2", "refused", base + 2_100, "no local model available")
    conn.close()
    return path


@pytest.fixture
def client(seeded):
    return TestClient(create_app(seeded))


@pytest.fixture
def drops_from_zero(monkeypatch):
    """`metered`'s drop count and cause are process-wide and never cleared: this test starts from a clean pair."""
    from core.security import metered

    monkeypatch.setattr(metered, "_DROPPED", 0)
    monkeypatch.setattr(metered, "_DROPPED_CAUSE", None)


def test_a_row_lost_to_a_locked_database_reaches_this_processs_own_v1_health(client, seeded, drops_from_zero):
    """Mutation-proved."""
    import sqlite3

    from core.inference.model import ChatResult
    from core.security import metered

    result = ChatResult(text="ok", model="qwen3:8b", provider="ollama",
                        tokens_in=1, tokens_out=1, latency_ms=1, status="ok")

    # `timeout=0.1` on BOTH sides of the lock: a naive reproduction against `core/db/migrate.py`'s default
    # `timeout=30.0` blocks 30 real seconds per call — verified before writing this test.
    locker = sqlite3.connect(seeded, timeout=0.1)
    locker.execute("BEGIN IMMEDIATE")
    try:
        short = sqlite3.connect(seeded, timeout=0.1)
        try:
            ok = metered.record(result, purpose="judge", conn=short, trace_id="t-locked")
            assert ok is False, 'the write must genuinely have failed for this pin to mean anything'
        finally:
            short.close()
    finally:
        locker.rollback()
        locker.close()

    body = client.get("/api/v1/health").json()
    assert body["unmetered"] == 1
    assert body["unmetered_cause"] == "OperationalError"


def test_runs_include_the_refused_one(client):
    """A refusal that vanishes from the dashboard defeats the point of auditing it."""
    runs = client.get("/api/v1/runs").json()["items"]
    assert [r["trace_id"] for r in runs] == ["trace-2", "trace-1"]  # newest first
    refused = next(r for r in runs if r["trace_id"] == "trace-2")
    assert refused["status"] == "refused"
    assert refused["events"] == 0
    assert refused["route"]["rules_fired"][0].startswith(("cloud-never", "local-only-namespace"))


def test_run_costs_are_rolled_up(client):
    run = next(r for r in client.get("/api/v1/runs").json()["items"] if r["trace_id"] == "trace-1")
    assert run["cost"] == pytest.approx(0.03)
    assert run["total_input"] == 10 + 900 + 100 + 500
    assert run["duration_ms"] == 1_000


def test_the_tree_nests_tools_under_the_turn_that_called_them(client):
    run = client.get("/api/v1/runs/trace-1").json()
    roots = run["tree"]
    assert [r["span_id"] for r in roots] == ["turn-1", "rest"]
    assert [c["tool"] for c in roots[0]["children"]] == ["Read", "Grep"]
    assert roots[1]["children"] == []
    assert run["totals"]["model_calls"] == 2 and run["totals"]["tool_calls"] == 2


def test_an_orphan_span_is_promoted_not_dropped(seeded):
    """A killed process can leave a child whose parent never arrived."""
    conn = sqlite3.connect(seeded)
    conn.execute(
        "INSERT INTO events (trace_id, span_id, parent_id, kind, tool, ts) "
        "VALUES ('trace-1', 'orphan', 'never-arrived', 'tool_call', 'Bash', 1300)"
    )
    conn.commit()
    conn.close()

    run = TestClient(create_app(seeded)).get("/api/v1/runs/trace-1").json()
    assert "orphan" in [node["span_id"] for node in run["tree"]]


def test_the_dashboard_connection_cannot_write(seeded):
    """SQLite is single-writer."""
    conn = open_readonly(seeded)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM events")
    conn.close()


def test_missing_database_is_a_clear_error_not_a_stack_trace(tmp_path):
    with pytest.raises(FileNotFoundError) as exc:
        open_readonly(tmp_path / "absent.db")
    assert "openassist migrate" in str(exc.value)


@pytest.fixture
def scheduled(seeded, tmp_path, monkeypatch):
    """A queue with one of each outcome, plus an approval waiting on a human."""
    from core.jobs.scheduler import queue as queue_mod

    conn = sqlite3.connect(seeded)
    conn.row_factory = sqlite3.Row
    base = now_ms() - 3_600_000

    ran = queue_mod.claim(conn, "briefing", base)
    queue_mod.finish(conn, ran, "ok", trace_id="trace-1")
    queue_mod.record_skip(conn, "briefing", base - 86_400_000,
                          "240 min late, the machine was probably asleep")
    deferred = queue_mod.claim(conn, "research", base - 7_200_000)
    queue_mod.finish(conn, deferred, "deferred", reason="window is 82% used")

    # A run that is genuinely PARKED, which is what "waiting on a human" means.
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('trace-parked', 'delete the railway notes', 'railway', 'mid', "
        "'claude_code', ?, 'needs_approval')",
        (base,),
    )
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, critic_verdict, critic_reason) VALUES "
        "('trace-parked', 'span-1', 'railway', 'Bash', 'irreversible-needs-approval', "
        "'irreversible', ?, 'rm -rf ~/railway-notes', 'challenge', 'the task was read-only')",
        (base,),
    )
    conn.commit()
    conn.close()
    return seeded


def test_the_server_gives_up_on_a_stream_rather_than_waiting_forever(monkeypatch):
    """A server that stays alive but does not answer."""
    import uvicorn

    from core import api as api_mod

    import asyncio
    import types

    def _stub_app(db, trusted_hosts=None):
        app = types.SimpleNamespace()
        app.state = types.SimpleNamespace(shutting_down=asyncio.Event(), loop=None)
        return app

    made = {}
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, **_: made.setdefault("server", self))
    monkeypatch.setattr(api_mod, "create_app", _stub_app)
    from core.api import door as door_mod

    refills = []
    monkeypatch.setattr(door_mod, "_refill_the_model_lists", lambda: refills.append(1))  # no thread asks hostd or a model daemon

    api_mod.serve(port=0, db=None)
    assert refills == [1], "serve() reached the real model-list refill, not the stub"

    server = made.get("server")
    assert server is not None, "serve() never built a server to run"
    timeout = server.config.timeout_graceful_shutdown
    assert timeout, 'uvicorn will wait forever for the SSE stream to close'

    # The cap alone meant every shutdown ended by CANCELLING the stream, so no restart
    # drained cleanly and each one cut whatever was in flight.
    assert not server.openassist_app.state.shutting_down.is_set()
    server.handle_exit(15, None)
    assert server.openassist_app.state.shutting_down.is_set(), (
        "the streams are not told the server is going away until after it has already "
        "given up waiting for them")
    assert server.should_exit, "handle_exit stopped doing uvicorn's own half of the job"

    # This used to render every launchd plist in `deploy/launchd/` and assert the graceful timeout was under
    # the agent's `ExitTimeOut`.


def test_the_events_stream_refuses_a_client_over_the_cap(tmp_path, monkeypatch):
    """the server-side backstop, driven through the REAL route rather than the `Watcher` directly."""
    import asyncio

    from core.api.v1 import runs as runs_mod
    from tests.doubles import fresh_db
    from core.views.surfaces import live as live_mod

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "stream-cap-token")
    monkeypatch.setattr(runs_mod, "_decider", lambda request: "fixed-test-client")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()

    watcher = live_mod.watcher_for(path)

    async def fill():
        return [watcher.subscribe(client="fixed-test-client")
                for _ in range(live_mod.MAX_STREAMS_PER_CLIENT)]

    held = asyncio.run(fill())
    assert not watcher._subs.symmetric_difference(held)

    client = TestClient(create_app(path))
    headers = {"Authorization": "Bearer stream-cap-token"}
    refused = client.get("/api/v1/events/stream", headers=headers)
    assert refused.status_code == 429, refused.text
    # Flattened to one top-level shape — {error, detail, hint} — same as every other
    # error on this API (see `kernel/lib/api.ts`'s comment on why the hint has to lead).
    hint = refused.json()["hint"]
    assert "already open" in hint and str(live_mod.MAX_STREAMS_PER_CLIENT) in hint, hint
    assert "close" in hint.lower(), f'a 429 with no next step is the outage again with a status code attached: {hint!r}'

    for sub in held:
        watcher.unsubscribe(sub)


# The shell at /app inlines the bearer token, and DNS rebinding is the way a hostile page becomes same-origin
# with a loopback port and reads it.


# The host gate above narrows WHICH NAMES reach this port.


@pytest.mark.anonymous
def test_an_unauthenticated_app_request_gets_a_page_and_a_way_in(monkeypatch, seeded):
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    client = TestClient(create_app(seeded))
    for path in ("/app", "/app/runs/deep-link"):
        page = client.get(path)
        # It ANSWERS — this is not the host gate, and a browser with no cookie needs
        # somewhere to sign in. What it must not do is pay the caller for asking.
        assert page.status_code == 200, page.text
        assert "test-token-abc" not in page.text, f"{path} handed out the bearer"
        assert ui.walked_the_sign_in_page(page.text), f'{path} refused without saying how to proceed'


def test_the_shell_itself_carries_no_credential(monkeypatch, seeded):
    """The whole of 6.2, asked at the surface that used to hand it over."""
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    client = TestClient(create_app(seeded))
    page = client.get("/app", headers={"Authorization": "Bearer test-token-abc"})
    assert page.status_code == 200
    assert ui.served_the_shell(page.text), "the bearer no longer opens the shell at all"
    assert "test-token-abc" not in page.text, "the shell still hands out the bearer"
    assert "__OPENASSIST_TOKEN__" not in page.text, "the token slot is still in the page"


@pytest.mark.anonymous
def test_signing_in_opens_this_browser_and_nothing_else(monkeypatch, seeded,
                                                        credentials_process):
    """The browser's whole path, driven as a browser drives it: a urlencoded form post, a 303 to `/app`."""
    from core.api.v1 import account as account_route
    from core.security import account as account_mod

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(seeded.parent / "vault"))
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()

    app = create_app(seeded)
    client = TestClient(app)
    assert client.post("/api/v1/setup",
                       json={"username": "robin", "password": "a long enough one"},
                       headers={"Authorization": "Bearer test-token-abc"}).status_code == 200

    handed = client.post("/api/v1/login",
                         data={"username": "robin", "password": "a long enough one"},
                         headers={"Origin": "http://testserver"},
                         follow_redirects=False)
    assert handed.status_code == 303, handed.text
    assert handed.headers["location"] == "/app"

    cookie = handed.headers["set-cookie"]
    # HttpOnly is the property `window.__OPENASSIST_TOKEN__` could never have: script on
    # the page cannot read this back out. Strict keeps another origin from riding it.
    assert "httponly" in cookie.lower(), cookie
    assert "samesite=strict" in cookie.lower().replace(" ", ""), cookie
    # Not `Secure` over plain http, or the browser drops it and the sign-in loops forever
    # with nothing in any log. See `attach_session`.
    assert "secure" not in cookie.lower().replace("httponly", ""), cookie
    assert "a long enough one" not in cookie and "test-token-abc" not in cookie

    opened = client.get("/app")            # the TestClient kept the cookie
    assert ui.served_the_shell(opened.text), opened.text[:200]

    # A different browser, same server: still at the door.
    stranger = TestClient(app)
    assert ui.walked_the_sign_in_page(stranger.get("/app").text)


@pytest.mark.anonymous
def test_a_wrong_password_is_refused_and_a_forged_cookie_does_not_verify(
        monkeypatch, seeded, credentials_process):
    from core.api.v1 import account as account_route
    from core.security import account as account_mod

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(seeded.parent / "vault-wrong"))
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()

    app = create_app(seeded)
    TestClient(app).post("/api/v1/setup",
                         json={"username": "robin", "password": "a long enough one"},
                         headers={"Authorization": "Bearer test-token-abc"})

    bad = TestClient(app).post("/api/v1/login",
                               data={"username": "robin", "password": "not it at all"},
                               headers={"Origin": "http://testserver"},
                               follow_redirects=False)
    assert bad.status_code == 303, bad.text
    assert "set-cookie" not in {k.lower() for k in bad.headers}
    assert "test-token-abc" not in bad.text
    # AND IT GOES BACK TO THE PAGE, not to JSON in the address bar — the person is still
    # in front of a form they have to retype into, at the page's own address.
    assert bad.headers["location"] == "/app?said=wrong"
    back = TestClient(app).get(bad.headers["location"])
    assert ui.walked_the_sign_in_page(back.text), back.text[:200]
    assert "test-token-abc" not in back.text

    forged = TestClient(app)
    forged.cookies.set(ui.SESSION_COOKIE, "some-id.deadbeef")
    assert ui.walked_the_sign_in_page(forged.get("/app").text)


@pytest.mark.anonymous
def test_rotating_the_api_token_invalidates_every_outstanding_cookie(
        monkeypatch, seeded, credentials_process):
    """The revocation story that survives 6.1: the cookie's HMAC is keyed on the bearer AND the account salt."""
    from core.api.v1 import account as account_route
    from core.security import account as account_mod

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(seeded.parent / "vault-rotate"))
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()

    app = create_app(seeded)
    client = TestClient(app)
    client.post("/api/v1/setup", json={"username": "robin", "password": "a long enough one"},
                headers={"Authorization": "Bearer test-token-abc"})
    client.post("/api/v1/login", data={"username": "robin", "password": "a long enough one"},
                follow_redirects=False)
    assert ui.served_the_shell(client.get("/app").text)

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "rotated-token-xyz")
    after = client.get("/app")
    assert ui.walked_the_sign_in_page(after.text), "a cookie survived the rotation"
    assert "rotated-token-xyz" not in after.text


def test_an_unset_credential_is_not_satisfiable_by_presenting_nothing():
    """`tokens_match` has said this in prose since it was written and nothing watched it."""
    from core.api.v1._base import tokens_match

    assert tokens_match("", "") is False
    assert tokens_match("anything", "") is False
    assert tokens_match("", "the-real-secret") is False
    assert tokens_match("the-real-secret", "the-real-secret") is True


def test_a_non_ascii_credential_is_refused_rather_than_crashing(
        monkeypatch, seeded, credentials_process):
    """`compare_digest` raises TypeError on non-ASCII TEXT."""
    hostile = "\u00ff\ufffd"

    # The single home of the comparison: a refusal, not a TypeError.
    assert apiv1.tokens_match(hostile, "test-token-abc") is False
    assert apiv1.tokens_match("test-token-abc", hostile) is False
    assert not ui.session_is_valid(f"some-id.{hostile}", "test-token-abc")
    assert not ui.session_is_valid(hostile, "test-token-abc")

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(seeded.parent / "vault-hostile"))
    from core.security import account as account_mod

    account_mod.forget_the_cached_salt()
    # AGAINST A REAL ACCOUNT, so the refusal is the PASSWORD's.
    client = TestClient(create_app(seeded))
    assert client.post("/api/v1/setup",
                       json={"username": "robin", "password": "a long enough one"},
                       headers={"Authorization": "Bearer test-token-abc"}
                       ).status_code == 200

    # The form body IS drivable: httpx percent-encodes it, and the route decodes with `errors="replace"`, so
    # this is the path that actually manufactures U+FFFD in real use.
    refused = client.post("/api/v1/login",
                          data={"username": hostile, "password": hostile},
                          follow_redirects=False)
    assert refused.status_code == 303 and refused.headers["location"] == "/app?said=wrong", refused.text


def test_the_two_page_predicates_agree_with_the_two_real_templates():
    """Asserted against the TEMPLATES, both directions."""
    shell = ui.page(env="dev")
    for sign_in in (ui.sign_in_page(env="dev"), ui.sign_in_page(env="dev", setup=True)):
        assert not ui.served_the_shell(sign_in)
        assert ui.walked_the_sign_in_page(sign_in)

    assert ui.served_the_shell(shell)
    assert not ui.walked_the_sign_in_page(shell)


@pytest.mark.anonymous
def test_the_expiry_is_enforced_here_not_by_the_browser(monkeypatch, seeded):
    """`Max-Age` is advice to a client."""
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    minted_at = 1_000_000

    fresh = ui.mint_session("test-token-abc", now=minted_at)
    assert ui.session_is_valid(fresh, "test-token-abc", now=minted_at + 60)
    assert not ui.session_is_valid(fresh, "test-token-abc",
                                   now=minted_at + ui.SESSION_MAX_AGE_S + 1)

    # And the expiry is inside the signature, so editing it forges nothing.
    sid, expires, sig = fresh.split(".")
    forged = f"{sid}.{int(expires) + 10_000_000}.{sig}"
    assert not ui.session_is_valid(forged, "test-token-abc", now=minted_at + 60)

    # MINTED THROUGH THE REAL KEY, so the only thing wrong with this cookie is its AGE. 6.1 keyed the session
    # on `bearer || session_salt`, and a cookie minted on the bare bearer is now refused on the shape of its
    # key before the deadline is ever read — so this stopped being a test about expiry the moment that landed.
    from core.security import account as account_mod

    account_mod.forget_the_cached_salt()
    stale = TestClient(create_app(seeded))
    stale.cookies.set(ui.SESSION_COOKIE,
                      ui.mint_session(account_mod.session_key("test-token-abc"), now=1))
    assert "test-token-abc" not in stale.get("/app").text


def test_the_serve_banner_prints_a_way_in_and_not_a_way_through(monkeypatch):
    """Both launchd plists send this stdout to a persistent `serve.out.log`."""
    from core.api import sign_in_line

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    line = sign_in_line("127.0.0.1", 8000)
    assert "http://127.0.0.1:8000/app" in line
    assert "test-token-abc" not in line, "the banner printed the bearer"
    assert "grant=" not in line and "token=" not in line


def test_the_access_log_is_off_so_a_url_can_never_carry_a_credential_into_it():
    """The other way a grant reaches `serve.out.log`, closed independently of the log level."""
    import ast
    import inspect

    from core.api import door as api_mod

    # This matched `uvicorn.run` alone, and the settings moved to `uvicorn.Config` when the server needed a
    # subclass to drain its streams — at which point the pin found no calls and failed, which is the right
    # failure: a source-reading guard that stops finding its subject must go red rather than pass over an
    # empty list.
    tree = ast.parse(inspect.getsource(api_mod))
    runs = [node for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("run", "Config")
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "uvicorn"]
    assert runs, "core.api no longer starts uvicorn — this pin has gone blind"
    for call in runs:
        off = [kw for kw in call.keywords if kw.arg == "access_log"]
        assert off, f'core/api/door.py:{call.lineno} starts uvicorn without access_log'
        assert off[0].value.value is False


def test_dev_and_prod_do_not_log_each_other_out(monkeypatch, seeded, credentials_process):
    """Cookies are scoped by HOST and never by port, so two instances on one host share them."""
    assert ui.session_cookie_name(8000) != ui.session_cookie_name(8010)
    assert ui.session_cookie_name(None) == ui.SESSION_COOKIE

    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(seeded.parent / "vault-ports"))
    from core.api.v1 import account as account_route
    from core.security import account as account_mod

    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()
    client = TestClient(create_app(seeded), base_url="http://127.0.0.1:8000")
    client.post("/api/v1/setup", json={"username": "robin", "password": "a long enough one"},
                headers={"Authorization": "Bearer test-token-abc"})
    handed = client.post("/api/v1/login",
                         data={"username": "robin", "password": "a long enough one"},
                         follow_redirects=False)
    assert handed.status_code == 303, handed.text
    assert ui.session_cookie_name(8000) in handed.headers["set-cookie"], (
        handed.headers["set-cookie"])


def test_neither_door_page_names_a_command_that_does_not_exist():
    """The first version of this page's ancestor told the owner to run `openassist serve`."""
    import re

    from core.cli import parser as parser_mod

    verbs = set(parser_mod.build_parser()._subparsers._group_actions[0].choices)
    named = set()
    for page in (ui.sign_in_page(setup=True), ui.sign_in_page(setup=False)):
        named |= set(re.findall(r"openassist\s+([a-z][a-z-]*)", page))
    # NAMES WHAT IT MEASURED, both ways: an empty set would pass `named <= verbs` while proving nothing, and
    # that is how this check would rot if the pages stopped naming commands at all.
    assert named, "neither door page names a command, so the comparison below is vacuous"
    assert named <= verbs, f'the door pages name commands this build does not have: {sorted(named - verbs)}'
    assert "unlock" not in verbs, "the command 6.2 removed is still registered"


def test_the_first_run_screen_offers_a_form_and_not_a_command_to_run():
    """A first run against the built stack met a screen telling the user to open a terminal
    and paste two commands — and `openassist` is not on a host PATH, so the first one did not resolve."""
    setup = ui.sign_in_page(setup=True)
    assert ui.SETUP_MARKER in setup
    assert 'action="/api/v1/setup"' in setup and "name=confirm" in setup
    assert "account create" not in setup, 'the first-run screen is telling somebody to go and run a command again'

    # THE SIGN-IN SCREEN NAMES THE RECOVERY, for somebody who has a password and forgot it.
    assert "openassist account password" in ui.sign_in_page()


@pytest.mark.anonymous
def test_app_picks_its_door_screen_by_asking_whether_an_account_exists(
        monkeypatch, seeded, credentials_process):
    """`/app` picks between the two door screens by ASKING whether an account exists."""
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(seeded.parent / "vault-firstrun"))
    from core.security import account as account_mod

    account_mod.forget_the_cached_salt()
    app = create_app(seeded)
    client = TestClient(app)

    first = client.get("/app").text
    assert ui.walked_the_sign_in_page(first)
    assert ui.SETUP_MARKER in first, 'a first run was not offered the form that makes the account'
    assert 'action="/api/v1/login"' not in first, 'a first run was offered a form for a password that does not exist'

    made = client.post("/api/v1/setup",
                       json={"username": "robin", "password": "a long enough one"},
                       headers={"Authorization": "Bearer test-token-abc"})
    assert made.status_code == 200, made.text
    account_mod.forget_the_cached_salt()

    after = TestClient(app).get("/app").text
    assert ui.walked_the_sign_in_page(after)
    assert 'action="/api/v1/login"' in after
    assert ui.SETUP_MARKER not in after

    # AND THE CALLER THAT JUST MADE IT IS INSIDE, which is the half a stranger cannot see.
    assert not ui.walked_the_sign_in_page(client.get("/app").text), 'creating the account did not sign that browser in'


# RESTORED, having been deleted by accident.

def test_an_empty_api_token_cannot_be_signed_around(monkeypatch):
    """An HMAC keyed on "" is a signature anyone can compute."""
    assert ui.mint_session("") == ""
    assert not ui.session_is_valid("id.sig", "")
    assert not ui.session_is_valid("", "real-token")
    assert not ui.session_is_valid("no-separator", "real-token")
    assert ui.session_is_valid(ui.mint_session("real-token"), "real-token")


def test_the_names_the_server_answers_to_come_from_the_bind_and_the_env(monkeypatch):
    """`trusted_host_names` is the seam `serve` feeds the gate from."""
    from core.api import trusted_host_names

    monkeypatch.delenv("OPENASSIST_TRUSTED_HOSTS", raising=False)
    assert trusted_host_names("100.99.98.97") == frozenset({"100.99.98.97"})

    monkeypatch.setenv("OPENASSIST_TRUSTED_HOSTS",
                       " host-a.tailnet-example.ts.net , Spare-Name.example:8000 ,")
    names = trusted_host_names("100.99.98.97")
    assert names == frozenset({"100.99.98.97", "host-a.tailnet-example.ts.net",
                               "spare-name.example"}), names


def test_the_sign_in_page_asks_for_a_password_and_never_for_the_bearer():
    """Its ancestor was a box for the API token, under a paragraph explaining that this product will not print one."""
    page = ui.sign_in_page()
    assert 'name=username' in page and 'name=password' in page
    assert 'action="/api/v1/login"' in page and "method=post" in page
    # NOT THE OLD DOOR, either as a field or as a form action.
    assert "API token" not in page
    assert "/app/session" not in page
    # A PASSWORD MANAGER CAN KEEP IT, which is the only thing that makes a long one
    # survivable — the alternative is the owner choosing one short enough to retype.
    assert "autocomplete=current-password" in page and "autocomplete=username" in page


# The host gate's probes used the legacy `/api/health`, removed with the
# old dashboard; they probe the public v1 health route now and prove the same thing.


def test_health_reports_the_schema_version(client, monkeypatch):
    # No sentinel or vault answers in a unit test, so `ok` needs them stood in (`tests/api/test_health_boundary.py` holds the rest).
    monkeypatch.setattr("core.jobs.scheduler.ready.boundary", lambda: {"sentinel": True, "vault": True})
    body = client.get("/api/v1/health").json()
    assert body["status"] == "ok"
    assert body["schema_version"] >= 2


def test_a_rebound_host_is_refused_before_it_can_read_the_token(monkeypatch, seeded):
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    client = TestClient(create_app(seeded))
    for path in ("/app", "/app/runs/deep-link", "/", "/api/v1/health", "/api/v1/runs"):
        refused = client.get(path, headers={"Host": "rebound.example.com"})
        assert refused.status_code == 400, f"{path} answered a foreign Host"
        assert refused.json()["error"] == "foreign_host"
        # The property under test, stated as the attacker would measure it: the credential
        # and its carrier never appear in what a rebound page can read.
        assert "test-token-abc" not in refused.text
        assert "__OPENASSIST_TOKEN__" not in refused.text
    # The refusal carries the one error shape and a next step, like every other error here.
    body = client.get("/app", headers={"Host": "rebound.example.com"}).json()
    assert body["hint"], "a refusal with no next step teaches nothing"


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "localhost",
                                  "[::1]:8000", "testserver"])
def test_every_name_this_server_answers_to_still_answers(seeded, host):
    """The other half of the allow-list — including the bracketed IPv6 spelling."""
    ok = TestClient(create_app(seeded)).get("/api/v1/health", headers={"Host": host})
    assert ok.status_code == 200, f"{host!r} was refused: {ok.text}"


def test_a_named_remote_bind_answers_to_its_names_and_nothing_else(seeded):
    """The tailnet path, as a person actually walks it: the socket binds the IP that `tailscale ip -4` prints."""
    app = create_app(seeded, trusted_hosts=frozenset(
        {"100.99.98.97", "host-a.tailnet-example.ts.net"}))
    client = TestClient(app)
    for reachable in ("100.99.98.97:8000", "host-a.tailnet-example.ts.net:8000",
                      "host-a.tailnet-example.ts.net"):
        ok = client.get("/api/v1/health", headers={"Host": reachable})
        assert ok.status_code == 200, f"{reachable!r} refused: {ok.text}"
    for foreign in ("100.99.98.98:8000", "other-device.tailnet-example.ts.net"):
        assert client.get("/api/v1/health",
                          headers={"Host": foreign}).status_code == 400, foreign


def test_the_bridge_token_is_forgotten_at_both_paths_it_ever_lived_at(tmp_path, monkeypatch):
    """6.4 removed the seven `/api/v1/tools/` doors and the second bearer that opened them."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_BRIDGE_TOKEN_FILE", str(tmp_path / "moved" / "tok"))
    (tmp_path / "audit").mkdir()
    (tmp_path / "moved").mkdir()

    left = [tmp_path / "bridge_token", tmp_path / "audit" / "bridge_token",
            tmp_path / "moved" / "tok"]
    for path in left:
        path.write_text("a-live-credential-with-no-door\n", encoding="utf-8")

    from tests.doubles import fresh_db

    db = tmp_path / "t.db"
    fresh_db(db)
    create_app(db)

    still = [str(p) for p in left if p.exists()]
    assert not still, f"a credential for a door that is gone is still on disk: {still}"


def test_forgetting_the_bridge_token_deletes_nothing_it_was_not_pointed_at(tmp_path,
                                                                           monkeypatch):
    """The unset branch, which this same commit made the only branch there is."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_BRIDGE_TOKEN_FILE", raising=False)
    (tmp_path / "audit").mkdir()

    bystander = tmp_path / "x"
    bystander.write_text("a file that happens to share the sentinel's name", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    from tests.doubles import fresh_db

    db = tmp_path / "t.db"
    fresh_db(db)
    create_app(db)

    assert bystander.exists(), 'start-up deleted a relative path that was never a bridge token'


def test_an_absent_bridge_token_on_a_read_only_mount_is_not_reported_as_left(
        tmp_path, monkeypatch, capsys):
    """The door mounts `/audit` read-only, and there unlink answers EROFS whether or not the file exists."""
    import errno
    from pathlib import Path

    from core.api.door import _forget_the_bridge_token

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_BRIDGE_TOKEN_FILE", raising=False)

    def read_only(self, *a, **k):
        raise OSError(errno.EROFS, "Read-only file system", str(self))

    monkeypatch.setattr(Path, "unlink", read_only)
    _forget_the_bridge_token()
    assert "could not be removed" not in capsys.readouterr().err

    (tmp_path / "bridge_token").write_text("left", encoding="utf-8")
    _forget_the_bridge_token()
    assert "could not be removed" in capsys.readouterr().err, "a real leftover went unsaid"


def test_health_counts_the_clocks_failing_ticks_and_never_says_why(client, seeded):
    """The host's dead-man reads the count off `/health`, which answers without a bearer."""
    from core.db import migrate as migrations
    from core.jobs.scheduler import liveness

    assert client.get("/api/v1/health").json()["scheduler"] == {"failed_ticks": 0, "last_ok_ms": None}
    conn = migrations.connect(seeded)
    try:
        liveness.beat(conn, jobs=1, tick_s=20.0)
        liveness.record_tick(conn, "PolicyKeyError: agent.silent_days is required")
        liveness.record_tick(conn, "PolicyKeyError: agent.silent_days is required")
    finally:
        conn.close()
    got = client.get("/api/v1/health").json()["scheduler"]
    assert got == {"failed_ticks": 2, "last_ok_ms": None}


def test_health_says_verify_chain_is_null_until_the_job_has_run_then_the_last_check(client, seeded):
    """Measured: `/api/v1/health`'s `verify_chain` field."""
    from core.db import migrate as migrations
    from core.jobs import chain as chain_mod

    first = client.get("/api/v1/health")
    assert first.status_code == 200 and first.json()["verify_chain"] is None
    conn = migrations.connect(seeded)
    try:
        chain_mod.check(conn, now=1234)
    finally:
        conn.close()
    assert client.get("/api/v1/health").json()["verify_chain"] == {
        "checked_ms": 1234, "breaks": [], "alert": "unset"}
