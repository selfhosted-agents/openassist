"""Where this instance keeps its state: one profile, resolved from the environment.

A profile makes a half-set instance unreachable: one resolve answers where every path is, so the
database and the data directory cannot point at different places. There is one profile, with no
name; three variables with defaults:

  * `OPENASSIST_DATA_DIR`: everything this instance owns. Default `~/.openassist/data` (the
    checkout is source only).
  * `OPENASSIST_PORT`: the door. Default 8000.
  * `OPENASSIST_GATEWAY_ADDR`: where the gateway listens. Default `127.0.0.1:8788`.

The scheduler is off unless `OPENASSIST_SCHEDULER` says otherwise: one clock per machine.

1. An explicit environment variable always wins over the defaults (a file never weakens what the
   operator typed), which keeps `OPENASSIST_DB=/tmp/x.db pytest` working.
2. An explicit `OPENASSIST_DATA_DIR` re-derives everything under it. Rule 1 still wins: name both
   and you get both.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from core import datadir
from core.util import dotenv
from core import version as version_mod
from core.clients import hostd as hostd_client

#: The door, when nobody names one.
DEFAULT_PORT = 8000

#: Where the gateway listens, when nobody names it. Loopback, because a port that can
#: spend is never bound wider than the machine it runs on.
DEFAULT_GATEWAY_ADDR = "127.0.0.1:8788"

# Paths that live under the data directory. Named here once so `OPENASSIST_DATA_DIR` can
# re-derive all of them together — the whole point of rule 2 above.
_DERIVED = {
    "OPENASSIST_DB": "openassist.db",
    "OPENASSIST_MEMORY_DIR": "memory",
    "OPENASSIST_PROPOSALS_DIR": "proposals",
    "OPENASSIST_AUDIT_DIR": "audit",
    # `core/datadir.derived` is the single resolver; this table is what it is checked against
    # (`tests/util/test_profile.py` walks both).
    "OPENASSIST_ROUTING_OVERLAY": "routing.json",
    "OPENASSIST_SCHEDULE_OVERLAY": "schedule-overrides.json",
}

#: What a shell may say for "yes". Generous on purpose — the cost of accepting `yes` is
#: nothing, and the cost of refusing it is an operator who believes the lever is broken.
_TRUE = frozenset({"1", "true", "t", "yes", "y", "on"})


class SchedulerDisabled(RuntimeError):
    """`schedule daemon` was asked for on an instance that does not own the clock."""


@dataclass(frozen=True)
class Profile:
    """One coherent instance: where its state lives and what it listens on."""

    data_dir: Path
    db: Path
    memory_dir: Path
    proposals_dir: Path
    audit_dir: Path
    port: int
    gateway_addr: str
    gateway_url: str
    scheduler_enabled: bool
    overrides: tuple[str, ...] = field(default=())

    def env_vars(self) -> dict[str, str]:
        return {
            "OPENASSIST_DATA_DIR": str(self.data_dir),
            "OPENASSIST_DB": str(self.db),
            "OPENASSIST_MEMORY_DIR": str(self.memory_dir),
            "OPENASSIST_PROPOSALS_DIR": str(self.proposals_dir),
            "OPENASSIST_AUDIT_DIR": str(self.audit_dir),
            "OPENASSIST_PORT": str(self.port),
            "OPENASSIST_GATEWAY_ADDR": self.gateway_addr,
            "OPENASSIST_GATEWAY_URL": self.gateway_url,
        }

    def header(self) -> str:
        """The one line a long-running command prints before it does anything, naming the state it opens."""
        scheduler = "on" if self.scheduler_enabled else "off"
        return (f"db={self.db} memory={self.memory_dir} "
                f"port={self.port} scheduler={scheduler}")

    def render(self) -> str:

        rows = [
            ("version", version_mod.version()),
            ("build", version_mod.build_hash()[:12]),
            ("data", str(self.data_dir)),
            ("db", str(self.db)),
            ("memory", str(self.memory_dir)),
            ("proposals", str(self.proposals_dir)),
            ("audit", str(self.audit_dir)),
            ("port", str(self.port)),
            ("sentinel", self.gateway_addr),
            # The one row that is not this instance's own: the credential boundary is one process per
            # machine, shared by every instance, so "isolated" is never true of it.
            ("vault", f"{_hostd_addr()}  (SHARED with every instance on this "
                            f"machine — account credentials are not isolated)"),
            ("scheduler", "enabled" if self.scheduler_enabled else "disabled"),
        ]
        width = max(len(k) for k, _ in rows)
        out = [f"  {k.ljust(width)}  {v}" for k, v in rows]
        if self.overrides:
            out.append("")
            out.append(f"  overridden by the environment: {', '.join(self.overrides)}")
        return "\n".join(out)


def _hostd_addr() -> str:
    """Where the credential boundary is, or why it cannot be named. Never raises: `openassist env` must still print."""
    try:

        return hostd_client.base_url()
    except Exception:                                                   # noqa: BLE001
        return "(cannot resolve)"


_PUBLISHED: set[str] = set()


def _soft_keys() -> frozenset[str]:
    """Keys that are set, but not by the operator; the profile outranks both.

    Precedence: real environment > profile > `.env`. Soft sources: `.env` (else naming a data directory
    could read the file's database) and this module's own writes (`apply()` publishes the resolved values,
    which must not read back as operator overrides).
    """
    return frozenset(dotenv.loaded_keys() | _PUBLISHED)


#: The `.env` loader (`core.util.dotenv`), re-exported from the module that ranks it (real environment > profile > file).
load_dotenv = dotenv.load


def override(key: str, value: str) -> None:
    """Set a variable *as the operator would* — hard, outranking the profile.

    For flags like `openassist serve --db`: writing `os.environ` directly would land the key
    in whatever soft set it was already in and be ignored on the next resolve.
    """
    os.environ[key] = value
    _PUBLISHED.discard(key)
    dotenv.forget(key)
    reset()


def resolve(environ: dict[str, str] | None = None) -> Profile:
    """Resolve the active profile. Pure: reads the environment, changes nothing."""
    raw = os.environ if environ is None else environ
    soft = _soft_keys() if environ is None else frozenset()
    src = {k: v for k, v in raw.items() if k not in soft}
    overrides: list[str] = []

    # Rule 2: an explicit data dir re-derives everything under it. Rule 1 (below) still
    # overrides any individual one of them.
    if "OPENASSIST_DATA_DIR" in src:
        # Honoured EXACTLY as given, relative forms included: a caller who exported a path
        # has had their shell expand it already and is entitled to mean what they typed.
        # `core/datadir.derived` says the same thing in as many words.
        data_dir = Path(src["OPENASSIST_DATA_DIR"])
        overrides.append("OPENASSIST_DATA_DIR")
    else:
        # Anchored to the checkout, never the caller's working directory (`datadir.default_data_dir()`).
        data_dir = datadir.default_data_dir()

    def derived(var: str) -> Path:
        if var in src:  # rule 1
            overrides.append(var)
            return Path(src[var])
        return data_dir / _DERIVED[var]

    port = DEFAULT_PORT
    if "OPENASSIST_PORT" in src:
        port = int(src["OPENASSIST_PORT"])
        overrides.append("OPENASSIST_PORT")

    gateway_addr = DEFAULT_GATEWAY_ADDR
    if "OPENASSIST_GATEWAY_ADDR" in src:
        gateway_addr = src["OPENASSIST_GATEWAY_ADDR"]
        overrides.append("OPENASSIST_GATEWAY_ADDR")
    gateway_url = src.get("OPENASSIST_GATEWAY_URL") or f"http://{gateway_addr}"

    return Profile(
        data_dir=data_dir,
        db=derived("OPENASSIST_DB"),
        memory_dir=derived("OPENASSIST_MEMORY_DIR"),
        proposals_dir=derived("OPENASSIST_PROPOSALS_DIR"),
        audit_dir=derived("OPENASSIST_AUDIT_DIR"),
        port=port,
        gateway_addr=gateway_addr,
        gateway_url=gateway_url,
        # READ FROM THE RAW ENVIRONMENT, not the softened view: nothing publishes this key,
        # so it is never this module's own footprint, and a `.env` that turns the clock on
        # is the deployment declaring itself exactly as `OPENASSIST_ENV` used to.
        scheduler_enabled=str(raw.get("OPENASSIST_SCHEDULER", "")).strip().lower() in _TRUE,
        overrides=tuple(dict.fromkeys(overrides)),
    )


def apply(profile: Profile | None = None) -> Profile:
    """Publish the profile into the environment so every existing resolver agrees.

    Non-overriding, like the `.env` loader: the values were resolved with the environment, so writing
    them back only stops two resolvers reading different halves.
    """
    global _active
    resolved = profile or resolve()
    soft = _soft_keys()
    for key, value in resolved.env_vars().items():
        # A soft value is overwritten (the profile outranks `.env` and its own earlier
        # writes); anything else is only filled in if absent (a real env var wins).
        if key in soft or key not in os.environ:
            os.environ[key] = value
            _PUBLISHED.add(key)
    # Cache here, not in `active()`: re-resolving after publishing would report this module's own
    # writes as operator overrides.
    _active = resolved
    return resolved


_active: Profile | None = None


def active() -> Profile:
    """The profile for this process, resolved once.

    Not from a library function: resolving publishes into `os.environ`, which is right for a process
    about to serve and wrong for code a test calls after pointing the data directory elsewhere."""
    if _active is None:
        return apply()
    return _active


def reset(forget_published: bool = False) -> None:
    """Forget the cached profile. For tests that move the environment underneath us."""
    global _active
    _active = None
    if forget_published:
        _PUBLISHED.clear()


def require_scheduler(command: str = "schedule daemon") -> None:
    """Refuse to start a second scheduler: the plan's rate-limit window is one shared resource, and
    the unattended share stops a 3am job spending the owner's. Others may still run jobs by hand."""
    profile = active()
    if profile.scheduler_enabled:
        return
    raise SchedulerDisabled(
        f"`{command}` is disabled on this instance. Exactly one scheduler daemon may run "
        f"per machine: the plan window is shared, and two clocks would each reserve the "
        f"whole unattended share. Set OPENASSIST_SCHEDULER=1 on the instance that owns it. "
        f"`openassist schedule run <job>` still works here for a single deliberate run."
    )
