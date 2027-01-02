#!/usr/bin/env python3
"""Nothing in the tracked tree resolves to THIS owner, THIS account, or THIS machine.

**WHY A SCRIPT AND NOT A TEST.** The property is about the TRACKED tree rather than about
anything importable, so it is one step of `make check`: a test that greps the repository is a
script wearing a fixture. It guards identity strings only; "no ticket id" in a commit message is
a convention (AGENTS.md), not enforced here.

**THE RULE IS RESOLVABILITY, NOT SECRECY.** A reader outside this machine cannot open a private
ledger address, so the sentence carrying one is strictly worse than the same sentence with the
fact written into it. The fact survives; the citation goes.

**THE PATTERNS ARE NARROW ON PURPOSE.** Written to catch every "GitHub URL", "email" and "home
directory", a sweep reports mostly noise: every font licence and every `package-lock.json` sponsor link, every RFC 2606 `.example` address
in the mail fixtures, and the deliberately synthetic `/Users/owner/` paths the gateway's own
tests are built on. A guard at that signal-to-noise is one somebody switches off within a week. So:

  * a home directory is a leak only when the user name is not a synthetic stand-in;
  * a GitHub URL is a leak only when the account is one THIS checkout pushes to, read from the
    remote rather than hardcoded (the project's public organisation, `PUBLIC_HOME`, excepted) —
    every other project's URL is a citation, not a leak;
  * an address is a leak only outside the domains RFC 2606 reserves for documentation.

**PAST RESOLVABILITY: PRIVATE FACTS AND HOSTS.** The repository is public and every tracked path
is swept the same way, so a fact about the owner's life (`PERSONAL`, everywhere, tests included: a
fixture's persona is fictional) or the home network is a leak even where nothing could resolve it. The
home network is swept in two widths. A private address in general (`LAB`) is refused outside test code
only, since a test needs some LAN address to stand in for a host. The lab's OWN layout, its host names and
its own subnets (the denylist's `host:` and `subnet:` lines, below), is refused in tests too:
a fixture says `node1` and `10.123.0.x` instead. These hits print the category and the column, never the value, so
a failing log does not repeat what it caught. No path is exempt: a file that needs a private address which
is nobody's layout names it in `LAN_CONSTANTS` with its reason.

**THE OWNER'S OWN WORDS STAY OFF THE TREE TOO.** `PERSONAL` names the shapes any life leaves (a
consumer mail address); a maintainer's own terms cannot be written here without publishing them. They are read from `scrub-denylist.txt`
(`DENYLIST`, ignored by git, or the file `OPENASSIST_SCRUB_DENYLIST` names), one term a line, and a
checkout without one runs every other rule unchanged. Every hit of one prints one fixed category (`DENIED`) and nothing of
the term, not even a label written beside it. A line `subnet: <network>` (say a /24 of the lab) is not a term: any address
inside that network is refused as `SUBNET`, test code included, so the lab's own ranges are
swept without the tracked tree ever writing them down. A line `host: <name>` is the lab's own host name, refused as `HOST`
as a whole word in the same places.

Exit 0 and print nothing on a clean tree. Every hit prints its file, line and what matched.
"""

from __future__ import annotations

import contextlib
import functools
import gzip
import io
import ipaddress
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

#: The tree swept: this script's own checkout, or the one `OPENASSIST_IDENTITY_TREE` names. CI runs the base branch's copy
#: of this script over a pull request's checkout that way, so the PR's own code never runs beside the private term list.
TREE_ENV = "OPENASSIST_IDENTITY_TREE"
REPO = Path(os.environ.get(TREE_ENV) or Path(__file__).resolve().parents[1]).resolve()

#: Home directory names that are a stand-in rather than a person. `gateway/internal/policy`'s
#: own tests are built on `/Users/owner/` and `/Users/somebody/`, and flagging them would mean
#: rewriting the suite to satisfy the checker rather than the other way round.
SYNTHETIC_USERS = {"owner", "somebody", "someone", "you", "user", "me", "example", "test",
                   "alice", "bob", "nobody", "home", "x", "y", "a", "b"}

#: Reserved for documentation and testing, so an address inside one cannot reach a person:
#: RFC 2606 (`.test`, `.example`, `.invalid`, `.localhost`, and the three `example.*` domains)
#: plus `.local`. An address anywhere else might be somebody's.
RESERVED_DOMAINS = re.compile(
    r"(?i)(\.(test|example|invalid|localhost|local)$|^example\.(com|net|org)$"
    r"|\.example\.(com|net|org|co\.[a-z]{2})$)")

_HOME = re.compile(r"/Users/([A-Za-z0-9._-]+)/")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_GITHUB = re.compile(r"github\.com[:/]([A-Za-z0-9-]+)/")
_NUMERIC_ID = re.compile(r"\b\d{6,}\+[A-Za-z0-9-]+@users\.noreply\.")

#: Files whose whole subject is the rule, so the pattern that states it is not a leak. Each
#: carries its reason: an allowlist entry with no reason beside it is how a guard becomes a
#: formality, and **the list growing is itself the finding.**
ALLOWED: dict[str, str] = {
    "deploy/no-identity.py": "this file states the patterns in order to look for them",
}

#: Addresses a file may carry, and nothing else of the rule is lifted for it. The recorded MCP server's tool descriptions
#: are recorded verbatim because a tool's pin is the hash of its text, and three of them hold the author's own
#: example addresses; a re-recording that brings in any other address, or any other hit, still fails.
ALLOWED_ADDRESSES: dict[str, frozenset[str]] = {
    "tests/plugins/golden/recorded-tools-list.json": frozenset({"a@b.com", "c@d.com", "support@yourcompany.com"}),
    # The trailers a commit message may carry: a GitHub no-reply handle, the model and Dependabot.
    "tests/repo/test_no_personal_data.py": frozenset({"42+someone-1@users.noreply.github.com", "noreply@anthropic.com",
                                                      "support@github.com"}),
}


#: The organisation the project is published under. Its address is the project's public home (the clone command, the
#: Discussions and the advisory links), so it is never a leak, whatever the remotes say. Any other account a remote
#: names (a personal account, a private mirror) still is.
PUBLIC_HOME = "selfhosted-agents"


LAN = "a private LAN address"

#: A host name of the lab, which only the local denylist names (`host:` lines).
HOST = "the lab's hypervisor host name"
#: An address inside one of the lab's own subnets, which only the local denylist names (`subnet:` lines).
SUBNET = "an address in the lab's own subnet"

#: Refused in every file the public tree keeps, tests included, with the owner's name. Each rule is
#: (what it is, the literals one of which a file must hold for the pattern to run, the pattern), and
#: every pattern runs over the LOWER-CASED file and is bounded in `_bounded`: a pattern that opens with
#: a lookbehind or `(?i)` loses the scanner's literal search, which made the sweep five times slower.
PERSONAL: tuple[tuple[str, tuple[str, ...], re.Pattern[str]], ...] = (
    ("a consumer-mail domain", ("@gmail.com",), re.compile(r"@gmail\.com")),
)

#: Refused outside test code: RFC 1918's three ranges and IPv6's unique-local `fd00::/8`. The address takes a trailing prefix
#: length, so a range is judged whole against `LAN_CONSTANTS` and never by its first address.
LAB: tuple[tuple[str, tuple[str, ...], re.Pattern[str]], ...] = (
    (LAN, ("192.168.", "10.", "172."),
     re.compile(r"(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?:/\d{1,2})?")),
    (LAN, ("fd",), re.compile(r"fd[0-9a-f]{2}(?::[0-9a-f]{0,4}){2,7}(?:/\d{1,3})?")),
)
_IPV4 = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}(?:/\d{1,2})?")

#: A local list of private terms, kept off the tree: one term a line, `#` a comment. A line may open with
#: a lower-case word and a colon, a note to the reader that is dropped; a capitalised `Word:` is part of the term, since a
#: real name may hold a colon. Ignored by git (`.gitignore`), and `scan` refuses a tracked copy.
DENYLIST = "scrub-denylist.txt"
DENYLIST_ENV = "OPENASSIST_SCRUB_DENYLIST"
DENYLIST_LABEL = re.compile(r"[a-z]+")
#: The labels of a denylist line that names one of the lab's own networks or host names rather than a term.
SUBNET_LABEL, HOST_LABEL = "subnet", "host"
#: The one category every denylist hit prints: a label the owner wrote would be the owner's own words, so none is printed.
DENIED = "a denylisted name"


def _denylist_path() -> Path:
    return Path(os.environ.get(DENYLIST_ENV) or REPO / DENYLIST)


@functools.cache
def _denylist_lines(path: Path) -> tuple[str, ...]:
    """The lines of the local denylist at `path` that say something, or none when there is no such file."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return ()  # the default may be absent; main() refuses a named list that gives no terms
    return tuple(line.strip() for line in lines if line.strip() and not line.strip().startswith("#"))


def _labelled(line: str, *labels: str) -> bool:
    label, sep, _ = line.partition(":")
    return bool(sep) and label.strip().lower() in labels


def _subnet_line(line: str) -> bool:
    return _labelled(line, SUBNET_LABEL)


@functools.cache
def _hosts(path: Path) -> tuple[str, ...]:
    """The lab's own host names, from the denylist's `host:` lines, lower-cased."""
    return tuple(word for line in _denylist_lines(path) if _labelled(line, HOST_LABEL) and (word := line.partition(":")[2].strip().lower()))


@functools.cache
def _subnets(path: Path) -> tuple[ipaddress.IPv4Network, ...]:
    """The lab's own networks, from the denylist's `subnet:` lines; a line that is not a network is skipped and said so, never printed."""
    nets = []
    for line in filter(_subnet_line, _denylist_lines(path)):
        try:
            nets.append(ipaddress.IPv4Network(line.partition(":")[2].strip(), strict=False))
        except ValueError:
            print("no-identity: a subnet line of the denylist is not an IPv4 network; it was skipped", file=sys.stderr)
    return tuple(nets)


def _needle(net: ipaddress.IPv4Network) -> str:
    """The text every address inside `net` starts with: its whole leading octets and a dot."""
    whole = max(net.prefixlen // 8, 1)
    return ".".join(str(net.network_address).split(".")[:whole]) + "."


@functools.cache
def _denied(path: Path) -> tuple[tuple[str, tuple[str, ...], re.Pattern[str]], ...]:
    """`PERSONAL`'s shape for each term in the local denylist at `path`, or none when there is no such file."""
    rules = []
    for line in _denylist_lines(path):
        if _labelled(line, SUBNET_LABEL, HOST_LABEL):
            continue
        label, sep, rest = line.partition(":")
        term = rest if sep and DENYLIST_LABEL.fullmatch(label.strip()) else line
        if words := term.lower().split():  # a term of several words matches across any run of whitespace, a line break too
            rules.append((DENIED, (words[0],), re.compile(r"\s+".join(map(re.escape, words)))))
    return tuple(rules)

#: Private addresses that are nobody's layout, each with its reason.
LAN_CONSTANTS: dict[str, str] = {
    "10.0.0.0/8": "RFC 1918's own range, named by the rules that refuse it",
    "192.168.0.0/16": "RFC 1918's own range, named by the rules that refuse it",
    "172.16.0.0/12": "RFC 1918's own range, named by the rules that refuse it",
    "fc00::/7": "IPv6's unique-local range, named by the rules that refuse it",
    "fd00::/8": "IPv6's unique-local range, named by the rules that refuse it",
    "172.17.0.0/16": "Docker's default bridge, a constant of the engine",
    "172.17.0.1": "the default bridge's gateway, the engine's host as a container sees it",
    "10.0.0.1": "the private address the egress walls are proven against, everyone's example",
    "192.168.65.254": "Docker Desktop's `host.docker.internal`, a constant of the engine",
    "192.168.65.0/24": "Docker Desktop's VM subnet, a constant of the engine",
    "10.250.0.0/16": "the pool rooms take their addresses from (core/rooms/domain/lan.py)",
    "10.255.255.0/24": "the placeholder block (`core/lab.py`), whose addresses the lab file replaces",
    "10.123.0.0/24": "the example block of `config/lab.example.json` and every fixture's lab host, outside Docker's pools",
}

#: An address inside `core/lab.py`'s placeholder block or the example block is a stand-in, not a host.
STAND_INS = (ipaddress.ip_network("10.255.255.0/24"), ipaddress.ip_network("10.123.0.0/24"))

#: Test code: a fixture needs some LAN address, so `LAB` does not reach it; `PERSONAL`, the lab's host name and the lab's
#: own subnets still do.
#: `gateway/internal/plugintest` is the Go tests' shared rig, imported by nothing that ships.
#: `contracts/` vectors are fixtures both languages' tests read.
TEST_CODE = re.compile(r"^(?:tests|frontend/tests|frontend/e2e|gateway/internal/plugintest|contracts/vectors)/|_test\.go$|(?:^|/)testdata/"
                       r"|^contracts/[^/]+\.vectors\.json$")

#: Categories a file may carry, and nothing else of `PERSONAL` and `LAB` is lifted for it.
ALLOWED_HITS: dict[str, tuple[frozenset[str], str]] = {}


def _in_subnet(text: str, nets: tuple[ipaddress.IPv4Network, ...]) -> bool:
    try:
        found = ipaddress.IPv4Network(text, strict=False)
    except ValueError:
        return False
    return any(found.subnet_of(net) for net in nets)


def _bounded(low: str, start: int, end: int, what: str) -> bool:
    """A match that is a whole token: no letter, digit or `_` on either side, and for an address no `.` or `/` after it either."""
    before = low[start - 1] if start else " "
    after = low[end] if end < len(low) else " "
    if what in (LAN, SUBNET):  # a dot after an IPv6 address ends a sentence; after an IPv4 one it is a longer version string
        return not (before.isalnum() or before in "._" or after.isalnum() or after in ("_/" if ":" in low[start:end] else "_./"))
    if what == "a consumer-mail domain":
        return not (after.isalnum() or after in "_-")
    return not (before.isalnum() or before == "_" or after.isalnum() or after == "_")


def _lan_constant(text: str) -> bool:
    if text in LAN_CONSTANTS:
        return True
    try:
        return any(ipaddress.ip_address(text) in net for net in STAND_INS)
    except ValueError:
        pass
    try:
        ipaddress.ip_network(text, strict=False)
    except ValueError:
        return ":" in text  # IPv6-shaped text that is no address is nothing to refuse
    return False  # a range outside `LAN_CONSTANTS`


def _life_hits(name: str, text: str) -> list[tuple[int, str]]:
    """`PERSONAL` and `LAB` in `text`, the contents of `name`, as (line, category and column): never the value."""
    allowed = ALLOWED_HITS.get(name, (frozenset(), ""))[0]
    low = text.lower()
    spans: list[tuple[int, str]] = []
    if HOST not in allowed:
        spans += [(m.start(), HOST) for host in _hosts(_denylist_path()) for m in re.finditer(re.escape(host), low)
                  if _bounded(low, m.start(), m.end(), HOST)]
    for what, nets in ((SUBNET, _subnets(_denylist_path())),):
        if nets and what not in allowed and any(_needle(net) in low for net in nets):
            spans += [(m.start(), what) for m in _IPV4.finditer(low)
                      if _bounded(low, m.start(), m.end(), SUBNET) and _in_subnet(m.group(0), nets)]
    personal = PERSONAL + _denied(_denylist_path())
    for what, needles, pattern in personal if TEST_CODE.search(name) else personal + LAB:
        if what in allowed or not any(n in low for n in needles):
            continue
        spans += [(m.start(), what) for m in pattern.finditer(low) if _bounded(low, m.start(), m.end(), what)
                  and not (what == LAN and _lan_constant(m.group(0)))]
    found: list[tuple[int, str]] = []
    for at, what in sorted(spans):
        found.append((low.count("\n", 0, at) + 1, f"{what} (column {at - low.rfind(chr(10), 0, at)})"))
    return found


def _own_accounts() -> set[str]:
    """The GitHub accounts this checkout pushes to, read from the remotes.

    DERIVED AND NOT HARDCODED, for the reason the whole file exists: a slug written in here
    would be the leak it is looking for. A clone with no remote finds none, and then this
    pattern reports nothing rather than reporting everybody — the home and address rules still
    apply, and a tree with no remote has no account to disclose.
    """
    try:
        out = subprocess.run(["git", "-C", str(REPO), "remote", "-v"],
                             capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {m.group(1) for m in _GITHUB.finditer(out)} - {PUBLIC_HOME}


def _hits(line: str, accounts: set[str], addresses: frozenset[str] = frozenset()) -> list[str]:
    found: list[str] = []
    for m in _HOME.finditer(line):
        if m.group(1).lower() not in SYNTHETIC_USERS:
            found.append(f"a home directory on this machine — {m.group(0)}")
    for m in _EMAIL.finditer(line):
        if not RESERVED_DOMAINS.search(m.group(1)) and m.group(0) not in addresses:
            found.append(f"an address outside the reserved domains — {m.group(0)}")
    for m in _GITHUB.finditer(line):
        if m.group(1) in accounts:
            found.append(f"this checkout's own account — {m.group(0)}")
    for m in _NUMERIC_ID.finditer(line):
        found.append(f"a numeric account id — {m.group(0)}")
    return found


#: An archive keeps who wrote it, on which machine and when, where a text sweep never looks: so a tarball is opened and its
#: headers and members are swept too. `tests/plugins/archives/make.sh` is how a fixture archive is written clean.
ARCHIVE = re.compile(r"\.(?:tar|tgz|gz)$")
#: The time a fixture archive pins (2026-01-01 00:00 UTC).
ARCHIVE_EPOCH = 1767225600
#: AN ALLOW-LIST, NOT A DENY-LIST: a member's time, owner and header fields must each be one a fixture writer pins, so a
#: machine's account, the day it was built or a field nobody thought of is refused without being named here first.
#: Times: zero, the pinned epoch, and npm pack's fixed 1985-10-26 08:15 UTC.
ARCHIVE_TIMES = frozenset({0, ARCHIVE_EPOCH, 499162500})
#: Ids: root, and the stand-in id the closure vector pins (tests/fixtures/mcp/closure-vector).
ARCHIVE_IDS = frozenset({0, 1234})
ARCHIVE_NAMES = frozenset({"", "root", "wheel"})
#: The pax fields a member may carry: a long path or link target.
MEMBER_PAX = frozenset({"path", "linkpath"})
#: `git archive` writes the commit it archived as the global pax comment: only make.sh's scratch commit may appear.
FIXTURE_COMMITS = frozenset({"c5ed365ce278580914e421854815b098c21a2e41"})
#: How deep an archive inside an archive is opened; one deeper is refused unread.
ARCHIVE_DEPTH = 2
#: Decompressed size past which an archive is not opened: the memory-bench vectors are the largest, at under 10 MB.
ARCHIVE_CAP = 64 * 1024 * 1024


def _pax_hits(fields: dict[str, str], allowed: frozenset[str]) -> list[str]:
    found = []
    for key, value in fields.items():
        if "xattr" in key or key.startswith("SCHILY."):
            found.append("an extended attribute of the machine that wrote it")
        elif key == "comment" and value in FIXTURE_COMMITS:
            continue
        elif key not in allowed:
            found.append("a header field the writing machine added")
    return found


def _archive_hits(name: str, data: bytes, depth: int = 1) -> list[str]:
    """What an archive's own metadata and members carry, one category each and never the value."""
    found: list[str] = []
    raw = data
    if data[:2] == b"\x1f\x8b":
        if data[3] & 0x18:
            found.append("a gzip header that keeps a file name or a comment")
        if int.from_bytes(data[4:8], "little"):
            found.append("a gzip header stamped with the time it was written")
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as unzipped:
            raw = unzipped.read(ARCHIVE_CAP + 1)
        if len(raw) > ARCHIVE_CAP:
            return [*found, "an archive too large to sweep"]
    try:
        tar = tarfile.open(fileobj=io.BytesIO(raw), mode="r:")
        members = tar.getmembers()
    except tarfile.TarError:
        # compressed data that is not a tarball (the memory-bench vectors): its gzip header, and any text in it
        return list(dict.fromkeys(found + _binary_hits(name, raw)))
    found += _pax_hits(tar.pax_headers, frozenset())
    for m in members:
        found += _pax_hits(m.pax_headers, MEMBER_PAX)
        if m.mtime not in ARCHIVE_TIMES:
            found.append("a member stamped with the time it was built")
        if m.uid not in ARCHIVE_IDS or m.gid not in ARCHIVE_IDS:
            found.append("a machine user's id")
        if m.uname not in ARCHIVE_NAMES or m.gname not in ARCHIVE_NAMES:
            found.append("a machine user's name")
        text = "\n".join((m.name, m.uname, m.gname, m.linkname))
        if m.isfile():
            handle = tar.extractfile(m)
            body = handle.read() if handle else b""
            if ARCHIVE.search(m.name):
                found += (_archive_hits(name, body, depth + 1) if depth < ARCHIVE_DEPTH
                          else ["an archive nested too deep to sweep"])
            else:
                try:
                    text += "\n" + body.decode("utf-8")
                except UnicodeDecodeError:
                    found += _binary_hits(name, body)
        accounts = _own_accounts()  # a git call: once an archive, not once a line
        for line in text.splitlines():
            found += [what.split(" — ")[0] for what in _hits(line, accounts)]
        found += [what.split(" (column")[0] for _, what in _life_hits(name, text)]
    return list(dict.fromkeys(found))


#: The PNG chunks that draw the picture. Any other (text, a timestamp, EXIF, an ICC profile) is metadata a tool added.
PNG_CHUNKS = frozenset({b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"})
#: A run of printable text this long inside a binary file is swept like a line of text.
TEXT_RUN = re.compile(rb"[\x20-\x7e]{6,}")


def _binary_hits(name: str, data: bytes) -> list[str]:
    """A file that is not UTF-8: a PNG's metadata chunks, then every printable run in it, categories only."""
    found: list[str] = []
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        at = 8
        while at + 8 <= len(data):
            size, kind = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8]
            if kind not in PNG_CHUNKS:
                found.append("an image chunk that keeps metadata (text, a time or EXIF)")
            at += 12 + size
    text = "\n".join(run.decode("ascii") for run in TEXT_RUN.findall(data))
    accounts = _own_accounts()  # a git call: once a file, not once a line
    for line in text.splitlines():
        found += [what.split(" — ")[0] for what in _hits(line, accounts)]
    found += [what.split(" (column")[0] for _, what in _life_hits(name, text)]
    return list(dict.fromkeys(found))


def _link_hits(name: str) -> list[str]:
    """A tracked symlink is never read through: a link that leaves the tree could point at the runner's copy of the
    private list. Its target is the only thing it carries, and that is swept as text."""
    target = os.readlink(REPO / name)
    inside = (REPO / name).parent.joinpath(target).resolve()
    found = [] if not Path(target).is_absolute() and inside.is_relative_to(REPO) else ["a symlink that points outside the tree"]
    found += [what.split(" — ")[0] for what in _hits(target, _own_accounts())]
    return found


def scan() -> list[str]:
    """Every hit in the tracked tree, one line each."""
    accounts = _own_accounts()
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files"],
                             capture_output=True, text=True, check=True).stdout.splitlines()
    hits: list[str] = []
    for name in tracked:
        if not name.strip() or name in ALLOWED:
            continue
        if Path(name).name == DENYLIST:
            hits.append(f"  {name}  the local denylist itself, which holds the owner's real names and is never tracked")
            continue
        path = REPO / name
        if path.is_symlink():
            hits += [f"  {name}  {what}" for what in _link_hits(name)]
            continue
        if not path.is_file():
            continue  # a deletion not yet committed, or a submodule
        data = path.read_bytes()
        if ARCHIVE.search(name):
            hits += [f"  {name}  {what}" for what in _archive_hits(name, data)]
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            hits += [f"  {name}  {what}" for what in _binary_hits(name, data)]
            continue
        # The category and the place, NEVER THE VALUE: this output lands in public CI logs.
        for lineno, line in enumerate(text.splitlines(), 1):
            for what in _hits(line, accounts, ALLOWED_ADDRESSES.get(name, frozenset())):
                hits.append(f"  {name}:{lineno}  {what.split(' — ')[0]}")
        hits += [f"  {name}:{lineno}  {what}" for lineno, what in _life_hits(name, text)]
    return hits


#: A co-author or sign-off line: how its author chose to be named, which is theirs to choose (any name, any address). Only
#: the private list is applied to it, so the maintainer's own terms never ride in on one.
TRAILER = re.compile(r"^[ \t]*(co-authored-by|signed-off-by)[ \t]*:[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)
#: What a trailer is held to: the private list's names, hosts and subnets, with the same word boundaries as everywhere else.
PRIVATE_LIST = (DENIED, HOST, SUBNET)
#: A trailer that is exactly a GitHub handle at its own no-reply address (with or without the numeric id GitHub adds
#: since 2017): the public profile GitHub shows for that commit anyway. A handle is 1-39 ASCII letters, digits and
#: single inner hyphens, plus `[bot]` for an app; ASCII only, so no look-alike letter folds into a real one.
GITHUB_HANDLE = re.compile(r"^[ \t]*(?:co-authored-by|signed-off-by)[ \t]*:[ \t]*"
                           r"((?=[a-z0-9-]{1,39}(?:\[bot\])?[ \t])[a-z0-9]+(?:-[a-z0-9]+)*(?:\[bot\])?)[ \t]+"
                           r"<(?:\d+\+)?\1@users\.noreply\.github\.com>[ \t]*$", re.IGNORECASE | re.ASCII)
#: What a message is swept as: the shipped-code rules, so a private address is refused there too.
MESSAGE = "<commit message or PR text>"


def message_hits(text: str) -> list[str]:
    """Every hit in a commit message, PR title or PR body, never the value: the private list in its trailers, then the tree's own rules
    in the rest."""
    hits = [f"  trailer line {text.count(chr(10), 0, m.start()) + 1}  {what.split(' (column')[0]}"
            for m in TRAILER.finditer(text) if not GITHUB_HANDLE.match(m.group(0))
            for _line, what in _life_hits(MESSAGE, m.group(0)) if what.startswith(PRIVATE_LIST)]
    body = TRAILER.sub("", text)
    accounts = _own_accounts()
    for lineno, line in enumerate(body.splitlines(), 1):
        hits += [f"  line {lineno}  {what.split(' — ')[0]}" for what in _hits(line, accounts)]
    hits += [f"  line {lineno}  {what}" for lineno, what in _life_hits(MESSAGE, body)]
    return hits


USAGE = "usage: no-identity.py             sweep the tracked tree\n       no-identity.py --message   sweep the text on stdin"


def main() -> int:
    # Fail closed: `--message "text"` is not the message mode (the text comes on stdin), and a named list that gives
    # no terms would skip the private rules yet report clean (tests/repo/test_no_identity_fails_closed.py).
    if sys.argv[1:] not in ([], ["--message"]):
        print(USAGE, file=sys.stderr)
        return 2
    named, parsing = _denylist_path(), io.StringIO()
    with contextlib.redirect_stderr(parsing):  # a refusal is one line; the parser's notes print only when the sweep runs
        usable = bool(_denied(named) or _hosts(named) or _subnets(named))
    if os.environ.get(DENYLIST_ENV) and not usable:
        print(f"no-identity: {DENYLIST_ENV} names a file that is missing, not UTF-8 or holds no terms; nothing was swept",
              file=sys.stderr)
        return 2
    sys.stderr.write(parsing.getvalue())
    if sys.argv[1:] == ["--message"]:
        hits = message_hits(sys.stdin.read())
        if hits:
            print("no-identity: this commit message or PR text names the owner's life, a person or a private address.\n")
            print("\n".join(hits))
            return 1
        return 0
    hits = scan()
    if hits:
        print("no-identity: the tracked tree names something a stranger could resolve, or the owner's life or lab.\n")
        print("\n".join(hits))
        print(f"\n{len(hits)} in {len({h.split(':')[0].strip() for h in hits})} file(s). Write "
              f"the fact in and drop the address, replace a personal value with a fictional one, "
              f"or add the file to ALLOWED or ALLOWED_HITS with its reason.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
