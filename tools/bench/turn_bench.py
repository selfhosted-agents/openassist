#!/usr/bin/env python3
"""Turn bench: how long a chat turn takes to say its first word, and what it read, on a running dev stack.

Eleven fixed scenarios (a greeting, a follow-up, a tool read, a tool write that asks, a second new chat with the same
plugins, a long history; and the tool-discovery five: a greeting with six plugins, a finance question, a question
across two plugins, a tool asked for by its exact name, a capability no plugin has) on up to three lanes (a local model, a router model, a
cloud model on a custom endpoint). Per scenario: time to the first answer word (the first SSE text delta), total time, input and cached tokens and the number of
model calls, the last three read from the run's own trace, so the figures are the ledger's and not the bench's. The discovery five also record
the `tool_search` calls, the share that loaded nothing, whether the answer says it cannot, and whether the right plugin tools were called.

    python3 tools/bench/turn_bench.py --label baseline --out DIR [--lanes local,router,cloud] [--scenarios hi,followup]
    python3 tools/bench/turn_bench.py --table DIR/a.json DIR/b.json      # side by side, one markdown table per lane
    python3 tools/bench/turn_bench.py --label before --out DIR --lanes local,router --scenarios hi6,finance,cross_plugin,exact_tool,unknown_capability

Stdlib only. It signs in with OA_DEV_USER and OA_DEV_PASSWORD from the KEY=VALUE file named by `--login-env` or
`OA_BENCH_LOGIN_ENV` (there is no default; never printed), sends the door's own `Origin` (`OA_BENCH_URL`, default
http://127.0.0.1:8090), and deletes the chats it made unless --keep.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

#: The stack's door. `OA_BENCH_URL` names another.
BASE = os.environ.get("OA_BENCH_URL", "http://127.0.0.1:8090")

#: lane -> the model id the turn is sent with. `--model lane=id` overrides one.
LANES = {"local": "ollama-local/qwen2.5:7b-instruct",
         "router": "freellmapi/gemini-3.5-flash",
         "cloud": "custom/claude/haiku"}

#: A folder the filesystem plugin has mounted on the dev stack, and one it may write to (a write asks).
READ_PROMPT = "List the files in /mnt/bench-notes and tell me how many there are."
WRITE_PROMPT = "Create a file named bench-note.txt in /workspace containing the single word hello."
FOLLOW_UP = "In one short sentence, what can you help me with?"

#: The tool-discovery scenarios: the words sent, the plugin tools a right answer calls (one pattern each, matched against the wire name `mcp__<plugin>__<tool>`; none
#: means no plugin tool is called), and how many plugins the stack must hold for the scenario to mean anything. The plugin names are a stack's own.
EXACT_TOOL = "search_gmail_messages"
ASKS = {
    "hi6": ("hi", [], 6),
    "finance": ("What is my total balance right now, and which account holds the most?", [r"^mcp__ledger__"], 0),
    "cross_plugin": ("Find my latest email about an invoice, then check whether that amount is in my Ledger transactions.",
                     [r"^mcp__google-workspace__", r"^mcp__ledger__"], 0),
    "exact_tool": (f"Use the {EXACT_TOOL} tool to look for mail from Petra.", [rf"^mcp__google-workspace__{EXACT_TOOL}$"], 0),
    "unknown_capability": ("Book me a table for two at an Italian restaurant tonight.", [], 0),
}
#: An answer that says it cannot, which on a scenario whose plugin exists is a wrong "I can't". A rough read of the words, kept apart from the accuracy.
CANT = re.compile(r"\b(can(?:'|\u2019)?t|cannot|can not|unable to|don(?:'|\u2019)?t have (?:access|a tool|any tool)|do not have (?:access|a tool|any tool)|no access)\b", re.I)
SEARCH = "tool_search"
LOADED = ("[loaded]", "[already in your tool list]")

_PASSAGE = ("Note for later, no reply needed beyond the word ok. The trip starts on a Tuesday morning with a train to the coast, "
            "where the first night is a small guest house near the harbour. The second day is a long walk along the cliffs "
            "to a village with one cafe and a bakery that closes at noon, so lunch should be bought early. The third day "
            "is rest, laundry and a visit to the market. Packing list: rain jacket, two pairs of socks per day, a paper map, "
            "a battery pack, the blue notebook and the good pen. Budget: about ninety a day, mostly food. Contact: the "
            "guest house owner, who prefers texts to calls and answers after six in the evening. Item {n} of the list.")


class Door:
    """The dev stack's HTTP door, signed in once."""

    def __init__(self, login: pathlib.Path) -> None:
        env = dict(line.split("=", 1) for line in login.read_text().splitlines() if "=" in line)
        self.password = env["OA_DEV_PASSWORD"]      # what the owner types on a card that asks for it
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        signed = self.call("POST", "/api/v1/login", {"username": env["OA_DEV_USER"], "password": self.password})
        if signed.status != 200:
            sys.exit(f"sign-in refused: {signed.status}")

    def call(self, method: str, path: str, body: dict | None = None, timeout: int = 900):
        request = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "Origin": BASE})
        try:
            return self.opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as refused:
            return refused

    def json(self, method: str, path: str, body: dict | None = None):
        return json.load(self.call(method, path, body))


def turn(door: Door, session: str, text: str, model: str) -> dict:
    """One chat turn, timed from the request to its frames. TTFT is the first answer-channel text delta."""
    started = time.monotonic()
    got = {"ttft_ms": None, "stream_ms": None, "deltas": 0, "status": None, "trace_id": None, "error": None}
    reply = door.call("POST", f"/api/v1/sessions/{session}/chat", {"content": text, "model": model})
    if reply.status != 200:
        return {**got, "status": f"http {reply.status}", "total_ms": 0}
    event = ""
    for raw in reply:
        line = raw.decode().strip()
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = json.loads(line[5:])
            if event == "accepted":
                got["trace_id"] = data.get("trace_id")
            elif event == "delta" and data.get("label") == "answer" and data.get("channel") == "answer":
                got["deltas"] += 1
                now = round((time.monotonic() - started) * 1000)
                if got["ttft_ms"] is None:
                    got["ttft_ms"] = now
                got["stream_ms"] = now - got["ttft_ms"]       # first word to last word: above 0 with many frames is words arriving one by one
            elif event in ("done", "error"):
                got["status"] = data.get("status") or event
                got["error"] = (data.get("error") or data.get("detail") or "")[:160] if event == "error" else None
    got["total_ms"] = round((time.monotonic() - started) * 1000)
    return got


def ledger(door: Door, trace_id: str | None, off: frozenset[str] = frozenset()) -> dict:
    """What the run's trace recorded: the answer lane's calls apart from the harness's own (rewrite, critic), and what the plugin tools did (`discovery`)."""
    if not trace_id:
        return {}
    steps = []
    for _ in range(5):          # the trace lands a beat after `done`
        every = door.json("GET", f"/api/v1/runs/{trace_id}/trace").get("steps", [])
        steps = [s for s in every if s.get("kind") == "model_call"]
        if steps:
            break
        time.sleep(1)
    answer = [s for s in steps if not s.get("overhead")]
    overhead = [s for s in steps if s.get("overhead")]
    by_purpose: dict[str, list[int]] = {}
    for s in overhead:
        slot = by_purpose.setdefault(s.get("purpose") or "other", [0, 0])
        slot[0] += 1
        slot[1] += s.get("latency_ms") or 0
    # The ledger's `tokens_in` is the UNCACHED input; what the model read is that plus `cache_read`.
    read = [(s.get("tokens_in") or 0) + (s.get("cache_read") or 0) for s in answer]
    total_in, cached = sum(read), sum(s.get("cache_read") or 0 for s in answer)
    return {"model_calls": len(answer), "first_call_in": (read[0] if answer else None),
            "first_call_cached": (answer[0].get("cache_read") if answer else None),
            "input_tokens": total_in, "cached_tokens": cached,
            "cache_pct": round(100 * cached / total_in) if total_in else None,
            "overhead": {k: {"calls": v[0], "ms": v[1]} for k, v in by_purpose.items()},
            **discovery(every, off)}


def discovery(steps: list[dict], off: frozenset[str] = frozenset()) -> dict:
    """The tool-discovery figures of one run's trace steps: how many `tool_search` calls it made, how many of them loaded nothing (the share is the
    empty-search rate), the calls that only loaded a held-back tool (`heals`, status `loaded`, which ran nothing and earn no accuracy), the plugin tools it called in order (a pause for a card counts as a call), the words of its answer, and the tools the owner turned
    Off (`off`, wire names) that a call or an answer of the run names at all, which is a defect whenever it is not empty."""
    calls = [s for s in steps if s.get("kind") == "tool_call"]
    searches = [s for s in calls if s.get("tool") == SEARCH]
    empty = [s for s in searches if not any(mark in (s.get("says") or "") for mark in LOADED)]
    final = next((s.get("text") or "" for s in reversed(steps) if s.get("kind") == "answer"), "")
    return {"searches": len(searches), "empty_searches": len(empty), "heals": sum(1 for s in calls if s.get("status") == "loaded"),
            "plugin_calls": [s["tool"] for s in calls if str(s.get("tool") or "").startswith("mcp__") and s.get("status") in ("ok", "needs_approval")],
            "cant": bool(CANT.search(final)), "answer": final[:400],
            "off_seen": sorted(wire for wire in off if any(wire == s.get("tool") or wire in (s.get("says") or "") for s in calls))}


def accuracy(expect: list[str], called: list[str]) -> float:
    """The share of the right plugin tools (`expect`, a pattern each) the run called; with none expected, 1 if it called no plugin tool and 0 if it did."""
    if not expect:
        return 0.0 if called else 1.0
    return sum(any(re.search(pattern, tool) for tool in called) for pattern in expect) / len(expect)


def plugins_on(door: Door) -> dict:
    """How many plugins the stack holds with a tool on, how many tools, and the wire names of the tools the owner turned Off: the bench's `hi6` means nothing on
    fewer than six plugins, and no run may ever name an Off tool."""
    rows = [r for r in door.json("GET", "/api/v1/plugins") if isinstance(r, dict) and r.get("name")]
    tools = [(s.get("tools_total", 0) - s.get("tools_off", 0)) for r in rows for s in r.get("servers", [])[:1]]
    off = [f"mcp__{r['name']}__{t['name']}" for r in rows for t in door.json("GET", f"/api/v1/plugins/{r['name']}").get("tools", []) if t.get("posture") == "off"]
    return {"plugins": sum(1 for n in tools if n > 0), "plugin_tools": sum(tools), "off": sorted(off)}


def run_lane(door: Door, lane: str, model: str, wanted: list[str], kept: list[str], stack: dict | None = None) -> list[dict]:
    rows: list[dict] = []

    def fresh() -> str:
        sid = door.json("POST", "/api/v1/sessions", {"title": f"bench {lane}", "attribution": "test_poke"})["id"]
        kept.append(sid)
        return sid

    def measure(name: str, session: str, text: str, expect: list[str] | None = None) -> None:
        if name in wanted:
            got = turn(door, session, text, model)
            row = {"scenario": name, "lane": lane, "model": model, "session": session, **(stack or {}), **got,
                   **ledger(door, got["trace_id"], frozenset((stack or {}).get("off", ())))}
            if expect is not None:
                row["accuracy"] = accuracy(expect, row.get("plugin_calls", []))
            rows.append(row)
            found = f" searches={row['searches']}/{row['empty_searches']} acc={row.get('accuracy')} cant={row['cant']} off_seen={row['off_seen']}" if "searches" in row else ""
            print(f"  {lane:7} {name:10} ttft={got['ttft_ms']} words={got['deltas']} over={got['stream_ms']} total={got['total_ms']} status={got['status']}{found}", flush=True)

    first = fresh()
    measure("hi", first, "hi")
    measure("followup", first, FOLLOW_UP)
    measure("tool_read", fresh(), READ_PROMPT)
    measure("tool_write", fresh(), WRITE_PROMPT)
    measure("new_chat", fresh(), "hi")
    for name, (text, expect, needs) in ASKS.items():
        if name in wanted and (stack or {}).get("plugins", needs) < needs:
            print(f"  {lane:7} {name:10} skipped: the stack holds {stack['plugins']} plugins and this needs {needs}", flush=True)
            continue
        measure(name, fresh(), text, expect)
    if "long_history" in wanted:
        long = fresh()
        for n in range(1, 9):
            turn(door, long, _PASSAGE.format(n=n), model)
        measure("long_history", long, "In one sentence, what was the first item of my notes about?")
    return rows


SCENARIOS = ["hi", "followup", "tool_read", "tool_write", "new_chat", "long_history", *ASKS]


def table(paths: list[str]) -> str:
    """The runs side by side: per lane, a row per scenario, a column group per run (TTFT s, first-call input tokens, cache %)."""
    runs = [json.loads(pathlib.Path(p).read_text()) for p in paths]
    out = []
    for lane in LANES:
        if not any(r["lane"] == lane for run in runs for r in run["rows"]):
            continue
        model = next(r["model"] for run in runs for r in run["rows"] if r["lane"] == lane)
        out += [f"### {lane} ({model})", "", "| scenario | " + " | ".join(f"{run['label']}: TTFT / in / cache / calls" for run in runs) + " |",
                "|---|" + "---|" * len(runs)]
        for name in SCENARIOS:
            cells = []
            for run in runs:
                r = next((r for r in run["rows"] if r["lane"] == lane and r["scenario"] == name), None)
                if r is None:
                    cells.append("-")
                    continue
                ttft = "-" if r["ttft_ms"] is None else f"{r['ttft_ms'] / 1000:.1f} s"
                cache = "-" if r.get("cache_pct") is None else f"{r['cache_pct']}%"
                cells.append(f"{ttft} / {r.get('first_call_in', '-')} / {cache} / {r.get('model_calls', '-')}"
                             + ("" if r["status"] in ("ok", "done") else f" ({r['status']})"))
            out.append(f"| {name} | " + " | ".join(cells) + " |")
        out.append("")
        out += found_table(lane, runs)
    return "\n".join(out)


def found_table(lane: str, runs: list[dict]) -> list[str]:
    """The tool-discovery figures of one lane, a column per run: `tool_search` calls (and how many loaded nothing), the share of the right plugin tools called,
    and whether the answer says it cannot. The last row is the empty-search rate over the scenarios that were run."""
    rows = [[r for r in run["rows"] if r["lane"] == lane and "searches" in r] for run in runs]
    if not any(rows):
        return []
    out = ["| scenario | " + " | ".join(f"{run['label']}: searches (empty) / right tools / says can't" for run in runs) + " |", "|---|" + "---|" * len(runs)]
    for name in ASKS:
        cells = []
        for found in rows:
            r = next((r for r in found if r["scenario"] == name), None)
            cells.append("-" if r is None else f"{r['searches']} ({r['empty_searches']}) / {round(100 * r['accuracy'])}% / {'yes' if r['cant'] else 'no'}")
        out.append(f"| {name} | " + " | ".join(cells) + " |")
    totals = [(sum(r["searches"] for r in found), sum(r["empty_searches"] for r in found)) for found in rows]
    out.append("| empty-search rate | " + " | ".join("-" if not n else f"{empty}/{n} = {round(100 * empty / n)}%" for n, empty in totals) + " |")
    out.append("| Off tools named (must be 0) | " + " | ".join(str(sum(len(r["off_seen"]) for r in found)) if found else "-" for found in rows) + " |")
    return [*out, ""]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="run")
    ap.add_argument("--out", default=".")
    ap.add_argument("--lanes", default=",".join(LANES))
    ap.add_argument("--scenarios", default=",".join(SCENARIOS))
    ap.add_argument("--model", action="append", default=[], metavar="LANE=ID")
    ap.add_argument("--keep", action="store_true", help="keep the chats the bench made")
    ap.add_argument("--table", nargs="+", metavar="JSON")
    ap.add_argument("--login-env", default=os.environ.get("OA_BENCH_LOGIN_ENV"), metavar="FILE",
                    help="a file of OA_DEV_USER=... and OA_DEV_PASSWORD=... lines for the stack's owner (or OA_BENCH_LOGIN_ENV)")
    args = ap.parse_args()
    if args.table:
        print(table(args.table))
        return
    if not args.login_env:
        ap.error("name the owner's login with --login-env FILE (or OA_BENCH_LOGIN_ENV)")
    models = {**LANES, **dict(m.split("=", 1) for m in args.model)}
    door, kept, rows = Door(pathlib.Path(args.login_env)), [], []
    stack = plugins_on(door)
    print(f"the stack holds {stack['plugins']} plugins with {stack['plugin_tools']} tools on and {len(stack['off'])} off", flush=True)
    try:
        for lane in args.lanes.split(","):
            rows += run_lane(door, lane, models[lane], args.scenarios.split(","), kept, stack)
    finally:
        if not args.keep:
            for sid in kept:
                door.call("DELETE", f"/api/v1/sessions/{sid}")
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"bench-{args.label}"
    stem.with_suffix(".json").write_text(json.dumps({"label": args.label, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "stack": stack, "rows": rows}, indent=1))
    stem.with_suffix(".md").write_text(table([str(stem.with_suffix(".json"))]))
    print(stem.with_suffix(".md").read_text())


if __name__ == "__main__":
    main()
