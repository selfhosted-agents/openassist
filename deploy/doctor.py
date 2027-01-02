#!/usr/bin/env python3
"""`./install.sh doctor` (or `make doctor`): is this machine's OpenAssist up, and if not, what is the one fix.

Each check prints OK, WARN or FAIL, what it saw, and for anything short of OK one line to run or change.
The exit code is 1 when any check FAILs, so a script can gate on it.

STDLIB ONLY, AND PYTHON 3.9 SYNTAX AT RUNTIME: it runs on the host before anything else is installed, under
whatever `python3` the machine has (macOS ships 3.9). Everything it learns from the outside world goes through
`Probe`, so `tests/deploy/test_doctor.py` drives every check against a fake one.

THE PROJECT is `docker compose`'s own answer: the file's `name:` unless `COMPOSE_PROJECT_NAME` (in the environment or `.env`) or
`--project` says otherwise, so a second stack on the same machine is diagnosed by naming it.
"""

from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load_reach():
    """`core/inference/ollama_reach.py` by path: the console says the same fix from it, and importing `core` would need its packages."""
    spec = importlib.util.spec_from_file_location("oa_ollama_reach", REPO / "core" / "inference" / "ollama_reach.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ollama_reach = _load_reach()
#: The project's name and the commands that carry it live beside the console's (`core/util/stack.py`), loaded by path like the two modules here.
_stack_spec = importlib.util.spec_from_file_location("oa_stack", REPO / "core" / "util" / "stack.py")
stack = importlib.util.module_from_spec(_stack_spec)
_stack_spec.loader.exec_module(stack)

#: The console's published port when `OPENASSIST_PORT` names none: the default of `${OPENASSIST_PORT:-8080}` in docker-compose.yml and in
#: `install.sh` (`tests/deploy/test_install_script.py` holds the three together). `Probe.port()` reads the one in force.
DEFAULT_PORT = 8080
#: The compose file's `name:`.
DEFAULT_PROJECT = stack.DEFAULT
HEALTH = f"http://127.0.0.1:{DEFAULT_PORT}/api/v1/health"
#: What `/api/v1/health` lists under `reachable` when the whole stack answers.
REACHABLE = ("sentinel", "vault", "agent", "runner", "rooms")
#: Below these, the stack does not fit or barely fits. The long-running services' `mem_limit`s add to 6,528 MiB (about 6.4 GiB);
#: measured use at rest is far below that, so the floor is what starts and the warning is what has room.
MEM_FAIL_GIB, MEM_WARN_GIB = 4, 6
#: Free space on the disk that holds Docker's images. A build needs the most (`install.sh` checks that
#: before it starts); this is room for the stack's logs and data to grow.
DISK_FAIL_GIB, DISK_WARN_GIB = 2, 10
#: Oldest versions this compose file is run on. `--wait` and `host-gateway` both predate them.
DOCKER_MIN, COMPOSE_MIN = (24, 0), (2, 20)
#: What `host.docker.internal` means inside the vault's proxy when `.env` sets nothing (Docker Desktop's).
DESKTOP_HOST_IP = "192.168.65.254"
OLLAMA_PORT = 11434
GIB = 1024 ** 3

OK, WARN, FAIL = "OK", "WARN", "FAIL"


@dataclass(frozen=True)
class Result:
    level: str
    name: str
    detail: str
    fix: str = ""


def dotenv_value(text: str, name: str) -> str | None:
    """`name`'s value in the text of a `.env`, read as compose reads it: the last assignment wins (an `export ` before it is allowed), a quoted value
    is what lies between its quotes, and an unquoted one ends at a ` #` comment, trailing blanks dropped. None when the name is not assigned; an empty
    assignment is the empty string. `install.sh` `env_value` is the same reader, and tests/deploy/test_install_script.py runs both on one table."""
    found = None
    for line in text.splitlines():
        assigned = re.match(rf"[ \t]*(?:export[ \t]+)?{re.escape(name)}=(.*)", line)
        if not assigned:
            continue
        value = assigned.group(1).lstrip(" \t")
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            found = value[1:] if end < 0 else value[1:end]
        elif value.startswith("#"):
            found = ""
        else:
            comment = re.search(r"[ \t]#", value)
            found = (value[:comment.start()] if comment else value).rstrip(" \t")
    return found


class Probe:
    """The outside world: commands, the console's port, the disk, the platform and `.env`."""

    def __init__(self, project: str | None = None, repo: Path = REPO) -> None:
        self.project = project
        self.repo = repo

    def run(self, argv: list[str], stdin: str | None = None, timeout: float = 60) -> tuple[int, str]:
        try:
            done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout,
                                  cwd=self.repo, check=False)
        except FileNotFoundError:
            return 127, f"{argv[0]}: not found"
        except subprocess.TimeoutExpired:
            return 124, f"{' '.join(argv[:3])}: timed out after {timeout:.0f} s"
        return done.returncode, (done.stdout or "") + (done.stderr or "")

    def compose(self, *args: str) -> list[str]:
        return ["docker", "compose", *(["-p", self.project] if self.project else []), *args]

    def http_get(self, url: str, timeout: float = 5) -> tuple[int, str] | None:
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - loopback only
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except (OSError, ValueError):
            return None

    def port_open(self, port: int) -> bool:
        with socket.socket() as s:
            s.settimeout(1)
            return s.connect_ex(("127.0.0.1", port)) == 0

    def port_setting(self) -> str:
        """What `OPENASSIST_PORT` says (the environment, else `.env`, read as compose reads it); empty when it says nothing."""
        return (self.dotenv("OPENASSIST_PORT") or "").strip()

    def port(self) -> int:
        """The console's published port: `OPENASSIST_PORT`, else the default. One that is no port is the default here; `check_port` says so."""
        raw = self.port_setting()
        return int(raw) if re.fullmatch(r"[1-9][0-9]{0,4}", raw) and int(raw) <= 65535 else DEFAULT_PORT

    def health_url(self) -> str:
        return f"http://127.0.0.1:{self.port()}/api/v1/health"

    def disk_free(self, path: str) -> int | None:
        try:
            return shutil.disk_usage(path).free
        except OSError:
            return None

    def platform(self) -> str:
        return sys.platform

    def meminfo_available(self) -> int | None:
        try:
            text = Path("/proc/meminfo").read_text(encoding="utf-8")
        except OSError:
            return None
        found = re.search(r"^MemAvailable:\s+(\d+) kB", text, re.M)
        return int(found.group(1)) * 1024 if found else None

    def dotenv(self, name: str) -> str | None:
        """A variable as compose sees it: the environment first, then the checkout's `.env` (`dotenv_value`)."""
        if os.environ.get(name):
            return os.environ[name]
        try:
            text = (self.repo / ".env").read_text(encoding="utf-8")
        except OSError:
            return None
        return dotenv_value(text, name)


def _version(text: str) -> tuple[int, ...]:
    found = re.search(r"(\d+)\.(\d+)", text)
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


def _start_docker_fix(p: Probe) -> str:
    if p.platform() == "darwin":
        return "start Docker Desktop or OrbStack, wait for it to say running, then run this again"
    return "sudo systemctl start docker; if it says permission denied: sudo usermod -aG docker $USER, then log in again"


def check_docker(p: Probe) -> Result:
    rc, out = p.run(["docker", "version", "--format", "{{.Server.Version}}"])
    if rc == 127:
        fix = ("install Docker Desktop (docker.com) or OrbStack (orbstack.dev)" if p.platform() == "darwin"
               else "install Docker Engine: https://docs.docker.com/engine/install/")
        return Result(FAIL, "docker", "docker is not installed", fix)
    if rc != 0:
        return Result(FAIL, "docker", "the Docker engine does not answer", _start_docker_fix(p))
    engine = out.strip().splitlines()[-1] if out.strip() else "?"
    rc, out = p.run(["docker", "compose", "version", "--short"])
    if rc != 0:
        return Result(FAIL, "docker", f"engine {engine}, but no Compose v2 (`docker compose`)",
                      "install the Compose plugin: https://docs.docker.com/compose/install/linux/ (docker-compose v1 is not enough)")
    compose = out.strip().lstrip("v")
    detail = f"engine {engine}, compose {compose}"
    if _version(engine) < DOCKER_MIN or _version(compose) < COMPOSE_MIN:
        return Result(WARN, "docker", detail + f" (tested on engine {DOCKER_MIN[0]}+ and compose {'.'.join(map(str, COMPOSE_MIN))}+)",
                      "upgrade Docker; an older one may refuse `--wait` or `host-gateway`")
    return Result(OK, "docker", detail)


def check_memory(p: Probe) -> Result:
    rc, out = p.run(["docker", "info", "--format", "{{.MemTotal}}"])
    if rc != 0 or not out.strip().isdigit():
        return Result(FAIL, "memory", "Docker did not say how much memory it has", _start_docker_fix(p))
    total = int(out.strip())
    detail = f"Docker has {total / GIB:.1f} GiB"
    if p.platform() == "darwin":
        where = "Docker Desktop: Settings > Resources > Memory; OrbStack: Settings > System > Memory limit"
    else:
        where = "close other programs or add memory to this machine"
    # Nine tenths of the floor: a VM given 8 GiB reports about 7.7 to the containers (`install.sh` reads it the same way).
    if total < MEM_FAIL_GIB * GIB * 9 // 10:
        return Result(FAIL, "memory", detail + f"; the stack needs {MEM_FAIL_GIB} GiB", f"give Docker {MEM_WARN_GIB} GiB ({where})")
    free = p.meminfo_available()
    if free is not None and free < GIB:
        return Result(WARN, "memory", detail + f", {free / GIB:.1f} GiB free on this machine right now", where)
    if total < MEM_WARN_GIB * GIB * 9 // 10:
        return Result(WARN, "memory", detail + f"; {MEM_WARN_GIB} GiB leaves room for a local model's callers", f"give Docker {MEM_WARN_GIB} GiB ({where})")
    return Result(OK, "memory", detail + (f", {free / GIB:.1f} GiB free on this machine" if free is not None else ""))


def check_disk(p: Probe) -> Result:
    """Docker's own disk, asked from inside a container: on a Mac that is the VM's disk, which fills before the Mac's."""
    rc, out = p.run(["docker", "run", "--rm", "--pull", "never", "--network", "none", "--entrypoint", "df",
                     "openassist:local", "-Pk", "/"])
    rows = out.strip().splitlines()
    free = None
    if rc == 0 and len(rows) >= 2 and len(rows[-1].split()) >= 4 and rows[-1].split()[3].isdigit():
        free, where = int(rows[-1].split()[3]) * 1024, "Docker's disk"
    else:
        free, where = p.disk_free(str(Path.home())), "this machine's disk (no image to ask Docker's)"
    if free is None:
        return Result(WARN, "disk", "free space could not be read", "df -h")
    detail = f"{free / GIB:.1f} GiB free on {where}"
    fix = "docker system prune (removes stopped containers and unused images; never add --volumes)"
    if free < DISK_FAIL_GIB * GIB:
        return Result(FAIL, "disk", detail, fix)
    if free < DISK_WARN_GIB * GIB:
        return Result(WARN, "disk", detail, fix)
    return Result(OK, "disk", detail)


def _health(p: Probe) -> dict | None:
    got = p.http_get(p.health_url())
    if not got or got[0] != 200:
        return None
    try:
        body = json.loads(got[1])
    except ValueError:
        return None
    return body if isinstance(body, dict) and "reachable" in body else None


def check_port(p: Probe) -> Result:
    asked = p.port_setting()
    port = p.port()
    if asked and str(port) != asked:
        return Result(FAIL, "port", f"OPENASSIST_PORT={asked} is not a port number",
                      "set it to a number from 1 to 65535 in the environment or in .env (or remove it for 8080), then: docker compose up -d --wait")
    if _health(p) is not None:
        return Result(OK, "port", f"{port} answers as OpenAssist")
    if p.port_open(port):
        return Result(FAIL, "port", f"something else holds {port}",
                      f"stop it (lsof -nP -iTCP:{port} -sTCP:LISTEN names it), then: docker compose up -d --wait; "
                      "or publish the console elsewhere: set OPENASSIST_PORT in .env, then docker compose up -d --wait")
    return Result(FAIL, "port", f"nothing listens on {port}", "docker compose up -d --wait (or ./install.sh)")


def _ps(p: Probe) -> list[dict]:
    rc, out = p.run(p.compose("ps", "--all", "--format", "json"))
    if rc != 0:
        return []
    text = out.strip()
    if text.startswith("["):  # compose before 2.21 printed one array
        try:
            rows = json.loads(text)
        except ValueError:
            return []
        return [r for r in rows if isinstance(r, dict)]
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def check_containers(p: Probe) -> Result:
    rows = _ps(p)
    if not rows:
        return Result(FAIL, "containers", "no OpenAssist containers", "docker compose up -d --wait (or ./install.sh)")
    sick = []
    for row in rows:
        service, state, health = row.get("Service", "?"), row.get("State", ""), row.get("Health", "")
        if service.startswith("volume-init"):
            if state == "exited" and row.get("ExitCode", 0) != 0:
                sick.append(f"{service} exited {row.get('ExitCode')}")
            continue
        if state != "running" or health not in ("", "healthy"):
            sick.append(f"{service} {health or state}")
    if sick:
        first = sick[0].split()[0]
        return Result(FAIL, "containers", "; ".join(sick), f"docker compose logs --tail 50 {first}")
    health = _health(p)
    if health is None:
        return Result(FAIL, "containers", f"running, but /api/v1/health on {p.port()} does not answer",
                      "docker compose logs --tail 50 console")
    reachable = health.get("reachable") or {}
    down = [name for name in REACHABLE if not reachable.get(name)]
    if down:
        return Result(FAIL, "containers", "the console cannot reach " + ", ".join(down), _down_fix(p, down[0]))
    return Result(OK, "containers", f"{len(rows)} containers; /health reaches all {len(REACHABLE)}: " + ", ".join(REACHABLE))


#: The line `./install.sh` writes on Docker Engine, and the README's manual fallback: the rooms broker joins the socket's group.
DOCKER_GID_LINE = 'echo "OPENASSIST_DOCKER_GID=$(stat -c %g /var/run/docker.sock)" >> .env'


def _down_fix(p: Probe, service: str) -> str:
    """Rooms down on Linux is almost always the broker outside the Docker socket's group: name that line, not the logs."""
    if service != "rooms" or p.platform() == "darwin":
        return f"docker compose logs --tail 50 {service}"
    if p.dotenv("OPENASSIST_DOCKER_GID"):
        return ("OPENASSIST_DOCKER_GID in .env must be the Docker socket's group (stat -c %g /var/run/docker.sock); fix it, "
                "then docker compose up -d rooms; if it is right: docker compose logs --tail 50 rooms")
    return f"the rooms broker needs the Docker socket's group: {DOCKER_GID_LINE}, then docker compose up -d rooms"


def host_gateway_ip(p: Probe) -> str | None:
    """What the engine maps `host-gateway` to: what `host.docker.internal` must mean to the vault's proxy."""
    rc, out = p.run(["docker", "run", "--rm", "--pull", "never", "--network", "none",
                     "--add-host", "host.docker.internal:host-gateway", "openassist:local",
                     "python", "-c", "import socket; print(socket.gethostbyname('host.docker.internal'))"])
    lines = out.strip().splitlines()
    if rc != 0 or not lines or not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", lines[-1]):
        return None
    return lines[-1]


def check_host_address(p: Probe) -> Result:
    set_ip = p.dotenv("OPENASSIST_MACHINE_HOST_IP")
    allowed = set_ip or DESKTOP_HOST_IP
    actual = host_gateway_ip(p)
    if actual is None:
        return Result(WARN, "host address", f"the proxy allows {allowed}; the engine's host address could not be asked",
                      "docker compose build (the check runs the openassist:local image)")
    if actual != allowed:
        return Result(WARN, "host address",
                      f"the vault's proxy allows {allowed}, but this engine's host is {actual}: a model on this machine is refused",
                      "./install.sh (it writes OPENASSIST_MACHINE_HOST_IP to .env), then: docker compose up -d --wait")
    return Result(OK, "host address", f"host.docker.internal is {actual}, and the proxy allows it")


#: Run inside the vault: the real path a model call takes, through its smokescreen to the host's Ollama.
OLLAMA_PROBE = """
import http.client, json, os, sys, urllib.parse
proxy = urllib.parse.urlsplit(os.environ["HTTPS_PROXY"])
c = http.client.HTTPConnection(proxy.hostname, proxy.port, timeout=8)
c.set_tunnel("host.docker.internal", int(sys.argv[1]))
try:
    c.request("GET", "/api/version")
    r = c.getresponse()
    print(json.dumps({"status": r.status, "body": r.read(200).decode("utf-8", "replace")}))
except OSError as e:
    print(json.dumps({"error": str(e)}))
"""

_ENROLLED = re.compile(r"^\s+(\S+)\s+\S+\s+\S+\s+enrolled\s", re.M)
_APPROVED = re.compile(r"^\s+(\S+)\s.*\(approved\)\s*$", re.M)


def _ollama_fix(p: Probe, port: int, said: str) -> str:
    if "407" in said:  # smokescreen's refusal: the address the name resolved to is not the one it allows
        return "./install.sh (it sets the proxy's host address), then: docker compose up -d --wait smokescreen"
    if p.platform() == "darwin":
        return ollama_reach.mac_fix()
    bridge = docker_bridge_ip(p)
    fix = ollama_reach.linux_fix(bridge, port) + " (or a firewall such as ufw drops the containers: allow the bridge)"
    paste = ollama_reach.linux_paste(bridge, port)
    # THE SAME FIX AS COMMANDS TO PASTE, when the bridge's address is known: no placeholder to fill in, and no comment on a line (a `#` is an argument to some shells).
    return fix + ("\nTo paste on this machine:\n" + "\n".join(paste) if paste else "")


def docker_bridge_ip(p: Probe) -> str | None:
    """The Docker bridge's gateway when it is what `host.docker.internal` means here, so where Ollama must listen; else None, and the fix names
    the bridge without an address. What `install.sh` kept in `.env` (or the shell exported) first, then the host address: either only when it is
    an IPv4 address among the `bridge` network's gateways, never a LAN or public address."""
    rc, out = p.run(["docker", "network", "inspect", "bridge", "--format", "{{range .IPAM.Config}}{{.Gateway}} {{end}}"])
    gateways = set(out.split()) if rc == 0 else set()
    # A kept value is checked like the engine's answer: one exported in the shell outranks `.env` and was written by nobody here.
    address = p.dotenv(ollama_reach.BIND_ENV) or p.dotenv("OPENASSIST_MACHINE_HOST_IP") or host_gateway_ip(p)
    try:
        ipaddress.IPv4Address(address or "")
    except ValueError:
        return None
    return address if address in gateways else None


def check_model(p: Probe) -> Result:
    rc, out = p.run(p.compose("exec", "-T", "console", "openassist", "providers", "list"), timeout=60)
    if rc != 0:
        return Result(FAIL, "model", "the console could not be asked which providers are enrolled",
                      "docker compose up -d --wait, then: docker compose logs --tail 50 console")
    keyed, approved = _ENROLLED.findall(out), _APPROVED.findall(out)
    port = int(p.dotenv("OPENASSIST_OLLAMA_PORT") or OLLAMA_PORT)
    rc_o, said = p.run(p.compose("exec", "-T", "vault", "python", "-c", OLLAMA_PROBE, str(port)), timeout=30)
    ollama = None
    try:
        got = json.loads(said.strip().splitlines()[-1]) if rc_o == 0 and said.strip() else {}
    except ValueError:
        got = {}
    if got.get("status") == 200:
        ollama = got.get("body", "")
    if keyed or approved or ollama is not None:
        parts = []
        if keyed:
            parts.append("key enrolled for " + ", ".join(keyed))
        if approved:
            parts.append("endpoint approved for " + ", ".join(approved))
        if ollama is not None:
            parts.append(f"Ollama answers the vault on port {port}")
        return Result(OK, "model", "; ".join(parts))
    if rc_o != 0:
        return Result(FAIL, "model", "the vault could not be asked: " + (said.strip().splitlines() or ["no answer"])[-1][:120],
                      "docker compose up -d --wait, then: docker compose logs --tail 50 vault")
    on_host = p.http_get(f"http://127.0.0.1:{port}/api/version", timeout=2)
    if on_host and on_host[0] == 200:
        detail = f"Ollama answers on this machine's {port} but not from the vault: {got.get('error') or got.get('status') or said.strip()[-120:]}"
        return Result(FAIL, "model", detail, _ollama_fix(p, port, said))
    return Result(WARN, "model", "no key enrolled and no Ollama on this machine",
                  "open the app, Settings, and add a provider key; or install Ollama (ollama.com) and pull a model")


#: Run inside the console: the check the first-run test runs before it says chat is ready (`window.daemon_is_short`, one rule for both), on
#: the chat chain's first model on this machine's Ollama. Asks what Ollama has loaded and nothing more: it makes no model call.
WINDOW_PROBE = """
import json
from core.config.roles import LOCAL_PROVIDER_SLUG as slug
from core.inference import daemon, resolve, window
try:
    members = resolve.resolve("chat").members
except Exception:
    members = ()
model = next((m for s, m in members if s == slug and m and m != "*"), None)
if model is None:
    print(json.dumps({}))
elif daemon.context_of(slug, model) is not None:
    print(json.dumps({"model": model, "loaded": True, "short": window.daemon_is_short(model, slug).strip()}))
else:
    print(json.dumps({"model": model, "loaded": False, "read": daemon.unconfirmed(slug, model)}))
"""


def check_window(p: Probe) -> Result | None:
    """Ollama can answer and still hold the chat model with too small a window for a turn: every chat is then refused. None (no line) when no
    chat model is on this machine's Ollama, or Ollama or the console could not be read: `model` and `containers` say those."""
    rc, out = p.run(p.compose("exec", "-T", "console", "python", "-c", WINDOW_PROBE), timeout=60)
    try:
        got = json.loads(out.strip().splitlines()[-1]) if rc == 0 and out.strip() else {}
    except ValueError:
        got = {}
    model = got.get("model") if isinstance(got, dict) else None
    if not model:
        return None
    if got.get("loaded"):
        if got.get("short"):
            return Result(WARN, "chat window", f"Ollama holds {model} with less room than a chat turn needs, so chat is refused", got["short"])
        return Result(OK, "chat window", f"Ollama holds {model} with room for a chat turn")
    if got.get("read"):
        return Result(OK, "chat window", f"{model} is not loaded in Ollama now; its window is read once it has answered")
    return None


def check_runner_key(p: Probe) -> Result:
    """Without the exec public key the stack is healthy and every shell and plugin call is refused `no_public_key`."""
    want = p.dotenv("OPENASSIST_EXEC_PUBLIC_KEY")
    if not want:
        return Result(FAIL, "runner key", "OPENASSIST_EXEC_PUBLIC_KEY is not in .env: every shell call is refused",
                      "./install.sh (or install uv and run: bash deploy/mint-secrets.sh), then: docker compose up -d --wait")
    rc, out = p.run(p.compose("exec", "-T", "runner", "python", "-c",
                              "import os; print(os.environ.get('OPENASSIST_EXEC_PUBLIC_KEY', ''))"))
    have = out.strip().splitlines()[-1] if rc == 0 and out.strip() else ""
    if rc != 0:
        return Result(FAIL, "runner key", "the runner could not be asked", "docker compose up -d --wait")
    if have != want:
        return Result(FAIL, "runner key", "the runner holds another key than .env" if have else "the runner holds no key",
                      "docker compose up -d --wait runner")
    return Result(OK, "runner key", "the runner holds the exec public key from .env")


#: A provider's row in `openassist providers list`: its slug and its endpoint URL, approved or from the catalog.
_ENDPOINT = re.compile(r"^\s+(\S+)\s.*?\s(https?://\S+)(?: \(approved\))?\s*$", re.M)
HOSTD_ACL = Path("config") / "smokescreen" / "hostd.acl.yaml"
#: The vault's proxy refuses every private address but these, each `<address>:<port>` (`--allow-address` in compose, `${VAR:-default}` read as compose reads it).
_ALLOW_ADDRESS = re.compile(r'"--allow-address",\s*"([^"]+)"')
_VAR = re.compile(r"\$\{(\w+):-([^}]*)\}")
#: Compose's default for the machine's address, as `docker-compose.yml` spells it for the vault's proxy.
_MACHINE_DEFAULT = "192.168.65.254"
#: The owner's words for the proxy's refusal live beside the console's (`core/inference/proxy_refusal.py`), loaded by path: the doctor needs no package.
_spec = importlib.util.spec_from_file_location("oa_proxy_refusal", Path(__file__).resolve().parent.parent / "core" / "inference" / "proxy_refusal.py")
proxy_words = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proxy_words)


def _proxy_list(p: Probe) -> tuple[list[str], set[str]]:
    """The host names and the `<address>:<port>` pairs the vault's proxy allows, read from the files it reads; raises OSError when one is missing."""
    acl = (p.repo / HOSTD_ACL).read_text(encoding="utf-8")
    compose = (p.repo / "docker-compose.yml").read_text(encoding="utf-8")
    hosts = re.findall(r'^\s*-\s*"?([A-Za-z0-9.*-]+)"?\s*$', acl, re.M)
    allowed = {_VAR.sub(lambda m: p.dotenv(m[1]) or m[2], raw) for raw in _ALLOW_ADDRESS.findall(compose)}
    # `host.docker.internal` resolves inside the proxy to the machine's address, so it reaches only the ports allowed at that address.
    machine = {a for a in allowed if a.rpartition(":")[0] == (p.dotenv("OPENASSIST_MACHINE_HOST_IP") or _MACHINE_DEFAULT)}
    return hosts, allowed, machine


#: The owner's model hosts the vault copied for its proxy (`hostd/proxylist.py`): read in the vault, the one other container that mounts it.
OWNER_HOSTS = "/proxylist/owner-hosts.json"


def _owner_hosts(p: Probe) -> set[tuple[str, int]]:
    """The `(host, port)` rows the vault's proxy carries for the owner; none when the vault cannot be asked or the copy does not read."""
    rc, out = p.run(p.compose("exec", "-T", "vault", "python", "-c", f"import sys; sys.stdout.write(open({OWNER_HOSTS!r}).read())"), timeout=30)
    try:
        return {(str(r["host"]), int(r["port"])) for r in json.loads(out).get("hosts") or []} if rc == 0 else set()
    except (ValueError, TypeError, KeyError, AttributeError):
        return set()


def _on_the_list(host: str, port: int, hosts: list[str], allowed: set[str], machine: set[str]) -> bool:
    """Smokescreen's rule as configured here: a listed name, except the machine's own, which only reaches an allowed port; a private address only as allowed."""
    if host == "host.docker.internal":
        return host in hosts and any(a.rpartition(":")[2] == str(port) for a in machine)
    if f"{host}:{port}" in allowed:
        return True
    return not re.fullmatch(r"[\d.]+|\[.*\]", host) and any(fnmatch.fnmatchcase(host, pattern) for pattern in hosts)


def check_endpoints(p: Probe) -> Result:
    """A provider endpoint whose host and port are not on the vault's proxy list is refused (407) on its first call. No connection is opened."""
    rc, out = p.run(p.compose("exec", "-T", "console", "openassist", "providers", "list"), timeout=60)
    if rc != 0:
        return Result(WARN, "endpoints", "the console could not be asked which endpoints are configured", "docker compose up -d --wait")
    try:
        hosts, allowed, machine = _proxy_list(p)
    except OSError:
        return Result(WARN, "endpoints", f"{HOSTD_ACL} or docker-compose.yml could not be read", "run this from the checkout")
    said, refused = [], False
    owner = _owner_hosts(p)
    for slug, url in _ENDPOINT.findall(out):
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)
        ok = _on_the_list(host, port, hosts, allowed, machine) or (host, port) in owner
        refused = refused or not ok
        said.append(f"{slug} {url}: " + ("on the vault's proxy list" if ok else proxy_words.sentence(host, port)))
    if refused:
        return Result(WARN, "endpoints", "; ".join(said), proxy_words.FIX)
    return Result(OK, "endpoints", "; ".join(said) or "no endpoint is configured")


#: A service name as `docker compose config --services` prints it; any other line (a warning about an unset variable) is not one.
_SERVICE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _project(p: Probe) -> str:
    """The compose project, as compose itself names it: `--project`, else `COMPOSE_PROJECT_NAME` (the environment's, else `.env`'s), else the file's `name:`."""
    if p.project:
        return p.project
    if p.dotenv("COMPOSE_PROJECT_NAME"):
        return p.dotenv("COMPOSE_PROJECT_NAME")
    try:
        found = re.search(r"^name:\s*([A-Za-z0-9_-]+)\s*$", (p.repo / "docker-compose.yml").read_text(), re.MULTILINE)
    except OSError:
        found = None
    return found.group(1) if found else DEFAULT_PROJECT


def _named(p: Probe, fix: str) -> str:
    """`fix` with a second stack's project in each command, whether or not its `.env` has the name; the default stack's are as written."""
    project = _project(p)
    if not stack.second(project):
        return fix
    return stack.named(fix, project).replace("./install.sh", f"COMPOSE_PROJECT_NAME={project} ./install.sh")


def check_orphans(p: Probe) -> Result | None:
    """A container of this project whose service the compose file no longer has: an upgrade that brought the stack up without
    `--remove-orphans` left it (a removed service's container crash-looped on after one). Nothing to say when compose or Docker cannot be read."""
    rc, out = p.run(p.compose("config", "--services"))
    services = {line.strip() for line in out.splitlines() if _SERVICE.match(line.strip())} if rc == 0 else set()
    if not services:
        return None
    project = _project(p)
    rc, out = p.run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}",
                     "--format", '{{.Names}}|{{.Label "com.docker.compose.service"}}'])
    if rc != 0:
        return None
    left = sorted({f"{name} ({service})" for name, _, service in (line.strip().partition("|") for line in out.splitlines())
                   if name and service and service not in services})
    if not left:
        return Result(OK, "orphans", "every container is a service in the compose file")
    return Result(WARN, "orphans", f"{', '.join(left)}: no longer a service in the compose file",
                  f"docker compose -p {project} up -d --remove-orphans --wait (removes only those containers, never a volume or an image)")


#: The console's row states as this script's levels: a check it could not run is not a pass, and a choice nobody made is no fault.
ROW_LEVELS = {"ok": OK, "warn": WARN, "fail": FAIL, "unknown": WARN, "unset": OK}


def check_rows(p: Probe) -> list[Result]:
    """The Health page's rows (`openassist doctor --json` in the console): each service, model role, plugin, channel, the embedder and the scheduler."""
    rc, out = p.run(p.compose("exec", "-T", "console", "openassist", "doctor", "--json"), timeout=60)
    try:
        rows = json.loads(out.strip().splitlines()[-1]) if out.strip() else None
    except ValueError:
        rows = None
    if not isinstance(rows, list):
        return [Result(WARN, "health rows", "the console could not be asked for its health rows", "docker compose logs --tail 50 console")]
    return [Result(ROW_LEVELS.get(row.get("state"), WARN), str(row.get("name", "")),
                   ("not known: " if row.get("state") == "unknown" else "") + str(row.get("sentence", "")), str(row.get("fix") or ""))
            for row in rows if isinstance(row, dict)]


CHECKS = (check_docker, check_memory, check_disk, check_port, check_containers, check_orphans, check_runner_key, check_host_address,
          check_model, check_window, check_endpoints, check_rows)


def run(p: Probe, out=None) -> int:
    """Every check, in order. Every later check asks Docker, so a failed Docker check is the only line printed."""
    out = out or sys.stdout
    failed = False
    for check in CHECKS:
        said = check(p)
        for result in said if isinstance(said, list) else [] if said is None else [said]:  # None: nothing to say here (`check_window` with no model)
            print(f"{result.level:<5} {result.name:<13} {result.detail}", file=out)
            if result.fix:
                first, *rest = _named(p, result.fix).split("\n")
                print(f"{'':<5} {'':<13} fix: {first}", file=out)
                for line in rest:                       # a fix that is commands to paste: one per line, each indented under the first
                    print(f"{'':<5} {'':<13}      {line}", file=out)
            failed = failed or result.level == FAIL
        if check is check_docker and said.level == FAIL:
            break
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", help="the compose project to diagnose (default: compose's own answer)")
    args = parser.parse_args(argv)
    return run(Probe(project=args.project))


if __name__ == "__main__":
    sys.exit(main())
