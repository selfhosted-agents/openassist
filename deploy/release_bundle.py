#!/usr/bin/env python3
"""The release pipeline's library and command line: what `.github/workflows/release.yml` and `tools/release.py` share.

A release is three things (docs/maintainers/releasing.md): one GHCR image per Dockerfile the compose file builds, a
bundle (`openassist-X.Y.Z.tar.gz`) of what an install needs to run them, and `install.sh` with the version baked in.
This file makes the second and third and holds the rules the other two lean on. Standard library only, Python 3.9
syntax: the workflow runs it on a bare runner and the maintainer runs it on whatever `python3` the Mac has.

  check VERSION [--dry-run]     the version is SemVer (`X.Y.Z` or `X.Y.Z-rc.N`) and CHANGELOG.md has its section
  notes VERSION [--unreleased]  that section's text, which is the release's notes
  tags --registry R --image N VERSION
                                the tags one image gets: `X.Y.Z`, `X.Y`, and `latest` unless this is a pre-release
  bundle --version V --registry R --digests DIR --out DIR [--unreleased]
                                (`--unreleased`: a rehearsal, notes from `[Unreleased]`, however little it holds)
                                `docker-compose.yml` with every built service pinned by the digests in DIR
                                (`digest-<image>.txt`, one `sha256:<hex>` each), the tarball, `install.sh` with V baked in,
                                `SHA256SUMS` and `RELEASE_NOTES.md`, in DIR/out

THE BUNDLE IS BYTE-FOR-BYTE REPEATABLE (sorted members, no clock, no owner, the gzip header without a name or a time), so a
second run on the same commit and digests gives the same SHA256SUMS: a mismatch is a change, never noise.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import re
import sys
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

#: The project's public home (`deploy/no-identity.py` `PUBLIC_HOME`): where releases and images live.
OWNER = "selfhosted-agents"
REPO_URL = f"https://github.com/{OWNER}/openassist"
REGISTRY = f"ghcr.io/{OWNER}"

#: `X.Y.Z` or `X.Y.Z-rc.N`, no leading zeros, no build metadata: the two shapes docs/maintainers/releasing.md allows.
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-rc\.([1-9][0-9]*))?$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

#: The line in `install.sh` the bake replaces: empty in the repository, the release's version in the asset.
BAKED_LINE = 'RELEASE_VERSION=""'

#: What an install runs from, besides `docker-compose.yml` (generated) and `install.sh` (baked): every path is named for what reads it.
#:  deploy/mint-secrets.sh, keep-logs.sh   called by install.sh on every install and update
#:  deploy/doctor.py                       `install.sh doctor`; loads core/inference/ollama_reach.py, proxy_refusal.py and core/util/stack.py by path, and reads hostd.acl.yaml
#:  deploy/backup.sh, reset.sh, restore.sh the only way to back up, reset or restore a stack without `make`
#:  deploy/archive_members.py             restore.sh's check of every archive member; loads core/db/backup/archive.py by path
#:  deploy/uids.table, volume-init.py      mounted as `configs:` into the services that apply the volumes' owners
#:  config/smokescreen/*.yaml              mounted as `configs:` into the four egress proxies
#: Everything else the stack reads at run time (config/policy.json, the connector manifests, the plugin templates) is inside
#: the images. tests/deploy/test_release_bundle.py holds this list to the compose file, install.sh and doctor.py.
RUNTIME_FILES = (
    "LICENSE",
    "config/smokescreen/channels.acl.yaml",
    "config/smokescreen/edge.acl.yaml",
    "config/smokescreen/hostd.acl.yaml",
    "config/smokescreen/smokescreen.yaml",
    "core/db/backup/archive.py",
    "core/inference/ollama_reach.py",
    "core/inference/proxy_refusal.py",
    "core/util/stack.py",
    "deploy/archive_members.py",
    "deploy/backup.sh",
    "deploy/doctor.py",
    "deploy/keep-logs.sh",
    "deploy/mint-secrets.sh",
    "deploy/reset.sh",
    "deploy/restore.sh",
    "deploy/uids.table",
    "deploy/volume-init.py",
)


class ReleaseError(Exception):
    """A rule of the release was broken; the message says which and what to do."""


# ------------------------------------------------------------------------------------------------- versions
def parse_version(text: str) -> tuple[int, int, int, int | None]:
    """`(major, minor, patch, rc)` of `X.Y.Z` or `X.Y.Z-rc.N` (rc None for a release); anything else is refused."""
    found = VERSION_RE.match(text)
    if not found:
        raise ReleaseError(f"{text!r} is not a version: expected X.Y.Z or X.Y.Z-rc.N (SemVer, no leading zeros, no leading v)")
    major, minor, patch, rc = found.groups()
    return int(major), int(minor), int(patch), (int(rc) if rc else None)


def precedence(text: str) -> tuple[int, int, int, int, int]:
    """SemVer 2.0 order: a pre-release sorts before its release, rc.N by N. Compare these tuples."""
    major, minor, patch, rc = parse_version(text)
    return (major, minor, patch, 0 if rc is not None else 1, rc or 0)


def is_prerelease(text: str) -> bool:
    return parse_version(text)[3] is not None


def minor_line(text: str) -> str:
    major, minor, _, _ = parse_version(text)
    return f"{major}.{minor}"


def image_tags(version: str, registry: str, image: str, known: tuple[str, ...] = ()) -> list[str]:
    """The tags one image gets: always the exact version. A release that is not a pre-release also moves its minor line
    and `latest`, but only while no released version above it exists (`known`, the repository's tags when the job runs):
    a late or re-run older release never takes the shared names back. A pre-release moves neither."""
    parse_version(version)
    names = [version]
    known = tuple(v.removeprefix("v") for v in known)
    if not is_prerelease(version):
        released = [v for v in known if VERSION_RE.match(v) and not is_prerelease(v)]
        if not any(minor_line(v) == minor_line(version) and precedence(v) > precedence(version) for v in released):
            names.append(minor_line(version))
        if not any(precedence(v) > precedence(version) for v in released):
            names.append("latest")
    return [f"{registry}/{image}:{name}" for name in names]


def is_newest_release(version: str, known: tuple[str, ...]) -> bool:
    """Whether `version` is a release (not a pre-release) and no released version in `known` is above it."""
    known = tuple(v.removeprefix("v") for v in known)
    return not is_prerelease(version) and not any(
        VERSION_RE.match(v) and not is_prerelease(v) and precedence(v) > precedence(version) for v in known)


# ------------------------------------------------------------------------------------------------ changelog
def changelog_section(text: str, heading: str) -> str | None:
    """The body under `## [<heading>]` up to the next `## [` or the link definitions at the end, trimmed; None without the heading."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if re.match(rf"^## \[{re.escape(heading)}\]( - \d{{4}}-\d{{2}}-\d{{2}})?\s*$", line)), None)
    if start is None:
        return None
    body: list[str] = []
    for line in lines[start + 1:]:
        if line.startswith("## [") or re.match(r"^\[[^\]]+\]: \S+", line):
            break
        body.append(line)
    return "\n".join(body).strip("\n")


def release_notes(changelog: str, version: str, unreleased: bool = False) -> str:
    """That version's CHANGELOG section (`[Unreleased]` for a dry run): the release's notes. A missing or empty one is refused.

    A candidate `X.Y.Z-rc.N` with no section of its own is a preview of what X.Y.Z will hold, so its notes are `[Unreleased]`:
    tagging one needs no release-prep, which would empty Unreleased and leave X.Y.Z nothing to say."""
    rc = parse_version(version)[3]
    candidate_preview = rc is not None and changelog_section(changelog, version) is None
    heading = "Unreleased" if unreleased or candidate_preview else version
    body = changelog_section(changelog, heading)
    if body is None:
        raise ReleaseError(f"CHANGELOG.md has no `## [{heading}]` section: run `make release-prep VERSION={version}`, land it, then tag")
    if not body.strip():
        raise ReleaseError(f"CHANGELOG.md's `## [{heading}]` section is empty: a release says what changed")
    return body + "\n"


# --------------------------------------------------------------------------------------------------- compose
_SERVICE = re.compile(r"^  ([A-Za-z0-9][A-Za-z0-9_.-]*):\s*(?:#.*)?$")
_BUILD = re.compile(r"^    build:\s*(?:#.*)?$")
_IMAGE = re.compile(r"^    image: (?P<name>[a-z0-9][a-z0-9-]*):local[ \t]*(?:#.*)?$")
_DOCKERFILE = re.compile(r"^      dockerfile: (\S+)\s*$")


def _in_services(lines: list[str]):
    """`(index, line)` for each line inside the top-level `services:` mapping."""
    inside = False
    for index, line in enumerate(lines):
        if line[:1] not in ("", " ", "#"):
            inside = line.startswith("services:")
            continue
        if inside:
            yield index, line


def built_images(compose: str) -> dict[str, str]:
    """Image name (`openassist` for `openassist:local`) -> the Dockerfile that builds it, for every service with a `build:`.

    One image is built one way: two services naming one image with two Dockerfiles are refused."""
    lines = compose.splitlines()
    found: dict[str, str] = {}
    service, built, image = None, None, None

    def close() -> None:
        if service is None or built is None:
            return
        if image is None:
            raise ReleaseError(f"service {service} builds from {built} but names no `image: <name>:local`")
        if found.setdefault(image, built) != built:
            raise ReleaseError(f"image {image} is built from {found[image]} and from {built}")

    in_build = False
    for _, line in _in_services(lines):
        head = _SERVICE.match(line)
        if head:
            close()
            service, built, image, in_build = head.group(1), None, None, False
            continue
        if _BUILD.match(line):
            in_build = True
            continue
        if in_build and line.startswith("      "):
            if (found_file := _DOCKERFILE.match(line)):
                built = found_file.group(1)
            continue
        in_build = False
        if (named := _IMAGE.match(line)):
            image = named.group("name")
    close()
    return found


def check_digests(digests: dict[str, str], wanted: set[str]) -> None:
    for name, digest in digests.items():
        if not DIGEST_RE.match(digest):
            raise ReleaseError(f"the digest for {name} is {digest!r}, not sha256:<64 hex digits>")
    if set(digests) != wanted:
        raise ReleaseError(f"digests for {sorted(digests)} but the compose file builds {sorted(wanted)}")


def release_compose(compose: str, registry: str, digests: dict[str, str], version: str) -> str:
    """`docker-compose.yml` as a release runs it: every service that builds from source runs `<registry>/<image>@<digest>` and builds nothing.

    A line-by-line edit, not a parse and a dump, so every comment and the file's own shape survive; the result is checked
    (no `build:` or `dockerfile:` left, every `:local` image replaced) and tests/deploy/test_release_bundle.py compares it
    with the source as YAML."""
    parse_version(version)
    check_digests(digests, set(built_images(compose)))
    lines = compose.splitlines()
    out: list[str] = []
    skipping = False
    inside = False
    service: str | None = None
    builds: dict[str, bool] = {}
    pinned: dict[str, bool] = {}
    for line in lines:
        if line[:1] not in ("", " ", "#"):
            inside = line.startswith("services:")
            skipping = False
            out.append(line)
            continue
        if not inside:
            out.append(line)
            continue
        if skipping and line.startswith("      "):
            continue
        skipping = False
        head = _SERVICE.match(line)
        if head:
            service = head.group(1)
        elif _BUILD.match(line):
            skipping = True
            builds[service or "?"] = True
            continue
        elif (named := _IMAGE.match(line)):
            name = named.group("name")
            if name not in digests:
                raise ReleaseError(f"service {service} runs {name}:local, which no build in the compose file makes")
            line = f"    image: {registry}/{name}@{digests[name]}"
            pinned[service or "?"] = True
        out.append(line)
    if set(builds) != set(pinned):
        raise ReleaseError(f"services that build: {sorted(builds)}; services pinned: {sorted(pinned)}")
    header = [
        f"# OpenAssist {version}: the release's compose file, GENERATED by deploy/release_bundle.py from docker-compose.yml.",
        "# Every service the source file builds runs a published image here, pinned by digest, and nothing builds.",
        "# Edit docker-compose.yml in the repository, never this file; docs/maintainers/releasing.md says how to verify the images.",
        "",
    ]
    text = "\n".join(header + out) + "\n"
    leftovers = [n for n, line in enumerate(text.splitlines(), 1) if re.match(r"^\s+(build|dockerfile):", line) or re.search(r":local\b", line.split("#")[0])]
    if leftovers:
        raise ReleaseError(f"the release compose still builds or names a local image at line {leftovers[0]}")
    return text


# ----------------------------------------------------------------------------------------------- the bundle
def bake_install(install_sh: str, version: str) -> str:
    """`install.sh` with the release's version where the repository's copy has none (`RELEASE_VERSION=""`)."""
    parse_version(version)
    if install_sh.splitlines().count(BAKED_LINE) != 1:
        raise ReleaseError(f"install.sh must hold exactly one line {BAKED_LINE}")
    return install_sh.replace(f"\n{BAKED_LINE}\n", f'\nRELEASE_VERSION="{version}"\n', 1)


def _member(name: str, data: bytes, mode: int) -> tuple[tarfile.TarInfo, io.BytesIO]:
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime, info.uid, info.gid, info.uname, info.gname = len(data), mode, 0, 0, 0, "", ""
    return info, io.BytesIO(data)


def make_tarball(top: str, files: dict[str, tuple[bytes, int]]) -> bytes:
    """A gzip tarball of `files` (path -> (content, mode)) under the directory `top`: sorted, no clock, no owner, no file name in the header."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        folders = {top} | {f"{top}/{parent}" for path in files for parent in _parents(path)}
        for folder in sorted(folders):
            info = tarfile.TarInfo(folder)
            info.type, info.mode, info.mtime, info.uid, info.gid, info.uname, info.gname = tarfile.DIRTYPE, 0o755, 0, 0, 0, "", ""
            tar.addfile(info)
        for path in sorted(files):
            data, mode = files[path]
            info, body = _member(f"{top}/{path}", data, mode)
            tar.addfile(info, body)
    packed = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=packed, mtime=0, compresslevel=9) as zipped:
        zipped.write(raw.getvalue())
    return packed.getvalue()


def _parents(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]


def _mode(path: Path) -> int:
    return 0o755 if path.stat().st_mode & 0o111 else 0o644


def read_digests(folder: Path) -> dict[str, str]:
    """`digest-<image>.txt` files (one `sha256:<hex>` each) -> image name -> digest."""
    found = {}
    for path in sorted(folder.glob("digest-*.txt")):
        found[path.name[len("digest-"):-len(".txt")]] = path.read_text(encoding="utf-8").strip()
    return found


def sha256sums(files: dict[str, bytes]) -> str:
    """`sha256sum`'s own output for these files, sorted by name: `sha256sum -c` and `shasum -a 256 -c` read it."""
    return "".join(f"{hashlib.sha256(files[name]).hexdigest()}  {name}\n" for name in sorted(files))


def build_release(repo: Path, version: str, registry: str, digests: dict[str, str], out: Path, unreleased: bool = False) -> dict[str, bytes]:
    """Writes the release's files to `out` and returns them (name -> bytes): install.sh, the bundle, SHA256SUMS and RELEASE_NOTES.md."""
    parse_version(version)
    compose = release_compose((repo / "docker-compose.yml").read_text(encoding="utf-8"), registry, digests, version)
    install = bake_install((repo / "install.sh").read_text(encoding="utf-8"), version)
    try:
        notes = release_notes((repo / "CHANGELOG.md").read_text(encoding="utf-8"), version, unreleased)
    except ReleaseError:
        # A rehearsal (`--unreleased`) is made from any commit, and `[Unreleased]` is empty right after a release: its notes then say so.
        if not unreleased:
            raise
        notes = "A rehearsal: `[Unreleased]` holds no notes yet.\n"
    members: dict[str, tuple[bytes, int]] = {
        "docker-compose.yml": (compose.encode("utf-8"), 0o644),
        "install.sh": (install.encode("utf-8"), 0o755),
        "VERSION": (f"{version}\n".encode("utf-8"), 0o644),
    }
    for relative in RUNTIME_FILES:
        source = repo / relative
        if not source.is_file():
            raise ReleaseError(f"the bundle names {relative}, which the tree does not have")
        members[relative] = (source.read_bytes(), _mode(source))
    assets = {
        "install.sh": install.encode("utf-8"),
        f"openassist-{version}.tar.gz": make_tarball(f"openassist-{version}", members),
    }
    assets["SHA256SUMS"] = sha256sums(assets).encode("utf-8")
    out.mkdir(parents=True, exist_ok=True)
    for name, data in assets.items():
        (out / name).write_bytes(data)
    (out / "install.sh").chmod(0o755)
    (out / "RELEASE_NOTES.md").write_text(notes, encoding="utf-8")
    return assets


# --------------------------------------------------------------------------------------------- command line
def _known(text: str) -> tuple[str, ...]:
    return tuple(word.removeprefix("v") for word in text.split())


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("version")
    check.add_argument("--dry-run", action="store_true", help="the version is only rehearsed: CHANGELOG.md need not have its section yet")
    notes = sub.add_parser("notes")
    notes.add_argument("version")
    notes.add_argument("--unreleased", action="store_true")
    tags = sub.add_parser("tags")
    tags.add_argument("version")
    tags.add_argument("--registry", default=REGISTRY)
    tags.add_argument("--image", required=True)
    tags.add_argument("--known", default="", help="the repository's version tags, space or newline separated, with or without v")
    newest = sub.add_parser("newest", help="exit 0 if the version is a release no released tag in --known is above")
    newest.add_argument("version")
    newest.add_argument("--known", default="")
    bundle = sub.add_parser("bundle")
    bundle.add_argument("--version", required=True)
    bundle.add_argument("--registry", default=REGISTRY)
    bundle.add_argument("--digests", required=True, type=Path)
    bundle.add_argument("--out", required=True, type=Path)
    bundle.add_argument("--repo", type=Path, default=REPO)
    bundle.add_argument("--unreleased", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            parse_version(args.version)
            if not args.dry_run:
                release_notes((REPO / "CHANGELOG.md").read_text(encoding="utf-8"), args.version)
            print(f"prerelease={'true' if is_prerelease(args.version) else 'false'}")
        elif args.command == "notes":
            sys.stdout.write(release_notes((REPO / "CHANGELOG.md").read_text(encoding="utf-8"), args.version, args.unreleased))
        elif args.command == "tags":
            print("\n".join(image_tags(args.version, args.registry.lower(), args.image, _known(args.known))))
        elif args.command == "newest":
            return 0 if is_newest_release(args.version, _known(args.known)) else 1
        else:
            build_release(args.repo, args.version, args.registry.lower(), read_digests(args.digests), args.out, args.unreleased)
            for name in sorted(path.name for path in args.out.iterdir()):
                print(name)
    except ReleaseError as why:
        print(f"release_bundle: {why}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
