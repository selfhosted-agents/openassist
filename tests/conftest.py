"""Shared fixtures."""

from __future__ import annotations

import fcntl
import functools
import os
import pathlib
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

# `pytester` is bundled with pytest but off by default; it is how tests/security/test_attacks.py proves the
# @attack(id) harness itself — running a tiny inner suite and reading back pass/fail/xfail, rather than
# guessing at pytest's own xfail(strict=True) behaviour from outside it.
pytest_plugins = ["pytester"]

from core.db import migrate as migrations
from tests import doubles
from tests.doubles import fresh_db


# THE CLOUD-ADAPTER SKIP IS NOT A HELPER IN THIS FILE, and the reason is worth writing down because the
# obvious refactor is the one that does not work here.


@pytest.fixture(autouse=True)
def _the_suite_never_reaches_the_live_credential_boundary(monkeypatch):
    """hostd may be a shared, running process on this machine, and the suite must not touch it."""
    monkeypatch.setenv("OPENASSIST_HOSTD_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", "http://127.0.0.1:1")


@pytest.fixture(autouse=True)
def _what_ollama_has_loaded_is_not_remembered_between_tests():
    """`core.inference.daemon` keeps a read of the daemon for a few seconds. A test that scripts one must not leave it for the next."""
    from core.inference import daemon
    from core.memory.adapters import embedder

    daemon.forget()
    embedder.forget()
    yield
    daemon.forget()


@pytest.fixture
def clock_at(monkeypatch):
    """`clock_at("00:05")`: the wall clock the product reads says that time today in the owner's zone, and runs on from there (`doubles.set_wall_clock`)."""
    return lambda at: doubles.set_wall_clock(monkeypatch, at)


@pytest.fixture(autouse=True)
def _the_clock_the_run_asked_for(_data_dir_is_never_the_owners, monkeypatch):
    """`OPENASSIST_TEST_CLOCK=HH:MM` sets every test's clock at its start. Unset, the suite reads the real one."""
    if at := os.environ.get(doubles.WALL_CLOCK_ENV):
        doubles.set_wall_clock(monkeypatch, at)


@pytest.fixture
def fake_hostd(monkeypatch):
    """hostd's forward routes behind the provider SDKs, and a turn capability in flight."""
    import httpx2

    from core.clients import hostd as hostd_client
    from core.inference import sdk
    from tests.doubles import FakeHostd

    fake = FakeHostd()
    fake.slept = []
    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(fake))
    monkeypatch.setattr(hostd_client, "_token", lambda: fake.capability)
    monkeypatch.setattr(sdk, "sleep", fake.slept.append)
    return fake


@pytest.fixture
def credentials_process(monkeypatch):
    """A REAL hostd, in this process, answering the courier — the boundary a test wants."""
    from fastapi.testclient import TestClient

    from core.clients import hostd as hostd_client
    from hostd import server as hostd_server

    token = "conftest-credentials-bearer"
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", token)
    client = TestClient(hostd_server.create_app(token))

    def _through_the_app(path, *, method="GET", body=None, timeout=30.0, opener=None):
        response = client.request(
            method, path, json=body,
            headers={"Authorization": f"Bearer {token}"})
        if response.status_code >= 400:
            raw = response.text[:400]
            detail = raw
            try:
                parsed = response.json()
                detail = parsed.get("detail", parsed) if isinstance(parsed, dict) else parsed
            except ValueError:
                pass
            raise hostd_client.HostdRefused(
                f"hostd answered {response.status_code} for {path}: {raw}",
                status=response.status_code, detail=detail)
        return response.json() if response.content else {}

    monkeypatch.setattr(hostd_client, "fetch_json", _through_the_app)

    # THE SDK ROAD ENDS AT THE SAME APP: a listing or an embedding is the provider SDK pointed at hostd's forward
    # route, not a `fetch_json`, so the refusals a test reads are still hostd's own.
    import httpx2

    from core.inference import sdk

    def _into_the_app(request: httpx2.Request) -> httpx2.Response:
        answer = client.request(request.method, request.url.raw_path.decode(), content=request.content,
                                headers=dict(request.headers))
        headers = {k: v for k, v in answer.headers.items()
                   if k.lower() not in ("content-length", "content-encoding", "transfer-encoding")}
        return httpx2.Response(answer.status_code, headers=headers, content=answer.content)

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(_into_the_app))
    return client


@pytest.fixture(autouse=True)
def _cards_ask_for_the_password_at_risky(monkeypatch, request):
    """The suite's password walls (rt-31) drive the classifier, which `approvals.reauth: risky` puts in force."""
    import importlib

    if request.node.get_closest_marker("shipped_reauth"):
        return

    monkeypatch.setattr(importlib.import_module("core.api.v1.approvals"), "_reauth", lambda conn: "risky")
    monkeypatch.setattr(importlib.import_module("core.security.approval_queue"), "_reauth", lambda conn: "risky")


@pytest.fixture(autouse=True)
def _the_suite_never_reaches_the_live_gateway(monkeypatch):
    """The gateway is the hostd lesson, one service over — found the same way, by evidence."""
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", "http://127.0.0.1:1")


@pytest.fixture(autouse=True)
def _no_standing_bearer_unless_the_test_makes_one(_suite_data_dir, monkeypatch):
    """The suite holds no gateway token, so a job's capability mint against port 1 above is skipped."""
    monkeypatch.delenv("OPENASSIST_GATEWAY_TOKEN", raising=False)
    (_suite_data_dir / "gateway_token").unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _a_read_is_posted_to_nobody(monkeypatch):
    """A read's words are told to the sentinel before the model is shown them."""
    from core.security import turn as turn_mod

    monkeypatch.setattr(turn_mod, "read_posted", lambda *a, **k: True)


@pytest.fixture(autouse=True)
def _profile_state_is_per_test():
    """Profile state is process-global and mutable. Make it per-test."""
    from core import profile as profile_mod

    keys = set(profile_mod._DERIVED) | {
        "OPENASSIST_DATA_DIR", "OPENASSIST_PORT", "OPENASSIST_GATEWAY_ADDR", "OPENASSIST_GATEWAY_URL"}
    profile_mod.reset(forget_published=True)
    before = {key: os.environ.get(key) for key in keys}
    yield
    profile_mod.reset(forget_published=True)
    for key, value in before.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


@pytest.fixture(autouse=True)
def _registration_hooks_point_at_the_real_loop():
    """`core.security.approvals` and the jobs that ask `core.jobs.scheduler.hooks.outside_content` call up into a
    higher layer through a registered slot, never an import (the layers contract)."""
    from core.agent.loop import bootstrap as bootstrap_mod

    bootstrap_mod.register_hooks()


@contextmanager
def no_dotenv_key_outlives_the_caller():
    """The body of the fixture below, as something a test can drive without being second.

    A guard whose only expression is an autouse fixture can be pinned in exactly one way —
    write test A that dirties the process and test B that checks it was cleaned, and hope
    they land on the same worker in that order. That is the shape of the very bug this
    guard exists to remove, and under `-n auto` the two halves are distributed
    independently, so the pin would be green whenever they were split. Naming the mechanism
    makes it drivable inside ONE test, in argument order, on any worker.
    """
    from core.util import dotenv

    published = {key: os.environ.get(key) for key in dotenv.loaded_keys()}
    for key in published:
        os.environ.pop(key, None)
    try:
        yield published
    finally:
        for key in dotenv.loaded_keys() - set(published):
            os.environ.pop(key, None)
            dotenv.forget(key)
        for key, value in published.items():
            if value is not None:
                os.environ[key] = value


@pytest.fixture(autouse=True)
def _no_dotenv_key_outlives_the_test_that_published_it():
    """A variable this process took from a FILE is per-test. Autouse, and the third of these."""
    with no_dotenv_key_outlives_the_caller():
        yield


@pytest.fixture(autouse=True)
def _the_vault_audit_forgets_the_last_tests_trails():
    """`core.security.vault_audit` remembers, for the life of the process, every trail path it has seen non- empty."""
    audit = sys.modules.get("core.security.vault_audit")
    if audit is not None:
        audit._SEEN_NON_EMPTY.clear()
    yield


@pytest.fixture(autouse=True)
def _no_embedding_retry_outlives_its_test(monkeypatch):
    """A failed embedding pass arms one retry on a timer (`core.jobs.embed`); none may fire in another test's data dir, and the flags that say it is armed are per test."""
    from core.jobs import embed

    monkeypatch.setattr(embed, "_later", lambda seconds, work: None)
    monkeypatch.setattr(embed, "_retried", False)
    monkeypatch.setattr(embed, "_fired", False)


@pytest.fixture(scope="session")
def _suite_data_dir(tmp_path_factory):
    """One scratch data dir for the whole session — the configuration verified green."""
    return tmp_path_factory.mktemp("openassist-data")


@pytest.fixture(autouse=True)
def _the_job_ledger_is_a_tests_own(tmp_path, monkeypatch):
    """The console's record of presses and clock claims (`core.security.jobledger`) is per test."""
    from core.security import jobledger

    monkeypatch.setattr(jobledger, "path", lambda: tmp_path / "job-ledger.json")


@pytest.fixture(autouse=True)
def _the_space_filings_are_a_tests_own(tmp_path, monkeypatch):
    """The console's record of which space each conversation is filed under and which areas are sealed."""
    from core.sessions import filings

    monkeypatch.setattr(filings, "path", lambda: tmp_path / "space-filings.json")


@pytest.fixture(autouse=True)
def _the_mode_record_is_a_tests_own(tmp_path, monkeypatch):
    """The console's record of each conversation's mode (`core.sessions.moderecord`) is per test: a mode one test set would otherwise be minted for the next's chat."""
    from core.sessions import moderecord

    monkeypatch.setattr(moderecord, "path", lambda: tmp_path / "chat-modes.json")


@pytest.fixture(autouse=True)
def _data_dir_is_never_the_owners(_suite_data_dir, monkeypatch):
    """No test resolves a real `./data`."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(_suite_data_dir))
    yield _suite_data_dir


class SignalledOutOfTheSuite(AssertionError):
    """A test tried to send a real signal to a process it did not create."""


@pytest.fixture(autouse=True)
def _no_signals_out_of_the_suite(monkeypatch):
    """No test may signal a process."""
    real_kill = os.kill
    real_killpg = os.killpg
    ours: dict[int, subprocess.Popen] = {}
    led: set[int] = set()

    real_popen_init = subprocess.Popen.__init__

    def remember(self, *args, **kwargs):
        real_popen_init(self, *args, **kwargs)
        ours[self.pid] = self
        if kwargs.get("start_new_session") or kwargs.get("process_group") == 0:
            led.add(self.pid)

    def refuse_group(pgid, sig):
        if sig == 0:
            return real_killpg(pgid, sig)
        leader = ours.get(pgid)
        if leader is not None and pgid in led and leader.returncode is None:
            return real_killpg(pgid, sig)
        raise SignalledOutOfTheSuite(
            f"a test tried to send signal {sig} to process group {pgid}, which this suite did not "
            f"create or whose leader is already reaped (its id may be anyone's by now). Kill a "
            f"group while its leader is unreaped: `doubles.communicate_in_group` or `kill_group`."
        )

    def refuse(pid, sig, *rest):
        if sig == 0:
            return real_kill(pid, sig, *rest)
        child = ours.get(pid)
        # `returncode` is an attribute read, not a `poll()` — asking would race asyncio's
        # own reaping. Still None means the object still owns that pid.
        if child is not None and child.returncode is None:
            return real_kill(pid, sig, *rest)
        raise SignalledOutOfTheSuite(
            f"a test tried to send signal {sig} to pid {pid}, which this suite did not "
            f"spawn. The suite does not signal other people's processes: it can share a "
            f"machine with a running instance, and signalling one would stop it. If a test "
            f"needs to exercise a stop path on something it did not start, fake the stop."
        )

    monkeypatch.setattr(subprocess.Popen, "__init__", remember)
    monkeypatch.setattr(os, "kill", refuse)
    monkeypatch.setattr(os, "killpg", refuse_group)


@pytest.fixture(autouse=True)
def _no_scheduler_child_outlives_its_test():
    """`core.runtime._scheduler_child` is a process-wide global, not a fixture."""
    from core import runtime

    runtime.set_scheduler_child(None)
    yield
    runtime.set_scheduler_child(None)


@pytest.fixture
def threads_end_with_the_test(monkeypatch):
    """Every thread the test (or the code under it) started has ended before the test does."""
    from core.agent.loop import resume_retry
    from core.agent.subagents import delivery as delivery_mod

    already_running = set(threading.enumerate())
    yield
    monkeypatch.setattr(delivery_mod, "foreground_busy", lambda *_a, **_k: False)
    resume_retry.stop()                 # an approval the test could not carry on keeps asking for hours: it ends with the test
    doubles.join_threads_started_since(already_running)


@pytest.fixture(autouse=True)
def _no_resume_retry_outlives_its_test():
    """`core.agent.loop.resume_retry` asks again for hours when an approved run could not be carried on."""
    from core.agent.loop import resume_retry

    yield
    resume_retry.stop()


@pytest.fixture(autouse=True)
def _the_critic_thread_ends_with_its_test(monkeypatch):
    """`core.security.critic._within` reviews on a thread named `critic` and, past its wall."""
    already_running = set(threading.enumerate())
    yield
    doubles.join_threads_started_since(already_running, named=("critic",))


@pytest.fixture
def db(tmp_path):
    conn = fresh_db(tmp_path / "test.db")
    yield conn
    conn.close()


@pytest.fixture
def db_conn(tmp_path, monkeypatch):
    """A migrated database that is also the one `migrate.connect()` would open."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


@pytest.fixture(scope="session", autouse=True)
def template_db(tmp_path_factory) -> Path:
    """Migrate ONE database per session and let `fresh_db` copy it (`tests.doubles`)."""
    base = tmp_path_factory.getbasetemp()
    shared = base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base
    shared.mkdir(parents=True, exist_ok=True)
    template = shared / "template.db"
    with open(shared / "template.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if not template.exists():
                building = shared / "template.building.db"
                conn = migrations.connect(building)
                migrations.migrate(conn)
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.close()
                os.replace(building, template)
                with open(shared / "builds.log", "a") as log:
                    log.write(f"{os.getpid()}\n")
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    doubles.TEMPLATE_DB = template
    return template


@pytest.fixture(autouse=True)
def _test_connections_skip_the_fsync(monkeypatch):
    """`PRAGMA synchronous=OFF` on every connection `migrate.connect` opens in a test."""
    real = migrations.connect

    @functools.wraps(real)
    def connect(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.execute("PRAGMA synchronous=OFF")
        return conn

    monkeypatch.setattr(migrations, "connect", connect)


SUITE_API_TOKEN = "suite-bearer-token"


@pytest.fixture(autouse=True)
def _the_suite_holds_a_bearer_by_default(monkeypatch, request):
    """Every `TestClient` request carries the API token unless the test says otherwise."""
    monkeypatch.setenv("OPENASSIST_API_TOKEN", os.environ.get("OPENASSIST_API_TOKEN")
                       or SUITE_API_TOKEN)
    if request.node.get_closest_marker("anonymous") is not None:
        return
    try:
        from starlette.testclient import TestClient
    except ImportError:  # pragma: no cover — starlette is a hard dependency
        return

    original = TestClient.request

    def request(self, method, url, *args, headers=None, **kwargs):
        supplied = {k.lower() for k in (headers or {})} | {k.lower() for k in self.headers}
        if "authorization" not in supplied:
            token = os.environ.get("OPENASSIST_API_TOKEN", "")
            headers = {**(headers or {}), "Authorization": f"Bearer {token}"}
        return original(self, method, url, *args, headers=headers, **kwargs)

    monkeypatch.setattr(TestClient, "request", request)


# Eight test files each had a private helper that shelled `git ls-files` to answer the same question — "what
# would a clone receive" — which is the population every tree-wide guard draws from: the identity scan, the
# ticket census, the doc-reference index, the published-tree check, the pointer resolver.

@pytest.fixture(scope="session")
def tracked_files() -> tuple[str, ...]:
    """Every path `git ls-files` reports, relative to the repository root."""
    return _tracked_files()


@functools.lru_cache(maxsize=None)
def _tracked_files() -> tuple[str, ...]:
    """The same answer, callable at import time."""
    import subprocess

    listed = subprocess.run(
        ["git", "-C", str(pathlib.Path(__file__).resolve().parents[1]), "ls-files"],
        capture_output=True, text=True, check=False)
    return tuple(line for line in listed.stdout.splitlines() if line.strip())


# SEVEN HAND-ROLLED DOUBLES, and none of them was spawning anything.

class Spawned:
    """What would have been started, had anything been started.

    `argv` is the list of command lines, in order. `calls` keeps the keyword arguments
    beside them, because several of these tests are about the CWD or the environment a
    child would have been given rather than about the command itself.
    """

    def __init__(self) -> None:
        self.argv: list[list[str]] = []
        self.calls: list[dict] = []

    def __len__(self) -> int:
        return len(self.argv)

    def __bool__(self) -> bool:
        return bool(self.argv)

    def __iter__(self):
        return iter(self.argv)

    #: What a recorded `subprocess.run` answers with. Set these before the call in a test
    #: that is about how the product handles a child FAILING.
    returncode = 0
    stdout = ""
    stderr = ""

    def record(self, argv, **kwargs):
        self.argv.append([str(a) for a in argv])
        self.calls.append(kwargs)
        return self

    def completed(self, argv, **kwargs):
        self.record(argv, **kwargs)
        return subprocess.CompletedProcess(args=list(argv), returncode=self.returncode,
                                           stdout=self.stdout, stderr=self.stderr)


@pytest.fixture
def no_spawn(monkeypatch) -> Spawned:
    """`subprocess.Popen` and `subprocess.run` record instead of starting. Returns the recorder."""
    spawned = Spawned()
    monkeypatch.setattr(subprocess, "Popen", spawned.record)
    monkeypatch.setattr(subprocess, "run", spawned.completed)
    return spawned


@pytest.fixture
def no_network(monkeypatch) -> list[tuple]:
    """Every `socket.connect` is recorded and refused. Returns the addresses tried."""
    import socket as socket_mod

    dialled: list[tuple] = []
    original = socket_mod.socket.connect

    def connect(self, address, *args, **kwargs):
        dialled.append(address)
        raise OSError("refused by the no_network fixture")

    monkeypatch.setattr(socket_mod.socket, "connect", connect)
    assert original is not connect
    return dialled


@pytest.fixture()
def host_lane(monkeypatch):
    """The host sandbox driver: `bash` runs in this process and no runner can be down."""
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")


@pytest.fixture(scope="session")
def gateway_binary(tmp_path_factory):
    """The Go gateway of this tree, built ONCE for the whole run and shared by every xdist worker."""
    import fcntl
    import shutil

    given = os.environ.get("OPENASSIST_GATEWAY_BIN")
    if given:
        return Path(given)
    if shutil.which("go") is None:
        pytest.skip("go toolchain not available")
    shared = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        shared = shared.parent
    binary = shared / "gateway-under-test"
    with open(shared / "gateway-under-test.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not binary.exists():
            repo = Path(__file__).resolve().parents[1]
            built = subprocess.run(["go", "build", "-o", str(binary), "./cmd/gateway"],
                                   cwd=repo / "gateway", capture_output=True, text=True,
                                   timeout=600)
            assert built.returncode == 0, built.stderr
    return binary


@pytest.fixture(scope="session")
def bundle():
    """The built UI bundle, `core/ui/static/dist`: built once when absent or older than the sources."""
    import shutil

    from core.views.surfaces import ui

    repo = Path(__file__).resolve().parents[1]
    dist = repo / "core" / "ui" / "static" / "dist"
    with open(dist.with_name("dist.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (not (dist / "app.js").exists()
                or ui.build_info().get("source_hash") != ui.source_hash()):
            assert shutil.which("npm"), "no npm on PATH: the bundle cannot be built (`npm --prefix frontend ci`)"
            built = subprocess.run(["make", "build"], cwd=repo, capture_output=True, text=True,
                                   timeout=600)
            assert built.returncode == 0, f"`make build` failed:\n{built.stdout}{built.stderr}"
    return dist


@pytest.fixture(autouse=True)
def _no_embedding_watch_outlives_its_test():
    """`_cmd_serve` (the console's start) subscribes the embedding pass to every index write and nothing ends it."""
    yield
    from core.jobs import embed as embed_mod
    embed_mod.unsubscribe()


def _repo_sets():
    """tools/repo_sets.py, the one home of the tooling and bench lists (tools/ is a script directory, not a package)."""
    import importlib.util
    if "repo_sets" not in sys.modules:
        spec = importlib.util.spec_from_file_location("repo_sets", Path(__file__).resolve().parents[1] / "tools" / "repo_sets.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules["repo_sets"] = module
    return sys.modules["repo_sets"]


# A test that needs npm (the built bundle) or go (the gateway binary), by fixture -> its marker: a PR whose lanes skip that
# toolchain runs the PR tier without it (tools/repo_sets.py `pr_marks`), so its docs guards still run.
TOOLCHAIN_FIXTURES = {"bundle": "needs_npm", "gateway_binary": "needs_go"}


def pytest_collection_modifyitems(config, items):
    """Mark the tooling tests `tooling` and the memory bench `bench` by path, from the lists in tools/repo_sets.py: `make check`
    leaves them out unless the change touches their paths (tools/check_scope.py)."""
    sets = _repo_sets()
    marks = {**{p: "tooling" for p in sets.TOOLING_TESTS}, **{p: "bench" for p in sets.BENCH_TESTS}}
    root = Path(config.rootpath)
    for item in items:
        try:
            rel = item.path.relative_to(root).as_posix()
        except ValueError:          # a pytester inner suite lives outside the repository
            continue
        if rel in marks:
            item.add_marker(marks[rel])
        for fixture in TOOLCHAIN_FIXTURES.keys() & set(getattr(item, "fixturenames", ())):
            item.add_marker(TOOLCHAIN_FIXTURES[fixture])


@pytest.fixture
def refusing_off(monkeypatch):
    """A vault whose owner turned refusing unchosen models off (`hostd/chosen.py`, rt-75): for tests of forwarding, not of choosing.
    Answers the shipped switch it replaced, for `new_install`."""
    from hostd import chosen
    shipped = chosen.NEW_RECORD
    monkeypatch.setattr(chosen, "NEW_RECORD", {})
    return shipped


@pytest.fixture
def new_install(refusing_off, monkeypatch):
    """A new install's vault with the switch as shipped (rt-75), whatever a module's `refusing_off` set first: a shipped default that
    stopped refusing fails the tests that use it."""
    from hostd import chosen
    monkeypatch.setattr(chosen, "NEW_RECORD", refusing_off)
