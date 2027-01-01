"""The compose file as a set of claims, checked without a daemon: the half that holds with no Docker."""

from __future__ import annotations

import http.server
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tests.deploy import journey_view
from tests.deploy.test_network_reach import STACKS
from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
TABLE = (REPO / "deploy" / "uids.table").read_text(encoding="utf-8")

#: The root one-shots that apply `deploy/uids.table` (`test_uid_table.py` pins each); exempt from the "only X mounts this volume" walls.
INITIALIZERS = {line.split()[1] for line in TABLE.splitlines() if line.startswith("initializer ")}

pytestmark = pytest.mark.skipif(not COMPOSE.exists(), reason="no compose file yet")


def _compose() -> dict:
    import yaml  # a plain import, not importorskip: this file must not decide not to run

    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def _mounts(services: dict, name: str) -> list[str]:
    return [str(v) for v in (services[name].get("volumes") or [])]


def _holders(services: dict, volume: str) -> list[str]:
    """The services (initializers aside) that mount `volume`, in file order."""
    return [n for n in services if n not in INITIALIZERS
            and any(m.startswith(f"{volume}:") for m in _mounts(services, n))]


def _env(services: dict, name: str) -> dict:
    return services[name].get("environment") or {}


def _argv_vectors(path: Path) -> list[tuple[int, list[str]]]:
    """Every literal argument vector in a Python file: the string args of each call and the string elements of each list.

    It reads commands, not text: scanning lines trips on the docstrings that explain a rule, and stripping strings
    blinds the guard to a command written as a list.
    """
    import ast

    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, ValueError):                                      # pragma: no cover
        return []

    def strings(nodes) -> list[str]:
        return [n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]

    out: list[tuple[int, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple)):
            out.append((node.lineno, strings(node.elts)))
        elif isinstance(node, ast.Call):
            out.append((node.lineno, strings(node.args)))
    return out


def _shell_vectors(path: Path) -> list[tuple[int, list[str]]]:
    """A Makefile or shell script, one line at a time, comments dropped."""
    out: list[tuple[int, list[str]]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.split("#", 1)[0]
        if stripped.strip():
            out.append((number, stripped.replace("--volumes", " -v ").split()))
    return out


def _vectors_under_deploy():
    """(path, line, argv) for every command vector in the Makefile and under `deploy/`."""
    for path in [REPO / "Makefile"] + sorted((REPO / "deploy").rglob("*")):
        if not path.is_file():
            continue
        try:
            vectors = _argv_vectors(path) if path.suffix == ".py" else _shell_vectors(path)
        except (OSError, UnicodeDecodeError):
            continue
        for number, argv in vectors:
            yield path, number, argv


def test_nothing_under_deploy_or_the_makefile_destroys_this_projects_volumes():
    """An unqualified `down -v` would take the `secrets` volume (the only copy of the master key); the `-p` must be in the same argument vector."""
    offenders: list[str] = []
    for path, number, argv in _vectors_under_deploy():
        words = set(argv)
        if "down" not in words or not ({"-v", "--volumes"} & words):
            continue
        if {"-p", "--project-name"} & words:
            continue                      # qualified: its own project, permitted
        offenders.append(f"{path.relative_to(REPO)}:{number}: {' '.join(argv)[:110]}")

    assert not offenders, (
        "a compose teardown with -v does not name its project in the same argument "
        "vector, so it would take whatever project the directory implies — and destroy "
        "the `secrets` volume holding the only copy of the master key:\n  "
        + "\n  ".join(offenders))


def _answer_health(reply: tuple[int, bytes] | None) -> int:
    """The console healthcheck's exit code against a loopback server answering `reply` (status, body), or a dead port when None."""
    class Door(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = reply
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):                                    # noqa: D401, ARG002
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Door)
    port = server.server_address[1]
    if reply is None:
        server.server_close()
    else:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        test = _compose()["services"]["console"]["healthcheck"]["test"]
        assert test[0] == "CMD" and test[1] == "python", test
        probe = [sys.executable, *test[2:]]
        assert "127.0.0.1:8080/api/v1/health" in probe[-1], "the probe no longer asks the console's health route on its own port"
        probe[-1] = probe[-1].replace("127.0.0.1:8080", f"127.0.0.1:{port}")
        return subprocess.run(probe, capture_output=True, timeout=30, check=False).returncode
    finally:
        if reply is not None:
            server.shutdown()
            server.server_close()


@pytest.mark.parametrize("reply", [
    (200, b'{"status": "degraded", "ready": false, "reachable": {"sentinel": true, "vault": false}}'),
    (200, b'{"status": "ok", "reachable": {}}'),
    (200, b'{"ready": "yes"}'),
    (200, b'{"ready": 1}'),
    (200, b"[]"),
    (200, b"not json"),
    (503, b'{"ready": true}'),
    None,
], ids=["not ready", "no ready", "another word", "a number", "not an object", "not json", "not 2xx", "nothing listening"])
def test_the_console_container_is_unhealthy_unless_the_health_route_says_ready(reply):
    """`/health` answers 200 with `ready: false` while the sentinel or vault is silent, so the check reads the body's `ready`, and only a true one."""
    assert _answer_health(reply) != 0


@pytest.mark.parametrize("body", [
    b'{"status": "ok", "ready": true, "reachable": {"sentinel": true, "vault": true}}',
    b'{"status": "degraded", "ready": true, "reachable": {"sentinel": true, "vault": true, "agent": false, "runner": false}}',
], ids=["ready", "agent not up yet"])
def test_the_console_container_is_healthy_when_ready_is_true(body):
    """`ready` is the sentinel and the vault alone: `status` is `degraded` while the agent (which starts only once this passes) is down."""
    assert _answer_health((200, body)) == 0


def _port_publishing_violations(services: dict) -> list[str]:
    """Every non-console service that publishes a port, and any console publish that does not pin `127.0.0.1` (lsn-03)."""
    violations = []
    for name, svc in services.items():
        if svc.get("network_mode") == "host":
            violations.append(f"{name} uses network_mode: host, which publishes every port it opens")
        ports = svc.get("ports")
        if not ports:
            continue
        if name != "console":
            violations.append(f"{name} publishes a port: {ports}")
            continue
        for spec in ports:
            if not str(spec).startswith("127.0.0.1:"):
                violations.append(f"console: {spec!r} does not pin the host interface")
    return violations


@attack("lsn-03")
def test_exactly_one_service_publishes_a_port_and_it_is_on_loopback():
    """The door is the only way in, and it is not on the LAN (a bare `8080:8080` binds every interface)."""
    violations = _port_publishing_violations(_compose()["services"])
    assert not violations, "\n".join(violations)


def test_negative_control_a_second_publisher_or_a_wildcard_bind_is_caught():
    """Proves the lsn-03 wall is not vacuous, against a fabricated services dict."""
    violations = _port_publishing_violations({
        "console": {"ports": ["0.0.0.0:8080:8080"]}, "sentinel": {"ports": ["9999:9999"]}, "vault": {}})
    assert any("sentinel" in v for v in violations)
    assert any("does not pin the host interface" in v for v in violations)
    violations = _port_publishing_violations({"console": {"network_mode": "host"}, "vault": {}})
    assert any("console" in v and "network_mode" in v for v in violations)


def test_the_published_address_is_a_literal_and_only_its_port_is_a_variable():
    """A `${OPENASSIST_BIND_ADDR}` publish host would put the door on every interface from a `.env` convenience; the host PORT is `OPENASSIST_PORT`'s."""
    ports_lines = [ln for ln in COMPOSE.read_text(encoding="utf-8").splitlines()
                   if re.match(r"\s*ports:", ln)]
    assert ports_lines, "no ports line at all — has the door stopped being published?"
    for line in ports_lines:
        assert "${" not in line.replace("${OPENASSIST_PORT:-8080}", ""), f"the publish spec interpolates more than the port: {line.strip()}"
    assert '["127.0.0.1:${OPENASSIST_PORT:-8080}:8080"]' in COMPOSE.read_text(encoding="utf-8"), "the console's publish spec changed shape"


def test_the_room_is_on_an_internal_network_and_the_door_is_not_on_it():
    compose = _compose()
    assert compose["networks"]["room"].get("internal") is True, (
        "the room's network is not internal — it has a route off the machine")
    assert set(compose["services"]["agent"]["networks"]) == {"room"}, (
        "the cell is attached to something besides the room")
    assert "trusted" in compose["services"]["console"]["networks"]
    assert "room" not in compose["services"]["console"]["networks"], (
        "the door shares a network with the cell, so the cell can dial its port and skip the peer-uid check")


def test_the_guard_and_the_room_do_not_share_the_ledger():
    """Mount matrix 3.6c: the cell gets neither the guard's ledger nor the write trail a note leaves, and the vault is in one container."""
    services = _compose()["services"]
    agent = _mounts(services, "agent")
    assert not any(m.startswith("audit:") for m in agent), "the cell mounts the guard's ledger"
    assert not any(m.startswith("memwrite:") for m in agent), "the cell mounts the trail a note leaves"
    assert any(m.startswith("audit:") for m in _mounts(services, "sentinel"))
    assert _holders(services, "secrets") == ["vault"]


def test_the_room_reads_the_notes_and_cannot_write_them_or_their_trail():
    """`/memory` is read-only in the room and there is no `/memwrite`; the console writes the notes and keeps the trail."""
    services = _compose()["services"]
    agent = _mounts(services, "agent")
    assert "memory:/memory:ro" in agent, f"the room's notes are not read-only: {[m for m in agent if m.startswith('memory:')]}"
    assert not any(m.startswith("memwrite:") for m in agent), "the room mounts the write trail"
    # the name stays on an unmounted path, so a write for the trail fails there instead of falling back to a default under `/data`
    assert _env(services, "agent").get("OPENASSIST_MEMWRITE_DIR") == "/memwrite" and "/memwrite" not in [m.split(":")[1] for m in agent if ":" in m]
    writers = sorted(n for n in services if n not in INITIALIZERS
                     and any(m.split(":")[0] == "memory" and m.split(":")[-1] != "ro" for m in _mounts(services, n)))
    assert writers == ["console"], f"memory is writable in {writers}"
    assert _holders(services, "memwrite") == ["console"]
    assert "memory:/memory" in _mounts(services, "console") and "memwrite:/memwrite" in _mounts(services, "console")
    targets = [m.split(":")[1] for m in agent if ":" in m and not m.endswith(":ro")]
    assert not any(t in ("/memory", "/memwrite") or t.startswith(("/memory/", "/memwrite/")) for t in targets), f"the room writes {targets}"
    assert re.search(r"^volume memory\s+console\s+2750\s+0640\b", TABLE, re.MULTILINE), "the console owns the notes; the group (the room) reads them"
    assert re.search(r"^volume memwrite\s+console\s+0700\s+0600\b", TABLE, re.MULTILINE), "the trail is the console's alone"
    assert re.search(r"^volume state\s+console\s+2770\s+0660\b", TABLE, re.MULTILINE), "state stays the one volume two services write"


def test_the_room_writes_three_mounts_and_the_list_cannot_widen():
    """The room writes `/data` and the two socket directories only; a fourth writable mount fails here."""
    agent = _mounts(_compose()["services"], "agent")
    writable = sorted(m.split(":")[1] for m in agent if m.split(":")[-1] != "ro")
    assert writable == ["/data", "/run/hops", "/run/openassist"], f"the room writes {writable}"
    readonly = sorted(m.split(":")[1] for m in agent if m.split(":")[-1] == "ro")
    assert readonly == ["/memory", "/policy", "/skills"], f"the room reads {readonly}"


def test_the_calls_parked_for_the_owner_are_under_a_volume_the_agent_does_not_mount_and_only_the_sentinel_writes():
    """`/audit/parked/` is the sentinel's record of what it kept for the owner: the agent mounts no part of `/audit`, and the sentinel is the one writer."""
    services = _compose()["services"]
    writers = [n for n in services if n not in INITIALIZERS
               and any(m.split(":")[0] == "audit" and m.split(":")[-1] != "ro" for m in _mounts(services, n))]
    readers = _holders(services, "audit")
    assert writers == ["sentinel"], f"/audit is writable in {writers}"
    assert sorted(readers) == ["console", "sentinel"], f"/audit is mounted in {readers}"


def test_the_ledger_anchor_is_mounted_on_the_door_and_nowhere_else():
    """The gateway ledger's anchor directory is one the agent cannot reach at all; the console reads `/audit` read-only and writes the anchor instead."""
    services = _compose()["services"]
    assert _holders(services, "anchor") == ["console"]
    console = _mounts(services, "console")
    assert "anchor:/anchor" in console, "console's anchor mount is not read-write at /anchor"
    assert "audit:/audit:ro" in console, "console's own /audit mount must stay read-only"
    assert _env(services, "console").get("OPENASSIST_ANCHOR_DIR") == "/anchor"


def policy_writers(services: dict) -> list[str]:
    """The services (initializers aside) mounting `policy` read-write, in short form without `:ro` or long form without `read_only`."""
    writers = []
    for name, service in services.items():
        for mount in service.get("volumes") or []:
            if isinstance(mount, dict):
                rw = mount.get("source") == "policy" and not mount.get("read_only")
            else:
                source, *rest = str(mount).split(":")
                rw = source == "policy" and rest[-1:] != ["ro"]
            if rw and name not in INITIALIZERS:
                writers.append(name)
    return sorted(set(writers))


def test_only_the_console_mounts_policy_rw():
    """`/policy` holds what the agent must not choose (marks, task terms): the console writes it; sentinel, vault, agent and rooms read it."""
    services = _compose()["services"]
    assert policy_writers(services) == ["console"]
    assert sorted(_holders(services, "policy")) == ["agent", "console", "rooms", "sentinel", "vault"], "who mounts policy at all"
    assert _env(services, "rooms")["OPENASSIST_POLICY_DIR"] == "/policy", "the broker reads the connector store"
    assert "volume-init-rails" in INITIALIZERS and "policy" in str(services["volume-init-rails"]["volumes"])
    assert _env(services, "console")["OPENASSIST_POLICY_DIR"] == "/policy"


def test_negative_control_a_second_policy_writer_is_caught():
    mounted = {"console": {"volumes": ["policy:/policy"]}, "sentinel": {"volumes": ["policy:/policy:ro"]},
               "volume-init-rails": {"volumes": ["policy:/v/policy"]}}
    assert policy_writers(mounted) == ["console"]
    assert policy_writers({**mounted, "agent": {"volumes": ["policy:/policy"]}}) == ["agent", "console"]
    long_form = {"type": "volume", "source": "policy", "target": "/policy"}
    assert policy_writers({**mounted, "vault": {"volumes": [long_form]}}) == ["console", "vault"]
    assert policy_writers({**mounted, "vault": {"volumes": [{**long_form, "read_only": True}]}}) == ["console"]


@pytest.mark.parametrize("service", ["agent", "console", "vault"])
def test_a_container_counts_only_loopback_as_this_machine(service):
    """The on-machine set must be exactly the four loopback spellings: a fifth (`host.docker.internal` included) is an endpoint admitted with no key, card or budget."""
    env = _env(_compose()["services"], service)
    raw = env.get("OPENASSIST_ON_MACHINE_HOSTS")
    assert raw, f"{service} has no on-machine set, so it falls back to one that names the host"
    named = {part.strip() for part in str(raw).split(",") if part.strip()}
    assert named == {"localhost", "127.0.0.1", "::1", "[::1]"}, f"{service}'s on-machine set is {sorted(named)}"
    assert "OLLAMA_BASE_URL" not in env, f"{service} names a model daemon directly; inference has one exit, `vault`"


def test_the_runner_is_the_one_container_where_foreign_code_runs_and_holds_nothing():
    """Bash runs in the runner (read-only root, a /workspace tmpfs), not the agent: no network, no data mounts, no env file, its own uid, the agent's image."""
    services = _compose()["services"]
    cell, runner = services["agent"], services["runner"]
    assert cell.get("read_only") is True
    assert not any(str(t).startswith("/workspace") for t in cell.get("tmpfs") or []), (
        "the agent still has a /workspace tmpfs — bash should have nothing to run in here")
    assert runner.get("read_only") is True
    assert runner.get("network_mode") == "none", "the runner has a network"
    assert "networks" not in runner, "the runner names a compose network, which network_mode: none must not combine with"
    assert "env_file" not in runner, "the runner has an env file, and no bearer is minted for it"
    assert _mounts(services, "runner") == ["runner:/run/openassist"], "the runner mounts something besides the socket directory"
    assert {str(t).split(":")[0] for t in runner.get("tmpfs") or []} == {"/tmp", "/workspace"}
    assert [n for n, svc in services.items() if svc.get("user") == "65533:65532"] == ["runner"]
    assert runner["build"]["dockerfile"] == cell["build"]["dockerfile"] and runner["image"] == cell["image"]
    assert _env(services, "agent").get("OPENASSIST_RUNNER_SOCKET") == "/run/openassist/runner.sock"
    assert any(m.startswith("runner:/run/openassist") for m in _mounts(services, "agent"))
    assert (cell.get("depends_on", {}).get("runner") or {}).get("condition") == "service_healthy"


@pytest.fixture
def mint(tmp_path):
    """Runs a copy of `deploy/mint-secrets.sh` under `tmp_path`; `mint(home=...)` returns the CompletedProcess.

    `home` is the OPENASSIST_HOME the run is given (unset when None); `umask` prefixes a `umask`; other kwargs are env.
    """
    (tmp_path / "deploy").mkdir()
    shutil.copy(REPO / "deploy" / "mint-secrets.sh", tmp_path / "deploy" / "mint-secrets.sh")

    def run(home: Path | None = None, *, umask: str | None = None, **env: str) -> subprocess.CompletedProcess:
        full = {**os.environ, **env}
        full.pop("OPENASSIST_HOME", None)
        if home is not None:
            full["OPENASSIST_HOME"] = str(home)
        cmd = ["bash", "-c", f"umask {umask} && exec bash deploy/mint-secrets.sh"] if umask else ["bash", "deploy/mint-secrets.sh"]
        return subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True, env=full)

    return run


def _seed(home: Path, **files: str) -> None:
    """Write `env/<name>.env` files (0600) into `home`."""
    (home / "env").mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (home / "env" / f"{name}.env").write_text(text, encoding="utf-8")
        (home / "env" / f"{name}.env").chmod(0o600)


def _shim_bins(tmp_path: Path, **scripts: str) -> str:
    """Executable shims in `tmp_path/bin` (name -> body); returns the directory."""
    (tmp_path / "bin").mkdir(exist_ok=True)
    for tool, body in scripts.items():
        (tmp_path / "bin" / tool).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (tmp_path / "bin" / tool).chmod(0o755)
    return str(tmp_path / "bin")


def test_the_runner_gets_the_exec_public_key_and_nothing_else_openassist(tmp_path, mint):
    """The runner holds a PUBLIC key via `environment:` (never the signing key), checked against the real mint-secrets output."""
    runner_env = _env(_compose()["services"], "runner")
    assert runner_env.get("OPENASSIST_EXEC_PUBLIC_KEY") == "${OPENASSIST_EXEC_PUBLIC_KEY}"
    static = {"OPENASSIST_IN_CONTAINER", "PYTHONUNBUFFERED", "OPENASSIST_ROLE",
              "OPENASSIST_RUNNER_SOCKET", "OPENASSIST_EXEC_PUBLIC_KEY"}
    assert set(runner_env) == static, f"the runner's environment carries {sorted(set(runner_env) - static)} beyond the public key"

    # `uv` is this interpreter (it has `cryptography`); `docker` fails so the image fallback cannot rescue a broken shim
    bins = _shim_bins(tmp_path, uv=f'shift 2\nexec "{sys.executable}" "$@"', docker="exit 1")
    run = mint(HOME=str(tmp_path / "home"), PATH=f"{bins}:{os.environ['PATH']}")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "OPENASSIST_EXEC_PUBLIC_KEY=" in (tmp_path / ".env").read_text()
    assert "OPENASSIST_EXEC_SIGNING_KEY=" in (tmp_path / "home" / ".openassist" / "env" / "sentinel.env").read_text()
    assert "OPENASSIST_EXEC_SIGNING_KEY=" not in (tmp_path / ".env").read_text(), (
        "the signing key (private) leaked into the repo-root .env, which the runner reads")


def test_mint_exits_3_after_writing_every_file_when_the_public_key_cannot_be_derived(tmp_path, mint):
    """No uv and no image: the script says FAILED and exits 3, but only after every bearer file is written."""
    bins = _shim_bins(tmp_path, uv="exit 1", docker="exit 1")
    run = mint(HOME=str(tmp_path / "home"), PATH=f"{bins}:/usr/bin:/bin")
    assert run.returncode == 3, run.stdout + run.stderr
    assert "install uv" in run.stderr
    assert sorted(f.name for f in (tmp_path / "home" / ".openassist" / "env").iterdir()) == [
        "agent.env", "console.env", "sentinel.env", "vault.env"]
    assert "OPENASSIST_EXEC_PUBLIC_KEY=" not in (tmp_path / ".env").read_text()


def test_a_rebuilt_env_file_keeps_the_bearer_its_siblings_already_carry(tmp_path, mint):
    """A rebuilt `vault.env` takes the shared bearer its sibling already holds (no 401 by repair), and a complete file is not rewritten."""
    home = tmp_path / "home"
    assert mint(home).returncode == 0
    first = (home / "env" / "sentinel.env").read_text(encoding="utf-8")
    shared = next(ln for ln in first.splitlines() if ln.startswith("OPENASSIST_GATEWAY_TOKEN="))

    (home / "env" / "vault.env").unlink()
    assert mint(home).returncode == 0

    assert shared in (home / "env" / "vault.env").read_text(encoding="utf-8"), (
        "the rebuilt file got a different shared bearer from its sibling's own file")
    assert (home / "env" / "sentinel.env").read_text(encoding="utf-8") == first, "a complete file was rewritten"


def test_the_shared_gateway_token_rotates_when_an_old_cell_env_held_it(tmp_path, mint):
    """An old `cell.env` held the shared gateway token, so it is reissued everywhere; the verifier's own `OPENASSIST_CELL_TOKEN` carries over byte for byte, and the old file is archived whole."""
    home = tmp_path / "home"
    _seed(home, cell="OPENASSIST_GATEWAY_TOKEN=stale-shared-value\n"
                     "OPENASSIST_HOST_ADAPTER_CELL_TOKEN=stale-cell-adapter-value\n"
                     "OPENASSIST_CELL_TOKEN=the-verifiers-own-copy\n")

    done = mint(home)
    assert done.returncode == 0, done.stderr
    assert "OPENASSIST_GATEWAY_TOKEN" in done.stderr, "the script did not say it rotated the agent's old copy"
    assert "OPENASSIST_HOST_ADAPTER_CELL_TOKEN" in done.stderr, "the script did not say the retired cell-scope bearer would not reach the new file"

    assert not (home / "env" / "cell.env").exists(), "the old file was left in place rather than archived"
    archived = list((home / "env").glob("cell.env.renamed-*"))
    assert len(archived) == 1, archived
    assert "OPENASSIST_GATEWAY_TOKEN=stale-shared-value" in archived[0].read_text(encoding="utf-8"), (
        "the archived copy was mutated rather than moved whole")

    agent = (home / "env" / "agent.env").read_text(encoding="utf-8")
    assert "OPENASSIST_GATEWAY_TOKEN=" not in agent, "the agent still carries the shared bearer"
    assert "OPENASSIST_HOST_ADAPTER_CELL_TOKEN=" not in agent, "the agent still carries the retired cell-scope bearer"
    assert "OPENASSIST_CELL_TOKEN=the-verifiers-own-copy" in agent, "the verifier's own copy was rotated"

    console = (home / "env" / "console.env").read_text(encoding="utf-8")
    rotated = next(ln for ln in console.splitlines() if ln.startswith("OPENASSIST_GATEWAY_TOKEN="))
    assert rotated != "OPENASSIST_GATEWAY_TOKEN=stale-shared-value", "the shared bearer the agent held was kept rather than reissued"
    assert rotated in (home / "env" / "vault.env").read_text(encoding="utf-8")
    assert rotated in (home / "env" / "sentinel.env").read_text(encoding="utf-8")


def test_the_migrated_env_files_stay_0600_under_a_permissive_umask(tmp_path, mint):
    """Under umask 022 the new env files and the archived old one are still 0600 (the script's own `umask 077`)."""
    home = tmp_path / "home"
    _seed(home, cell="OPENASSIST_GATEWAY_TOKEN=stale-shared-value\nOPENASSIST_CELL_TOKEN=the-verifiers-own-copy\n")

    done = mint(home, umask="022")
    assert done.returncode == 0, done.stderr

    archived = list((home / "env").glob("cell.env.renamed-*"))
    assert len(archived) == 1, archived
    assert stat.S_IMODE(archived[0].stat().st_mode) == 0o600, f"the archived {archived[0].name} is not 0600"
    assert stat.S_IMODE((home / "env" / "agent.env").stat().st_mode) == 0o600


def test_the_host_adapter_cell_token_does_not_reach_the_renamed_vault_env(tmp_path, mint):
    """A migrated `credentials.env` drops the retired cell-scope bearer, carries the rest over, and `vault.env` is 0600."""
    home = tmp_path / "home"
    _seed(home, credentials="OPENASSIST_GATEWAY_TOKEN=the-shared-value\n"
                            "OPENASSIST_HOST_ADAPTER_TOKEN=the-door-and-credentials-value\n"
                            "OPENASSIST_HOST_ADAPTER_CELL_TOKEN=stale-retired-value\n"
                            "OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN=the-engines-value\n"
                            "OPENASSIST_METERED_BUDGET_USD_PER_DAY=5.0\n")

    done = mint(home, umask="022")
    assert done.returncode == 0, done.stderr
    assert "OPENASSIST_HOST_ADAPTER_CELL_TOKEN" in done.stderr, "the script did not say the retired bearer would not reach the renamed file"
    assert not (home / "env" / "credentials.env").exists(), "the old file was left in place rather than archived"
    assert len(list((home / "env").glob("credentials.env.renamed-*"))) == 1

    vault = (home / "env" / "vault.env").read_text(encoding="utf-8")
    assert "OPENASSIST_HOST_ADAPTER_CELL_TOKEN=" not in vault, "vault.env carries the retired cell-scope bearer"
    assert "OPENASSIST_GATEWAY_TOKEN=the-shared-value" in vault, "an unrelated value was not carried over"
    assert "OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN=the-engines-value" in vault
    assert stat.S_IMODE((home / "env" / "vault.env").stat().st_mode) == 0o600


def test_a_pre_rename_install_carries_every_bearer_over_byte_for_byte(tmp_path, mint):
    """An install minted under the old file names (no rotation in play) migrates with every value byte for byte, 0600, and each old file archived once."""
    home = tmp_path / "home"
    before = {
        "OPENASSIST_API_TOKEN": "old-api-token-aaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "OPENASSIST_GATEWAY_TOKEN": "old-gateway-token-bbbbbbbbbbbbbbbbbbbbb",
        "OPENASSIST_HOST_ADAPTER_TOKEN": "old-hostd-token-ccccccccccccccccc",
        "OPENASSIST_GATEWAY_ADMIN_TOKEN": "old-gw-admin-ddddddddddddddddddd",
        "OPENASSIST_APPROVAL_KEY": "old-approval-key-eeeeeeeeeeeeeeeeeeeeee",
        "OPENASSIST_CELL_TOKEN": "old-cell-token-fffffffffffffffffffffffff",
        "OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN": "old-engine-token-ggggggggg",
        "OPENASSIST_EXEC_SIGNING_KEY": "old-signing-seed-hhhhhhhhhhhhhhhhhh",
        "OPENASSIST_METERED_BUDGET_USD_PER_DAY": "5.0",
    }
    old_files = {  # four files under the old names; no two disagree about a shared value
        "web": ["OPENASSIST_API_TOKEN", "OPENASSIST_GATEWAY_TOKEN", "OPENASSIST_HOST_ADAPTER_TOKEN",
                "OPENASSIST_GATEWAY_ADMIN_TOKEN", "OPENASSIST_APPROVAL_KEY", "OPENASSIST_CELL_TOKEN"],
        "cell": ["OPENASSIST_CELL_TOKEN"],
        "credentials": ["OPENASSIST_GATEWAY_TOKEN", "OPENASSIST_HOST_ADAPTER_TOKEN",
                        "OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN", "OPENASSIST_METERED_BUDGET_USD_PER_DAY"],
        "gateway": ["OPENASSIST_GATEWAY_TOKEN", "OPENASSIST_GATEWAY_ADMIN_TOKEN", "OPENASSIST_APPROVAL_KEY",
                    "OPENASSIST_EXEC_SIGNING_KEY"],
    }
    _seed(home, **{f: "".join(f"{k}={before[k]}\n" for k in keys) for f, keys in old_files.items()})

    done = mint(home, umask="022")
    assert done.returncode == 0, done.stderr
    assert "OPENASSIST_GATEWAY_TOKEN" not in done.stderr, "a rotation fired with nothing in the old files to justify one"

    after: dict[str, str] = {}
    for f in ("console.env", "sentinel.env", "vault.env", "agent.env"):
        p = home / "env" / f
        assert stat.S_IMODE(p.stat().st_mode) == 0o600, f"env/{f} is not 0600 post-migration"
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                assert k not in after or after[k] == v, f"{k} disagrees between the new files: {after[k]!r} vs {v!r}"
                after[k] = v
    mismatched = {k: (v, after.get(k)) for k, v in before.items() if after.get(k) != v}
    assert not mismatched, f"these values did not carry over byte for byte: {mismatched}"

    for old in old_files:
        assert not (home / "env" / f"{old}.env").exists(), f"env/{old}.env was not archived away"
        archived = list((home / "env").glob(f"{old}.env.renamed-*"))
        assert len(archived) == 1, f"env/{old}.env has {len(archived)} archived copies, want 1"
        assert re.fullmatch(r"\d{8}", archived[0].name.rsplit("-", 1)[1]), archived[0].name
        assert stat.S_IMODE(archived[0].stat().st_mode) == 0o600, f"{archived[0].name} is not 0600"


def test_a_caller_supplied_home_is_never_written_into_the_repos_env(tmp_path, mint):
    """An exported `OPENASSIST_HOME` (the journey's temp dir) never creates the repo's `.env`, and an existing `.env` is left unwritten."""
    done = mint(tmp_path / "exported-home")
    assert done.returncode == 0, done.stderr
    assert not (tmp_path / ".env").exists(), f".env was created for a caller-supplied OPENASSIST_HOME:\n{done.stdout}"

    env_file = tmp_path / ".env"
    env_file.write_text("OPENASSIST_GOOGLE_CLIENT_ID=example\n", encoding="utf-8")
    before = env_file.stat().st_mtime_ns
    assert mint(tmp_path / "exported-home").returncode == 0
    assert env_file.read_text(encoding="utf-8") == "OPENASSIST_GOOGLE_CLIENT_ID=example\n"
    assert env_file.stat().st_mtime_ns == before, ".env was rewritten even though it matched"


def test_with_nothing_exported_and_no_env_the_line_is_written_absolute(tmp_path, mint):
    """With no `OPENASSIST_HOME` given, the script writes its own absolute resolution into `.env` (compose cannot expand `~`)."""
    fake_home = tmp_path / "fake-home"
    done = mint(HOME=str(fake_home))
    assert done.returncode == 0, done.stderr
    line = next(ln for ln in (tmp_path / ".env").read_text(encoding="utf-8").splitlines() if ln.startswith("OPENASSIST_HOME="))
    value = line.split("=", 1)[1]
    assert value == str(fake_home / ".openassist"), value
    assert Path(value).is_absolute()


def test_the_room_is_never_handed_a_bearer_or_the_key_that_signs_a_decision(tmp_path, mint):
    """The agent holds none of the API, host-adapter or gateway-admin bearers, nor `OPENASSIST_APPROVAL_KEY` (console and sentinel only, a real value) — in compose or in its minted env file."""
    agent = _compose()["services"]["agent"]
    forbidden = ("OPENASSIST_API_TOKEN", "OPENASSIST_HOST_ADAPTER_TOKEN", "OPENASSIST_GATEWAY_ADMIN_TOKEN")
    for name in forbidden:
        assert name not in (agent.get("environment") or {}), f"the room is handed {name} inline"

    home = tmp_path / "home"
    assert mint(home).returncode == 0
    texts = {n: (home / "env" / f"{n}.env").read_text() for n in ("console", "agent", "vault", "sentinel")}
    for name in (*forbidden, "OPENASSIST_HOST_ADAPTER_ENGINE_TOKEN"):
        assert f"{name}=" not in texts["agent"], f"mint-secrets writes {name} into the room's env file"
    holds = {n for n, text in texts.items() if "OPENASSIST_APPROVAL_KEY=" in text}
    assert holds == {"console", "sentinel"}, holds
    line = next(ln for ln in texts["console"].splitlines() if ln.startswith("OPENASSIST_APPROVAL_KEY="))
    assert len(line.split("=", 1)[1]) >= 32, "the approval key is a placeholder, not a minted value"


def test_no_service_is_handed_a_bearer_for_a_door_that_is_gone():
    for name, service in _compose()["services"].items():
        named = [k for k in (service.get("environment") or {}) if "BRIDGE" in k.upper()]
        assert not named, f"{name} is still handed {named} for a door 6.4 removed"


def test_the_name_the_room_reaches_the_door_by_is_the_one_the_door_refuses():
    """The door's sign-in routes refuse the Host the room reaches it by (`OPENASSIST_ROOM_FACING_HOSTS` against the room's `OPENASSIST_WEB_URL`), a name the Host gate answers to."""
    services = _compose()["services"]
    refused = _env(services, "console").get("OPENASSIST_ROOM_FACING_HOSTS")
    assert refused, "`console` names no room-facing host, so the sign-in routes refuse nothing"

    reached = str(_env(services, "agent").get("OPENASSIST_WEB_URL") or "")
    host = urlsplit(reached).hostname
    assert host, f"the room's door URL is {reached!r}, which names no host"

    named = {part.strip().lower() for part in str(refused).split(",") if part.strip()}
    assert host.lower() in named, f"the room reaches the door at {host!r} and the door refuses {sorted(named)}"

    # a name the Host gate does not answer to is dead code behind a 400 that fires first
    trusted = {part.strip().lower() for part in str(_env(services, "console").get("OPENASSIST_TRUSTED_HOSTS") or "").split(",") if part.strip()}
    assert named <= trusted, f"the door refuses {sorted(named - trusted)} on the sign-in routes, but the Host gate answers only to {sorted(trusted)}"


def test_the_door_is_told_which_service_the_room_is():
    """`OPENASSIST_ROOM_HOSTS` names the room's service so a sign-in arriving on the hop socket as that service is refused by name; the door shares no network with it."""
    services = _compose()["services"]
    env = _env(services, "console")
    raw = env.get("OPENASSIST_ROOM_HOSTS")
    assert raw, "`console` is told no room service, so a sign-in from the cell's socket is not refused by name"
    assert env.get("OPENASSIST_HOP_DIR"), "the door has no hop directory, so it has no socket caller to name"

    door_nets = set(services["console"].get("networks") or [])
    for name in [part.strip() for part in str(raw).split(",") if part.strip()]:
        assert name in services, f"OPENASSIST_ROOM_HOSTS names {name!r}, which is not a service"
        assert not door_nets & set(services[name].get("networks") or []), (
            f"the door and {name!r} share a network: a TCP route would skip the peer-uid check")


OVERRIDE = REPO / "deploy" / "journey.override.yml"


def _yaml_tolerant(path: Path) -> dict:
    """A compose override read with compose's own merge tags (`!override`, `!reset`) tolerated, whatever node kind."""
    import yaml

    class Tolerant(yaml.SafeLoader):
        pass

    def whatever_it_tags(loader, suffix, node):
        if isinstance(node, yaml.SequenceNode):
            return loader.construct_sequence(node, deep=True)
        if isinstance(node, yaml.MappingNode):
            return loader.construct_mapping(node, deep=True)
        return loader.construct_scalar(node)

    Tolerant.add_multi_constructor("!", whatever_it_tags)
    return yaml.load(path.read_text(encoding="utf-8"), Loader=Tolerant)


def _override() -> dict:
    return _yaml_tolerant(OVERRIDE)


def test_the_stub_provider_exists_only_for_the_journey():
    """The fake model endpoint is in the journey override only, and no `COPY` line of the product image can ship `deploy/`."""
    assert "stub" not in _compose()["services"], "the real stack has a stub provider service"
    assert "stub" in _override()["services"], "the journey has no provider to enrol"

    # every source on every COPY line: `COPY a b deploy/ ./`, `COPY --chown=… deploy/ …` and `COPY deploy /app/deploy` all ship it
    copied: list[str] = []
    for line in (REPO / "deploy" / "openassist.Dockerfile").read_text(encoding="utf-8").splitlines():
        words = line.split()
        if not words or words[0] != "COPY" or line.startswith("COPY --from"):
            continue
        copied += [src for src in words[1:-1] if not src.startswith("--")]

    assert copied, "no COPY line at all — has the image stopped carrying the product?"
    shipped = [src for src in copied
               if src.strip("./").split("/")[0] == "deploy" or src.strip("/") in (".", "")]
    assert not shipped, f"the image copies {shipped} out of {copied}, which puts a fake provider endpoint in every real deployment"


def test_the_stub_is_on_the_trusted_side_and_publishes_nothing():
    stub = _override()["services"]["stub"]
    # `egress` is the edge's own network: the stub is also the page the journey's edge fetches
    assert list(stub["networks"]) == ["trusted", "egress"], f"the stub is attached to {stub['networks']}"
    assert not stub.get("ports"), "the stub publishes a port"


def test_the_stubs_key_is_spelled_the_same_in_all_three_files():
    """The journey enrols it, compose hands it to the stub, and the stub falls back to it.

    A drift between them reads as a provider rejecting the key the vault just stored — the
    most misleading failure this arrangement can produce, because every honest explanation
    of it points at the vault.
    """
    in_compose = _override()["services"]["stub"]["environment"]["OPENASSIST_STUB_KEY"]
    source = (REPO / "deploy" / "stub_provider.py").read_text(encoding="utf-8")

    assert f'"OPENASSIST_STUB_KEY", "{in_compose}"' in source, (
        f"the stub's own fallback is not {in_compose!r}")
    # The journey joins its key at import (no secret-shaped literal in its source), so the value it enrols is read, not grepped.
    assert journey_view.load().STUB_KEY == in_compose, (
        f"the journey enrols something other than {in_compose!r}")


def test_nothing_under_deploy_or_the_makefile_removes_the_wrong_volume():
    """R6's other half: a `docker volume rm` may name only `_state`, `_audit`, `_anchor`, `_skills` or `_documents`, and a shell vector must build the name from a project variable."""
    offenders: list[str] = []
    for path, number, argv in _vectors_under_deploy():
        words = [w.strip("\"'") for w in argv]
        if "volume" not in words or "rm" not in words:
            continue
        named = [w for w in words[words.index("rm") + 1:] if not w.startswith("-")]
        if not named:
            # fails closed: an f-string vanishes from `_argv_vectors`, and a project-prefixed name in Python can only be one
            offenders.append(f"{path.relative_to(REPO)}:{number}: a volume name this guard cannot read — write it as a literal or a shell variable")
            continue
        for volume in named:
            if not volume.endswith(("_state", "_audit", "_anchor", "_skills", "_documents")):
                offenders.append(f"{path.relative_to(REPO)}:{number}: {volume}")
            elif path.suffix != ".py" and "$" not in volume:
                offenders.append(f"{path.relative_to(REPO)}:{number}: {volume} names a project outright instead of building it from a variable")

    assert not offenders, (
        "a `docker volume rm` names a volume that is none of the five a reset is FOR "
        "(the vault key, notes, their trail and approved rules must survive):\n  " + "\n  ".join(offenders))


def _volume_owner_row(volume: str, owner: str, dir_mode: str, file_mode: str) -> bool:
    return bool(re.search(rf"^volume {volume}\s+{owner}\s+{dir_mode}\s+{file_mode}\b", TABLE, re.MULTILINE))


def _init_applies(services: dict, volume: str) -> bool:
    init = [line.split() for line in TABLE.splitlines() if line.startswith("initializer volume-init-rails")]
    return bool(init and volume in init[0]
                and f"{volume}=/v/{volume}" in services["volume-init-rails"]["command"]
                and f"{volume}:/v/{volume}" in services["volume-init-rails"]["volumes"])


def test_the_skill_bundles_are_on_a_volume_only_the_console_writes_and_the_agent_reads():
    """The registry's bundles are on `skills` (not `state`, which the agent writes): the console writes them, the agent reads them, nothing else mounts it."""
    compose = _compose()
    services = compose["services"]
    assert "skills" in compose["volumes"]
    assert sorted(_holders(services, "skills")) == ["agent", "console"]
    assert "skills:/skills" in _mounts(services, "console"), "the console's mount is not read-write at /skills"
    assert "skills:/skills:ro" in _mounts(services, "agent"), "the agent's mount is not read-only at /skills"
    for name in ("console", "agent"):
        assert _env(services, name).get("OPENASSIST_SKILLS_DIR") == "/skills", name
    assert _volume_owner_row("skills", "console", "2750", "0640"), "the console owns it; the group (the agent) reads it"
    assert _init_applies(services, "skills"), "a root one-shot applies its owner and mode"


def test_the_documents_are_on_a_volume_the_console_alone_mounts():
    """Proposals and reports are on `documents`, mounted by the console alone; the agent has no path to it (it asks via `POST /courier/report`)."""
    compose = _compose()
    services = compose["services"]
    assert "documents" in compose["volumes"]
    assert _holders(services, "documents") == ["console"]
    assert "documents:/documents" in _mounts(services, "console"), "the console's mount is not read-write at /documents"
    assert [n for n in services if "OPENASSIST_DOCUMENTS_DIR" in _env(services, n)] == ["console"]
    assert _env(services, "console")["OPENASSIST_DOCUMENTS_DIR"] == "/documents"
    agent_targets = [m.split(":")[1] for m in _mounts(services, "agent") if ":" in m]
    assert not any(t == "/documents" or "/documents".startswith(t.rstrip("/") + "/") for t in agent_targets), f"the agent mounts {agent_targets}, which hold /documents"
    assert _volume_owner_row("documents", "console", "0700", "0600"), "the console alone: no group bit"
    assert _init_applies(services, "documents"), "a root one-shot applies its owner and mode"


def test_the_file_index_is_on_a_volume_the_console_alone_mounts_and_no_path_the_agent_mounts_holds_it():
    """`fileindex.db` holds the text of the owner's indexed files: only the console mounts it, no agent mount target holds it, and the scheduler that fills it is the console's child."""
    services = _compose()["services"]
    assert _holders(services, "fileindex") == ["console"]
    assert "fileindex:/fileindex" in _mounts(services, "console"), "console's index mount is not read-write at /fileindex"
    assert [n for n in services if "OPENASSIST_FILEINDEX_DIR" in _env(services, n)] == ["console"]
    assert _env(services, "console").get("OPENASSIST_FILEINDEX_DIR") == "/fileindex"
    agent_targets = [m.split(":")[1] for m in _mounts(services, "agent") if ":" in m]
    assert not any("/fileindex" == t or "/fileindex".startswith(t.rstrip("/") + "/") for t in agent_targets), f"the agent mounts {agent_targets}, which hold /fileindex"
    assert [n for n in services if _env(services, n).get("OPENASSIST_SCHEDULER") == "1"] == ["console"]
    assert "cell" in services["agent"]["command"] and "schedule" not in " ".join(map(str, services["agent"]["command"]))


def test_nothing_the_agent_the_rooms_or_hostd_run_opens_the_file_index():
    """The index code is the console's route and the scheduler's step; the agent, room-broker and hostd packages do not name it."""
    offenders = [str(p.relative_to(REPO))
                 for base in ("core/cell", "core/agent", "core/rooms", "core/rooms/bridge", "hostd")
                 for p in (REPO / base).rglob("*.py") if "fileindex" in p.read_text(encoding="utf-8")]
    assert not offenders, f"these name the file index: {offenders}"


@pytest.mark.parametrize("script", ["reset.sh", "backup.sh", "restore.sh"])
def test_a_stack_script_refuses_to_guess_which_stack_it_is_pointed_at(script):
    """With no `OPENASSIST_PROJECT` the script exits 2 inside that branch, before anything acts on a stack, and none of the three tears the stack down with its volumes."""
    raw = (REPO / "deploy" / script).read_text(encoding="utf-8")
    script = "\n".join(ln for ln in raw.splitlines() if not ln.lstrip().startswith("#"))   # the code, not the prose about it
    check = 'if [ -z "${OPENASSIST_PROJECT:-}" ]; then'
    assert check in script, f"{script} does not refuse when no project is named"
    guard = script.index(check)
    # every command that acts on a stack: `docker run -v` reaches the volumes in backup and restore, and `-v <name>:` creates a missing one
    for acts in ("docker volume rm", "docker compose -p", "docker run"):
        if acts in script:
            assert guard < script.index(acts), f"`{acts}` is reached before the project name is checked"
    assert "exit 2" in script[guard:script.index("fi", guard)], "the refusal does not leave a non-zero status inside the branch"
    for line in script.splitlines():
        words = line.split("#", 1)[0].split()
        if "down" in words:
            assert "-v" not in words and "--volumes" not in words, f"the reset tears the stack down WITH its volumes: {line.strip()}"


def test_a_backup_cannot_land_inside_the_repo_by_default():
    """The default backup directory is under the owner's home, so an encrypted vault copy never lands in the checkout."""
    script = (REPO / "deploy" / "backup.sh").read_text(encoding="utf-8")
    match = re.search(r'OUT_DIR="\$\{OPENASSIST_BACKUP_DIR:-\$\{STATE_HOME:-([^}]+)\}/backups\}"', script)
    assert match, "backup.sh's default OUT_DIR expression changed shape"
    assert match.group(1) == "$HOME/.openassist", f"the default state folder is {match.group(1)!r}"


def test_the_console_writes_backups_to_the_folder_the_script_writes_and_the_install_makes():
    """"Back up now" on Settings > Data needs a folder in the console: the compose file mounts `~/.openassist/backups`, which `deploy/backup.sh` fills by
    default and `deploy/mint-secrets.sh` makes before the stack starts (a missing bind source would be made by Docker, as root)."""
    services = _compose()["services"]
    assert "${OPENASSIST_HOME}/backups:/backups" in _mounts(services, "console")
    assert _env(services, "console").get("OPENASSIST_BACKUP_DIR") == "/backups"
    assert [n for n in services if "/backups" in " ".join(_mounts(services, n))] == ["console"], "the folder of backups is the console's alone"
    assert '"$OPENASSIST_HOME/backups"' in (REPO / "deploy" / "mint-secrets.sh").read_text(encoding="utf-8")


def test_a_backup_from_the_machine_leaves_the_health_page_its_time_in_the_data_volume(tmp_path):
    """`make backup` writes to the machine, out of the console's sight: once its archive is whole it stamps the project's `state` volume
    with `core.db.backup.archive.LAST`, which `GET /health/checks` reads."""
    from core.db.backup.archive import LAST

    fake, log = tmp_path / "bin", tmp_path / "docker.log"
    fake.mkdir()
    (fake / "docker").write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_LOG"\n')
    (fake / "openssl").write_text('#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -out ] && out=$2; shift; done\ncat > "$out"\n')
    for tool in ("docker", "openssl"):
        (fake / tool).chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "DOCKER_LOG": str(log), "OPENASSIST_PROJECT": "oa",
           "OPENASSIST_BACKUP_DIR": str(tmp_path / "out")}
    done = subprocess.run(["bash", str(REPO / "deploy" / "backup.sh")], input="a passphrase\n", env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    runs = [line for line in log.read_text().splitlines() if line.startswith("run ")]
    assert len(runs) == 2 and "--entrypoint python" in runs[0] and "-m core.db.backup.snapshot /v" in runs[0], runs
    assert "-v oa_state:/data " in runs[1] and f"/data/{LAST}" in runs[1] and "--network none" in runs[1], runs[1]


def _written_backup(tmp_path: Path, *, home: str | None = None, dot_env: str | None = None, folder: str | None = None) -> Path:
    """Where `deploy/backup.sh` (a copy in a checkout of its own, so only this `.env` is read) writes, with fake `docker` and `openssl`."""
    checkout, fake = tmp_path / "checkout", tmp_path / "bin"
    (checkout / "deploy").mkdir(parents=True)
    fake.mkdir()
    shutil.copy(REPO / "deploy" / "backup.sh", checkout / "deploy" / "backup.sh")
    if dot_env is not None:
        (checkout / ".env").write_text(dot_env, encoding="utf-8")
    (fake / "docker").write_text("#!/bin/sh\nexit 0\n")
    (fake / "openssl").write_text('#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -out ] && out=$2; shift; done\ncat > "$out"\n')
    for tool in ("docker", "openssl"):
        (fake / tool).chmod(0o755)
    env = {"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(tmp_path / "home"), "OPENASSIST_PROJECT": "oa",
           **({"OPENASSIST_HOME": home} if home else {}), **({"OPENASSIST_BACKUP_DIR": folder} if folder else {})}
    done = subprocess.run(["bash", str(checkout / "deploy" / "backup.sh")], input="a passphrase\n", env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return Path(re.search(r"backup: wrote (\S+) ", done.stdout).group(1))


def test_a_backup_goes_under_the_installs_home_and_a_named_folder_still_wins(tmp_path):
    """`OPENASSIST_HOME` is the one root (the console mounts its `backups`): the environment's, else the checkout's `.env`'s, else `~/.openassist`."""
    assert _written_backup(tmp_path / "a").parent == tmp_path / "a" / "home" / ".openassist" / "backups"
    assert _written_backup(tmp_path / "b", dot_env=f"OPENASSIST_HOME={tmp_path}/kept\n").parent == tmp_path / "kept" / "backups"
    assert _written_backup(tmp_path / "c", home=str(tmp_path / "given"), dot_env=f"OPENASSIST_HOME={tmp_path}/kept\n").parent == tmp_path / "given" / "backups"
    assert _written_backup(tmp_path / "d", home=str(tmp_path / "given"), folder=str(tmp_path / "out")).parent == tmp_path / "out"


def test_neither_secret_taking_script_puts_the_passphrase_where_a_process_can_read_it():
    """House rule 1: backup and restore read the passphrase from stdin and give every `openssl enc` a file descriptor, and no Makefile recipe names a passphrase variable."""
    for name in ("backup.sh", "restore.sh"):
        script = (REPO / "deploy" / name).read_text(encoding="utf-8")
        body = "\n".join(ln for ln in script.splitlines() if not ln.lstrip().startswith("#"))
        calls = [ln for ln in body.splitlines() if "openssl enc" in ln]       # every call, not membership
        assert calls, f"{name} does not call openssl"
        for call in calls:
            assert "-pass fd:" in call, f"{name} hands openssl the passphrase some other way: {call.strip()}"
        assert "read -rs PASSPHRASE" in body, f"{name} does not read the passphrase from stdin"
        for forbidden in ("-pass pass:", "-pass env:", "-pass file:", "-k ", "-passin pass:", "export PASSPHRASE"):
            assert forbidden not in body, f"{name} puts the passphrase somewhere another process can read it: {forbidden!r}"

    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    recipes = "\n".join(ln for ln in makefile.splitlines() if ln.startswith("\t"))
    assert "PASS" not in recipes.upper(), "a Makefile recipe names a passphrase variable, and make puts every variable into the recipe's environment"


#: Every service in the file, named so that ADDING one is a red test and a decision, not a silent exemption from the runaway ceilings.
BOUNDED = ("console", "sentinel", "vault", "agent", "runner", "edge", "rooms", "bridge", "channels",
           "smokescreen", "smokescreen-edge", "smokescreen-channels", *sorted(INITIALIZERS))


@pytest.mark.parametrize("service", BOUNDED)
def test_every_service_declares_the_ceilings_a_runaway_would_hit(service):
    spec = _compose()["services"][service]
    for key in ("mem_limit", "cpus", "pids_limit"):
        assert spec.get(key), f"{service} declares no {key}; a runaway there takes the machine"
    assert spec.get("security_opt") == ["no-new-privileges:true"], service
    assert spec.get("cap_drop") == ["ALL"], f"{service} does not drop capabilities"


def test_the_services_in_that_list_are_all_of_them():
    """A service missing from `BOUNDED` is the hole: an unbounded fifth service would pass every ceiling test by not being named."""
    assert set(_compose()["services"]) == set(BOUNDED)


def test_every_root_is_read_only_and_no_service_adds_a_capability_back():
    """Roots are read-only and `cap_drop: ALL` adds nothing back, except the volume initializers (`test_uid_table.py` pins their set)."""
    services = _compose()["services"]
    assert {n for n in BOUNDED if not services[n].get("read_only")} == set()
    added = {n: services[n].get("cap_add") for n in BOUNDED if n not in INITIALIZERS and services[n].get("cap_add")}
    assert added == {}, added


def _merge(base, over):
    """Compose's merge of two services: mappings merge key by key, anything else is replaced."""
    if isinstance(base, dict) and isinstance(over, dict):
        return {**base, **{key: _merge(base.get(key), value) for key, value in over.items()}}
    return over


def _unrotated(services: dict) -> list[str]:
    """Every service whose log is not held to a size and a file count by the `json-file` driver."""
    out = []
    for name, svc in services.items():
        log = svc.get("logging") or {}
        opts = log.get("options") or {}
        sized = re.fullmatch(r"[1-9]\d*[kmg]", str(opts.get("max-size", "")))
        counted = re.fullmatch(r"[1-9]\d*", str(opts.get("max-file", "")))
        if log.get("driver") != "json-file" or not sized or not counted:
            out.append(name)
    return out


@pytest.mark.parametrize("stack", STACKS)
def test_every_service_in_each_stack_has_its_log_rotated(stack):
    """Docker's `json-file` default has no size limit; the base file's `x-logging` is the one declaration every stack (base plus overlays) must inherit."""
    services: dict = {}
    for path in STACKS[stack]:
        for name, svc in (_yaml_tolerant(path).get("services") or {}).items():
            services[name] = _merge(services.get(name, {}), svc or {})
    assert set(services) >= set(BOUNDED), "the stack lost a service"
    assert _unrotated(services) == [], f"{_unrotated(services)} keep an unbounded container log in the {stack} stack"


def test_negative_control_an_unrotated_log_is_caught():
    full = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}}
    assert _unrotated({
        "none": {}, "other_driver": {"logging": {"driver": "local", "options": full["options"]}},
        "no_count": {"logging": {"driver": "json-file", "options": {"max-size": "10m"}}},
        "unlimited": {"logging": {"driver": "json-file", "options": {"max-size": "-1", "max-file": "3"}}},
        "ok": {"logging": full},
    }) == ["none", "other_driver", "no_count", "unlimited"]


def test_every_tmpfs_names_its_mode_so_a_restart_keeps_it_writable():
    """With no mode, a tmpfs on an image without the folder (smokescreen is `FROM scratch`) is 1777 on the first start and root's
    0755 after `docker restart`, so a non-root service can no longer write it (proxylist: open /tmp/acl.yaml: permission denied)."""
    # Text, not YAML: the journey's files carry compose's own `!override` tag.
    for path in (COMPOSE, *sorted((COMPOSE.parent / "deploy").glob("*.yml"))):
        lines = [line.split("tmpfs:", 1)[1] for line in path.read_text(encoding="utf-8").splitlines()
                 if re.match(r"\s*tmpfs:", line)]
        bare = [t for line in lines for t in re.findall(r'"([^"]+)"', line) if "mode=" not in t]
        assert bare == [], f"{path.name}: give each tmpfs a mode, e.g. /tmp:mode=1777: {bare}"
        assert all(re.findall(r'"([^"]+)"', line) for line in lines), f"{path.name}: a tmpfs line this test cannot read"


def test_a_connector_rooms_tmp_names_its_mode():
    from core.rooms.adapters import recipe

    assert "mode=" in recipe.TMP_OPTIONS and "mode=" in recipe.TMP_VOLUME_OPTIONS


def test_reset_says_the_owners_tasks_stay_switched_on_and_how_to_remove_them(tmp_path, monkeypatch):
    """The tasks, their terms and their switch are files on the policy volume, which a reset keeps: one that runs on a cloud model goes on spending after it."""
    from core import datadir
    from core.jobs.scheduler import authored
    from core.security import taskterms
    from core.tools import overlay

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    text = (REPO / "deploy" / "reset.sh").read_text(encoding="utf-8")
    removed = re.search(r"^docker volume rm .*$", text, re.M).group(0)
    assert authored.path().parent == taskterms.path().parent == overlay.path_for("schedule").parent == datadir.policy_dir()
    assert "_policy" not in removed
    said = " ".join(re.findall(r'^echo "reset: (.*)"$', text, re.M))
    drops, keeps = said.split("it keeps", 1)
    assert "task" not in drops
    assert "tasks" in keeps and "switched on" in keeps and "delete" in keeps.lower()
    for page in ("docs/running/README.md", "docs/reference/cli.md"):
        words = next(line for line in " ".join((REPO / page).read_text(encoding="utf-8").split()).split("deploy/reset.sh`")
                     if line.lstrip(" |").startswith(("(`make reset`", "`make reset`")))
        drops, keeps = re.split(r"keeps", words, maxsplit=1)
        assert "tasks" not in drops and "tasks" in keeps[:400] and re.search(r"(?:still|switched) on", keeps[:400]), page
