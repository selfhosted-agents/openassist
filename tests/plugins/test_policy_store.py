"""The plugin store, `<policy dir>/plugins/<name>/{spec,tools,settings}.json` (`docs/specs/plugins.md`)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time

import pytest

from core.plugins.adapters import policystore
from core.plugins.adapters.policystore import ConflictError
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import Direction, Runtime, Tier, WorkloadSpec
from core.util import jsonstate
from tests.plugins.widgets import SETTINGS, TOOLS, install, spec, spec_dict, tools_of

TOOLS_TWICE = [*TOOLS, TOOLS[0]]

FILES = ("spec", "tools", "settings")


@pytest.fixture
def store(tmp_path):
    return policystore.files(tmp_path)


def path(store, name: str, file: str):
    return store.root / name / f"{file}.json"


def sealed(body) -> str:
    """The file format, written out again here so a change to the module's reading cannot change both sides of the test."""
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return '{"body":' + text + ',"sha256":"' + hashlib.sha256(text.encode()).hexdigest() + '"}'


def reseal(store, name: str, file: str, edit) -> None:
    """Rewrite one file with a correct hash over the body `edit` returns for it: whole to a reader that checks only the hash."""
    target = path(store, name, file)
    target.write_text(sealed(edit(json.loads(target.read_text())["body"])))


def test_an_installed_plugin_reads_back_whole(store):
    install(store)
    plugin = store.read("widgets")
    assert plugin is not None
    assert plugin.spec.to_dict() == spec_dict()
    assert [dict(t) for t in plugin.tools] == tools_of("1.0")
    assert plugin.settings.to_dict() == SETTINGS
    assert plugin.settings.tools == (("create_issue", Posture.ASK), ("get_me", Posture.ALLOW), ("search_code", Posture.OFF))
    assert plugin.spec.tier is Tier.MEDIUM and plugin.spec.runtime is Runtime.RUNC
    assert store.names() == ("widgets",)


def test_each_file_is_a_body_and_the_hash_of_the_exact_bytes_of_that_body(store):
    """The sentinel is Go and reads `settings.json` on its own: it can hash the raw bytes of `body` and compare."""
    install(store)
    for file in FILES:
        text = path(store, "widgets", file).read_text(encoding="utf-8")
        assert text.startswith('{"body":') and text.endswith('"}') and "\n" not in text
        raw_body, _, tail = text[len('{"body":'):].rpartition(',"sha256":"')
        assert tail[:-2] == hashlib.sha256(raw_body.encode()).hexdigest(), file
        assert json.loads(text)["body"] == json.loads(raw_body)
    seals = json.loads(path(store, "widgets", "settings").read_text())["body"]["seals"]
    assert seals == {file: json.loads(path(store, "widgets", file).read_text())["sha256"] for file in ("spec", "tools")}


def test_nothing_but_the_three_files_is_left_behind_and_a_second_install_replaces_them(store):
    install(store)
    install(store, version="2.0")
    assert sorted(p.name for p in (store.root / "widgets").iterdir()) == ["settings.json", "spec.json", "tools.json"]
    assert store.read("widgets").spec.identity.version == "2.0"


def test_a_plugin_that_is_not_installed_is_off_and_not_an_error(store):
    assert store.read("widgets") is None and store.names() == ()


@pytest.mark.parametrize("file", FILES)
def test_the_hash_is_over_the_body_bytes_as_written_and_no_canonical_form_is_required(store, file):
    """The rule the Go sentinel is held to too: frame the body from the fixed prefix and suffix, hash those bytes."""
    install(store)
    target = path(store, "widgets", file)
    body = json.loads(target.read_text())["body"]
    spaced = json.dumps(body, indent=2, sort_keys=False)
    target.write_text('{"body":' + spaced + ',"sha256":"' + hashlib.sha256(spaced.encode()).hexdigest() + '"}')
    if file != "settings":
        fresh = hashlib.sha256(spaced.encode()).hexdigest()
        reseal(store, "widgets", "settings", lambda b: {**b, "seals": {**b["seals"], file: fresh}})
    assert store.read("widgets") is not None
    target.write_text('{"body":' + spaced + ',"sha256":"' + json.loads(sealed(body))["sha256"] + '"}')
    assert store.read("widgets") is None


@pytest.mark.parametrize("file", FILES)
def test_a_body_with_crlf_in_it_verifies_only_on_its_exact_bytes(store, file):
    """JSON allows CRLF between tokens."""
    install(store)
    target = path(store, "widgets", file)
    spaced = json.dumps(json.loads(target.read_text())["body"], separators=(",\r\n", ":"))
    assert "\r\n" in spaced
    digest = hashlib.sha256(spaced.encode()).hexdigest()
    target.write_bytes(('{"body":' + spaced + ',"sha256":"' + digest + '"}').encode())
    if file != "settings":
        reseal(store, "widgets", "settings", lambda b: {**b, "seals": {**b["seals"], file: digest}})
    assert store.read("widgets") is not None, "the exact bytes, hashed as written, are whole"
    target.write_bytes(('{"body":' + spaced.replace("\r\n", "\n") + ',"sha256":"' + digest + '"}').encode())
    assert store.read("widgets") is None, "the same body with its CRLF turned into LF no longer matches the hash"


def halve(text: str) -> str:
    return text[: len(text) // 2]


MANGLES = {
    "torn in half": halve,
    "empty": lambda text: "",
    "not JSON": lambda text: "\x00\x01 not json",
    "a JSON array": lambda text: "[]",
    "the body edited and the hash kept": lambda text: text[:12] + "Z" + text[13:],     # inside the first key
    "the hash edited": lambda text: text[:-3] + ("1" if text[-3] == "0" else "0") + '"}',
    "the same content, pretty-printed": lambda text: json.dumps(json.loads(text), indent=2),
    "a trailing newline": lambda text: text + "\n",
    "a key beside body and sha256": lambda text: text[:-1] + ',"note":"x"}',
    "no hash": lambda text: json.dumps({"body": json.loads(text)["body"]}),
}


@pytest.mark.parametrize("file", FILES)
@pytest.mark.parametrize("how", MANGLES)
def test_a_torn_or_off_hash_file_is_a_plugin_that_is_off_and_only_that_plugin(store, file, how):
    install(store)
    install(store, name="gadgets")
    target = path(store, "widgets", file)
    target.write_text(MANGLES[how](target.read_text()), encoding="utf-8")
    assert store.read("widgets") is None
    assert store.read("gadgets") is not None
    assert store.names() == ("gadgets", "widgets"), "an off connector is still listed, so a page can say it is off"


@pytest.mark.parametrize("file", FILES)
def test_a_missing_file_is_a_plugin_that_is_off(store, file):
    install(store)
    path(store, "widgets", file).unlink()
    assert store.read("widgets") is None


@pytest.mark.parametrize("file", FILES)
def test_a_file_that_cannot_be_read_is_a_plugin_that_is_off(store, file):
    """A directory in the file's place: unreadable whoever runs the suite, where a chmod does not bite as root."""
    install(store)
    path(store, "widgets", file).unlink()
    path(store, "widgets", file).mkdir()
    assert store.read("widgets") is None


BAD_BODIES = {
    ("spec", "a spec missing a required field"): lambda b: {k: v for k, v in b.items() if k != "caveat"},
    ("spec", "a spec with an unknown field"): lambda b: {**b, "shell": ["rm"]},
    ("spec", "a spec with no directions"): lambda b: {k: v for k, v in b.items() if k != "directions"},
    ("spec", "a direction missing for an advertised tool"): lambda b: {**b, "directions": {"get_me": "read", "create_issue": "send"}},
    ("spec", "a direction for a tool the server never advertised"): lambda b: {**b, "directions": {**b["directions"], "ghost": "read"}},
    ("spec", "a direction that is none of the three"): lambda b: {**b, "directions": {**b["directions"], "get_me": "sideways"}},
    ("spec", "directions as a list"): lambda b: {**b, "directions": ["read", "send", "read"]},
    ("spec", "a spec with a tier that is unknown"): lambda b: {**b, "tier": "critical"},
    ("spec", "a spec for another connector"): lambda b: {**b, "identity": {**b["identity"], "name": "gadgets"}},
    ("tools", "tools that are an object"): lambda b: {"tools": b},
    ("tools", "a tool with no name"): lambda b: [*b, {"description": "x"}],
    ("tools", "a tool listed twice"): lambda b: [*b, dict(b[0])],
    ("settings", "an unknown posture"): lambda b: {**b, "tools": {**b["tools"], "get_me": "maybe"}},
    ("settings", "a posture for a tool the server never advertised"): lambda b: {**b, "tools": {**b["tools"], "ghost": "allow"}},
    ("settings", "an unknown tier override"): lambda b: {**b, "tier_override": "critical"},
    ("settings", "an unknown runtime"): lambda b: {**b, "runtime": "firecracker"},
    ("settings", "a relative host directory"): lambda b: {**b, "files": [{"path": "/data", "host_dir": "documents"}]},
    ("settings", "files as positional pairs"): lambda b: {**b, "files": [["/data", "/Users/example/documents"]]},
    ("settings", "a posture missing for an advertised tool"): lambda b: {**b, "tools": {k: v for k, v in b["tools"].items() if k != "get_me"}},
    ("settings", "an unknown key"): lambda b: {**b, "owner": "me"},
}


@pytest.mark.parametrize("file, why", BAD_BODIES)
def test_a_file_with_a_correct_hash_and_a_body_that_does_not_parse_is_a_plugin_that_is_off(store, file, why):
    """The hash proves the file is whole, not that what is in it is allowed."""
    install(store)
    reseal(store, "widgets", file, BAD_BODIES[(file, why)])
    if file != "settings":     # so that the settings file's record of it still matches and only the content is at fault
        fresh = json.loads(path(store, "widgets", file).read_text())["sha256"]
        reseal(store, "widgets", "settings", lambda b: {**b, "seals": {**b["seals"], file: fresh}})
    assert store.read("widgets") is None, why


def test_a_spec_copied_in_from_another_plugin_is_off_even_with_every_hash_right(store):
    install(store)
    install(store, name="gadgets")
    path(store, "widgets", "spec").write_bytes(path(store, "gadgets", "spec").read_bytes())
    fresh = json.loads(path(store, "gadgets", "spec").read_text())["sha256"]
    reseal(store, "widgets", "settings", lambda b: {**b, "seals": {**b["seals"], "spec": fresh}})
    assert store.read("widgets") is None


ODD = [None, True, 0, -1, 1.5, "x", "\x00", [], {}, [None], {"a": 1}]


def routes(body, depth: int = 2):
    """Every key or index of `body`, and of what is inside each, `depth` levels down."""
    for key in (body if isinstance(body, dict) else range(len(body))):
        yield (key,)
        if depth > 1 and isinstance(body[key], (dict, list)):
            yield from ((key, *rest) for rest in routes(body[key], depth - 1))


def put(body, route, value):
    body = copy.deepcopy(body)
    at = body
    for key in route[:-1]:
        at = at[key]
    at[route[-1]] = value
    return body


@pytest.mark.parametrize("file", FILES)
def test_a_reader_never_raises_whatever_a_correctly_hashed_body_holds(store, file):
    """Every key of every file, and every key inside it, replaced by values of the wrong type."""
    install(store)
    original = json.loads(path(store, "widgets", file).read_text())["body"]
    attempts = 0
    for route in routes(original):
        for odd in ODD:
            path(store, "widgets", file).write_text(sealed(put(original, route, odd)))
            if file != "settings":
                fresh = json.loads(path(store, "widgets", file).read_text())["sha256"]
                reseal(store, "widgets", "settings", lambda b: {**b, "seals": {**b["seals"], file: fresh}})
            store.read("widgets")
            attempts += 1
    assert attempts > 100, "the walk found almost nothing to replace"


def test_an_install_the_store_would_read_as_off_is_refused_before_anything_is_written(store):
    for tools, settings in ((TOOLS_TWICE, SETTINGS), ("not a list", SETTINGS), (tools_of("1.0"), {**SETTINGS, "tools": {"ghost": "allow"}}),
                    (tools_of("1.0"), {**SETTINGS, "tools": {"get_me": "allow"}})):
        with pytest.raises(ValueError):
            store.install(spec(), tools, Settings.from_dict(settings), rev=None)
        assert not store.root.exists() or not list(store.root.rglob("*.json"))


def test_the_directions_of_a_spec_read_back_as_the_console_wrote_them_and_every_tool_has_one(store):
    install(store)
    plugin = store.read("widgets")
    assert plugin.spec.directions == (("create_issue", Direction.SEND), ("get_me", Direction.READ), ("search_code", Direction.READ))
    assert {name for name, _ in plugin.spec.directions} == {t["name"] for t in plugin.tools}


@pytest.mark.parametrize("directions", [
    None, {"get_me": "read", "create_issue": "send"}, {"get_me": "read", "create_issue": "send", "search_code": "read", "ghost": "write"}])
def test_an_install_whose_spec_does_not_give_every_advertised_tool_a_direction_is_refused_and_writes_nothing(store, directions):
    body = {k: v for k, v in spec_dict().items() if k != "directions"}
    if directions is not None:
        body["directions"] = directions
    with pytest.raises(ValueError, match="direction"):
        store.install(WorkloadSpec.from_dict(body), tools_of("1.0"), Settings.from_dict(SETTINGS), rev=None)
    assert not store.root.exists() or not list(store.root.rglob("*.json"))


@pytest.mark.parametrize("file", ["spec", "tools", "settings"])
def test_a_file_put_back_from_an_earlier_install_makes_the_set_off(store, file):
    install(store)
    old = path(store, "widgets", file).read_bytes()
    install(store, version="2.0", settings={**SETTINGS, "tools": {**SETTINGS["tools"], "get_me": "off"}})
    assert path(store, "widgets", file).read_bytes() != old, "the later install must differ in this file"
    assert store.read("widgets") is not None
    path(store, "widgets", file).write_bytes(old)
    assert store.read("widgets") is None


@pytest.mark.parametrize("failing_rename, survives", [(1, True), (2, False), (3, False)])
def test_a_crash_between_two_renames_never_leaves_a_plugin_that_is_on_with_mixed_files(
        store, monkeypatch, failing_rename, survives):
    install(store)
    calls = []
    real = os.replace

    def crash(src, dst, *args, **kwargs):
        calls.append(os.path.basename(dst))
        if len(calls) == failing_rename:
            raise OSError(5, "the machine went away")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        install(store, version="2.0")
    monkeypatch.undo()
    assert calls[0] == "tools.json", "settings.json is renamed last: it is the record that the other two belong together"
    assert not [p for p in (store.root / "widgets").iterdir() if p.name.endswith(".tmp")], "a temp file was left behind"
    plugin = store.read("widgets")
    assert (plugin is not None) is survives
    if plugin is not None:
        assert plugin.spec.identity.version == "1.0", "when nothing was renamed the connector is exactly as it was"
    install(store, version="2.0")
    assert store.read("widgets").spec.identity.version == "2.0"


def test_a_reader_racing_a_writer_sees_one_whole_install_or_an_off_plugin_and_never_an_error(store):
    install(store, version="1.0")
    stop, seen, failures = threading.Event(), set(), []

    def read() -> None:
        while not stop.is_set():
            try:
                plugin = store.read("widgets")
            except Exception as exc:     # a reader that raises has taken down whatever called it
                failures.append(repr(exc))
                return
            seen.add(None if plugin is None else (plugin.spec.identity.version, plugin.settings.tools[1][1]))

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for i in range(40):
            flipped = {**SETTINGS, "tools": {**SETTINGS["tools"], "get_me": "off" if i % 2 else "allow"}}
            install(store, version="2.0" if i % 2 else "1.0", settings=flipped)
    finally:
        stop.set()
        reader.join()
    assert failures == []
    assert seen <= {None, ("1.0", Posture.ALLOW), ("2.0", Posture.OFF)}, seen


def test_a_flip_replaces_the_settings_file_alone_by_one_rename(store, monkeypatch):
    install(store)
    before = {f: path(store, "widgets", f).read_bytes() for f in ("spec", "tools")}
    renamed, real = [], os.replace

    def record(src, dst, *args, **kwargs):
        renamed.append(os.path.basename(dst))
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", record)
    store.flip("widgets", Settings.from_dict({**SETTINGS, "tools": {**SETTINGS["tools"], "search_code": "allow"}}),
               rev=store.read("widgets").rev)
    assert renamed == ["settings.json"]
    assert {f: path(store, "widgets", f).read_bytes() for f in ("spec", "tools")} == before
    assert dict(store.read("widgets").settings.tools)["search_code"] is Posture.ALLOW


def test_a_flip_cannot_bring_back_a_plugin_that_is_off_or_make_one_that_was_never_installed(store):
    install(store)
    path(store, "widgets", "spec").write_text(halve(path(store, "widgets", "spec").read_text()))
    with pytest.raises(LookupError):
        store.flip("widgets", Settings.from_dict(SETTINGS), rev="0" * 64)
    assert store.read("widgets") is None
    with pytest.raises(LookupError):
        store.flip("gadgets", Settings.from_dict(SETTINGS), rev="0" * 64)
    assert not (store.root / "gadgets").exists()


def test_a_flip_that_names_a_tool_the_server_never_advertised_or_leaves_one_out_is_refused_and_writes_nothing(store):
    install(store)
    before = path(store, "widgets", "settings").read_bytes()
    with pytest.raises(ValueError, match="ghost"):
        store.flip("widgets", Settings.from_dict({**SETTINGS, "tools": {**SETTINGS["tools"], "ghost": "allow"}}),
                   rev=store.read("widgets").rev)
    with pytest.raises(ValueError, match="missing"):
        store.flip("widgets", Settings.from_dict({**SETTINGS, "tools": {"get_me": "off"}}), rev=store.read("widgets").rev)
    assert path(store, "widgets", "settings").read_bytes() == before


@pytest.mark.parametrize("name", ["vault", "install", "checked", "resolve", "add", "discover"])
def test_a_reserved_name_is_not_installed(store, name):
    with pytest.raises(ValueError, match="reserved"):
        install(store, name=name)
    assert not (store.root / name).exists() and store.read(name) is None


@pytest.mark.parametrize("name", ["../escape", "a/b", "", ".hidden", "Upper", "x" * 65, "..", "a\x00b"])
def test_a_name_that_is_not_a_plugin_name_reads_as_off_and_is_never_a_path(store, tmp_path, name):
    assert store.read(name) is None
    with pytest.raises(ValueError):
        store.flip(name, Settings.from_dict(SETTINGS), rev="0" * 64)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_the_listing_names_plugin_directories_only(store):
    install(store, name="widgets")
    install(store, name="gadgets")
    (store.root / "stray.json").write_text("{}")
    (store.root / ".tmp-x").mkdir()
    (store.root / "vault").mkdir()
    (store.root / "Not_A_Name").mkdir()
    assert store.names() == ("gadgets", "widgets")


def test_settings_round_trip_and_default_to_every_tool_unlisted_and_nothing_overridden():
    assert Settings.from_dict(SETTINGS).to_dict() == SETTINGS
    empty = Settings.from_dict({"tools": {}, "tier_override": None, "runtime": None, "files": []})
    assert (empty.tools, empty.tier_override, empty.runtime, empty.files) == ((), None, None, ())
    assert Settings.from_dict({**SETTINGS, "tier_override": "low", "runtime": "runsc"}).tier_override is Tier.LOW


@pytest.mark.parametrize("edit", [
    {"tools": {"get_me": "Allow"}}, {"tools": {"get_me": True}}, {"tools": ["get_me"]}, {"tier_override": "LOW"},
    {"runtime": "docker"}, {"files": [["/data", "/x"]]}, {"files": [{"path": "/data"}]},
    {"files": [{"path": "/data", "host_dir": "/x", "mode": "wide"}]}, {"files": [{"path": "/data", "host_dir": "/x/../y"}]},
    {"files": [{"path": "data", "host_dir": "/x"}]}, {"files": {"/data": "/x"}}, {"owner": "me"}])
def test_settings_the_owner_could_not_have_made_are_refused(edit):
    with pytest.raises(ValueError):
        Settings.from_dict({**SETTINGS, **edit})


def edited(plugin, **postures) -> Settings:
    """The settings the caller of `plugin` would write after changing some postures, built from what it read."""
    return Settings.from_dict({**plugin.settings.to_dict(), "tools": {**dict(plugin.settings.to_dict()["tools"]), **postures}})


def test_two_flips_built_from_one_read_never_both_land_and_the_owners_off_survives(store):
    install(store)
    seen = store.read("widgets")
    store.flip("widgets", edited(seen, get_me="off"), rev=seen.rev)          # the owner turns get_me off
    with pytest.raises(ConflictError):
        store.flip("widgets", edited(seen, create_issue="allow"), rev=seen.rev)     # a request built from the old read
    now = store.read("widgets")
    assert dict(now.settings.tools) == {"get_me": Posture.OFF, "create_issue": Posture.ASK, "search_code": Posture.OFF}
    store.flip("widgets", edited(now, create_issue="allow"), rev=now.rev)            # a fresh read is accepted
    assert dict(store.read("widgets").settings.tools)["create_issue"] is Posture.ALLOW


def test_an_install_built_from_an_old_read_does_not_undo_a_flip_and_none_installs_over_a_plugin_that_is_on(store):
    install(store)
    seen = store.read("widgets")
    store.flip("widgets", edited(seen, get_me="off"), rev=seen.rev)
    with pytest.raises(ConflictError):
        store.install(spec(version="2.0"), tools_of("2.0"), Settings.from_dict(SETTINGS), rev=seen.rev)
    with pytest.raises(ConflictError):
        store.install(spec(version="2.0"), tools_of("2.0"), Settings.from_dict(SETTINGS), rev=None)
    assert store.read("widgets").spec.identity.version == "1.0" and dict(store.read("widgets").settings.tools)["get_me"] is Posture.OFF
    store.install(spec(version="2.0"), tools_of("2.0"), edited(store.read("widgets")), rev=store.read("widgets").rev)
    assert store.read("widgets").spec.identity.version == "2.0"


def test_a_plugin_that_is_off_is_repaired_by_an_install_that_read_nothing(store):
    install(store)
    path(store, "widgets", "spec").write_text("torn")
    assert store.read("widgets") is None
    install(store)
    assert store.read("widgets") is not None


def test_many_writers_from_one_read_land_exactly_one_even_when_the_rename_is_slow(store, monkeypatch):
    """The compare and the rename are one step under the lock."""
    install(store)
    seen = store.read("widgets")
    real = jsonstate.atomic_write_bytes

    def slow(target, data):
        time.sleep(0.05)
        real(target, data)

    monkeypatch.setattr(jsonstate, "atomic_write_bytes", slow)
    outcomes = []

    def flip(i: int) -> None:      # each differs from what was read, so none is a no-op that leaves the file's hash alone
        try:
            store.flip("widgets", edited(seen, get_me="off", create_issue=("allow", "off")[i % 2]), rev=seen.rev)
            outcomes.append("landed")
        except ConflictError:
            outcomes.append("refused")

    threads = [threading.Thread(target=flip, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["landed"] + ["refused"] * 5
    assert store.read("widgets") is not None


@pytest.mark.parametrize("field", ["tools", "tier_override", "runtime"])
def test_a_secret_in_a_field_that_takes_a_fixed_word_is_not_echoed_by_the_settings_parser(field):
    leak = "MY-SECRET-VALUE-LEAK"
    edit = {"tools": {**SETTINGS["tools"], "get_me": leak}} if field == "tools" else {field: leak}
    with pytest.raises(ValueError) as refused:
        Settings.from_dict({**SETTINGS, **edit})
    assert leak not in str(refused.value)


def test_a_removal_takes_the_directory_with_everything_in_it_and_no_other_plugin(store):
    install(store)
    install(store, "gadgets")
    (store.root / "widgets" / "pending.json").write_text("{}")
    kept = path(store, "gadgets", "settings").read_bytes()

    gone = store.remove("widgets")

    assert sorted(gone) == ["pending.json", "settings.json", "spec.json", "tools.json"]
    assert not (store.root / "widgets").exists() and store.names() == ("gadgets",) and path(store, "gadgets", "settings").read_bytes() == kept
    assert store.read("gadgets") is not None


def test_the_settings_go_first_so_the_sentinel_refuses_the_plugin_before_its_other_files_are_gone(store, monkeypatch):
    install(store)
    seen = []
    real = policystore.shutil.rmtree

    def watched(target, *args, **kwargs):
        seen.append(path(store, "widgets", "settings").exists())
        return real(target, *args, **kwargs)

    monkeypatch.setattr(policystore.shutil, "rmtree", watched)
    store.remove("widgets")
    assert seen == [False], "the directory was removed while the connector still read as on"


def test_a_plugin_that_is_off_is_removed_too_and_one_that_is_not_there_is_a_lookup_error(store):
    install(store)
    path(store, "widgets", "tools").write_text("{torn")
    assert store.read("widgets") is None and "settings.json" in store.remove("widgets") and store.names() == ()
    with pytest.raises(LookupError):
        store.remove("widgets")
    with pytest.raises(LookupError):
        store.remove("Not a name")


def test_a_spec_is_readable_alone_when_the_other_files_are_gone_and_never_when_it_is_not_whole(store):
    """A removal that stopped after the settings were deleted is finished by asking again, which needs the image and the grants the spec names."""
    install(store)
    path(store, "widgets", "settings").unlink()
    assert store.read("widgets") is None
    assert store.spec("widgets") == spec()
    path(store, "widgets", "spec").write_text("{torn")
    assert store.spec("widgets") is None and store.spec("gadgets") is None and store.spec("Not a name") is None


def test_a_spec_of_another_plugin_put_in_the_folder_is_not_the_folders(store):
    install(store)
    install(store, "gadgets")
    path(store, "widgets", "spec").write_bytes(path(store, "gadgets", "spec").read_bytes())
    assert store.spec("widgets") is None
