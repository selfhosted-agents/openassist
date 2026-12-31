"""The route off the machine is smokescreen: which networks are internal, who has a route, and the host lists the code calls."""

from __future__ import annotations

import asyncio
import json
import re
import socket
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import pytest
import yaml

from core.util import hops
from tests.deploy.test_network_reach import STACKS, _loader, merged_compose
from tests.security.attacks import attack

# The forwarding tests here run through the vault: an install that turned refusing unchosen models off (rt-75 has its own tests).
pytestmark = pytest.mark.usefixtures("refusing_off")

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
TABLE = REPO / "deploy" / "uids.table"
ACLS = REPO / "config" / "smokescreen"

#: caller -> (its proxy, the one internal network they share)
CALLERS = {"vault": ("smokescreen", "egress-vault"), "edge": ("smokescreen-edge", "egress"),
           "channels": ("smokescreen-channels", "egress-channels")}
#: The only services on a network with a default route; the console is here because Docker publishes no port from an internal network.
ROUTED = {"smokescreen": "exit", "smokescreen-edge": "exit", "smokescreen-channels": "exit", "console": "door"}
PORT = 4750


def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def _env(svc: dict) -> dict:
    env = svc.get("environment") or {}
    return dict(i.split("=", 1) for i in env) if isinstance(env, list) else {k: str(v) for k, v in env.items()}


def _routed(compose: dict) -> dict[str, set[str]]:
    """Network keys with a default route, and the services on each. `network_mode: none` is on none."""
    open_nets = {k for k, v in compose["networks"].items() if not (v or {}).get("internal")}
    out: dict[str, set[str]] = {}
    for name, svc in compose["services"].items():
        nets = svc.get("networks") or []
        for key in (nets.keys() if isinstance(nets, dict) else nets):
            if key in open_nets:
                out.setdefault(key, set()).add(name)
    return out


@attack("rt-36")
def test_trusted_is_internal_and_only_the_proxies_and_the_door_have_a_route_out():
    compose = _compose()
    for key in ("trusted", "egress", "egress-vault", "egress-channels", "room"):
        assert compose["networks"][key].get("internal") is True, f"`{key}` has a default route"
    routed = _routed(compose)
    assert {name: key for key, names in routed.items() for name in names} == ROUTED


def test_no_shipped_stack_gives_another_service_a_route_out():
    """An overlay merges `networks`, so it could re-attach a service to `exit` or `door`."""
    for name, files in STACKS.items():
        merged = merged_compose(*files)
        open_nets = {k for k, v in merged["networks"].items() if not (v or {}).get("internal")}
        on_open = {n for n, s in merged["services"].items() if set(s.get("networks") or []) & open_nets}
        assert on_open == set(ROUTED), (name, sorted(on_open ^ set(ROUTED)))


def test_the_proxies_share_a_network_with_one_caller_each():
    services = _compose()["services"]
    for caller, (proxy, network) in CALLERS.items():
        assert network in services[caller]["networks"] and network in services[proxy]["networks"]
        others = [n for n, s in services.items() if network in (s.get("networks") or []) and n not in (caller, proxy)]
        assert others == [], f"{others} share {network} with {caller} and its proxy"
        assert set(services[proxy]["networks"]) == {network, "exit"}
        assert services[caller]["depends_on"][proxy] == {"condition": "service_healthy"}
    assert services["channels"]["networks"] == ["egress-channels"], "the channels service reaches nothing but its proxy by network"


def test_hostd_the_edge_and_the_channels_service_carry_the_proxy_env_and_nothing_else_does():
    services = _compose()["services"]
    table = hops.parse(TABLE.read_text(encoding="utf-8"))
    callees = {h.callee for h in table.hops if h.transport == "unix" and h.callee in services}
    for caller, (proxy, _network) in CALLERS.items():
        env = _env(services[caller])
        url = f"http://{proxy}:{PORT}"
        for key in ("OPENASSIST_EGRESS_PROXY", "HTTPS_PROXY", "HTTP_PROXY"):
            assert env.get(key) == url, (caller, key)
        no_proxy = set(env["NO_PROXY"].split(","))
        assert {"localhost", "127.0.0.1", "::1"} <= no_proxy, f"{caller}: loopback goes direct"
        assert callees <= no_proxy, f"{caller}: {sorted(callees - no_proxy)} are unix hops, never proxied"
    for name, svc in services.items():
        if name not in CALLERS:
            assert not {k for k in _env(svc) if k.endswith("_PROXY") or k == "OPENASSIST_EGRESS_PROXY"}, name


def test_the_journey_skips_the_proxy_for_its_private_stub_and_for_nothing_else():
    journey = yaml.load((REPO / "deploy" / "journey.override.yml").read_text(encoding="utf-8"), Loader=_loader())
    base = _compose()["services"]
    for caller in ("vault", "edge"):
        have = _env(journey["services"][caller])["NO_PROXY"].split(",")
        # the edge alone fetches the stub's page, under a name of its own (`INJECTION_HOST`)
        assert have == _env(base[caller])["NO_PROXY"].split(",") + ["stub", "finder"] + (["pages.journey.example"] if caller == "edge" else [])


def _acl(name: str) -> dict:
    return yaml.safe_load((ACLS / name).read_text(encoding="utf-8"))["default"]


#: The only globs the channels service's egress list may hold, a literal on purpose: a new channel's glob is a second, visible edit here.
#: `*.discord.gg`: Discord's gateway resumes on a regional host it names at run time.
GLOBS = {"*.discord.gg"}


def hostd_acl_gaps(allowed: list[str]) -> list[str]:
    """What hostd's list lacks or holds beyond the provider catalog and Google's hosts, one line each."""
    from hostd.routes import connectors

    catalog = json.loads((REPO / "config" / "providers.json").read_text(encoding="utf-8"))["providers"]
    want = {urllib.parse.urlsplit(p["base_url"]).hostname for p in catalog if p.get("base_url")}
    want |= {urllib.parse.urlsplit(u).hostname for u in (connectors.TOKEN_ENDPOINT, connectors.REVOKE_ENDPOINT, *connectors.API_HOSTS.values())}
    return ([f"config/smokescreen/hostd.acl.yaml: add `- {host!r}` for the provider catalog or Google" for host in sorted(want - set(allowed))]
            + [f"config/smokescreen/hostd.acl.yaml: {host!r} is no provider's or Google's; remove it" for host in sorted(set(allowed) - want)])


def channels_acl_gaps(channels, allowed: list[str]) -> list[str]:
    """What the channels service's list lacks or holds beyond each channel row's hosts and globs, one line each."""
    want = {host: f"the {row.platform!r} channel row" for row in channels for host in (*row.hosts, *row.globs)}
    gaps = [f"config/smokescreen/channels.acl.yaml: add `- {host!r}` under allowed_domains for {why}" for host, why in sorted(want.items())
            if host not in allowed]
    gaps += [f"config/smokescreen/channels.acl.yaml: {host!r} is in no channel row; remove it" for host in sorted(allowed) if host not in want]
    gaps += [f"tests/deploy/test_smokescreen.py: the glob {host!r} ({want[host]}) is not in GLOBS; a glob widens the channels service's "
             f"egress, so add it there by hand after review" for host in sorted(want) if "*" in host and host not in GLOBS]
    return gaps


def test_hostds_host_list_is_the_catalog_googles_and_ollama_and_no_chat_host():
    acl = _acl("hostd.acl.yaml")
    assert acl["action"] == "enforce"
    assert hostd_acl_gaps(acl["allowed_domains"]) == []
    assert "host.docker.internal" in acl["allowed_domains"] and not any("*" in d for d in acl["allowed_domains"])
    assert len(acl["allowed_domains"]) == len(set(acl["allowed_domains"]))


def test_the_channels_services_host_list_is_the_channel_rows_and_nothing_else():
    from core.channels.registry import CHANNELS

    acl = _acl("channels.acl.yaml")
    assert acl["action"] == "enforce"
    assert channels_acl_gaps(CHANNELS, acl["allowed_domains"]) == []
    assert len(acl["allowed_domains"]) == len(set(acl["allowed_domains"]))
    assert {d for d in acl["allowed_domains"] if "*" in d} == GLOBS


@attack("rt-56")
def test_the_edges_proxy_is_open_to_public_hosts_and_has_no_private_exception():
    services = _compose()["services"]
    assert _acl("edge.acl.yaml") == {"project": "edge", "action": "open"}
    assert not any(a.startswith("--allow") for a in services["smokescreen-edge"]["command"])
    command = services["smokescreen"]["command"]
    flags = [i for i, a in enumerate(command) if a.startswith("--allow")]
    assert [command[i] for i in flags] == ["--allow-address"] * 3, "an address and port, never a range"
    allowed = [command[i + 1] for i in flags]
    shape = re.compile(r"(\$\{OPENASSIST_MACHINE_HOST_IP:-[\d.]+\}):(?:(\d+)|\$\{OPENASSIST_OLLAMA_PORT:-(11434)\})")
    parsed = [shape.fullmatch(a) for a in allowed]
    assert all(parsed), allowed
    ports = sorted(m.group(2) or m.group(3) for m in parsed)
    assert ports == ["11434", "3001", "8766"], "Ollama, the router and a second local server, nothing else"
    assert len({m.group(1) for m in parsed}) == 1, "all on the host's one address"
    conf = yaml.safe_load((ACLS / "smokescreen.yaml").read_text(encoding="utf-8"))
    assert conf["allow_missing_role"] is True
    assert not {"allow_ranges", "allow_addresses", "unsafe_allow_private_ranges"} & set(conf), (
        "the shared file would give both instances the private exception")


def test_the_vaults_proxy_resolves_the_host_on_docker_engine_too():
    """Only the vault's proxy maps `host.docker.internal`, to the same address variable its `--allow-address` lines carry."""
    services = _compose()["services"]
    proxy = services["smokescreen"]
    assert proxy["extra_hosts"] == ["host.docker.internal:${OPENASSIST_MACHINE_HOST_IP:-host-gateway}"]
    allowed = [a for a in proxy["command"] if a.startswith("${")]
    assert allowed and all(a.startswith("${OPENASSIST_MACHINE_HOST_IP:-") for a in allowed)
    holders = sorted(n for n, s in services.items() if any("host.docker.internal" in str(h) for h in s.get("extra_hosts") or ()))
    assert holders == ["smokescreen"], "the agent and the rooms must not resolve the host (journey wall); only the vault's proxy maps it"


def test_each_instance_loads_its_own_callers_acl():
    services = _compose()["services"]
    for proxy, acl in (("smokescreen", "hostd.acl.yaml"), ("smokescreen-edge", "edge.acl.yaml"), ("smokescreen-channels", "channels.acl.yaml")):
        mounted = {c["source"]: c["target"] for c in services[proxy]["configs"]}
        files = {Path(_compose()["configs"][s]["file"]).name: t for s, t in mounted.items()}
        assert files[acl] == "/etc/smokescreen/acl.yaml" and "smokescreen.yaml" in files, proxy


def test_the_image_is_the_pinned_tag_on_scratch_as_a_non_root_uid_and_is_in_the_vendor_list():
    text = (REPO / "deploy" / "smokescreen.Dockerfile").read_text(encoding="utf-8")
    (tag,) = re.findall(r"go get github\.com/stripe/smokescreen@(v\d+\.\d+\.\d+)\s", text)
    assert re.search(r"^FROM scratch$", text, re.M) and re.search(r"^USER 65532:65532$", text, re.M)
    vendor = {v["id"]: v for v in json.loads((REPO / "config" / "vendors.json").read_text())["vendors"]}["smokescreen"]
    assert vendor["verdict"] == "adopted" and vendor["licence"] == "MIT" and vendor["version"].startswith(tag)


# ------------------------------------------- a provider call, through a real CONNECT proxy ----


class _ConnectProxy:
    """Answers CONNECT with 200 and relays to `origin`, recording the target; with `refuse` it answers that status and relays nothing."""

    def __init__(self, origin: tuple[str, int], refuse: int | None = None):
        self.origin, self.refuse, self.targets = origin, refuse, []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = conn.recv(4096)
            if not chunk:
                return conn.close()
            head += chunk
        self.targets.append(head.split(b" ")[1].decode())
        if self.refuse:
            conn.sendall(f"HTTP/1.1 {self.refuse} Refused\r\nContent-Length: 0\r\n\r\n".encode())
            return conn.close()
        upstream = socket.create_connection(self.origin)
        conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        for a, b in ((conn, upstream), (upstream, conn)):
            threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(a, b):
        try:
            while data := a.recv(4096):
                b.sendall(data)
        except OSError:
            pass
        finally:
            b.close()

    def close(self):
        self.sock.close()


def _stop(origin) -> None:
    """Stop the origin; a stuck serve loop fails here instead of hanging in `shutdown()`."""
    stopper = threading.Thread(target=origin.shutdown, daemon=True)
    stopper.start()
    stopper.join(10)
    assert not stopper.is_alive(), "the origin's serve loop is stuck: a client holds its accept thread"
    origin.server_close()


def _origin(tls_dir: Path | None = None):
    """A model server on loopback that records (path, Host), with TLS for `provider.test` when given a directory for its self-signed certificate. Returns (server, seen, cert path)."""
    import datetime
    import ssl
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        timeout = 10    # a client that never finishes a handshake costs its own thread ten seconds

        def setup(self):
            super().setup()
            if tls_dir is not None:
                self.connection.do_handshake()

        def do_GET(self):
            seen.append((self.path, self.headers["Host"]))
            body = json.dumps({"data": [{"id": "m"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            if not isinstance(sys.exc_info()[1], OSError):      # a client that walks away mid-handshake is not news
                super().handle_error(request, client_address)

    server = Server(("127.0.0.1", 0), Handler)
    cert_path = None
    if tls_dir is not None:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID

        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "provider.test")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName("provider.test")]), critical=False)
                .sign(key, hashes.SHA256()))
        cert_path, key_path = tls_dir / "cert.pem", tls_dir / "key.pem"
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_path, key_path)
        # the handshake is the handler thread's, not `accept()`'s: one stalled client would hold every other one
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen, cert_path


@pytest.fixture
def provider():
    """A plain-http model server on loopback, the proxy in front of it, and what the server saw."""
    origin, seen, _ = _origin()
    proxy = _ConnectProxy(origin.server_address)
    yield proxy, seen
    proxy.close()
    _stop(origin)


@pytest.fixture
def tls_provider(tmp_path, monkeypatch):
    """The same over TLS, for `provider.test`; the client trusts the self-signed certificate."""
    origin, seen, cert = _origin(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    proxy = _ConnectProxy(origin.server_address)
    yield proxy, seen
    proxy.close()
    _stop(origin)


# ------------------------------- the forwarder: every provider call a CONNECT, Ollama's included ----


def _through_the_forwarders_client(url: str, within: float = 30.0) -> dict:
    """GET through the client the forwarder sends every provider call with, bounded by `within` seconds."""
    from hostd.routes import forward

    async def get():
        async with forward._client() as client:
            return (await client.get(url)).json()

    return asyncio.run(asyncio.wait_for(get(), within))


def test_the_forwarder_tunnels_every_call_through_the_declared_proxy_plain_http_included(provider, monkeypatch):
    proxy, seen = provider
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{proxy.port}")
    assert _through_the_forwarders_client("http://models.test:11434/v1/models") == {"data": [{"id": "m"}]}
    assert proxy.targets == ["models.test:11434"], "the destination is named in a CONNECT, not in a plain GET"
    assert seen == [("/v1/models", "models.test:11434")]


def test_the_forwarder_reaches_a_tls_provider_through_a_tunnel_and_verifies_the_name_it_asked_for(
        tls_provider, monkeypatch):
    import httpx

    proxy, seen = tls_provider
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{proxy.port}")
    assert _through_the_forwarders_client("https://provider.test/v1/models") == {"data": [{"id": "m"}]}
    assert proxy.targets == ["provider.test:443"] and seen == [("/v1/models", "provider.test")]
    # the certificate is for provider.test; the proxy's own name is not what the call is checked against
    with pytest.raises(httpx.TransportError):
        _through_the_forwarders_client("https://other.test/v1/models")


def test_a_host_no_proxy_names_is_dialled_directly_by_the_forwarder(provider, monkeypatch):
    import httpx

    proxy, seen = provider
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{proxy.port}")
    monkeypatch.setenv("NO_PROXY", "models.test")
    with pytest.raises(httpx.ConnectError):       # models.test does not resolve, and the proxy is not asked
        _through_the_forwarders_client("http://models.test:11434/v1/models")
    assert proxy.targets == [] and seen == []


def test_an_ambient_proxy_variable_is_still_not_a_destination_for_the_forwarder(provider, monkeypatch):
    import httpx

    proxy, _ = provider
    monkeypatch.delenv("OPENASSIST_EGRESS_PROXY", raising=False)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{proxy.port}")
    with pytest.raises(httpx.ConnectError):
        _through_the_forwarders_client("http://models.test:11434/v1/models")
    assert proxy.targets == []


def _talkative_proxy(speak):
    """A proxy that reads the CONNECT and then runs `speak(connection)`. Returns its port and a way to stop it."""
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        try:
            conn, _ = listener.accept()
            conn.settimeout(60)
            head = b""
            while b"\r\n\r\n" not in head:
                if not (chunk := conn.recv(4096)):
                    return
                head += chunk
            speak(conn)
        except OSError:
            pass

    threading.Thread(target=serve, daemon=True).start()
    return listener.getsockname()[1], listener.close


def _drips(conn):
    conn.sendall(b"HTTP/1.1 200 Connection established\r\nX-Slow: ")
    for _ in range(400):                                    # a byte every 0.25 s, for a hundred seconds
        conn.sendall(b"a")
        time.sleep(0.25)


def _pads(conn):
    conn.sendall(b"HTTP/1.1 200 Connection established\r\nX-Pad: " + b"a" * 20_000 + b"\r\n\r\n")


#: A case is held to this many connect deadlines; the drip runs for a hundred, so a deadline re-armed per read fails here.
HELD_TO_DEADLINES = 10


@pytest.mark.parametrize("speak,raised,connect_s", [(_drips, "ConnectTimeout", 1.0), (_pads, "ConnectError", 30.0)])
def test_a_proxy_that_drips_its_answer_or_pads_it_past_the_cap_is_refused_at_once(monkeypatch, speak, raised, connect_s):
    """A drip ends at the deadline (short) and a pad at the head cap (a long deadline, so a timeout firing first raises the wrong error); both are refused at once."""
    import httpx

    from hostd.routes import forward

    port, stop = _talkative_proxy(speak)
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(forward, "CONNECT_TIMEOUT_S", connect_s)
    try:
        with pytest.raises(getattr(httpx, raised)):
            _through_the_forwarders_client("http://models.test:11434/v1/models", within=HELD_TO_DEADLINES * connect_s)
    finally:
        stop()


def test_a_connect_the_proxy_refuses_is_a_proxy_error_before_a_request_is_written(monkeypatch):
    import httpx

    refusing = _ConnectProxy(("127.0.0.1", 9), refuse=403)
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{refusing.port}")
    try:
        with pytest.raises(httpx.ProxyError, match="403"):      # not a read error on a dead tunnel: nothing was sent
            _through_the_forwarders_client("http://unlisted.test/v1/models")
    finally:
        refusing.close()
    assert refusing.targets == ["unlisted.test:80"]


@pytest.fixture
def held_open():
    """Sockets a test leaves open until after the fixtures it asked for after this one are torn down."""
    held: list[socket.socket] = []
    yield held
    for sock in held:
        sock.close()


def test_a_client_that_stalls_a_handshake_blocks_neither_the_next_one_nor_the_origins_shutdown(
        held_open, tls_provider, monkeypatch):
    """A client that sends no ClientHello does not hold the origin's accept loop, so the next client and `shutdown()` go through."""
    proxy, seen = tls_provider
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{proxy.port}")
    held_open.append(socket.create_connection(proxy.origin))        # connects, then says nothing: no ClientHello
    assert _through_the_forwarders_client("https://provider.test/v1/models", within=15) == {"data": [{"id": "m"}]}


@pytest.mark.parametrize("declared", ["smokescreen:4750", "http://smokescreen", "http://smokescreen:badport",
                                      "http://smokescreen:99999", "http://:4750"])
def test_a_declared_proxy_that_is_not_an_http_url_with_a_host_and_a_port_stops_the_forwarder_instead_of_sending_direct(
        monkeypatch, declared):
    from hostd.routes import forward

    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", declared)
    with pytest.raises(ValueError, match="OPENASSIST_EGRESS_PROXY"):
        forward._client()


@pytest.fixture
def hostd(tmp_path, monkeypatch):
    """hostd's own app with the vault holding an Anthropic key and the turn's capability stubbed."""
    from fastapi.testclient import TestClient

    from core.security import vault
    from hostd import server

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    vault.LocalEncryptedStore().put("providers", "anthropic", {"key": "sk-ant-api03-not-a-real-key-ZZZ"})
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (True, "t-12345678", "svc:console"))
    app = TestClient(server.create_app(token="full-token-not-a-real-secret"), raise_server_exceptions=False)
    return lambda method, path, **kw: app.request(method, path, headers={"Authorization": "Bearer a-capability"}, **kw)


def test_the_ollama_route_is_a_connect_to_its_plain_http_endpoint(hostd, provider, monkeypatch):
    proxy, seen = provider
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{proxy.port}")

    answer = hostd("GET", "/v1/openai/ollama-local/models")

    assert answer.status_code == 200 and answer.json() == {"data": [{"id": "m"}]}, answer.text
    assert proxy.targets == ["host.docker.internal:11434"]
    assert seen == [("/v1/models", "host.docker.internal:11434")], "the origin saw a request addressed to it"


def _reservations() -> int:
    from hostd import spend as spend_mod

    conn = spend_mod.connect()
    try:
        return conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0]
    finally:
        conn.close()


BILLED = {"model": "claude-sonnet-5-5", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]}


@pytest.mark.parametrize("declared", ["http://smokescreen:badport", "http://smokescreen:99999", "http://smokescreen"])
def test_a_declared_proxy_with_no_usable_port_is_a_502_before_anything_is_sent_and_nothing_is_left_reserved(
        hostd, monkeypatch, declared):
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", declared)
    answer = hostd("POST", "/v1/anthropic/v1/messages", json=BILLED)
    assert answer.status_code == 502, answer.text
    assert _reservations() == 0, "a call that was never sent held a reservation"


def test_an_httpx_that_moved_its_pool_is_a_502_with_nothing_reserved_and_nothing_sent_unproxied(hostd, monkeypatch):
    import httpx

    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", "http://smokescreen:4750")
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **_: object())    # no `_pool` on it
    answer = hostd("POST", "/v1/anthropic/v1/messages", json=BILLED)
    assert answer.status_code == 502, answer.text
    assert _reservations() == 0


def test_the_anthropic_route_is_a_connect_to_443_and_a_host_the_proxy_refuses_leaves_nothing_reserved(
        hostd, monkeypatch):
    refusing = _ConnectProxy(("127.0.0.1", 9), refuse=403)
    monkeypatch.setenv("OPENASSIST_EGRESS_PROXY", f"http://127.0.0.1:{refusing.port}")
    try:
        answer = hostd("POST", "/v1/anthropic/v1/messages", json=BILLED)
    finally:
        refusing.close()

    assert answer.status_code == 502, answer.text
    assert refusing.targets == ["api.anthropic.com:443"]
    assert _reservations() == 0, "a call that never left held a reservation"
