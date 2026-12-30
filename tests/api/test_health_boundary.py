"""`GET /api/v1/health` names what the console works with, and says `degraded` when any of it does not answer."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.jobs.scheduler import ready as ready_mod
from tests.doubles import fresh_db

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

SENTINEL = {"status": "ok", "policy_sha256": "abc"}
STANDING = {"Authorization": "Bearer the-standing-bearer"}


@pytest.fixture
def door(tmp_path, monkeypatch):
    """The door on a fresh database, with the sentinel and the vault answering as `answers` says (a name to what it replied, None for no reply)."""
    fresh_db(tmp_path / "health.db").close()
    answers: dict[str, dict | None] = {"sentinel": SENTINEL, "vault": {"status": "ok"}}
    asked: list[float] = []

    def answer(url, headers=None, timeout=None):
        asked.append(timeout)
        if "sentinel" in url:
            # THE SENTINEL TELLS THE STANDING BEARER'S HOLDER FROM ANYONE ELSE: without the header it answers liveness only, with no policy hash.
            return answers["sentinel"] if headers == STANDING else {"status": "ok"}
        if "agent" in url:
            return answers.get("agent")
        if "rooms" in url:
            return answers.get("rooms")
        if "channels" in url:
            return answers.get("channels")
        return answers["vault"]

    monkeypatch.setattr(ready_mod.gateway_client, "gateway_url", lambda: "http://sentinel:8788")
    monkeypatch.setattr(ready_mod.gateway_client, "bearer_headers", lambda: STANDING)
    monkeypatch.setattr(ready_mod.hostd_client, "base_url", lambda: "http://vault:8787")
    monkeypatch.setattr(ready_mod.cell_client, "base_url", lambda: "http://agent:8081")
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    monkeypatch.delenv("OPENASSIST_ROOMS_URL", raising=False)
    monkeypatch.delenv("OPENASSIST_CHANNELS_URL", raising=False)
    monkeypatch.setattr(ready_mod, "_answer", answer)
    monkeypatch.setattr(ready_mod, "_IN_FLIGHT", {})
    client = TestClient(create_app(tmp_path / "health.db"))
    client.answers, client.asked = answers, asked
    return client


def test_both_answering_is_ok_and_says_so(door):
    body = door.get("/api/v1/health").json()
    assert body["status"] == "ok" and body["ready"] is True and body["reachable"] == {"sentinel": True, "vault": True}


def test_a_vault_that_does_not_answer_turns_the_stack_degraded_and_is_named(door):
    door.answers["vault"] = None
    reply = door.get("/api/v1/health")
    assert reply.status_code == 200, "the pages that read this must still get an answer"
    assert reply.json()["status"] == "degraded" and reply.json()["ready"] is False
    assert reply.json()["reachable"] == {"sentinel": True, "vault": False}


def test_a_sentinel_that_does_not_answer_turns_the_stack_degraded_and_is_named(door):
    door.answers["sentinel"] = None
    body = door.get("/api/v1/health").json()
    assert body["status"] == "degraded" and body["ready"] is False and body["reachable"] == {"sentinel": False, "vault": True}


def test_a_sentinel_that_answers_liveness_only_is_not_reachable_to_the_console(door):
    """Without the standing bearer the sentinel replies `{status: ok}` and no policy hash, and then it mints no capability for this process."""
    door.answers["sentinel"] = {"status": "ok"}
    body = door.get("/api/v1/health").json()
    assert body["status"] == "degraded" and body["reachable"]["sentinel"] is False


def test_the_probes_run_together_and_each_fits_inside_the_container_checks_patience(door, monkeypatch):
    """The compose check gives `/health` four seconds; silent processes must not use them one after another."""
    import threading

    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://agent:8081")
    monkeypatch.setenv("OPENASSIST_ROOMS_URL", "http://rooms")
    # Each probe waits at a four-party barrier before it may answer: only probes in flight together get past it, so passing proves they overlap,
    # however late a worker starts. A wall-clock bound only measured how busy the runner was (#98). 1.5 s stays inside the route's own wait.
    together = threading.Barrier(4, timeout=1.5)
    stranded = []
    answered = ready_mod._answer

    def held(url, headers=None, timeout=None):
        try:
            together.wait()
        except threading.BrokenBarrierError:
            stranded.append(url)
        return answered(url, headers, timeout)

    monkeypatch.setattr(ready_mod, "_answer", held)
    door.get("/api/v1/health")
    assert len(door.asked) == 4 and max(door.asked) <= ready_mod.HEALTH_PROBE_TIMEOUT_S
    assert not stranded, f"the four probes were asked one after the other: {stranded} waited alone"


def test_every_health_call_runs_its_probes_on_the_one_shared_pool(door, monkeypatch):
    """A pool built and torn down per call is a thread per probe per call on a route the container check and the watchdog ask every few seconds."""
    built: list[int] = []
    real = ready_mod.ThreadPoolExecutor

    class Counting(real):
        def __init__(self, *args, **kwargs):
            built.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(ready_mod, "ThreadPoolExecutor", Counting)
    for _ in range(3):
        assert door.get("/api/v1/health").json()["status"] == "ok"
    assert built == [], "a call made its own pool"


def test_a_probe_that_outlives_its_patience_reads_as_not_answering_and_does_not_hold_the_route(door, monkeypatch):
    """With one pool a probe that never returns holds a worker for good, so a call waits for each probe no longer than its patience and a wedged one is a service that does not answer."""
    import threading
    import time

    release = threading.Event()
    answered = ready_mod._answer

    def wedged(url, headers=None, timeout=None):
        if "vault" in url:
            release.wait(10)
            return {"status": "ok"}
        return answered(url, headers, timeout)

    monkeypatch.setattr(ready_mod, "_answer", wedged)
    monkeypatch.setattr(ready_mod, "_PROBE_SLACK_S", 0.1)
    started = time.monotonic()
    try:
        body = door.get("/api/v1/health").json()
    finally:
        release.set()
    assert body["reachable"] == {"sentinel": True, "vault": False} and body["status"] == "degraded"
    assert time.monotonic() - started < ready_mod.HEALTH_PROBE_TIMEOUT_S + 1.5


def test_a_probe_that_never_returns_holds_one_worker_however_many_calls_ask(door, monkeypatch):
    """A worker held by a probe that never returns is not given more."""
    import threading

    release = threading.Event()
    started: list[str] = []
    answered = ready_mod._answer

    def wedged(url, headers=None, timeout=None):
        if "vault" in url:
            started.append(url)
            release.wait(10)
            return {"status": "ok"}
        return answered(url, headers, timeout)

    monkeypatch.setattr(ready_mod, "_answer", wedged)
    monkeypatch.setattr(ready_mod, "_PROBE_SLACK_S", 0.05)
    try:
        for _ in range(6):
            assert ready_mod.boundary(0.05) == {"sentinel": True, "vault": False}
    finally:
        release.set()
    assert len(started) == 1, f"a call that found a probe still running asked for another: {len(started)}"


@pytest.fixture
def stack(door, monkeypatch):
    """A deployment with an agent (which says its runner answers) and a rooms broker (whose engine answers), each silent when its entry is None."""
    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://agent:8081")
    monkeypatch.setenv("OPENASSIST_ROOMS_URL", "http://rooms")
    door.answers["agent"] = {"status": "ok", "service": "agent", "runner": True}
    door.answers["rooms"] = {"ok": True, "engine": True, "runtimes": []}
    return door


def test_a_deployment_with_an_agent_and_rooms_names_all_five(stack):
    body = stack.get("/api/v1/health").json()
    assert body["status"] == "ok" and body["ready"] is True
    assert body["reachable"] == {"sentinel": True, "vault": True, "agent": True, "runner": True, "rooms": True}


def test_an_agent_that_is_down_degrades_the_status_and_leaves_ready_for_the_containers_check(stack):
    """THE START ORDER: the agent comes up after the console's own check passes, and that check reads `ready`. `status` follows the agent, so the product can say it is away."""
    stack.answers["agent"] = None
    body = stack.get("/api/v1/health").json()
    assert body["status"] == "degraded" and body["ready"] is True
    assert body["reachable"] == {"sentinel": True, "vault": True, "agent": False, "runner": False, "rooms": True}, "the runner is reached through the agent: nothing runs a command while it is silent, so it is listed and not left out"


def test_a_runner_the_agent_cannot_reach_is_named_and_degrades_the_status(stack):
    stack.answers["agent"] = {"status": "ok", "service": "agent", "runner": False}
    body = stack.get("/api/v1/health").json()
    assert body["reachable"]["runner"] is False and body["status"] == "degraded" and body["ready"] is True


def test_an_agent_with_no_runner_lists_none_and_is_ok(stack):
    stack.answers["agent"] = {"status": "ok", "service": "agent"}
    body = stack.get("/api/v1/health").json()
    assert "runner" not in body["reachable"] and body["status"] == "ok"


@pytest.mark.parametrize("reply", [None, {"ok": True, "engine": False}], ids=["silent", "no engine"])
def test_rooms_that_cannot_start_a_room_are_not_reachable(stack, reply):
    stack.answers["rooms"] = reply
    body = stack.get("/api/v1/health").json()
    assert body["reachable"]["rooms"] is False and body["status"] == "degraded" and body["ready"] is True


def test_the_rooms_address_is_the_one_the_rooms_client_reads():
    from core.sandbox import rooms

    assert ready_mod._ROOMS_ENV == rooms.URL_ENV


def test_the_channels_service_is_probed_where_deployed_and_named_when_silent(door, monkeypatch):
    monkeypatch.setenv("OPENASSIST_CHANNELS_URL", "http://channels")
    door.answers["channels"] = {"status": "ok", "platforms": ["discord"]}
    assert door.get("/api/v1/health").json()["reachable"] == {"sentinel": True, "vault": True, "channels": True}
    door.answers["channels"] = None
    body = door.get("/api/v1/health").json()
    assert body["reachable"]["channels"] is False and body["status"] == "degraded" and body["ready"] is True


def test_the_channels_address_is_the_one_the_channels_client_reads():
    from core.channels.adapters import client

    assert ready_mod._CHANNELS_ENV == client.URL_ENV
