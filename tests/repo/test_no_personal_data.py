"""The tree carries no personal fact and none of a private network's layout (`deploy/no-identity.py`,
`PERSONAL` and `LAB`)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

STAND_IN = "quintessa"  # a fictional name, given to the script as a `name:` line of the denylist
MAILBOX = "someone" + "@" + "gmail" + ".com"
HOST = "lab9"  # a fictional host name, given to the script as a `host:` line of the denylist
LAN = "192." + "168.231.10"
TEN = "10." + "1.2.3"


def _script(name: str | None = None, host: str | None = HOST):
    loader = importlib.machinery.SourceFileLoader("no_identity_life", str(REPO / "deploy" / "no-identity.py"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("no_identity_life", loader))
    loader.exec_module(module)
    if name is not None:
        module._denylist_lines = lambda _path: (f"name: {name}",)  # noqa: SLF001
    if host is not None:
        module._hosts = lambda _path: (host,)
    return module


def test_the_tracked_tree_has_no_hit():
    hits = _script(host=None).scan()
    assert hits == [], "\n".join(hits)


def test_each_personal_category_is_refused_in_shipped_code_and_in_tests():
    script = _script(STAND_IN)
    for line in (f"by {STAND_IN.title()}", f"the repo {STAND_IN}-labs/x", f"mail {MAILBOX}"):
        assert script._life_hits("core/x.py", line), line  # noqa: SLF001
        assert script._life_hits("tests/x.py", line), f"a test persona is fictional, so {line!r} is refused there too"  # noqa: SLF001


def test_a_hit_is_placed_by_line_and_column_and_never_repeats_the_value():
    script = _script(STAND_IN)
    hits = script._life_hits("core/x.py", f"one\ntwo {STAND_IN} and {MAILBOX}\n")  # noqa: SLF001
    assert hits == [(2, "a denylisted name (column 5)"), (2, f"a consumer-mail domain (column {19 + MAILBOX.index(chr(64))})")]
    assert not any(STAND_IN in what or MAILBOX in what for _, what in hits)


def test_a_word_that_only_looks_like_a_category_passes():
    script = _script(STAND_IN)
    for line in ("plan_resume(run)", "see docs/lld/park-" + "resume.md", "a resumed session", "mail a@example.com",
                 f"{STAND_IN}s", f"x{STAND_IN}", f"{STAND_IN}2", "gmail.com is a consumer domain"):
        assert script._life_hits("core/x.py", line) == [], line  # noqa: SLF001


TESTS = ("tests/x.py", "frontend/tests/x.test.ts", "frontend/e2e/x.spec.ts", "gateway/x/y_test.go", "gateway/testdata/x.json",
         "gateway/internal/plugintest/plugintest.go", "contracts/vectors/x.json", "contracts/proxy-hosts.vectors.json")


def test_a_private_address_is_refused_in_shipped_code_and_left_to_tests():
    script = _script()
    for line in (f"ssh root@{LAN}", f"address {TEN}", f"the subnet {LAN[:-2]}0/24"):
        assert script._life_hits("core/x.py", line), line  # noqa: SLF001
        assert script._life_hits("frontend/src/x.ts", line), line  # noqa: SLF001
        for test in TESTS:
            assert script._life_hits(test, line) == [], (test, line)  # noqa: SLF001


def test_the_wider_private_ranges_are_refused_in_shipped_code_and_left_to_tests():
    script = _script()
    for line in ("ssh 172." + "24.8.9", "the lab at 172." + "31.0.0/24", "a host at fd" + "12:3456:789a::5",
                 "[fd" + "ab:cdef:1234::10]:443", "the prefix fd" + "12:3456::/48.", "FD" + "12::1"):
        assert script._life_hits("core/x.py", line), line  # noqa: SLF001
        assert script._life_hits("frontend/src/x.ts", line), line  # noqa: SLF001
        for test in TESTS:
            assert script._life_hits(test, line) == [], (test, line)  # noqa: SLF001
    for line in ("RFC 1918 has 172.16.0.0/12", "the docker bridge 172.17.0.0/16 and its gateway 172.17.0.1", "unique-local fc00::/7 or fd00::/8",
                 "172.32.0.1 and 172.15.0.1 are not private", "with os.fdopen(fd) as fd: pass", "fd12:3 is no address", "0xfd12::1",
                 "afd12::1", "fd12:zz::1"):
        assert script._life_hits("core/x.py", line) == [], line  # noqa: SLF001


def test_the_labs_host_name_comes_from_the_denylist(tmp_path, monkeypatch):
    listed = tmp_path / "denied.txt"
    listed.write_text(f"host: {HOST.upper()}\nnote: Quillford Systems\n", encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_SCRUB_DENYLIST", str(listed))
    script = _script(host=None)
    assert script._hosts(listed) == (HOST,) and len(script._denied(listed)) == 1, "a host line is no term"  # noqa: SLF001
    for line in (f"host {HOST}.home.arpa", f"runs-on: ubuntu-{HOST}", f'node="{HOST}"', HOST.upper()):
        for path in ("core/x.py", *TESTS):
            assert script._life_hits(path, line) == [(1, f"{script.HOST} (column {line.lower().index(HOST) + 1})")], (path, line)  # noqa: SLF001
    for line in (f"x{HOST}", f"{HOST}0", "node1.home.arpa", "pve.home"):
        assert script._life_hits("tests/x.py", line) == [], line  # noqa: SLF001


def test_the_labs_own_subnets_come_from_the_denylist_and_reach_tests(tmp_path, monkeypatch):
    script = _denylisted(tmp_path, monkeypatch, "subnet: 172.31.9.0/24\nsubnet: not a network\n")
    inside = "172.31." + "9.44"
    for path in ("core/x.py", *TESTS):
        assert (1, f"{script.SUBNET} (column 5)") in script._life_hits(path, f"ssh {inside}:22"), path  # noqa: SLF001
        assert script._life_hits(path, f"the range {inside[:-2]}0/25") != [], path  # noqa: SLF001
    for line in ("172.31." + "10.44", "172.16.0.0/12", "the docker range 172.17.0.1", "v172.31." + "9.44"):
        assert script._life_hits("tests/x.py", line) == [], line  # noqa: SLF001
    assert script._life_hits("docs/maintainers/ci.md", inside), "no path is exempt from the lab's own subnets"  # noqa: SLF001
    assert all(inside not in what for _, what in script._life_hits("tests/x.py", inside))  # noqa: SLF001
    assert script._denied(script._denylist_path()) == (), "a subnet line is not a term: its text is never searched for"  # noqa: SLF001


def test_a_range_or_constant_that_is_nobodys_layout_passes():
    script = _script()
    for line in ('("10.0.0.0/8", "192.168.0.0/16")', "a private address such as 10.0.0.1",
                 "host.docker.internal is 192.168.65.254", "rooms take 10.250.0.0/16", "a placeholder 10.255.255.7",
                 "the example block 10.123.0.0/24", "an example host 10.123.0.10:8006",
                 "version 1.10.0.1.5", "v110.0.0.1"):
        assert script._life_hits("core/x.py", line) == [], line  # noqa: SLF001
    assert script._life_hits("core/x.py", "10.0.0." + "12/32"), "a range is judged whole, never by its first address"  # noqa: SLF001
    assert all(reason.strip() for reason in script.LAN_CONSTANTS.values()), "every constant says why it is nobody's layout"


def test_no_path_is_exempt_from_the_sweep():
    script = _script(STAND_IN)
    assert not hasattr(script, "PRIVATE_PATHS"), "the repository is public, so nothing is kept back"
    for path in ("docs/design/p3-prototype.html", "docs/maintainers/README.md", "plugins/x/README.md", ".github/workflows/ci.yml",
                 "tools/x.py", "deploy/x.sh", "config/x.json"):
        assert len(script._life_hits(path, f"{LAN} {HOST}")) == 2, f"{path} is swept for the lab's layout too"  # noqa: SLF001
        assert len(script._life_hits(path, f"{STAND_IN} {MAILBOX}")) == 2, f"{path} is swept for personal data"  # noqa: SLF001


def test_a_file_carries_only_the_categories_listed_for_it(monkeypatch):
    script = _script(STAND_IN)
    assert script.ALLOWED_HITS == {}, "nothing in the tree is exempt: a listed file needs its reason here"
    listed = "config/plugins/checked/example.json"
    monkeypatch.setattr(script, "ALLOWED_HITS", {listed: (frozenset({script.DENIED, script.HOST}),
                                                          "a synthetic entry, to hold the mechanism")})
    assert script._life_hits(listed, f'"repository": "{STAND_IN}-labs/x", "host": "{HOST}.home.arpa"') == []  # noqa: SLF001
    assert script._life_hits(listed, f"mail {MAILBOX} at {LAN}"), "the rest of the rule still binds that file"  # noqa: SLF001
    assert script._life_hits("config/other.json", HOST), "the hit is listed for that file, not everywhere"  # noqa: SLF001


def _denylisted(tmp_path, monkeypatch, text):
    listed = tmp_path / "denied.txt"
    listed.write_text(text, encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_SCRUB_DENYLIST", str(listed))
    return _script()


def test_the_local_denylist_refuses_its_terms_and_never_prints_any_part_of_a_line(tmp_path, monkeypatch):
    script = _denylisted(tmp_path, monkeypatch, "# a comment line\nnote: Quillford Systems\nlabel: Brackenmoor\n\nNettlefield\n"
                                                "Harrowgate: Labs\n")
    for path in ("core/x.py", "tests/x.py", "docs/x.html"):
        hits = script._life_hits(path, "one\nthe Brackenmoor sign and quillford\n  systems\nnettlefield\nat Harrowgate: Labs")  # noqa: SLF001
        assert [what.split(" (column")[0] for _, what in hits] == [script.DENIED] * 4, path
        assert [line for line, _ in hits] == [2, 2, 4, 5]
        assert not any(word in what.lower() for _, what in hits
                       for word in ("brackenmoor", "quillford", "nettlefield", "harrowgate", "labs", "note", "label"))
    assert script._life_hits("core/x.py", "Brackenmoorish and xquillford systems") == []  # noqa: SLF001
    assert script._life_hits("core/x.py", "Harrowgate alone, and Labs alone") == [], "a prefix not in the labels is part of the term"  # noqa: SLF001


def test_no_denylist_means_only_the_rules_in_the_tree(tmp_path, monkeypatch, capsys):
    """A named list that gives no terms refuses the whole sweep: test_no_identity_fails_closed.py."""
    monkeypatch.delenv("OPENASSIST_SCRUB_DENYLIST", raising=False)
    script = _script()
    script.REPO = tmp_path
    assert script._life_hits("core/x.py", "Brackenmoor") == []  # noqa: SLF001
    assert script._life_hits("core/x.py", f"mail {MAILBOX}")  # noqa: SLF001
    assert capsys.readouterr().err == "", "no denylist at the default place is an ordinary checkout"


def test_a_tracked_denylist_is_itself_a_hit(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_SCRUB_DENYLIST", str(tmp_path / "absent.txt"))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "scrub-denylist.txt").write_text("label: Brackenmoor\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-f", "scrub-denylist.txt"], check=True)
    script = _script()
    script.REPO = tmp_path
    hits = script.scan()
    assert len(hits) == 1 and "the local denylist itself" in hits[0] and "Brackenmoor" not in hits[0]


def test_a_co_author_or_sign_off_names_its_author_as_they_chose():
    script = _script(name="zinnia unrelated", host=None)
    lines = ("Co-authored-by: someone-1 <42+someone-1@users.noreply.github.com>",
             "Co-authored-by: Quintessa Vale <quintessa@example-mail.test>", "Signed-off-by: Q V <q@v.example>",
             "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>", "Signed-off-by: dependabot[bot] <support@github.com>")
    assert script.message_hits("[fix] x\n\n" + "\n".join(lines) + "\n") == []


def test_a_trailer_still_meets_the_private_list():
    script = _script(name="quintessa vale", host=None)
    assert script.message_hits("[fix] x\n\nSigned-off-by: Quintessa Vale <qv@example.org>\n")
    assert script.message_hits("[fix] x\n\nSigned-off-by: Bob Ray <bob@example.org>\n") == []
    assert script.message_hits("[fix] x\n\nSigned-off-by: Valerie Quint <vq@example.org>\n") == []


def test_a_github_handle_at_its_own_no_reply_address_is_its_public_profile():
    script = _script(name="quintessa", host=None)
    at = "@users.noreply." + "github.com"
    assert script.message_hits(f"[fix] x\n\nCo-authored-by: quintessa <42+quintessa{at}>\n") == []
    assert script.message_hits(f"[fix] x\n\nCo-authored-by: quintessa <42+someone{at}>\n")
    assert script.message_hits(f"[fix] x\n\nCo-authored-by: Quintessa Vale <42+quintessa{at}>\n")
    assert script.message_hits(f"[fix] merged by quintessa\n\nCo-authored-by: quintessa <42+quintessa{at}>\n")
    assert script.message_hits(f"[fix] x\n\nCo-authored-by: quintessa <quintessa{at}>\n") == []   # the pre-2017 form


def test_only_a_real_github_handle_at_github_itself_passes_as_a_profile():
    script = _script(name="quintessa", host=None)
    at = "@users.noreply." + "github.com"
    for fake in ("-quintessa", "quintessa-", "quintessa--x", "q" * 40 + "-quintessa"):
        assert script.message_hits(f"[fix] x\n\nCo-authored-by: {fake} <42+{fake}{at}>\n"), fake
    dotless = "@users.noreply.g" + "\u0131" + "thub.com"       # a look-alike letter that folds into i without re.ASCII
    assert script.message_hits(f"[fix] x\n\nCo-authored-by: quintessa <42+quintessa{dotless}>\n")
    assert script.message_hits(f"[fix] x\n\nCo-authored-by: qu\u0130ntessa <42+quintessa{at}>\n")
    assert script.message_hits(f"[fix] x\n\nCo-authored-by: quintessa[bot] <42+quintessa[bot]{at}>\n") == []


def test_a_trailer_meets_the_private_hosts():
    script = _script(host="tallowmere")
    assert script.message_hits("[fix] x\n\nCo-authored-by: bot <bot@tallowmere.example>\n")


def test_an_empty_trailer_does_not_swallow_the_lines_after_it():
    script = _script(host=None)
    assert script.message_hits(f"[fix] x\n\nContact {MAILBOX}\n")
    assert script.message_hits(f"[fix] x\n\nSigned-off-by:\n\nContact {MAILBOX}\n")


def test_a_message_is_swept_like_shipped_code_and_never_repeats_the_value():
    script = _script(STAND_IN, host=None)
    hits = script.message_hits(f"[fix] measured by {STAND_IN.title()}\n\nfrom {LAN} by {MAILBOX}\n")
    assert len(hits) >= 3, hits
    assert not any(STAND_IN in h.lower() or LAN in h or MAILBOX in h for h in hits)


def _tgz(*members: tuple[str, bytes], mtime: float = 1767225600, uid: int = 0, uname: str = "root",
         pax: dict[str, str] | None = None, gzip_mtime: int = 0) -> bytes:
    import gzip
    import io
    import tarfile
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, body in members:
            info = tarfile.TarInfo(path)
            info.size, info.mtime, info.uid, info.uname, info.pax_headers = len(body), mtime, uid, uname, dict(pax or {})
            tar.addfile(info, io.BytesIO(body))
    return gzip.compress(out.getvalue(), mtime=gzip_mtime)


def test_an_archive_written_clean_passes():
    assert _script(host=None)._archive_hits("tests/x/a.tgz", _tgz(("plugin.json", b'{"name": "widgets"}'))) == []  # noqa: SLF001


def test_an_archive_keeps_the_machine_the_day_and_the_account_that_wrote_it_and_each_is_refused():
    script = _script(host=None)
    cases = {
        "an extended attribute of the machine that wrote it": _tgz(("a", b""), pax={"LIBARCHIVE.xattr.com.apple.provenance": "AQ"}),
        "a member stamped with the time it was built": _tgz(("a", b""), mtime=1793945518.44),
        "a machine user's id": _tgz(("a", b""), uid=501),
        "a gzip header stamped with the time it was written": _tgz(("a", b""), gzip_mtime=1793945518),
    }
    for what, data in cases.items():
        assert what in script._archive_hits("tests/x/a.tgz", data), what  # noqa: SLF001


def test_an_archives_member_is_swept_like_a_file_and_never_repeats_the_value():
    script = _script(STAND_IN, host=None)
    hits = script._archive_hits("tests/x/a.tgz", _tgz(("notes.md", f"by {STAND_IN.title()}".encode()), uname=STAND_IN))  # noqa: SLF001
    assert hits and not any(STAND_IN in hit.lower() for hit in hits), hits


def test_an_archive_must_carry_only_what_a_fixture_writer_pins():
    script = _script(host=None)
    cases = {
        "a machine user's id": _tgz(("a", b""), uid=1000),
        "a machine user's name": _tgz(("a", b""), uname="someone"),
        "a member stamped with the time it was built": _tgz(("a", b""), mtime=1700000000),
        "a header field the writing machine added": _tgz(("a", b""), pax={"comment": "0" * 40}),
    }
    for what, data in cases.items():
        assert what in script._archive_hits("tests/x/a.tgz", data), what  # noqa: SLF001


def test_an_archive_inside_an_archive_is_opened_and_one_too_deep_is_refused():
    script = _script(host=None)
    inner = _tgz(("a", b""), uid=501)
    assert "a machine user's id" in script._archive_hits("tests/x/a.tgz", _tgz(("inner.tgz", inner)))  # noqa: SLF001
    deep = _tgz(("l1.tgz", _tgz(("l2.tgz", _tgz(("a", b""))))))
    assert "an archive nested too deep to sweep" in script._archive_hits("tests/x/a.tgz", deep)  # noqa: SLF001


def test_a_binary_is_swept_for_its_text_and_an_image_for_its_metadata_chunks():
    import struct
    import zlib
    script = _script(host=None)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"\0" * 13) + chunk(b"tEXt", b"Author\0x") + chunk(b"IEND", b"")
    assert "an image chunk that keeps metadata (text, a time or EXIF)" in script._binary_hits("x.png", png)  # noqa: SLF001
    blob = b"\x00\xff" + f"mail {MAILBOX}".encode() + b"\xfe\x00"
    hits = script._binary_hits("x.bin", blob)  # noqa: SLF001
    assert hits and not any(MAILBOX in h for h in hits), hits


def _tree(tmp_path, monkeypatch, files: dict[str, str], links: dict[str, str] | None = None):
    for name, body in files.items():
        (tmp_path / name).write_text(body)
    for name, target in (links or {}).items():
        (tmp_path / name).symlink_to(target)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    script = _script(host=None)
    monkeypatch.setattr(script, "REPO", tmp_path)
    return script


def test_a_symlink_is_never_read_through_and_one_leaving_the_tree_is_refused(tmp_path, monkeypatch):
    secret = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    secret.write_text(f"by {MAILBOX}\n")
    script = _tree(tmp_path, monkeypatch, {"ok.md": "fine\n"}, {"inside.md": "ok.md", "leak.md": str(secret)})
    hits = script.scan()
    assert hits == ["  leak.md  a symlink that points outside the tree"], hits


def test_a_tree_hit_names_the_place_and_the_category_never_the_value(tmp_path, monkeypatch):
    address = "someone" + "@" + "example-corp.io"
    script = _tree(tmp_path, monkeypatch, {"notes.md": f"one\nwrite to {address}\n"})
    hits = script.scan()
    assert hits == ["  notes.md:2  an address outside the reserved domains"], hits
