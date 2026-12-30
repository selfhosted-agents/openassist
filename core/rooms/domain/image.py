"""What an image request may ask for, and the bases a build stands on.

Closed shapes: `oci` by digest (a tag anywhere refuses), or built from a lock (`pypi`, `npm`, `bundled`: first-party
source plus its pins' lock). Packages at one exact version. Every held image is tagged `openassist-image:<key>`,
which is all a list or remove finds.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from core.workload.canonical import sha256_of
from core.workload.egress import problem
from core.rooms.domain.policy import PINNED_IMAGE
from core.workload.spec import Refused

__all__ = ["BASE_LABEL", "Bases", "GateBase", "IMAGE_REPO", "ImageError", "ImageRequest", "KIND_LABEL", "KEY", "LOCK_LABEL", "NpmBase",
           "PypiBase", "parse", "parse_bases", "reference", "request_id"]

#: The repository of every tag the broker puts on an image it pulled or built.
IMAGE_REPO = "openassist-image"
#: What a build is labelled with: its kind, the base it stood on and the sha256 of the lock it was installed from.
KIND_LABEL, BASE_LABEL, LOCK_LABEL = "openassist.image.kind", "openassist.image.base", "openassist.image.lock"
KEY = re.compile(r"[0-9a-f]{64}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_COMPONENT = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
_REPOSITORY = re.compile(rf"{_COMPONENT}(?:/{_COMPONENT})*")
#: A package at one exact version: a request's `ref` and each `extra`. No range, extra, marker or option fits it.
_PIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*==[0-9][A-Za-z0-9.+!_-]*")
#: An npm package at one exact version, the store's form (held equal by a test); no leading hyphen, as it is an `npm` argument.
_NPM_PIN = re.compile(r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*@[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?")
#: A bundled plugin's directory under the product's own `plugins/`: a name, never a path.
_BUNDLED = re.compile(r"[a-z][a-z0-9-]{0,31}")
_FIELDS = ("kind", "ref", "digest", "extra")
MAX_EXTRA = 8


class ImageError(ValueError):
    """The request is not an image request or the bases are not bases. The message names the field and never echoes a value."""


@dataclass(frozen=True)
class ImageRequest:
    kind: str
    ref: str
    digest: str = ""
    extra: tuple[str, ...] = ()

    @property
    def pins(self) -> tuple[str, ...]:
        """What a lock must hold: the package (plus PySocks for pypi, for proxy-ignoring clients); a bundled plugin's pins."""
        return self.extra if self.kind == "bundled" else (self.ref, *self.extra)

    @property
    def id(self) -> str:
        return request_id(self.ref, self.extra)


def reference(key: str) -> str:
    return f"{IMAGE_REPO}:{key}"


def request_id(ref: str, extra: Iterable[str]) -> str:
    """A built image's journal key: the digest of the request and its pins, since its tag is a tree hash."""
    return sha256_of({"ref": ref, "extra": list(extra)})


def parse(raw: object) -> ImageRequest:
    if not isinstance(raw, Mapping):
        raise ImageError("image: not an object")
    unknown = sorted(str(k) for k in raw if k not in _FIELDS)
    kind, ref, digest, extra = raw.get("kind"), raw.get("ref"), raw.get("digest", ""), raw.get("extra", [])
    if unknown or not isinstance(kind, str) or not isinstance(ref, str) or not isinstance(digest, str):
        raise ImageError(f"image: kind and ref are strings, digest is a string, and these are unknown: {unknown}")
    if kind == "oci":
        return _oci(ref, digest, extra)
    if kind == "pypi":
        return _pypi(ref, digest, extra)
    if kind == "npm":
        return _npm(ref, digest, extra)
    if kind == "bundled":
        return _bundled(ref, digest, extra)
    raise ImageError("image.kind: oci, pypi, npm or bundled")


def _oci(ref: str, digest: str, extra: object) -> ImageRequest:
    if extra:
        raise ImageError("image.extra: only a pypi image takes extra pins")
    if not digest:
        raise Refused("digest_required", "an image is pulled by its sha256 digest; a tag names whatever the registry says today")
    if not _DIGEST.fullmatch(digest):
        raise ImageError("image.digest: not sha256: and 64 hex digits")
    if ":" in ref or "@" in ref:
        raise Refused("tag_named", "an image's ref is its repository alone; the digest is the other field")
    if not (_REPOSITORY.fullmatch(ref) and len(ref) <= 255):
        raise ImageError("image.ref: not a lowercase repository name")
    return ImageRequest("oci", ref, digest)


def _pypi(ref: str, digest: str, extra: object) -> ImageRequest:
    pins = extra if isinstance(extra, list) else None
    if digest or pins is None or len(pins) > MAX_EXTRA or not all(isinstance(p, str) and _PIN.fullmatch(p) for p in pins):
        raise ImageError(f"image: a pypi image has no digest and at most {MAX_EXTRA} extra pins, each name==version")
    if not _PIN.fullmatch(ref):
        raise ImageError("image.ref: not name==version")
    return ImageRequest("pypi", ref, "", tuple(pins))


def _bundled(ref: str, digest: str, extra: object) -> ImageRequest:
    pins = extra if isinstance(extra, list) else None
    if digest or not pins or len(pins) > MAX_EXTRA or not all(isinstance(p, str) and _PIN.fullmatch(p) for p in pins):
        raise ImageError(f"image: a bundled image has no digest and one to {MAX_EXTRA} pins of what it depends on, each name==version")
    if not _BUNDLED.fullmatch(ref):
        raise ImageError("image.ref: not the name of a directory of the product's connectors")
    return ImageRequest("bundled", ref, "", tuple(pins))


def _npm(ref: str, digest: str, extra: object) -> ImageRequest:
    if digest or extra != [] or not _NPM_PIN.fullmatch(ref):
        raise ImageError("image: an npm image has no digest and no extra pins, and its ref is name@x.y.z")
    return ImageRequest("npm", ref)


@dataclass(frozen=True)
class PypiBase:
    """The pypi bases: interpreter, build and lock images by digest, and the registry `hosts` (the lock room's only network)."""

    python: str
    build: str
    lock: str
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class NpmBase:
    """The npm bases: build and lock images by digest, and the registry `hosts`."""

    build: str
    lock: str
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class GateBase:
    """`image` is the static busybox the gate volume is filled from, by digest (`roomgate.fill`): a musl one, which runs in an image with no libc."""

    image: str


@dataclass(frozen=True)
class Bases:
    pypi: PypiBase
    npm: NpmBase
    gate: GateBase


def _registry(raw: object, kind: str, keys: set[str]) -> Mapping[str, Any]:
    """What every kind's base holds: its keys exactly, a build and a lock image pinned by digest, and hosts the egress ACL can hold."""
    if not isinstance(raw, Mapping) or set(raw) != keys:
        raise ImageError(f"bases.{kind}: an object of {', '.join(sorted(keys))}")
    if not all(isinstance(raw[key], str) and PINNED_IMAGE.fullmatch(raw[key]) for key in ("build", "lock")):
        raise ImageError(f"bases.{kind}: build and lock are images pinned by sha256 digest")
    hosts = raw["hosts"]
    if not (isinstance(hosts, list) and hosts and all(isinstance(h, str) and problem(h) is None for h in hosts)):
        raise ImageError(f"bases.{kind}.hosts: exact hostnames the egress ACL can hold")
    return raw


def parse_bases(raw: object) -> Bases:
    """`config/plugins/bases.json`, closed: a base without a digest or a host the ACL cannot hold is a broker that will not start."""
    if not isinstance(raw, Mapping) or set(raw) != {"pypi", "npm", "gate"}:
        raise ImageError("bases: an object of pypi, npm and gate")
    gate = raw["gate"]
    if not (isinstance(gate, Mapping) and set(gate) == {"image"} and isinstance(gate["image"], str) and PINNED_IMAGE.fullmatch(gate["image"])):
        raise ImageError("bases.gate: an object of image, pinned by sha256 digest")
    pypi = _registry(raw["pypi"], "pypi", {"python", "build", "lock", "hosts"})
    npm = _registry(raw["npm"], "npm", {"build", "lock", "hosts"})
    if not (isinstance(pypi["python"], str) and re.fullmatch(r"3\.[0-9]{1,2}", pypi["python"])):
        raise ImageError("bases.pypi.python: a 3.x version")
    return Bases(PypiBase(pypi["python"], pypi["build"], pypi["lock"], tuple(sorted(set(pypi["hosts"])))),
                 NpmBase(npm["build"], npm["lock"], tuple(sorted(set(npm["hosts"])))), GateBase(gate["image"]))
