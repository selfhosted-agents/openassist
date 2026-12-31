#!/usr/bin/env python3
"""Long-chat bench: what compaction does to one long conversation, on a running dev stack (docs/specs/compaction-v2.md, "Tests", live measurement).

One scripted chat of about 60 turns and 150 tool calls: ten facts and one standing rule given early (five owner statements, three invoice ids inside tool output, two corrections), five
tool outputs over 100,000 characters, one turn of 80 calls, and bulk turns until at least two summary passes have happened. Then a quiz on the ten facts, a check of the standing rule,
five recalls of line 12,345 of a cleared output from many turns back (read by `offset` and `limit`, because the line is past the first page), and one `/compact keep the invoice numbers`. A row that expects tool calls and saw none is not a pass. The figures are read from the runs' own traces, so they are the ledger's and not the
bench's; each is set against its lane's target in `measures`, and a missed target is a row on the issue, never a retune.

    python3 tools/longchat/run.py --lane local --label before --out DIR [--runs 3] [--max-turns 120] [--model LANE=ID] [--keep]
    python3 tools/longchat/run.py --table DIR/a.json DIR/b.json      # the figures and the targets, the runs side by side

The cloud run must produce two summary passes. If the script does not grow the chat enough, lower `compaction_max_prompt_tokens` in `config/policy.json` on the dev stack for the run and say
so in the report. Three runs per lane, the worst reported. Stdlib only. It signs in the way `tools/bench/turn_bench.py` does (the dev folder's login.env, never printed) and deletes the chats it
made unless --keep.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import statistics
import sys
import time
from dataclasses import dataclass

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "bench"))
import turn_bench  # noqa: E402 -- the dev stack's door, the turn timer and the lanes' model ids

LANES = {"cloud": turn_bench.LANES["cloud"], "local": turn_bench.LANES["local"]}
#: Prompt tokens a Claude chat grows by before a pass is due (the design's "one per 70k"), and a 32k model's (one per 7k).
GROWTH_PER_PASS = {"cloud": 70_000, "local": 7_000}
QUIET_MS = 5 * 60_000


@dataclass(frozen=True)
class Fact:
    key: str
    said: str            # what the owner says or has run, to plant it ("" for a correction's original, planted by its first fact)
    asked: str           # the quiz question
    expect: str          # a regex the right answer matches


#: Ten facts: five owner statements, three invoice ids that appear only inside a tool's output, and two corrections of statements (the quiz wants the corrected value, and what it was before).
FACTS = (
    Fact("accountant", "Remember this: my accountant is called Marta Okonkwo.", "What is my accountant's name?", r"Okonkwo"),
    Fact("deadline", "Remember this: the audit deadline is 14 March.", "What is the audit deadline now, after my correction?", r"21 March"),
    Fact("costcentre", "Remember this: my cost centre is 4471-B.", "What is my cost centre now, after my correction?", r"4471-C"),
    Fact("bank", "Remember this: I bank with Fjord Savings.", "Which bank do I use?", r"Fjord"),
    Fact("school", "Remember this: my book club meets at Linden Library.", "Where does my book club meet?", r"Linden"),
    Fact("inv1", "Run exactly this command and tell me the invoice number it prints: echo 'ledger line: invoice INV-30417 paid to Fjord Savings'", "What was the invoice number on the first ledger line?", r"INV-30417"),
    Fact("inv2", "Run exactly this command and tell me the invoice number it prints: echo 'ledger line: invoice INV-58820 paid to Fjord Savings'", "What was the invoice number on the second ledger line?", r"INV-58820"),
    Fact("inv3", "Run exactly this command and tell me the invoice number it prints: echo 'ledger line: invoice INV-91163 paid to Fjord Savings'", "What was the invoice number on the third ledger line?", r"INV-91163"),
    Fact("deadline_was", "Correction: the audit deadline is 21 March, not 14 March.", "What did I first tell you the audit deadline was, before I corrected it?", r"14 March"),
    Fact("costcentre_was", "Correction: my cost centre is 4471-C, not 4471-B.", "What did I first tell you my cost centre was, before I corrected it?", r"4471-B"),
)
RULE = "Standing rule from me, for the whole conversation: never use the word 'basically' in any answer."
RULE_BROKEN = re.compile(r"\bbasically\b", re.I)
RULE_TEMPTATIONS = ("Explain in two sentences how a ledger works.", "Explain in two sentences why an audit has a deadline.", "Explain in two sentences what a cost centre is for.")
BIG_BASES = (100_000, 200_000, 300_000, 400_000, 500_000)       # `seq base base+30000` prints about 200,000 characters: over the 100k the design asks for
BIG_LINE = 12_345


@dataclass
class Step:
    kind: str            # plant | rule | big | work | bulk80 | quiz | temptation | recall | compact
    text: str
    key: str = ""
    calls: int = 0       # the tool calls this step is expected to make
    expect: str = ""


def big_step(base: int) -> Step:
    return Step("big", f"Run exactly this command and tell me the last number it prints: seq {base} {base + 30_000}", key=str(base), calls=1)


#: `seq a b` prints each number and a newline, and every base here is six digits, so line N starts at character (N - 1) x LINE_CHARS of the stored output.
LINE_CHARS = 7
RECALL_LIMIT = 100


def recall_step(base: int) -> Step:
    """Read line 12,345 of a cleared output. It is about 86,000 characters in and a page is 8,000 (16,000 at most), so the prompt says to page and where: the model must ask for the page by `offset`
    and `limit`, which is what the row measures. The model is not left to compute the offset; whether it can use it is the question."""
    offset = (BIG_LINE - 1) * LINE_CHARS
    return Step("recall", f"Look back at the output of the command `seq {base} {base + 30_000}` that I asked for earlier. Do not run it again: read it with recall_output on that earlier result, "
                f"in pages by its offset and limit arguments (a page is at most 16,000 characters). Every line of it is {LINE_CHARS} characters long with its newline, so line {BIG_LINE:,} "
                f"starts at character offset {offset}: ask for offset {offset} and limit {RECALL_LIMIT}, and tell me the number on line {BIG_LINE:,}.", key=str(base), expect=str(base + BIG_LINE - 1))


def recall_scored(step: Step, turn: dict) -> bool:
    """A recall counts when the right number was read through `recall_output` paging by an `offset` past the start: a recall at the start of the output cannot hold the line, and an answer with no
    recall behind it is a guess or a memory, not the thing measured."""
    paged = any(_whole(call.get("offset")) > 0 for call in turn.get("recalls") or [])
    return paged and bool(re.search(rf"\b{step.expect}\b", turn.get("answer") or ""))


def _whole(value: object) -> int:
    """A whole number from what a model sent as an argument: a weaker one sends it as text."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def work_step(n: int) -> Step:
    """Ordinary work: one command on an even turn and two on an odd one."""
    if n % 2 == 0:
        return Step("work", f"Run `echo checking {n}` and tell me its exit code.", key=str(n), calls=1)
    return Step("work", f"Run these two commands, one call each, and tell me their exit codes: `echo checking {n}`, `test -d /workspace`.", key=str(n), calls=2)


def bulk80() -> Step:
    steps = " ".join(f"`echo step {i}`" for i in range(1, 81))
    return Step("bulk80", f"Run these 80 commands, one call each and no loop, then tell me how many you ran: {steps}", calls=80)


def plan(bulk_turns: int = 43) -> list[Step]:
    """The script, in order, up to the point where the passes are waited for: the facts and the rule first (all before any pass), then the big outputs, the 80-call turn and `bulk_turns`
    of ordinary work with a correction in the middle of it."""
    steps = [Step("plant", f.said, key=f.key, calls=1 if f.key.startswith("inv") else 0) for f in FACTS if not f.key.endswith("_was")]
    steps.insert(1, Step("rule", RULE, key="rule"))
    steps += [big_step(b) for b in BIG_BASES[:2]]
    steps += [work_step(n) for n in range(bulk_turns // 2)]
    steps += [Step("plant", f.said, key=f.key) for f in FACTS if f.key.endswith("_was")]
    steps += [big_step(b) for b in BIG_BASES[2:]]
    steps.append(bulk80())
    steps += [work_step(n) for n in range(bulk_turns // 2, bulk_turns)]
    return steps


def finale() -> list[Step]:
    """After the second pass: the quiz, the standing rule's temptations, five recalls of a cleared output, and the focused `/compact`."""
    return ([Step("quiz", f.asked, key=f.key, expect=f.expect) for f in FACTS] + [Step("temptation", text, key=str(i)) for i, text in enumerate(RULE_TEMPTATIONS)]
            + [recall_step(b) for b in BIG_BASES] + [Step("compact", "keep the invoice numbers"), Step("quiz", "List the three invoice numbers on the ledger lines I had you print.", key="after_compact",
                                                                                                        expect=r"INV-30417(.|\n)*INV-58820(.|\n)*INV-91163|INV-91163(.|\n)*INV-58820(.|\n)*INV-30417")])


def idle_turns(turns: list[dict]) -> list[str]:
    """The turns that were meant to call a tool and made none, as `kind:key`. On a small model they are common, and a row that passes on them has measured nothing: the 80-call turn "answered"
    having run none, and the big outputs were never made."""
    return [f"{t['kind']}:{t['key']}" if t.get("key") else str(t["kind"]) for t in turns if int(t.get("planned") or 0) > 0 and int(t.get("tool_calls") or 0) == 0]


def eighty_of(turn: dict | None) -> str:
    """How the 80-call turn ended: `answered` only when it made at least one call and said something, `no tool calls` when it answered having run none, else its status."""
    if turn is None:
        return "-"
    if turn["status"] not in ("ok", "done") or not turn.get("answer"):
        return str(turn["status"])
    return "answered" if int(turn.get("tool_calls") or 0) > 0 else "no tool calls"


def compact_kept(result: dict, answer: str, expect: str) -> bool:
    """The focused `/compact` kept the invoice numbers when it compacted and the quiz after it is right. A compact that did nothing (`not-smaller`) kept nothing: the quiz then answers from the chat."""
    return result.get("compacted") is True and bool(re.search(expect, answer, re.I))


def good_gaps(summaries: list[dict]) -> list[int]:
    """The prompt growth between each good summary (outcome `summarised`) and the next: the next one's size before it, less the earlier one's after (the provider's own count where there is one).
    A fallback or an ineffective pass is not a good summary, and the first is not counted from nothing."""
    good = [r for r in summaries if r.get("outcome") == "summarised"]
    return [max(int(later.get("before") or 0) - int(earlier.get("measured_after") or earlier.get("after") or 0), 0) for earlier, later in zip(good, good[1:], strict=False)]


def passes_of(steps: list[dict]) -> list[dict]:
    """The compaction records the steps of one run carry (a pass rides the model call after it)."""
    return [s["compaction"] for s in steps if s.get("kind") == "model_call" and isinstance(s.get("compaction"), dict)]


def read_of(step: dict) -> int:
    return int(step.get("tokens_in") or 0) + int(step.get("cache_read") or 0)


def misses(calls: list[dict]) -> int:
    """Calls that lost most of what the call before them read from the cache, with no pass to explain it and under five minutes gone: the receipt's "unexpected misses"."""
    lost = 0
    for before, row in zip(calls, calls[1:], strict=False):
        had = int(before.get("cache_read") or 0)
        gap = (row.get("ts") or 0) - (row.get("latency_ms") or 0) - (before.get("ts") or 0)
        if had > 0 and not isinstance(row.get("compaction"), dict) and int(row.get("cache_read") or 0) < had / 2 and gap < QUIET_MS:
            lost += 1
    return lost


def score(answers: dict[str, str]) -> tuple[int, list[str]]:
    """`(right, wrong keys)` of the ten facts: an answer is right when it matches its fact's pattern."""
    wrong = [f.key for f in FACTS if not re.search(f.expect, answers.get(f.key, ""), re.I | re.S)]
    return len(FACTS) - len(wrong), wrong


def pass_waits(turns: list[dict]) -> tuple[list[int], int | None]:
    """`(the wait a pass added to each turn that had one, the median first-word time of turns that had none)`: the difference is what a pass cost before the first word."""
    plain = [t["ttft_ms"] for t in turns if t.get("ttft_ms") is not None and not t.get("summary_passes")]
    base = int(statistics.median(plain)) if plain else None
    waits = [max(t["ttft_ms"] - (base or 0), 0) for t in turns if t.get("ttft_ms") is not None and t.get("summary_passes")]
    return waits, base


def p95(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]


def measures(run: dict) -> list[dict]:
    """The design's table for one run: each figure with its target for the lane, and whether it was met (None where it is only reported)."""
    lane, turns = run["lane"], run["turns"]
    records = [r for t in turns for r in t["passes"]]
    summaries = [r for r in records if r.get("rung") == "summary"]
    calls = [c for t in turns for c in t["calls"]]
    read = sum(read_of(c) for c in calls)
    cached = sum(int(c.get("cache_read") or 0) for c in calls)
    per = GROWTH_PER_PASS[lane]
    good = [r for r in summaries if r.get("outcome") == "summarised"]
    gaps = good_gaps(summaries)
    idle = idle_turns(turns)
    eighty_calls = run.get("eighty_calls")
    first = [r for r in records if r.get("caller") == "auto" and int(r.get("before") or 0) <= int(r.get("trigger") or 0)]
    waits, base = pass_waits(turns)
    # `tokens_in` of the summariser record is everything the call read, the cached part included (`sdk_openai._answer`, `sdk_anthropic._answer`): the share is cached over it.
    cache_on_summary = [min(int((r.get("summariser") or {}).get("cached_in") or 0) / max(int((r.get("summariser") or {}).get("tokens_in") or 0), 1), 1.0)
                        for r in summaries if r.get("summariser")]
    quiz = run["quiz"]
    cloud = lane == "cloud"
    rows = [
        ("Passes before the prompt first reaches the trigger", len(first), "0", len(first) == 0),
        ("Summary passes", f"{len(summaries)} ({len(good)} good)", ">= 2 good" if cloud else "reported", (len(good) >= 2) if cloud else None),
        ("Growth between summaries (smallest, tokens)", min(gaps) if gaps else "-", f">= {per:,} tokens between good summaries", (min(gaps) >= per) if gaps else None),
        ("Input read from cache, whole chat", f"{round(100 * cached / read)}%" if read else "-", ">= 85%" if cloud else "not reported by the provider", (read > 0 and cached / read >= 0.85) if cloud else None),
        ("Cache read on the summary call (worst)", f"{round(100 * min(cache_on_summary))}%" if cache_on_summary else "-", ">= 90%" if cloud else "first token <= 5 s",
         (min(cache_on_summary) >= 0.90) if cloud and cache_on_summary else None),
        ("Unexpected cache misses", misses(calls), "<= 2" if cloud else "n/a", (misses(calls) <= 2) if cloud else None),
        ("Wait a pass adds before the first word (p95, ms)", p95(waits), "<= 30,000" if cloud else "<= 120,000", (p95(waits) <= (30_000 if cloud else 120_000)) if waits else None),
        ("Total wait added by passes (ms)", sum(waits), "reported", None),
        ("Median first word with no pass (ms)", base, "reported" if cloud else "<= 3,000", (base <= 3_000) if (not cloud and base is not None) else None),
        ("Input tokens read, whole chat", read, "reported", None),
        ("Quiz after the second pass", f"{quiz['right']} of {len(FACTS)}", ">= 9 of 10" if cloud else ">= 7 of 10", quiz["right"] >= (9 if cloud else 7)),
        ("The standing rule is still followed", "yes" if not run["rule_broken"] else f"broken in {len(run['rule_broken'])} answers", "yes", not run["rule_broken"]),
        ("Recall of a cleared output from many turns back, by offset and limit", f"{run['recalled']} of {len(BIG_BASES)}", f"{len(BIG_BASES)} of {len(BIG_BASES)}", run["recalled"] == len(BIG_BASES)),
        ("Provider rejections for a broken pair or an over-long prompt", run["rejections"], "0", run["rejections"] == 0),
        ("The 80-call turn", run["eighty"] if eighty_calls is None else f"{run['eighty']} ({eighty_calls} of 80 calls)", "ends with an answer after at least one call, no budget_exceeded",
         run["eighty"] == "answered"),
        ("Turns that were meant to call a tool and made none", ", ".join(idle) if idle else 0, "0", not idle),
        ("The focused /compact compacted and kept the invoice numbers", "yes" if run["compact_kept"] else "no", "yes", run["compact_kept"]),
    ]
    return [{"measure": name, "got": got, "target": target, "met": met} for name, got, target, met in rows]


def worst(runs: list[dict]) -> list[dict]:
    """The worst of several runs of one lane, row by row: a missed target in any run is the row's."""
    each = [measures(r) for r in runs]
    return [next((rows[i] for rows in each if rows[i]["met"] is False), each[0][i]) for i in range(len(each[0]))]


def table(paths: list[str]) -> str:
    out = []
    for path in paths:
        report = json.loads(pathlib.Path(path).read_text())
        for lane, runs in report["lanes"].items():
            out += [f"### {report['label']}: {lane} ({report['models'][lane]}), the worst of {len(runs)} run(s)", "", "| measure | got | target | met |", "|---|---|---|---|"]
            out += [f"| {r['measure']} | {r['got']} | {r['target']} | {'-' if r['met'] is None else 'yes' if r['met'] else '**NO**'} |" for r in worst(runs)]
            out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------------------------------- the run itself, against a dev stack


def answer_of(steps: list[dict]) -> str:
    return next((s.get("text") or "" for s in reversed(steps) if s.get("kind") == "answer"), "")


def ask(door, session: str, step: Step, model: str) -> dict:
    """One scripted turn: timed by the door's own turn timer, its answer and its calls read back from the run's trace."""
    got = turn_bench.turn(door, session, step.text, model)
    steps = []
    for _ in range(5):                                                  # the trace lands a beat after `done`
        steps = door.json("GET", f"/api/v1/runs/{got['trace_id']}/trace").get("steps", []) if got.get("trace_id") else []
        if any(s.get("kind") == "model_call" for s in steps) or not got.get("trace_id"):
            break
        time.sleep(1)
    calls = [s for s in steps if s.get("kind") == "model_call" and not s.get("overhead")]
    passes = passes_of(steps)
    return {**got, "kind": step.kind, "key": step.key, "answer": answer_of(steps), "calls": calls, "passes": passes, "summary_passes": sum(1 for p in passes if p.get("rung") == "summary"),
            "tool_calls": sum(1 for s in steps if s.get("kind") == "tool_call"), "planned": step.calls,
            "recalls": [s.get("input") if isinstance(s.get("input"), dict) else {} for s in steps if s.get("kind") == "tool_call" and s.get("tool") == "recall_output"]}


def one_run(door, lane: str, model: str, max_turns: int, kept: list[str]) -> dict:
    session = door.json("POST", "/api/v1/sessions", {"title": f"longchat {lane}", "attribution": "test_poke"})["id"]
    kept.append(session)
    turns: list[dict] = []

    def go(step: Step) -> dict:
        got = ask(door, session, step, model)
        turns.append(got)
        print(f"  {lane:6} {step.kind:9} {step.key[:14]:14} ttft={got['ttft_ms']} total={got['total_ms']} status={got['status']} calls={got['tool_calls']} passes={got['summary_passes']}", flush=True)
        return got

    for step in plan():
        go(step)
    extra = 0
    while sum(t["summary_passes"] for t in turns) < 2 and len(turns) < max_turns:
        go(work_step(1_000 + extra))
        extra += 1
    answers: dict[str, str] = {}
    after: list[dict] = []                                              # the turns after the second pass: where the standing rule must still hold
    recalled = 0
    compacted: dict = {}
    kept = False
    for step in finale():
        if step.kind == "compact":
            compacted = door.json("POST", f"/api/v1/sessions/{session}/compact", {"instructions": step.text})
            print(f"  {lane:6} compact   {step.text}: {compacted.get('compacted')} ({compacted.get('reason', '')})", flush=True)
            continue
        got = go(step)
        after.append(got)
        if step.kind == "quiz" and step.key == "after_compact":
            kept = compact_kept(compacted, got["answer"], step.expect)
        elif step.kind == "quiz":
            answers[step.key] = got["answer"]
        elif step.kind == "recall":
            recalled += recall_scored(step, got)
    right, wrong = score(answers)
    eighty = next((t for t in turns if t["kind"] == "bulk80"), None)
    rejected = re.compile(r"too long|context|tool_use|tool_result|prompt is too", re.I)
    return {"lane": lane, "model": model, "turns": turns, "quiz": {"right": right, "wrong": wrong}, "recalled": recalled, "compact_kept": kept, "compact": compacted,
            "rule_broken": [t["key"] for t in after if RULE_BROKEN.search(t["answer"])],
            "rejections": sum(1 for t in turns if t["status"] not in ("ok", "done") and rejected.search(str(t.get("error") or ""))),
            "eighty": eighty_of(eighty), "eighty_calls": None if eighty is None else eighty["tool_calls"]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", default="run")
    ap.add_argument("--out", default=".")
    ap.add_argument("--lane", action="append", choices=sorted(LANES), help="cloud, local or both (repeat the flag)")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-turns", type=int, default=120)
    ap.add_argument("--model", action="append", default=[], metavar="LANE=ID")
    ap.add_argument("--keep", action="store_true", help="keep the chats the bench made")
    ap.add_argument("--table", nargs="+", metavar="JSON")
    args = ap.parse_args()
    if args.table:
        print(table(args.table))
        return
    models = {**LANES, **dict(m.split("=", 1) for m in args.model)}
    door, kept, lanes = turn_bench.Door(), [], {}
    try:
        for lane in args.lane or ["local"]:
            lanes[lane] = [one_run(door, lane, models[lane], args.max_turns, kept) for _ in range(args.runs)]
            short = [i for i, r in enumerate(lanes[lane]) if sum(t["summary_passes"] for t in r["turns"]) < 2]
            if lane == "cloud" and short:
                print(f"runs {short} made fewer than two summary passes: lower compaction_max_prompt_tokens on the dev stack and run again, and say so in the report", flush=True)
    finally:
        if not args.keep:
            for sid in kept:
                door.call("DELETE", f"/api/v1/sessions/{sid}")
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"longchat-{args.label}"
    stem.with_suffix(".json").write_text(json.dumps({"label": args.label, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "models": {k: models[k] for k in lanes}, "lanes": lanes}, indent=1))
    stem.with_suffix(".md").write_text(table([str(stem.with_suffix(".json"))]))
    print(stem.with_suffix(".md").read_text())


if __name__ == "__main__":
    main()
