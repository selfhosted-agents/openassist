"""`ClaimVerbs` is the shape the owner's page calls and `InProcessMemoryService` is the one thing that fills it."""

from __future__ import annotations

import inspect

import pytest

from core.memory import claimverbs
from core.memory.adapters.inprocess import InProcessMemoryService
from core.memory.app import claim_actions

VERBS = ("create_claim", "edit_claim", "pin_claim", "unpin_claim", "forget_claim", "move_claim", "restore_claim")


def _shape(function) -> list[tuple]:
    sig = inspect.signature(function)
    return [(p.name, p.kind, p.default) for p in sig.parameters.values() if p.name != "self"]


def test_the_protocol_names_the_seven_verbs_and_the_service_fills_each_one_with_its_parameters():
    named = {n for n, _ in inspect.getmembers(claimverbs.ClaimVerbs, inspect.isfunction)
             if not n.startswith("_")}
    assert named == set(VERBS)
    assert isinstance(InProcessMemoryService(), claimverbs.ClaimVerbs)
    for verb in VERBS:
        assert _shape(getattr(InProcessMemoryService, verb)) == _shape(
            getattr(claimverbs.ClaimVerbs, verb)), verb


@pytest.mark.parametrize("name", ["ClaimGone", "NoRoom", "NotPinned"])
def test_a_refusal_is_one_class_from_wherever_it_is_imported(name):
    assert getattr(claim_actions, name) is getattr(claimverbs, name)
