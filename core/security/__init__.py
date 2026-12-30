"""Authorization-adjacent modules and the audit trail: admission, approvals, identity, vault.

`admission.py`/`decision_mac.py`/`approval_decide.py`/`approvals.py` are the gate a tool
call passes and the ticket it earns, and `card_for_call.py` is the console's check that a card is for the one call that presents it; `vault.py`/`hoststore.py`/`api_token.py` hold a
credential or a bearer; `parks.py` is the console's side of a call the sentinel parked for the owner's morning; `audit.py`/`ledger_anchor.py`/`vault_audit.py`/`approval_telemetry.py`
are the trail; `critic.py`, `rails.py`, `gateway_client.py`, `gateway_execute.py`, `bind.py`,
`exec_outcome.py`, `standing_grants.py` round out the rest. Does not own what a tool DOES once
admitted — `core.agent.toolbox` runs it. Import-free on purpose: consumers import the submodule
by full path.
"""

from __future__ import annotations

__all__ = [
    "account", "admission", "api_token", "approval_card", "approval_decide", "approval_kind", "approval_telemetry",
    "approvals", "audit", "audit_read", "bind", "capability", "card_for_call", "cardframe", "cardwake", "client_tokens", "critic", "criticgoal", "decision_mac", "exec_outcome",
    "gateway_client", "gateway_execute", "hooks", "hoststore", "jobledger", "keyproof", "ledger_anchor",
    "metered", "modehold", "modeverdict", "pagewords", "parks", "posture", "presence", "previews", "privatemarks", "provenance", "rails", "reviewer", "route_binding", "rulewords", "standing_grants", "supersede", "taskcard", "taskterms", "turn", "vault",
    "vault_anchor", "vault_audit", "roomticket", "signedout", "firstrun", "presenceacts", "approval_card",
]
