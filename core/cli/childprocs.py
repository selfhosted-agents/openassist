"""The processes `openassist serve` owns, and the one list that both spawns and watches them.

The gateway is a child of `serve` (as the scheduler is): launchd supervises the server, the server
owns its children, so they survive a reboot and restart onto new code with every upgrade. `EXPECTED`
is one registry that both spawns and describes them, so a new child cannot be forgotten by one list.
Its one consumer is `serve`, on the host; in compose each service reports its own health.

The port is not ours to take: dev's gateway port may be Docker's proxy for a compose gateway. Ask who
is there first: something answering `/healthz` as a gateway is ours to adopt or replace; anything
else we refuse in front of, loudly, and leave running.

An adopted gateway must be the right one: `/healthz` returns `policy_sha256`, so a gateway enforcing
an older `config/policy.json` is replaced. It must also execute: `probe_gateway` reads `executes`
(shown only to a caller with this instance's bearer), and `_start_one` replaces a matching-hash
gateway without it like a policy mismatch. No in-process fallback: an answering-only gateway refuses
at `broker-unavailable`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from core import datadir
from core import runtime
# `core.security.rails` reaches only `core.datadir`: no cycle to defer around.
from core.security import rails as policy_mod
# `core.security.gateway_client` reaches only `core.datadir` too; `probe_gateway` needs its `bearer_headers()`.
from core.security import gateway_client
from core import version as version_mod
import shutil
import atexit

__all__ = ["Child", "EXPECTED", "start_all", "policy_sha256",
           "probe_gateway", "gateway_binary", "MAX_RESPAWNS"]

#: How many times a child may die before we stop putting it back: a crash loop that gives up leaves
#: the health strip red, which a human can act on.
MAX_RESPAWNS = 5

#: A child that stayed up this long before it died starts its count of crashes again: five deaths in a row are a crash loop, five spread
#: over weeks are not, and giving up on those would leave the clock dead for good with `/health` still saying ok.
HEALTHY_AFTER_S = 600.0

#: First backoff, doubled each time up to a ceiling. A gateway that cannot bind takes
#: milliseconds to fail, so an unbackedoff loop would spin the CPU and fill the log.
BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 30.0

_PROBE_TIMEOUT_S = 1.0


@dataclass(frozen=True)
class Child:
    """One process `serve` starts and stops with itself."""

    key: str
    #: Built at spawn time so the child inherits nothing stale from import time.
    argv: Callable[[Any], list[str]]
    #: True when THIS instance should run it. Both children are single-instance by
    #: nature: one clock per machine, one gateway per port.
    wanted: Callable[[Any], bool]
    #: Set this and the child stays down. Tests need a server without a clock, and the
    #: gate needs a server without a second gateway fighting for the port.
    off_switch: str
    #: Where its port comes from, when it has one. `None` means "no port to watch".
    port_of: Callable[[Any], int | None] = lambda _active: None


def _repo() -> Path:

    return version_mod.REPO


def gateway_source_sha() -> str:
    """A short hash over the gateway's own source, keying a cached binary.

    Every `.go` file plus the module files, sorted, content only; not the git commit, so an
    uncommitted policy edit never gets a stale enforcement binary from the cache.
    """

    root = _repo() / "gateway"
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.go")) + sorted(root.glob("go.*")):
        # The path relative to gateway/, not the basename: a file moving between packages must change the key.
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def gateway_cached_binary() -> Path:
    """Where a built gateway is cached, keyed by the source that produced it.

    Under the data directory (`datadir.derived`), so no new write location; keyed by source hash
    so dev and prod cannot collide and an edit rebuilds automatically.
    """
    # `gateway-cache`, not `gateway-bin`: an orphan file of that name exists in some data directories.
    return datadir.derived("OPENASSIST_GATEWAY_CACHE",
                           "gateway-cache") / f"gateway-{gateway_source_sha()}"


def build_gateway_binary() -> Path | None:
    """Build the gateway into the cache. Returns the path, or None if Go is not here.

    Any machine that produced this checkout has the toolchain, so a missing binary is fixed rather
    than refusing every tool call. Binaries are not committed (megabytes per platform per change);
    a no-toolchain install should get a release artefact.
    """

    if not shutil.which("go"):
        return None
    target = gateway_cached_binary()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        # `exist_ok=True` still raises for a non-directory at the path: degrade to the loud refusal, not a traceback.
        return None
    build = subprocess.run(
        # `./cmd/gateway`, not `./...`: go refuses `-o <file>` for more than one package.
        ["go", "build", "-trimpath", "-o", str(target), "./cmd/gateway"],
        cwd=str(_repo() / "gateway"), capture_output=True, text=True)
    return target if build.returncode == 0 and target.exists() else None


#: The gateway's name inside an installed environment's `bin/`. Not `gateway`, which is a
#: word a venv's bin directory has no business owning.
INSTALLED_GATEWAY = "openassist-gateway"


def gateway_binary() -> Path:
    """Where the Go binary lives: in the worktree being served, never on PATH.

    `gateway/gateway` is a git-ignored build artefact. The worktree artefact wins (a developer
    expects what they just built to run); the cache is consulted only when it is missing.
    """
    named = os.environ.get("OPENASSIST_GATEWAY_BIN", "").strip()
    if named:
        return Path(named)
    built = _repo() / "gateway" / "gateway"
    if built.exists():
        return built
    # The installed location, third: a wheel cannot carry a per-platform binary, so the binary is put in
    # the venv's `bin/` beside it.
    installed = Path(sys.prefix) / "bin" / INSTALLED_GATEWAY
    if installed.exists():
        return installed
    cached = gateway_cached_binary()
    return cached if cached.exists() else built


def policy_sha256() -> str:
    """The hash of the policy this checkout would enforce, for comparison with a running gateway's.

    Delegated to `rails`, never recomputed: the policy is the shipped rails plus the runtime overlay,
    hashed over bytes as the gateway hashes them.
    """

    try:
        return policy_mod.effective_sha256()
    except OSError:
        return ""


def probe_gateway(url: str, *, timeout_s: float = _PROBE_TIMEOUT_S) -> dict[str, Any]:
    """Who is on that port?

    `absent` (nothing listening), `gateway` (answers `/healthz` with a policy hash) or `foreign`
    (anything else, usually Docker): we replace ours and refuse in front of theirs. The bearer rides
    along: `handleHealthz` shows `policy_sha256`, `executes` and `namespaces` only to a caller holding
    this instance's token, and without it a mismatched gateway would be adopted silently.
    """
    try:
        request = urllib.request.Request(
            url.rstrip("/") + "/healthz", headers=gateway_client.bearer_headers())
        with urllib.request.urlopen(request, timeout=timeout_s) as reply:
            payload = json.loads(reply.read().decode())
    except (urllib.error.HTTPError, json.JSONDecodeError):
        # An HTTP error or non-JSON answer is a server that is not a gateway: foreign (never adopt a stranger into the auth path).
        return {"who": "foreign", "detail": "something answered /healthz but not as a gateway"}
    except Exception as exc:
        return {"who": "absent", "detail": f"{type(exc).__name__}"}

    if not isinstance(payload, dict) or "policy_sha256" not in payload:
        return {"who": "foreign", "detail": "answer carried no policy hash"}
    return {"who": "gateway",
            "policy_sha256": str(payload.get("policy_sha256") or ""),
            "policy_version": payload.get("policy_version"),
            "namespaces": payload.get("namespaces") or [],
            # Go's `omitempty` drops a false `executes`, so `bool(None)` reads it correctly.
            "executes": bool(payload.get("executes"))}


def gateway_token_path() -> Path:
    """The bearer the gateway asks for on /authorize and /reload: its own secret, not the API token
    (the legacy `api_token` file is gone on migrated instances). One 0600 file read by the gateway,
    core's client and the adapter's hook; it grants only a verdict."""
    return Path(os.environ.get("OPENASSIST_GATEWAY_TOKEN_FILE", str(datadir.data_root() / "gateway_token")))


def ensure_gateway_token() -> Path:
    """Mint the gateway token if this instance has none; 0600; returns the path."""
    path = gateway_token_path()
    if not path.is_file() or not path.read_text(encoding="utf-8").strip():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(32) + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
    return path


def _gateway_config_path() -> Path:
    """Where the generated `-config` file lives: one per data directory, so dev and prod —
    which never share a `OPENASSIST_DATA_DIR` — never share a file, and a rebuild always
    overwrites what an earlier build of this instance wrote rather than merging with it."""
    return datadir.data_root() / "gateway.json"


def _write_gateway_config(active) -> Path:
    """Write the settings `gateway/cmd/gateway/config.go` resolves from `-config`, and
    return the path.

    `execute: true` is written explicitly, not left to the binary's default. There is no `sandbox`
    key: `config.go` is a strict decoder and refuses it. `token_file` is `ensure_gateway_token()`'s
    path, minted first so it exists before the first `/authorize`. Regenerated on every spawn.
    """
    path = _gateway_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "addr": active.gateway_addr,
        # `shipped_root()`, not the checkout: the gateway refuses to start without its
        # policy, and an installed instance has no repository root to find one under.
        "policy": str(policy_mod.policy_path()),
        "audit_dir": os.environ.get("OPENASSIST_AUDIT_DIR", str(datadir.data_root() / "audit")),
        "token_file": str(ensure_gateway_token()),
        "execute": True,
    }, indent=2) + "\n", encoding="utf-8")
    return path


def _gateway_argv(active) -> list[str]:
    """The command line that spawns this instance's gateway.

    One flag, `-config`, carrying everything `config.go`'s `settings` struct expresses (addr, policy,
    audit_dir, token_file, execute), so no setting hides as a forgotten argv flag. `data_dir` and
    `memory_dir` come from the environment `profile.apply()` stamped, which `Popen` inherits.
    """
    return [str(gateway_binary()), "-config", str(_write_gateway_config(active))]


def _gateway_port(active) -> int | None:
    addr = getattr(active, "gateway_addr", "") or ""
    _, _, port = addr.rpartition(":")
    return int(port) if port.isdigit() else None


#: The registry; `serve` is its one consumer. On the host a child added here is spawned by construction.
EXPECTED: tuple[Child, ...] = (
    Child(
        key="scheduler",
        argv=lambda _active: [sys.executable, "-m", "core.cli", "schedule", "daemon"],
        wanted=lambda active: bool(getattr(active, "scheduler_enabled", False)),
        off_switch="OPENASSIST_NO_SCHEDULER",
    ),
    Child(
        key="gateway",
        argv=_gateway_argv,
        # Every instance wants one. Two instances on one machine have different gateway
        # ports for exactly this reason, so "wanted" is not a single-instance question.
        wanted=lambda _active: True,
        off_switch="OPENASSIST_NO_GATEWAY",
        port_of=_gateway_port,
    ),
)


def start_all(active, *, say=print) -> dict[str, str]:
    """Start every wanted child and keep it started. Returns key -> one-line outcome."""
    outcomes: dict[str, str] = {}
    for child in EXPECTED:
        if not child.wanted(active):
            continue
        if os.environ.get(child.off_switch):
            outcomes[child.key] = f"not started ({child.off_switch} is set)"
            continue
        outcomes[child.key] = _start_one(child, active, say=say)
    return outcomes


def _start_one(child: Child, active, *, say=print) -> str:
    port = child.port_of(active)
    if port is not None:
        url = getattr(active, "gateway_url", f"http://127.0.0.1:{port}")
        found = probe_gateway(url)
        if found["who"] == "foreign":
            # Refuse in front of it: never take down somebody else's service on the way up.
            say(f"  {child.key} NOT started: {port} is held by something that is not a "
                f"gateway ({found['detail']}). Free the port or change gateway_addr in "
                f"this instance's profile; nothing was killed.")
            return "refused: port held by a foreign process"
        if found["who"] == "gateway":
            ours = policy_sha256()
            hash_matches = bool(ours) and found.get("policy_sha256") == ours
            if hash_matches and found.get("executes"):
                say(f"  {child.key} already running on {port} with this build's policy "
                    f"and executing")
                return "adopted"
            if not hash_matches:
                say(f"  {child.key} on {port} is enforcing a different policy than this "
                    f"build ships; replacing it")
            else:
                # Same replacement as a policy mismatch: an answering-only gateway is the wrong process
                # on the port, and every call to it would refuse at `broker-unavailable`.
                say(f"  {child.key} on {port} answers but does not run commands — every "
                    f"/execute call would refuse at broker-unavailable; replacing it")
            _stop_listener(port)

    argv = child.argv(active)
    if child.key == "gateway" and not gateway_binary().exists():
        # Try to fix it before complaining about it.
        say(f"  {child.key} has no binary — building it (this happens once per change)")
        # Confirm, do not assume: the built path and the spawn path are resolved by different functions.
        if build_gateway_binary() is None or not gateway_binary().exists():
            # Still loud, and distinguishable from the pre-fix state. A silent spawn
            # failure looks exactly like the outage this module exists to end.
            say(f"  {child.key} NOT started: no binary at {gateway_binary()}, and no Go "
                f"toolchain to build one. Install Go, or run `cd gateway && go build "
                f"-o gateway ./cmd/gateway` on a machine that has it — every tool call "
                f"will be DENIED until there is one.")
            return "refused: binary missing"
        argv = child.argv(active)
        say(f"  {child.key} built -> {gateway_binary()}")

    try:
        proc = subprocess.Popen(argv, cwd=str(Path.cwd()), stdin=subprocess.DEVNULL)
    except OSError as exc:
        say(f"  {child.key} not started: {type(exc).__name__}: {exc}")
        return f"failed: {type(exc).__name__}"

    say(f"  {child.key} running as pid {proc.pid}")
    runtime.mark_scheduler_child(child.key, proc)
    _supervise(child, active, proc, say=say)
    return f"started pid {proc.pid}"


def _supervise(child: Child, active, proc: subprocess.Popen, *, say=print) -> None:
    """Put it back when it dies, up to a point.

    Every child is watched: launchd watches only the server, and a dead gateway denies every tool call.
    """

    stopping = threading.Event()
    # The current child: `_watch` replaces it on every respawn. A one-element list, since closing over
    # the Popen would make the atexit hook terminate the first child and orphan the live one.
    live = [proc]

    def _watch(first: subprocess.Popen) -> None:
        current = first
        delay = BACKOFF_START_S
        died = 0
        while True:
            lived_from = time.monotonic()
            current.wait()
            if stopping.is_set():
                return
            if time.monotonic() - lived_from >= HEALTHY_AFTER_S:
                died, delay = 0, BACKOFF_START_S
            died += 1
            if died > MAX_RESPAWNS:  # one wait more than respawns: the last is watched
                return say(f"  {child.key} died {died} times; will not be restarted, stays red")
            say(f"  {child.key} exited ({current.returncode}); restarting in {delay:.0f}s "
                f"(attempt {died} of {MAX_RESPAWNS})")
            time.sleep(delay)
            delay = min(delay * 2, BACKOFF_MAX_S)
            if stopping.is_set():
                return
            try:
                current = subprocess.Popen(child.argv(active), cwd=str(Path.cwd()),
                                           stdin=subprocess.DEVNULL)
            except OSError as exc:
                say(f"  {child.key} could not be restarted: {type(exc).__name__}: {exc}")
                return
            live[0] = current
            runtime.mark_scheduler_child(child.key, current)
            say(f"  {child.key} restarted as pid {current.pid}")

    thread = threading.Thread(target=_watch, args=(proc,), name=f"supervise-{child.key}",
                              daemon=True)
    thread.start()

    def _stop() -> None:
        # NOT start_new_session: a child outliving the server that owns it is how two
        # gateways end up on one machine, each with its own idea of the policy.
        stopping.set()
        runtime.mark_scheduler_child(child.key, None)
        with contextlib.suppress(Exception):
            live[0].terminate()
            live[0].wait(timeout=10)

    atexit.register(_stop)


def _stop_listener(port: int, *, wait_s: float = 8.0) -> list[int]:
    """Stop a gateway we have already identified as ours to replace: by port, only after `probe_gateway` said it is a gateway.

    The release path's twin may stop anything on another instance's port; kept apart so that permissive rule stays away from this caller.
    """

    if not shutil.which("lsof"):
        return []
    try:
        found = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
                               capture_output=True, text=True, timeout=20)
    except Exception:
        return []
    pids = [int(p) for p in found.stdout.split() if p.strip().isdigit()]
    for pid in pids:
        with contextlib.suppress(Exception):
            os.kill(pid, 15)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        alive = [p for p in pids if _alive(p)]
        if not alive:
            return pids
        time.sleep(0.2)
    for pid in [p for p in pids if _alive(p)]:
        with contextlib.suppress(Exception):
            os.kill(pid, 9)
    return pids


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
