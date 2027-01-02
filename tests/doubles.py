"""Test doubles the suite shares."""
from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import signal
import sqlite3
import subprocess
import threading
from pathlib import Path
from time import monotonic as _monotonic

from core.db import migrate as migrations

# Set once per worker by `tests/conftest.py::template_db`; None until the session has built it.
TEMPLATE_DB: Path | None = None


def fresh_db(path: Path | str) -> sqlite3.Connection:
    """A migrated database at `path`: the session's template copied there, opened with
    `migrations.connect`.

    The schema is identical for every test, so migrating it per test (110 fsync'd commits)
    is paid 3,200 times for nothing. The template is checkpointed and closed, so it is one
    plain file and a copy is a whole database. A later `migrations.migrate(conn)` on the
    result is a no-op, which is why fixtures that still call it keep working.
    """
    if TEMPLATE_DB is None:
        raise RuntimeError("fresh_db() before the session's template exists; "
                           "tests/conftest.py builds it in an autouse session fixture")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TEMPLATE_DB, target)
    return migrations.connect(target)


def a_model_runs_tasks() -> None:
    """A chat model on this machine, so a task can be switched on (`core.inference.taskmodel`): for a test of what the switch does, not of whether it may."""
    from core.inference import modelcache
    from core.tools import overlay

    modelcache.remember("ollama-local", ["qwen3.8"])
    overlay.write_key("routing", "chain", ["ollama-local/qwen3.8"], nest="models")


#: `OPENASSIST_TEST_CLOCK=HH:MM` sets every test's wall clock to that time today (`set_wall_clock`, wired in `tests/conftest.py`). It is
#: how a test that pairs "N minutes ago" with today's day is found at any hour of the day instead of in the half hour after midnight:
#: `OPENASSIST_TEST_CLOCK=00:05 make test FOCUS=tests/jobs`; `tests/repo/test_wall_clock_edge.py` runs the files with that shape so.
WALL_CLOCK_ENV = "OPENASSIST_TEST_CLOCK"


def set_wall_clock(monkeypatch, at: str):
    """The wall clock the product reads says `at` (`HH:MM`, today in the owner's zone) from now on, and runs on from there; returns that moment.

    The product reads two clocks that agree outside a test: `time.time()` (`core.types.now_ms`, every row's `created_ms`) and
    `clock.memory_day`'s own `datetime.now` (the owner's day, `folder.today()`). Both move, or a row "30 minutes ago" is dated by
    one clock and filed under a day by the other. It keeps ticking, not frozen: a loop that waits on `time.time()` ends, and a
    row `ago_min=30` is older than the idle window by the time the job reads it, not equal to it."""
    import time
    from datetime import datetime

    from core.settings import tz as tz_mod

    hour, minute = (int(part) for part in at.split(":"))
    start = datetime.fromtimestamp(time.time(), tz_mod.owner_zone()).replace(hour=hour, minute=minute, second=0, microsecond=0)
    shift_wall_clock(monkeypatch, start.timestamp() - time.time())
    return start


def shift_wall_clock(monkeypatch, offset_s: float) -> None:
    """Every wall clock the product reads runs `offset_s` seconds from real time, ahead or behind: `time.time()`, and
    `datetime.now()` in each `core.*` module that imported the `datetime` class (`clock.memory_day`, the snapshot sweep, ...).
    A module first imported after this call reads the real `datetime`; under pytest `core` is imported at collection."""
    import sys
    import time
    from datetime import datetime

    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + offset_s)

    class Wall(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(time.time(), tz)

    for name, module in list(sys.modules.items()):
        if name.startswith("core.") and getattr(module, "datetime", None) is datetime:
            monkeypatch.setattr(module, "datetime", Wall)


def join_threads_started_since(already_running: set, timeout_s: float = 60.0,
                               named: tuple[str, ...] | None = None) -> None:
    """Every thread started since `already_running` was taken has ended (only those called one of
    `named`, when given); one that will not fails the caller by name.

    `runbus.launch`, `spawn`, `retry`, `delivery`, `legs` and `relay` start daemon threads that
    outlive the future they hand back (`end_turn` and the grant release run after `set_result`).
    Left running they land in a LATER test on the same xdist worker, in its patched recorder or
    its database, and fail an assertion about a task that test never started. Joined again until
    none is left, because a run's thread starts the delivery's. `timeout_s` only bounds a hang.

    The clock is the one bound at import: a test may patch `time.monotonic` module-wide (one hands it a
    finite iterator), and this runs in the teardown of every test.

    ONE POOL IS NOT A TEST'S: the `/health` probe workers (`core.jobs.scheduler.ready.PROBE_THREAD_PREFIX`) belong to the process, are born in whichever test makes the first
    call on a worker (under xdist, a different one on each), and an idle worker never ends. Those threads, by that name, are passed over; no other thread is.
    """
    from core.jobs.scheduler.ready import PROBE_THREAD_PREFIX

    process_wide = PROBE_THREAD_PREFIX + "_"
    deadline = _monotonic() + timeout_s
    while pending := [t for t in threading.enumerate() if t not in already_running and t.is_alive()
                      and not t.name.startswith(process_wide)
                      and (named is None or t.name in named)]:
        assert _monotonic() < deadline, f'threads this test started are still running after {timeout_s:.0f} s'
        for thread in pending:
            thread.join(max(deadline - _monotonic(), 0.0))


def popen_in_own_group(argv, **kwargs) -> subprocess.Popen:
    """`subprocess.Popen`, with the child leading a process group of its own so `kill_group` can end it
    and everything it started. Use it for any child whose scripts start children (a shell, `make`)."""
    return subprocess.Popen(argv, start_new_session=True, **kwargs)


def kill_group(proc: subprocess.Popen) -> None:
    """End the process group `proc` leads (see `popen_in_own_group`), and only while its leader is NOT reaped.

    A timed-out `subprocess.run` kills only its direct child, and the shell scripts these tests run
    leave grandchildren behind it (a backgrounded `sleep`, a `bash -s` still reading its script):
    they outlive the test, and a stand-in that starts itself again multiplies.

    THE LEADER MUST STILL HOLD THE GROUP ID. A leader that has exited but has not been reaped is a zombie,
    and a zombie keeps its pid and its group id from being handed to anyone else, so a signal to the
    group can only reach the group this test made. Once `wait` has reaped it, an empty group's id is free
    to be reused by another worker's child or by the owner's processes, so a reaped `proc` is left alone
    (and `_no_signals_out_of_the_suite` refuses the signal if anything tries). `communicate_in_group` is
    how a test finishes a child before the reap.
    """
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=30)


def leader_is_unreaped(pid: int) -> bool:
    """Whether `pid` is a child of this process that nobody has reaped yet (a zombie counts), read from
    the kernel with `WNOWAIT` rather than from `Popen.returncode`, which a `waitid` that reaps leaves None."""
    try:
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return False
    return True


def communicate_in_group(proc: subprocess.Popen, input: str | None = None,
                         timeout: float = 300.0) -> tuple[str, str]:
    """`proc.communicate(input, timeout)` for a child from `popen_in_own_group`, except that the group is
    killed while the leader is still unreaped: this waits for the leader to EXIT without reaping it
    (`waitid` with `WNOWAIT`), signals the group while the zombie still pins its id, and only then reaps.
    What the script left running (a backgrounded `sleep`, a stray `bash -s`) ends with it, and its pipes
    close. On a timeout the group is killed the same way and `TimeoutExpired` is raised. `timeout` bounds
    a hang, never a normal run. Output is read by threads that are joined before this returns.
    """
    if proc.returncode is not None:     # finished and reaped by an earlier call: nothing left to read or kill
        return "", ""
    chunks: dict[str, str] = {}
    helpers: list[threading.Thread] = []

    def drain(name: str, stream) -> None:
        chunks[name] = stream.read()

    def feed() -> None:
        with contextlib.suppress(BrokenPipeError, ValueError):
            proc.stdin.write(input)
        with contextlib.suppress(BrokenPipeError, ValueError, OSError):
            proc.stdin.close()

    for name in ("stdout", "stderr"):
        if getattr(proc, name) is not None:
            helpers.append(threading.Thread(target=drain, args=(name, getattr(proc, name)), daemon=True,
                                            name=f"communicate-{name}-{proc.pid}"))
    if input is not None and proc.stdin is not None:
        helpers.append(threading.Thread(target=feed, daemon=True, name=f"communicate-stdin-{proc.pid}"))
    for helper in helpers:
        helper.start()
    deadline = _monotonic() + timeout
    waiting = threading.Event()
    reaped_elsewhere = False
    try:
        while True:
            try:
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                    break
            except ChildProcessError:   # somebody else reaped it: its group id is no longer ours to signal
                reaped_elsewhere = True
                break
            if _monotonic() >= deadline:
                raise subprocess.TimeoutExpired(proc.args, timeout)
            waiting.wait(0.005)
    finally:
        if not reaped_elsewhere:
            kill_group(proc)       # the leader is a zombie or still running: unreaped either way
        for helper in helpers:
            helper.join(30)
    return chunks.get("stdout", ""), chunks.get("stderr", "")


def run_in_own_group(argv, *, input: str | None = None, timeout: float = 300.0,
                     **kwargs) -> subprocess.CompletedProcess:
    """`subprocess.run(argv, capture_output=True, text=True, timeout=timeout)`, but the child leads a
    process group that is killed before the leader is reaped however the call ends, a timeout included
    (`communicate_in_group`). `timeout` bounds a hang, never a normal run."""
    proc = popen_in_own_group(argv, stdin=subprocess.PIPE if input is not None else None,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs)
    out, err = communicate_in_group(proc, input, timeout)
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


class ReplayClient:
    """A `ModelClient` that returns scripted responses instead of calling a model.

    MOVED HERE FROM `core/views/eval/runner.py` when the grading estate was deleted. It had
    always been a test double — the offline golden suite was its only caller, and five
    test files reached across into the product to borrow it. A double that ships in the
    product is a second implementation of the model seam that nothing in production ever
    runs; it belongs on this side of the line, where the things that use it live.

    It satisfies the same Protocol as `ProviderClient`, so the code under test is the real
    code rather than a parallel path that happens to look similar and drifts.
    """

    provider = "ollama-local"

    def __init__(self, replies: list[dict]) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, messages, *, model, temperature=0.0, max_tokens=1024,
             timeout_s=60.0, tools=None, think=None, first_token_s=None):
        from core.inference.model import ChatResult, ToolCall

        self.calls.append({"messages": messages, "tools": bool(tools), "think": think, "max_tokens": max_tokens})
        if not self.replies:
            return ChatResult(text="(no further scripted reply)", model=model,
                              provider=self.provider, tokens_in=10, tokens_out=5)
        reply = self.replies.pop(0)
        return ChatResult(
            text=reply.get("text", ""),
            model=model,
            provider=self.provider,
            tokens_in=int(reply.get("tokens_in", 20)),
            tokens_out=int(reply.get("tokens_out", 10)),
            status=reply.get("status", "ok"),
            tool_calls=tuple(
                ToolCall(id=t.get("id", f"call_{i}"), name=t["name"],
                         arguments=t.get("arguments") or {})
                for i, t in enumerate(reply.get("tool_calls") or [])
            ),
        )


def asks_for_a_checkpoint(messages) -> bool:
    """Whether `messages` is the compaction engine's request: the run's real history, then ONE trailing user message that asks for a checkpoint
    (`core.compaction.domain.checkpoint.instruction`). A scripted client answers it with its summary instead of a turn of the run."""
    last = messages[-1] if messages else {}
    return last.get("role") == "user" and "Write a checkpoint of the conversation above" in str(last.get("content") or "")


def use_scripted_model(monkeypatch, factory, *, slug: str = "ollama-local",
                       model: str = "qwen2.5:7b-instruct") -> None:
    """Make every model call in the product answer from `factory()` — the one exit.

    Sets `models.chain` to `[<slug>/<model>]`, lists
    `model` as installed on `ollama-local` and chosen (so utility work has a local model), and makes
    `core.inference.model.client_for` hand back `factory()` for any role or provider, which is
    where both the loop (`execute_provider`) and the plumbing (critic, summaries) get a
    client. `factory` is called per client, like the constructor it stands in for.
    """
    from core.config import routing as dial_mod
    from core.inference import model as model_mod
    from core.inference import modelcache

    from core.inference import chosen as chosen_mod

    real_listing = modelcache.models_for
    monkeypatch.setattr(modelcache, "models_for",
                        lambda s, *a, **k: (model,) if s == "ollama-local"
                        else real_listing(s, *a, **k))
    monkeypatch.setattr(chosen_mod, "held", lambda: {("ollama-local", model), (slug, model)})      # the owner chose it

    real = dial_mod.Dial.model_chain

    def model_chain(self, role):
        if role == "chat":
            return ((slug, model),)
        return real(self, role)

    monkeypatch.setattr(dial_mod.Dial, "model_chain", model_chain)
    monkeypatch.setattr(model_mod, "client_for", lambda *_a, **_k: factory())


def write_note(relative: str, body: str, *, title: str | None = None,
               tags: tuple[str, ...] = ()) -> str:
    """Put one markdown file in the memory folder, the way a person editing by hand would —
    no write trail, no index. Returns the folder-relative path. Tests index it themselves."""
    from core.memory.adapters import store

    path = store.resolve(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    head = []
    if title:
        head.append(f"title: {title}")
    if tags:
        head.append(f"tags: [{', '.join(tags)}]")
    front = f"---\n{chr(10).join(head)}\n---\n\n" if head else ""
    path.write_text(f"{front}{body.strip()}\n", encoding="utf-8")
    return relative


def an_appliable_kind(monkeypatch, kind: str = "namespace-map", *,
                      supersedes: bool = True) -> str:
    """Make `kind` appliable for one test. Every kind that had an applier wrote into a brain
    and went with the brains (`proposals.APPLIABLE_KINDS` is empty), but the queue's
    accepted-and-unapplied machinery stays for the next kind that earns an applier — so the
    tests of that machinery name a stand-in rather than going vacuous."""
    from core.proposals import proposals as proposals_mod

    monkeypatch.setattr(proposals_mod, "APPLIABLE_KINDS", frozenset({kind}))
    if supersedes:
        monkeypatch.setattr(proposals_mod, "SUPERSEDES_SIBLINGS", frozenset({kind}))
    return kind


def shown(client, approval_id: int, headers: dict | None = None) -> str:
    """The `content_sha256` the card for `approval_id` carries, read the way the interface
    reads it — the tap sends it back, and the door refuses an approval without it
    (`core/security/approvals.shown_sha256`)."""
    card = client.get(f"/api/v1/approvals/{approval_id}", headers=headers or {})
    assert card.status_code == 200, card.text
    return card.json()["content_sha256"]


def wait_for_the_leg(trace_id: str, timeout: float = 20.0) -> None:
    """Wait for the leg a decide started to end. The route answers when the leg is TAKEN UP
    (`relay.resume_taken`), and the leg runs on a thread named for its trace, so a test that reads what the
    leg wrote joins that thread, as a browser waits on the run's stream."""
    deadline = _monotonic() + timeout
    for thread in threading.enumerate():
        if thread.name == f"resume-{trace_id[:8]}":
            thread.join(max(0.0, deadline - _monotonic()))
            assert not thread.is_alive(), f"the leg for {trace_id} was still running after {timeout:.0f} s"


async def wait_until(condition, *, bound: float = 10.0) -> bool:
    """Wait on the running loop until `condition()` holds, for at most `bound` seconds; says whether it held. A test that needs
    "A has happened" before it does B waits on what A leaves behind, where a guessed `sleep` is too short on a loaded runner
    and too long on a quiet one. A bound that runs out is for the caller to say what it proves: carry on to the assertion that
    names the bug, or fail here."""
    deadline = _monotonic() + bound
    while not condition():
        if _monotonic() >= deadline:
            return False
        await asyncio.sleep(0.005)
    return True


def parent_run(conn, conversation: str | None = None, *, source: str = "chat",
               job: str | None = None, status: str = "running") -> str:
    """A run row the way `runbus.queue_run` writes one, then moved to `status`. Shared by the
    subagent-spawn and subagent-sources suites, which both need a background task's parent
    turn without driving a whole foreground run to get one."""
    from core.agent.loop import runbus
    from core.agent.loop.outcome import RunRequest
    from core.types import new_id

    trace = new_id()
    runbus.queue_run(conn, RunRequest(text="the question", trace_id=trace, source=source),
                     trace, conversation_id=conversation)
    with conn:
        conn.execute("UPDATE runs SET status = ?, job = ? WHERE trace_id = ?",
                     (status, job, trace))
    return trace


def answered_parent(conn, conversation: str, parent: str) -> None:
    """The parent turn ends and the door writes its answer — what `deliver_leg` waits for."""
    from core.sessions import store as sessions_mod
    from core.types import now_ms

    with conn:
        conn.execute("UPDATE runs SET status = 'ok', ended_ts = ? WHERE trace_id = ?",
                     (now_ms(), parent))
    sessions_mod.append(conn, conversation, "assistant", "the answer", trace_id=parent,
                        status="ok")


def scripted_asker(client, *, model: str = "m"):
    """A `ClientAsker` that asks the scripted `client` (anything with a `chat` that returns an object
    with `.text`, as the curation tests' scripted clients do), the way the jobs ask in this process."""
    from core.memory.adapters import asker as asker_mod

    return asker_mod.ClientAsker(client, model, conn=None, trace_id="t")


def set_cap(monkeypatch, name: str, value: int) -> None:
    """Make `caps()` answer `value` for `name` and whatever the overlay and the defaults say for
    the rest. The defaults are read-only."""
    from core.memory.domain import caps as caps_mod

    real = caps_mod.caps
    monkeypatch.setattr(caps_mod, "caps", lambda: {**real(), name: value})


def _script_role(monkeypatch, role: str, answer) -> None:
    """Make `core.inference.model.client_for_role(role, …)` answer `answer(**kwargs)`."""
    from core.inference import model as model_mod

    previous = model_mod.client_for_role

    def scripted(asked, **kwargs):
        return answer(**kwargs) if asked == role else previous(asked, **kwargs)

    monkeypatch.setattr(model_mod, "client_for_role", scripted)


def use_job_model(monkeypatch, client=None, *, down: str = "") -> None:
    """Make the model the background jobs ask (`client_for_role("background")`) the scripted `client`, so `curate_now`,
    `run_curate_job`, `flush_idle` and the analyst jobs ask it in this process. `down` is a reason there is no model to
    ask: the run is `blocked` with it."""
    from core.inference import model as model_mod

    def scripted(**_):
        if down:
            raise model_mod.ModelUnavailable(down)
        return client, "m"

    _script_role(monkeypatch, "background", scripted)


def use_page_reader(monkeypatch, say: str = "It says what the page says.") -> list:
    """Make the model that reads web pages (`client_for_role("reader")`) a scripted one that answers `say`, so a `web_fetch`
    runs in this process. Returns the messages of each read it was asked."""
    from core.inference import model as model_mod

    asked: list = []

    class Reader:
        provider = "ollama-local"

        def chat(self, messages, **_):
            asked.append(messages)
            return model_mod.ChatResult(text=say, model="m", provider=self.provider)

    _script_role(monkeypatch, "reader", lambda **_: (Reader(), "m"))
    return asked


class FakeHostd:
    """hostd's forward routes as the transport `core.inference.sdk` sends through: it records each request and
    answers from `routes`, `{path: reply}`, a reply being an `httpx2.Response`, a callable of the request, or a list of
    either (served in turn, the last repeating). `/v1/spend/settle` is answered unless a test scripts it.
    """

    capability = "capability-of-this-turn"

    def __init__(self) -> None:
        self.routes: dict = {}
        self.requests: list = []

    def on(self, path: str, *replies) -> "FakeHostd":
        self.routes[path] = list(replies)
        return self

    def __call__(self, request):
        import httpx2

        self.requests.append(request)
        reply = self.routes.get(request.url.path)
        if reply is None and request.url.path == "/v1/spend/settle":
            return httpx2.Response(200, json={"cost_usd": 0.0})
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        return reply(request) if callable(reply) else reply

    def sent(self, path: str) -> list:
        return [r for r in self.requests if r.url.path == path]


def record_model_call(conn, trace_id: str, on_machine: int | None, *, provider: str = "ollama-local", status: str = "ok") -> None:
    """A model call the run recorded: `on_machine` is what the admission gate measured when the client was built (1 stayed, 0 left, None nobody recorded it)."""
    from core.db.events import SqliteEventSink
    from core.types import Event, new_id, now_ms

    SqliteEventSink(conn).emit(Event(trace_id=trace_id, span_id=new_id(), kind="model_call", provider=provider, model="m",
                                     status=status, ts=now_ms(), on_machine=on_machine))


def google_consents(tmp_path: Path, monkeypatch, *others: str) -> Path:
    """A consent-manifest directory holding the shipped `google` consent and a copy of it under each name in `others`.

    The copies share its vendor, so they sign in through the one Google OAuth client: what a test needs to say that a grant is shared, a
    disconnect names a sibling or the last consent out revokes. The shipped directory holds the one consent (`tests/repo/test_no_plugin_
    manifests.py` holds it there), so a second one can only be a test's own. Both readers of the directory are pointed at it.
    """
    import json

    from core.plugins.connectors import clients, manifest

    shipped = json.loads((manifest.manifest_dir() / "google.json").read_text(encoding="utf-8"))
    directory = tmp_path / "consents"
    directory.mkdir(exist_ok=True)
    for slug in ("google", *others):
        (directory / f"{slug}.json").write_text(json.dumps({**shipped, "name": shipped["name"] if slug == "google" else slug.title()}),
                                                encoding="utf-8")
    monkeypatch.setattr(manifest, "manifest_dir", lambda: directory)
    monkeypatch.setattr(clients, "manifest_dir", lambda: directory)
    return directory


#: The session cookie `owner_at_the_screen` makes the console accept as signed in.
OWNER_COOKIE = "the-owners-session-not-a-real-secret"


def owner_at_the_screen(monkeypatch, client):
    """`client` as the owner's browser on this page: a signed-in session cookie, its own `Origin`, and no bearer, which is what
    `core.api.v1.channels.owner_present` asks of a route only the owner at the screen may use. The cookie's own signing is
    `tests/api/test_account.py`'s subject; here `proved_session` is the stand-in that accepts this one cookie."""
    from core.api.v1 import _base

    monkeypatch.setattr(_base, "proved_session", lambda request: "sid" if request.cookies.get("oa-test") == OWNER_COOKIE else "")
    client.headers["Authorization"] = ""    # an empty header: the suite's autouse bearer (`tests/conftest.py`) is not added over it
    client.headers["Origin"] = "http://testserver"
    client.headers.update(owner_types_the_password(monkeypatch))
    client.cookies.set("oa-test", OWNER_COOKIE)
    return client


def owner_types_the_password(monkeypatch) -> dict[str, str]:
    """The header a gated route reads the owner's password from (rt-31, `core/api/v1/account.require_presence`), with the account check
    stood in to accept that one password: a test whose subject is not the password step drives the route as the owner who typed it. The
    step itself is `tests/api/test_account.py`'s subject. Built at run time: no secret-shaped literal in the tree."""
    from core.api.v1 import account as account_route
    from core.security import account as account_mod

    typed = "-".join(("owner", "typed", "this"))
    monkeypatch.setattr(account_mod, "status", lambda **_k: {"exists": True, "username": "owner"})
    monkeypatch.setattr(account_mod, "verify", lambda _user, password: password == typed)
    import base64

    return {account_route.PRESENCE_HEADER: base64.urlsafe_b64encode(typed.encode("utf-8")).decode("ascii").rstrip("=")}
