"""The routing file: caps for a watched turn, the model roles, and three memory keys, as data.

A file so a person can turn the dial without a release. The repo copy is the default; the overlay lives
outside the build, so a new build leaves the owner's edits alone.

Read here: `interactive_caps` and `models`, the roles (`core.inference.resolve` answers which model each
takes): `chain` is the chat chain, `background` the chain for unwatched work, `reader_class` the web-page
reader, and `utility` the machine's own model for curation and extraction, local-only by rule. Nothing here
picks a model for the owner (invariant 6). `memory.caps` overrides `core.memory.domain.caps.caps()`'s sizes
via `memory_caps()`.
"""

from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path

from core import datadir
from typing import Any
from core.config import roles as roles_mod

logger = logging.getLogger(__name__)

__all__ = ["Dial", "current", "config_path", "overlay_path", "upgraded", "LEVELS", "EFFORTS", "EFFORT_AUTO"]

#: The thinking levels a provider row maps (`think_control.levels`, `config/providers.json`).
LEVELS = ("low", "medium", "high")
#: What a role's `models.effort.<role>` may hold: `auto` is the role's own default, `none` the row's off switch.
EFFORTS = ("auto", "none", *LEVELS)
#: What `auto` means per role; `None` is the model's own default: nothing is sent.
EFFORT_AUTO: dict[str, str | None] = {"chat": "low", "background": "low", "reader": "none", "utility": "none", "summariser": None}


# Shipped fallbacks for a missing, unreadable or malformed file.
_FALLBACK: dict[str, Any] = {
    "interactive_caps": {},
    "models": {},
    "memory": {},
}


def config_path() -> Path:
    """The shipped routing table, resolved against the code, not the cwd.

    An installed venv has no `./config`, and `_load` fails silently to `_DEFAULTS`. The named variable still
    wins.
    """
    named = os.environ.get("OPENASSIST_ROUTING_PATH")
    return Path(named) if named else datadir.shipped_root() / "config" / "routing.json"


def overlay_path() -> Path:
    """Where the hand-turned overlay lives: the `policy` volume, which survives a clean slate.

    `OPENASSIST_ROUTING_OVERLAY` wins if set, as in `derived()`. `core/tools/overlay.py`'s
    `path_for("routing")` must resolve the identical file the identical way (`tests/util/test_profile.py`).
    """
    named = os.environ.get("OPENASSIST_ROUTING_OVERLAY")
    return Path(named) if named else datadir.policy_dir() / "routing.json"


@lru_cache(maxsize=8)
def _read(path: str, stamp: tuple[int, int, int]) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def upgraded(raw: dict) -> dict:
    """`raw` with an older build's `models` block read as today's roles, so nothing the owner set is lost.

    `light` becomes `background`. `job_class` folds into the same chain, containment first, because memory
    jobs read the owner's notes and chats:
    * `local` becomes `ON_THIS_MACHINE`, refused rather than moved to another provider when no local model
      exists;
    * `chat` becomes `FOLLOWS_CHAT`;
    * otherwise `light` carries over only when every member is on this machine; a cloud `light` chain leaves
      `background` unset (`auto`).
    An existing `background` wins. Applied wherever the file is read (`current`, `overlay.read`).
    """
    models = raw.get("models")
    if not isinstance(models, dict) or not {"light", "job_class"} & models.keys():
        return raw
    models = dict(models)
    light, job_class = models.pop("light", None), models.pop("job_class", None)
    if "background" not in models:
        if job_class == "local":
            models["background"] = [roles_mod.ON_THIS_MACHINE]
        elif job_class == "chat":
            models["background"] = [roles_mod.FOLLOWS_CHAT]
        elif isinstance(light, list) and light and all(isinstance(m, str) and roles_mod.on_machine_value(m) for m in light):
            models["background"] = light
    return {**raw, "models": models}


def _load(path: Path) -> dict:
    try:
        # Keyed on mtime, inode and size: each write is a new file (`overlay.atomic_write`), so two writes in
        # one tick are still two reads.
        seen = path.stat()
        return upgraded(_read(str(path), (seen.st_mtime_ns, seen.st_ino, seen.st_size)))
    except (OSError, ValueError):                 # a file that is gone, unreadable, not UTF-8 or not JSON
        return {}


class Dial:
    """One resolved reading of the dial. Cheap to build; built per call, never cached
    across an edit, because the whole point is that turning it takes effect."""

    def __init__(self, raw: dict) -> None:
        self._raw = raw

    def _get(self, key: str) -> Any:
        value = self._raw.get(key)
        return _FALLBACK[key] if value is None else value

    #: The five model roles, in Models page order. A role is a job the owner points at any enrolled model.
    #: `utility` is one model, never a chain (a fallback would be an endpoint the owner never chose for this
    #: content); unset, it runs on this machine's model while one is installed (`core.inference.autos`).
    #: `background` is a chain; `reader` and `summariser` are one pick each (summariser unset: the chat's
    #: model).
    ROLES = ("chat", "background", "reader", "utility", "summariser")

    def model_chain(self, role: str) -> tuple[tuple[str, str], ...]:
        """Who the owner set for this role, in order, as `(provider slug, model)` pairs; empty is unset.

        `chat` and `background` are ordered, de-duplicated lists; an entry not `<slug>/<model>` is dropped
        rather than crashing a turn. What unset means is `core.inference.resolve.resolve`'s to say.

        `utility` is a single entry, never a chain: a fallback would be a second endpoint the owner never
        chose to trust with this content. A malformed value reads as unset, since the overlay is
        hand-editable.
        """
        models = self._models()
        if role == "utility":
            slug, _, model = str(models.get("utility") or "").strip().partition("/")
            return ((slug, model),) if slug and model else ()
        if role == "summariser":
            picked = self.summariser()
            return (picked,) if picked else ()
        if role == "background":
            return self._as_chain(models.get("background"))
        return self._as_chain(models.get("chain")) if role == "chat" else ()

    def chain_kept(self) -> bool:
        """Whether the chat chain is one the owner kept as it stands (`models.chain_kept`, written beside `models.chain` by every owner write
        of it, `core.settings.store`): the same list, in the same order. A chain of one is always kept: there is nothing behind its model."""
        chain = self._as_chain(self._models().get("chain"))
        return len(chain) < 2 or self._as_chain(self._models().get("chain_kept")) == chain

    def summariser(self) -> tuple[str, str] | None:
        """`models.summariser`: the one `<slug>/<model>` that writes a conversation's checkpoint, or None for the model the run is on (unset, or the marker `FOLLOWS_CHAT` the lever shows as its default). THE OVERLAY IS HAND-EDITABLE, so
        anything that is not a `<slug>/<model>` string reads as unset rather than raising into a turn."""
        said = str(self._models().get("summariser") or "").strip()
        slug, _, model = said.partition("/")
        return None if said == roles_mod.FOLLOWS_CHAT else ((slug, model) if slug and model else None)

    def effort(self, role: str) -> str:
        """`models.effort.<role>`: one of `EFFORTS`, `auto` when unset or not one (the overlay is hand-editable)."""
        held = self._models().get("effort")
        word = held.get(role) if isinstance(held, dict) else None
        return word if word in EFFORTS else "auto"

    def reader(self) -> str:
        """`models.reader_class`: `auto`, `local`, `chat` or one `<slug>/<model>`; `auto` when unset or not a string."""
        value = self._models().get("reader_class")
        return (value.strip() or "auto") if isinstance(value, str) else "auto"

    def _models(self) -> dict:
        held = self._get("models")
        return held if isinstance(held, dict) else {}

    @staticmethod
    def _as_chain(listed: Any) -> tuple[tuple[str, str], ...]:
        """A hand-editable `models.*` value as a validated `(slug, model)` chain: an ordered, de-duplicated
        `<slug>/<model>` list, anything else dropped rather than crashing a turn."""
        out: list[tuple[str, str]] = []
        for entry in listed if isinstance(listed, list) else ():
            slug, _, model = str(entry or "").strip().partition("/")
            if slug and model and (slug, model) not in out:
                out.append((slug, model))
        return tuple(out)

    def memory_provider(self) -> str:
        """`memory.provider`, a single validated name or `""`. Nothing acts on it. The overlay is
        hand-editable, so anything not a plain string reads as unset rather than raising into a turn.
        """
        held = self._get("memory")
        memory = held if isinstance(held, dict) else {}
        value = memory.get("provider")
        return value.strip() if isinstance(value, str) else ""

    #: The cap names `core.memory.domain.caps.caps()` knows, kept here so the dial stays a leaf; an unknown
    #: name is dropped, never guessed at.
    _MEMORY_CAP_KEYS = (
        "facts_per_day", "extract_chars", "head_bytes", "lines_per_turn", "digest_bytes",
        "memory_md_bytes", "provider_sync_chars", "limit_ceiling", "default_limit",
        "provider_prefetch_secs", "provider_mirror_secs", "provider_drain_secs",
        "provider_init_secs", "provider_compress_secs", "provider_tool_secs",
        "provider_spill_chars", "provider_spill_keep",
        # The curation asks (`core.memory.domain.caps`): the bounds a hand edit may tune.
        "claim_chars", "id_chars", "quote_chars", "ask_tokens", "ask_secs", "ask_claims",
        "embed_dim", "embed_wait_ms", "floor_rare_pct", "area_restate_pct", "keys_weight", "fast_days",
        "registry_lines", "registry_pct",
        "flush_idle_minutes", "flush_batch", "flush_lookback_hours", "flush_retry_minutes",
        "import_files", "import_file_bytes", "import_tar_bytes", "import_conflicts_listed", "import_held",
    )

    def memory_caps(self) -> dict[str, int]:
        """`memory.caps` overrides for `core.memory.domain.caps.caps()`, fields actually set. The overlay is
        hand-editable: an unknown key is dropped silently, a non-int value is dropped with one logged line."""
        held = self._get("memory")
        memory = held if isinstance(held, dict) else {}
        raw = memory.get("caps")
        out: dict[str, int] = {}
        if not isinstance(raw, dict):
            return out
        for key, value in raw.items():
            if key not in self._MEMORY_CAP_KEYS:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                logger.warning("routing overlay: memory.caps.%s is not an int, ignored", key)
                continue
            if value <= 0:
                logger.warning("routing overlay: memory.caps.%s is not positive, ignored", key)
                continue
            out[key] = value
        return out

    def memory_areas(self) -> list[str]:
        """`memory.areas`: the slugs a claim may be filed under; empty when unset (`core.memory.app.areas`
        applies its shipped list). A non-slug entry is dropped."""
        held = self._get("memory")
        raw = held.get("areas") if isinstance(held, dict) else None
        slug = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
        return [a for a in raw if isinstance(a, str) and slug.fullmatch(a)] \
            if isinstance(raw, list) else []

    def interactive_caps(self) -> dict[str, float]:
        """Overrides for `Caps`, fields actually set. Non-positive and non-numeric values are dropped: a cap
        of zero would refuse every turn."""
        out: dict[str, float] = {}
        for key, value in (self._get("interactive_caps") or {}).items():
            if key in ("max_tokens", "max_tool_calls", "max_model_calls", "max_wall_clock_s"):
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                    out[key] = value
        return out

def current() -> Dial:
    """The dial as it stands: repo defaults, then the ./data overlay on top.

    A shallow merge on purpose: an overlay key replaces the whole value, so removing a value stays possible.
    """
    merged = dict(_load(config_path()))
    merged.update(_load(overlay_path()))
    return Dial(merged)
