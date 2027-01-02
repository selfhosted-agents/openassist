"""The word lists in `gateway/vocabulary/words.json`, read once at import (`gateway/vocabulary/vocabulary.go` says why they are shared)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from core import datadir

__all__ = ["LISTS", "WORDS", "load"]

LISTS = ("run_words", "send_words", "send_unless_read_words", "drafted_words", "people_words", "read_words", "change_words",
         "recipient_keys", "bare_recipient_keys", "address_fields")


def load(path: Path) -> dict[str, tuple[str, ...]]:
    """Every list, or `RuntimeError`: a missing or empty one would read a send as a plain write, so nothing starts without all of them."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(found, dict) or set(found) != set(LISTS):
            raise ValueError(f"it must hold exactly these lists: {', '.join(LISTS)}")
        for key, words in found.items():
            # The only shape a name is compared in; any other word would match nothing, silently.
            if not isinstance(words, list) or not words or not all(isinstance(w, str) and re.fullmatch("[a-z]+", w) for w in words):
                raise ValueError(f"{key} is not a list of lower-case words")
    except (OSError, ValueError) as error:
        raise RuntimeError(f"OpenAssist cannot start: its word lists ({path}) cannot be read: {error}") from error
    return {key: tuple(words) for key, words in found.items()}


WORDS = load(datadir.shipped_root() / "gateway" / "vocabulary" / "words.json")
