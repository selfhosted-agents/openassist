"""The contract: versions, the turn-frame and revision-kind vocabularies, and the
wall the interface may only reach core through the wire.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.agent.loop import frames as frames_mod
from core.types import Event

# Imported, not copied: one containment guard (scripted model, no outbound socket).
from tests.api.test_compat_parity import wired  # noqa: F401  (a pytest fixture, used by name)
from tests.doubles import fresh_db

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "frontend"
WIRE = FRONTEND / "src" / "contract" / "wire.ts"


SEAM_IMPORT = re.compile(
    r'\bfrom\s+["\']([^"\']+)["\']'
    r'|(?:^|[;\n{}])\s*import\s+["\']([^"\']+)["\']'
    r'|\bimport\(\s*["\']([^"\']+)["\']',
    re.M,
)


def _strip(text: str, suffix: str) -> str:
    if suffix in {".ts", ".tsx"}:
        return _strip_ts_comments(text)
    return re.sub(r"^\s*#.*$", "", text, flags=re.M)


def _frontend_files() -> list[Path]:
    """Every file the import rule binds: `src/`, `tests/` and the four build-time configs."""
    out = [p for sub in ("src", "tests") for p in (FRONTEND / sub).rglob("*")
           if p.suffix in {".ts", ".tsx"}]
    for name in ("build.mjs", "vite.config.ts", "tsconfig.json", "eslint.config.js"):
        if (FRONTEND / name).is_file():
            out.append(FRONTEND / name)
    return sorted(out)


def _seam_imports() -> tuple[int, int, list[str]]:
    """`(files scanned, specifiers found, escapes)`."""
    files = [p for p in _frontend_files() if p.suffix != ".json"]
    scanned = 0
    escapes: list[str] = []
    for path in files:
        body = _strip(path.read_text(encoding="utf-8", errors="replace"), ".ts")
        for m in SEAM_IMPORT.finditer(body):
            spec = next(g for g in m.groups() if g)
            scanned += 1
            spec_path = spec.split("?", 1)[0].split("#", 1)[0]
            if spec_path.startswith("."):
                try:
                    (path.parent / spec_path).resolve().relative_to(FRONTEND)
                except ValueError:
                    escapes.append(f"{path.relative_to(REPO)}: `{spec}`")
    return len(files), scanned, escapes


def _turn_frame_names() -> set[str]:
    """The names `runbus.py` publishes or replays and `chat.py` emits itself, read off the source."""
    runbus_src = (REPO / "core" / "agent" / "loop" / "runbus.py").read_text(encoding="utf-8")
    chat_src = (REPO / "core" / "api" / "v1" / "chat.py").read_text(encoding="utf-8")
    return (set(re.findall(r'publish\(trace_id, "(\w+)"', runbus_src))
            | set(re.findall(r'yield \("(\w+)"', runbus_src))
            | set(re.findall(r'_sse\("(\w+)"', chat_src)))


def _live_kinds() -> tuple[list[str], list[str]]:
    """`(LIVE_KINDS as the client declares it, the keys `push.revisions()`'s fixed dict emits)`."""
    contract_ts = (FRONTEND / "src" / "contract" / "index.ts").read_text(encoding="utf-8")
    m = re.search(r"export const LIVE_KINDS:[^=]*=\s*\[([^\]]*)\]", contract_ts, re.S)
    push_src = (REPO / "core" / "views" / "reads" / "push.py").read_text(encoding="utf-8")
    fixed = push_src[push_src.index("fixed = {"):push_src.index("# AND WHATEVER")]
    return (re.findall(r'"(\w+)"', m.group(1)) if m else []), re.findall(r'^\s*"(\w+)":', fixed, re.M)


# ---------------------------------------------------------------------- fixtures ----

@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "wire-contract-test-token")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return path


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


# ------------------------------------------------------------------ wall 1: the wire ----

#: A parent-directory reference to a sibling of core outside an import specifier (`join(root, "..",
#: "core", …)` or `"../core/…"`); one capture group so `findall` returns a flat list.
_FS_ESCAPE_NAMES = ("core", "gateway", "hostd", "config", "deploy", "contracts")
FS_ESCAPE = re.compile(
    r'\.\.(?:/|["\'],\s*["\'])(' + "|".join(_FS_ESCAPE_NAMES) + r')\b'
)

#: Every file that may hold one, the EXACT matches expected in it (not just "at least one"
#: — a second, unreviewed escape in an already-allowlisted file must still fail), and a
#: string proving the reference is still the one named: the build's output directory, the
#: buildinfo write beside it, the one frontend test that reads `core/ui/`'s static asset
#: off disk, and the copy wall that holds the server's card words to the read-check promise, and the twin wall that holds the console's lookalike
#: spelling to the gateway's shared fixture, and the wall that holds the Act sentences the wizard and composer draw to the fixture the sentinel test runs, and the
#: fixture that holds the Private chip's words to the codes the sentinel sends. A row that stops
#: matching was fixed, and should shrink rather than approve a ghost.
FS_ESCAPE_ALLOWLIST: dict[Path, list[str]] = {
    FRONTEND / "vite.config.ts": ["core"],
    FRONTEND / "build.mjs": ["core"],
    FRONTEND / "tests" / "fixtures" / "tokens.ts": ["core"],
    FRONTEND / "tests" / "private-promise.test.ts": ["core", "core"],
    FRONTEND / "tests" / "approval-card.test.tsx": ["gateway"],
    FRONTEND / "tests" / "act-promise.test.ts": ["gateway"],
    FRONTEND / "tests" / "receipt-honesty.test.tsx": ["config"],
    FRONTEND / "tests" / "private-chip.test.tsx": ["contracts"],
}
FS_ESCAPE_NEEDLE = {
    FRONTEND / "vite.config.ts": "outDir:",
    FRONTEND / "build.mjs": "buildinfo.json",
    FRONTEND / "tests" / "fixtures" / "tokens.ts": "tokens.css",
    FRONTEND / "tests" / "private-promise.test.ts": "rulewords.py",
    FRONTEND / "tests" / "approval-card.test.tsx": "card-characters.json",
    FRONTEND / "tests" / "act-promise.test.ts": "act-promise.json",
    FRONTEND / "tests" / "receipt-honesty.test.tsx": "checked/browser.json",
    FRONTEND / "tests" / "private-chip.test.tsx": "private-sources.vectors.json",
}

#: The types the wire may declare, read off `contract/wire.ts` so the list cannot drift.
DECLARED_TYPE = re.compile(r"^export (?:type|interface) (\w+)", re.M)


def test_the_interface_reaches_core_only_through_the_wire():
    """Every frontend import resolves inside `frontend/`, and no hand-built path escapes beyond the allowlist."""
    files_n, scanned, escapes = _seam_imports()
    assert files_n >= 90, f"only {files_n} frontend files scanned — the file walk narrowed"
    assert scanned >= 300, f"only {scanned} import specifiers found — the pattern drifted"
    assert escapes == [], f"an import specifier resolves outside frontend/: {escapes}"

    tsconfig = (FRONTEND / "tsconfig.json").read_text(encoding="utf-8")
    vite = (FRONTEND / "vite.config.ts").read_text(encoding="utf-8")
    has_paths = '"paths"' in tsconfig
    has_alias = re.search(r"\bresolve\s*:\s*\{[^}]*\balias\b", vite, re.S) is not None
    assert not has_paths and not has_alias, "a tsconfig `paths` or vite `resolve.alias` block appeared"

    new_url_escapes = []
    for path in _frontend_files():
        if path.suffix == ".json":
            continue
        body = _strip(path.read_text(encoding="utf-8", errors="replace"), path.suffix)
        for m in re.finditer(r'new URL\(\s*["\']([^"\']+)["\']', body):
            spec = m.group(1).split("?", 1)[0]
            if not spec.startswith("."):
                continue
            target = (path.parent / spec).resolve()
            try:
                target.relative_to(FRONTEND)
            except ValueError:
                new_url_escapes.append(f"{path.relative_to(REPO)}: new URL({m.group(1)!r})")
    assert new_url_escapes == [], f"a `new URL()` asset specifier escapes frontend/: {new_url_escapes}"

    # Per occurrence, not per file: an allowlisted file earns no pass for a second escape.
    found: dict[Path, list[str]] = {}
    for path in _frontend_files():
        if path.suffix == ".json":
            continue
        body = _strip(path.read_text(encoding="utf-8", errors="replace"), path.suffix)
        matches = FS_ESCAPE.findall(body)
        if matches:
            found[path] = matches
    named = set(FS_ESCAPE_ALLOWLIST)
    assert set(found) == named, (
        "a filesystem reference to a sibling of core/ appeared or vanished outside the "
        "named allowlist: " + ", ".join(sorted(p.relative_to(REPO).as_posix()
                                                for p in set(found) ^ named)))
    for path, expected in FS_ESCAPE_ALLOWLIST.items():
        assert found[path] == expected, (
            f"{path.relative_to(REPO)} now matches {found[path]}, not the {expected} this "
            f"allowlist named — a second escape in an allowlisted file is not pre-approved "
            f"by the first one, and needs its own review before this list grows")
    for path, needle in FS_ESCAPE_NEEDLE.items():
        assert needle in path.read_text(encoding="utf-8"), (
            f"{path.relative_to(REPO)} no longer holds what this allowlist row named — "
            f"shrink FS_ESCAPE_ALLOWLIST rather than leave a dead row approving nothing")

    wire_names = set(DECLARED_TYPE.findall(
        _strip(WIRE.read_text(encoding="utf-8"), ".ts")))
    assert len(wire_names) >= 10, (
        f"only {len(wire_names)} types read off wire.ts — the scanner or the file narrowed")
    leaked = []
    for root in (FRONTEND / "src" / "kernel", FRONTEND / "src" / "surfaces"):
        for path in root.rglob("*.ts*"):
            body = _strip(path.read_text(encoding="utf-8", errors="replace"), path.suffix)
            for name in DECLARED_TYPE.findall(body):
                if name in wire_names:
                    leaked.append(f"{path.relative_to(FRONTEND)} declares `{name}`")
    assert leaked == [], (
        "a wire type is declared a second time outside contract/wire.ts, which is exactly "
        "how the two copies drift: " + "; ".join(leaked))


# --------------------------------------------------------- versions and vocabularies ----

def _first_sse_frame_text(app, path: str, token: str) -> str:
    """The raw `event: …\\ndata: …\\n\\n` text of the first frame `app` sends for `path`."""
    async def drive() -> str:
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": "GET", "path": path, "raw_path": path.encode(),
            "query_string": b"", "root_path": "",
            "headers": [(b"authorization", f"Bearer {token}".encode()),
                        (b"host", b"testserver")],
            "server": ("testserver", 80), "client": ("testclient", 1), "scheme": "http",
        }
        sent: asyncio.Queue = asyncio.Queue()

        async def receive():
            await asyncio.sleep(3600)          # a client that never disconnects
            return {"type": "http.disconnect"}  # pragma: no cover — never reached

        async def send(message):
            await sent.put(message)

        task = asyncio.ensure_future(app(scope, receive, send))
        try:
            start = await asyncio.wait_for(sent.get(), timeout=5)
            assert start["type"] == "http.response.start" and start["status"] == 200, start
            body = await asyncio.wait_for(sent.get(), timeout=5)
            return body["body"].decode()
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    return asyncio.run(drive())


def test_the_contract_versions_agree(client):
    """`CONTRACT` in `wire.ts`, `contract_versions()` in Python, `GET /health`, and the live stream's own `hello` frame."""
    wire_text = WIRE.read_text(encoding="utf-8")
    m = re.search(r"export const CONTRACT = \{([^}]*)\}", wire_text)
    assert m, "CONTRACT is not declared in wire.ts in the shape this test expects"
    ts_contract = {k: int(v) for k, v in re.findall(r"(\w+):\s*(\d+)", m.group(1))}
    assert ts_contract == {"turn": 1, "trace": 2, "approval": 1}

    from core.api.v1.runs import contract_versions

    assert contract_versions() == ts_contract

    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json()["contract"] == ts_contract

    # The live `hello` is composed at its own call site in `core/api/v1/runs.py`, so it is checked too.
    text = _first_sse_frame_text(client.app, "/api/v1/events/stream",
                                 "wire-contract-test-token")
    hello = _sse_frame(text, "hello")
    assert hello["contract"] == ts_contract


def test_the_turn_frame_names_agree():
    """`core/agent/loop/frames.TURN_FRAMES`, `wire.ts`'s `TURN_FRAMES`, and the census scraped off the real publish sites (`runbus.py`'s literals)."""
    census = _turn_frame_names()
    assert len(census) >= 8, f"only {census} turn frames found — the census scan narrowed"

    wire_text = WIRE.read_text(encoding="utf-8")
    m = re.search(r"export const TURN_FRAMES = \[([^\]]*)\]", wire_text, re.S)
    assert m, "TURN_FRAMES is not declared in wire.ts in the shape this test expects"
    ts_names = set(re.findall(r'"(\w+)"', m.group(1)))

    assert set(frames_mod.TURN_FRAMES) == ts_names == census


def test_the_revision_kinds_agree():
    """`LIVE_KINDS` in `frontend/src/contract/index.ts` against the keys `core/views/reads/push.py`'s `revisions()` actually emits."""
    live_kinds, push_keys = _live_kinds()
    assert live_kinds and push_keys, "one of the two readings came back empty"
    assert set(live_kinds) == set(push_keys)


# --------------------------------------------------------- producers vs the wire type ----

def _strip_ts_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"^\s*//.*$", "", text, flags=re.M)


def _wire_type_fields(type_name: str, *, required: bool = False) -> set[str]:
    """The field names declared at the top level of one `wire.ts` type's body."""
    text = _strip_ts_comments(WIRE.read_text(encoding="utf-8"))
    m = re.search(rf"export type {type_name} = \{{(.*?)\n\}};", text, re.S)
    assert m, f"{type_name} is not declared in wire.ts in the shape this test expects"
    names: set[str] = set()
    depth = 0
    for token in re.split(r"([{}]|;)", m.group(1)):
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
        elif token == ";" or depth != 0:
            continue
        else:
            found = re.match(r"\s*([A-Za-z_]\w*)(\??)\s*:", token)
            if found and not (required and found.group(2)):
                names.add(found.group(1))
    return names


def _sse_frame(body: str, name: str) -> dict:
    """One frame's JSON payload out of a full SSE body — `_sse()`'s own encoding (`event: {name}\\ndata: {json}\\n\\n`), read back rather than re-parsed generically."""
    marker = f"event: {name}\ndata: "
    start = body.index(marker) + len(marker)
    end = body.index("\n\n", start)
    return json.loads(body[start:end])


def test_every_key_a_producer_emits_is_declared(wired):
    """`span_frame` and `delta_frame` built from an `Event`/call with every optional field set."""
    span_fields = _wire_type_fields("SpanFrame")
    assert len(span_fields) >= 15, (
        f"only {len(span_fields)} SpanFrame fields read — the field scanner narrowed")

    model_call = Event(trace_id="t1", span_id="s1", kind="model_call", parent_id="p0",
                        provider="ollama", model="qwen2.5:7b", tier="fast",
                        tokens_in=12, tokens_out=34, cache_read=5, cost=0.02,
                        allowed=1, latency_ms=987, status="ok",
                        timings={"attempts": [{"status": 429, "waited_s": 1.5}]})
    tool_call = Event(trace_id="t1", span_id="s2", kind="tool_call", parent_id="s1",
                       tool="Bash", tool_input={"command": "ls"}, says="a.txt\nb.txt",
                       input_summary="listed the directory", allowed=1, latency_ms=42,
                       status="ok", exit=0, ran_ms=40)
    thinking = Event(trace_id="t1", span_id="s3", kind="thinking", parent_id="s1",
                      text="weighing the two approaches")
    failed_call = Event(trace_id="t1", span_id="s4", kind="tool_call", parent_id="s1",
                        tool="web_search", tool_input={"query": "weather"},
                        says="Search: the search engine refused (HTTP 403).",
                        allowed=1, latency_ms=210, status="error", reason="search_refused")

    emitted: set[str] = set()
    emitted |= set(frames_mod.span_frame(model_call, purpose="critic").keys())
    emitted |= set(frames_mod.span_frame(tool_call).keys())
    emitted |= set(frames_mod.span_frame(thinking).keys())
    failed_frame = frames_mod.span_frame(failed_call)
    assert failed_frame.get("reason") == "search_refused", "the failed call's frame lost why"
    emitted |= set(failed_frame.keys())

    undeclared = emitted - span_fields
    assert not undeclared, (
        f"span_frame emits {undeclared}, which wire.ts's SpanFrame does not declare")

    delta_fields = _wire_type_fields("DeltaFrame")
    assert len(delta_fields) >= 4, (
        f"only {len(delta_fields)} DeltaFrame fields read — the field scanner narrowed")

    delta_emitted: set[str] = set()
    delta_emitted |= set(frames_mod.delta_frame("answer", "answer", "block-1", "hello").keys())
    delta_emitted |= set(frames_mod.delta_frame("critic", "answer", "block-2", "").keys())

    delta_undeclared = delta_emitted - delta_fields
    assert not delta_undeclared, (
        f"delta_frame emits {delta_undeclared}, which wire.ts's DeltaFrame does not declare")

    waiting_fields = _wire_type_fields("WaitingFrame")
    waiting_emitted = set(frames_mod.waiting_frame("stub-large", 2.0, 1_760_000_002_000))
    assert waiting_emitted and not waiting_emitted - waiting_fields, (
        f"waiting_frame emits {waiting_emitted - waiting_fields}, which wire.ts's "
        f"WaitingFrame does not declare")

    subagent_fields = _wire_type_fields("SubagentFrame")
    subagent_emitted = set(frames_mod.subagent_frame("t-child", "research X", "queued",
                                                     "stub/stub-large", "effort=light"))
    assert subagent_emitted and not subagent_emitted - subagent_fields, (
        f"subagent_frame emits {subagent_emitted - subagent_fields}, which wire.ts's "
        f"SubagentFrame does not declare")

    client, _conn = wired
    session = client.post("/api/v1/sessions", json={"title": "wire-contract-done"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": "what is six times seven",
                             "model": "openassist-auto"}) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())

    done = _sse_frame(body, "done")
    done_fields = _wire_type_fields("DoneFrame")
    done_undeclared = set(done.keys()) - done_fields
    assert not done_undeclared, (
        f"the done frame carries {done_undeclared}, which wire.ts's DoneFrame does not declare")

    # NESTED SHAPES, the same check one level down — cheap here because the frame already
    # came off a real turn, so there is no second driven call to pay for.
    if done.get("cost") is not None:
        cost_fields = _wire_type_fields("Cost")
        cost_undeclared = set(done["cost"].keys()) - cost_fields
        assert not cost_undeclared, (
            f"the done frame's cost carries {cost_undeclared}, which wire.ts's Cost does "
            f"not declare")
    if done.get("spec") is not None:
        spec_fields = _wire_type_fields("TaskSpecView")
        spec_undeclared = set(done["spec"].keys()) - spec_fields
        assert not spec_undeclared, (
            f"the done frame's spec carries {spec_undeclared}, which wire.ts's "
            f"TaskSpecView does not declare")


def test_every_key_the_ledger_read_emits_is_declared_and_every_required_field_is_sent(db_conn):
    """`GET /api/v1/ledger` serves `core.views.reads.charts.ledger_dict`, and the Usage panel reads it as `wire.ts`'s `Ledger`."""
    from core.views.reads.charts import ledger_dict
    from tests.eval.test_ledger import seed

    seed(db_conn, span_id="cloud", model="claude-opus-5", cost=2.00)
    seed(db_conn, span_id="local", provider="ollama", model="qwen3:8b", cost=0.0)
    data = ledger_dict(db_conn, 0, 10**13)
    assert len(data["by_model"]) == 2, (
        "the seeded calls are not in the window, so LedgerModelSpend is never checked")

    declared = _wire_type_fields("Ledger")
    required = _wire_type_fields("Ledger", required=True)
    assert len(declared) >= 20, (
        f"only {len(declared)} Ledger fields read — the field scanner narrowed")
    assert not set(data) - declared, (
        f"ledger_dict emits {sorted(set(data) - declared)}, which wire.ts's Ledger does not "
        f"declare")
    assert not required - set(data), (
        f"wire.ts's Ledger requires {sorted(required - set(data))}, which ledger_dict never "
        f"sends — a screen reading it gets undefined")

    spend_declared = _wire_type_fields("LedgerModelSpend")
    spend_required = _wire_type_fields("LedgerModelSpend", required=True)
    assert len(spend_declared) >= 5, (
        f"only {len(spend_declared)} LedgerModelSpend fields read — the scanner narrowed")
    for row in data["by_model"]:
        assert not set(row) - spend_declared, (
            f"a by_model row carries {sorted(set(row) - spend_declared)}, which wire.ts's "
            f"LedgerModelSpend does not declare")
        assert not spend_required - set(row), (
            f"wire.ts's LedgerModelSpend requires {sorted(spend_required - set(row))}, "
            f"which a by_model row never carries")


def test_the_resumed_frame_carries_the_decision_and_declares_every_key_it_emits():
    resumed_fields = _wire_type_fields("ResumedFrame")
    assert len(resumed_fields) >= 6, (
        f"only {len(resumed_fields)} ResumedFrame fields read — the field scanner narrowed")

    decided = frames_mod.resumed_frame("t-1", {
        "approval_id": 9, "decision": "approved", "decided_at": 1_760_000_000_000,
        "decided_by": "owner", "decided_via": "single", "scope": "once"})
    assert decided["approval_id"] == 9 and decided["decision"] == "approved"
    assert decided["decided_by"] == "owner" and decided["decided_via"] == "single"
    assert decided["scope"] == "once" and "trace_id" in decided and "ts" in decided
    undeclared = set(decided) - resumed_fields
    assert not undeclared, (
        f"resumed_frame emits {undeclared}, which wire.ts's ResumedFrame does not declare")

    bare = frames_mod.resumed_frame("t-2")
    assert set(bare) == {"trace_id", "ts"}, (
        "a reopen with no decision must carry none of the six fields, not null-valued ones")


def _trace_step_fields_by_kind() -> dict[str, set[str]]:
    """`{kind: declared field names}` off `wire.ts`'s `TraceStep` union."""
    text = _strip_ts_comments(WIRE.read_text(encoding="utf-8"))
    m = re.search(r"export type TraceStep =\n(.*?\n\s*\})\;\n", text, re.S)
    assert m, "TraceStep is not declared in wire.ts in the union shape this test expects"
    body = m.group(1)

    blocks: list[str] = []
    depth = 0
    start = None
    for i, ch in enumerate(body):
        if ch == "{":
            if depth == 0:
                start = i + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                blocks.append(body[start:i])
                start = None
    assert len(blocks) >= 5, f"only {len(blocks)} TraceStep union arms parsed — the scan narrowed"

    by_kind: dict[str, set[str]] = {}
    for block in blocks:
        km = re.search(r'kind:\s*((?:"[a-z_]+"\s*\|?\s*)+)', block)
        assert km, f"a TraceStep arm names no kind: {block[:80]!r}"
        kinds = re.findall(r'"([a-z_]+)"', km.group(1))

        fields: set[str] = set()
        depth = 0
        for token in re.split(r"([{}]|;)", block):
            if token == "{":
                depth += 1
            elif token == "}":
                depth -= 1
            elif token == ";" or depth != 0:
                continue
            else:
                found = re.match(r"\s*([A-Za-z_]\w*)\??\s*:", token)
                if found:
                    fields.add(found.group(1))
        for kind in kinds:
            by_kind[kind] = fields

    from core.views.reads.trace import STEP_KINDS
    assert set(by_kind) == set(STEP_KINDS), (
        f"the union's own kinds are {sorted(by_kind)}, not {sorted(STEP_KINDS)}")
    return by_kind


def test_every_key_a_trace_step_emits_is_declared(db_conn):
    from core.views.reads.trace import STEP_KINDS, steps_of
    from tests.loop.test_trace import _call, _start, _thought, _tool

    trace_id = "t-wire-every-kind"
    sink = _start(db_conn, trace_id)
    # THE MEMORY KIND, stamped on the row the same way `_stamp_provenance` writes it — the
    # fixture run does not cover every step kind — extend it, not the assertion below.
    db_conn.execute(
        "UPDATE runs SET memory_used = ? WHERE trace_id = ?",
        (json.dumps([{"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 12,
                     "reason": "head"}]), trace_id))
    db_conn.commit()
    sink.emit(Event(trace_id=trace_id, span_id="skip-1", kind="model_skip", ts=2,
                    provider="custom", model="stub-small", allowed=None, latency_ms=0,
                    status="skipped", input_summary='{"status": 429}'))
    sink.emit(_call(trace_id, "leg-1", 100,
                    timings={"attempts": [{"status": 429, "waited_s": 1.5}]}))
    sink.emit(_thought(trace_id, "leg-1", 101, "weighing the two approaches"))
    sink.emit(_tool(trace_id, "call-1", "leg-1", 110, says="1 file(s) match"))
    sink.emit(_tool(trace_id, "call-2", "leg-1", 120, status="error", reason="exception",
                    says="Tool memory_search failed: OSError: the index is locked"))
    # A DECIDED PAUSE: the six decision fields `steps_of` folds onto a paused call are
    # keys like any other, and are checked against the same arm below.
    from core.security.approvals import decide

    sink.emit(_tool(trace_id, "call-held", "leg-1", 130, status="needs_approval", allowed=0))
    held = db_conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, 'call-held', 'work', 'memory_search', 'irreversible-needs-approval', "
        "'because', 130)", (trace_id,)).lastrowid
    db_conn.commit()
    assert decide(db_conn, held, "approved", by="owner", scope="once")
    sink.emit(_tool(trace_id, "call-held", "leg-1", 140, says="what came back"))
    sink.finish_run(trace_id, "ok", 200, "The Heron.")

    trace = steps_of(db_conn, trace_id)
    assert {s["kind"] for s in trace["steps"]} == set(STEP_KINDS), (
        "the fixture run does not cover every step kind — extend it, not this assertion")
    assert any(s.get("reason") == "exception" for s in trace["steps"]), (
        "the failed call's step lost why, so its key is not checked below")
    assert any(s.get("decided_via") == "single" for s in trace["steps"]), (
        "the decided pause's step lost its decision, so its keys are not checked below")

    declared = _trace_step_fields_by_kind()
    # One level down: a memory step's `items[]` is `MemoryItem[]`, which `declared[kind]` never reads.
    item_fields = _wire_type_fields("MemoryItem")
    assert len(item_fields) >= 5, (
        f"only {len(item_fields)} MemoryItem fields read — the field scanner narrowed")
    for step in trace["steps"]:
        undeclared = set(step) - declared[step["kind"]]
        assert not undeclared, (
            f"a {step['kind']} step carries {undeclared}, which wire.ts's TraceStep does "
            f"not declare for that kind: {step}")
        if step["kind"] == "memory":
            for item in step["items"]:
                item_undeclared = set(item) - item_fields
                assert not item_undeclared, (
                    f"a memory step's item carries {item_undeclared}, which wire.ts's "
                    f"MemoryItem does not declare: {item}")


# ----------------------------------------------- every ending and every decide answer ----

def _published(trace_id: str, name: str, timeout_s: float = 20.0) -> dict:
    """The last `name` frame the door's bus holds for `trace_id`, waited for — a relay publishes from a thread of its own."""
    import time

    from core.agent.loop import runbus

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        found = [payload for frame, payload in runbus.backlog_of(trace_id) if frame == name]
        if found:
            return found[-1]
        time.sleep(0.02)
    raise AssertionError(f"no {name} frame was published for {trace_id}")


def _run_row(conn, trace_id: str, status: str, output: str | None = None) -> None:
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) "
        "VALUES (?, 'q', 'work', 'cheap', 'x', 0, ?, ?)", (trace_id, status, output))
    conn.commit()


def test_every_ending_a_relay_or_the_room_publishes_is_declared(db_conn, monkeypatch):
    """`done` and `error` frames that no turn in `test_every_key_a_producer_emits_is_declared` reaches."""
    import concurrent.futures

    from core.cell import api as cell_api
    from core.db import migrate as migrations
    from core.agent.loop import relay as relay_mod
    from core.agent.loop import run as run_mod
    from core.agent.loop import runbus
    from core.agent.loop.outcome import RunRequest

    done_fields = _wire_type_fields("DoneFrame")
    error_fields = _wire_type_fields("ErrorFrame")
    assert len(done_fields) >= 15 and len(error_fields) >= 2, (
        "the field scanner narrowed on DoneFrame or ErrorFrame")
    db_path = migrations.db_path()
    runbus._reset_for_tests()

    endings: dict[str, dict] = {
        "a relay leg that died": relay_mod._a_leg_that_died("t", RuntimeError("boom")),
        "a resumed relay leg that died": relay_mod._a_leg_that_died(
            "t", RuntimeError("boom"), resumed=True),
    }

    runbus.register("t-never-taken")
    _run_row(db_conn, "t-never-taken", "queued")
    relay_mod._the_room_never_took_it(db_path, "t-never-taken", OSError("refused"),
                                      concurrent.futures.Future())
    endings["a room that never took the turn"] = _published("t-never-taken", "done")

    def bookkeeping_breaks(_conn, _outcome):
        raise RuntimeError("the transcript is locked")

    runbus.register("t-lost")
    _run_row(db_conn, "t-lost", "ok", "the durable answer")
    relay_mod._reconcile(db_path, "t-lost", bookkeeping_breaks, concurrent.futures.Future(),
                         "the room's stream ended before the turn did", patience_s=0)
    endings["a lost stream settled from the row"] = _published("t-lost", "done")
    assert {"from_store", "bookkeeping_error"} <= set(endings[
        "a lost stream settled from the row"]), "the reconcile shape lost what it is here for"

    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://127.0.0.1:1")
    _run_row(db_conn, "t-refused-resume", "needs_approval", "waiting for you")
    with pytest.raises(Exception):
        relay_mod.resume_in_the_room(db_path, "t-refused-resume").result(timeout=30)
    endings["a resume the room would not take"] = _published("t-refused-resume", "done")

    _run_row(db_conn, "t-claimed", "running", "waiting for you")
    _run_row(db_conn, "t-unclaimed", "needs_approval", "waiting for you")
    endings["the room's resume, dead after its claim"] = cell_api._a_resume_that_died(
        "t-claimed", RuntimeError("boom"))
    endings["the room's resume, dead before its claim"] = cell_api._a_resume_that_died(
        "t-unclaimed", RuntimeError("boom"))
    endings["the room's durable fallback"] = cell_api._from_the_durable_row("t-claimed")

    for what, payload in endings.items():
        undeclared = set(payload) - done_fields
        assert not undeclared, (
            f"{what} ends on a done frame carrying {sorted(undeclared)}, which wire.ts's "
            f"DoneFrame does not declare: {payload}")

    async def breaks(*_a, **_kw):
        raise RuntimeError("a bug in the turn")

    monkeypatch.setattr(run_mod, "execute_task", breaks)
    with pytest.raises(RuntimeError):
        runbus.launch(db_path, RunRequest(text="hello", trace_id="t-crash")).result(
            timeout=20)
    crashed = _published("t-crash", "error")
    assert not set(crashed) - error_fields, (
        f"runbus.launch's crash frame carries {sorted(set(crashed) - error_fields)}, which "
        f"wire.ts's ErrorFrame does not declare: {crashed}")


def test_the_refused_reason_is_declared_on_both_sides_of_the_wire(db_conn, monkeypatch):
    """`refused` is a value of the `reason` string the server's crash arm produces, and `wire.ts` documents it beside `crash` on `ErrorFrame` and on the turn-ending doc: the vocabulary of `reason` is prose there, so this is what pins it."""
    from core.agent.loop import run as run_mod
    from core.agent.loop import runbus
    from core.agent.loop.outcome import RunRequest
    from core.db import migrate as migrations
    from core.security.turn import MintRefused

    async def refuses(*_a, **_kw):
        raise MintRefused("t-refused was not minted a capability")

    monkeypatch.setattr(run_mod, "execute_task", refuses)
    runbus._reset_for_tests()
    with pytest.raises(MintRefused):
        runbus.launch(migrations.db_path(), RunRequest(text="hi", trace_id="t-refused")).result(
            timeout=20)
    frame = _published("t-refused", "error")
    assert frame["reason"] == "refused", frame
    assert not set(frame) - _wire_type_fields("ErrorFrame"), frame

    text = WIRE.read_text(encoding="utf-8")
    error_frame = re.search(r"export type ErrorFrame = \{.*?\n\};", text, re.S).group(0)
    assert "`refused`" in error_frame, "ErrorFrame's reason doc does not name `refused`"
    ending = text[text.index("Why a `status: \"error\"` ending happened"):]
    assert "`refused`" in ending[:ending.index("reason?: string")], (
        "the turn-ending reason doc does not name `refused`")


def _returned_dict_keys(*functions) -> set[str]:
    """Every constant key of every dict literal a `return` in `functions` hands back — the literal half of each shape."""
    import ast
    import inspect
    import textwrap

    keys: set[str] = set()
    for function in functions:
        tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
        for node in ast.walk(tree):
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
                keys |= {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    return keys


def test_every_shape_a_decide_answers_is_declared(db_conn):
    """`POST /approvals/{id}/decide` answers one of many shapes (`decide_approval`), and the card reads every one of them as `wire.ts`'s `DecideResult`."""
    import ast
    import importlib
    import inspect
    import textwrap

    from core.security.approvals import decide

    # BY ITS MODULE PATH: `core.api.v1` re-exports a name `approvals` that is not this module.
    route = importlib.import_module("core.api.v1.approvals")

    declared = _wire_type_fields("DecideResult")
    assert len(declared) >= 13, (
        f"only {len(declared)} DecideResult fields read — the field scanner narrowed")

    literal = _returned_dict_keys(route.decide_approval, route._carried_on,
                                  route._in_the_background,
                                  route._withdrawn_if_stale, route._already_resuming,
                                  route._decided_not_resumed,
                                  *route._EXECUTED_ON_APPROVAL.values())
    assert {"id", "decision", "resumed", "status", "output", "note"} <= literal, (
        "the literal scan narrowed")
    named = set(inspect.signature(route._carried_on).parameters)
    tree = ast.parse(textwrap.dedent(inspect.getsource(route.decide_approval)))
    said = {keyword.arg for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_carried_on"
            for keyword in node.keywords if keyword.arg and keyword.arg not in named}
    assert said, "no keyword spread through `_carried_on` was found"

    db_conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES ('t-decided', 'call-1', 'work', 'Write', 'irreversible-needs-approval', "
        "'because', 1)")
    db_conn.commit()
    approval_id = db_conn.execute("SELECT MAX(id) FROM approvals").fetchone()[0]
    assert decide(db_conn, approval_id, "approved", by="owner", scope="once")
    read_back = set(route._decided_fields(db_conn, approval_id))
    assert "decided_via" in read_back, "the decided row's read lost a field it carries"
    # THE SECOND TAP'S `running` SHAPE decided too — its `decide()` stamped the row before the
    # run was found going — so it says what it recorded, like every other shape that decided.
    running = route._already_resuming(db_conn, approval_id, "approved", "t-decided")
    assert running["status"] == "running" and read_back <= set(running), running

    for what, keys in (("a decide's literal shapes", literal),
                       ("a background leg's spread keywords", said),
                       ("the decided row's read-back", read_back)):
        assert not keys - declared, (
            f"{what} carry {sorted(keys - declared)}, which wire.ts's DecideResult does not "
            f"declare")


def test_every_key_a_conversation_trace_emits_is_declared(db_conn):
    """`GET /sessions/{id}/trace` serves `conversation_trace`, read as `wire.ts`'s `ConversationTrace` and the five types under it."""
    from core.views.reads.conversation import conversation_trace
    from core.sessions import store as sessions_mod
    from tests.reads.test_conversation_trace import _card, _run, _turn

    session = sessions_mod.create(db_conn, ns="work")
    _turn(db_conn, session.id, "first", "t-1")
    _card(db_conn, "t-1", decided=2, decision="approved", via="single", by="owner")
    _card(db_conn, "t-1", tool="Write")
    _run(db_conn, session.id, "t-sub", parent="t-1")
    sessions_mod.append(db_conn, session.id, "assistant", "reported", trace_id="t-sub",
                        status="ok", kind="subagent")
    read = conversation_trace(db_conn, session.id)
    turn, = read["turns"]
    assert turn["cards"] and turn["followups"] and turn["followups"][0]["run"], (
        "the seeded conversation lost a nested shape, so a type goes unchecked")

    for name, shapes in (("ConversationTrace", [read]), ("ConversationTurn", [turn]),
                         ("ConversationSaid", [turn["asked"], turn["answer"]]),
                         ("ConversationFollowup", turn["followups"]),
                         ("ConversationCard", turn["cards"]),
                         ("ConversationTotals", [read["totals"]])):
        declared = _wire_type_fields(name)
        required = _wire_type_fields(name, required=True)
        assert declared, f"{name} declares no fields the scanner could read"
        for shape in shapes:
            assert not set(shape) - declared, (
                f"the read emits {sorted(set(shape) - declared)} on {name}, which wire.ts "
                f"does not declare")
            assert not required - set(shape), (
                f"wire.ts's {name} requires {sorted(required - set(shape))}, which the read "
                f"never sends")


def test_every_key_the_overview_read_emits_is_declared_and_every_required_field_is_sent(db_conn, monkeypatch):
    """`GET /api/v1/overview/live` serves `core.views.reads.overview.live`, which the Overview page reads as `wire.ts`'s `OverviewLive`."""
    import time

    from core.db.events import SqliteEventSink
    from core.views.reads import overview
    from core.types import Caps, Event

    monkeypatch.setenv("TZ", "UTC")        # the day the walls are read for starts at LOCAL midnight, and `now` is 08:00 UTC
    time.tzset()
    now = 1_800_000_000_000
    sink = SqliteEventSink(db_conn)
    sink.start_run("t1", "hello", "work", "cheap", "provider:custom", Caps(), now - 60_000, model="m", raw_prompt="hello")
    sink.emit(Event(trace_id="t1", span_id="m1", kind="model_call", ts=now - 5_000, provider="anthropic", model="m", tokens_in=5, tokens_out=2, cost=0.01))
    sink.emit(Event(trace_id="t1", span_id="k1", kind="model_skip", ts=now - 4_500, provider="openai", model="gpt", status="skipped",
                    input_summary='{"model": "gpt", "status": "cooling", "reason": "rate limited"}'))
    sink.emit(Event(trace_id="t1", span_id="c1", kind="tool_call", ts=now - 4_000, tool="mcp__gmail__search", allowed=0, status="denied"))
    sink.emit(Event(trace_id="t1", span_id="w1", kind="tool_call", ts=now - 3_000, tool="web_fetch", allowed=1, status="ok"))
    sink.emit(Event(trace_id="t1", span_id="g1", kind="tool_call", ts=now - 2_500, tool="mcp__gmail__search_messages", allowed=1, status="ok", latency_ms=300))
    with db_conn:
        db_conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, decided_at, decision, decided_via) "
                        "VALUES ('t1', 'a1', 'work', 'bash', 'ask', 'r', ?, ?, 'approved', 'single')", (now - 20_000, now - 15_000))
    card = {"id": 1, "trace_id": "t1", "span_id": "c1", "tool": "bash", "plugin": None, "rule": "ask", "kind": "other", "sentence": "Run it",
            "plain": "", "requested_at": now - 3_000, "run_title": None, "parent_trace_id": None}
    audit = [{"trace_id": "t1", "span_id": "c1", "decision": "deny", "rule": "containment", "host": "x.example", "ts_ms": now - 4_000, "reason": "no", "latency_us": 90},
             {"trace_id": "t1", "span_id": "w1", "decision": "allow", "host": "x.example", "tool": "web_fetch", "ts_ms": now - 3_000, "ticket": True},
             {"trace_id": "t1", "span_id": "w1", "decision": "executed", "rule": "broker-fetched", "host": "x.example", "tool": "web_fetch", "ts_ms": now - 2_900}]
    lan = [{"host": "node1.home.arpa", "address": "10.123.0.5", "port": 8006, "scheme": "https", "tls": "ca", "pin": "sha256:" + "ab" * 32}]
    crossing = {"room": "r", "conn": "c1", "kind": "conn", "host": "gmail.googleapis.com:443", "allowed": True, "reason": "host matched allowed domain in rule", "opened_ms": now - 2_700,
                "closed_ms": now - 2_600, "bytes_in": 900, "bytes_out": 80, "error": "", "outlived_call": False, "between_calls": False,
                "call": {"trace": "t1", "span": "g1", "tool": "search_messages", "started_ms": now - 2_800, "ended_ms": now - 2_500}}
    egress = {"rooms": [{"room": "r", "plugin": "gmail", "unreadable": 0, "gap": True}], "truncated": False,
              "rows": [crossing, {**crossing, "conn": "c2", "host": "evil.example:443", "allowed": False, "call": None, "between_calls": True, "bytes_in": 0, "bytes_out": 0}]}
    forwards = {"truncated": False, "forwards": [{"fwd": "f", "ts_ms": now - 5_000, "trace": "t1", "span": "m1", "slug": "anthropic", "path": "v1/messages", "reservation": 1,
                                                  "gate": 200, "status": "200", "head_ms": 40, "end_ms": 90}]}
    read = overview.live(db_conn, now=now, audit=audit, cards=[card], hint_ceiling=5.0, egress=egress, forwards=forwards, next_job={"title": "Nightly curate", "at": now + 1},
                         flying=[{"trace_id": "t1", "last": None, "model": None, "tool": "web_fetch", "plugin": None, "tool_span": "w2", "tool_ts": now}],
                         rooms=[{"plugin": "gmail", "room": "r", "started": now / 1000 - 5, "busy": False, "hosts": ["gmail.googleapis.com"], "trace": "t1"}],
                         installed=[{"name": "gmail", "title": "Gmail", "hosts": [], "secrets": ["token"], "lan": lan}], chain=["anthropic"])
    assert (read["spans"] and read["runs"] and read["needs"] and read["hosts"] and read["flying"] and read["providers"] and read["plugins"] and read["skips"]
            and read["decided"] and read["spend"] and read["plugins"][0]["lan"])
    walled = {span["span_id"]: span for span in read["spans"]}
    assert walled["g1"]["crossed"] and walled["m1"]["key"] and read["between_calls"] and read["unwitnessed"] and read["next_job"] and read["facts"]["reached"] and read["facts"]["today_runs"]
    assert read["wall_marks"]["sentinel"] and read["wall_marks"]["smokescreen"], "the seeded read lost a nested shape, so a type goes unchecked"

    def check(type_name: str, row: dict, least: int = 3) -> None:
        declared, required = _wire_type_fields(type_name), _wire_type_fields(type_name, required=True)
        assert len(declared) >= least, f"only {len(declared)} {type_name} fields read: the field scanner narrowed"
        assert not set(row) - declared, f"the overview read emits {sorted(set(row) - declared)} on a {type_name}, which wire.ts does not declare"
        assert not required - set(row), f"wire.ts's {type_name} requires {sorted(required - set(row))}, which the overview read never sends"

    check("OverviewLive", read)
    for name, rows in (("OverviewSpan", read["spans"]), ("OverviewRun", read["runs"]), ("OverviewCard", read["needs"]),
                       ("OverviewProvider", read["providers"]), ("OverviewPlugin", read["plugins"]), ("OverviewHost", read["hosts"]),
                       ("OverviewFlying", read["flying"]), ("OverviewSkip", read["skips"]), ("OverviewDecided", read["decided"]),
                       ("OverviewLan", read["plugins"][0]["lan"]), ("OverviewCrossed", walled["g1"]["crossed"]), ("OverviewCrossing", read["between_calls"]),
                       ("OverviewCrossing", read["wall_marks"]["smokescreen"]), ("OverviewSpan", read["wall_marks"]["sentinel"]), ("OverviewReached", read["facts"]["reached"]),
                       ("OverviewDayRun", read["facts"]["today_runs"]), ("OverviewUnwitnessed", read["unwitnessed"])):
        for row in rows:
            check(name, row)
    check("OverviewFacts", read["facts"])
    check("OverviewToday", read["facts"]["today"], least=2)
    check("OverviewSpend", read["spend"])
    check("OverviewKey", walled["m1"]["key"])
    check("OverviewNextJob", read["next_job"], least=2)
    check("OverviewWallMarks", read["wall_marks"], least=2)


def test_the_walls_keep_as_many_marks_as_the_pages_scale_says():
    """`overview_walls.WALL_MARKS_DAY` is the backend's number of marks a wall keeps for the day, and `surfaces/overview/scale.ts`'s `WALL_MARKS` the page's: one number, said twice."""
    from core.views.reads.overview_walls import WALL_MARKS_DAY

    scale = FRONTEND / "src" / "surfaces" / "overview" / "scale.ts"
    said = re.search(r"export const WALL_MARKS\s*=\s*(\d+)", scale.read_text(encoding="utf-8"))
    assert said, "scale.ts no longer declares WALL_MARKS in the shape this test reads"
    assert int(said.group(1)) == WALL_MARKS_DAY
    assert WALL_MARKS_DAY == 5


def test_every_key_the_install_card_emits_is_declared_and_every_required_field_is_sent(tmp_path):
    """`installcard.build` (and a space's own card, as the generator writes it) is the `preview.plugin` the install page reads as `wire.ts`'s `PluginCard`."""
    import json

    from core.plugins.domain import installcard
    from tests.plugins.test_install_room import World
    from tests.plugins.test_lan_spec import entry_with
    from tests.plugins.test_registry_resolve import QUIET, recorded

    for name in ("plain", "registry", "lan"):
        (tmp_path / name).mkdir()
    plain, registry, lan = World(tmp_path / "plain"), World(tmp_path / "registry"), World(tmp_path / "lan", entry_with(secrets=False))
    registry.records, registry.bins = {QUIET: recorded(QUIET)}, {"adeu": "dist/index.js"}
    done = plain.run()
    update = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment, update=("0.9", ["reach api.widgets.example"]))
    spaces = json.loads((FRONTEND / "tests" / "fixtures" / "wire" / "space-cards.json").read_text(encoding="utf-8"))
    cards = [done.card(), registry.run("registry:ai.adeu/adeu").card(), update, lan.run().card(), *spaces.values()]
    declared, required = _wire_type_fields("PluginCard"), _wire_type_fields("PluginCard", required=True)
    tool_declared, tool_required = _wire_type_fields("CardTool"), _wire_type_fields("CardTool", required=True)
    assert len(declared) >= 20, f"only {len(declared)} PluginCard fields read: the field scanner narrowed"
    assert {"summary", "update", "lan", "space"} <= {key for card in cards for key in card}, "a card shape this test exists to hold is no longer among those it builds"
    for card in cards:
        assert not set(card) - declared, f"the install card emits {sorted(set(card) - declared)}, which wire.ts's PluginCard does not declare"
        assert not required - set(card), f"wire.ts's PluginCard requires {sorted(required - set(card))}, which the install card never sends"
        for tool in card["tools"]:
            assert not set(tool) - tool_declared and not tool_required - set(tool), f"a card tool row and CardTool disagree on {sorted(set(tool) ^ tool_declared)}"
