# core.runs

What a run is: its rows on disk, its states, and the stop it can be asked to honour. Does
not start a run or touch the bus — that is `core.loop`'s job, one layer up.

- `cancel.py` — stopping a run: one verb for every state it can still be stopped in
- `ack.py` — a failed operation the owner dismissed: the one writer of `operations.acked_ms`, behind `POST /operations/{id}/ack`
- `record.py` — the tool-call sink: `ToolResult`, redaction, trace summaries
- `states.py` — the run-state vocabulary a filter chip or badge actually uses
- `inflight.py` — what a conversation is doing right now
- `replay_rows.py` — one checkpoint, read back
- `offered.py` — the plugin tools a turn was offered, stored on its run row by the loop and read by `GET /tools?trace=`
- `subagent_rows.py` — the parent link, read: whether a run is a subagent, and whose
- `toolrefused.py` — what a refused tool call is (`allowed = 0`, never a wait) and the reason its row gives, one rule for the chat's "Refused" row and Activity's Refused reading
- `replycheck.py` — a finished reply measured by rules, with no model: words, how it opens, an offer at its end, question marks
- `markup.py` — what a model wrote that is not its answer (stray tags, steps written out as text), taken out in one place for the loop, a stored row and the chat list

**Tests:** `tests/loop/test_cancel.py`, `tests/scheduler/test_daemon.py`,
`tests/loop/test_conversation_thread.py`.

**Longer narrative:** none dedicated.
