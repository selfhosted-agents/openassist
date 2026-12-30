"""The contributed-surface seam: a surface cannot declare a count nothing emits, or take a name the
product ships.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SURFACES = ROOT / "frontend" / "src" / "surfaces"


def test_a_declared_badge_is_a_count_something_can_emit():
    """A badge nothing lights is the worst shape a defect takes: the feature looks built."""
    from core.views.reads import contributed
    import core.api.v1                                                     # noqa: F401

    emittable = contributed.emittable()
    assert len(emittable) > 10, (
        f"only {len(emittable)} badge keys are emittable — this pin is comparing against "
        f"an empty set, which every manifest satisfies")

    declared: dict[str, str] = {}
    for path in sorted(SURFACES.rglob("*.ts*")):
        for row_id, badge in re.findall(r'id: "([^"]+)"[^\n]*?badge: "([^"]+)"',
                                        path.read_text(encoding="utf-8")):
            declared[row_id] = badge
    assert declared, "no surface declares a badge — this test is watching an empty set"

    dead = {row: badge for row, badge in declared.items() if badge not in emittable}
    assert not dead, (
        f"these rows declare a badge nothing can emit: {dead}. A declared key with no "
        f"producer renders a dot that never lights and reports nothing — register a count "
        f"in `core/views/reads/contributed.py`, or drop the badge.")


def test_a_contributed_surface_cannot_take_a_name_the_product_ships():
    """One rule, three places, and it is the whole of what makes the seam safe."""
    from core.views.reads import contributed

    for taken, register in (("approvals", contributed.count),
                            ("events", contributed.revision)):
        try:
            register(taken)(lambda conn: 0)
        except contributed.NameTaken:
            pass
        else:
            raise AssertionError(
                f"a contributed reader took {taken!r}, which the product ships — it would "
                f"overwrite the number the rail badge shows")

    from core.tools.settingtypes import Setting

    try:
        contributed.setting(Setting(key="caps.max_tokens", label="x", help="x", default=1))
    except contributed.NameTaken:
        pass
    else:
        raise AssertionError(
            "a contributed lever took an unprefixed key, so a connector can redefine what one "
            "turn may spend")
