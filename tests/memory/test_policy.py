"""The memory namespace policy: the shipped instance, and the answers `core.memory.app.policy` gives the door."""

from __future__ import annotations

import hashlib
import json

import pytest

from core.memory.app import policy
from core.plugins.domain import workload_spec as ws
from tests.contract.schema_oracle import check
from tests.memory.conftest import Seen

CLEAN, WEB, READ_MEMORY = Seen(), Seen(internet=True), Seen(memory=True)

#: `docs/specs/5-memory.md`, "Namespace policy"'s table: namespace, read, write.
TABLE = [("head", "always", "owner"), ("people", "always", "held"), ("areas", "always", "held"),
         ("days", "always", "always"), ("persona", "always", "owner"), ("sources", "always", "none")]


def shipped() -> dict:
    return json.loads(policy.path().read_text(encoding="utf-8"))


def policy_of(rows: list[dict]) -> policy.Policy:
    return policy.Policy(tuple(ws.Namespace.from_dict(r) for r in rows))


def test_the_shipped_instance_is_the_table_of_the_design_and_a_valid_spec():
    raw = shipped()

    assert check(raw, "workload-spec.schema.json") == []
    spec = ws.WorkloadSpec.from_dict(raw)
    assert spec.to_dict() == raw
    assert (spec.workload_type, spec.trust, spec.isolation) == (
        ws.WorkloadType.MEMORY_NAMESPACE_POLICY, ws.Trust.FIRST_PARTY, ws.Isolation.IN_PROCESS)
    assert [(n.name, n.read.value, n.write.value) for n in spec.namespaces or ()] == TABLE


def test_the_digest_names_the_rows_it_was_admitted_with():
    rows = shipped()["namespaces"]
    canonical = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()

    assert shipped()["identity"]["digest"] == hashlib.sha256(canonical).hexdigest()


@pytest.mark.parametrize("path, namespace", [
    ("MEMORY.md", "head"), ("PERSONA.md", "persona"), ("memory/2026-10-24.md", "days"),
    ("memory/people/ada.md", "people"), ("memory/areas/home.md", "areas"),
    ("sources/gmail/inbox.md", "sources"), ("INDEX.md", ""), ("PENDING-HEAD.md", ""),
    ("notes.md", ""), ("memory.md/x.md", "")])
def test_a_note_belongs_to_the_row_that_holds_it_and_the_longest_path_wins(path, namespace):
    assert policy.namespace_of(path) == namespace


@pytest.mark.parametrize("path, namespace", [("memory.md", "head"), ("Memory/People/Ada.md", "people"),
                                              ("SOURCES/x.md", "sources")])
def test_a_spelling_the_disk_reads_as_the_same_file_is_the_same_namespace(path, namespace):
    assert policy.namespace_of(path) == namespace


def test_every_namespace_of_the_shipped_policy_is_read_by_a_turn_that_has_read_the_internet():
    for name, _, _ in TABLE:
        assert all(policy.read_allowed(name, p) for p in (CLEAN, WEB, READ_MEMORY, None))


@pytest.mark.parametrize("posture, allowed", [
    (CLEAN, True), (READ_MEMORY, True), (WEB, False), (Seen(memory=True, internet=True), False),
    (None, False)])
def test_a_clean_read_needs_a_session_that_has_read_no_internet_and_none_is_not_that(posture, allowed):
    """Reading memory is not taint (a recall must not trip it); a posture nobody measured is."""
    rows = policy_of([{"name": "diary", "path": "memory/", "read": "clean", "write": "always"}])

    assert rows.read_allowed("diary", posture) is allowed


def test_a_none_read_is_closed_to_every_posture_and_always_is_open_to_every_posture():
    rows = policy_of([{"name": "vault", "path": "vault/", "read": "none", "write": "none"},
                      {"name": "open", "path": "open/", "read": "always", "write": "none"}])

    assert not any(rows.read_allowed("vault", p) for p in (CLEAN, WEB, None))
    assert all(rows.read_allowed("open", p) for p in (CLEAN, WEB, None))


def test_a_write_mode_is_the_rows_and_an_unnamed_path_is_not_writable():
    assert [policy.write_mode(name).value for name, _, _ in TABLE] == [w for _, _, w in TABLE]
    assert policy.write_mode("") is ws.WriteMode.NONE
    assert policy.read_allowed("", WEB), "a path no row names is readable"


def test_a_session_with_no_posture_is_tainted_and_one_that_only_read_memory_is_not():
    assert policy.tainted(None) and policy.tainted(WEB)
    assert not policy.tainted(CLEAN) and not policy.tainted(READ_MEMORY)


@pytest.mark.parametrize("body", [
    None, "{", "[]", json.dumps({**json.loads('{}')}),
], ids=["a missing file", "broken json", "not an object", "an empty object"])
def test_a_policy_that_cannot_be_read_raises_and_names_nothing_of_the_file(tmp_path, monkeypatch, body):
    file = tmp_path / "memory.json"
    if body is not None:
        file.write_text(body, encoding="utf-8")
    monkeypatch.setattr(policy, "path", lambda: file)
    policy.current.cache_clear()
    try:
        with pytest.raises(policy.PolicyError) as refused:
            policy.current()
        assert str(tmp_path) not in str(refused.value)
    finally:
        policy.current.cache_clear()


def test_a_spec_of_another_type_is_not_a_memory_policy(tmp_path, monkeypatch):
    other = {k: v for k, v in shipped().items() if k != "namespaces"}
    other["workload_type"] = "bundled-mcp"
    file = tmp_path / "memory.json"
    file.write_text(json.dumps(other), encoding="utf-8")
    monkeypatch.setattr(policy, "path", lambda: file)
    policy.current.cache_clear()
    try:
        with pytest.raises(policy.PolicyError):
            policy.current()
    finally:
        policy.current.cache_clear()


def test_the_file_is_read_once():
    policy.current.cache_clear()
    assert policy.current() is policy.current()
