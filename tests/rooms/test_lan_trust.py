"""The LAN exception (`docs/specs/plugins.md`): a pinned certificate is a room's only extra trust, and verification is never switched off."""

from __future__ import annotations

import datetime
import re
from dataclasses import replace
import socket
import ssl
import tempfile
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from core.plugins.domain import block, launch, paste
from core.plugins.domain.registry import ResolveError
from core.plugins.domain.secret import parse_rows
from core.rooms.app.pinned import with_trust
from core.workload import layout, trust
from core.workload.lan import Lan, colon
from core.workload.layout import Delivery
from core.rooms.domain.policy import Policy
from core.workload.spec import Refused, RoomSpecError, parse
from core.rooms.domain.probe import is_probe, probe
from tests.plugins.test_lan_spec import PVE, entry_with, http
from tests.rooms.conftest import GATE_IMAGE, derived, make_broker, start

NODE = "node:24-slim@sha256:" + "2" * 64
REPO = Path(__file__).resolve().parents[2]


def certificate(name: str = "node1.home.arpa") -> tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False).sign(key, hashes.SHA256()))
    return cert, key


def der_of(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.DER)


CERT_A, KEY_A = certificate()
CERT_B, KEY_B = certificate()
PIN_A = trust.fingerprint(der_of(CERT_A))
PINNED = {**PVE, "tls": {"pin": PIN_A}}


def says(der: bytes, code: int = 0, err: str = ""):
    import base64
    return lambda box: (code, base64.b64encode(der) if der else b"", err.encode())


def test_a_plugin_with_a_secret_and_an_http_entry_is_refused_at_every_door():
    plain = http(port=8123)
    with pytest.raises(ValueError, match="holds a secret"):
        block.parse_entry(entry_with(lan=(plain,)))                                  # the block: widgets holds a token
    assert block.parse_entry(entry_with(lan=(plain,), secrets=False)).block.servers[0].lan[0].scheme == "http"
    with pytest.raises(RoomSpecError, match="holds a secret"):
        parse(derived(lan=[plain], secret_names=["widgets-token"]))              # the room spec the ticket is on
    assert parse(derived(lan=[plain])).lan[0].scheme == "http"
    spec = parse(derived(lan=[plain]))
    with pytest.raises(Refused) as refused:                                          # the broker's own say, over a spec handed to it
        Policy().check(type(spec)(**{**spec.__dict__, "secret_names": ("widgets-token",)}))
    assert refused.value.code == "lan_refused"


def test_an_https_entry_may_carry_a_secret():
    assert block.parse_entry(entry_with(lan=(PINNED,))).block.servers[0].lan[0].pin == PIN_A


@pytest.mark.parametrize("tls", [{"pin": "sha256:" + "A" * 64}, {"pin": "sha256:" + "a" * 63}, {"pin": "md5:" + "a" * 32}, {"pin": 7}, {"pin": PIN_A, "also": 1},
                                 {}, "sha256:" + "a" * 64, ["pin"]])
def test_a_pin_is_sha256_and_64_lower_case_hex_and_nothing_else(tls):
    with pytest.raises(ValueError, match=r"lan[.:]"):
        block.parse_entry(entry_with(lan=({**PVE, "tls": tls},)))


def test_a_certificate_is_pinned_on_an_https_entry_alone():
    with pytest.raises(ValueError, match="https entry alone"):
        block.parse_entry(entry_with(lan=({**PVE, "scheme": "http", "tls": {"pin": PIN_A}},), secrets=False))


def test_the_card_prints_the_fingerprint_in_the_pairs_a_host_shows_it_in():
    assert colon(PIN_A) == ":".join(PIN_A[7:][i:i + 2] for i in range(0, 64, 2)) and colon(PIN_A).count(":") == 31


OFF = ["NODE_TLS_REJECT_UNAUTHORIZED", "PYTHONHTTPSVERIFY", "GIT_SSL_NO_VERIFY", "CURL_SSL_NO_VERIFY", "VERIFY_SSL", "SSL_VERIFY", "TLS_INSECURE_SKIP_VERIFY",
       "INSECURE_SKIP_VERIFY", "WIDGETS_INSECURE", "NO_VERIFY", "skip_tls_verify", "HTTPX_VERIFY_SSL", "VERIFY_CERT", "CERT_VERIFY", "SKIP_SSL", "REJECT_UNAUTHORIZED",
       "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "CURL_CA_BUNDLE", "GIT_SSL_CAINFO", "ssl_cert_file",
       # by shape, not by list: what a review found passing, the neighbours of it, and camelCase
       "IGNORE_SSL_ERRORS", "ACCEPT_INVALID_CERTS", "ALLOW_SELF_SIGNED", "DISABLE_TLS", "WIDGETS_IGNORE_TLS_ERRORS", "ALLOW_INVALID_CERT", "TRUST_ALL_CERTS", "NO_SSL",
       "SKIP_CERT_CHECK", "BYPASS_SSL", "TLS_CHECK_HOSTNAME", "CHECK_HOSTNAME", "DISABLE_CERTIFICATE_VERIFICATION", "WIDGETS_CA_FILE", "MYAPP_CA_BUNDLE", "CACERT", "VERIFY_PEER",
       "ssl_verify", "ALLOW_SELF_SIGNED_CERTS", "VERIFY_HOST", "HOST_VERIFY", "NO_CHECK_CERTIFICATE", "skipTLSVerify", "insecureSkipVerify", "ignoreSslErrors",
       "IgnoreCertificateErrors", "allowSelfSigned", "acceptInvalidCerts", "disableTls"]
#: What an ordinary name says, which a switch's shape must not catch (each was refused at install before the shape was narrowed).
HARMLESS = ["WIDGETS_REGION", "WIDGETS_USER", "API_BASE_URL", "LOG_LEVEL", "VERIFY_EMAIL", "TIMEOUT", "NODE_OPTIONS", "SSL_PORT", "TZ", "HOSTNAME", "ALLOWED_HOSTS", "DISABLE_TELEMETRY",
            "DISABLE_CACHE", "NO_COLOR", "NO_PROXY_FOR_NOTHING", "SKIP_LOGIN", "IGNORE_CASE", "ACCEPT_LANGUAGE", "CHECK_INTERVAL", "CERT_EXPIRY_DAYS", "HTTPS_PORT", "ALLOW_WRITES",
            "ALLOW_HTTPS", "NO_HTTPS", "CHECK_HOST", "HOST_CHECK_INTERVAL", "DISABLE_CERTBOT", "TLS_CHECK", "PEER_CHECK_INTERVAL", "CHECK_CERT_EXPIRY", "ALLOW_CERTAIN_TOOLS",
            "SKIP_VERIFICATION", "NO_CACHE", "ALLOW_CACHE", "CAPTCHA_KEY", "CA_REGION", "API_KEY", "SSL_MODE", "TLS_ENABLED", "ALLOW_ORIGIN", "allowHttps", "checkHost", "apiKey", "hostName"]
#: Launch arguments that name a trust store or turn verification off, and ones that are only arguments.
FLAGS = ["--insecure", "-insecure", "--no-verify", "--no-check-certificate", "--ignore-certificate-errors", "--tls-skip-verify", "--skip-ssl-verification", "--cacert=/x.pem",
         "--ca-file", "--allow-self-signed", "--disable-tls", "--ssl-no-verify", "--insecure=true", "--NO_VERIFY", "--ignore-ssl-errors=1", "--trust-all-certs", "-k",
         "--verify=false", "--ssl-verify=0", "--verify=off", "--skipTLSVerify", "--insecureSkipVerify", "--check-hostname"]
PLAIN_ARGUMENTS = ["--stdio", "--port=8080", "--log-level", "debug", "--verbose", "--no-color", "--read-only", "--hostname=host1", "--host", "/data/verify.json", "https://api.example.org/ca",
                   "-v", "--allow-writes", "--check", "--region=eu", "--check-host", "--no-https", "--allow-ca", "--allow-write", "--verify", "--verify=true", "--verify=yes", "-j",
                   "--host-check-interval=30", "--disable-certbot", "--tls-check", "--allow-https"]


@pytest.mark.parametrize("name", OFF)
def test_a_trust_store_or_a_verification_switch_is_refused_wherever_a_spec_names_a_variable(name):
    for door in (lambda: launch.parse({"mcpServers": {"widgets": {"command": "widgets-mcp", "env": {name: "0"}}}}),
                 lambda: parse_rows([{"name": "widgets-token", "kind": "token", "var": name}]),
                 lambda: parse(derived(env={name: "0"})),
                 lambda: layout.Place.from_dict({"name": "widgets-token", "kind": "token", "var": name})):
        with pytest.raises(ValueError, match="TLS|trust|proxy or"):
            door()


@pytest.mark.parametrize("flag", FLAGS)
def test_a_launch_flag_that_names_a_trust_store_or_turns_verification_off_is_refused_in_the_launch_and_in_a_plugins_room(flag):
    with pytest.raises(ValueError, match="flag that names a TLS trust store"):
        launch.parse({"mcpServers": {"widgets": {"command": "widgets-mcp", "args": ["--stdio", flag]}}})
    with pytest.raises(RoomSpecError, match="flag that names a TLS trust store"):
        parse(derived(command=["widgets-mcp", "--stdio", flag]))


@pytest.mark.parametrize("flag", ["--insecure", "-k"])
def test_a_pasted_image_line_whose_command_starts_with_a_flag_is_refused_at_paste_in_the_launch_and_in_its_room(flag):
    """An image runs its entrypoint on the whole command, so word 0 is a flag to the server too."""
    with pytest.raises(ResolveError, match="TLS trust store"):
        paste.pasted(f"docker run -i --rm mcp/fetch@sha256:{'a' * 64} {flag}")
    with pytest.raises(ValueError, match="flag that names a TLS trust store"):
        launch.parse({"mcpServers": {"widgets": {"command": flag}}})
    with pytest.raises(RoomSpecError, match="flag that names a TLS trust store"):
        parse(derived(command=[flag]))


@pytest.mark.parametrize("argument", PLAIN_ARGUMENTS)
def test_an_ordinary_argument_is_still_an_argument(argument):
    assert launch.parse({"mcpServers": {"widgets": {"command": "widgets-mcp", "args": [argument]}}})[0].args == (argument,)
    assert parse(derived(command=["widgets-mcp", argument])).command == ("widgets-mcp", argument)


def test_a_room_of_the_brokers_own_may_carry_the_flags_its_constant_commands_have():
    assert parse({"command": ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"]}).command[-1] == "--no-fund"


@pytest.mark.parametrize("name", HARMLESS)
def test_an_ordinary_variable_is_still_a_variable(name):
    assert launch.parse({"mcpServers": {"widgets": {"command": "widgets-mcp", "env": {name: "x"}}}})[0].env == ((name, "x"),)
    assert parse(derived(env={name: "x"})).env == {name: "x"}


def test_the_probe_is_the_one_place_the_product_turns_verification_off():
    says_it = sorted(str(p.relative_to(REPO)) for p in (REPO / "core").rglob("*.py") if re.search(r"rejectUnauthorized|REJECT_UNAUTHORIZED", p.read_text(encoding="utf-8")))
    assert says_it == ["core/rooms/domain/probe.py", "core/workload/trust.py"], says_it       # trust.py names it only to refuse it
    assert "rejectUnauthorized: false" in probe(NODE, Lan.from_dict(PINNED)).command[2]


def test_the_probe_is_the_one_room_of_the_brokers_own_that_may_reach_a_lan_host():
    entry = Lan.from_dict(PINNED)
    one_shot = probe(NODE, entry)
    assert is_probe(one_shot, NODE) and one_shot.hosts == () and one_shot.secret_names == () and one_shot.mounts == () and one_shot.plugin == ""
    Policy(cert_image=NODE).check_own(one_shot)
    for why, spec in {"another image": probe(GATE_IMAGE, entry), "another command": type(one_shot)(**{**one_shot.__dict__, "command": ("sh", "-c", "id")}),
                      "two entries": type(one_shot)(**{**one_shot.__dict__, "lan": (entry, Lan.from_dict({**PVE, "host": "node2.home.arpa"}))}),
                      "an extra host": type(one_shot)(**{**one_shot.__dict__, "hosts": ("example.org",)})}.items():
        with pytest.raises(Refused, match="own|lan"):
            Policy(cert_image=NODE).check_own(spec)
    with pytest.raises(Refused):
        Policy().check_own(one_shot)                                  # a broker with no Node image pinned has no probe


def started(broker, fake_docker, der: bytes, **change):
    fake_docker.run = says(der)
    return start(broker, lan=[PINNED], **change)


@pytest.fixture
def broker(fake_docker, journal, clock, vault, fake_bridge, fake_plugins):
    return make_broker(fake_docker, journal, clock, Policy(gate_image=GATE_IMAGE, cert_image=NODE), vault, bridge=fake_bridge, plugins=fake_plugins,
                       cert_image=NODE)


def test_the_room_starts_only_on_the_pinned_certificate_and_trusts_that_one_alone(broker, fake_docker):
    room = started(broker, fake_docker, der_of(CERT_A))
    assert len([e for e in fake_docker.events if e.startswith("container.create") and not e.endswith("-proxy")]) == 2, "the probe, then the connector's room"
    box = fake_docker.live[f"oa-room-{room}"]
    env = box.kwargs["environment"]
    assert env["SSL_CERT_FILE"] == env["NODE_EXTRA_CA_CERTS"] == trust.CA_PATH
    sent = [data for path, data in box.uploads]
    assert sent, "the certificate is uploaded to the room's secrets tmpfs"
    import io
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(sent[-1])) as tar:
        files = {m.name: tar.extractfile(m).read().decode() for m in tar.getmembers() if m.isfile()}
        modes = {m.name: m.mode for m in tar.getmembers() if m.isfile()}
    mounted = files[Path(trust.CA_PATH).name]
    assert mounted == trust.pem(der_of(CERT_A)) and mounted.count("BEGIN CERTIFICATE") == 1, "the one pinned certificate, as the only extra trust"
    assert modes[Path(trust.CA_PATH).name] == 0o400
    assert trust.pem(der_of(CERT_B)) not in files.values()


def test_a_host_that_presents_a_different_certificate_refuses_the_start_and_leaves_no_plugin_room(broker, fake_docker, journal):
    with pytest.raises(Refused) as refused:
        started(broker, fake_docker, der_of(CERT_B))
    assert refused.value.code == "lan_certificate_changed"
    assert "node1.home.arpa" in str(refused.value) and colon(PIN_A) in str(refused.value) and "update the connector" in str(refused.value)
    made = [e for e in fake_docker.events if e.startswith("container.create") and not e.endswith("-proxy")]
    assert len(made) == 1, f"only the probe was made, no connector room: {made}"
    assert fake_docker.live == {}, "the probe, its proxy and its network are removed"
    assert journal.live() == []


@pytest.mark.parametrize("ran, says_so", [((1, b"", b"ECONNREFUSED"), "ECONNREFUSED"), ((2, b"", b"proxy 407"), "proxy 407"), ((0, b"", b""), "presented no certificate"),
                                          ((0, b"%%% not base64", b""), "presented no certificate"), ((0, b"QUJD" * 30000, b""), "presented no certificate"),
                                          ((1, b"QUJD", b"timeout"), "timeout")])
def test_a_host_that_cannot_be_read_refuses_the_start_with_a_sentence(broker, fake_docker, ran, says_so):
    fake_docker.run = lambda box: ran
    with pytest.raises(Refused) as refused:
        start(broker, lan=[PINNED])
    assert refused.value.code == "lan_unreachable" and "node1.home.arpa" in str(refused.value) and says_so in str(refused.value) and fake_docker.live == {}


def test_a_broker_with_no_node_image_cannot_read_a_certificate_and_does_not_start_the_room(fake_docker, journal, clock, vault, fake_bridge, fake_plugins):
    bare = make_broker(fake_docker, journal, clock, Policy(gate_image=GATE_IMAGE), vault, bridge=fake_bridge, plugins=fake_plugins)
    with pytest.raises(Refused) as refused:
        start(bare, lan=[PINNED])
    assert refused.value.code == "lan_no_probe" and fake_docker.events == []


def test_the_probe_is_made_in_a_proxy_that_allows_the_entry_and_nowhere_else(broker, fake_docker):
    started(broker, fake_docker, der_of(CERT_A))
    probes = [box for box in fake_docker.created if box.kwargs.get("image") == NODE]
    assert len(probes) == 1 and probes[0].kwargs["command"][:2] == ["node", "-e"] and probes[0].kwargs["command"][3:] == ["node1.home.arpa", "8006"]
    proxies = [box for box in fake_docker.created if box.name.endswith("-proxy")]
    assert len(proxies) == 2 and all(box.kwargs["extra_hosts"] == {"node1.home.arpa": "10.123.0.10"} for box in proxies)
    assert not probes[0].kwargs.get("mounts")


def test_a_room_with_no_pinned_entry_runs_no_probe(broker, fake_docker):
    fake_docker.run = lambda box: (_ for _ in ()).throw(AssertionError("a probe ran"))
    room = start(broker, lan=[http()])
    assert all(box.kwargs["image"] != NODE for box in fake_docker.created)
    assert "SSL_CERT_FILE" not in fake_docker.live[f"oa-room-{room}"].kwargs["environment"]


def test_with_trust_adds_nothing_to_a_room_with_no_pin():
    spec = parse(derived(lan=[http()]))
    delivery = Delivery()
    assert with_trust(lambda *_: (_ for _ in ()).throw(AssertionError), NODE, spec, delivery) is delivery


def test_an_https_entry_with_no_pin_refuses_the_start_whatever_made_it(broker, fake_docker):
    """Parse refuses it (`test_lan_spec.py`); an entry built in-process still meets the start's own gate, before any probe or room."""
    unpinned = Lan("node1.home.arpa", "10.123.0.10", 8006, "https")
    spec = replace(parse(derived()), lan=(unpinned,))
    with pytest.raises(Refused) as refused:
        with_trust(lambda *_: (_ for _ in ()).throw(AssertionError("a probe ran")), NODE, spec, Delivery())
    assert refused.value.code == "lan_unpinned" and "node1.home.arpa" in str(refused.value)
    with pytest.raises(Refused) as policy:
        Policy().check(spec)
    assert policy.value.code == "lan_refused"
    with pytest.raises(RoomSpecError, match=r"lan\.tls"):
        start(broker, lan=[{k: v for k, v in PVE.items() if k != "tls"}])
    assert fake_docker.events == []


def serve(cert: x509.Certificate, key: ec.EllipticCurvePrivateKey):
    """A TLS server on localhost that presents `cert` and answers one line, until closed."""
    with tempfile.NamedTemporaryFile("wb", suffix=".pem", delete=False) as pair:
        pair.write(cert.public_bytes(serialization.Encoding.PEM))
        pair.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pair.name)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)

    def run():
        while True:
            try:
                conn, _ = sock.accept()
                with context.wrap_socket(conn, server_side=True) as tls:
                    tls.sendall(b"hello\n")
            except (OSError, ssl.SSLError):
                if sock.fileno() == -1:
                    return
    threading.Thread(target=run, daemon=True).start()
    return sock


def reach(sock: socket.socket, trusted_pem: str, name: str = "node1.home.arpa") -> bytes:
    """What a client that trusts exactly `trusted_pem` (as `SSL_CERT_FILE` makes OpenSSL's default store) reads from the server."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.verify_mode, context.check_hostname = ssl.CERT_REQUIRED, True
    context.load_verify_locations(cadata=trusted_pem)
    with socket.create_connection(sock.getsockname(), timeout=5) as raw, context.wrap_socket(raw, server_hostname=name) as tls:
        return tls.recv(16)


def test_the_file_the_room_is_given_verifies_the_pinned_host_and_fails_a_different_certificate_for_it():
    ours, theirs = serve(CERT_A, KEY_A), serve(CERT_B, KEY_B)
    try:
        mounted = trust.pem(der_of(CERT_A))
        assert reach(ours, mounted) == b"hello\n"
        with pytest.raises(ssl.SSLCertVerificationError):
            reach(theirs, mounted)                                  # the same name, another certificate: the connection fails, verification on
        with pytest.raises(ssl.SSLCertVerificationError):
            reach(ours, trust.pem(der_of(CERT_B)))                  # and the other way round
        with pytest.raises(ssl.SSLCertVerificationError, match="Hostname mismatch|hostname"):
            reach(ours, mounted, name="node2.home.arpa")             # a pinned certificate is for its name: another host's name does not verify against it
    finally:
        ours.close()
        theirs.close()


def test_the_pem_the_broker_writes_is_the_certificate_it_read():
    loaded = x509.load_pem_x509_certificate(trust.pem(der_of(CERT_A)).encode())
    assert der_of(loaded) == der_of(CERT_A) and trust.fingerprint(der_of(loaded)) == PIN_A
