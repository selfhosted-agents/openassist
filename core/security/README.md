# core.security

Shared by three services — in `docs/security.md`'s three zones, it runs trusted in the
console (`console`) and the vault (`vault`, `hostd/server.py`'s own imports of
`gateway_client`, `turn` and `vault`, and `hostd/routes/*`), and in the agent (`agent`), where
it is the mind's own side of the same seams: authorization-adjacent modules and the audit
trail — admission, approvals, identity, vault. Does not own what a tool DOES once admitted —
`core.agent.toolbox` runs it.

- `admission.py` — the provider admission gate: what OKs a metered call, what refuses one
- `decision_mac.py` — a tap the agent cannot write
- `card_for_call.py` — the console's check that an approval row is the owner's card for this run, call, tool and arguments, and not yet spent (`POST /courier/memory`)
- `privatemarks.py` — the file of keyed hashes of the owner's private text the sentinel checks outbound strings against (`contracts/private-marks.md`); built by `core/jobs/marks.py`
- `approval_decide.py` / `approval_queue.py` / `approval_card.py` / `approvals.py` — the
  approvals store, its queue, its card, and recording a human's decision
- `vault.py` — OpenAssist's own credential custody
- `vault_audit.py` — the vault's own custody trail: one durable, chained line per access
- `hoststore.py` / `api_token.py` — per-install provider endpoints and this instance's bearer
- `audit.py` — folding the append-only gateway log into SQLite
- `audit_read.py` — one day of the decision log, read only after the sentinel allows the job principal whose row lists it
- `vault_anchor.py` — the vault custody trail's length and head, filed beside the ledger's anchor on every fold
- `ledger_anchor.py` — the gateway ledger's external anchor, on a volume the agent cannot
  reach; a detected rewrite or an unreadable anchor stays reported until `make reset`
- `critic.py` — the critic pass at the approval chokepoint
- `rails.py` — the machine's rails, read from the Go gateway's own policy file
- `gateway_client.py` — asking the gateway from inside our own loop
- `gateway_execute.py` — `execute()`: the gateway deciding and performing a call in one round trip
- `exec_outcome.py` — reporting a runner reply to the gateway's own ledger, the other half of an exec ticket
- `capability.py` — the current turn's bearer, carried by contextvar rather than env
- `turn.py` — minting, ending and checking a turn's capability at the gateway
- `metered.py` — the one path a model call goes through when it is not a run's own turn
- `bind.py` — which address a process may bind
- `roomticket.py` — asking the sentinel for the ticket that starts a plugin's room, on the digest of the room derived from the plugin's files in the store
- `previews.py` — how a held call is shown, and only that
- `supersede.py` — a card the run has moved past
- `rulewords.py` — the sentence a person reads instead of a rule id
- `account.py` — the console's side of the owner's account
- `hooks.py` — a registration hook for a subagent's cleanup on approval

**Tests:** `tests/security/test_admission.py`, `tests/security/test_vault.py`, and the `test_approval_*.py`
family (the package with the widest test surface in the suite).

**Longer narrative:** `docs/specs/3-gateway.md`
