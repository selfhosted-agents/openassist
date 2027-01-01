# core.loop

The run pipeline: execution and its lifecycle. Does not run the agent's own turn
(`core.agent`), decide which model answers (`core.inference`) or hold a run's record
(`core.runs`) — it compiles, routes, retrieves, executes and ledgers around them.

- `run.py` — the run pipeline: compile, route, retrieve, execute, ledger
- `runbus.py` — detached runs: the work outlives the request that asked for it
- `frames.py` — what a client learns, as frames
- `executors.py` — the lane that runs a turn
- `relay.py` — the door's half of a turn that runs in the room; one leg per run at a time (`ResumeInFlight`)
- `replay.py` — durable execution by event-log replay
- `route_gate.py` — whether a decided cloud grant may resume a run
- `resume.py` — continuing a run paused for approval, killed by a cap, or crashed
- `hold.py` — where a run stops
- `outcome.py` — what a run is asked for and what it comes back with
- `progress.py` — long work stops being silent
- `presenter.py` — precise at the top, depth underneath, never a raw dump
- `nudge.py` / `nudge_receipt.py` — may we interrupt the owner, and whether the pointer landed
- `contextpin.py` — the context block a conversation pins so later turns are cache reads
- `resume_retry.py` — an approval that could not be carried on (the sentinel or the room was down) is tried again by itself, and again at the door's boot
- `reap.py` — closing a run whose process is gone
- `bootstrap.py` — wires the registration hooks lower layers declare
- `mode.py` — ask/plan/act: how much a turn may do before it asks
- `plan.py` — plan mode's first leg: the model writes the plan the card shows
- `toolflag.py` — the `tools` turn flag: `memory` is a chat turn on memory readers only, `without:<plugin>` a turn sent without one plugin's tools (the refusal's "Send without GitHub's tools", this turn only)
- `replyfigures.py` — keeps a finished reply's figures (`core/runs/replycheck.py`) as the run's `reply_check` checkpoint
- `opstatus.py` — the map from a run's decision to its operation row's status

**Tests:** `tests/agent/test_loop.py` plus most of the suite (`core.loop` is the pipeline nearly
every journey runs through).

**Longer narrative:** `docs/specs/4-loop.md`
