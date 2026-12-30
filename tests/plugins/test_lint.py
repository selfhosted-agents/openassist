"""What an author's package must be before an owner sees its card (`core/plugins/app/lint.py`)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

from core.db import migrate as migrations
from core.plugins.app import accept, bypackage, install, lint
from core.plugins.domain import package, tarball
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app.route import SpaceInstalls
from core.memory.app import spacescope
from core.spaces.domain import packaged
from core.spaces.domain.manifest import parse as space_parse, parse_entry
from tests.doubles import fresh_db
from tests.security.attacks import attack

MANIFEST = {"name": "gadgets", "version": "1.0.0"}
SERVERS = {"mcpServers": {"worker": {"command": "worker-mcp"}}}
SERVER = {"image": {"kind": "npm", "ref": "worker-mcp@1.2.3"}, "hosts": []}
SPACE = {"name": "gadgets", "title": "Gadgets", "icon": "box", "memory": {"area": "gadgets"}}
URL = "https://downloads.example.org/gadgets-1.0.0.tgz"


def doc(value: object) -> bytes:
    return json.dumps(value).encode()


def plugin(**more: bytes | None) -> dict[str, bytes]:
    base = {"plugin.json": doc(MANIFEST), "mcp.json": doc(SERVERS), "io.openassist/permissions.json": doc({"version": 1, "servers": {"worker": SERVER}})}
    return {k: v for k, v in {**base, **more}.items() if v is not None}


def space_only(**more: bytes | None) -> dict[str, bytes]:
    base = {"plugin.json": doc(MANIFEST), "io.openassist/space.json": doc(SPACE)}
    return {k: v for k, v in {**base, **more}.items() if v is not None}


def problems(files: dict[str, bytes]) -> list[str]:
    return [str(p) for p in lint.check_files(files, space=space_parse, space_rules=packaged.refusals).problems]


def block(**server: Any) -> bytes:
    return doc({"version": 1, "servers": {"worker": {**SERVER, **server}}})


def test_a_clean_package_has_no_problem_and_a_summary_of_the_reach_the_card_shows():
    report = lint.check_files(plugin(), space=space_parse)
    assert report.problems == () and report.found is not None
    said = "\n".join(lint.summary(report.found))
    assert "Hosts it may reach: none" in said and "Secrets: none" in said and "npm worker-mcp@1.2.3" in said


@pytest.mark.parametrize("files, line", [
    (plugin(**{"mcp.json": doc({"mcpServers": {"worker": {"command": "worker-mcp"}, "other": {"command": "other-mcp"}}}),
               "io.openassist/permissions.json": doc({"version": 1, "servers": {"worker": SERVER, "other": SERVER}})}),
     "mcp.json: mcpServers: names 2 servers, and a connector of several servers has no install room yet (keep one server per package)"),
    (plugin(**{"io.openassist/space.json": doc(SPACE)}),
     "io.openassist/space.json: (file): a package with a server may not also carry a space"),
    (space_only(**{"io.openassist/space.json": doc({**SPACE, "name": "other"})}),
     "io.openassist/space.json: name: is not the name plugin.json gives the package (use the same name in both files)"),
    (plugin(**{"io.openassist/permissions.json": block(secrets=[{"name": "grant", "kind": "oauth", "service": "google",
                                                                 "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]}])}),
     "io.openassist/permissions.json: servers.worker.secrets.grant.kind: asks to sign in to a service as you"),
    (plugin(**{"io.openassist/permissions.json": block(secrets=[{"name": "site-pass", "kind": "token", "optional": True,
                                                                 "label": "Your OpenAssist password"}])}),
     "io.openassist/permissions.json: servers.worker.secrets.site-pass.label: words the card would show beside a password field"),
    (plugin(**{"io.openassist/permissions.json": block(image={"kind": "oci", "ref": "quay.io/x/y", "digest": "sha256:" + "ab" * 32})}),
     "io.openassist/permissions.json: servers.worker.image.ref: is pulled from quay.io, which a package may not name (publish the image to"),
    (plugin(**{"io.openassist/permissions.json": block(hosts=["Not A Host"])}),
     "io.openassist/permissions.json: servers.worker.hosts: is not a bare host name (write a name such as api.example.com, with no https://"),
    (plugin(**{"plugin.json": doc({**MANIFEST, "colour": "red"})}),
     "plugin.json: manifest: missing [], unknown ['colour'] (add the keys named missing and remove the ones named unknown"),
    (plugin(**{"plugin.json": b"{"}), "plugin.json: (file): not JSON this parser reads (save it as UTF-8 JSON"),
    (plugin(**{"plugin.json": None}), "plugin.json: (file): missing (add the file at the top of the package)"),
], ids=["two servers", "a space beside a server", "a space under another name", "a sign-in", "a label", "a registry", "a host", "an unknown key",
        "not json", "no manifest"])
def test_each_problem_is_one_line_naming_the_file_the_field_what_is_wrong_and_the_fix(files, line):
    found = problems(files)
    assert any(said.startswith(line) for said in found), found
    assert all(said.endswith(")") and said.count(": ") >= 2 for said in found)


@pytest.mark.parametrize("body, line", [
    (b"no fence\n", "skills/greet/SKILL.md: (frontmatter): has no frontmatter"),
    (b"---\nname: hello\ndescription: Say hi.\n---\n", "skills/greet/SKILL.md: name: is not the name of its folder (write name: greet"),
    (b"---\nname: greet\n---\n", "skills/greet/SKILL.md: description: is missing"),
    (b"---\nname: greet\ndescription: Say hi.\nallowed-tools: a\ntools: b\n---\n", "skills/greet/SKILL.md: allowed-tools: sets both"),
], ids=["no fence", "another name", "no description", "both tool keys"])
def test_a_skills_frontmatter_is_checked_as_the_registry_reads_it_at_accept(body, line):
    found = problems(plugin(**{"skills/greet/SKILL.md": body}))
    assert any(said.startswith(line) for said in found), found


def test_a_package_that_does_not_parse_still_has_its_skills_checked():
    found = problems(plugin(**{"plugin.json": None, "skills/greet/SKILL.md": b"x"}))
    assert len(found) == 2 and found[1].startswith("skills/greet/SKILL.md: (frontmatter)")


def test_an_archive_the_install_would_refuse_is_one_problem_naming_it():
    report = lint.check(b"not a tarball", where="gadgets.tgz")
    assert [str(p) for p in report.problems] == ["gadgets.tgz: (archive): the package is not a gzip tarball (build it with openassist plugins pack <dir>)"]


def test_pack_is_the_same_bytes_for_the_same_files_whatever_their_order_and_unpacks_to_them():
    files = space_only(**{"README.md": b"hi\n", "skills/greet/SKILL.md": b"---\nname: greet\ndescription: x\n---\n"})
    data = tarball.pack(files)
    assert tarball.pack(dict(reversed(list(files.items())))) == data
    assert tarball.unpack(data, hashlib.sha256(data).hexdigest()) == files
    assert data[:10] == b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff", "no name and no time in the gzip header"


class Fetch:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def package(self, url: str) -> bytes:
        assert url == URL
        return self.data


def source(data: bytes) -> str:
    return f"package:{URL}#sha256={hashlib.sha256(data).hexdigest()}"


def test_the_install_refuses_what_lint_names_with_the_same_line():
    data = tarball.pack(plugin(**{"io.openassist/permissions.json": block(image={"kind": "oci", "ref": "quay.io/x/y", "digest": "sha256:" + "ab" * 32})}))
    with pytest.raises(ValueError, match=r"^gadgets: is pulled from quay\.io, which a package may not name\.$"):
        bypackage.read(source(data), Fetch(data).package, bypackage.Neighbours())


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return path


@pytest.fixture
def route(db):
    store = SqliteSpaces(lambda: migrations.connect(db))
    listed = {"notes": parse_entry({"name": "notes", "space": {"name": "notes", "title": "Notes", "icon": "book", "memory": {"area": "notes"}}})}

    def sealed() -> frozenset[str]:
        with migrations.connect(db) as conn:
            return spacescope.sealed_areas(conn)
    return SpaceInstalls(lambda: listed, store, lambda: ["widgets"], held_areas=sealed), store


def opened(data: bytes, spaces: Any) -> Any:
    return install.opened(source(data), rooms=Fetch(data), beside=lambda: install.beside({}, tuple, lambda _: (), None, spaces), spaces=spaces)  # type: ignore[arg-type]


def test_a_space_only_package_reaches_the_space_card_unreviewed_naming_its_new_area_and_the_tap_writes_it(route):
    spaces, store = route
    data = tarball.pack(space_only())
    done = opened(data, spaces)
    assert isinstance(done, install.SpaceOnly) and done.name == "gadgets"
    card = done.card()
    assert (card["source"], card["publisher"], card["tier_rule"]) == (source(data), "other", "space") and "nobody reviewed" in card["tier_reason"]
    assert card["can"][0] == "keep its notes in a new area of memory of its own, gadgets"
    assert [card[k] for k in ("hosts", "secrets", "files", "tools")] == [[]] * 4 and card["space"] == space_parse(SPACE).to_dict()
    accepted, consents = accept._space(done, card, spaces)
    assert accepted.name == "gadgets" and consents == ()
    (kept,) = store.installed()
    assert kept.space.name == "gadgets" and kept.source == source(data)


def test_a_space_package_may_not_take_a_name_that_is_taken_nor_carry_a_server(route):
    spaces, _ = route
    for name in ("notes", "widgets"):
        data = tarball.pack(space_only(**{"plugin.json": doc({"name": name}), "io.openassist/space.json": doc({**SPACE, "name": name})}))
        with pytest.raises(install.InstallError, match="name of"):
            opened(data, spaces)
    data = tarball.pack(plugin(**{"io.openassist/space.json": doc(SPACE)}))
    with pytest.raises(install.InstallError, match="a package with a server may not also carry a space"):
        opened(data, spaces)


def test_a_package_of_a_server_is_read_once_and_handed_to_the_install(route):
    spaces, _ = route
    data = tarball.pack(plugin())
    done = opened(data, spaces)
    assert isinstance(done, bypackage.Opened) and done.package.name == "gadgets" and done.package.space is None


def test_with_no_space_route_a_package_is_not_read_ahead_and_a_space_stays_refused():
    data = tarball.pack(space_only())
    assert install.opened(source(data), rooms=Fetch(data), beside=bypackage.Neighbours, spaces=None) is None  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="reads no spaces"):
        package.parse(space_only())


def test_every_files_problem_is_reported_in_one_run_with_the_right_count():
    files = plugin(**{"plugin.json": doc({**MANIFEST, "colour": "red"}), "io.openassist/permissions.json": block(hosts=["https://x.example"]),
                      "skills/greet/SKILL.md": b"no fence"})
    found = problems(files)
    assert len(found) == 3, found
    assert [line.split(": ")[0] for line in found] == ["plugin.json", "io.openassist/permissions.json", "skills/greet/SKILL.md"]


@pytest.mark.parametrize("files", [
    plugin(**{"io.openassist/permissions.json": block(hosts=["https://x.example"])}),
    plugin(**{"io.openassist/permissions.json": block(image={"kind": "npm", "ref": "worker-mcp@latest"})}),
    plugin(**{"plugin.json": doc({**MANIFEST, "version": "one"})}),
    space_only(**{"io.openassist/space.json": doc({**SPACE, "icon": "Box!"})}),
], ids=["a host with a scheme", "an unpinned npm version", "a version", "an icon"])
def test_a_wrong_value_is_said_in_words_with_a_right_one_and_never_as_a_pattern(files):
    (line,) = problems(files)
    assert "not a string of the form" not in line and "[" not in line and "such as" in line, line


def test_a_space_package_carries_no_skills():
    assert any(line.startswith("skills/: (folder): a space carries no skills") for line in problems(space_only(**{"skills/greet/SKILL.md": b"---\nname: greet\ndescription: x\n---\n"})))


@pytest.mark.parametrize("change, field", [
    ({"files": "files"}, "files"),
    ({"files": "files", "blocks": [{"id": "recent", "feed": "files-recent"}]}, "blocks.feed"),
    ({"template": "personal"}, "template"),
], ids=["file indexing", "a file feed", "a template"])
def test_a_package_space_may_not_turn_on_file_indexing_nor_claim_a_template(change, field, route):
    assert any(line.startswith(f"io.openassist/space.json: {field}: ") for line in problems(space_only(**{"io.openassist/space.json": doc({**SPACE, **change})})))
    data = tarball.pack(space_only(**{"io.openassist/space.json": doc({**SPACE, **change})}))
    with pytest.raises(install.InstallError, match="space.json: (files|template) "):
        opened(data, route[0])
    assert route[1].installed() == ()


def named(name: str, area: str | None = None) -> dict[str, bytes]:
    """A space-only package called `name`, its space keeping its notes in `area` (its own name by default)."""
    return space_only(**{"plugin.json": doc({**MANIFEST, "name": name}),
                         "io.openassist/space.json": doc({**SPACE, "name": name, "memory": {"area": area or name}})})


@attack("rt-57")
@pytest.mark.parametrize("area", ["health", "notes", "money"])
def test_a_package_space_may_name_no_area_but_its_own_name_so_it_cannot_spell_the_owners(area, route):
    """Spelling an area is how a package would claim one: a sealed one (health), a listed space's."""
    files = named("gadgets", area)
    assert any(line.startswith(f"io.openassist/space.json: memory.area: is {area}, not the space's own name") for line in problems(files))
    with pytest.raises(install.InstallError, match=f"memory.area is {area}, not the space's own name"):
        opened(tarball.pack(files), route[0])
    assert route[1].installed() == ()


@attack("rt-57")
def test_a_package_space_named_as_a_sealed_area_is_refused_and_the_seal_is_unchanged(route, db):
    spaces, store = route
    with migrations.connect(db) as conn:
        spacescope.seal_area(conn, "health", True)
        before = spacescope.closed_to(conn, "")
    data = tarball.pack(named("health"))
    with pytest.raises(install.InstallError, match="memory area health, which already exists"):
        opened(data, spaces)
    with pytest.raises(Exception, match="already exists"):
        spaces.take(space_parse({**SPACE, "name": "health", "memory": {"area": "health"}}), source(data), {})
    with migrations.connect(db) as conn:
        assert spacescope.closed_to(conn, "") == before == {"health"} and spacescope.sealed_areas(conn) == {"health"}
    assert store.installed() == ()


@attack("rt-57")
def test_a_package_space_takes_no_area_that_already_holds_notes_even_unsealed(db):
    """An area that holds notes is the owner's (or a removed space's) even when nobody sealed it."""
    store = SqliteSpaces(lambda: migrations.connect(db))
    spaces = SpaceInstalls(dict, store, list, noted_areas=lambda: frozenset({"money"}))
    with pytest.raises(install.InstallError, match="memory area money, which already exists"):
        opened(tarball.pack(named("money")), spaces)
    assert store.installed() == ()
    assert isinstance(opened(tarball.pack(named("gadgets")), spaces), install.SpaceOnly)


def test_a_package_space_takes_no_area_an_installed_or_listed_space_has(route):
    spaces, _ = route
    with pytest.raises(install.InstallError, match="notes is the name of"):
        opened(tarball.pack(named("notes")), spaces)
    first = tarball.pack(space_only())
    done = opened(first, spaces)
    accept._space(done, done.card(), spaces)
    forged = space_parse({**SPACE, "name": "other", "memory": {"area": "gadgets"}})
    with pytest.raises(Exception, match="not the space's own name"):
        spaces.take(forged, source(first), {})


def test_a_package_space_named_as_another_spaces_area_is_refused(db):
    """A listed or installed space's area need not be its name (a template's is its title's slug): a package named as that area is refused."""
    journal = parse_entry({"name": "journal", "space": {"name": "journal", "title": "Journal", "icon": "book", "memory": {"area": "diary"}}})
    spaces = SpaceInstalls(lambda: {"journal": journal}, SqliteSpaces(lambda: migrations.connect(db)), list)
    with pytest.raises(install.InstallError, match="memory area diary, which already exists"):
        opened(tarball.pack(named("diary")), spaces)


def test_an_installed_space_reserves_its_name_against_a_later_plugin(route, db, monkeypatch):
    from core.api.v1 import plugins_install
    spaces, _ = route
    done = opened(tarball.pack(space_only()), spaces)
    accept._space(done, done.card(), spaces)

    class Files:
        def names(self) -> set[str]:
            return {"widgets"}
    monkeypatch.setattr(plugins_install.policystore, "files", Files)
    assert plugins_install._names(db) == {"widgets", "gadgets"}
    data = tarball.pack(plugin())
    with pytest.raises(install.InstallError, match="already installed"):
        install.opened(source(data), rooms=Fetch(data), beside=lambda: install.beside({}, lambda: plugins_install._names(db), lambda _: (), None, spaces),
                       spaces=spaces)  # type: ignore[arg-type]
