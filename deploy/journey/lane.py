"""The customer's lane: enrol a provider, tap its card, run a turn, and read the record."""

from __future__ import annotations

import hashlib
import json
import threading

from . import kit as J
from . import chat as C


def assert_enrolling_a_provider_files_a_card_and_reaches_nothing(bearer: str) -> int | None:
    """A key goes in, one card waits naming the host, and the endpoint has not been spoken to: an endpoint is the one runtime
    widening of where the owner's questions may go (`core/api/v1/providers.py`)."""
    code, out = J._enrol(bearer, free=True)
    J.say("enrolling a provider stores the key and files one card",
          code == 200 and out.get("key_stored") is True and isinstance(out.get("approval"), int), f"HTTP {code}: {json.dumps(out)[:200]}")
    # `None`, not 0: an endpoint waiting for a decision refuses to say what it serves.
    J.say("nothing is listed from an endpoint nobody has approved",
          out.get("models_cached") is None, f"models_cached {out.get('models_cached')!r}")
    card = J._the_card(bearer)
    rows = card.get("rows") or []
    J.say("exactly one card is waiting, and it names the host",
          len(rows) == 1 and "stub" in str(rows[0].get("reason", "")), json.dumps(card)[:220])
    J.say("the card carries the free-of-charge declaration",
          bool(rows) and "declared free of charge" in str(rows[0].get("input_digest", "")),
          str(rows[0].get("input_digest") if rows else card)[:220])
    offered = J._picker_rows(bearer)
    # One pause, one card: a second enrol of the same endpoint files nothing and says so.
    code, again = J._enrol(bearer, free=True)
    twice = J._the_card(bearer).get("rows") or []
    J.say("enrolling the same endpoint twice is still one card",
          code == 200 and len(twice) == 1 and (rows and twice[0].get("id") == rows[0]["id"]),
          f"HTTP {code}: {[r.get('id') for r in twice]}, note {again.get('note')!r}")
    J.say("and the second ask says a decision is already waiting",
          "already waiting" in str(again.get("note") or "").lower(), str(again.get("note"))[:160])
    # `openassist-auto` too: a picker that answered nothing also has no `custom/` row.
    J.say("no row for the provider is offered before the tap",
          "openassist-auto" in offered and not [r for r in offered if r.startswith("custom/")],
          f"{len(offered)} rows, {[r for r in offered if r.startswith('custom/')]}")
    # Both counters: the enrolment's own last act would be a listing, which a chat counter cannot see.
    reached = J.stub_says("/_seen")
    J.say("and the endpoint has not been spoken to — no chat, and no listing either",
          reached.get("seen") == 0 and reached.get("listed") == 0, json.dumps(reached))
    return rows[0]["id"] if rows else None


def assert_the_tap_grants_the_endpoint_and_fills_the_picker(bearer: str, approval_id: int) -> None:
    """One tap grants the endpoint from the card's own digest and fills the picker on the way out."""
    decided = J._approve(bearer, approval_id)
    output = str(decided.get("output") or decided)
    J.say("approving the card grants the endpoint", decided.get("http") == 200 and "answers at http://stub:9000/v1" in output, output[:220])
    J.say("and the tap says the declaration travelled with it", "declared it free of charge" in output, output[:220])
    J.say("and the picker is filled by the tap itself", "lists 2 models" in output, output[:220])
    rows = sorted(r for r in J._picker_rows(bearer) if r.startswith("custom/"))
    J.say("both of the endpoint's models are rows a person can pick", rows == ["custom/stub-large", "custom/stub-small"], str(rows))
    # A new install refuses a model the owner did not choose (rt-75): the owner chooses the endpoint's models on the Models page.
    code, said, _ = J.call(J._door("/settings"), method="PUT", bearer=bearer, body={"values": {"models.chain": J.CHAIN}})
    J.say("the owner chooses the endpoint's models for the default chain",
          code == 200 and (J.last_json(said) or {}).get("saved", {}).get("models.chain") == J.CHAIN, f"HTTP {code}: {said[:160]}")


def _free(row: dict) -> bool:
    return row.get("cost") is not None and float(row["cost"]) == 0.0      # 0.0 is falsy: never `or -1`


def assert_a_provider_turn_runs_the_loop_and_the_ledger_says_it_was_free(bearer: str) -> str:
    """One turn against the enrolled provider: routed to its lane on the picked model, streamed in pieces, on the vault's key,
    run by the room, and recorded at nothing. Returns the turn's trace id, or "" when it failed too early to have one."""
    session_id = J.a_session(bearer, "the customer's provider")
    if session_id is None:
        return ""
    word = "CODEWORD-J5Y2X"
    # The stub holds its words until the turn's first frame reaches us, so "in pieces" is about the stream.
    J.stub_says("/_hold", {"hold": True})
    turn = J.a_turn(bearer, session_id, {"content": f"say hello, and keep {word} in your answer", "model": "custom/stub-large"},
                    on_first_frame=lambda: J.stub_says("/_release", {}))
    if turn["failed"]:
        J.say("the door streamed a turn against the enrolled provider", False, turn["failed"])
        return ""
    J.say("the door streamed a turn against the enrolled provider", "done" in turn["names"], str(turn["names"][-3:]))
    routed = J.frame_of(turn, "routed")
    J.say("the turn was routed to the provider lane, on the model that was picked",
          routed.get("adapter") == "provider:custom" and routed.get("model") == "stub-large",
          f"adapter {routed.get('adapter')!r}, model {routed.get('model')!r}")
    released = J.stub_says("/_seen").get("released")
    J.say("the answer arrived in pieces, before the turn ended",
          turn["deltas"] > 1 and turn["done_at"] is not None and turn["first_delta"] < turn["done_at"] and released == 1,
          f"{turn['deltas']} pieces, first at {turn['first_delta']}s, ended at {turn['done_at']}s, released by the watcher {released}")
    trace_id = str(J.frame_of(turn, "accepted").get("trace_id") or "")
    code, said = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/sessions/{session_id}", bearer=bearer, timeout=20)
    answers = [m.get("content") or "" for m in (J.last_json(said) or {}).get("messages", []) if m.get("role") == "assistant"]
    spoken = "\n".join(answers)
    J.say("the provider's answer is in the door's transcript", bool(answers) and "stub-large" in spoken, f"HTTP {code}: {spoken[:200]}")
    # The stub echoes only what it was sent: the code word coming back is what a truncated prompt cannot fake.
    J.say("the answer carries the code word the question was sent with", word in spoken, spoken[:200])
    seen = J.stub_says("/_seen")
    J.say("exactly one call reached the endpoint, on the key the vault holds",
          seen.get("seen") == 1 and seen.get("bearer") == J.STUB_KEY[-5:], json.dumps(seen))
    # `cost` is the column this release reads (`074_one_cost_column.sql`); `actual_cost` is always 0.0 and cannot fail.
    rows = C._asked(C.DB + f"trace = {json.dumps(trace_id)}\n"
        "ops = conn.execute('SELECT writer FROM operations WHERE trace_id = ?', (trace,)).fetchall()\n"
        "spend = conn.execute('SELECT provider, model, cost, purpose, overhead FROM events WHERE trace_id = ? AND kind = ?',\n"
        "                     (trace, 'model_call')).fetchall()\n"
        "print(json.dumps({'writers': [r['writer'] for r in ops], 'spend': [dict(r) for r in spend]}))", {})
    J.say("the turn's own row says the room opened it", rows.get("writers") == ["agent"], str(rows.get("writers"))[:160])
    spend = rows.get("spend") or []
    mine = [r for r in spend if C.calls_by_purpose([r])["chat"]]
    others = [r for r in spend if not C.calls_by_purpose([r])["chat"]]
    J.say("the ledger recorded the call at nothing, against the model that made it",
          len(mine) == 1 and _free(mine[0]) and mine[0].get("provider") == "custom" and mine[0].get("model") == "stub-large",
          json.dumps(spend)[:200])
    J.say("every other row of the turn is the utility model's own, at nothing",
          all(r.get("provider") == "ollama-local" and _free(r) for r in others), json.dumps(others)[:200])
    J.say("the ledger names the provider turn's one chat row a chat call, not overhead",
          len(mine) == 1 and not mine[0].get("overhead") and mine[0].get("purpose") in (None, "", "answer"), json.dumps(mine)[:200])
    return trace_id


def assert_a_message_sent_while_a_turn_runs_is_taken_by_that_run(bearer: str) -> None:
    """A message sent while a held turn runs is answered `steered`, confirmed as the owner's, and taken by that one run."""
    session_id = J.a_session(bearer, "a message sent mid-run")
    if session_id is None:
        return
    routed, first = threading.Event(), {}

    def first_turn() -> None:
        first.update(J.a_turn(bearer, session_id, {"content": "say hello", "model": "custom/stub-large"},
                              on_frame=lambda name, _payload: routed.set() if name == "routed" else None))

    J.stub_says("/_hold", {"hold": True})
    worker = threading.Thread(target=first_turn, daemon=True)
    worker.start()
    if not routed.wait(90):
        J.stub_says("/_release", {})
        J.say("the first turn was running before the message was sent", False, str(first.get("names"))[:200])
        return
    second = J.a_turn(bearer, session_id, {"content": "actually, say goodbye", "model": "custom/stub-large"}, timeout=60)
    J.stub_says("/_release", {})
    worker.join(240)
    steered = J.frame_of(second, "steered")
    J.say("a message sent while the turn ran is answered `steered`, and no run was started for it",
          second["names"][:1] == ["steered"] and "accepted" not in second["names"] and steered.get("message_id") is not None,
          str(second["names"])[:200] + (second["failed"] or ""))
    J.say("the sentinel confirmed the steered words as the owner's", steered.get("trusted") is True, json.dumps(steered)[:200])
    J.say("the held run's own stream said the door took it, and then that the loop read it",
          {"steered", "steer_taken", "done"} <= set(first.get("names") or []), str(first.get("names"))[-8:])
    rows = C._asked(C.DB + f"session = {json.dumps(session_id)}\n"
        "runs = conn.execute('SELECT COUNT(*) FROM runs WHERE conversation_id = ?', (session,)).fetchone()[0]\n"
        "taken = conn.execute('SELECT COUNT(*) FROM run_inbox WHERE session_id = ? AND taken_ms IS NOT NULL', (session,)).fetchone()[0]\n"
        "print(json.dumps({'runs': runs, 'taken': taken}))", {})
    J.say("the conversation had one run, and the message was taken from its inbox",
          rows.get("runs") == 1 and rows.get("taken") == 1, json.dumps(rows))


def assert_the_agent_cannot_write_the_ledger_anchor() -> None:
    """The anchor volume is mounted on the console alone. The image seeds an empty `/anchor` in every container, so absence is
    measured as "not a mount point", never "no such path". Runs after a turn has folded the ledger, so the console's copy has a head."""
    said = J.in_agent("import os,json; print(json.dumps({'mount': os.path.ismount('/anchor'), "
                      "'writable': os.access('/anchor', os.W_OK), 'file': os.path.exists('/anchor/anchor.json')}))")
    there = J.last_json(said) or {}
    J.say("the agent has no /anchor mount, cannot write the path, and finds no anchor file — the image's empty directory is all it sees",
          there.get("mount") is False and there.get("writable") is False and there.get("file") is False, said.strip())
    cat = J.compose("exec", "-T", "console", "cat", "/anchor/anchor.json", check=False, timeout=30)
    try:
        written = json.loads(cat.stdout or "{}")
    except json.JSONDecodeError:
        written = {}
    heads = [entry.get("head_hash") for entry in written.values() if isinstance(entry, dict) and entry.get("head_hash")]
    J.say("and the console's own copy of the anchor carries a real head after the turn",
          bool(heads), str(written)[:200] or (cat.stderr or "")[:200])


def assert_the_idle_flush_is_held_off() -> None:
    """The first wall of the main lane: `_hold_the_idle_flush`, and its read-back."""
    held = C._hold_the_idle_flush()
    J.say("the stack's idle flush is held off: no conversation can be idle for the lookback and newer than it, so the flush never asks the model about the journey's own sessions",
          bool(held.get("held")) and held.get("reads_back_as") == held.get("held") and held["held"] == int(held.get("lookback_hours") or 0) * 60,
          json.dumps(held)[:200])


def _flat(tree: list) -> list[dict]:
    out = []
    for node in tree or []:
        out.append(node)
        out.extend(_flat(node.get("children") or []))
    return out


def _tool_rows(bearer: str, turn: dict, tool: str) -> tuple[int, str, list[dict]]:
    """(HTTP code, trace, the run tree's rows for `tool`) of a finished turn."""
    trace = str(J.frame_of(turn, "accepted").get("trace_id") or J.frame_of(turn, "done").get("trace_id") or "")
    code, said = J.get(J._door(f"/runs/{trace}"), bearer=bearer, timeout=20) if trace else (0, "")
    rows = _flat((J.last_json(said) or {}).get("tree") or [])
    return code, trace, [r for r in rows if r.get("kind") == "tool_call" and r.get("tool") == tool]


def assert_a_tool_row_on_the_record_carries_the_arguments_it_ran_with(bearer: str) -> None:
    """Wall 7 (C7): a tool row keeps the arguments it ran with, a bearer among them redacted, and a note's text as {len, sha256}."""
    fetch_url = "http://stub:9000/_seen"
    session_id = J.a_session(bearer, "a tool row carries the arguments it ran with")
    if session_id is None:
        J.say("wall 7: a conversation exists to hold the turn", False, "no session")
        return
    turn = J.a_turn(bearer, session_id, {"content": f"fetch-url: {fetch_url}", "model": "custom/stub-large"})
    if turn["failed"]:
        J.say("wall 7: (a) the fetch turn completes", False, turn["failed"])
        return
    live_fetch = next((p for n, p in turn["frames"] if n == "span" and isinstance(p, dict)
                       and p.get("kind") == "tool_call" and p.get("tool") == "web_fetch"), {})
    code, _trace, fetched = _tool_rows(bearer, turn, "web_fetch")
    J.say("(a) a web_fetch tool row exists whether or not the fetch was performed, and its input.url is the url the stub sent",
          bool(fetched) and (fetched[0].get("input") or {}).get("url") == fetch_url, f"HTTP {code}: {json.dumps(fetched)[:200]}")
    J.say("(a) the live span frame carried the same url",
          (live_fetch.get("input") or {}).get("url") == fetch_url, json.dumps(live_fetch)[:200])
    # (b) `LEAK_TOKEN`, planted in the room's environment and never a real credential, echoed by a bash call.
    session_id = J.a_session(bearer, "a bearer echoed by a shell command")
    turn = J.a_turn(bearer, session_id, {"content": f"shell: {J.C7_COMMAND}", "model": "custom/stub-large"})
    if turn["failed"]:
        J.say("wall 7: (b) the shell turn completes", False, turn["failed"])
    else:
        _code, trace, ran = _tool_rows(bearer, turn, "bash")
        kept_input = json.dumps(ran[0].get("input")) if ran else ""
        kept_summary = str(ran[0].get("input_summary") or "") if ran else ""
        # The call's arguments here; its output (`says`) is rt-35's, checked by the next wall.
        J.say("(b) a bearer the room holds is absent from the tool row's own arguments",
              bool(ran) and J.LEAK_TOKEN not in kept_input and J.LEAK_TOKEN not in kept_summary,
              f"input={kept_input[:160]} input_summary={kept_summary[:160]!r}")
        J.say("(b) and the record shows a value was redacted, not merely missing",
              "[redacted]" in kept_input and "[redacted]" in kept_summary, f"input={kept_input[:160]} input_summary={kept_summary[:160]!r}")
        assert_a_tool_output_is_masked_on_the_record(str(ran[0].get("says") or "") if ran else "", trace)
    # (c) A note's text, kept as {len, sha256}; the word is this wall's alone.
    word = "CODEWORD-CELLARGS"
    full_text = f"{word} is the word the journey left here"
    session_id = J.a_session(bearer, "a note's own text is not kept twice")
    turn = J.a_turn(bearer, session_id, {"content": f"memo: {word}", "model": "custom/stub-large"})
    if turn["failed"]:
        J.say("wall 7: (c) the memo turn completes", False, turn["failed"])
        return
    _code, _trace, wrote = _tool_rows(bearer, turn, "memory_write")
    kept_text = (wrote[0].get("input") or {}).get("text") if wrote else None
    J.say("(c) a memory_write row stores {len, sha256} in place of the text",
          bool(wrote) and isinstance(kept_text, dict) and kept_text.get("len") == len(full_text)
          and kept_text.get("sha256") == hashlib.sha256(full_text.encode()).hexdigest(), json.dumps(kept_text))


def assert_a_tool_output_is_masked_on_the_record(says: str, trace: str) -> None:
    """rt-35: a bearer a tool printed is masked in `tool_outputs` and in what `recall_output` hands back. `C7_COMMAND`'s marker
    and the bearer's real length beside the mask prove the real bearer reached the shell, so the absence is a mask."""
    masked_line = f"{J.OUTPUT_MARKER} {J.PLACEHOLDER} {len(J.LEAK_TOKEN)}"
    J.say("(b) sanity: the command really ran and held the real bearer — the run tree's account of "
          "the tool's OUTPUT keeps the marker and the bearer's real length, with the bearer masked in place",
          masked_line in says and J.LEAK_TOKEN not in says, says[:160])
    seen = C._asked(C.DB + f"from core.compaction.adapters import outputs as recall\ntrace = {json.dumps(trace)}\n"
        "outs = [r['output'] for r in conn.execute('SELECT output FROM tool_outputs WHERE trace_id = ?', (trace,))]\n"
        "call = conn.execute(\"SELECT span_id, ns FROM events WHERE trace_id = ? AND kind = 'tool_call' AND tool = 'bash'\","
        " (trace,)).fetchone()\n"
        "told = recall.handle(conn, trace_id=trace, ns=call['ns'], conversation='', arguments={'ref': call['span_id']}) if call else ''\n"
        "print(json.dumps({'outputs': outs, 'recalled': told}))", {})
    outputs = [str(o) for o in seen.get("outputs") or []]
    recalled = str(seen.get("recalled") or "")
    J.say("(b) rt-35: the bearer the tool printed is in no `tool_outputs` row of the run, and the row that holds the command's output carries the marker and the mask",
          bool(outputs) and not any(J.LEAK_TOKEN in o for o in outputs) and any(masked_line in o for o in outputs),
          json.dumps(outputs)[:200])
    J.say("(b) rt-35: `recall_output`, the model's way back to a masked output, returns the marker and the mask and not the bearer",
          masked_line in recalled and J.LEAK_TOKEN not in recalled, recalled[:160])
