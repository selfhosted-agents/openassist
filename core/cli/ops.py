
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import urllib.parse

from core.db import migrate as migrations
from core.agent.context import context as context_mod
from core import profile as profile_mod
from core import runtime
from core.util import hops
from core.api import NonLoopbackBind



def _cmd_migrate(args: argparse.Namespace) -> int:
    conn = migrations.connect()
    ran = migrations.migrate(conn)
    version = migrations.applied_version(conn)
    if ran:
        print(f"applied migrations: {', '.join(f'{v:03d}' for v in ran)}")
    else:
        print("no pending migrations")
    print(f"schema_version = {version}")
    print(f"db = {migrations.db_path()}")
    return 0


#: How long a host check waits on Docker before it says the engine did not answer.
_DOCKER_WAIT_S = 15


def _row(id_: str, name: str, state: str, sentence: str, fix: str = "") -> dict:
    return {"id": id_, "name": name, "state": state, "sentence": sentence, **({"fix": fix} if fix and state != "ok" else {})}


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=_DOCKER_WAIT_S, check=False)
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def _listening(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((host, port)) == 0


def _containers(out: str) -> list[dict] | None:
    """`docker compose ps --format json`: one object a line (Compose 2.21 on), or one array before it. None when it is neither."""
    try:
        listed = json.loads(out) if out.lstrip().startswith("[") else [json.loads(line) for line in out.splitlines() if line.strip()]
    except ValueError:
        return None
    return listed if all(isinstance(c, dict) for c in listed) else None


def _said(container: dict) -> str:
    state = str(container.get("State") or "in no state")
    code = container.get("ExitCode")
    return f"{container.get('Service') or container.get('Name')} is {state}" + (f" ({code})" if state == "exited" else "")


def _compose_check(project: str) -> dict:
    """Every container of the project running, or a one-shot (the volume inits) that exited 0; any other is a `fail` naming it."""
    rc, out = _run(["docker", "compose", "-p", project, "ps", "--all", "--format", "json"])
    listed = _containers(out) if rc == 0 else None
    fix = f"docker compose -p {project} up -d --wait"
    if listed is None:
        return _row("compose", "Compose project", "unknown", "docker compose did not list the project's containers")
    if not listed:
        return _row("compose", "Compose project", "fail", f"no project {project} on this machine", fix)
    down = [_said(c) for c in listed if not (c.get("State") == "running" or (c.get("State") == "exited" and c.get("ExitCode") == 0))]
    if down:
        return _row("compose", "Compose project", "fail", f"{project}: {', '.join(down)}", fix)
    running = sum(c.get("State") == "running" for c in listed)
    return _row("compose", "Compose project", "ok", f"{project}: {running} running" + (f", {len(listed) - running} one-shot done" if len(listed) > running else ""))


def _host_checks(status: int) -> list[dict]:
    """What can be asked from where this runs: the door's port always; Docker, and the compose project when one is named, only on the
    machine itself. In a container there is no engine to ask, so that is an `unknown` row, never an `ok` one. `status` is the door's
    answer to the health read: any HTTP status is OpenAssist answering (a 401 or a 5xx with an error), 0 nothing answering."""
    from core.cli.account import _door

    door = urllib.parse.urlsplit(_door())
    where = f"{door.hostname}:{door.port}"
    if status == 200:
        rows = [_row("port", "Port", "ok", f"{where} answers as OpenAssist")]
    elif status:
        rows = [_row("port", "Port", "warn", f"OpenAssist answered on {where} with an error ({status}); the console line says which")]
    elif _listening(door.hostname or "127.0.0.1", door.port or 0):
        rows = [_row("port", "Port", "fail", f"something holds {where} but does not answer as OpenAssist", f"lsof -nP -iTCP:{door.port} -sTCP:LISTEN names it")]
    else:
        rows = [_row("port", "Port", "fail", f"nothing listens on {where}", "openassist serve, or: docker compose up -d --wait")]
    if runtime.in_container():
        return [*rows, _row("host", "Host", "unknown", "asked from inside a container: Docker and the compose project are checked on the machine",
                            "./install.sh doctor")]
    rc, out = _run(["docker", "version", "--format", "{{.Server.Version}}"])
    if rc == 127:
        return [*rows, _row("docker", "Docker", "warn", "not installed on this machine: connector rooms need it", "install Docker Desktop, OrbStack or Docker Engine")]
    if rc != 0:
        return [*rows, _row("docker", "Docker", "fail", "the engine does not answer", "start Docker, then run this again")]
    rows.append(_row("docker", "Docker", "ok", f"engine {out.strip().splitlines()[-1] if out.strip() else '?'} answers"))
    project = os.environ.get("OPENASSIST_PROJECT") or os.environ.get("COMPOSE_PROJECT_NAME")
    return [*rows, _compose_check(project)] if project else rows


def _cmd_doctor(args: argparse.Namespace) -> int:
    """The Health page's rows (`GET /api/v1/health/checks`), asked of the door, then `_host_checks`; 1 when any is `fail` or the door cannot
    be asked. `--json` is the door's rows alone: `deploy/doctor.py` reads them and checks the machine itself."""
    from core.cli.account import _ask

    status, payload = _ask("GET", "/api/v1/health/checks")
    rows = (payload.get("rows") or []) if status == 200 else []
    if status != 200:
        print(f"FAIL  {'console':<16} {payload.get('detail') or payload.get('error') or status}")
    if args.json:
        if status == 200:
            print(json.dumps(rows))
    else:
        rows = [*rows, *_host_checks(status)]
        for row in rows:
            print(f"{row['state'].upper():<5} {row['name']:<16} {row['sentence']}")
            if row.get("fix"):
                print(f"{'':<5} {'':<16} fix: {row['fix']}")
    return 1 if status != 200 or any(row["state"] == "fail" for row in rows) else 0


def _cmd_prompt_size(args: argparse.Namespace) -> int:
    """A new chat's fixed prompt by section, in tokens: the receipt's "What was sent" before any message (`context.fixed_prompt_tokens`)."""
    conn = migrations.connect()
    migrations.migrate(conn)
    parts = context_mod.fixed_prompt_tokens(conn)
    if args.json:
        print(json.dumps(parts))
        return 0
    for name, tokens in [*parts.items(), ("total", sum(parts.values()))]:
        print(f"{name:<8} {tokens:>7,}")
    return 0


def _cmd_env(args: argparse.Namespace) -> int:
    """Which instance is this? — the answer, before you deduce it from a symptom."""

    print(profile_mod.active().render())
    return 0


def _cmd_hostd(args: argparse.Namespace) -> int:
    """Run the credential boundary in the foreground.

    Deliberately a separate command from `serve`: one of these holds your Anthropic
    credential and one does not, and they should never be confusable at the command line.
    """
    from hostd.server import MissingToken, NonLoopbackBind, serve

    runtime.mark_service()
    try:
        serve(host=args.host, port=args.port)
    except (NonLoopbackBind, MissingToken) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_cell(args: argparse.Namespace) -> int:
    """Run the room in the foreground.

    A separate command from `serve` for `hostd`'s reason, one boundary over: one of these
    holds the front door and the API bearer, one holds the credentials, and this one holds
    neither and runs the work. They must never be confusable at a command line.
    """
    from core.cell.app import serve

    try:
        serve(host=args.host, port=args.port)
    except NonLoopbackBind as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_rooms(args: argparse.Namespace) -> int:
    """Run the rooms broker in the foreground: the one process that holds the Docker socket, and
    answers its hop socket alone."""
    from core.rooms.adapters.serve import RoomsConfigError, serve
    from core.tools import outputfilter

    runtime.mark_service()
    try:
        serve(clean=outputfilter.strip_secrets)
    except (RoomsConfigError, hops.HopError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_bridge(args: argparse.Namespace) -> int:
    """Run the bridge in the foreground: a child per room that parses what the room's server sends, behind the hop socket
    only the rooms broker may call."""
    from core.rooms.bridge.adapters.serve import serve

    runtime.mark_service()
    try:
        serve()
    except hops.HopError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_channels(args: argparse.Namespace) -> int:
    """Run the channels service in the foreground: the chat platforms' clients, behind the hop socket only the console may call."""
    from core.channels.service import serve

    runtime.mark_service()
    try:
        serve()
    except hops.HopError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_runner(args: argparse.Namespace) -> int:
    """Run the agent's shell in the foreground: a socket, and nothing else this process
    holds — no bearer, no mount, and `network_mode: none` in the deployment that starts it.
    """
    import os

    from core.sandbox.runner.server import serve

    sock = args.socket or os.environ.get("OPENASSIST_RUNNER_SOCKET")
    if not sock:
        print("REFUSED: no socket path — set OPENASSIST_RUNNER_SOCKET or pass --socket",
              file=sys.stderr)
        return 2

    runtime.mark_service()
    # In a container the hop table says who may send this process a command; on a host there
    # is no table and no second uid to hold to it.
    serve(sock, hops.allowed_callers("runner") if runtime.in_container() else None)
    return 0

