"""A host on the owner's own network that one room may reach (`docs/specs/plugins.md`, "The LAN exception").

An entry is `{host, address, port, scheme}` and, for `https`, the `tls` it must carry, either `pin` (the sha256 of the one leaf certificate the host presents) or `ca`
(the PEM of the one CA that issued it, for a host whose certificate is renewed too often to pin, as Caddy's internal ones are): one exact name, one exact address and one
port, no range and no wildcard. `http` carries no pin, and is refused for a plugin that holds a secret (so such a plugin's every entry is `https` and pinned). `ssh` carries no
pin either and is allowed with a secret: an SSH key never crosses the wire, and the plugin checks the host's own key against the keys it was given. Nothing enforces that the port speaks SSH, so the
scheme is a label the proxy cannot check: it is held to port 22, and `parse_list` takes it only from a caller that names the checked list's own entry (`ssh=True`), never from a package block. It exists only on a spec the owner tapped and only in that room's own proxy (`egress.py` renders it); every other refusal of a private
name or address (`egress.problem`, the sentinel's and the edge's dial check) stays as it was. The address is a rule on the address, not on the name:
only the three private classes a home network is made of, never loopback, link-local, multicast, the unspecified or a Docker address.
"""

from __future__ import annotations

import ipaddress
import re
import ssl
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.workload import egress
from core.util.fingerprint import sha256_hex

__all__ = ["DOCKER_RANGES", "EXAMPLE_CA_PIN", "HOMELAB", "MAX_LAN", "PIN", "ROOM_POOL", "SCHEMES", "SSH_PORT", "Lan", "ca_fingerprint", "colon", "docker_problem", "is_example_ca", "pack", "parse_list", "room_subnet"]

MAX_LAN = 8
#: The one port an `ssh` entry may name: the proxy grants a raw CONNECT to `address:port` whatever the scheme says, so an `ssh` row on another port would be an unpinned, plaintext path.
SSH_PORT = 22
SCHEMES = ("http", "https", "ssh")
#: `sha256:` and the 64 hex digits of the leaf certificate's DER.
PIN = r"sha256:[0-9a-f]{64}"
#: One PEM certificate, and no other text: a CA the entry names is that block alone (`ca_pin` is its hash).
_CA = re.compile(r"-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]{16,6000}\n-----END CERTIFICATE-----\n?")
#: What a home network is made of: RFC 1918, the unique-local IPv6 range, and the shared address space a mesh VPN hands out (Tailscale).
_ALLOWED = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "100.64.0.0/10"))
#: Where a Docker engine's own addresses are by default: the default bridge (its gateway is the engine's host) and Docker Desktop's VM, whose
#: `192.168.65.254` is `host.docker.internal`. The engine's real subnets are asked at the start (`docker_problem`).
DOCKER_RANGES = tuple(ipaddress.ip_network(net) for net in ("172.17.0.0/16", "192.168.65.0/24"))
#: The sha256 of the example CA that each CA row of the checked list (Proxmox, Ledger) and `config/lab.example.json` ship until the owner's lab file names the CA that issued their host's certificate.
#: No host's certificate chains to it: a row that still holds it needs setup (`core/lab.py`) and a room that holds it does not start (`core/rooms/app/pinned.py`).
EXAMPLE_CA_PIN = "sha256:3e179382eba608bdfe7e5c08d65ae01a96cf95e1093116ba6a218c61bf44749f"
_PIN = re.compile(PIN)
_KEYS = ("host", "address", "port", "scheme")


def ca_fingerprint(pem: str) -> str:
    """`sha256:<hex>` of a PEM certificate's DER: what a card shows and an owner can compare with the CA's own fingerprint. `ValueError` for text that is no PEM certificate."""
    return "sha256:" + sha256_hex(ssl.PEM_cert_to_DER_cert(pem.strip()))


def is_example_ca(pem: object) -> bool:
    """Whether `pem` is the example CA: by its certificate and not by how the PEM is spelled (wrapped at another width, CRLF, space around it). The one rule for the lab file, a room's start and `pins`."""
    if not isinstance(pem, str):
        return False
    try:
        return ca_fingerprint(pem) == EXAMPLE_CA_PIN
    except ValueError:
        return False


@dataclass(frozen=True)
class Lan:
    host: str
    address: str
    port: int
    scheme: str
    #: `sha256:<hex>` of the leaf certificate this host must present, or the PEM of the CA that must have issued it: every `https` entry has one of the two, and no other.
    pin: str = ""
    ca: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"host": self.host, "address": self.address, "port": self.port, "scheme": self.scheme,
                **({"tls": {"pin": self.pin}} if self.pin else {"tls": {"ca": self.ca}} if self.ca else {})}

    @property
    def ca_pin(self) -> str:
        """`sha256:<hex>` of the CA's certificate as DER, which a card shows and an owner can compare with the CA's own fingerprint."""
        return ca_fingerprint(self.ca)

    @property
    def example_ca(self) -> bool:
        """Whether the row's CA is the example one the list ships in place of the owner's: it trusts nothing, so the row is not set up."""
        return is_example_ca(self.ca)

    @classmethod
    def from_dict(cls, raw: object) -> Lan:
        if not isinstance(raw, Mapping) or not set(_KEYS) <= set(raw) or set(raw) - {*_KEYS, "tls"}:
            raise ValueError("lan: each entry is an object of host, address, port and scheme, and tls if it pins a certificate")
        host, address, port, scheme = _host(raw["host"]), _address(raw["address"]), _port(raw["port"]), _scheme(raw["scheme"])
        pin, ca = _tls(raw.get("tls"), scheme)
        if scheme == "ssh" and port != SSH_PORT:
            raise ValueError(f"lan.port: an ssh entry is port {SSH_PORT}, the one port the proxy cannot tell from any other service")
        if scheme == "https" and not (pin or ca):
            raise ValueError("lan.tls: an https entry pins the sha256 of its host's certificate (tls.pin) or names the CA that issued it (tls.ca): a certificate that changes is a new tap, "
                             "which an entry with neither cannot honour, and the start's read of the certificate is also what proves the port speaks TLS at all")
        return cls(host, address, port, scheme, pin, ca)

    @property
    def line(self) -> str:
        """The entry as a card and a log say it: the name, the address it is pinned to and how it is spoken to."""
        return f"{self.host} at {self.proxy_address} ({self.scheme})"

    @property
    def proxy_address(self) -> str:
        """`address:port` as smokescreen's `allow_addresses` reads it: an IPv6 address is bracketed."""
        return f"[{self.address}]:{self.port}" if ":" in self.address else f"{self.address}:{self.port}"


def _host(raw: object) -> str:
    """The name rule of `egress.problem` with the private-name rule lifted for this one exact host (D5): the grammar, no address literal and no
    number for a last label stay. `localhost` is the one name that stays refused, since it means this machine."""
    if not isinstance(raw, str):
        raise ValueError("lan.host: not a string")
    if found := egress.problem(raw, names=False):
        raise ValueError(f"lan.host: {found[1]}")
    if raw == "localhost" or raw.endswith(".localhost"):
        raise ValueError("lan.host: localhost is this machine, not a host of the owner's network")
    return raw


def _address(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError("lan.address: not a string")
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        raise ValueError("lan.address: one IP address, not a range, a name or a wildcard") from None
    if str(ip) != raw:
        raise ValueError(f"lan.address: written as {ip}, its one spelling")
    if why := _refusal(ip, raw):
        raise ValueError(f"lan.address: {why}")
    return raw


def _refusal(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, raw: str) -> str | None:
    """Why `ip` is no host of a home network, in the first of the reasons that applies; None when it is one."""
    if ip.is_unspecified:
        return "the unspecified address, which means this machine"
    if ip.is_loopback:
        return "a loopback address, which is this machine"
    if ip.is_multicast:
        return "a multicast address, which is not one host"
    if ip.is_link_local:
        return "a link-local address, where a cloud's metadata service lives"
    if isinstance(ip, ipaddress.IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo):
        return "an IPv4 address in IPv6 dress; write the IPv4 address"
    if raw == "255.255.255.255":
        return "the broadcast address"
    if any(ip in net for net in DOCKER_RANGES):
        return "an address of the machine that runs Docker"
    if not any(ip in net for net in _ALLOWED):
        return "not a private address: a home network is 10/8, 172.16/12, 192.168/16, fc00::/7 or 100.64/10"
    return None


def _port(raw: object) -> int:
    if type(raw) is not int or not 1 <= raw <= 65535:
        raise ValueError("lan.port: a port number, 1 to 65535")
    return raw


def _scheme(raw: object) -> str:
    if raw not in SCHEMES:
        raise ValueError(f"lan.scheme: one of {', '.join(SCHEMES)}")
    return str(raw)


def _tls(raw: object, scheme: object) -> tuple[str, str]:
    """`(pin, ca)`: at most one is set."""
    if raw is None:
        return "", ""
    if scheme != "https":
        raise ValueError("lan.tls: a certificate is pinned on an https entry alone")
    if not isinstance(raw, Mapping) or len(raw) != 1 or set(raw) - {"pin", "ca"} or not isinstance(next(iter(raw.values())), str):
        raise ValueError("lan.tls: an object of one key, pin (written sha256: and 64 hex digits) or ca (one PEM certificate)")
    if "pin" in raw:
        if not _PIN.fullmatch(raw["pin"]):
            raise ValueError("lan.tls: an object of one key, pin (written sha256: and 64 hex digits) or ca (one PEM certificate)")
        return raw["pin"], ""
    ca = raw["ca"].strip() + "\n"
    try:
        der = ssl.PEM_cert_to_DER_cert(ca) if _CA.fullmatch(ca) else b""
    except ValueError:
        der = b""
    if not der or len(der) > 4096 or der[0] != 0x30:
        raise ValueError("lan.tls.ca: one PEM certificate, and nothing else")
    return "", ca


def parse_list(raw: object, *, hosts: tuple[str, ...] = (), secrets: bool = False, ssh: bool = False) -> tuple[Lan, ...]:
    """The entries of a spec's `lan`, sorted by host. An `https` entry is pinned (`Lan.from_dict`), a name is listed once (the proxy maps it to one address), is not also one of `hosts`
    (which the name rule stays on), and an entry that speaks `http` is refused for a plugin that holds a secret (D7): the secret would cross the network in clear. An `ssh` entry is
    refused unless `ssh` is true, which only a reader of the checked list's own entry, or of a spec sealed from one, says."""
    if not isinstance(raw, list):
        raise ValueError("lan: not a list")
    if len(raw) > MAX_LAN:
        raise ValueError(f"lan: at most {MAX_LAN} entries")
    found = tuple(sorted((Lan.from_dict(entry) for entry in raw), key=lambda entry: entry.host))
    names = [entry.host for entry in found]
    if len(set(names)) != len(names):
        raise ValueError("lan: a host is listed once, with the one address it is pinned to")
    if clash := sorted(set(names) & set(hosts)):
        raise ValueError(f"lan: {clash[0]} is also in hosts, which keeps the name rule; list it in one place")
    if not ssh and (shell := [entry for entry in found if entry.scheme == "ssh"]):
        raise ValueError(f"lan.scheme: {shell[0].host} is spoken to over ssh, which only the checked list's own entries may do")
    if secrets and (clear := [entry for entry in found if entry.scheme == "http"]):
        raise ValueError(f"lan: {clear[0].host} is spoken to over http, and this connector holds a secret that would cross your network in clear")
    return found


def colon(pin: str) -> str:
    """`sha256:abcd...` as the colon-separated pairs a certificate's fingerprint is read in."""
    digits = pin.removeprefix("sha256:")
    return ":".join(digits[i:i + 2] for i in range(0, len(digits), 2))


def docker_problem(entry: Lan, networks: Sequence[tuple[str, str]]) -> str | None:
    """Why `entry`'s address is an address of the engine's own, given its networks as `(name, subnet)`: any of them, the default bridge
    among them, is where its host's gateway and its other containers are. The sentence names the network, so the owner can find it."""
    ip = ipaddress.ip_address(entry.address)
    for name, subnet in networks:
        try:
            if ip in ipaddress.ip_network(subnet, strict=False):
                return f"{entry.address} is inside {subnet}, the container engine's network {name}, where its host and its other containers are"
        except ValueError:
            continue
    return None


#: Where a LAN room's network is addressed from, a /28 at a time (the room, its proxy and the gateway). A slot that holds an entry's address or overlaps a network the engine has is
#: skipped (`room_subnet`), so the proxy's connected route for its room's network never covers the owner's network.
ROOM_POOL = ipaddress.IPv4Network("10.250.0.0/16")
_SLOT_PREFIX = 28


def room_subnet(room: str, networks: Iterable[str], entries: Iterable[Lan]) -> str | None:
    """The subnet for the network of `room`, which reaches `entries`: the first /28 of `ROOM_POOL`, from the slot the room's id names (two rooms starting at once do not
    ask for one), that holds no entry's address and overlaps none of the engine's `networks`. None when the pool has no such slot."""
    taken: list[ipaddress.IPv4Network] = []
    for subnet in networks:
        try:
            taken.append(ipaddress.IPv4Network(subnet, strict=False))
        except ValueError:                  # not an address: an IPv6 pool overlaps no IPv4 slot
            continue
    kept = [ipaddress.ip_address(entry.address) for entry in entries]
    slots = list(ROOM_POOL.subnets(new_prefix=_SLOT_PREFIX))
    first = int(sha256_hex(room), 16) % len(slots)
    for step in range(len(slots)):
        slot = slots[(first + step) % len(slots)]
        if not any(slot.overlaps(other) for other in taken) and not any(address in slot for address in kept):
            return str(slot)
    return None


#: The optional pack of the checked catalog whose entries reach hosts of the owner's own network (`config/plugins/checked/README.md`).
HOMELAB = "homelab"


def pack(entry: object) -> str | None:
    """The optional pack a checked entry as written belongs to: `HOMELAB` when a server of it reaches a host of the owner's own network (`lan`), which
    works only where that service runs; None for one anyone can run, and for a shape this cannot read (its parser refuses that)."""
    block = entry.get("block") if isinstance(entry, dict) else None
    servers = block.get("servers") if isinstance(block, dict) else None
    if not isinstance(servers, dict):
        return None
    return HOMELAB if any(isinstance(server, dict) and server.get("lan") for server in servers.values()) else None
