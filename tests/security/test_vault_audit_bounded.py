"""The custody trail only ever grows, so every reader of it must cost what it returns, not how long
the trail is.
"""

from __future__ import annotations

import argparse
import ast
import json
import random
import tracemalloc
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.cli import vault as vault_cli
from core.cli.parser import build_parser
from core.security import vault_audit
from hostd import server
from hostd.routes import vaultmeta

POLICY = Path(__file__).resolve().parents[2] / "config" / "policy.json"
SHORT, LONG = 1_500, 15_000
MOUNTS = ("providers", "openassist.connector", "openassist.account")
TOKEN = "vault-audit-bounded-test-token-not-a-real-secret"
ENGINE_TOKEN = "vault-audit-bounded-test-engine-token-not-a-real-secret"

pytestmark = pytest.mark.usefixtures("_trail_dir")


def _row(i: int, prev: str) -> str:
    """One line in the shape `audit()` writes, `prev` chained to the line before it."""
    return json.dumps({"ts": f"2026-10-21T{(i // 3600) % 24:02d}:{(i // 60) % 60:02d}:{i % 60:02d}Z", "action": "get",
                       "mount": MOUNTS[i % 3], "path": f"name{i % 7}", "outcome": "ok", "by": "full:GET /v1/connect/status",
                       "actor": "console", "grant": "services.vault.console>bearer:full", "prev": prev})


def _write(count: int) -> list[str]:
    """`count` chained rows straight to disk (a long trail in milliseconds); returns the lines."""
    lines, prev = [], vault_audit.CHAIN_GENESIS
    for i in range(count):
        lines.append(_row(i, prev))
        prev = vault_audit._line_hash(lines[-1])
    path = vault_audit.audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lines


def _peak(call) -> int:
    """Peak Python heap, in bytes, while `call` runs."""
    tracemalloc.start()
    try:
        call()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


READERS = {
    "trail_view": lambda: vault_audit.trail_view(50),
    "trail_view_one_name": lambda: vault_audit.trail_view(50, mount="providers", path="name3"),
    "audit_trail": lambda: vault_audit.audit_trail(50),
    "trail_head": lambda: vault_audit.trail_head(10),
    "last_reads": vault_audit.last_reads,
    "audit_append": lambda: vault_audit.audit("get", "providers", "x", by="t", who="t", because="t"),
}


@pytest.mark.parametrize("reader", READERS)
def test_a_reader_of_the_trail_costs_what_it_returns_and_not_how_long_the_trail_is(reader):
    _write(SHORT)
    short = _peak(READERS[reader])
    _write(LONG)
    long = _peak(READERS[reader])
    assert long < 2 * short + 256 * 1024, (
        f"{reader}: the heap peak followed the trail, {short:,} B at {SHORT:,} lines and {long:,} B at {LONG:,}")
    assert long < 2 * 1024 * 1024, f"{reader}: {long:,} B held for a {LONG:,}-line trail"


def test_the_generated_trail_is_the_real_one_a_real_append_continues_it_and_the_view_reads_it_whole():
    _write(LONG)
    vault_audit.audit("get", "providers", "real", by="t", who="t", because="t")
    view = vault_audit.trail_view(3)
    assert view["lines"] == LONG + 1 and view["break_at"] is None, "the generator's chain is not the module's"
    assert [r["path"] for r in view["rows"]][0] == "real" and all(r["linked"] for r in view["rows"])
    assert vault_audit.trail_head(LONG)["head"] == vault_audit._line_hash(
        vault_audit.audit_path().read_text().splitlines()[-1])


def test_a_cut_deep_in_a_long_trail_is_still_named_while_only_the_newest_rows_come_back():
    """The bound is on memory, not on the walk: the prefix a tamper lives in is exactly what a tail read would skip."""
    lines = _write(LONG)
    edited = json.loads(lines[4])
    edited["actor"] = "someone-else"
    lines[4] = json.dumps(edited)
    vault_audit.audit_path().write_text("\n".join(lines) + "\n", encoding="utf-8")

    view = vault_audit.trail_view(5)
    assert view["break_at"] == 6 and view["lines"] == LONG and len(view["rows"]) == 5
    assert not any(r["linked"] for r in view["rows"]), "rows after the break cannot be vouched for"
    assert vault_audit.audit_trail(2)[-1] == {"break_at": 6}


# ---- the previous walk, as the oracle ------------------------------------------------------------------------------

def _old_scan(path: Path):
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return [], None, None
    rows, prev_hash, break_at, break_pos, chained_yet = [], vault_audit.CHAIN_GENESIS, None, None, False
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            prev_hash = vault_audit._line_hash(line)
            continue
        has_prev = record.get("prev") is not None
        if break_at is None:
            if has_prev:
                if record["prev"] != prev_hash:
                    break_at, break_pos = index + 1, len(rows)
            elif chained_yet:
                break_at, break_pos = index + 1, len(rows)
        chained_yet = chained_yet or has_prev
        prev_hash = vault_audit._line_hash(line)
        rows.append((index + 1, record))
    return rows, break_at, break_pos


def _old_view(path: Path, limit: int, mount: str | None, name: str | None) -> dict:
    found, break_at, break_pos = _old_scan(path)
    first_unlinked = None if break_pos is None else max(break_pos - 1, 0)
    hits = [(i, n, r) for i, (n, r) in enumerate(found)
            if (mount is None or r.get("mount") == mount) and (name is None or r.get("path") == name)]
    rows = [{**r, "line": n, "linked": first_unlinked is None or i < first_unlinked} for i, n, r in hits[-limit:]]
    return {"rows": rows[::-1], "lines": len(found), "break_at": break_at}


def _damaged(rng: random.Random) -> str:
    """A 40-row chained file with a few of the things that happen to a trail, as raw text."""
    lines, prev = [], vault_audit.CHAIN_GENESIS
    for i in range(40):
        lines.append(_row(i, prev))
        prev = vault_audit._line_hash(lines[-1])
    for _ in range(rng.randint(0, 4)):
        at, kind = rng.randrange(len(lines)), rng.choice(
            ["blank", "torn", "edit", "strip_prev", "legacy_head", "drop", "form_feed", "unicode_sep", "crlf"])
        if kind == "blank":
            lines.insert(at, rng.choice(["", "   ", "\t"]))
        elif kind == "torn":
            lines.insert(at, lines[at][: rng.randrange(5, 60)])
        elif kind == "edit":
            record = json.loads(lines[at]) if lines[at].startswith("{") and lines[at].endswith("}") else {}
            record["actor"] = "someone-else"
            lines[at] = json.dumps(record)
        elif kind == "strip_prev":
            record = json.loads(lines[at]) if lines[at].startswith("{") and lines[at].endswith("}") else {}
            record.pop("prev", None)
            lines[at] = json.dumps(record)
        elif kind == "legacy_head":
            lines.insert(0, json.dumps({"ts": "2026-01-01T00:00:00Z", "action": "get", "mount": "providers", "path": "old"}))
        elif kind == "drop":
            del lines[at]
        elif kind == "form_feed":
            lines.insert(at, lines[at] + "\x0c" + lines[min(at + 1, len(lines) - 1)])
        elif kind == "unicode_sep":
            lines.insert(at, " " + lines[at] + " ")
        elif kind == "crlf":
            lines[at] = lines[at] + "\r"
    text = "\n".join(lines) + ("" if rng.random() < 0.15 else "\n")
    return text.replace("\n", "\r\n") if rng.random() < 0.1 else text


@pytest.mark.parametrize("seed", range(60))
def test_the_streaming_walk_answers_exactly_what_the_in_memory_walk_answered(seed):
    rng = random.Random(seed)
    path = vault_audit.audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_damaged(rng).encode("utf-8"))
    for limit, mount, name in ((50, None, None), (7, None, None), (1, None, None), (50, "providers", None),
                               (5, "openassist.connector", "name4"), (50, None, "nobody")):
        assert vault_audit.trail_view(limit, mount=mount, path=name) == _old_view(path, limit, mount, name), (
            f"seed {seed}, limit {limit}, mount {mount}, name {name}")
    found, break_at, _ = _old_scan(path)
    expected = [record for _, record in found][-7:] + ([{"break_at": break_at}] if break_at is not None else [])
    assert list(vault_audit.audit_trail(7)) == expected, f"seed {seed}"


def test_the_streaming_walk_reads_a_file_that_is_not_utf8_as_the_in_memory_walk_did():
    _write(5)
    path = vault_audit.audit_path()
    path.write_bytes(path.read_bytes() + b"\xff\xfe not json \xc2\n" + path.read_bytes().splitlines()[0] + b"\n")
    assert vault_audit.trail_view(50) == _old_view(path, 50, None, None)


@pytest.mark.parametrize("seed", range(40))
def test_the_last_line_read_from_the_end_is_the_one_a_full_read_ends_on(seed, tmp_path):
    rng = random.Random(seed)
    pieces = [b"", b"\n", b"\r\n", b"\r", b"  ", b"\t", b"\x0b", b"\x0c", " ".encode(), b"\xc2\x85", "é".encode(),
              "日本".encode(), b"\xff", b"\xc2", b"\xe2\x80", b"abc", b'{"a": 1}', b"x" * rng.randrange(1, 300)]
    path = tmp_path / "f"
    path.write_bytes(b"".join(rng.choice(pieces) for _ in range(rng.randrange(0, 40))))
    expected = next((s for s in reversed(path.read_text(encoding="utf-8", errors="replace").splitlines()) if s.strip()), "")
    with path.open("rb") as handle:
        for block in (1, 3, 7, 4096):
            assert vault_audit._last_line(handle.fileno(), block) == expected, f"block {block}"


def test_a_row_is_chained_to_a_last_line_longer_than_the_block_read_from_the_end():
    lines = _write(3)
    big = json.dumps({**json.loads(lines[-1]), "pad": "x" * 20_000})
    vault_audit.audit_path().write_text("\n".join([*lines[:-1], big]) + "\n\n  \n", encoding="utf-8")
    vault_audit.audit("get", "providers", "after", by="t", who="t", because="t")
    last = vault_audit.audit_path().read_text(encoding="utf-8").splitlines()[-1]
    assert json.loads(last)["prev"] == vault_audit._line_hash(big)


# ---- through hostd's own routes -------------------------------------------------------------------------------------

@pytest.fixture
def hostd():
    return TestClient(server.create_app(token=TOKEN, engine_token=ENGINE_TOKEN), raise_server_exceptions=False)


def _ask(hostd, path: str) -> dict:
    got = hostd.get(path, headers={"Authorization": f"Bearer {TOKEN}"})
    assert got.status_code == 200, got.text
    return got.json()


@pytest.mark.anonymous
def test_hostds_audit_route_costs_what_it_returns_and_not_how_long_the_trail_is(hostd):
    _write(SHORT)
    _ask(hostd, "/v1/vault/audit?limit=50")                      # the first request pays one-time setup
    short = _peak(lambda: _ask(hostd, "/v1/vault/audit?limit=50"))
    _write(LONG)
    long = _peak(lambda: _ask(hostd, "/v1/vault/audit?limit=50"))
    assert long < 2 * short + 256 * 1024, f"GET /v1/vault/audit held {short:,} B at {SHORT:,} lines and {long:,} B at {LONG:,}"
    assert long < 2 * 1024 * 1024


@pytest.mark.anonymous
def test_hostds_audit_route_answers_the_whole_trails_verdict_from_its_newest_rows(hostd):
    lines = _write(LONG)
    control = _ask(hostd, "/v1/vault/audit?limit=5")
    assert (control["lines"], control["break_at"], len(control["rows"])) == (LONG, None, 5)
    assert all(r["linked"] for r in control["rows"]), "control: the same trail untouched reads linked"
    assert _ask(hostd, "/v1/vault/trail?at=7")["vault_trail"] == {
        "lines": LONG, "head": vault_audit._line_hash(lines[-1]), "at_hash": vault_audit._line_hash(lines[6])}

    edited = json.loads(lines[2])
    edited["actor"] = "someone-else"
    lines[2] = json.dumps(edited)
    vault_audit.audit_path().write_text("\n".join(lines) + "\n", encoding="utf-8")
    broken = _ask(hostd, "/v1/vault/audit?limit=5")
    assert broken["break_at"] == 4 and broken["lines"] == LONG and len(broken["rows"]) == 5
    assert not any(r["linked"] for r in broken["rows"])


@pytest.mark.anonymous
def test_hostds_audit_route_refuses_a_limit_above_the_ceiling_the_policy_names(hostd):
    """Memory follows `limit`, so a `limit` in the millions would bring the kill back."""
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    ceiling = vaultmeta.ROWS_CEILING
    assert ceiling == policy["agent"]["vault_audit_rows_ceiling"], "the ceiling is the policy's, not a number in code"
    assert ceiling >= policy["agent"]["vault_audit_rows_max"], "it covers the console's own count, the route's one caller"
    _write(5)
    assert _ask(hostd, f"/v1/vault/audit?limit={ceiling}")["lines"] == 5, "control: the ceiling itself is answered"
    refused = hostd.get(f"/v1/vault/audit?limit={ceiling + 1}", headers={"Authorization": f"Bearer {TOKEN}"})
    assert refused.status_code == 400 and "vault_audit_rows_ceiling" in refused.text


#: What one request at the ceiling may hold: 1/64 of the vault container's 512m, so sixteen at once use a quarter of it.
REQUEST_BUDGET = 8 * 2**20


@pytest.mark.anonymous
def test_one_request_at_the_ceiling_fits_the_vault_containers_memory_with_room_for_others(hostd):
    """The memory of a read follows its `limit`, and the ceiling is the largest `limit` hostd takes. Measured at the
    ceiling on a trail longer than it, because a ceiling that is only checked against a model of a row's size is a
    guess."""
    ceiling = vaultmeta.ROWS_CEILING
    _write(max(LONG, ceiling + 100))
    peak = _peak(lambda: _ask(hostd, f"/v1/vault/audit?limit={ceiling}"))
    assert peak <= REQUEST_BUDGET, (
        f"one request for {ceiling:,} rows held {peak / 2**20:.0f} MiB; a few at once would use most of the vault's 512m "
        f"(agent.vault_audit_rows_ceiling in config/policy.json)")


ROOT = Path(__file__).resolve().parents[2]
CLIENT = "core.clients.hostd"


def _dotted(node: ast.AST) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else None


def _route_references(source: str, package: str) -> list[ast.AST]:
    return _references_in(ast.parse(source), package)


def _references_in(tree: ast.AST, package: str) -> list[ast.AST]:
    """Every place `tree` names hostd's client function for `GET /v1/vault/audit`, however it was imported
    (absolute or relative, the module or the function, with or without an alias)."""
    modules, functions = {CLIENT}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == CLIENT}
            modules |= {f"{a.asname}.hostd" for a in node.names if a.name == "core.clients" and a.asname}
        elif isinstance(node, ast.ImportFrom):
            parts = package.split(".")
            up = parts[: len(parts) - (node.level - 1)] if node.level else []
            where = ".".join([*up, *([node.module] if node.module else [])])
            for a in node.names:
                if where == "core.clients" and a.name == "hostd":
                    modules.add(a.asname or "hostd")
                elif where == "core" and a.name == "clients":
                    modules.add(f"{a.asname or 'clients'}.hostd")
                elif where == CLIENT and a.name in ("vault_audit", "*"):
                    functions.add(a.asname or "vault_audit")
    return [n for n in ast.walk(tree)
            if (isinstance(n, ast.Attribute) and n.attr == "vault_audit" and _dotted(n.value) in modules)
            or (isinstance(n, ast.Name) and n.id in functions)]


@pytest.mark.parametrize("source, package", [
    ("from core.clients import hostd\nhostd.vault_audit(1)", "core.jobs"),
    ("from core.clients import hostd as h\nh.vault_audit(1)", "core.jobs"),
    ("from core.clients.hostd import vault_audit\nvault_audit(1)", "core.jobs"),
    ("from core.clients.hostd import vault_audit as ask\nask(1)", "core.jobs"),
    ("from ..clients import hostd\nhostd.vault_audit(1)", "core.jobs"),
    ("from ..clients.hostd import vault_audit\nvault_audit(1)", "core.jobs"),
    ("from . import hostd\nhostd.vault_audit(1)", "core.clients"),
    ("from .hostd import vault_audit\nvault_audit(1)", "core.clients"),
    ("import core.clients.hostd\ncore.clients.hostd.vault_audit(1)", "core.jobs"),
    ("import core.clients.hostd as h\nh.vault_audit(1)", "core.jobs"),
    ("from core import clients\nclients.hostd.vault_audit(1)", "core.jobs"),
    ("from core.clients import hostd\nrun(hostd.vault_audit)", "core.jobs"),
])
def test_the_scan_for_callers_of_the_audit_route_sees_every_way_to_reach_it(source, package):
    assert len(_route_references(source, package)) == 1, source


def test_the_one_caller_of_the_audit_route_asks_for_the_consoles_row_count():
    """The route's ceiling covers one caller, the console at `agent.vault_audit_rows_max`. The analyst's digest goes
    up to `analyst.bounds.digest_rows_max` (50,000) and reads the trail in-process, so the ceiling does not follow
    it; a second caller, in `core/jobs` or anywhere, has to reconcile the two before it can exist."""
    found: dict[str, list[ast.AST]] = {}
    trees: dict[str, ast.AST] = {}
    for top in ("core", "deploy", "tools"):      # hostd is the route's server and does not call its own client
        for source in sorted((ROOT / top).rglob("*.py")):
            rel = source.relative_to(ROOT)
            if rel.as_posix() == "core/clients/hostd.py":
                continue
            text = source.read_text(encoding="utf-8")
            assert '"/v1/vault/audit' not in text, f"{rel} names the route itself"
            trees[rel.as_posix()] = tree = ast.parse(text)
            if hits := _references_in(tree, ".".join(rel.parts[:-1])):
                found[rel.as_posix()] = hits
    assert list(found) == ["core/api/v1/vault.py"], f"callers of hostd's vault_audit: {sorted(found)}"
    (call,) = [n for n in ast.walk(trees["core/api/v1/vault.py"])
               if isinstance(n, ast.Call) and any(n.func is h for h in found["core/api/v1/vault.py"])]
    assert [_dotted(a) for a in call.args[:1]] == ["AUDIT_ROWS"], "the console asks for its own row count"


# ---- the review round -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("reader", ["trail_view", "audit_trail"])
def test_a_row_still_being_written_is_not_read_in_two_pieces_and_called_a_break(reader, monkeypatch):
    """The walk takes no lock. A writer caught mid-copy leaves half a row at end of file; that row finishing, and the
    next one landing, between two reads of the walk must not turn one row into two unreadable lines and a false break."""
    lines = _write(5)
    whole = _row(5, vault_audit._line_hash(lines[-1]))
    after = _row(6, vault_audit._line_hash(whole))
    half = whole[: len(whole) // 2]
    path = vault_audit.audit_path()
    path.write_text("\n".join(lines) + "\n" + half, encoding="utf-8")
    real, finished = json.loads, []

    def loads(text, *args, **kwargs):
        if text == half and not finished:
            finished.append(text)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(whole[len(half):] + "\n" + after + "\n")
        return real(text, *args, **kwargs)

    monkeypatch.setattr(vault_audit, "json", SimpleNamespace(
        loads=loads, dumps=json.dumps, JSONDecodeError=json.JSONDecodeError))
    answer = getattr(vault_audit, reader)(50)
    assert finished, "the writer finished between two reads of the walk"
    if reader == "trail_view":
        assert answer["break_at"] is None and all(r["linked"] for r in answer["rows"])
    else:
        assert not [r for r in answer if "break_at" in r]


@pytest.mark.parametrize("value", ["0", "-2"])
def test_a_vault_audit_limit_below_one_is_a_usage_error(value, capsys):
    with pytest.raises(SystemExit) as stop:
        build_parser().parse_args(["vault", "audit", "--limit", value])
    assert stop.value.code == 2 and "--limit" in capsys.readouterr().err


def test_the_audit_command_over_a_trail_with_rows_does_not_answer_a_limit_below_one_with_nothing_recorded(capsys):
    _write(3)
    assert vault_cli._audit(argparse.Namespace(limit=3)) == 0, "control: the same trail, a limit that is one"
    capsys.readouterr()
    for limit in (0, -2):
        assert vault_cli._audit(argparse.Namespace(limit=limit)) == 2
        seen = capsys.readouterr()
        assert "nothing recorded" not in seen.out + seen.err and "limit" in seen.err


def test_a_short_read_from_the_end_is_read_on_and_a_tail_that_vanished_refuses_the_append(monkeypatch):
    _write(3)
    path = vault_audit.audit_path()
    expected = path.read_text(encoding="utf-8").splitlines()[-1]
    real = vault_audit.os.pread
    with monkeypatch.context() as patch:
        patch.setattr(vault_audit.os, "pread", lambda fd, n, offset: real(fd, min(n, 7), offset))
        with path.open("rb") as handle:
            assert vault_audit._last_line(handle.fileno()) == expected, "a read that comes back short is read on"
    before = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(vault_audit.os, "pread", lambda fd, n, offset: b"")
        with pytest.raises(vault_audit.VaultAuditUnavailable):
            vault_audit.audit("get", "providers", "x", by="t", who="t", because="t")
    assert path.read_bytes() == before, "a row chained to a spliced tail is worse than no row"


@pytest.mark.parametrize("tail", ['{"ts": "2026-10-21T00:00:', "x"])
def test_the_row_after_a_torn_last_line_is_a_whole_row_that_every_view_shows(tail):
    lines = _write(3)
    path = vault_audit.audit_path()
    path.write_text("\n".join(lines) + "\n" + tail, encoding="utf-8")        # a crash mid-write: no newline
    vault_audit.audit("get", "providers", "after", by="t", who="t", because="t")

    view = vault_audit.trail_view(50)
    assert view["lines"] == 4 and view["break_at"] is None, "the torn line stays one unreadable line"
    assert view["rows"][0]["path"] == "after" and all(r["linked"] for r in view["rows"])
    assert path.read_text(encoding="utf-8").endswith("\n")
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["prev"] == vault_audit._line_hash(tail)
    assert vault_audit.trail_head()["lines"] == 5, "three rows, the torn line and the new row"


def test_a_torn_first_line_in_an_otherwise_empty_trail_takes_the_next_row_on_a_line_of_its_own():
    path = vault_audit.audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"ts": "2026', encoding="utf-8")
    vault_audit.audit("get", "providers", "after", by="t", who="t", because="t")
    assert path.read_text(encoding="utf-8").splitlines()[0] == '{"ts": "2026'
    assert vault_audit.trail_view(5)["lines"] == 1


@pytest.mark.anonymous
@pytest.mark.parametrize("junk", ["5", "[]", "null", '"text"', "true"])
def test_a_line_that_is_json_but_not_an_object_reads_as_an_unreadable_line_and_not_a_crash(junk, hostd):
    lines = _write(3)
    path = vault_audit.audit_path()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(junk + "\n")
    vault_audit.audit("get", "providers", "after", by="t", who="t", because="t")      # chained to the junk, as to a torn line

    view = vault_audit.trail_view(50)
    assert (view["lines"], view["break_at"]) == (4, None) and view["rows"][0]["path"] == "after"
    assert [r["path"] for r in vault_audit.audit_trail(50)] == ["name0", "name1", "name2", "after"]
    assert set(vault_audit.last_reads()) == {("providers", "name0"), ("openassist.connector", "name1"),
                                             ("openassist.account", "name2"), ("providers", "after")}
    assert vault_audit.trail_head()["lines"] == 5
    assert _ask(hostd, "/v1/vault/audit?limit=5")["break_at"] is None

    path.write_text("\n".join([*lines, junk, _row(3, vault_audit._line_hash(lines[-1]))]) + "\n", encoding="utf-8")
    assert vault_audit.trail_view(50)["break_at"] == 5, "a row that skips the line before it is the break it always was"
