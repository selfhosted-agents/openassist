"""`contracts/workload-spec.schema.json` and its dataclass mirror,
`core.plugins.domain.workload_spec`.
"""

from __future__ import annotations

import copy

import pytest

from core.plugins.domain import workload_spec as ws
from core.plugins.domain.secret import HELP, LABEL, SCOPE, SecretKind
from core.workload import layout
from core.workload.spec import ENV_NAME
from tests.contract.schema_oracle import check, load

SCHEMA = "workload-spec.schema.json"


def ident(name: str, version: str = "1.0.0") -> dict:
    return {"name": name, "version": version, "digest": f"{len(name):02x}" * 32}


BUNDLED_MCP = {
    "identity": ident("time"), "workload_type": "bundled-mcp", "trust": "first-party", "isolation": "runner",
    "tools": ["time.now", "time.convert"], "egress": [], "fs": [], "secret_names": [], "irreversible": [],
    "deny_url_classes": [], "caveat": "Tells the time; reads and writes nothing.",
    "scope": {"kind": "install", "ref": "time"},
}
# A method allowlist, and `send` is not on it: a draft is a taint-blocked effect, not a sent mail.
GMAIL = {
    "identity": ident("gmail", "2.1"), "workload_type": "connector", "trust": "admitted", "isolation": "in-process",
    "tools": ["gmail.messages.list", "gmail.messages.get", "gmail.drafts.create"],
    "egress": ["gmail.googleapis.com", "oauth2.googleapis.com"], "fs": [], "secret_names": ["gmail.refresh"],
    "irreversible": [], "deny_url_classes": [], "caveat": "Reads mail and writes drafts; it cannot send.",
    "scope": {"kind": "account", "ref": "primary"},
}
BROWSER_ROOM = {
    "identity": ident("amazon-cart", "0.1"), "workload_type": "browser-room", "trust": "untrusted", "isolation": "room",
    "tools": ["browser.open", "browser.read", "browser.click", "browser.type", "browser.submit"],
    "egress": ["www.amazon.com", "m.media-amazon.com"], "fs": [{"path": "/home/room/profile", "mode": "rw"}],
    "secret_names": ["amazon.login"], "irreversible": ["browser.submit"],
    "deny_url_classes": ["checkout", "buy-now", "account"], "caveat": "Adds items to a cart; never buys.",
    "scope": {"kind": "task", "ref": "amazon-cart"},
}
# A community server in a room (`docs/specs/plugins.md`): where it comes from, how hard it is held, and what its block asked for.
PLUGIN_ROOM = {
    "identity": ident("widgets", "1.4"), "workload_type": "third-party-mcp", "trust": "untrusted", "isolation": "room",
    "tools": ["get_me", "create_issue"], "egress": ["api.widgets.example"], "fs": [], "secret_names": ["widgets-token"],
    "irreversible": ["create_issue"], "deny_url_classes": [], "caveat": "Reads who you are and files issues at widgets.example.",
    "scope": {"kind": "install", "ref": "widgets"},
    "image": {"kind": "oci", "ref": "ghcr.io/example/widget-mcp-server", "digest": "sha256:" + "0f" * 32},
    "runtime": "runc", "tier": "medium", "capabilities": {"memory": "none", "files": [{"path": "/data", "mode": "ro"}]},
    "directions": {"get_me": "read", "create_issue": "send"}, "card_requires": {"create_issue": ["title"]},
    "tool_scopes": {"create_issue": ["repo:read", "issues:write"]},
    "launch": {"mcpServers": {"widgets": {"type": "stdio", "command": "widgets-mcp", "args": ["--stdio"],
                                          "env": {"WIDGETS_REGION": "eu", "WIDGETS_USER": "{{account}}"}}}},
    "secrets": [{"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"}], "origin": "checked:widgets",
}
MEMORY_POLICY = {
    "identity": ident("memory-namespaces"), "workload_type": "memory-namespace-policy", "trust": "first-party",
    "isolation": "in-process", "tools": ["memory_read", "memory_write"], "egress": [], "fs": [], "secret_names": [],
    "irreversible": [], "deny_url_classes": [], "caveat": "What a turn may read of the memory folder and write to it.",
    "scope": {"kind": "namespace", "ref": "memory"},
    "namespaces": [
        {"name": "head", "path": "MEMORY.md", "read": "clean", "write": "owner"},
        {"name": "people", "path": "memory/people/", "read": "always", "write": "held"},
        {"name": "days", "path": "memory/", "read": "always", "write": "always"},
        {"name": "sources", "path": "sources/", "read": "none", "write": "none"},
    ],
}
# A server of the official registry, installed by its exact name: the plugin's own name is not the registry's.
REGISTRY_ROOM = {**PLUGIN_ROOM, "identity": ident("go-mongo-server", "1.4"), "scope": {"kind": "install", "ref": "go-mongo-server"},
                 "origin": "registry:io.github.go/mongo-server"}
# The one line the install sealed from the registry's description, for the tool catalogue.
SUMMARIZED = {**REGISTRY_ROOM, "summary": "Automated DOCX Redlining Engine"}
# A package, installed from the tarball at a URL that hashed to the owner's pin.
PACKAGE_ROOM = {**PLUGIN_ROOM, "identity": ident("gadgets", "2.0"), "scope": {"kind": "install", "ref": "gadgets"},
                "origin": "package:https://downloads.example.org/plugins/gadgets-2.0.tgz#sha256=" + "0f" * 32}
# A checked plugin's site login: the room starts without it, and the card names it in words.
OPTIONAL_ROOM = {**PLUGIN_ROOM, "secrets": [{"name": "widgets-token", "kind": "token", "optional": True, "label": "Password for widgets.example",
                                             "help": "That site's own login, not your OpenAssist password."}]}
INSTANCES = {"bundled-mcp": BUNDLED_MCP, "gmail-connector": GMAIL, "browser-room": BROWSER_ROOM, "optional-room": OPTIONAL_ROOM,
             "plugin-room": PLUGIN_ROOM, "registry-room": REGISTRY_ROOM, "summarized-room": SUMMARIZED, "package-room": PACKAGE_ROOM, "memory-policy": MEMORY_POLICY}


def edited(base: dict, **fields) -> dict:
    out = copy.deepcopy(base)
    out.update(fields)
    return out


@pytest.mark.parametrize("name", INSTANCES)
def test_a_hand_written_instance_validates_and_round_trips(name):
    spec = INSTANCES[name]
    assert check(spec, SCHEMA) == []
    assert ws.WorkloadSpec.from_dict(spec).to_dict() == spec


ROW = MEMORY_POLICY["namespaces"][1]
REFUSALS = {
    "a secret value in place of a name": edited(GMAIL, secret_names=["sk-ant-api03-" + "Ab1" * 12]),
    "a secret value keyed by its name": edited(GMAIL, secret_names={"anthropic": "sk-ant-api03-x"}),
    "an effect the schema does not know": edited(BROWSER_ROOM, shell=["rm"]),
    "an unknown workload type": edited(GMAIL, workload_type="plugin-room"),
    "an unknown isolation": edited(GMAIL, isolation="none"),
    "an unknown trust": edited(GMAIL, trust="trusted"),
    "an extra top-level property": edited(GMAIL, notes="x"),
    "an extra property inside identity": edited(GMAIL, identity={**ident("gmail"), "owner": "me"}),
    "an extra property inside an fs entry": edited(BROWSER_ROOM, fs=[{"path": "/work", "mode": "ro", "recursive": True}]),
    "an effect field left off": {k: v for k, v in GMAIL.items() if k != "irreversible"},
    "a bare string where a list belongs": edited(GMAIL, tools="gmail.messages.list"),
    "an egress entry with a scheme": edited(GMAIL, egress=["https://gmail.googleapis.com"]),
    "an egress wildcard": edited(GMAIL, egress=["*.googleapis.com"]),
    "an fs path that climbs out": edited(BROWSER_ROOM, fs=[{"path": "/work/../etc", "mode": "ro"}]),
    "a relative fs path": edited(BROWSER_ROOM, fs=[{"path": "work", "mode": "ro"}]),
    "an unknown fs mode": edited(BROWSER_ROOM, fs=[{"path": "/work", "mode": "wx"}]),
    "an empty caveat": edited(GMAIL, caveat=""),
    "a digest that is not a digest": edited(GMAIL, identity={**ident("gmail"), "digest": "latest"}),
    "a parent named without its digest": edited(GMAIL, narrows={"name": "gmail", "version": "2.0"}),
    "an unknown scope kind": edited(GMAIL, scope={"kind": "planet", "ref": "earth"}),
    "namespaces on a type that has none": edited(GMAIL, namespaces=MEMORY_POLICY["namespaces"]),
    "an unknown runtime": edited(PLUGIN_ROOM, runtime="firecracker"),
    "an unknown tier": edited(PLUGIN_ROOM, tier="critical"),
    "an unknown image kind": edited(PLUGIN_ROOM, image={**PLUGIN_ROOM["image"], "kind": "deb"}),
    "an image by tag, with no digest": edited(PLUGIN_ROOM, image={"kind": "oci", "ref": "ghcr.io/example/widget-mcp-server"}),
    "a package with a digest": edited(PLUGIN_ROOM, image={**PLUGIN_ROOM["image"], "kind": "pypi", "ref": "widgets==1.4"}),
    "an extra property inside an image": edited(PLUGIN_ROOM, image={**PLUGIN_ROOM["image"], "pull": "always"}),
    "a direction that is none of the three": edited(PLUGIN_ROOM, directions={"get_me": "sideways"}),
    "a direction for a name that is no tool's": edited(PLUGIN_ROOM, directions={"get me": "read"}),
    "directions as a list": edited(PLUGIN_ROOM, directions=["read", "send"]),
    "a direction that is an object": edited(PLUGIN_ROOM, directions={"get_me": {"is": "read"}}),
    "card_requires as a list": edited(PLUGIN_ROOM, card_requires=[["title"]]),
    "card_requires naming a bare string": edited(PLUGIN_ROOM, card_requires={"create_issue": "title"}),
    "a tool that requires nothing": edited(PLUGIN_ROOM, card_requires={"create_issue": []}),
    "an argument that is not a name": edited(PLUGIN_ROOM, card_requires={"create_issue": ["a title"]}),
    "an argument that is an object": edited(PLUGIN_ROOM, card_requires={"create_issue": [{"name": "title"}]}),
    "card_requires for a name that is no tool's": edited(PLUGIN_ROOM, card_requires={"create issue": ["title"]}),
    "tool_scopes as a list": edited(PLUGIN_ROOM, tool_scopes=[["issues:write"]]),
    "tool_scopes naming a bare string": edited(PLUGIN_ROOM, tool_scopes={"create_issue": "issues:write"}),
    "a tool that needs no scope": edited(PLUGIN_ROOM, tool_scopes={"create_issue": []}),
    "a scope that is not a scope": edited(PLUGIN_ROOM, tool_scopes={"create_issue": ["issues write"]}),
    "tool_scopes for a name that is no tool's": edited(PLUGIN_ROOM, tool_scopes={"create issue": ["issues:write"]}),
    "an unknown memory access": edited(PLUGIN_ROOM, capabilities={"memory": "admin", "files": []}),
    "a capability file that climbs out": edited(PLUGIN_ROOM, capabilities={"memory": "none", "files": [{"path": "/w/../etc", "mode": "ro"}]}),
    "an extra property inside capabilities": edited(PLUGIN_ROOM, capabilities={"memory": "none", "files": [], "net": True}),
    "a launch that is a string": edited(PLUGIN_ROOM, launch="widgets-mcp --stdio"),
    "a launch of two servers": edited(PLUGIN_ROOM, launch={"mcpServers": {
        **PLUGIN_ROOM["launch"]["mcpServers"], "other": {"command": "other-mcp"}}}),
    "a launch of no server": edited(PLUGIN_ROOM, launch={"mcpServers": {}}),
    "a remote server in the launch": edited(PLUGIN_ROOM, launch={"mcpServers": {"widgets": {"type": "http", "command": "widgets-mcp"}}}),
    "a command line where a command belongs": edited(PLUGIN_ROOM, launch={"mcpServers": {"widgets": {"command": "widgets-mcp --stdio"}}}),
    "an extra property inside a server": edited(PLUGIN_ROOM, launch={"mcpServers": {"widgets": {"command": "widgets-mcp", "cwd": "/"}}}),
    "an extra property beside the servers": edited(PLUGIN_ROOM, launch={**PLUGIN_ROOM["launch"], "inputs": []}),
    "a secret row that is a string": edited(PLUGIN_ROOM, secrets=["widgets-token"]),
    "a secret row with a value in it": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "token", "value": "ghp_x"}]),
    "a secret row with no kind": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token"}]),
    "an unknown secret kind": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "cookie"}]),
    "a secret name that is a value": edited(PLUGIN_ROOM, secrets=[{"name": "ghp_" + "AbC123" * 6, "kind": "token"}]),
    "a variable that is not a name": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "token", "var": "A B"}]),
    "a secret path outside the two directories": edited(PLUGIN_ROOM, secrets=[
        {"name": "widgets-token", "kind": "token", "path": "/etc/shadow"}]),
    "a secret path beside a directory's name": edited(PLUGIN_ROOM, secrets=[
        {"name": "widgets-token", "kind": "token", "path": "/tmpx/t"}]),
    "a template with no path": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "token", "template": "raw"}]),
    "an oauth secret with no service": edited(PLUGIN_ROOM, secret_names=["google"], secrets=[
        {"name": "google", "kind": "oauth", "scopes": ["gmail.readonly"]}]),
    "an oauth secret with no scopes": edited(PLUGIN_ROOM, secret_names=["google"], secrets=[
        {"name": "google", "kind": "oauth", "service": "google"}]),
    "an oauth secret with an empty scope list": edited(PLUGIN_ROOM, secret_names=["google"], secrets=[
        {"name": "google", "kind": "oauth", "service": "google", "scopes": []}]),
    "a token that names a service": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "token", "service": "google"}]),
    "an optional sign-in": edited(PLUGIN_ROOM, secret_names=["google"], secrets=[
        {"name": "google", "kind": "oauth", "service": "google", "scopes": ["gmail.readonly"], "optional": True}]),
    "an optional that is not a boolean": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "token", "optional": "yes"}]),
    "a label over two lines": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "token", "label": "Password\nfor you"}]),
    "an empty help": edited(PLUGIN_ROOM, secrets=[{"name": "widgets-token", "kind": "token", "help": ""}]),
    "an origin that is no source": edited(PLUGIN_ROOM, origin="github:acme/widgets"),
    "an origin with no kind": edited(PLUGIN_ROOM, origin="widgets"),
    "a checked origin that is not a connector's name": edited(PLUGIN_ROOM, origin="checked:Widgets Connector"),
    "a registry origin that is not namespace and name": edited(PLUGIN_ROOM, origin="registry:widgets"),
    "a registry origin that climbs": edited(PLUGIN_ROOM, origin="registry:io.example/../x"),
    "a registry origin with a dot segment": edited(PLUGIN_ROOM, origin="registry:./x"),
    "a registry origin with a query": edited(PLUGIN_ROOM, origin="registry:io.example/x?y=1"),
    "a registry origin past the bound": edited(PLUGIN_ROOM, origin="registry:io.example/" + "x" * 200),
    "a package origin over http": edited(PLUGIN_ROOM, origin="package:http://downloads.example.org/a.tgz#sha256=" + "0f" * 32),
    "a package origin with a query": edited(PLUGIN_ROOM, origin="package:https://downloads.example.org/a.tgz?t=1#sha256=" + "0f" * 32),
    "a package origin with a short pin": edited(PLUGIN_ROOM, origin="package:https://downloads.example.org/a.tgz#sha256=" + "0f" * 31),
    "a package origin with no pin": edited(PLUGIN_ROOM, origin="package:https://downloads.example.org/a.tgz"),
    "a package origin with a dot segment": edited(PLUGIN_ROOM, origin="package:https://downloads.example.org/../a.tgz#sha256=" + "0f" * 32),
    "an origin that is a list": edited(PLUGIN_ROOM, origin=["checked:widgets"]),
    "an origin spelt over two lines": edited(PLUGIN_ROOM, origin="checked:widgets\nregistry:a/b"),
    "a summary spelt over two lines": edited(SUMMARIZED, summary="Redline\nWord files"),
    "a summary with a control character": edited(SUMMARIZED, summary="Redline\x1b[31m Word files"),
    "a summary past a hundred characters": edited(SUMMARIZED, summary="x" * 101),
    "an empty summary": edited(SUMMARIZED, summary=""),
    "a summary that is a list": edited(SUMMARIZED, summary=["Redline Word files"]),
    "a memory policy with no namespaces": {k: v for k, v in MEMORY_POLICY.items() if k != "namespaces"},
    "a bare string where namespaces belong": edited(MEMORY_POLICY, namespaces="head"),
    "an unknown read mode": edited(MEMORY_POLICY, namespaces=[{**ROW, "read": "sometimes"}]),
    "an unknown write mode": edited(MEMORY_POLICY, namespaces=[{**ROW, "write": "ask"}]),
    "a namespace row with a mode left off": edited(MEMORY_POLICY, namespaces=[{k: v for k, v in ROW.items() if k != "write"}]),
    "an extra property inside a namespace row": edited(MEMORY_POLICY, namespaces=[{**ROW, "owner": "me"}]),
    "a namespace path that climbs out": edited(MEMORY_POLICY, namespaces=[{**ROW, "path": "memory/../etc"}]),
    "an absolute namespace path": edited(MEMORY_POLICY, namespaces=[{**ROW, "path": "/etc/passwd"}]),
}


@pytest.mark.parametrize("why", REFUSALS)
def test_a_refusal_fails_the_schema_and_the_dataclass(why):
    assert check(REFUSALS[why], SCHEMA), why
    with pytest.raises(ValueError):
        ws.WorkloadSpec.from_dict(REFUSALS[why])


@pytest.mark.parametrize("rows, shared", [
    ([ROW, {**ROW, "path": "memory/other/"}], "name"), ([ROW, {**ROW, "name": "other"}], "path"),
    ([ROW, {**ROW, "name": "other", "path": "MEMORY/PEOPLE/"}], "path")])
def test_two_rows_that_share_a_name_or_a_path_pass_the_schema_and_fail_the_dataclass(rows, shared):
    """A schema cannot say a list's rows are unique, so the dataclass is where this is held."""
    spec = edited(MEMORY_POLICY, namespaces=rows)
    assert check(spec, SCHEMA) == []
    with pytest.raises(ValueError, match=shared):
        ws.WorkloadSpec.from_dict(spec)


@pytest.mark.parametrize("names, rows, why", [
    (["widgets-token", "other-token"], [{"name": "widgets-token", "kind": "token"}], "secret_names"),
    ([], [{"name": "widgets-token", "kind": "token"}], "secret_names"),
    (["other-token"], [{"name": "widgets-token", "kind": "token"}], "secret_names"),
    (["widgets-token", "widgets-token"], [{"name": "widgets-token", "kind": "token"}] * 2, "twice"),
])
def test_secret_rows_that_are_not_the_secret_names_pass_the_schema_and_fail_the_dataclass(names, rows, why):
    """A schema cannot compare two lists, so the dataclass is where `secret_names` is held to be the rows' names, each once."""
    spec = edited(PLUGIN_ROOM, secret_names=names, secrets=rows)
    assert check(spec, SCHEMA) == []
    with pytest.raises(ValueError, match=why):
        ws.WorkloadSpec.from_dict(spec)


def test_a_spec_that_prints_its_secrets_prints_what_it_parsed_and_one_without_prints_none():
    spec = ws.WorkloadSpec.from_dict(PLUGIN_ROOM)
    assert spec.secrets is not None and [s.name for s in spec.secrets] == list(spec.secret_names)
    assert "secrets" not in ws.WorkloadSpec.from_dict({k: v for k, v in PLUGIN_ROOM.items() if k != "secrets"}).to_dict()
    none = ws.WorkloadSpec.from_dict(edited(PLUGIN_ROOM, secret_names=[], secrets=[]))
    assert none.secrets == () and none.to_dict()["secrets"] == []


def test_a_checked_origin_is_the_plugins_own_name_and_a_spec_without_an_origin_prints_none():
    """A schema cannot compare two fields, so the dataclass is where a plugin of the list is held to be the list's entry of its own name."""
    other = edited(PLUGIN_ROOM, origin="checked:gadgets")
    assert check(other, SCHEMA) == []
    with pytest.raises(ValueError, match="entry of its own name"):
        ws.WorkloadSpec.from_dict(other)
    bare = {k: v for k, v in PLUGIN_ROOM.items() if k != "origin"}
    assert ws.WorkloadSpec.from_dict(bare).origin is None and "origin" not in ws.WorkloadSpec.from_dict(bare).to_dict()
    assert ws.WorkloadSpec.from_dict(REGISTRY_ROOM).origin == "registry:io.github.go/mongo-server"


def test_a_refused_secret_value_is_not_echoed_by_the_dataclass():
    with pytest.raises(ValueError) as refused:
        ws.WorkloadSpec.from_dict(REFUSALS["a secret value in place of a name"])
    assert "sk-ant" not in str(refused.value)


def test_the_dataclass_enums_and_patterns_are_the_schemas():
    schema = load(SCHEMA)
    props, defs = schema["properties"], schema["$defs"]
    for field, enum in (("workload_type", ws.WorkloadType), ("trust", ws.Trust), ("isolation", ws.Isolation)):
        assert sorted(e.value for e in enum) == sorted(props[field]["enum"])
    assert sorted(e.value for e in ws.FsMode) == sorted(defs["fsEntry"]["properties"]["mode"]["enum"])
    assert sorted(e.value for e in ws.ScopeKind) == sorted(defs["scope"]["properties"]["kind"]["enum"])
    for field, enum in (("runtime", ws.Runtime), ("tier", ws.Tier)):
        assert [e.value for e in enum] == props[field]["enum"]
    assert [e.value for e in ws.ImageKind] == defs["image"]["properties"]["kind"]["enum"]
    assert [e.value for e in ws.MemoryAccess] == defs["capabilities"]["properties"]["memory"]["enum"]
    assert [e.value for e in ws.Direction] == props["directions"]["additionalProperties"]["enum"]
    assert f"^{ws.TOOL_PIN}$" == props["directions"]["propertyNames"]["pattern"]
    assert f"^{ws.TOOL_PIN}$" == props["card_requires"]["propertyNames"]["pattern"]
    assert f"^{ws.ARGUMENT}$" == props["card_requires"]["additionalProperties"]["items"]["pattern"]
    assert f"^{ws.TOOL_PIN}$" == props["tool_scopes"]["propertyNames"]["pattern"]
    assert f"^{SCOPE}$" == props["tool_scopes"]["additionalProperties"]["items"]["pattern"]
    assert f"^{ws.IMAGE_DIGEST}$" == defs["image"]["properties"]["digest"]["pattern"]
    assert f"^{ws.PIN}$" == defs["image"]["properties"]["extra"]["items"]["pattern"]
    assert f"^{ws.IMAGE_REF}$" == defs["image"]["properties"]["ref"]["pattern"]
    server = defs["launch"]["properties"]["mcpServers"]["additionalProperties"]["properties"]["env"]
    assert f"^{ENV_NAME.pattern}$" == server["propertyNames"]["pattern"]
    assert f"^{ws.NAME}$" == defs["launch"]["properties"]["mcpServers"]["propertyNames"]["pattern"]
    secret = defs["secretRow"]["properties"]
    assert [e.value for e in SecretKind] == secret["kind"]["enum"]
    assert f"^{layout.PATH}$" == secret["path"]["pattern"] and layout.MAX_TEMPLATE == secret["template"]["maxLength"]
    assert f"^{ENV_NAME.pattern}$" == secret["var"]["pattern"] and f"^{ws.NAME}$" == secret["service"]["pattern"]
    assert f"^{SCOPE}$" == secret["scopes"]["items"]["pattern"]
    assert (f"^{LABEL}$", f"^{HELP}$") == (secret["label"]["pattern"], secret["help"]["pattern"])
    row = defs["namespace"]["properties"]
    # The enum's order is the narrowing order: a child moves a row only to the right.
    assert [e.value for e in ws.ReadMode] == row["read"]["enum"]
    assert [e.value for e in ws.WriteMode] == row["write"]["enum"]
    identity = defs["identity"]["properties"]
    assert f"^{ws.ORIGIN}$" == props["origin"]["pattern"]
    assert f"^{ws.SUMMARY}$" == props["summary"]["pattern"]
    patterns = {
        ws.NAME: identity["name"], ws.VERSION: identity["version"], ws.DIGEST: identity["digest"],
        ws.TOOL: defs["toolName"], ws.HOST: defs["host"], ws.SECRET: defs["secretName"],
        ws.URL_CLASS: defs["urlClass"], ws.REF: defs["scope"]["properties"]["ref"],
        ws.NAMESPACE: row["name"], ws.NAMESPACE_PATH: row["path"],
    }
    assert all(f"^{mine}$" == theirs["pattern"] for mine, theirs in patterns.items())


def covers(parent: dict, entry: dict) -> bool:
    inside = entry["path"] == parent["path"] or entry["path"].startswith(parent["path"].rstrip("/") + "/")
    return inside and (parent["mode"] == "rw" or entry["mode"] == "ro")


def widening(child: dict, parent: dict) -> list[str]:
    """What `child` adds beyond narrowing `parent`; empty when it only narrows."""
    if child.get("narrows") != parent["identity"]:
        return ["narrows does not name this parent"]
    found = [f"{key} adds {sorted(set(child[key]) - set(parent[key]))}"
             for key in ("tools", "egress", "secret_names") if set(child[key]) - set(parent[key])]
    found += [f"fs widens {e}" for e in child["fs"] if not any(covers(p, e) for p in parent["fs"])]
    found += [f"{t} is no longer irreversible" for t in parent["irreversible"]
              if t in child["tools"] and t not in child["irreversible"]]
    found += [f"{c} is no longer denied" for c in parent["deny_url_classes"] if c not in child["deny_url_classes"]]
    found += namespace_widening(child.get("namespaces", []), parent.get("namespaces", []))
    return found


READ_ORDER, WRITE_ORDER = ["always", "clean", "none"], ["always", "held", "owner", "none"]


def namespace_widening(child: list[dict], parent: list[dict]) -> list[str]:
    """A child names its parent's namespaces and no others, and moves a row only right along the orders."""
    kept = {p["name"]: p for p in parent}
    found = [f"namespace {c['name']} is not the parent's" for c in child if c["name"] not in kept]
    found += [f"namespace {n} is dropped" for n in kept if n not in {c["name"] for c in child}]
    for c in (c for c in child if c["name"] in kept):
        p = kept[c["name"]]
        found += [f"namespace {c['name']} {mode} widens {p[mode]} to {c[mode]}"
                  for mode, order in (("read", READ_ORDER), ("write", WRITE_ORDER))
                  if order.index(c[mode]) < order.index(p[mode])]
        found += [f"namespace {c['name']} moves {p['path']} to {c['path']}"] if c["path"] != p["path"] else []
    return found


NARROWER = edited(
    BROWSER_ROOM, identity=ident("amazon-cart", "0.2"), narrows=BROWSER_ROOM["identity"],
    tools=["browser.open", "browser.read", "browser.click", "browser.submit"], egress=["www.amazon.com"],
    fs=[{"path": "/home/room/profile/session", "mode": "rw"}], secret_names=[],
    deny_url_classes=["checkout", "buy-now", "account", "gift-cards"],
)


def test_the_schema_carries_narrows_and_the_rule_but_not_the_comparison():
    assert check(NARROWER, SCHEMA) == []
    assert ws.WorkloadSpec.from_dict(NARROWER).to_dict() == NARROWER
    assert "may only narrow" in load(SCHEMA)["properties"]["narrows"]["description"]
    assert widening(NARROWER, BROWSER_ROOM) == []


@pytest.mark.parametrize("child", [
    edited(NARROWER, egress=["www.amazon.com", "www.example.com"]),
    edited(NARROWER, tools=[*NARROWER["tools"], "browser.screenshot"]),
    edited(NARROWER, secret_names=["amazon.login", "amazon.card"]),
    edited(NARROWER, fs=[{"path": "/home/room", "mode": "rw"}]),
    edited(NARROWER, deny_url_classes=["checkout"]),
    edited(NARROWER, irreversible=[]),
    edited(NARROWER, narrows=ident("another-parent")),
], ids=["a host", "a tool", "a secret", "a wider fs path", "a lifted denial", "a tool made reversible", "another parent"])
def test_a_child_that_widens_its_parent_is_found(child):
    assert widening(child, BROWSER_ROOM)


def test_an_fs_child_may_not_take_write_where_the_parent_gave_read():
    parent = edited(BROWSER_ROOM, fs=[{"path": "/work", "mode": "ro"}])
    child = edited(NARROWER, narrows=parent["identity"], fs=[{"path": "/work/a", "mode": "rw"}])
    assert widening(child, parent) == ["fs widens {'path': '/work/a', 'mode': 'rw'}"]


NARROWER_POLICY = edited(
    MEMORY_POLICY, identity=ident("memory-namespaces", "1.1"), narrows=MEMORY_POLICY["identity"],
    namespaces=[
        {"name": "head", "path": "MEMORY.md", "read": "none", "write": "none"},
        {"name": "people", "path": "memory/people/", "read": "always", "write": "owner"},
        {"name": "days", "path": "memory/", "read": "clean", "write": "held"},
        {"name": "sources", "path": "sources/", "read": "none", "write": "none"},
    ],
)


def test_a_child_policy_that_only_narrows_is_found_to_narrow():
    assert check(NARROWER_POLICY, SCHEMA) == []
    assert ws.WorkloadSpec.from_dict(NARROWER_POLICY).to_dict() == NARROWER_POLICY
    assert widening(NARROWER_POLICY, MEMORY_POLICY) == []
    assert "right along" in load(SCHEMA)["properties"]["narrows"]["description"]


def narrower_with(row: dict) -> dict:
    """`NARROWER_POLICY` with the row named `row["name"]` replaced (or added) by `row`."""
    rows = [r for r in NARROWER_POLICY["namespaces"] if r["name"] != row["name"]]
    return edited(NARROWER_POLICY, namespaces=[*rows, row])


@pytest.mark.parametrize("row, said", [
    ({"name": "people", "path": "memory/people/", "read": "always", "write": "always"}, "write widens held to always"),
    ({"name": "head", "path": "MEMORY.md", "read": "always", "write": "none"}, "read widens clean to always"),
    ({"name": "head", "path": "MEMORY.md", "read": "none", "write": "always"}, "write widens owner to always"),
    ({"name": "diary", "path": "memory/diary/", "read": "none", "write": "none"}, "diary is not the parent's"),
    ({"name": "people", "path": "memory/", "read": "always", "write": "held"}, "moves memory/people/ to memory/"),
], ids=["a held write made free", "a clean read made free", "an owner write made free", "a new namespace", "a row moved"])
def test_a_child_policy_that_widens_a_row_or_adds_one_is_found(row, said):
    assert any(said in found for found in widening(narrower_with(row), MEMORY_POLICY))


def test_a_child_policy_that_drops_a_row_is_found_because_a_path_no_row_names_is_readable():
    child = edited(NARROWER_POLICY, namespaces=NARROWER_POLICY["namespaces"][:-1])
    assert widening(child, MEMORY_POLICY) == ["namespace sources is dropped"]


def test_a_plugin_spec_without_the_plugin_fields_is_still_a_spec_and_prints_without_them():
    """The four fields are the plugin store's; the other specs carry none, and printing adds no key they did not have."""
    spec = ws.WorkloadSpec.from_dict(BUNDLED_MCP)
    assert (spec.image, spec.runtime, spec.tier, spec.capabilities, spec.launch) == (None, None, None, None, None)
    assert not {"image", "runtime", "tier", "capabilities", "launch"} & set(spec.to_dict())


@pytest.mark.parametrize("image", [
    {"kind": "oci", "ref": "ghcr.io/example/w:1.2", "digest": "sha256:" + "0f" * 32},
    {"kind": "oci", "ref": "ghcr.io/example/w@sha256:" + "0f" * 32, "digest": "sha256:" + "0f" * 32},
    {"kind": "oci", "ref": "ghcr.io/Example/W+x=y", "digest": "sha256:" + "0f" * 32},
    {"kind": "oci", "ref": "ghcr.io/example/" + "w" * 300, "digest": "sha256:" + "0f" * 32},
    {"kind": "pypi", "ref": "widgets>=1"}, {"kind": "pypi", "ref": "widgets==1", "extra": ["pysocks"]},
    {"kind": "npm", "ref": "widgets"}, {"kind": "npm", "ref": "@example/widgets@latest"},
    {"kind": "npm", "ref": "widgets@1"}, {"kind": "npm", "ref": "widgets@1.x"}, {"kind": "npm", "ref": "widgets@1.2"},
    {"kind": "npm", "ref": "@example/widgets@1.x"}, {"kind": "npm", "ref": "widgets@^1.2.3"}, {"kind": "npm", "ref": "widgets@1.2.3.4"},
    {"kind": "npm", "ref": "widgets@1.2.3", "extra": ["pysocks==1.7.1"]},
])
def test_an_image_the_schema_cannot_tell_from_a_good_one_is_refused_by_the_dataclass(image):
    """The schema holds the shape; each kind's own form of `ref` (no tag, an exact version) is the dataclass's."""
    with pytest.raises(ValueError):
        ws.WorkloadSpec.from_dict(edited(PLUGIN_ROOM, image=image))


@pytest.mark.parametrize("ref", ["widgets@1.2.3", "@example/widgets@2025.1.14", "widgets@1.2.3-rc.1"])
def test_an_npm_package_is_one_full_three_part_version(ref):
    assert ws.Image.from_dict({"kind": "npm", "ref": ref}).ref == ref


@pytest.mark.parametrize("field, value", [("runtime", "MY-SECRET-VALUE-LEAK"), ("tier", "MY-SECRET-VALUE-LEAK")])
def test_a_refused_runtime_or_tier_does_not_echo_it(field, value):
    with pytest.raises(ValueError) as refused:
        ws.WorkloadSpec.from_dict(edited(PLUGIN_ROOM, **{field: value}))
    assert value not in str(refused.value) and field in str(refused.value)


def test_the_launch_is_part_of_what_the_spec_hashes_to():
    """The room's command and environment are read from `launch`, so a spec that changes it is another spec."""
    from core.plugins.domain.canonical import intact, seal

    sealed = seal(ws.WorkloadSpec.from_dict(PLUGIN_ROOM))
    assert intact(sealed)
    other = {**PLUGIN_ROOM["launch"]["mcpServers"]["widgets"], "args": ["--stdio", "--debug"]}
    moved = ws.WorkloadSpec.from_dict({**sealed.to_dict(), "launch": {"mcpServers": {"widgets": other}}})
    assert not intact(moved) and seal(moved).identity.digest != sealed.identity.digest


def test_the_secrets_are_part_of_what_the_spec_hashes_to():
    """Where a secret is laid out and how it is exported is the room's, so a spec that changes a row is another spec."""
    from core.plugins.domain.canonical import intact, seal

    sealed = seal(ws.WorkloadSpec.from_dict(PLUGIN_ROOM))
    assert intact(sealed)
    moved = ws.WorkloadSpec.from_dict({**sealed.to_dict(), "secrets": [
        {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN", "path": "/tmp/token"}]})
    assert not intact(moved) and seal(moved).identity.digest != sealed.identity.digest


def test_card_requires_for_a_tool_the_spec_gives_no_direction_passes_the_schema_and_fails_the_dataclass():
    """A schema cannot compare two objects' keys, so the dataclass is where `card_requires` is held to name tools of `directions`."""
    spec = edited(PLUGIN_ROOM, card_requires={"search_code": ["query"]})
    assert check(spec, SCHEMA) == []
    with pytest.raises(ValueError, match="card_requires"):
        ws.WorkloadSpec.from_dict(spec)
    without = {k: v for k, v in PLUGIN_ROOM.items() if k != "directions"}
    with pytest.raises(ValueError, match="card_requires"):
        ws.WorkloadSpec.from_dict(without)


def test_a_spec_that_prints_card_requires_prints_what_it_parsed_and_one_without_prints_none():
    spec = ws.WorkloadSpec.from_dict(PLUGIN_ROOM)
    assert spec.card_requires == (("create_issue", ("title",)),) and spec.to_dict()["card_requires"] == {"create_issue": ["title"]}
    older = ws.WorkloadSpec.from_dict({k: v for k, v in PLUGIN_ROOM.items() if k != "card_requires"})
    assert older.card_requires is None and "card_requires" not in older.to_dict()
    assert ws.WorkloadSpec.from_dict(edited(PLUGIN_ROOM, card_requires={})).to_dict()["card_requires"] == {}


def test_tool_scopes_for_a_tool_the_spec_gives_no_direction_passes_the_schema_and_fails_the_dataclass():
    spec = edited(PLUGIN_ROOM, tool_scopes={"search_code": ["repo:read"]})
    assert check(spec, SCHEMA) == []
    with pytest.raises(ValueError, match="tool_scopes"):
        ws.WorkloadSpec.from_dict(spec)


def test_a_spec_prints_the_scopes_its_tools_need_and_one_written_before_prints_none():
    spec = ws.WorkloadSpec.from_dict(PLUGIN_ROOM)
    assert spec.tool_scopes == (("create_issue", ("repo:read", "issues:write")),)
    assert spec.to_dict()["tool_scopes"] == {"create_issue": ["repo:read", "issues:write"]}
    older = ws.WorkloadSpec.from_dict({k: v for k, v in PLUGIN_ROOM.items() if k != "tool_scopes"})
    assert older.tool_scopes is None and "tool_scopes" not in older.to_dict()
