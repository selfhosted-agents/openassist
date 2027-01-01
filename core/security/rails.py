"""The machine's rails, read from the file the Go gateway reads: `config/policy.json`.

Two enforcement points that disagree are worse than one, so this reads the same file, merged with
the same runtime overlay, hashed the same way (`_sha_of`). Every rail is global, and a missing key
answers with the closed default.

The overlay (`policy-overlay.json` on the policy volume) may only carry `namespaces`, `ask` and
`skills`. The door writes `ask` (through `core/settings/store.py`) and asks the gateway to reload.
`skills` holds accepted skills pinned `<name>@sha256:<hex>` (`core/skills/grants.py`); it never
reaches the merged document, and an entry that is not an exact pin closes every overlay grant here
and refuses the overlay in the gateway (`readOverlay`).
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path

from core import datadir
from core.util import jsonstate
from core.util.fingerprint import sha256_hex

__all__ = ["policy_path", "overlay_path", "effective", "effective_sha256", "OVERLAY_KEYS",
           "ask_posture",
           "file_health", "SHELL_TOOLS",
           "global_allow", "egress_allowlist",
           "pause_irreversible", "card_missing", "granted_skills", "grants_skill", "accepted_skills", "accepts_skill",
           "OVERLAY_SKILL_PIN", "is_overlay_skill_pin", "overlay_lock", "overlay_lock_path", "forget",
           "PolicyKeyError", "required_positive_int"]


def policy_path() -> Path:
    """The shipped rails file: the named variable, else `config/policy.json` next to the
    code (`shipped_root()`), never relative to the working directory — the gateway refuses
    to start without it."""
    named = os.environ.get("OPENASSIST_POLICY_PATH")
    if named:
        return Path(named)
    return datadir.shipped_root() / "config" / "policy.json"


def overlay_path() -> Path:
    """The runtime overlay the gateway merges on top of the shipped file. It follows the
    data directory (the policy volume in compose), never the policy file: the file lives in
    the tracked `config/`, and the overlay must stay out of it."""
    explicit = os.environ.get("OPENASSIST_POLICY_OVERLAY")
    if explicit:
        return Path(explicit)
    # The policy volume, mounted read-only in the cell: a process that can write this file and
    # reload the guard could widen `extra_roots` to `/`. Unset, `policy_dir()` is `data_root()`.
    return datadir.policy_dir() / "policy-overlay.json"


#: The only keys the overlay may carry: a rail this program can rewrite at runtime is a suggestion.
#: `ask` moves no rail; the gateway loads it as a narrowing only (`gateway/internal/policy/ask.go`).
OVERLAY_KEYS: tuple[str, ...] = ("namespaces", "ask", "skills")

#: An overlay `skills` entry: an exact pin and nothing wider. No plain name, no `*`: the overlay can
#: only add the exact bytes the owner accepted. The gateway holds the same pattern (`overlaySkillPin`).
OVERLAY_SKILL_PIN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*@sha256:[0-9a-f]{64}\Z")
#: The longest skill name a pin may carry (the Agent Skills spec's, `registry.NAME_OK`).
OVERLAY_SKILL_NAME_MAX = 64


def is_overlay_skill_pin(entry: object) -> bool:
    """Is `entry` one exact overlay pin, `<name>@sha256:<hex>`, with a name of at most 64 characters?"""
    return (isinstance(entry, str) and OVERLAY_SKILL_PIN.match(entry) is not None
            and len(entry.partition("@")[0]) <= OVERLAY_SKILL_NAME_MAX)

#: Why a shipped file carrying `ask` is refused, as the gateway names it: the lever lives in the
#: overlay only (`Policy.Ask` is `json:"-"`), so the gateway will not load such a file.
BASE_ASK_REFUSED = ('the shipped policy file carries an "ask" block, which only the overlay '
                    'may set, so the gateway refuses to load it')


@lru_cache(maxsize=8)
def _carries_ask(base_raw: bytes) -> bool:
    try:
        document = json.loads(base_raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(document, dict) and "ask" in document


def _base_carries_ask() -> bool:
    return _carries_ask(_read_bytes(policy_path()))


@lru_cache(maxsize=8)
def _ask_block(overlay_raw: bytes) -> dict | None:
    """The overlay's `ask` block (`{}` for none), or None for an overlay that does not parse. Pure in the bytes, so cached on them; never changed by a caller."""
    try:
        over = json.loads(overlay_raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    block = over.get("ask") if isinstance(over, dict) else None
    return block if isinstance(block, dict) else {}


def ask_posture(family: str, default: str = "ask") -> str:
    """The owner's "what asks first" answer for one family, off the overlay the gateway reads.

    Never raises: an unreadable overlay answers `default`. A shipped file with its own `ask` block
    answers `deny` for every family (`BASE_ASK_REFUSED`): the gateway will not load it at all. A decision path, read on every call
    (a `stat` each, never a timer): an owner's `deny` takes effect on the next call (`core.util.jsonstate`).
    """
    if _base_carries_ask():
        return "deny"
    block = _ask_block(_read_bytes(overlay_path()))
    if block is None:
        return default
    got = block.get(family)
    return got if isinstance(got, str) and got else default


def _read_bytes(path: Path) -> bytes:
    """The file's bytes, `b""` when it is missing or unreadable. A `stat` unless the file moved (`core.util.jsonstate.raw`), so the same bytes object comes back
    and the functions below are cached on it."""
    try:
        return jsonstate.raw(path) or b""
    except OSError:
        return b""


def _sha_of(base: bytes, overlay: bytes) -> str:
    """The hash of the policy actually being enforced, computed identically in Go.

    No overlay: `sha256(base)`. With one: the two files' hex digests joined by a colon (fixed-width
    fields, a delimiter that cannot occur in them).
    """
    if not overlay:
        return sha256_hex(base)
    both = f"{sha256_hex(base)}:{sha256_hex(overlay)}"
    return hashlib.sha256(both.encode("ascii")).hexdigest()


@lru_cache(maxsize=8)
def _effective_cached(base_raw: bytes, overlay_raw: bytes) -> tuple[dict, str]:
    # Keyed on the files' CONTENT. The bytes come from `jsonstate.raw`, which opens a file again until both its times are older than the clock's tick, because a
    # same-size rewrite inside one tick leaves mtime, size and inode unchanged.
    try:
        document = json.loads(base_raw.decode("utf-8")) if base_raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        # An unreadable base is the closed default.
        return {}, _sha_of(base_raw, overlay_raw)
    if not isinstance(document, dict) or "ask" in document:
        # Not a dict, or carrying the overlay-only `ask` block (`BASE_ASK_REFUSED`): the
        # gateway will not load either, so neither hands out a rail here.
        return {}, _sha_of(base_raw, overlay_raw)

    # The overlay's bytes enter the sha (`_sha_of`, which the gateway computes from the same
    # bytes); its `namespaces` are not merged into the document, because nothing here reads them.
    return copy.deepcopy(document), _sha_of(base_raw, overlay_raw)


def effective() -> tuple[dict, str]:
    """The merged policy document and the sha of the bytes being enforced.

    Parsed once per distinct content of both files, so edits apply without a restart. A limit bound
    at import (`agent_required_positive_int`) takes a restart.
    """
    document, sha = _effective_cached(
        _read_bytes(policy_path()), _read_bytes(overlay_path()))
    return copy.deepcopy(document), sha



SHELL_TOOLS = frozenset({"bash", "sh", "shell", "run_command", "execute_command"})


def _global(key: str, fallback):
    """One global rail off the merged policy document (ADR-031), through `effective()`.

    A missing or unreadable key returns the closed fallback, as Go does: an absent allow list is
    empty, and empty allows nothing.
    """
    raw, _ = effective()
    value = raw.get(key) if isinstance(raw, dict) else None
    return value if value is not None else fallback


class PolicyKeyError(RuntimeError):
    """A required policy key is missing or not what the gateway accepts. Raised, never
    defaulted: the process that asked cannot start without it."""


#: The largest value the gateway decodes a key into (a Go int): a larger one they refuse, so this side does too.
_GO_INT_MAX = 2**63 - 1


def required_positive_int(key: str) -> int:
    """A positive integer under `key`, or `PolicyKeyError` naming the key. The gateway
    (`gateway/internal/policy/load.go`) reads the same top-level keys and refuses the same values;
    agent limits live under `agent` (`agent_optional_positive_int`).

    No closed fallback: a default in code is the hardcoded limit this key removes. Booleans,
    fractions, strings and zero are refused.
    """
    raw, _ = effective()
    value = raw.get(key) if isinstance(raw, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= _GO_INT_MAX:
        raise PolicyKeyError(
            f"{key} is required in {policy_path()} and must be a positive integer below 2**63, got "
            f"{value!r}" if key in raw else
            f"{key} is required in {policy_path()} and must be a positive integer; the "
            f"file does not carry it (or cannot be read)")
    return value


def agent_optional_positive_int(key: str) -> int | None:
    """One of the agent's own limits (`agent.<key>`), or None when the file does not carry it.
    The gateway only requires `agent` to be an object, so a new agent limit needs nothing under
    gateway/. A non-object `agent`, or a key that is not a positive integer, is `PolicyKeyError`."""
    raw, _ = effective()
    if not isinstance(raw, dict) or "agent" not in raw:
        return None
    block = raw["agent"]
    if not isinstance(block, dict):
        raise PolicyKeyError(
            f"agent in {policy_path()} must be an object of the agent's own limits, got "
            f"{block!r}")
    if key not in block:
        return None
    value = block[key]
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PolicyKeyError(
            f"agent.{key} in {policy_path()} must be a positive integer, got {value!r}")
    return value


def agent_required_positive_int(key: str) -> int:
    """One of the agent's own limits with no default in code (`agent.<key>`): a positive integer, or
    `PolicyKeyError`. Called at import, so a missing or bad value stops the process; call again per use
    to apply edits without a restart. `agent_optional_positive_int` is for keys an older file may omit."""
    value = agent_optional_positive_int(key)
    if value is None:
        raise PolicyKeyError(
            f"agent.{key} is required in {policy_path()} and must be a positive integer; the "
            f"file does not carry it (or cannot be read)")
    return value


def verdict_max_age_ms() -> int:
    """How old a security verdict may be before a vetted skill or MCP server stops being
    admitted: `security.verdict_max_age_secs`, in ms. Required, no default in code."""
    raw, _ = effective()
    block = raw.get("security") if isinstance(raw, dict) else None
    value = block.get("verdict_max_age_secs") if isinstance(block, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PolicyKeyError(f"security.verdict_max_age_secs is required in {policy_path()} "
                             f"and must be a positive integer, got {value!r}")
    return value * 1000


def security_required_positive_ints(*keys: str) -> tuple[int, ...]:
    """Python-only security bounds (`security.<key>`), read off one copy of the policy: each a positive
    integer, or `PolicyKeyError` naming the first bad key. No default in code; the gateway types nothing
    inside `security`."""
    raw, _ = effective()
    block = raw.get("security") if isinstance(raw, dict) else None
    found = []
    for key in keys:
        value = block.get(key) if isinstance(block, dict) else None
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= _GO_INT_MAX:
            raise PolicyKeyError(f"security.{key} is required in {policy_path()} and must be a "
                                 f"positive integer, got {value!r}")
        found.append(value)
    return tuple(found)


def scope_names() -> tuple[str, ...]:
    """The names a task may be limited to (`scopes` in the policy file, the keys the gateway
    accepts on `/turns/child`). Empty when the file carries none — then no scope is askable."""
    block = _global("scopes", {})
    return tuple(sorted(str(name) for name in block)) if isinstance(block, dict) else ()


def scope_grant(name: str) -> dict | None:
    """What the scope `name` grants — `{"tools": [...], "plugin_reads": bool}` — or None for a name
    the policy does not define. `plugin_reads` admits a plugin's declared reads beside the listed tools (the gateway's `scopeAdmitsTool`)."""
    block = _global("scopes", {})
    grant = block.get(name) if isinstance(block, dict) else None
    if not isinstance(grant, dict):
        return None
    return {"tools": [str(t) for t in grant.get("tools") or ()], "plugin_reads": grant.get("plugin_reads") is True}


def global_allow() -> tuple[str, ...]:
    """Every tool this machine may call — the ceiling, identical for every brain."""
    return tuple(str(t) for t in _global("allow", ()))


def egress_allowlist() -> tuple[str, ...]:
    """The hosts anything on this machine may reach. THE boundary after ADR-031."""
    return tuple(str(h) for h in _global("egress_allowlist", ()))


def pause_irreversible() -> bool:
    """Whether irreversible actions pause. Closed default is True — a machine whose
    policy cannot be read must pause more, not less."""
    return bool(_global("pause_irreversible", True))


def card_missing(tool: str) -> str | None:
    """Why `tool` must not run while `pause_irreversible` is off, `None` while it is on. A tool
    whose only brake is the owner's card (`promote`, a memory edit) is allowed with no card by the
    sentinel in that state, so each refuses itself with this sentence and adds what it did not do."""
    if pause_irreversible():
        return None
    return f"{tool} needs its card; pause_irreversible is off, so the sentinel would allow it without one."


def granted_skills() -> tuple[str, ...]:
    """The skills this machine may load, by NAME. Closed default — an absent key means
    none, never all."""
    return tuple(str(s) for s in _global("skills", ()))


def _no_constant(name: str):
    raise ValueError(f"{name} is not JSON")


#: The overlay's `ask` families and what each may be set to, as the gateway's `validateAsk` holds them (`gateway/internal/policy/ask.go`).
_ASK_ALLOWED = {"read": {"ask", "deny", "allow"}, "spend": {"ask", "deny", "allow"}, "write": {"ask", "deny"}, "send": {"ask", "deny"},
                "shell": {"ask", "deny"}, "private": {"ask", "deny"}, "unattended": {"park", "deny"}}


def _overlay_loads(raw: bytes) -> dict | None:
    """The overlay as the gateway's `readOverlay` would load it, or None where the gateway refuses it: not UTF-8 JSON (`NaN` and
    `Infinity` included), not an object, a top-level key that is not `namespaces`, `ask`, `skills` or a `_` note, a `namespaces` that is
    not an object of objects, an `ask` the gateway's `validateAsk` refuses, or a `skills` entry that is not an exact pin. One list of
    hostile overlays drives this and the gateway (`gateway/testdata/overlay-skill-vectors.json`)."""
    try:
        over = json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(over, dict):
        return None
    for key, value in over.items():
        if key.startswith("_"):
            continue
        if key == "namespaces":
            if value is not None and not (isinstance(value, dict) and all(isinstance(v, dict) for v in value.values())):
                return None
        elif key == "ask":
            if value is not None and not (isinstance(value, dict) and all(
                    isinstance(v, str) and v in _ASK_ALLOWED.get(k, ()) for k, v in value.items())):
                return None
        elif key == "skills":
            if value is not None and not (isinstance(value, list) and all(is_overlay_skill_pin(p) for p in value)):
                return None
        else:
            return None
    return over


def accepted_skills() -> frozenset[str]:
    """The overlay's `skills`: the `<name>@sha256:<hex>` pins of the skills the owner accepted. Empty when the overlay has none, or when the
    gateway would refuse the overlay (`_overlay_loads`): no skill is granted by a file the gateway does not load."""
    raw = _read_bytes(overlay_path())
    if not raw:
        return frozenset()
    over = _overlay_loads(raw)
    return frozenset(over.get("skills") or ()) if over is not None else frozenset()


def overlay_lock_path() -> Path:
    """The lock file beside the overlay, in the folder only the console writes."""
    return overlay_path().with_name("policy-writes.lock")


def overlay_lock():
    """Held around every read-modify-write of the overlay (`core.tools.overlay` for `ask` and brains, `core.skills.grants` for skills), so
    one writer never puts back what another just removed. An advisory lock on a file beside the overlay, which only the console writes; a link there is refused."""
    return jsonstate.file_lock(overlay_lock_path(), nofollow=True)


def accepts_skill(name: str, bundle_sha256: str) -> bool:
    """Did the owner accept exactly these bytes of `name` (an overlay pin)? A changed bundle is another hash and is not covered."""
    return f"{name}@sha256:{bundle_sha256}" in accepted_skills()


def grants_skill(name: str) -> bool:
    """Does this machine grant the skill called `name`?

    Closed by default: a missing key and an empty list both mean no skills; `["*"]` opts into every enabled one.
    """
    granted = granted_skills()
    return "*" in granted or name in granted


def effective_sha256() -> str:
    return effective()[1]


def forget() -> None:
    """Drop the cached merge. Not needed for correctness (the cache is keyed on content);
    kept so a caller can release the memory."""
    _effective_cached.cache_clear()
    _carries_ask.cache_clear()
    _ask_block.cache_clear()


def file_health() -> tuple[bool, str | None, list[str]]:
    """Whether the policy file itself is readable and well-shaped: (ok, error-sentence, notes).

    Separate from load(), which answers closed either way: a corrupt file must stay closed but must
    never look like a deliberately sealed configuration. The merged policy and the overlay are asked
    separately: a corrupt base is an outage, a corrupt overlay silently removes the owner's brains.
    A note (an unread overlay key) is a remark about the file and never sets `ok: False`; only an
    error closes anything.
    """
    path = policy_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return False, f"policy file unreadable: {exc}", []
    except json.JSONDecodeError as exc:
        return False, f"policy file is not valid JSON: {exc}", []

    problems: list[str] = []
    notes: list[str] = []
    if isinstance(raw, dict) and "ask" in raw:
        problems.append(BASE_ASK_REFUSED)
    over_path = overlay_path()
    over_raw = _read_bytes(over_path)
    if over_raw:
        over: dict = {}
        try:
            parsed = json.loads(over_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            problems.append(
                f"{over_path} is not valid JSON ({exc}), so every brain created at "
                f"runtime is missing from the policy while the shipped ones still load")
        else:
            if isinstance(parsed, dict):
                over = parsed
                foreign = sorted(k for k in over if k not in OVERLAY_KEYS)
                if foreign:
                    notes.append(
                        f"{over_path} carries {', '.join(foreign)}, ignored — the overlay "
                        f"may only set {'/'.join(OVERLAY_KEYS)}, because a rail this "
                        f"program can rewrite at runtime is not a rail")
            else:
                problems.append(f"{over_path} is not a JSON object")
        merged = dict(raw.get("namespaces") or {})
        for ns, entry in (over.get("namespaces") or {}).items():
            if isinstance(entry, dict):
                merged[ns] = entry
        raw = {**raw, "namespaces": merged}

    if not (raw.get("allow") or []):
        problems.append("no global allow list, so no tool call on this machine can succeed")
    if not (raw.get("egress_allowlist") or []):
        problems.append("no global egress allowlist, so nothing can reach the network — "
                        "including the model provider")
    if not (raw.get("model_provider_hosts") or []):
        problems.append("no model provider host, so no payload may leave this machine at "
                        "all — every allowlisted host would be fetch-only")
    if not raw.get("pause_irreversible", True):
        problems.append("pause_irreversible is off, so irreversible actions are allowed rather "
                        "than paused")
    if not (raw.get("namespaces") or {}):
        problems.append("no namespaces configured, and the gateway refuses to start without one")
    if problems:
        return False, "; ".join(problems), notes
    return True, None, notes
