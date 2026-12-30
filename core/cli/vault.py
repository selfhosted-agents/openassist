"""`openassist vault`: what this machine is holding, and the trail of what touched it.

It answers what is held (mounts, paths, written when, version, revoked), where custody sits
(backend, store path, key file or passphrase) and what touched it (the trail, newest last).

It cannot print a secret, structurally: every line comes from `vault.mounts()` and `status()`,
neither of which reaches a value (`tests/security/test_vault.py`). No `--show` or `--reveal`.
It never names the connector mount (`tests/repo/test_connector_custody.py`): mount names arrive
as data, directory names off the store.
"""

from __future__ import annotations

import argparse
import os
import sys

from core import runtime
from core.security import vault as vault_mod

__all__ = ["_cmd_vault"]


def _custody_line() -> str:
    """Which store, and how the key is held. Two facts, no value."""
    if os.environ.get("OPENASSIST_VAULT_PASSPHRASE"):
        return ("  custody          this product's own encrypted store, key DERIVED from "
                "OPENASSIST_VAULT_PASSPHRASE\n"
                "                   no key file on disk — a copy of ./data opens nothing, and "
                "every process needs the variable")
    key = vault_mod.key_path()
    where = f"{key} (0600)" if key.exists() else f"{key} — not created yet"
    return ("  custody          this product's own encrypted store, AES-256-GCM\n"
            f"  master key       {where}\n"
            "                   protects the store travelling without its key; NOT a defence "
            "against a process running as you")


def _audit(args: argparse.Namespace) -> int:
    limit = getattr(args, "limit", None)
    limit = 50 if limit is None else int(limit)
    if limit < 1:
        # A usage error: "nothing recorded yet" over a trail that has rows would be a false all-clear.
        print(f"  refused  --limit must be at least 1, got {limit}", file=sys.stderr)
        return 2
    trail = vault_mod.audit_trail(limit=limit)
    if not trail:
        print(f"  nothing recorded yet ({vault_mod.audit_path()})")
        return 0
    # `audit_trail` rides the first break along as one more row rather than a second
    # return value, so it is pulled out here before the rows are printed as a table.
    broken_at = next((row["break_at"] for row in trail if "break_at" in row), None)
    rows = [row for row in trail if "break_at" not in row]
    print("  CREDENTIAL TRAIL   newest last")
    for row in rows:
        outcome = f"   {row['outcome']}" if row.get("outcome") else ""
        by = f"   by {row['actor']} ({row['grant']})" if row.get("actor") else (
            f"   by {row['by']}" if row.get("by") else "")
        print(f"  {row.get('ts', ''):<21} {row.get('action', ''):<8} "
              f"{row.get('mount', '')}/{row.get('path', '')}{outcome}{by}")
    if broken_at is not None:
        print(f"\n  CHAIN BROKEN at line {broken_at} — a line was edited or removed after "
              f"it was written")
    head = vault_mod.trail_head()
    print(f"\n  {head['lines']} rows, head {head['head'][:12]}: the console anchors this on every fold, "
          f"and a cut tail is reported there (this volume cannot see the anchor)")
    print(f"  {vault_mod.audit_path()}")
    return 0


def _revoke(args: argparse.Namespace) -> int:
    target = list(getattr(args, "target", ()) or ())
    if len(target) != 2:
        print("  usage: openassist vault revoke <mount> <name>", file=sys.stderr)
        print("  `openassist vault` prints both columns.", file=sys.stderr)
        return 2
    mount, path = target
    store = vault_mod.LocalEncryptedStore()
    before = store.status(mount, path)
    if not before.get("present"):
        # Not an error: the answer to "make sure this is gone" is the same either way, and a
        # non-zero exit would make an operator's second run look like a fault.
        print(f"  {mount}/{path} is not held here — nothing to revoke")
        return 0
    if not getattr(args, "yes", False):
        # Irreversible, so it pauses and shows what will stop working; a confirmation that does not
        # name its subject trains people to type yes.
        print(f"  about to revoke {mount}/{path}")
        print(f"  written {before.get('created_time', 'unknown')}, "
              f"version {before.get('version', '?')}")
        print("  whatever uses this credential stops working until it is reconnected.")
        print("  re-run with --yes if you mean it.")
        return 1
    store.delete(mount, path)
    print(f"  revoked {mount}/{path}. The record of it stays; the secret does not.")
    return 0


def _status(args: argparse.Namespace) -> int:
    # The store this process opened, first: the host's `~/.openassist/data/vault` and compose's
    # `/secrets/vault` are easy to mistake for one another.
    print(f"  store            {vault_mod.vault_root()}")
    if not runtime.in_container():
        print("  the compose stack's credentials are not here — they live on the `secrets` "
              "volume, mounted only in `vault`: "
              "`docker compose exec vault openassist vault`")
    print("  WHAT THIS MACHINE IS HOLDING")
    print(_custody_line())
    print()
    store = vault_mod.LocalEncryptedStore()
    held = [(mount, path) for mount in vault_mod.mounts() for path in store.list(mount)]
    if not held:
        print("  nothing stored yet.")
        print("  an account's credential arrives here the first time it is read.")
        return 0
    print(f"  {'mount':<24} {'name':<14} {'state':<9} {'version':<8} written")
    for mount, path in held:
        # `status`, never `get` — the whole table is metadata and there is no branch here
        # that could reach a value.
        meta = store.status(mount, path)
        state = "held" if meta.get("present") else "revoked"
        print(f"  {mount:<24} {path:<14} {state:<9} {str(meta.get('version', '?')):<8} "
              f"{meta.get('created_time', 'unknown')}")
    print("\n  openassist vault audit             what has touched them")
    print("  openassist vault revoke <mount> <name>   forget one, keeping the record")
    return 0


#: Verb to handler: a missing row is noticed, an unreachable `if` arm is not.
#: `core/cli/parser.py` spells the same keys as the parser's `choices`; change both together.
ACTIONS = {"status": _status, "audit": _audit, "revoke": _revoke}


def _cmd_vault(args: argparse.Namespace) -> int:
    """The store, from the command line, and only where the store is.

    Asks whether the store is here, not whether this is a container: elsewhere every command would
    truthfully report an empty store, while `credentials` (a container) is where `audit` and
    `revoke` must work.
    """
    if not vault_mod.mounted_here():
        print("  refused  the store is not mounted in this container. It lives in "
              "`credentials`, the only process that holds a credential.", file=sys.stderr)
        print("  From here: `openassist providers` lists what is held. To enrol, or to "
              "read the custody trail, run it in `credentials` — the enrol route is not "
              "one the room's bearer opens.", file=sys.stderr)
        return 2
    action = getattr(args, "action", None) or "status"
    # The terminal is the owner's own shell: every row this command leaves names that, as actor and grant.
    vault_mod.named(f"cli:vault {action}", f"cli:{os.environ.get('USER') or 'owner'}", "cli:owner-shell")
    try:
        return ACTIONS[action](args)
    except vault_mod.VaultAuditUnavailable as exc:
        # FAILS CLOSED HERE TOO: a command that cannot log its own read must not print one
        # either, and this is the one place every verb above funnels through.
        print(f"  refused  the custody log would not take a row: {exc}", file=sys.stderr)
        return 2
