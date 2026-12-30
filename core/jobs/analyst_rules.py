"""The analyst's Phase A rules: rows in, findings out, no model and no write.

Each rule is a function of `Day` and names the rows it read: `evidence` is row ids
(`decisions:20261016:42`, `job_runs:17`), or `schedule:<job>` for a job that left no row; a finding with
none is never made. Tiers and order (critical, warning, note) are `docs/specs/analyst.md`, section 1.

No text a caller chose reaches a finding whole: findings are shown and sent to a phone, so `_safe` keeps a
plain identifier and counts anything else as `other`, as `security_reader` does.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from core.jobs.analyst_config import Knobs
from core.tools import outputfilter

__all__ = ["Day", "Finding", "RULES", "PAGE_PRIORITY", "known_principals", "apply"]

_IDENT = re.compile(r"[A-Za-z0-9_.:@/-]{1,96}")
#: Vault actors that are not a hop in the policy's `services.vault` table: hostd's loopback (`vault`), core's
#: store, and a shell (`cli:<user>`). The hops come from the policy, so an ungranted caller is found.
VAULT_ACTORS = ("vault", "hostd", "core", "owner")
_BREAK_AT = re.compile(r"[A-Za-z0-9_.@/-]{1,96}:\d+")
#: The ntfy priority a critical earns: 5 for each rule here, 4 for a future rule not listed.
PAGE_PRIORITY = {"chain-break": 5, "unknown-principal": 5, "vault-actor": 5}


def _safe(value: object) -> str:
    """The identifier, or `other` when it is not one or carries a one-time code or a long secret.

    A note's file name is its subject's slug, read as its words. Note names end in a token-shaped message
    id, so a link word in one proves nothing."""
    if not (isinstance(value, str) and _IDENT.fullmatch(value)):
        return "other"
    return "other" if outputfilter.strip_secrets(re.sub(r"[^A-Za-z0-9]+", " ", value))[1] else value


@dataclass
class Finding:
    rule: str
    what: str
    evidence: list[str]
    tier: str
    suggested_action: str
    source: str = "A"


@dataclass
class Day:
    """Everything one run read. Rows carry their own evidence id as `id`."""
    now_ms: int
    since_ms: int
    knobs: Knobs
    policy: dict
    decisions: list[dict] = field(default_factory=list)
    vault: list[dict] = field(default_factory=list)
    vault_break: int | None = None
    vault_present: bool = False
    audit_breaks: list[str] = field(default_factory=list)
    events: dict = field(default_factory=dict)
    job_runs: list[dict] = field(default_factory=list)
    approvals: list[dict] = field(default_factory=list)
    jobs: dict = field(default_factory=dict)       # schedule job name -> {"grace_min", "connector", "live"}
    sync: dict = field(default_factory=dict)       # job name -> {"first", "last_ok", "id"}: its job_runs history
    truncated: dict = field(default_factory=dict)  # log -> (kept, total)


def known_principals(policy: dict) -> tuple[set[str], set[str]]:
    """`(exact, job names)`: the `svc:` principals the hop table can name and the jobs the policy mints."""
    callers = {"trusted"}
    for table in (policy.get("services") or {}).values():
        if isinstance(table, dict):
            callers |= {str(c) for c in table}
    callers |= {str(s) for s in (policy.get("services") or {})}
    return {f"svc:{c}" for c in callers}, set((policy.get("jobs") or {}))


def vault_hops(policy: dict) -> set[str]:
    """The hop callers the policy lets reach hostd: the `services.vault` table's names."""
    table = (policy.get("services") or {}).get("vault") or {}
    return {str(n) for n in (*VAULT_ACTORS, *table)}


def _break_id(text: str) -> str:
    """`file:line` of a break, which names the row; a break with no line (an unreadable file, an anchor) is
    named by a digest of its text, so two different breaks never share an id."""
    found = _BREAK_AT.match(text)
    return found.group(0) if found else "text-" + hashlib.sha1(text.encode()).hexdigest()[:10]


def _ids(rows: list[dict]) -> list[str]:
    return [r["id"] for r in rows]


def _chain_break(day: Day) -> list[Finding]:
    out = []
    if day.audit_breaks:
        out.append(Finding(
            "chain-break", f"The audit chain does not verify: {len(day.audit_breaks)} break(s).",
            sorted({f"audit-chain:{_break_id(b)}" for b in day.audit_breaks}), "critical",
            "Do not trust today's decisions yet: read the named break against the anchor, and restore the "
            "decision log from backup if a line was edited."))
    if day.vault_break is not None:
        out.append(Finding(
            "chain-break", f"The vault custody chain breaks at line {day.vault_break}.",
            [f"vault-chain:line:{day.vault_break}"], "critical",
            "Read the vault trail from that line, and rotate any secret read after it."))
    return out


#: The principal the sentinel mints for a task the owner wrote (`gateway/internal/policy/taskterms.go`, `TaskPrincipalPrefix`), from the terms the owner agreed on a card.
TASK_PRINCIPAL = "task:"


def _unknown_principal(day: Day) -> list[Finding]:
    exact, jobs = known_principals(day.policy)
    ran = {str(r.get("job")) for r in day.job_runs}      # a task deleted since still ran in this window, and its decisions are the owner's
    by: dict[str, list[dict]] = defaultdict(list)
    for row in day.decisions:
        who = row.get("principal") or ""
        if not who:
            continue    # the sentinel's own rows (edge crossings) name no principal: not an identity
        name = who[4:] if who.startswith("job:") else None
        if who in exact or (name is not None and (name in jobs or name in day.jobs)):   # authored tasks: schedule, not policy
            continue
        # An owner-written task runs as `task:<name>`, known when the schedule holds it or it ran in the
        # window. The sentinel mints that only from agreed terms, so an unknown `task:` name is found.
        task = who[len(TASK_PRINCIPAL):] if who.startswith(TASK_PRINCIPAL) else None
        if task is not None and (task in day.jobs or task in ran):
            continue
        by[_safe(who)].append(row)
    return [Finding(
        "unknown-principal", f"{len(rows)} decision(s) were made for a principal no policy or schedule names: {who}.",
        _ids(rows), "critical",
        "Find what presented that identity and revoke its capability; nothing in the policy minted it.")
        for who, rows in sorted(by.items())]


def _vault_actor(day: Day) -> list[Finding]:
    hops = vault_hops(day.policy)
    by: dict[str, list[dict]] = defaultdict(list)
    for row in day.vault:
        actor = str(row.get("actor") or "")
        if row.get("action") != "get" or row.get("outcome") != "ok":
            continue
        if actor.split("/")[0] in hops or actor.startswith("cli:"):
            continue
        by[_safe(actor)].append(row)
    return [Finding(
        "vault-actor", f"A vault entry was read by {actor}, not a hop the policy grants, nor you "
        f"({len(rows)} read(s)).", _ids(rows), "critical",
        "Rotate what it read, and find why that actor held a route to the vault.")
        for actor, rows in sorted(by.items())]


def _outside_window(day: Day) -> list[Finding]:
    late = []
    for row in day.job_runs:
        job = day.jobs.get(row["job"])
        # A skipped row is the scheduler doing what the warning asks (`queue.record_skip` stamps `started_ts` with
        # the moment it wrote the note), so it is never a run that started late.
        if (job and not row.get("tapped") and row.get("started_ts") and row.get("status") != "skipped"
                and row["started_ts"] - row["scheduled_for"] > job["grace_min"] * 60_000):
            late.append(row)
    return [Finding("job-outside-window", f"{len(late)} job run(s) started past their catch-up window: "
                    f"{', '.join(sorted({_safe(r['job']) for r in late}))}.", _ids(late), "warning",
                    "Check the machine slept or the clock stalled; the scheduler should have skipped it.")
            ] if late else []


def _repeated_denials(day: Day) -> list[Finding]:
    by: dict[str, list[dict]] = defaultdict(list)
    for row in day.decisions:
        if row.get("decision") == "deny" and row.get("trace_id"):
            by[row["trace_id"]].append(row)
    return [Finding("repeated-denials", f"{len(rows)} refusals in one lineage, by {_rules_of(rows)}.",
                    _ids(rows), "warning", "None if the hold worked; a repeat is something asking for what it may not.")
            for _, rows in sorted(by.items()) if len(rows) > 1]


def _rules_of(rows: list[dict]) -> str:
    return ", ".join(sorted({_safe(r.get("rule")) for r in rows}))


def _silent_connector(day: Day) -> list[Finding]:
    out = []
    cutoff = day.now_ms - day.knobs.silent_days * 86_400_000
    for name, job in sorted(day.jobs.items()):
        seen = day.sync.get(name)
        if not job["connector"]:
            continue
        if not seen:    # no job_runs row ever: the job is the evidence, and only one the scheduler would run
            if job["live"]:
                    out.append(Finding("connector-silent", f"The {_safe(job['connector'])} connector has never synced.",
                                   [f"schedule:{_safe(name)}"], "warning", "Press sync; if it fails, reconnect."))
        elif (seen["last_ok"] or seen["first"]) < cutoff:
            out.append(Finding(
                "connector-silent", f"The {_safe(job['connector'])} connector has synced nothing for "
                f"{day.knobs.silent_days} days or more.", [f"job_runs:{seen['id']}"], "warning",
                "Press sync; if it fails, reconnect."))
    return out


def _critic_overridden(day: Day) -> list[Finding]:
    rows = [r for r in day.approvals if r.get("critic_verdict") == "challenge" and r.get("decision") == "approved"]
    return [Finding("critic-overridden", f"The critic challenged {len(rows)} action(s) and you allowed them.",
                    _ids(rows), "warning", "None; the hold worked and you decided.")] if rows else []


def _notes(day: Day, found: list[Finding]) -> list[Finding]:
    out = []
    if not any(f.tier == "critical" for f in found):
        out.append(Finding("all-clear", "No chain break, no unknown principal, no unexpected vault reader.",
                           ["audit-chain:intact", "vault-chain:intact" if day.vault_present else "vault-chain:absent"],
                           "note", "None."))
    if day.decisions:
        count = Counter(r.get("decision") for r in day.decisions)
        out.append(Finding("day-summary", f"{len(day.decisions)} decisions read: {count['allow']} allowed, "
                           f"{count['deny']} refused, {count['need_approval']} held for approval.",
                           [day.decisions[0]["id"], day.decisions[-1]["id"]], "note", "None."))
    spent = day.events
    if spent.get("calls"):
        out.append(Finding("calls-summary", f"{spent['calls']} model and tool calls, {spent['refused']} refused.",
                           [f"events:{spent['first']}-{spent['last']}"], "note", "None."))
    ran = Counter(r["status"] for r in day.job_runs)
    if ran:
        out.append(Finding("jobs-ran", "Jobs ran: " + ", ".join(f"{n} {_safe(s)}" for s, n in sorted(ran.items())) + ".",
                           _ids(day.job_runs), "note", "None."))
    for log, (kept, total) in sorted(day.truncated.items()):
        out.append(Finding("digest-truncated", f"Read the newest {kept} of {total} {_safe(log)} rows in the window "
                           "(analyst.digest_rows_max).", [f"{_safe(log)}:newest-{kept}"], "note",
                           "Raise analyst.digest_rows_max in config/policy.json if the older rows matter."))
    return out


#: The rules, in the table's order. Each is `Day -> list[Finding]`.
RULES = (_chain_break, _unknown_principal, _vault_actor, _outside_window, _repeated_denials,
         _silent_connector, _critic_overridden)


def apply(day: Day, rules: tuple = RULES) -> list[Finding]:
    """Every finding of every rule over `day`, critical first. `rules` is a seam: the controls run drops one."""
    found = [f for rule in rules for f in rule(day) if f.evidence]
    found += _notes(day, found)
    order = {"critical": 0, "warning": 1, "note": 2}
    return sorted(found, key=lambda f: order[f.tier])
