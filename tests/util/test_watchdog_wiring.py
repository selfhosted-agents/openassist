"""Each long-running service starts its own watchdog on the check that asks ITS OWN route."""

from __future__ import annotations

import http.client
from types import SimpleNamespace

import pytest

from core.util import watchdog


@pytest.fixture
def started(monkeypatch):
    """What each service hands `watchdog.start`: its name and the check, which is only built here, never run."""
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(watchdog, "start", lambda name, check, **_kw: calls.append((name, check)))
    return calls


def asked_of(check) -> tuple[str, int | None, str]:
    """The (host, port, path) a check built by `watchdog.http_ok` asks, read by letting it dial a connection class that records."""
    seen: list = []

    class Recording(http.client.HTTPConnection):
        def request(self, method, url, *a, **k):
            seen.append((self.host, self.port, url))
            raise OSError("not dialled")

        def close(self):
            pass

    real = http.client.HTTPConnection
    http.client.HTTPConnection = Recording
    try:
        with pytest.raises(OSError):
            check()
    finally:
        http.client.HTTPConnection = real
    return seen[0]


def test_hostd_asks_its_own_healthz_on_the_port_it_serves(started, monkeypatch):
    import hostd.server as server_mod

    monkeypatch.setattr(server_mod, "create_app", lambda: object())
    monkeypatch.setitem(__import__("sys").modules, "uvicorn", type("U", (), {"run": staticmethod(lambda *a, **k: None)})())
    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_HOSTD", "1")
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", "t")
    monkeypatch.delenv("OPENASSIST_HOP_DIR", raising=False)

    server_mod.serve(host="127.0.0.1", port=8787)

    assert [name for name, _ in started] == ["hostd"]
    assert asked_of(started[0][1]) == ("127.0.0.1", 8787, "/healthz")


def test_the_console_asks_its_own_health_route_and_takes_a_degraded_answer_for_an_answer(started, monkeypatch, tmp_path):
    import uvicorn

    from core.api import door

    monkeypatch.setattr(door, "_refill_the_model_lists", lambda: None)
    monkeypatch.setattr(door, "create_app", lambda *a, **k: SimpleNamespace(state=SimpleNamespace()))  # `serve` sets `app.state.bind`
    monkeypatch.setattr(door.hops, "attach", lambda *a, **k: None)
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: None)

    door.serve("127.0.0.1", 8080, tmp_path / "t.db")

    assert [name for name, _ in started] == ["console"]
    assert asked_of(started[0][1]) == ("127.0.0.1", 8080, "/api/v1/health")


def test_the_rooms_broker_reclaims_before_it_answers_and_asks_its_own_socket_with_the_engines_patience(started, monkeypatch, tmp_path):
    from core.rooms.adapters import serve as serve_mod
    from core.rooms.adapters.engine import ENGINE_TIMEOUT_S
    from core.tools import outputfilter
    from core.util import hops

    order: list[str] = []
    monkeypatch.setenv(hops.HOP_DIR_ENV, str(tmp_path / "hops"))
    monkeypatch.setattr(serve_mod, "grants_from", lambda table: object())
    monkeypatch.setattr(serve_mod, "create_app", lambda *a, **k: object())
    monkeypatch.setattr(serve_mod, "images_from", lambda *a, **k: object())
    monkeypatch.setattr(serve_mod, "_sweep_forever", lambda broker: None)
    monkeypatch.setattr(serve_mod.hops, "load", lambda: object())
    monkeypatch.setattr(serve_mod.hops, "run", lambda *a, **k: order.append("serving"))
    monkeypatch.setattr(serve_mod.Broker, "reclaim", lambda self, say: order.append("reclaimed"))

    serve_mod.serve({"OPENASSIST_ROOMS_DIR": str(tmp_path / "rooms")}, clean=outputfilter.strip_secrets)

    assert order == ["reclaimed", "serving"] and [name for name, _ in started] == ["rooms"]
    seen: list = []

    class Recording:
        def __init__(self, host, timeout=None):
            seen.append((host, timeout))

        def request(self, method, url):
            seen.append((method, url))
            raise OSError("not dialled")

        def close(self):
            pass

    monkeypatch.setattr(watchdog.hops, "HopConnection", Recording)
    with pytest.raises(OSError):
        started[0][1]()
    assert seen == [("rooms", ENGINE_TIMEOUT_S + 5), ("GET", "/healthz")]
