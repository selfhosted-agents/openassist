"""Every memory cap, as a setting instead of a constant.

`DEFAULTS` are tuned for a 7B local model. An owner with a bigger model sets `memory.caps` in the routing
overlay (`Dial.memory_caps()`); unknown keys and non-int values are dropped. Each read site keeps its
importable default, and reads `caps()` at use, so an overlay edit applies on the next call.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from core.config import routing as dial_mod

__all__ = ["caps", "DEFAULTS"]

#: The shipped defaults, mirrored at their read sites (`retrieval`, `curate`, `extract`). Keys with no
#: reader stay so an overlay naming them still loads.
DEFAULTS: Mapping[str, int] = MappingProxyType({
    "facts_per_day": 12,
    "extract_chars": 24000,
    "head_bytes": 2048,
    "lines_per_turn": 8,
    # What a turn's hits are cut to once persona and head are counted; those two are never cut.
    "digest_bytes": 6144,
    "memory_md_bytes": 32768,
    "provider_sync_chars": 450,
    "limit_ceiling": 100,
    "default_limit": 10,
    "provider_prefetch_secs": 8,
    "provider_mirror_secs": 5,
    "provider_drain_secs": 5,
    "provider_init_secs": 8,
    "provider_compress_secs": 5,
    "provider_tool_secs": 30,
    "provider_spill_chars": 10000,
    "provider_spill_keep": 500,
    # Curation-ask bounds: the longest claim or name, id and quote a plan may carry, and the call's limits.
    "claim_chars": 600,
    "id_chars": 12,
    "quote_chars": 2000,
    "ask_tokens": 1200,
    "ask_secs": 180,
    # How many of a day's claims one curation ask lists.
    "ask_claims": 2,
    # The meaning arm: kept vector width, and how long a turn waits for its question's vector.
    "embed_dim": 768,
    "embed_wait_ms": 300,
    # Relevance floor: the most claims (percent of live) a term may appear in and still carry a hit alone.
    "floor_rare_pct": 5,
    # An area note rewrites a line only when each claim says this percent of the other's words.
    "area_restate_pct": 80,
    # bm25 weight of a note's question, title and aliases against the claim text.
    "keys_weight": 2,
    # Days before an unconfirmed `fast` note is stale: it sinks, and curation asks the owner.
    "fast_days": 30,
    # The registry: lines of `INDEX.md` riding with the head, at most `registry_pct` of `head_bytes`.
    "registry_lines": 8,
    "registry_pct": 50,
    # The flush: a conversation quiet this long, or archived, is extracted now; batch, lookback and retry bounds.
    "flush_idle_minutes": 10,
    "flush_batch": 2,
    "flush_lookback_hours": 24,
    "flush_retry_minutes": 60,
    # `openassist memory import` limits: files, bytes per file and per tar, conflicts listed, lines held.
    "import_files": 500,
    "import_file_bytes": 262144,
    "import_tar_bytes": 16777216,
    "import_conflicts_listed": 50,
    "import_held": 50,
})


def caps() -> dict[str, int]:
    """`DEFAULTS` overlaid by the valid `memory.caps` in the routing file; uncached, the dial already follows mtime."""
    out = dict(DEFAULTS)
    out.update(dial_mod.current().memory_caps())
    return out
