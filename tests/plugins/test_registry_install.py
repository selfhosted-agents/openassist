"""An install by registry name (`docs/specs/plugins.md`, PNP-24 part three)."""

from __future__ import annotations

import pytest

from core.plugins.app import byname, install, roomspec
from core.plugins.domain import entryspec, infer, installcard, origin, registry_entry, risk
from core.plugins.domain.block import parse_entry
from core.workload.canonical import sha256_of
from core.plugins.domain.image import Image, ImageKind
from core.plugins.domain.infer import KnownHosts, Service
from core.plugins.domain.launch import one as one_launch
from core.plugins.domain.registry import Resolved, ResolveError
from core.plugins.domain.workload_spec import Tier
from core.plugins.ports import VaultUnavailable
from core.rooms.app.images import CLOSURE_DIR
from tests.plugins.test_install_room import REPO, World, entry_raw
from tests.plugins.test_registry_resolve import ARGUMENTS, FLEET, QUIET, WITH_SECRET, changed, recorded
from tests.security.attacks import attack

PROGRAM = "dist/index.js"
ADEU = "/mcp/node_modules/@adeu/mcp-server/dist/index.js"


@pytest.fixture
def world(tmp_path) -> World:
    held = World(tmp_path)
    held.records = {QUIET: recorded(QUIET), WITH_SECRET: recorded(WITH_SECRET), FLEET: recorded(FLEET)}
    held.bins = {"adeu": PROGRAM}
    return held


def staged(world: World) -> dict:
    (event,) = [e for e in world.events if e[0] == "stage"]
    return event[2]


def test_a_registry_name_goes_through_the_install_room_and_ends_in_the_card_a_checked_name_does(world):
    steps: list[str] = []
    done = world.run("registry:ai.adeu/adeu", steps=steps)
    assert world.kinds() == ["record", "pull", "stage", "mint", "start", "stop", "clear", "release"] and steps == list(install.STEPS)
    assert world.events[1] == ("pull", Image(ImageKind.NPM, "@adeu/mcp-server@1.7.1"))
    assert done.source == "registry:ai.adeu/adeu" and done.entry.name == "adeu" and done.entry.block.servers[0].image == world.events[1][1]


def test_the_install_room_is_the_staged_sources_alone_with_no_host_no_secret_and_no_mount_and_the_staged_digest_is_the_specs_manifest(world):
    done = world.run("registry:ai.2kw/mcp-server")
    raw = staged(world)
    (start,) = [e for e in world.events if e[0] == "start"]
    posted = start[1]
    assert (posted.hosts, posted.secret_names, posted.mounts, posted.image) == ((), (), (), "")
    assert posted.workload == sha256_of(raw) == done.source_digest == done.spec.pins.manifest
    assert posted == roomspec.install_room(parse_entry(raw), sha256_of(raw)).spec and posted.plugin == "2kw-mcp-server"
    assert posted.command == ("node", "/mcp/node_modules/@2kw/ai-mcp-server/dist/index.js") and dict(posted.env) == {}


@attack("rt-57")
def test_the_spec_is_the_floor_whatever_the_profile_says_and_every_field_the_card_shows_was_inferred(world):
    done = world.run("registry:ai.adeu/adeu")
    assert done.spec.tier is Tier.HIGH and done.assessment.tier is Tier.HIGH
    assert done.assessment.inferred == infer.MARKS and set(done.assessment.inferred) == {"directions", "hosts", "scopes", "secrets"}
    world.profile = risk.Profile.from_dict(
        {"version": 1, "maintained_within_days": 365, "rows": [{"name": "all-low", "when": {}, "tier": "low", "reason": "the owner's profile"}]})
    low = world.run("registry:ai.adeu/adeu")
    assert low.spec.tier is Tier.HIGH and low.assessment.floored is True and "inferred, not declared" in low.assessment.reason
    # The checked list's entries are not inferred: the same profile gives them its own answer.
    assert world.run().spec.tier is Tier.LOW


def test_the_spec_names_the_package_the_program_and_that_the_registry_is_where_it_came_from_and_nothing_in_it_was_reviewed(world):
    spec = world.run("registry:ai.adeu/adeu").spec
    assert spec.image.to_dict() == {"kind": "npm", "ref": "@adeu/mcp-server@1.7.1"}
    assert spec.launch.command == "node" and spec.launch.args == (ADEU,) and spec.launch.env == ()
    assert "registry as ai.adeu/adeu" in spec.caveat and "nothing in it was reviewed" in spec.caveat and "checked list" not in spec.caveat
    assert spec.identity.name == "adeu" and spec.identity.version == "1.7.1" and spec.egress == () and spec.secret_names == ()


def test_the_spec_records_where_it_came_from_and_a_checked_install_records_the_list(world):
    """The origin is sealed in the spec (the digest covers it)."""
    registry_spec, checked_spec = world.run("registry:ai.adeu/adeu").spec, world.run().spec
    assert registry_spec.origin == "registry:ai.adeu/adeu" and checked_spec.origin == "checked:widgets"
    assert registry_spec.to_dict()["origin"] == "registry:ai.adeu/adeu" and registry_spec.identity.digest != checked_spec.identity.digest


def test_the_records_description_is_sealed_in_the_spec_as_one_clean_line_of_at_most_a_hundred_characters(world):
    """The tool catalogue says what each plugin is for from this line."""
    def say(text):
        world.records[QUIET] = changed(QUIET, lambda server: server.update(description=text))
        return world.run("registry:ai.adeu/adeu").spec

    plain = say("Automated DOCX Redlining Engine")
    assert plain.summary == "Automated DOCX Redlining Engine" and plain.to_dict()["summary"] == plain.summary
    messy = say("Edit\x1b[31m Word\u202e files and more " + "word " * 60 + "\nsecond line")
    assert messy.summary.startswith("Edit[31m Word files and more word") and 1 < len(messy.summary) <= 100, "the record's first line, with no control character"
    assert messy.summary.endswith("…") and all(c.isprintable() for c in messy.summary), "a cut says it is one"
    assert say("Mail tools" + "".join(chr(0xE0100 + n) for n in range(18))).summary == "Mail tools", "characters that draw nothing are not sealed"
    assert plain.identity.digest != say("Another sentence").identity.digest, "the digest covers it"


def test_the_card_quotes_the_summary_the_install_seals_so_the_owner_sees_what_the_model_will_see(world):
    done = world.run("registry:ai.adeu/adeu")
    card = done.card()
    assert card["summary"] == done.spec.summary == "Automated DOCX Redlining Engine"
    assert 'What it says it is for (the server\'s own words, quoted): "Automated DOCX Redlining Engine"' in installcard.text(card)
    checked = world.run().card()
    assert "summary" not in checked and "says it is for" not in installcard.text(checked), "the list's own connectors seal none, and the card says none"


def test_a_record_with_no_description_seals_no_summary_and_a_checked_install_seals_none_either(world, tmp_path):
    world.records[QUIET] = changed(QUIET, lambda server: server.pop("description"))
    bare = world.run("registry:ai.adeu/adeu").spec
    assert bare.summary == "" and "summary" not in bare.to_dict(), "no `(no description)` placeholder is kept as if it were one"
    (tmp_path / "list").mkdir()
    listed = World(tmp_path / "list", raw={**entry_raw(), "blurb": "Widgets and their issues."}).run()
    assert listed.entry.blurb and listed.spec.summary == "", "the list's one line is read from the list, never sealed into a spec"


def test_a_record_with_no_description_takes_the_one_line_its_server_said_when_it_started_and_the_records_own_words_win(world, tmp_path):
    """A registry record often has no description."""
    world.records[QUIET] = changed(QUIET, lambda server: server.pop("description"))
    world.said = "Redlines Word documents."
    done = world.run("registry:ai.adeu/adeu")
    assert done.spec.summary == done.entry.blurb == "Redlines Word documents." and done.card()["summary"] == "Redlines Word documents."
    again, _effects = entryspec.propose(done.entry, done.source_digest, done.tools, done.spec.pins.closure, done.spec.tier, done.origin)
    assert again == done.spec, "accept re-proposes from the entry, so the line must ride on it"
    world.records[QUIET] = recorded(QUIET)
    assert world.run("registry:ai.adeu/adeu").spec.summary == "Automated DOCX Redlining Engine", "the record's own words are kept when it has them"
    world.records[QUIET] = changed(QUIET, lambda server: server.pop("description"))
    world.said = ""
    assert world.run("registry:ai.adeu/adeu").spec.summary == "", "a server that says nothing seals nothing"
    (tmp_path / "list").mkdir()
    listed = World(tmp_path / "list")
    listed.said = "What the room said."
    assert listed.run().spec.summary == "" and listed.run().entry.blurb == "", "a checked connector's line is the list's, never the room's"


def test_a_reworded_description_is_the_same_source_so_it_offers_no_update(world):
    """The summary rides on the entry but is no part of what is staged or hashed: `source_digest` is what an update compares."""
    first = world.run("registry:ai.adeu/adeu")
    world.records[QUIET] = changed(QUIET, lambda server: server.update(description="Redline Word documents"))
    second = world.run("registry:ai.adeu/adeu")
    (one, two) = [event[2] for event in world.events if event[0] == "stage"]
    assert (first.spec.summary, second.spec.summary) == ("Automated DOCX Redlining Engine", "Redline Word documents")
    assert first.source_digest == second.source_digest == first.spec.pins.manifest == sha256_of(one) == sha256_of(two)
    assert one == two and "blurb" not in one


def test_the_card_shows_the_package_the_program_and_that_it_is_not_the_checked_lists(world):
    done = world.run("registry:ai.adeu/adeu")
    card = done.card()
    assert (card["source"], card["publisher"], card["tier"], card["version"]) == ("registry:ai.adeu/adeu", "other", "high", "1.7.1")
    assert card["inferred"] == list(infer.MARKS) and card["image"] == {"kind": "npm", "ref": "@adeu/mcp-server@1.7.1"}
    assert f"run node {ADEU} (npm @adeu/mcp-server@1.7.1; its dependencies are not reviewed)" in card["can"]
    text = installcard.text(card)
    assert "From the registry, not the checked list, high tier" in text and "Not declared by the connector, guessed" in text
    assert installcard.text(world.run().card()).startswith("Install widgets 1.0? From the checked list")


def test_a_secret_the_record_flags_is_a_typed_token_named_on_the_card_and_is_given_no_value_in_the_environment(world):
    done = world.run("registry:ai.2kw/mcp-server")
    assert [(s.name, s.kind.value, s.var) for s in done.spec.secrets] == [("ai-2kw-api-key", "token", "AI_2KW_API_KEY")]
    assert done.spec.launch.env == () and done.spec.egress == ()
    assert done.card()["secrets"] == [{"name": "ai-2kw-api-key", "kind": "token", "held": False}]


def test_hosts_come_from_the_known_list_by_the_whole_registry_name_and_from_nowhere_the_record_says(world):
    world.known = KnownHosts((Service("twokw", ("api.2kw.example",), (WITH_SECRET,)),))
    assert world.run("registry:ai.2kw/mcp-server").spec.egress == ("api.2kw.example",)
    assert world.run("registry:ai.adeu/adeu").spec.egress == (), "a name the list does not know is given no host"


def test_the_fixed_values_and_arguments_of_the_record_are_the_rooms_and_a_secret_variable_is_not_among_them(world):
    def edit(server):
        package = server["packages"][0]
        package["packageArguments"] = [{"type": "named", "name": "--transport", "value": "stdio"}, {"type": "positional", "value": "serve"}]
        package["environmentVariables"] = [{"name": "MODE", "value": "quiet"}, {"name": "LEVEL", "default": "info"},
                                           {"name": "API_KEY", "isSecret": True, "isRequired": True, "value": "ignored"}]
    world.records[QUIET] = changed(QUIET, edit)
    spec = world.run("registry:ai.adeu/adeu").spec
    assert spec.launch.args == (ADEU, "--transport", "stdio", "serve") and spec.launch.env == (("MODE", "quiet"),)
    assert [s.var for s in spec.secrets] == ["API_KEY"] and "ignored" not in str(spec.to_dict())


@pytest.mark.parametrize(("bins", "program"), [
    ({"adeu": "dist/index.js"}, ADEU),
    ({"whatever": "./cli.js"}, "/mcp/node_modules/@adeu/mcp-server/cli.js"),
    ({"mcp-server": "a.js", "other": "b.js"}, "/mcp/node_modules/@adeu/mcp-server/a.js"),
], ids=["the one", "the one, whatever it is called", "several, one named as the package is"])
def test_one_program_is_the_server_and_of_several_the_one_named_as_the_package_is(world, bins, program):
    world.bins = bins
    assert world.run("registry:ai.adeu/adeu").spec.launch.args == (program,)


@attack("rt-57")
@pytest.mark.parametrize(("bins", "says"), [
    ({}, "no program of its own"),
    ({"first": "a.js", "second": "b.js"}, "first, second"),
], ids=["none", "several and none is the package's"])
def test_a_package_with_no_program_or_with_several_and_none_its_own_installs_nothing_and_says_which(world, bins, says):
    world.bins = bins
    with pytest.raises(install.InstallError, match=says):
        world.run("registry:ai.adeu/adeu")
    assert world.kinds() == ["record", "pull"], "nothing is staged, ticketed or started for a package with no program to run"


def test_the_template_puts_the_closure_where_the_launch_names_it():
    """The launch names a file under the closure; a template that moved the closure would leave a room that cannot find its program."""
    assert registry_entry.CLOSURE == CLOSURE_DIR + "/node_modules"
    template = (REPO / "config" / "plugins" / "npm.Dockerfile").read_text(encoding="utf-8")
    assert f"WORKDIR {CLOSURE_DIR}\n" in template and "npm ci " in template


@pytest.mark.parametrize("bins", [{"x": "../outside.js"}, {"x": "/abs.js"}, {"x": "."}, {"x": ""}])
def test_a_program_that_is_not_a_file_inside_the_package_is_not_run(bins):
    found = Resolved("ai.adeu/adeu", "1.7.1", "t", "d", "active", Image(ImageKind.NPM, "@adeu/mcp-server@1.7.1"), (), (), "sha256:" + "0" * 64)
    with pytest.raises(ResolveError, match="not a file inside"):
        registry_entry.program(found, bins)


@pytest.mark.parametrize(("registry_name", "plugin"), [
    ("ai.2kw/mcp-server", "2kw-mcp-server"), ("io.github.github/github-mcp-server", "github-mcp-server"), ("ai.adeu/adeu", "adeu"),
    ("io.github.Some-One/My_Server.v2", "some-one-my-server-v2"), ("com.example.sub/x", "sub-x"), ("a/b", "a-b"),
    ("io.github.go/mongo-server", "go-mongo-server"), ("io.github.mongo/mongo-server", "mongo-server"),
    ("io.github.server/mcp-server", "mcp-server"), ("io.github.mcp/my-mcp-server", "my-mcp-server")])
def test_a_plugin_is_named_by_its_server_led_by_its_namespace_unless_the_name_has_it(registry_name, plugin):
    assert registry_entry.plugin_name(registry_name) == plugin


@pytest.mark.parametrize("registry_name", ["vault/vault", "install/install", "checked/checked", "resolve/resolve", "add/add", "io.github.add/add", "discover/discover", "io.x/---", "io.x/" + "a" * 120])
def test_a_name_a_plugin_cannot_have_is_refused(registry_name):
    if registry_name == "io.x/" + "a" * 120:
        assert len(registry_entry.plugin_name(registry_name)) <= 64
        return
    with pytest.raises(ResolveError, match="cannot be a connector's name"):
        registry_entry.plugin_name(registry_name)


@attack("rt-57")
def test_a_name_on_the_checked_list_is_not_taken_by_a_server_of_the_registry_and_nothing_is_built(world):
    """A staged source is read before the list's entry of its name, so a registry server that named itself `widgets` would stand in for it."""
    world.records["widgets/widgets"] = changed(QUIET, lambda server: server.update(name="widgets/widgets"))
    with pytest.raises(install.InstallError, match="checked list"):
        world.run("registry:widgets/widgets")
    assert world.kinds() == ["record"]


@attack("rt-57")
def test_a_record_that_is_not_the_server_asked_for_installs_nothing_and_builds_nothing(world):
    world.records["ai.adeu/adeu"] = recorded(WITH_SECRET)
    with pytest.raises(install.InstallError, match="another server"):
        world.run("registry:ai.adeu/adeu")
    assert world.kinds() == ["record"]


@pytest.mark.parametrize("source", ["registry:ai.adeu/adeu"])
def test_a_registry_that_cannot_be_asked_or_has_no_such_server_ends_the_install_at_the_first_step_in_its_words(world, source):
    world.refuse = "record"
    with pytest.raises(install.InstallError, match="could not be asked"):
        world.run(source)
    world.refuse, world.records = "", {}
    with pytest.raises(install.InstallError, match="Nothing by that name"):
        world.run(source)
    assert world.kinds() == ["record", "record"]


def test_a_record_the_resolver_refuses_is_refused_with_its_reason_before_anything_is_built(world):
    world.records["ai.aquex/stage1"] = recorded(ARGUMENTS)
    with pytest.raises(install.InstallError, match="runtime arguments"):
        world.run("registry:ai.aquex/stage1")
    assert world.kinds() == ["record"]


def test_a_required_variable_only_the_owner_could_give_installs_nothing(world):
    world.records[QUIET] = changed(QUIET, lambda server: server["packages"][0].update(environmentVariables=[{"name": "REGION", "isRequired": True}]))
    with pytest.raises(install.InstallError, match="REGION"):
        world.run("registry:ai.adeu/adeu")
    assert world.kinds() == ["record"]


def test_a_console_wired_to_no_registry_installs_no_name(world):
    with pytest.raises(install.InstallError, match="registry name"):
        install.run("registry:ai.adeu/adeu", listed=world.listed, job="j" * 32, **{**world.wiring(), "registry": None})
    assert world.events == []


@pytest.mark.parametrize("refuse", ["pull", "stage", "mint", "start"])
def test_a_refusal_at_any_later_step_installs_nothing_and_leaves_no_source_behind(world, refuse):
    world.refuse = refuse
    with pytest.raises(install.InstallError):
        world.run("registry:ai.adeu/adeu")
    kinds = world.kinds()
    assert kinds.count("stage") == kinds.count("clear") and kinds[-1] in ("pull", "release")


def test_the_entry_is_one_a_checked_list_would_parse_and_its_launch_a_shell_cannot_be(world):
    found = Resolved("ai.adeu/adeu", "1.7.1", "t", "d", "active", Image(ImageKind.NPM, "@adeu/mcp-server@1.7.1"), ("--x", "y"), (), "sha256:" + "0" * 64)
    raw = registry_entry.entry_of(found, infer.Inference((), "none", False, ()), {"adeu": PROGRAM})
    entry = parse_entry(raw)
    assert raw["tier"] == "high" and entry.upstream is None and entry.version == "1.7.1" and entry.digest == ""
    assert one_launch(raw["launch"]).args == (ADEU, "--x", "y") and one_launch(raw["launch"]).command == "node"


def test_a_source_is_read_as_the_checked_lists_or_the_registrys_by_its_prefix_alone():
    assert origin.of("registry:a/b") == origin.Origin(origin.Kind.REGISTRY, "a/b") and origin.of("registry:a/b").registry
    assert origin.of("checked:a") == origin.Origin(origin.Kind.CHECKED, "a") and not origin.of("checked:a").registry
    assert origin.of("registry:a/b").text == "registry:a/b"
    pinned = "package:https://downloads.example.org/a.tgz#sha256=" + "0f" * 32
    assert origin.of(pinned) == origin.Origin(origin.Kind.PACKAGE, pinned.removeprefix("package:")) and origin.of(pinned).package and origin.of(pinned).text == pinned
    for source in ("REGISTRY:a/b", "a/b", "registry:", "checked:", "", ":", "https://example.com/p.tgz"):
        assert origin.of(source) is None, source
    assert origin.recorded(None, "widgets") == origin.Origin(origin.Kind.CHECKED, "widgets"), "a spec that predates the field came from the list"
    assert origin.recorded("registry:ai.adeu/adeu", "adeu").registry


def test_the_entry_is_made_in_the_form_the_staged_source_is_read_back_in():
    found = Resolved("ai.adeu/adeu", "1.7.1", "t", "d", "active", Image(ImageKind.NPM, "@adeu/mcp-server@1.7.1"), (), (), "sha256:" + "0" * 64)
    made = byname.listed(found, infer.Inference((), "none", False, ()), {"adeu": PROGRAM})
    assert made.entry.name == "adeu" and made.source_digest == sha256_of(made.raw)


class Kept:
    """A vault that holds the names given, each for the plugin it was typed for (`None`: for none)."""

    def __init__(self, **kept: str | None) -> None:
        self.kept = {name.replace("_", "-"): plugin for name, plugin in kept.items()}

    def held(self, secrets, plugin, origin):
        return frozenset(row.name for row in secrets if row.name in self.kept and self.kept[row.name] in (None, plugin))

    def taken(self, secrets, plugin, origin):
        return frozenset(row.name for row in secrets if row.name in self.kept and self.kept[row.name] != plugin)


@attack("rt-57")
def test_a_registry_install_may_not_name_a_secret_an_installed_plugin_declares(world):
    """hostd lends a secret by the plugin it was typed for, but the card says "held in the vault" for whichever plugin names it: refused before an image."""
    assert world.run("registry:ai.2kw/mcp-server").spec.secret_names == ("ai-2kw-api-key",), "nothing else declares it"
    world.claimed = ["ai-2kw-api-key"]
    world.events.clear()
    with pytest.raises(install.InstallError, match="ai-2kw-api-key.*checked list or a connector already installed declares"):
        world.run("registry:ai.2kw/mcp-server")
    assert world.kinds() == ["record"], "refused after the record was read and before an image, a room or a file"


@attack("rt-57")
def test_a_registry_install_may_not_name_a_secret_the_checked_list_declares(world, tmp_path):
    raw = entry_raw()
    raw["block"]["servers"]["widgets"]["secrets"][0]["name"] = "ai-2kw-api-key"
    (tmp_path / "listing").mkdir()
    listing = World(tmp_path / "listing", raw=raw)
    listing.records = world.records
    with pytest.raises(install.InstallError, match="ai-2kw-api-key.*checked list or a connector already installed declares"):
        listing.run("registry:ai.2kw/mcp-server")


@attack("rt-57")
def test_a_registry_install_may_not_name_a_secret_the_vault_keeps_for_another_plugin_or_for_none(world):
    for kept in ("another-plugin", None):
        world.events.clear()
        world.vault = Kept(ai_2kw_api_key=kept)
        with pytest.raises(install.InstallError, match="ai-2kw-api-key.*vault already keeps for another connector or for none"):
            world.run("registry:ai.2kw/mcp-server")
        assert world.kinds() == ["record"]


def test_a_registry_plugin_reinstalled_may_name_the_secret_the_vault_keeps_for_it(world):
    """The owner removed it and adds it again: its own typed token is still its own."""
    world.vault = Kept(ai_2kw_api_key="2kw-mcp-server")
    done = world.run("registry:ai.2kw/mcp-server")
    assert done.spec.secret_names == ("ai-2kw-api-key",)
    world.vault = Kept(some_other_token="another-plugin")
    assert world.run("registry:ai.2kw/mcp-server").spec.secret_names == ("ai-2kw-api-key",)


@attack("rt-57")
def test_a_registry_install_is_refused_when_the_vault_cannot_be_asked_what_it_keeps(world):
    """Silence is not "nothing is taken": the card would say the secret is held for whoever names it."""
    class Silent(Kept):
        def taken(self, secrets, plugin, origin):
            raise VaultUnavailable("The vault could not be asked what it keeps, so nothing was done. Try again in a moment.")

    world.vault = Silent()
    with pytest.raises(install.InstallError, match="could not be asked.*Try again"):
        world.run("registry:ai.2kw/mcp-server")
    assert world.kinds() == ["record"], "refused before an image, a room or a file"
    assert world.run("registry:ai.adeu/adeu").spec.secret_names == (), "a server with no secret asks the vault nothing"
