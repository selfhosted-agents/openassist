"""`contracts/checked-list.schema.json` held to its authority, the catalog's real load path:
`core.workload.catalog.read`, then `core.plugins.adapters.checked.load`, which parses each entry
with `block.parse_entry`.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from core import lab
from core.plugins.adapters import checked
from core.plugins.domain import block
from core.plugins.domain.image import IMAGE_DIGEST
from core.plugins.ports import StoreError
from core.plugins.domain.upstream import _DAY, _REPOSITORY  # noqa: PLC2701
from core.plugins.domain.workload_spec import NAME, TOOL_PIN, VERSION, Direction, Tier
from core.workload import catalog, lan
from tests.contract.lockstep import anchored, corpus, ids, rules, sweep, sweep_ids
from tests.contract.schema_oracle import check, load
from tests.plugins.catalog import lay

SCHEMA = "checked-list.schema.json"
VECTORS = corpus("checked-list")
UNKNOWN = sweep(VECTORS["accept"], lambda at: False)


@pytest.fixture
def read(tmp_path):
    def reader(document: Any) -> None:
        checked.load(lay(tmp_path / "checked", document), lab=lab.EMPTY)
    return reader


def test_every_rule_of_the_schema_is_the_parsers_constant():
    server, tool = "/$defs/server/properties", "/$defs/tool/properties"
    assert rules(load(SCHEMA)) == {
        "/properties/name/pattern": anchored(NAME),
        "/properties/tier/enum": [t.value for t in Tier],
        "/properties/blurb/pattern": anchored(block.BLURB),
        "/properties/examples/minItems": 1,
        "/properties/examples/maxItems": block.MAX_EXAMPLES,
        "/properties/examples/items/pattern": anchored(block.EXAMPLE),
        "/properties/notes/propertyNames/pattern": anchored(TOOL_PIN),
        "/properties/notes/additionalProperties/pattern": anchored(block.NOTE),
        "/properties/verbs/propertyNames/pattern": anchored(TOOL_PIN),
        "/properties/verbs/additionalProperties/pattern": anchored(block.VERB),
        "/properties/load_with/propertyNames/pattern": anchored(TOOL_PIN),
        "/properties/load_with/additionalProperties/items/pattern": anchored(TOOL_PIN),
        "/properties/then/propertyNames/pattern": anchored(TOOL_PIN),
        "/properties/then/additionalProperties/pattern": anchored(TOOL_PIN),
        "/properties/version/pattern": anchored(VERSION),
        "/properties/digest/pattern": anchored(IMAGE_DIGEST),
        "/$defs/block/properties/servers/minProperties": 1,
        "/$defs/block/properties/servers/propertyNames/pattern": anchored(NAME),
        "/$defs/server/allOf/0/if/properties/secrets/minItems": 1,
        "/$defs/server/allOf/0/then/properties/lan/items/properties/scheme/not/const": lan.SCHEMES[0],
        f"{server}/tools/propertyNames/pattern": anchored(TOOL_PIN),
        f"{server}/lan/maxItems": lan.MAX_LAN,
        f"{server}/session/const": block.SESSION_CHAT,
        f"{server}/lan/items/allOf/1/if/properties/scheme/const": "ssh",
        f"{server}/lan/items/allOf/1/then/properties/port/const": lan.SSH_PORT,
        # `parse(checked=True)`: the catalog may also mark a tool `read`.
        f"{tool}/direction/enum": [d.value for d in Direction],
        f"{tool}/off_only/const": True,
        "/$defs/upstream/properties/repository/pattern": anchored(_REPOSITORY),
        "/$defs/upstream/properties/last_release/pattern": anchored(_DAY),
    }


def test_the_schema_names_exactly_the_keys_the_parser_reads():
    schema = load(SCHEMA)
    assert schema["required"] == ["name", "tier", "block", "launch"]
    assert set(schema["properties"]) == {"name", "tier", "block", "launch", "version", "digest", "upstream", "blurb", "notes", "verbs", "load_with", "then", "examples"}
    server = schema["$defs"]["server"]
    assert server["required"] == ["image"] and list(server["properties"]) == ["image", *block.SERVER_KEYS]
    assert list(schema["$defs"]["tool"]["properties"]) == list(block.CHECKED_TOOL_KEYS)


def test_the_block_is_the_packages_and_the_launch_is_the_specs():
    refs = re.findall(r'"\$ref": "([^"#]+#[^"]*)"', json.dumps(load(SCHEMA)))
    assert {ref.split("#")[0] for ref in refs} == {"permissions.schema.json", "workload-spec.schema.json"}
    assert "workload-spec.schema.json#/$defs/launch" in refs


def test_every_shipped_entry_file_validates():
    files = sorted(file for file in checked.path().glob("*.json") if not file.name.startswith("_"))
    assert files
    for file in files:
        assert check(json.loads(file.read_text(encoding="utf-8")), SCHEMA) == [], file.name
    assert set(catalog.LISTS) == {catalog.SPACES}, "a new list file of the catalog needs a schema here too"


@pytest.mark.parametrize("entry", VECTORS["accept"], ids=ids(VECTORS["accept"]))
def test_an_accept_vector_loads_and_passes_the_schema(entry, read):
    read(entry["document"])
    assert check(entry["document"], SCHEMA) == []


@pytest.mark.parametrize("entry", VECTORS["refuse"], ids=ids(VECTORS["refuse"]))
def test_a_refuse_vector_fails_the_load_and_the_schema_unless_parser_only(entry, read):
    with pytest.raises(StoreError, match=re.escape(entry["field"])):
        read(entry["document"])
    assert bool(check(entry["document"], SCHEMA)) is not entry.get("parser_only", False)


@pytest.mark.parametrize(("vector", "at", "document"), UNKNOWN, ids=sweep_ids(UNKNOWN))
def test_an_unknown_key_at_any_object_fails_both(vector, at, document, read):
    with pytest.raises(StoreError):
        read(document)
    assert check(document, SCHEMA)
