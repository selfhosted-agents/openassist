"""The certificate a room trusts for each pinned host of the owner's own network (HL0, D8; `domain/trust.py` says why).

An entry that names a CA (`tls.ca`) needs no read: the room is given that CA as its trust and the client verifies the host's chain to it, unless it is the example CA the list ships in place of the owner's, which refuses the start. At every start, for each `lan` entry that pins one, a one-shot room of the broker's own (`domain/probe.py`, made in a proxy that allows that entry) reads
what the host presents. If its sha256 is the pin the room is given that certificate as a file and as the trust variables, and no other; if it is not,
or the host cannot be reached, the start is refused with a sentence the plugin's page shows. A refusal is the owner's cue to pin the new certificate
with a new card, never an edit.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Callable
from dataclasses import replace

from core.workload import trust
from core.workload.lan import Lan, colon
from core.workload.layout import Delivery, File
from core.workload.spec import Refused, RoomSpec
from core.rooms.domain.probe import PROBE_TIMEOUT_S, probe
from core.rooms.domain.record import Ran
from core.rooms.ports import EngineError

__all__ = ["with_trust"]

#: A leaf certificate is a few kilobytes; a reply past this is not one.
MAX_DER = 64 * 1024


def _presented(run_once: Callable[[RoomSpec, float, int], Ran], image: str, entry: Lan) -> bytes:
    """The DER of what `entry`'s host presents, or `Refused` saying why it could not be read."""
    try:
        ran = run_once(probe(image, entry), PROBE_TIMEOUT_S, (MAX_DER + 2) // 3 * 4 + 1)
    except EngineError:
        raise Refused("lan_unreachable", f"{entry.host} could not be asked for its certificate, so the room did not start: the container engine did not run the check") from None
    last = (ran.stderr.decode("utf-8", "replace").strip().splitlines() or ["no output"])[-1]
    if ran.exit_code != 0:
        raise Refused("lan_unreachable", f"{entry.line} could not be asked for its certificate ({re.sub(r'[^A-Za-z0-9 ._-]', '', last)[:60]}), so the room did not start")
    try:
        der = base64.b64decode(ran.stdout, validate=True)
    except (binascii.Error, ValueError):
        der = b""
    if not der or len(der) > MAX_DER:
        raise Refused("lan_unreachable", f"{entry.host} presented no certificate, so the room did not start")
    return der


def with_trust(run_once: Callable[[RoomSpec, float, int], Ran], cert_image: str, spec: RoomSpec, delivery: Delivery) -> Delivery:
    """`delivery` with the pinned certificate of each pinned entry of `spec` as the room's one trust file and the variables that name it; unchanged for a
    room with no pinned entry. `Refused` when the broker has no Node image to read with, a host cannot be read, or one presents another certificate."""
    if unpinned := [entry for entry in spec.lan if entry.scheme == "https" and not (entry.pin or entry.ca)]:    # parse refuses it; the start is the last gate
        raise Refused("lan_unpinned", f"{unpinned[0].host} is spoken to over https with no pinned certificate, so the room did not start: a certificate that changes is a new tap")
    if example := [entry for entry in spec.lan if entry.example_ca]:
        raise Refused("lan_unpinned", f"{example[0].host} still holds the example CA the list ships, which no host's certificate chains to, so the room did not start: "
                                      "give the CA that issued its certificate in your lab file, and update the connector")
    pinned = [entry for entry in spec.lan if entry.pin]
    authorities = [entry.ca for entry in spec.lan if entry.ca]
    if not pinned and not authorities:
        return delivery
    if pinned and not cert_image:
        raise Refused("lan_no_probe", "this broker has no pinned Node image to read a pinned host's certificate with, so the room did not start")
    certificates = list(dict.fromkeys(authorities))        # a CA is trusted as the card named it: the client checks the chain, and no host is asked for its leaf
    for entry in pinned:
        der = _presented(run_once, cert_image, entry)
        if trust.fingerprint(der) != entry.pin:
            raise Refused("lan_certificate_changed",
                          f"{entry.host} presented a certificate that is not the one the card pinned ({colon(entry.pin)}). "
                          "Nothing was changed; if you replaced it, update the connector to pin the new one.")
        certificates.append(trust.pem(der))
    return replace(delivery, files=(*delivery.files, File(trust.CA_PATH, "".join(certificates))), env=(*delivery.env, *trust.env()))
