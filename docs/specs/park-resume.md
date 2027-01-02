# Park and resume

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

**Contracts:** none of its own.

A scheduled task that reaches a call needing the owner's yes does not stop: the sentinel writes the exact call to a file the agent cannot touch, tells the run "parked, carry on without it", and the run finishes. In the morning a card shows that call. Allow once runs that one call, with no model; Don't allow closes the card. Nothing is resumed, so no checkpoint has to be trusted.

```
 night: task run -> sentinel need_approval          morning: owner taps Allow on Today
   writes /audit/parked/<id>.json (truth)              console: row == park file?
   audit line -> approvals row (display)               /turns/begin {park}: capability for one digest
   model told "parked"; run ends ok                    decide() -> /perform -> /authorize -> room
                                                       /parks/settle: revoke; was it spent?
```

## What is stored where

| what | where | writer | the agent can | trusted for |
|---|---|---|---|---|
| the parked call (task, trace, span, tool, arguments, ns, cwd, digest, rule, reason, preview tag, sources, times) | `/audit/parked/<id>.json` | sentinel | nothing (no mount) | the truth |
| a spent tap | `/audit/parked/<id>.spent`, synced | sentinel | nothing | single use |
| approval row and preview | state db | console ingest | read, write | display; its tag binds it |
| run, job row, events, checkpoints | state db | agent, console | read, write | nothing |

The console mounts `/audit` read-only; the agent has no mount (`tests/deploy/test_compose.py`). A file that cannot be read whole opens nothing (`core/util/parkfiles.py`).

## What can park

Only a plugin tool's pause from a task principal (`task:` prefix on the capability, never a request field), at depth 0, whose card can show the call (`parkable`, `withParked` in `gateway/internal/policy/parks.go`). Everything else is a plain refusal. A private-data pause never parks; a call under a perform capability never parks. `ask.unattended` is `park` (default) or `deny` (`core/settings/store.py`).

Bounds: a park lives 72 hours (`ParkLifetime`); at most 10 open per run, 10 per task, 30 in all (`MaxParksPerRun`, `MaxParksPerTask`, `MaxParksOpen`). Past a bound, or the same digest already open, the call is refused with a sentence and counted on Today (`park-refused`). An unwritable park file refuses the call. Arguments over 64 KiB are not kept: the card can be denied, not run.

## One tap, one call

1. **Tag.** `decide()` signs approval id, trace, span, tool, decided-at and digest, after the route checks the row equals the park file.
2. **Capability.** `/turns/begin {park:<id>}` takes trace, task and digest from the file and mints `Kind: perform`, `Only: <digest>` for 120 s (`mintPerform`). `refuseOutsidePerform` allows only the room start of that tool's plugin and the one call with that digest. The capability is refused at `/turns/child` and `/turns/answer`, and `/turns/check` answers `ok: false`: the tap reaches no model.
3. **Tap.** `acceptTap` on any `task-leg:` trace needs an open, unspent park matching trace, span and digest, so the standing bearer cannot skip it. A tap older than `approval_max_age_secs` is refused.

**Single use is keyed on the park**, not the approval id the agent can steer: `spendPark` writes `<id>.spent` exclusively and synced. No edit and no bulk decide on a parked card.

**Mint before decide.** `mintPerform` answers 409 while the trace holds a live capability or the task's terms are gone; a refused mint decides nothing. `/turns/begin` refuses a `task-leg:<id>` trace named without `task` or `park`.

**Settle before saying.** `POST /parks/settle {id, approval_id}` revokes the capability with no grace, voids the tap, and answers whether the park is spent; only then does the console speak (`conclude` in `core/security/parks.py`).

## The card follows the file

`parks.sync` runs at each ingest: an open park with no pending row gets one; a drifted row is repaired from the file; `_MOOT` and `expire_stale` spare rows matching an open park. *Row equals file* covers action, tool, rule, why, ns, cwd, digest, trace, span, arguments and preview tag (`differences`). A park closes only from the decide route, the owner's stop (`core/api/v1/runs.py`), task removal or switch-off (`core/api/v1/owner.py`) and expiry, never from `core/runs/cancel.py`.

## What the card says

The sentinel's reason plus `sources`, what the run read: the taint list, a run-long list (at most 20 names, `park_sources.go`) and the session's posture flags, which survive a restart. Empty sources never proves a clean run. Buttons: Allow once, Don't allow, Details; the decide route refuses `run`, `mark` and `always` on a park. After Allow the card reads "Allowed; the agent reported: ..." (or "Allowed, but it failed: ..."); an unspent tap reads "Did not run" and the card returns.

## The private-data card

A private-data card carries From, To and What leaves (class, source, would, masked; never the value), the labels of what the session read, and the host, under the `preview-v3` tag, stored in `approval_previews.private` (migration 135), so a rewritten column fails `card_view` and the card can only be denied. A parked pause draws none of it (`gateway/internal/policy/private_card.go`, `frontend/src/kernel/shell/PrivateBlocks.tsx`).

## Footprint and restore

At most 30 open files of about 64 KiB; the result is one `tool_call` event, cut to 4 KB. `deploy/restore.sh` empties `/audit/parked/` with the stack down and leaves `policy/job-ledger.json` out, so no park and no spent press comes back.

## How each attack ends

Assuming code execution in the agent: a forged card or park has no file (`card_view` fails, `acceptTap` refuses); a rewritten row differs from the file (Allow once refused, Don't allow works); a deleted card is re-filed by `sync`; a spent approval id does not matter (single use is on the park); `always`, `run`, `mark` are refused and `Only` confines the capability; a read, model or child under it is refused; `/parks/settle` revokes before the card speaks; the card claims only "the agent reported"; a tool set Off is caught by `rulePluginPosture` at park time and at the tap. Accepted residual: a page's action laundered through a rushed tap (the card names what the run read, one tap per call).

Failures: a console that dies after `decide` asks `/parks/settle` at `sync` (spent closes, unspent re-files; nothing re-runs at boot); an agent down at the tap leaves it unspent; a room failure after the spend shows what the room said; `/audit` unreadable shows no cards and runs nothing.

Not done: the model never sees a tapped result; a parked write carrying private data shows raw; a compromised agent can fill its task's 10 slots; the card shows a stale call's age.

## Where the code lives, and the tests

Sentinel: `gateway/internal/policy/parks.go`, `park_sources.go`, `approvals.go`; `gateway/internal/server/parks.go`, `jobs.go`, `turns.go`; `gateway/internal/capability/grant.go`. Agent: `core/agent/dispatch.py`, `core/cell/api.py`, `core/tools/tapped.py`. Console: `core/security/parks.py`, `core/util/parkfiles.py`, `core/views/reads/parked.py`, `core/api/v1/approvals.py`. UI: `frontend/src/kernel/ui/MorningCard.tsx`. Tests: `parks_test.go` beside each sentinel file; `tests/security/test_parks.py`, `tests/agent/test_parked_call.py`, `tests/tools/test_tapped.py`, `tests/deploy/test_restore_parks.py`.
