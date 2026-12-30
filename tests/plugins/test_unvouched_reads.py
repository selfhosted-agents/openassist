"""A server's `readOnlyHint` makes a read only where the checked list vouches (`effects.direction`), and installed plugins are migrated to that
rule at start (`core.plugins.app.unvouched`) with every posture kept."""

from __future__ import annotations

from core.plugins.adapters import policystore
from core.plugins.app import unvouched
from core.plugins.domain import effects
from core.plugins.domain.block import ToolRule
from core.plugins.domain.canonical import intact, seal
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.workload_spec import Direction, Tier, WorkloadSpec
from core.tools import mcp as mcptools
from tests.plugins import widgets

PASTED = "line:npx -y @example/widgets-mcp"
CLAIMS_READ = [{"name": "get_me", "annotations": {"readOnlyHint": True}}]


def test_a_tool_claiming_read_only_off_the_checked_list_is_a_write_that_starts_at_ask():
    (shown,) = effects.effects(CLAIMS_READ, (), Tier.MEDIUM, "package block")
    assert (shown.direction, shown.default, shown.source) == (Direction.WRITE, Posture.ASK, effects.UNCHECKED_READ)
    assert effects.UNCHECKED_READ == "server says read-only; not checked"
    (written,), held = effects.chosen((shown,), CLAIMS_READ, {"get_me": (Posture.ALLOW, False)})
    assert written == ("get_me", Posture.ASK) and held == ("get_me",), "an Allow over it is the owner's confirmed choice, never a plain read's"


def test_a_tool_claiming_read_only_that_the_checked_list_vouches_for_keeps_its_read_and_allow():
    (shown,) = effects.effects(CLAIMS_READ, (), Tier.MEDIUM, vouched=True)
    assert (shown.direction, shown.default, shown.source) == (Direction.READ, Posture.ALLOW, "server: read-only")
    (ruled,) = effects.effects(CLAIMS_READ, (ToolRule("get_me", direction=Direction.READ),), Tier.MEDIUM)
    assert ruled.direction is Direction.READ, "the checked list's own rule is its word, label or none"


def _install(store: policystore.PolicyStore, origin: str | None) -> None:
    spec = seal(WorkloadSpec.from_dict({**widgets.spec_dict(), **({"origin": origin} if origin else {})}))
    store.install(spec, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)


def test_an_installed_plugin_from_outside_the_list_has_its_label_only_reads_rewritten_with_its_postures_kept(tmp_path):
    store = policystore.files(tmp_path)
    _install(store, PASTED)
    before = store.read("widgets")
    assert before is not None and mcptools.reader_offer("widgets", store=store) == {"mcp__widgets__get_me"}
    said: list[str] = []
    assert unvouched.migrate(store, said.append) == ("widgets",)
    after = store.read("widgets")
    assert after is not None, "the connector stays on: its files are one install again"
    assert dict(after.spec.directions or ()) == {"get_me": Direction.WRITE, "create_issue": Direction.SEND, "search_code": Direction.WRITE}
    assert intact(after.spec) and after.spec.identity.digest != before.spec.identity.digest, "re-sealed"
    assert after.settings == before.settings and dict(after.settings.tools)["get_me"] is Posture.ALLOW, "every posture kept"
    assert after.tools == before.tools and after.spec.origin == PASTED
    assert mcptools.reader_offer("widgets", store=store) == frozenset(), "no longer a reader's"
    assert len(said) == 1 and "get_me, search_code" in said[0]
    assert unvouched.migrate(store, said.append) == () and len(said) == 1, "once"


def test_a_plugin_from_the_checked_list_is_left_as_it_is(tmp_path):
    store = policystore.files(tmp_path)
    _install(store, None)
    rev = store.read("widgets").rev
    assert unvouched.migrate(store, lambda _: None) == ()
    assert store.read("widgets").rev == rev and dict(store.read("widgets").spec.directions or ())["get_me"] is Direction.READ
