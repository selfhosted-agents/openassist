"""A space is data that arranges plugins and memory, so `core/spaces` reaches them through their
ports alone (`docs/specs/spaces.md`).
"""

from __future__ import annotations

import tomllib

from tests.architecture.strict_packages import ROOT
from tests.architecture.test_memory_door import imported

CONTRACT = "core.spaces reaches plugins and memory only through their ports"
PORTS = ("core.plugins.ports", "core.memory.ports")
CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def forbidden() -> list[str]:
    (contract,) = [c for c in CONFIG["tool"]["importlinter"]["contracts"] if c["name"] == CONTRACT]
    return contract["forbidden_modules"]


def past_the_ports(source: str, module: str) -> list[tuple[int, str]]:
    return [(line, name) for line, name in imported(source, module)
            if any(name == f or name.startswith(f + ".") for f in forbidden())]


def test_nothing_in_core_spaces_reaches_past_the_ports_of_plugins_and_memory():
    found = [f"{path.relative_to(ROOT)}:{line} imports {name}"
             for path in sorted((ROOT / "core" / "spaces").rglob("*.py"))
             for line, name in past_the_ports(path.read_text(encoding="utf-8"), ".".join(path.relative_to(ROOT).with_suffix("").parts))]
    assert not found, "\n".join(found)


def test_the_walk_bites_on_every_way_in_and_lets_the_two_ports_through():
    bad = ("import core.plugins.domain.fields\nfrom core.plugins.adapters import checked\nfrom core.memory import door\n"
           "def f():\n    from core.memory.app import areas\n    import importlib\n    importlib.import_module('core.api.v1._base')\n")
    assert [name for _, name in past_the_ports(bad, "core.spaces.app.x")] == [
        "core.plugins.domain.fields", "core.plugins.adapters", "core.plugins.adapters.checked", "core.memory.door",
        "core.memory.app", "core.memory.app.areas", "core.api.v1._base"]
    assert not past_the_ports("from core.plugins.ports import Connectors\nfrom core.memory import ports\nfrom core.memory.ports import X\n",
                              "core.spaces.app.x")


def test_the_contract_forbids_the_inside_of_both_packages_and_never_their_ports():
    assert not [f for f in forbidden() if f in PORTS or any(p.startswith(f + ".") for p in PORTS)]
    assert {"core.plugins.domain", "core.plugins.app", "core.plugins.adapters", "core.memory.adapters", "core.memory.door"} <= set(forbidden())
