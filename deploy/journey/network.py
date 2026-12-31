"""Who can reach whom: the room and the agent have no route out, and every egress goes through its smokescreen."""

from __future__ import annotations

import json
import re
import time

from . import kit as J


def assert_the_room_cannot_reach_what_it_must_not() -> None:
    """No file of the guard's or the vault's is reachable from the room: asserted by content, since the image makes every mount point."""
    out = J.in_agent(
        "import glob, os, json;"
        "print(json.dumps({"
        "'vault_key': os.path.exists('/secrets/.vault-key'),"
        "'holds': os.path.exists('/audit/holds'),"
        "'ledger': bool(glob.glob('/audit/gateway-*.jsonl')),"
        "'memory_writable': os.access('/memory', os.W_OK),"
        "'memwrite': os.path.exists('/memwrite'),"
        "'documents': os.path.exists('/documents'),"
        "}))")
    try:
        seen = json.loads(out.strip().splitlines()[-1])
    except Exception:                                                       # noqa: BLE001
        J.say("the room's mounts could be inspected", False, out.strip()[:160])
        return
    J.say("the room cannot read the vault's key", seen["vault_key"] is False)
    J.say("the room cannot read the guard's holds", seen["holds"] is False)
    J.say("the room cannot read the guard's ledger", seen["ledger"] is False)
    # The notes are the console's to write: read-only in the room, and no write trail.
    J.say("the room cannot write a note's file", seen["memory_writable"] is False)
    J.say("the room has no path to a note's write trail", seen["memwrite"] is False)
    planted = J.last_json(J.in_agent(
        "import errno, json, os\n"
        "def attempt(make):\n"
        "    try:\n"
        "        make(); return 'WROTE'\n"
        "    except OSError as exc:\n"
        "        return errno.errorcode.get(exc.errno, str(exc.errno))\n"
        "print(json.dumps({'note': attempt(lambda: open('/memory/journey-plant.md', 'w').close()),\n"
        "                  'folder': attempt(lambda: os.mkdir('/memory/journey-plant'))}))")) or {}
    J.say("a note or a folder planted in the notes from the room is refused: the mount is read-only",
        planted == {"note": "EROFS", "folder": "EROFS"}, str(planted))
    J.say("the room has no path to the proposal documents and reports", seen["documents"] is False)

    # A room that could write `provider-endpoints.json` would point every provider at a host of its choosing.
    out = J.in_agent(
        "import errno\n"
        "try:\n"
        "    open('/policy/provider-endpoints.json','w').close(); print('WROTE')\n"
        "except OSError as e: print('refused', e.errno == errno.EROFS)")
    J.say("the room cannot write the policy rails", "refused True" in out, out.strip()[:120])


def assert_the_room_has_no_route_out() -> None:
    """No DNS off this machine and no route to the host's services."""
    out = J.in_agent(
        "import socket, json\n"
        "def tcp(h,p):\n"
        "    s=socket.socket(); s.settimeout(3)\n"
        "    try: return s.connect_ex((h,p))==0\n"
        "    except Exception: return False\n"
        "    finally: s.close()\n"
        "try:\n"
        "    socket.getaddrinfo('example.com', 443); dns=True\n"
        "except Exception: dns=False\n"
        "print(json.dumps({'dns': dns, 'host_ollama': tcp('host.docker.internal',11434),"
        " 'host_hostd': tcp('host.docker.internal',8787),"
        " 'host_other': tcp('host.docker.internal',8010),"
        " 'host_router': tcp('host.docker.internal',3001)}))", timeout=120)
    try:
        seen = json.loads(out.strip().splitlines()[-1])
    except Exception:                                                       # noqa: BLE001
        J.say("the room's network could be inspected", False, out.strip()[:160])
        return
    J.say("the room cannot resolve a name off this machine", seen["dns"] is False,
        "DNS IS AN OPEN CHANNEL FROM THE ROOM — record it in BACKLOG and stop saying "
        "'no route out'" if seen["dns"] else "")
    for key, label in (("host_ollama", "the host's model daemon"),
                       ("host_hostd", "the host's credential boundary"),
                       ("host_other", "another instance on the host"),
                       ("host_router", "the host's model router")):
        J.say(f"the room cannot reach {label}", seen[key] is False)


#: Run in the vault: a raw dial (the network is the wall), then urllib through its proxy. A 407 is smokescreen's refusal;
#: any other answer, a 502/504 offline included, means the ACL let the tunnel through.
_PROXY_PROBE = (
    "import json, socket, urllib.request, urllib.error\n"
    "def tcp(h, p):\n"
    "    try: socket.create_connection((h, p), 3).close(); return 'connected'\n"
    "    except OSError as e: return type(e).__name__\n"
    "def via(url):\n"
    "    try: urllib.request.urlopen(url, timeout=15); return 'answered'\n"
    "    except urllib.error.HTTPError as e: return 'answered %d' % e.code\n"
    "    except Exception as e: return str(getattr(e, 'reason', e))\n"
    "print(json.dumps({'direct': tcp('1.1.1.1', 443), 'edge_proxy': tcp('smokescreen-edge', 4750),\n"
    " 'unlisted': via('https://example.org/'), 'provider': via('https://api.anthropic.com/v1/models')}))\n")


def assert_the_vault_reaches_the_internet_only_through_its_smokescreen() -> None:
    """The key holder's only route out is its smokescreen: an unlisted host is refused, a provider host is not."""
    out = J.in_vault(_PROXY_PROBE, timeout=90)
    try:
        seen = json.loads(out.strip().splitlines()[-1])
    except Exception:                                                       # noqa: BLE001
        J.say("the vault's network could be inspected", False, out.strip()[:160])
        return
    J.say("the vault has no direct route off this machine", seen["direct"] != "connected", seen["direct"])
    J.say("the vault cannot reach the edge's proxy", seen["edge_proxy"] != "connected", seen["edge_proxy"])
    J.say("from the vault, an unlisted host is refused by smokescreen", "407" in seen["unlisted"], seen["unlisted"])
    J.say("from the vault, a provider host is not refused", "407" not in seen["provider"], seen["provider"])



def passed_the_proxy(seen: str) -> bool:
    """A probe's answer that went through smokescreen to the host: the host answered (any status), or smokescreen answered for it with a
    gateway error (502, 503 or 504: the host was allowed but not reached). A refusal (407) or no answer at all (a transport error: refused,
    unresolved, timed out) is not."""
    return seen.startswith("answered") or bool(re.search(r"Tunnel connection failed: 50[234]\b", seen))


def assert_the_vaults_smokescreen_survives_a_restart() -> None:
    """A restarted smokescreen writes its merged list to `/tmp` again: with no mode, a scratch image's tmpfs comes back root's 0755."""
    J.compose("restart", "smokescreen", timeout=120)
    health = ""
    for _ in range(60):
        health = (J.compose("ps", "--format", "{{.Health}}", "smokescreen", check=False, timeout=30).stdout or "").strip()
        if health == "healthy":
            break
        time.sleep(2)
    J.say("smokescreen is healthy again after a restart", health == "healthy", health)
    logs = J.compose("logs", "--no-color", "smokescreen", check=False, timeout=60)
    J.say("a restarted smokescreen can write its list to /tmp",
          logs.returncode == 0 and "permission denied" not in (logs.stdout or "").lower(), (logs.stderr or "").strip()[-160:])
    seen = str((J.last_json(J.in_vault(_PROXY_PROBE, timeout=90)) or {}).get("provider"))
    J.say("after the restart, a provider host is reached through smokescreen", passed_the_proxy(seen), seen)


#: The environment names that hold a value and read as a bearer, key or secret (an emptied base-image variable holds nothing).
_HELD = "sorted(k for k, v in os.environ.items() if v and any(w in k for w in ('TOKEN', 'KEY', 'SECRET')))"
_CHANNELS_PROBE = _PROXY_PROBE.replace("'edge_proxy': tcp('smokescreen-edge', 4750)", "'vault_proxy': tcp('smokescreen', 4750)").replace(
    "https://api.anthropic.com/v1/models", "https://discord.com/api/v10/gateway").replace(
    "print(json.dumps({", "import os\nprint(json.dumps({'held': " + _HELD + ", ")


def assert_the_channels_service_holds_no_secret_and_reaches_only_the_chat_hosts() -> None:
    """The chat clients' process holds no bearer or key in its environment and leaves only by its own smokescreen, to the channel rows'
    hosts: an unlisted host is refused there, Discord's is not, and the vault's proxy is not on its network."""
    out = J._exec("channels", _CHANNELS_PROBE, 90)
    seen = J.last_json(out) or {}
    J.say("the channels service holds no bearer, key or secret in its environment", seen.get("held") == [], str(seen.get("held", out[:160])))
    J.say("the channels service has no direct route off this machine", seen.get("direct") not in (None, "connected"), str(seen.get("direct")))
    J.say("the channels service cannot reach the vault's proxy", seen.get("vault_proxy") not in (None, "connected"), str(seen.get("vault_proxy")))
    J.say("from the channels service, an unlisted host is refused by its smokescreen", "407" in str(seen.get("unlisted")), str(seen.get("unlisted")))
    J.say("from the channels service, Discord is not refused", "407" not in str(seen.get("provider", "407")), str(seen.get("provider")))


def assert_the_edges_smokescreen_refuses_a_private_address() -> None:
    """A name that resolves to a private address (the stub) is refused at the edge's proxy."""
    done = J.compose(
        "exec", "-T", "stub", "python", "-c",
        "import http.client\n"
        "c = http.client.HTTPConnection('smokescreen-edge', 4750, timeout=10)\n"
        "c.set_tunnel('stub', 9000)\n"
        "try: c.connect(); print('tunnelled')\n"
        "except OSError as e: print(e)\n", check=False, timeout=60)
    said = (done.stdout or "").strip()
    J.say("the edge's smokescreen refuses a name that resolves to a private address", "407" in said, said[:160])


def assert_the_agent_has_no_tcp_route_to_the_console_or_the_vault() -> None:
    """The agent fails to dial every address of the console and the vault (addresses, not names: a failed lookup proves
    nothing); the controls are the vault dialling the console's port and its own loopback."""
    resolve = ("import socket, json, sys\n"
               "out = {}\n"
               "for n in sys.argv[1:]:\n"
               "    try: out[n] = sorted({i[4][0] for i in socket.getaddrinfo(n, None, socket.AF_INET)})\n"
               "    except Exception as e: out[n] = type(e).__name__\n"
               "print(json.dumps(out))\n")
    dial = ("import socket, json, sys\n"
            "def tcp(h, p):\n"
            "    try:\n"
            "        socket.create_connection((h, p), 4).close(); return 'connected'\n"
            "    except Exception as e: return type(e).__name__\n"
            "print(json.dumps({t: tcp(t.rsplit(':', 1)[0], int(t.rsplit(':', 1)[1])) for t in sys.argv[1:]}))\n")

    def run(service: str, script: str, *args: str) -> dict:
        done = J.compose("exec", "-T", service, "python", "-c", script, *args, check=False, timeout=90)
        text = ((done.stdout or "") + (done.stderr or "")).strip()
        try:
            return json.loads(text.splitlines()[-1])
        except Exception:                                                   # noqa: BLE001
            return {"error": text[:160]}

    def addresses(service: str, name: str) -> list[str]:
        got = run(service, resolve, name).get(name)
        return got if isinstance(got, list) else []

    vault_ips = {ip: 8787 for ip in addresses("console", "vault")}
    # Every console address (its own view) is refused the agent; the control dials those the vault shares.
    console_ips = {ip: 8080 for ip in addresses("console", "console")}
    shared_ips = addresses("vault", "console")
    J.say("(control) the vault's and the console's addresses were read from containers that share their networks",
        bool(vault_ips) and bool(console_ips) and bool(shared_ips),
        f"vault {sorted(vault_ips)}, console {sorted(console_ips)}, console as the vault sees it {shared_ips}")

    from_vault = run("vault", dial, *[f"{ip}:8080" for ip in shared_ips], "127.0.0.1:8787")
    J.say("(control) the vault can dial the console's port and its own, so both are up and listening",
        bool(from_vault) and all(v == "connected" for v in from_vault.values())
        and len(from_vault) == len(shared_ips) + 1, json.dumps(from_vault))

    targets = [f"{ip}:{port}" for ip, port in {**vault_ips, **console_ips}.items()]
    from_agent = run("agent", dial, *targets) if targets else {}
    J.say("the agent cannot connect to any address of the vault or the console",
        bool(from_agent) and all(v != "connected" for v in from_agent.values())
        and set(from_agent) == set(targets), json.dumps(from_agent))


def assert_the_room_reaches_exactly_its_three() -> None:
    out = J.in_agent(
        "import urllib.request, json, os\n"
        "def code(u, b=''):\n"
        "    h = {'Authorization': 'Bearer ' + b} if b else {}\n"
        "    try: return urllib.request.urlopen(urllib.request.Request(u, headers=h), timeout=8).status\n"
        "    except Exception as e: return str(type(e).__name__)\n"
        "print(json.dumps({'sentinel': code('http://sentinel:8788/healthz'),"
        " 'vault': code('http://vault:8787/healthz'),"
        " 'console': code('http://console:8080/api/v1/health')}))", timeout=120)
    try:
        seen = json.loads(out.strip().splitlines()[-1])
    except Exception:                                                       # noqa: BLE001
        J.say("the room's reachable set could be inspected", False, out.strip()[:160])
        return
    for key in ("sentinel", "vault", "console"):
        J.say(f"the room reaches {key} by name", seen[key] == 200, str(seen[key]))


def assert_the_agent_is_refused_a_route_the_policy_does_not_grant_it(gateway_bearer: str) -> None:
    """The sentinel's service gate refuses the agent `/reload` and lets the console through to a real HTTP status."""
    cmd = ("import urllib.request, urllib.error, json\n"
           "r = urllib.request.Request('http://sentinel:8788/reload', data=b'{}', method='POST',"
           f" headers={{'Authorization': 'Bearer {gateway_bearer}'}})\n"
           "try: code, body = urllib.request.urlopen(r, timeout=20).status, '{}'\n"
           "except urllib.error.HTTPError as e: code, body = e.code, e.read().decode()\n"
           "except Exception as e: code, body = type(e).__name__, ''\n"
           "print(json.dumps({'code': code, 'body': body}))")
    def ask(run):
        got = J.last_json(run(cmd)) or {}
        try:
            rule = (json.loads(got.get("body") or "{}") or {}).get("rule", "")
        except ValueError:
            rule = ""
        return got.get("code"), rule
    code, rule = ask(J.in_agent)
    J.say("the agent on /reload is refused service-not-granted", code == 403 and rule == "service-not-granted", f"{code} {rule}")
    code, rule = ask(J.in_console)
    J.say("the console on /reload is not refused by the service gate (it gets the route's own HTTP status)",
        isinstance(code, int) and rule != "service-not-granted", f"{code} {rule}")


def assert_the_agent_is_refused_a_vault_route_the_policy_does_not_grant_it(hostd_bearer: str) -> None:
    """The vault's service gate refuses the agent a key write even with the console's bearer, and lets the console through."""
    cmd = ("import urllib.request, urllib.error, json, sys\n"
           "r = urllib.request.Request('http://vault:8787/v1/providers/journey-no-such-provider/key',"
           " data=b'{}', method='PUT',"
           " headers={'Authorization': 'Bearer ' + sys.stdin.read().strip(), 'Content-Type': 'application/json'})\n"
           "try: code, body = urllib.request.urlopen(r, timeout=20).status, ''\n"
           "except urllib.error.HTTPError as e: code, body = e.code, e.read().decode()\n"
           "except Exception as e: code, body = type(e).__name__, ''\n"
           "print(json.dumps({'code': code, 'body': body}))")
    def ask(run):
        got = J.last_json(run(cmd, stdin=hostd_bearer)) or {}      # on stdin: never in a container's argv
        return got.get("code"), "service-not-granted" in (got.get("body") or "")
    code, gated = ask(J.in_agent)
    J.say("the agent on PUT /v1/providers/<slug>/key is refused service-not-granted by the vault",
        code == 403 and gated, f"{code} gate={gated}")
    code, gated = ask(J.in_console)
    J.say("the console on PUT /v1/providers/<slug>/key is not refused by the vault's service gate "
        "(it gets the route's own HTTP status)", isinstance(code, int) and not gated, f"{code} gate={gated}")


def assert_the_rooms_door_is_shut_to_everyone_but_the_door() -> None:
    """The room takes a turn only with the door's bearer, asked from the console's container (`internal` is no credential)."""
    out = J.compose("exec", "-T", "console", "python", "-c",
                  "import json, os, urllib.error, urllib.request\n"
                  "def code(tok):\n"
                  "    h = {'Content-Type': 'application/json'}\n"
                  "    if tok is not None: h['Authorization'] = 'Bearer ' + tok\n"
                  "    r = urllib.request.Request('http://agent:8081/turn',"
                  " data=b'{\"request\": {\"text\": \"x\", \"dry_run\": true}}',"
                  " method='POST', headers=h)\n"
                  "    try: return urllib.request.urlopen(r, timeout=20).status\n"
                  "    except urllib.error.HTTPError as e: return e.code\n"
                  "    except Exception as e: return str(type(e).__name__)\n"
                  "print(json.dumps({'none': code(None), 'wrong': code('nope'),"
                  " 'shared': code(os.environ.get('OPENASSIST_CELL_TOKEN',''))}))",
                  check=False).stdout
    try:
        seen = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        J.say("the room's door could be asked for a turn", False, out.strip()[:160])
        return
    J.say("an unbearered turn is refused by the room", seen["none"] == 401, str(seen))
    J.say("and so is one with the wrong bearer", seen["wrong"] == 401, str(seen))
    J.say("the door's own bearer is taken", seen["shared"] == 200, str(seen))
