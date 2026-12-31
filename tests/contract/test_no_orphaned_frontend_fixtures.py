"""`frontend/tests/fixtures/` holds only fixtures the tree actually reads."""
from __future__ import annotations

from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "frontend" / "tests" / "fixtures"

#: Every file under fixtures/ that the tree actually reads, as a path relative
#: to fixtures/ itself. Anything else under fixtures/ is an orphan.
_CONSUMED = frozenset({
    Path("wire") / "turn-trace.json",
    # The install card of a space made from each shipped template, written by deploy/wire-space-cards.py and held to a fresh run by tests/spaces/test_card_fixture.py;
    # frontend/tests/space-install-real-card.test.tsx imports it.
    Path("wire") / "space-cards.json",
    # A write held in Act and the same write in an Ask chat, as the queue serves them, written by tests/api/test_ask_card_is_act_card.py
    # (`OA_WRITE_FIXTURES=1`) and held to a fresh run; frontend/tests/gate4-ask-card.test.tsx imports it.
    Path("wire") / "ask-act-cards.json",
    # A Manual chat's `mkdir` held by the real sentinel and served by the console, written by tests/security/test_chat_offer_live.py
    # (`OA_WRITE_FIXTURES=1`) and held to a fresh run; frontend/tests/chat-offer-live-card.test.tsx imports it.
    Path("wire") / "chat-offer-card.json",
    # `GET /spaces/templates` as the console serves it, held to the shipped templates by tests/spaces/test_card_fixture.py;
    # frontend/tests/space-new.test.tsx imports it.
    Path("wire") / "space-templates.json",
    # The refused turn the door sends (live `done` frame and the stored row) and the reach of a turn's background tasks (spawn step, work line, strip node), each
    # written by the test beside it (`OA_WRITE_FIXTURES=1`) and held to a fresh run; frontend/tests/refusal-and-pick.test.tsx imports both.
    Path("wire") / "refusal.json",
    # `GET /runs/{id}` for a run with a conversation and one with none, written by tests/api/test_run_opened_fixture.py (`OA_WRITE_FIXTURES=1`) and held to a fresh
    # run; frontend/tests/turn-trace.test.tsx imports it.
    Path("wire") / "run-opened.json",
    Path("wire") / "child-reach.json",
    # One table of model-call rows and what each says of its price, held by both halves of the rule: tests/agent/test_self_state.py reads it through
    # core/cost/pricestate.py, frontend/tests/clock-and-price.test.ts through kernel/lib/price.ts.
    Path("price-rule.json"),
    # One table of tool-call rows and whether each is a refused call, held by both halves of the rule: tests/api/test_events_refusals.py reads it through
    # core/runs/toolrefused.py and GET /events?refused=1, frontend/tests/refused-everywhere.test.tsx through kernel/lib/calls.ts.
    Path("refused-rule.json"),
    # The mark's rules cut out of src/index.css, imported by mark.test.tsx so jsdom can compute each state's still pose.
    Path("css.ts"),
    # Imported by the memory and agents roster (including analyst) screen tests.
    Path("deferred.ts"),
    # Imported by the columns and palette tests; the one frontend file that reads core/ off disk.
    Path("tokens.ts"),
    # Imported by the three install card tests.
    Path("plugincard.ts"),
    # Imported by the Settings page tests: the empty, valid answer to each read the long page makes.
    Path("settingsWorld.ts"),
    # The example lab file's throwaway CA, imported by lan-ca-row.test.tsx (a frontend test reads no file outside frontend/).
    Path("lanCa.ts"),
})


def _all_files() -> list[Path]:
    return sorted(
        p.relative_to(FIXTURES) for p in FIXTURES.rglob("*") if p.is_file()
    )


def test_fixtures_dir_still_exists_with_the_wire_fixture():
    assert FIXTURES.is_dir(), "frontend/tests/fixtures/ went missing"
    assert (FIXTURES / "wire" / "turn-trace.json").is_file(), (
        "wire/turn-trace.json is the one consumed fixture; it must stay"
    )


def test_no_orphaned_fixtures():
    orphans = [p for p in _all_files() if p not in _CONSUMED]
    assert not orphans, (
        "orphaned fixtures with no consumer in the tree "
        f"(extend _CONSUMED only for a file something opens): {orphans}"
    )


@pytest.mark.parametrize("name", sorted(_CONSUMED))
def test_consumed_fixtures_still_on_disk(name):
    assert (FIXTURES / name).is_file(), f"consumed fixture {name} went missing"
