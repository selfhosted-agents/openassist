"""The retrieval index: SQLite FTS5 over the memory folder, at two grains.

`notes`/`notes_fts2` is the file; `claims`/`claims_fts` is the claim line, the unit retrieval searches,
so a claim deep in a long note is still reachable. Disposable: `reindex()` rebuilds both, and if they
disagree with the files, the files win (CLAUDE.md invariant 7).

`origin` says whose words a row holds (`store`, or `connector:unclaimed` under `sources/`) and is
re-derived from the path on every write. `claims` rows exist only for `STORE_ORIGIN`: a source is never a
memory claim. A claim's identity columns (`claim_id`, `kind`, `area`, `pinned`, `state`) come from its
path and text (`claimid`), so a move or edit re-ids it.
"""

from __future__ import annotations

import functools
import hashlib
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from core.memory.adapters import folder
from core.memory.adapters import keyfile
from core.memory.domain import origins as origins_mod
from core.memory.adapters import registry as registry_mod
from core.memory.domain.fts import escape_fts, query_terms  # noqa: F401
from core.memory.adapters import store
from core.memory.adapters.store import Note
from core.memory.domain import claimedit, claimid, claimtext
from core.memory.domain import fate as fate_mod
from core.memory.domain import lineage as lineage_mod
from core.types import MEMORY_NS, now_ms
from core.security import privatemarks

__all__ = ["Hit", "ClaimHit", "observe", "forget", "reindex", "upsert", "remove", "prune_vectors", "search", "search_claims", "open_clause", "replaced_fields", "hidden_lines",
           "newest_claims", "person_notes", "question_words", "rare_words", "claim_paths", "backfill_claims", "count", "escape_fts", "STORE_ORIGIN",
           "UNCLAIMED_SOURCES_ORIGIN", "origin_for",
           "BM25_WEIGHTS", "SUMMARY_LENGTH_SHARE", "SUMMARY_LENGTH_PRIOR",
           "FILE_DERIVED_COLUMNS", "INDEXER_STAMP", "removal_tripwire"]

#: The folder's own notes. Any other origin is somebody else's words.
STORE_ORIGIN = "store"

#: A note under `sources/`: somebody else's words, so never `store`, never a claim, never a default hit.
UNCLAIMED_SOURCES_ORIGIN = f"{origins_mod.CONNECTOR_ORIGIN}unclaimed"


def origin_for(path: str) -> str:
    """The `origin` a row gets, derived from the path so a rebuild restores it."""
    if origins_mod.is_source_path(path):
        return UNCLAIMED_SOURCES_ORIGIN
    return STORE_ORIGIN


#: Every column a `notes` row reads from the file; `test_reindex_clock.py` ties the SQL to it.
FILE_DERIVED_COLUMNS = ("title", "body", "sha256", "bytes", "created_ts", "tags")

#: Bump when an extractor reads an unchanged file differently, so every row is re-read once.
_EXTRACTOR_REVISION = 1

#: What goes in `notes.indexer_stamp` — an equality check against itself, never a boundary.
INDEXER_STAMP = hashlib.sha256(
    ("|".join(FILE_DERIVED_COLUMNS) + f"|r{_EXTRACTOR_REVISION}").encode()
).hexdigest()[:12]


@dataclass(frozen=True)
class Hit:
    path: str
    title: str
    excerpt: str
    score: float
    note_id: int
    #: The whole note, so a renderer spending a byte budget can put the best hits in whole.
    body: str = ""
    #: `store`, or `connector:unclaimed` for words somebody else wrote.
    origin: str = ""


@dataclass(frozen=True)
class ClaimHit:
    """One claim LINE — `search_claims`'s and `newest_claims`'s unit, never a whole file."""
    path: str
    line_no: int
    day: str | None
    text: str
    source: str
    score: float
    title: str
    #: The query terms this claim matched, set only by a floored `search_claims`.
    terms: tuple[str, ...] = ()
    #: The owning note's `as_of`, and whether it is a `fast` note past its window (`stale`).
    as_of: str = ""
    stale: bool = False
    #: The area slug the claim stands in ("" outside an area note) and whether its note is `fast`: what the lens and the recency rule read (`core.memory.app.rank`).
    area: str = ""
    fast: bool = False
    #: On a superseded claim a search with `history` returned (`search_claims`): the day it was struck, and the text and note of the live claim that replaced it. All "" on a live claim.
    struck_on: str = ""
    successor: str = ""
    successor_path: str = ""
    #: On a live claim that replaced a struck one: that line's text, the day it was struck and the chat the change was said in (`_replaced`). All "" otherwise.
    replaces: str = ""
    changed_on: str = ""
    changed_in: str = ""
    #: Found by the claim's own keys alone (`claim_keys_fts`), not by its words: a model's paraphrase matched, which the push holds to more (`retrieval.search`).
    via_keys: bool = False
    #: A pushed claim too loose a match to be about the question (`rank.loose`), set only by a push (`retrieval.search` with a `share`): its note is named to the turn, never handed over (`hint`).
    loose: bool = False


#: Removal tripwire: a pass dropping over a fifth of the index (25+ rows), or every row of 3+, is
#: refused. Both look like a wrong `OPENASSIST_MEMORY_DIR` or an unmounted volume.
_TRIPWIRE_FLOOR = 25
_TRIPWIRE_SHARE = 0.20
_TRIPWIRE_WIPE_MIN = 3


def removal_tripwire(stale: int, existing: int) -> str:
    """"" when removing `stale` of `existing` rows is ordinary, or WHY it is not."""
    if not stale:
        return ""
    if existing and stale == existing and existing >= _TRIPWIRE_WIPE_MIN:
        return "every note in the folder"
    ceiling = max(_TRIPWIRE_FLOOR, int(existing * _TRIPWIRE_SHARE))
    if stale > ceiling:
        return f"more than this removes in one pass ({ceiling})"
    return ""


#: bm25 rewards term frequency, so a note under this share of the average body length has its score
#: multiplied by `SUMMARY_LENGTH_PRIOR`. Relative to the corpus; 1.0 switches it off.
SUMMARY_LENGTH_SHARE = 0.35
SUMMARY_LENGTH_PRIOR = 1.5

#: bm25 column weights (title, body, tags); a new indexed column adds its weight here.
BM25_WEIGHTS = (8.0, 1.0, 4.0)

_UPSERT = (
    "INSERT INTO notes (ns, path, title, body, sha256, bytes, created_ts, indexed_ts, "
    "origin, tags, indexer_stamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT(ns, path) DO UPDATE SET title = excluded.title, body = excluded.body, "
    "sha256 = excluded.sha256, bytes = excluded.bytes, created_ts = excluded.created_ts, "
    "indexed_ts = excluded.indexed_ts, origin = excluded.origin, tags = excluded.tags, "
    "indexer_stamp = excluded.indexer_stamp")


def _row(note: Note) -> tuple:
    return (MEMORY_NS, note.path, note.title, note.body, note.sha256, note.bytes,
            note.created_ts, now_ms(), origin_for(note.path), ",".join(note.tags) or None,
            INDEXER_STAMP)


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _keys_of(note: Note) -> str:
    """A claim's extra keys: its note's `question:`, title (not a bare date) and `aliases:`."""
    title = note.title if any(c.isalpha() for c in note.title) else ""
    return " ".join(k for k in (note.question, title, *note.aliases) if k)


def _identity(path: str, found: list[folder.Claim]) -> list[tuple[str, str, str, int, str, str]]:
    """`(claim_id, kind, area, pinned, state, parent)` for each claim line of one note.

    `area` is the area note's slug, or the area a line's source names; a struck line is `superseded`;
    `parent` is the claim the source says it was built on."""
    kind, note_area = claimid.kind_of(path), claimid.area_of(path)
    pins = claimid.pins_of(path, folder.read(path)) if kind == "head" else frozenset()
    ids = claimid.claim_ids(path, [c.text for c in found], [c.line_no in pins for c in found])
    # A line from a space's chat names that area, which says which seal shuts it. Head and persona
    # lines are the owner's and read everywhere.
    return [(cid, kind, note_area or ("" if kind in ("head", "persona") else claimedit.area_of_source(c.source)), int(c.line_no in pins),
             "superseded" if c.struck else "live", claimedit.parent_of(c.source))
            for cid, c in zip(ids, found, strict=True)]


def _reindex_claims(conn: sqlite3.Connection, path: str, note: Note | None = None) -> None:
    """Bring one file's `claims` rows in line with a fresh parse; matching rows are left alone.

    `STORE_ORIGIN` only, so a claim-shaped line in synced mail never becomes a claim."""
    rows = []
    if origin_for(path) == STORE_ORIGIN and (found := folder.claims(path)):
        note = note or store.read(path)
        keys = _keys_of(note)
        own_keys = keyfile.read(path)       # the sidecar the keys pass wrote, by claim id
        as_of = note.as_of[:10] if _DATE.fullmatch(note.as_of[:10]) else None
        # A live claim carries its own keys in their own column (`OWN_KEYS_WEIGHT`); a struck one carries none, so a paraphrase never brings back a replaced line.
        rows = [(path, c.line_no, lineage_mod.day_of(c.source), c.text, c.source, int(c.struck), keys,
                 as_of, note.volatility, *identity, claimid.text_key(c.text), c.struck_on,
                 fate_mod.of(c.struck_why) if c.struck else "", "" if c.struck else " ".join(own_keys.get(identity[0], ())),
                 *(fate_mod.superseded_parts(c.struck_why) if c.struck else ("", "", "")))
                for c, identity in zip(found, _identity(path, found), strict=True)]
    held = [tuple(r) for r in conn.execute(
        "SELECT path, line_no, day, text, source, struck, keys, as_of, volatility, claim_id, "
        "kind, area, pinned, state, parent, text_key, struck_on, fate, own_keys, successor_id, changed_in, change_why FROM claims WHERE path = ? ORDER BY line_no", (path,))]
    if held == rows:
        return
    conn.execute("DELETE FROM claims WHERE path = ?", (path,))
    if rows:
        conn.executemany(
            "INSERT INTO claims (path, line_no, day, text, source, struck, keys, as_of, "
            "volatility, claim_id, kind, area, pinned, state, parent, text_key, struck_on, fate, own_keys, successor_id, changed_in, change_why) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)


#: A claim-shaped line (`LIKE`, so the `—` is matched as written): what `backfill_claims` looks for.
_CLAIM_SHAPED = "%- % — %"


def backfill_claims(conn: sqlite3.Connection) -> int:
    """Parse into `claims` every claim-bearing note with no `claims` row; how many it parsed.

    Run by `serve` at start, so an install meeting migration 089 with an empty `claims` table is filled;
    keyed per path, so a boot that died halfway still finishes."""
    paths = [row[0] for row in conn.execute(
        "SELECT path FROM notes WHERE origin = ? AND body LIKE ? "
        "AND path NOT IN (SELECT DISTINCT path FROM claims) "
        "AND lower(path) != lower(?) AND lower(path) != lower(?)",
        (STORE_ORIGIN, _CLAIM_SHAPED, folder.PENDING_FILE, folder.INDEX_FILE))]  # as `reindex()` does
    for path in paths:
        _reindex_claims(conn, path)
    conn.commit()
    return len(paths)


#: Who is told that claims changed, after the commit: the console subscribes the embedding pass (`core.jobs.embed`), so a written claim is searchable by meaning without the writer waiting for a model.
_OBSERVERS: list[Callable[[], None]] = []


def observe(callback: Callable[[], None]) -> None:
    if callback not in _OBSERVERS:
        _OBSERVERS.append(callback)


def forget(callback: Callable[[], None]) -> None:
    if callback in _OBSERVERS:
        _OBSERVERS.remove(callback)


def _changed() -> None:
    for callback in tuple(_OBSERVERS):
        try:
            callback()
        except Exception:                                                  # noqa: BLE001
            pass                                  # a watcher never undoes a write


def reindex(conn: sqlite3.Connection, *, force: bool = False) -> dict:
    """Bring the index in line with the folder; unchanged files are skipped by sha and stamp.

    Rows of gone files are removed unless the tripwire refuses (`refused` says why). `claims` is
    re-parsed for every file whatever the `notes` skip decided, so it is always backfilled.
    """
    # `folder.PENDING_FILE` is never indexed: it holds what an unattended run did not promote, and
    # indexing it would surface that untrusted text in search and in the turn's memory block.
    notes = [n for n in store.walk()
             if n.path.casefold() not in (folder.PENDING_FILE.casefold(),
                                          folder.INDEX_FILE.casefold())]
    summary = {"scanned": len(notes), "added": 0, "updated": 0, "restamped": 0,
               "removed": 0, "unchanged": 0, "refused": []}
    existing = {
        row["path"]: (row["sha256"], row["indexer_stamp"])
        for row in conn.execute("SELECT path, sha256, indexer_stamp FROM notes")
    }
    seen: set[str] = set()
    for note in notes:
        seen.add(note.path)
        found = existing.get(note.path)
        content_matches = bool(found) and found[0] == note.sha256
        if content_matches and found[1] == INDEXER_STAMP and not force:
            summary["unchanged"] += 1
        else:
            conn.execute(_UPSERT, _row(note))
            if found:
                summary["restamped" if content_matches else "updated"] += 1
            else:
                summary["added"] += 1
        _reindex_claims(conn, note.path, note)

    stale = [path for path in existing if path not in seen]
    why = removal_tripwire(len(stale), len(existing))
    if why and not force:
        summary["refused"].append(
            f"{len(stale)} of {len(existing)} notes have no file under {store.root()} — "
            f"{why}. Nothing was removed. That usually means the memory folder is not the "
            f"one you think it is; if it is and the removal is intended, re-run with force.")
    else:
        for path in stale:
            conn.execute("DELETE FROM notes WHERE path = ?", (path,))
            conn.execute("DELETE FROM claims WHERE path = ?", (path,))
        summary["removed"] = len(stale)
        # A claims row under a path no file answers to is stale, under the same tripwire.
        for (path,) in conn.execute("SELECT DISTINCT path FROM claims").fetchall():
            if path not in seen:
                conn.execute("DELETE FROM claims WHERE path = ?", (path,))
    conn.commit()
    prune_vectors(conn)
    _registry()
    _changed()
    return summary


def upsert(conn: sqlite3.Connection, path: str) -> None:
    """Index one note right after a write, `claims` included, keyed on the canonical path.

    `folder.PENDING_FILE` is refused here too (every write passes here), and any old row of it removed."""
    note = store.read(path)
    if note.path.casefold() in (folder.PENDING_FILE.casefold(), folder.INDEX_FILE.casefold()):
        remove(conn, note.path)  # rows an older build indexed go with the refusal
        conn.commit()
        return
    conn.execute(_UPSERT, _row(note))
    _reindex_claims(conn, note.path, note)
    conn.commit()
    if registry_mod.is_registry_input(note.path):
        _registry()
    _changed()


def prune_vectors(conn: sqlite3.Connection) -> int:
    """Drop meaning vectors no live claim's text has any more: a forgotten fact keeps none. Returns how many."""
    with conn:
        return conn.execute("DELETE FROM claim_vectors WHERE text_key NOT IN (SELECT text_key FROM claims WHERE struck = 0)").rowcount


def remove(conn: sqlite3.Connection, path: str) -> None:
    conn.execute("DELETE FROM notes WHERE path = ?", (path,))
    conn.execute("DELETE FROM claims WHERE path = ?", (path,))
    conn.commit()
    prune_vectors(conn)
    if registry_mod.is_registry_input(path):
        _registry()
    _changed()


def _registry() -> None:
    """Regenerate `INDEX.md`. Like `folder._settle`, a failure never undoes the write."""
    try:
        registry_mod.regenerate()
    except Exception as exc:                                              # noqa: BLE001
        print(f"  memory: {folder.INDEX_FILE} not regenerated ({type(exc).__name__}: {exc})")


def search(conn: sqlite3.Connection, query: str, *, limit: int = 5,
           origin: str | None = STORE_ORIGIN) -> list[Hit]:
    """bm25 over title, body and tags. `origin` defaults to the folder's own notes; `None` searches all."""
    match = escape_fts(query)
    if not match:
        return []
    # A non-positive limit is "no bound" to SQLite, so every search floors it.
    limit = max(1, limit)
    where, params = "", []
    if origin is not None:
        where, params = " AND notes.origin = ?", [origin]
    avg_len = conn.execute(
        f"SELECT COALESCE(AVG(LENGTH(body)), 0) FROM notes WHERE 1=1{where.replace('notes.', '')}",
        params).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT notes.id AS id, notes.path AS path, notes.title AS title,
               notes.body AS body, notes.origin AS origin,
               (bm25(notes_fts2, ?, ?, ?)
                * CASE WHEN LENGTH(notes.body) > 0 AND LENGTH(notes.body) < ?
                       THEN ? ELSE 1.0 END) AS score
        FROM notes_fts2
        JOIN notes ON notes.id = notes_fts2.rowid
        WHERE notes_fts2 MATCH ?{where}
        ORDER BY score
        LIMIT ?
        """,
        (*BM25_WEIGHTS, float(avg_len) * SUMMARY_LENGTH_SHARE, SUMMARY_LENGTH_PRIOR,
         match, *params, limit),
    ).fetchall()
    hits: list[Hit] = []
    for row in rows:
        note = Note(path=row["path"], title=row["title"], body=row["body"],
                    sha256="", bytes=len(row["body"]))
        hits.append(Hit(path=row["path"], title=row["title"], excerpt=note.excerpt,
                        score=float(row["score"]), note_id=row["id"], body=row["body"] or "",
                        origin=row["origin"] or ""))
    return hits


def _fold(name: str) -> str:
    """A name as the seal compares it: NFC and casefolded, as APFS/HFS+ open names; SQLite's `lower()` is ASCII only."""
    return unicodedata.normalize("NFC", name).casefold()


def _open_to(conn: sqlite3.Connection, exclude_paths: Sequence[str], claims: str) -> tuple[str, list[str]]:
    """SQL (and params) keeping out claims of `exclude_paths`, the notes a conversation may not read.

    For an area note that includes every claim belonging to the area (`claims.area`, `claims.parent`),
    so a sealed area is shut in the days it was said in too. Areas compare by `_fold`. "" for none."""
    if not exclude_paths:
        return "", []
    marks = ", ".join("?" * len(exclude_paths))
    cond, params = f"{claims}.path NOT IN ({marks})", list(exclude_paths)
    slugs = sorted({_fold(slug) for path in exclude_paths if (slug := claimid.area_of(path))})
    if slugs:
        conn.create_function("fold", 1, lambda value: _fold(value) if isinstance(value, str) else value, deterministic=True)
        areas = ", ".join("?" * len(slugs))
        cond += (f" AND fold({claims}.area) NOT IN ({areas}) AND {claims}.claim_id NOT IN "
                 f"(SELECT y.parent FROM claims y WHERE y.parent != '' AND y.kind = 'area' AND fold(y.area) IN ({areas}))")
        params += [*slugs, *slugs]
    return cond, params


def open_clause(conn: sqlite3.Connection, exclude_paths: Sequence[str], claims: str = "claims") -> tuple[str, list[str]]:
    """`_open_to` as an ` AND ...` clause for a WHERE that already holds a condition."""
    cond, params = _open_to(conn, exclude_paths, claims)
    return (f" AND {cond}" if cond else ""), params


def hidden_lines(conn: sqlite3.Connection, path: str, exclude_paths: Sequence[str]) -> frozenset[int]:
    """The 1-based lines of note `path` that `exclude_paths` blank; `path` matched by `_fold` when not spelt as indexed."""
    cond, params = _open_to(conn, exclude_paths, "claims")
    if not cond:
        return frozenset()
    if conn.execute("SELECT 1 FROM claims WHERE path = ? LIMIT 1", (path,)).fetchone():
        spellings = [path]
    else:
        key = _fold(path)
        spellings = [row[0] for row in conn.execute("SELECT DISTINCT path FROM claims") if _fold(row[0]) == key]
    if not spellings:
        return frozenset()
    named = ", ".join("?" * len(spellings))
    return frozenset(r[0] for r in conn.execute(f"SELECT line_no FROM claims WHERE path IN ({named}) AND NOT ({cond})", (*spellings, *params)))


#: Whether a search reads claims' own model-written keys by default; a claim found only by them
#: ranks after every claim the owner's words found.
OWN_KEYS_WEIGHT = 1.0


def search_claims(conn: sqlite3.Connection, query: str, *, limit: int = 5,
                  exclude_path: str | None = None, rare_pct: int | None = None,
                  keys_weight: float = 1.0, own_keys_weight: float | None = None, stale_before: str | None = None,
                  exclude_paths: Sequence[str] = (), history: bool = False,
                  since: str | None = None, until: str | None = None) -> list[ClaimHit]:
    """bm25 over claim text, the unit a turn is handed. A struck claim never hits.

    Ties break newest day, newest `as_of`, latest line. `exclude_path(s)` leave notes out in the query, so
    they cannot use up `limit`. `keys_weight` weights the note keys; `own_keys_weight` > 0 also reads the
    claims' own keys, ranked after every text hit. `stale_before` sinks a stale `fast` note's claims.
    `rare_pct` is the relevance floor: a hit matches two terms (one for a one-term query) or a rare term.
    `history` lets a superseded claim hit, with its successor (`_successor`). `since`/`until` keep only
    claims dated inside, inclusive."""
    terms = query_terms(query)
    if not terms:
        return []
    limit = max(1, limit)
    where, params = "", []
    if exclude_path:
        where, params = " AND claims.path != ?", [exclude_path]
    leave_out, args = open_clause(conn, exclude_paths)
    where, params = where + leave_out, params + args
    if since or until:
        where += " AND COALESCE(claims.day, claims.as_of) BETWEEN ? AND ?"
        params += [since or "", until or "9999"]
    eligible = _ELIGIBLE[history]
    own = OWN_KEYS_WEIGHT if own_keys_weight is None else float(own_keys_weight)
    floor = _floor(conn, terms, rare_pct, eligible, own_keys=own > 0) if rare_pct is not None else None
    stems = _stems(terms) if floor is not None else {}
    cursor = conn.execute(
        f"""
        SELECT claims.id AS id, claims.path AS path, claims.line_no AS line_no,
               claims.day AS day, claims.text AS text, claims.source AS source,
               COALESCE(notes.title, '') AS title,
               claims.as_of AS as_of, bm25(claims_fts, 1.0, ?) AS score,
               COALESCE(claims.volatility = 'fast' AND claims.as_of < ?, 0) AS stale,
               claims.area AS area, claims.volatility = 'fast' AS fast,
               claims.struck AS struck, claims.struck_on AS struck_on, claims.successor_id AS successor_id
        FROM claims_fts
        JOIN claims ON claims.id = claims_fts.rowid
        LEFT JOIN notes ON notes.path = claims.path
        WHERE claims_fts MATCH ? AND {eligible}{where}
        ORDER BY stale, score, COALESCE(day, as_of) DESC, as_of DESC, line_no DESC
        """,
        (float(keys_weight), stale_before, escape_fts(query), *params),
    )
    rows = list(cursor)
    if own > 0:
        seen = {r["id"] for r in rows}
        rows += [r for r in conn.execute(
            f"""
            SELECT claims.id AS id, claims.path AS path, claims.line_no AS line_no,
                   claims.day AS day, claims.text AS text, claims.source AS source,
                   COALESCE(notes.title, '') AS title,
                   claims.as_of AS as_of, bm25(claim_keys_fts) AS score,
                   COALESCE(claims.volatility = 'fast' AND claims.as_of < ?, 0) AS stale,
                   claims.area AS area, claims.volatility = 'fast' AS fast,
                   claims.struck AS struck, claims.struck_on AS struck_on, '' AS successor_id, 1 AS via_keys
            FROM claim_keys_fts
            JOIN claims ON claims.id = claim_keys_fts.rowid
            LEFT JOIN notes ON notes.path = claims.path
            WHERE claim_keys_fts MATCH ? AND claims.struck = 0{where}
            ORDER BY stale, score, COALESCE(day, as_of) DESC, as_of DESC, line_no DESC
            """, (stale_before, escape_fts(query), *params)) if r["id"] not in seen]
    out: list[ClaimHit] = []
    for r in rows:
        via_keys = "via_keys" in r.keys()
        matched = () if floor is None else tuple(t for t in terms if r["id"] in floor[0][t] or (via_keys and r["id"] in floor[2][t]))
        # A claim found by its keys alone never rides on one rare word: a model's paraphrase must match two of the question's words (one, for a one-word question).
        rare = set() if via_keys else floor[1] if floor is not None else set()
        if floor is not None and not _passes(matched, rare, len(set(stems.values())), stems):
            continue
        successor = _successor(conn, r, exclude_paths) if r["struck"] else None
        if r["struck"] and successor is None:
            continue
        old = {} if r["struck"] else replaced_fields(conn, r["id"], exclude_paths)
        out.append(ClaimHit(path=r["path"], line_no=r["line_no"], day=r["day"], text=r["text"],
                            source=r["source"] or "", score=float(r["score"]),
                            title=r["title"], terms=matched, as_of=r["as_of"] or "",
                            stale=bool(r["stale"]), area=r["area"] or "", fast=bool(r["fast"]),
                            struck_on=r["struck_on"] or "", successor=successor[0] if successor else "", successor_path=successor[1] if successor else "",
                            **old,
                            via_keys=via_keys))
        if len(out) >= limit:
            break
    return out


#: The rows a claim search may return, without history and with it: a live claim, or also a superseded one (`fate`). A forgotten claim is neither.
_ELIGIBLE = {False: "claims.struck = 0", True: f"(claims.struck = 0 OR claims.fate = '{fate_mod.SUPERSEDED}')"}

#: How many live claims that share its words a superseded claim's successor is chosen from.
_SUCCESSOR_POOL = 10


def _replaced(conn: sqlite3.Connection, claim_row_id: int, exclude_paths: Sequence[str]) -> tuple[str, str | None, str] | None:
    """`(text, struck_on, chat)` of the struck claim a live claim replaced, as its strike names it (`successor_id`), or `None`; never from a sealed note, and never words that
    were a page's or a tool's: they would ride on the live line with none of their own label."""
    leave_out, args = open_clause(conn, exclude_paths, "p")
    row = conn.execute(
        "SELECT p.text, p.struck_on, p.changed_in FROM claims c JOIN claims p ON p.struck = 1 AND p.fate = ? AND p.successor_id != '' "
        f"AND p.successor_id IN (c.claim_id, c.parent) WHERE c.id = ? AND p.source NOT LIKE '[tainted-derived]%' AND p.source NOT LIKE '[outside]%'{leave_out} "
        "ORDER BY p.struck_on DESC LIMIT 1",
        (fate_mod.SUPERSEDED, claim_row_id, *args)).fetchone()
    return (row[0], row[1], row[2]) if row else None


def replaced_fields(conn: sqlite3.Connection, claim_row_id: int, exclude_paths: Sequence[str] = ()) -> dict[str, str]:
    """`ClaimHit`'s `replaces`, `changed_on` and `changed_in` for the live claim with this row id; empty for one that replaced nothing. Every search reads it here, so the way a
    hit is found (words, meaning, date) changes nothing in what it says it replaced."""
    old = _replaced(conn, claim_row_id, exclude_paths)
    return {"replaces": old[0], "changed_on": old[1] or "", "changed_in": old[2]} if old else {}


def _successor(conn: sqlite3.Connection, struck: sqlite3.Row, exclude_paths: Sequence[str]) -> tuple[str, str] | None:
    """`(text, path)` of the live claim that replaced `struck`, or `None`.

    The claim its strike names (`successor_id`), and none when that one cannot be shown; for an older strike that names none, picked from the owner's related
    live claims dated up to the strike. Never a sealed or doubtful claim."""
    leave_out, args = open_clause(conn, exclude_paths)
    if struck["successor_id"]:
        named = conn.execute(
            f"SELECT text, path, source FROM claims WHERE struck = 0 AND (claim_id = ? OR parent = ?){leave_out} ORDER BY claim_id = ? DESC LIMIT 1",
            (struck["successor_id"], struck["successor_id"], *args, struck["successor_id"])).fetchone()
        # A successor the strike names but this reader may not see (sealed, gone, not live, doubtful) is no successor: a guess by words could show another claim in its place.
        if named is None or lineage_mod.of(named["source"] or "") in (lineage_mod.OUTSIDE, lineage_mod.DERIVED):
            return None
        return named["text"], named["path"]
    match = escape_fts(struck["text"])
    if not match:
        return None
    rows = conn.execute(
        f"""
        SELECT claims.text AS text, claims.path AS path, claims.source AS source FROM claims_fts JOIN claims ON claims.id = claims_fts.rowid
        WHERE claims_fts MATCH ? AND claims.struck = 0 AND COALESCE(claims.day, claims.as_of) BETWEEN ? AND ?{leave_out}
        ORDER BY COALESCE(claims.day, claims.as_of) DESC, bm25(claims_fts, 1.0, 0.0) LIMIT ?
        """, (match, struck["day"] or "", struck["struck_on"] or "", *args, _SUCCESSOR_POOL)).fetchall()
    return next(((row["text"], row["path"]) for row in rows
                 if lineage_mod.of(row["source"] or "") not in (lineage_mod.OUTSIDE, lineage_mod.DERIVED) and claimtext.related(struck["text"], row["text"])), None)


def _floor(conn: sqlite3.Connection, terms: list[str], rare_pct: int, eligible: str = _ELIGIBLE[False], *,
           own_keys: bool = True) -> tuple[dict[str, set[int]], set[str], dict[str, set[int]]]:
    """Per term: claim ids matched by text or note keys, the rare terms, and claim ids matched by own keys.

    Porter-stemmed document frequency over live claims; a note's key counts once per note. Own keys never
    make a term rare and never add to a text hit."""
    live = conn.execute("SELECT COUNT(*) FROM claims WHERE struck = 0").fetchone()[0]
    most = max(1, live * rare_pct // 100)
    sql = ("SELECT claims.id, claims.path FROM claims_fts JOIN claims ON claims.id = "
           f"claims_fts.rowid WHERE claims_fts MATCH ? AND {eligible}")
    own_sql = ("SELECT claims.id FROM claim_keys_fts JOIN claims ON claims.id = claim_keys_fts.rowid "
               "WHERE claim_keys_fts MATCH ? AND claims.struck = 0")
    ids: dict[str, set[int]] = {}
    own: dict[str, set[int]] = {}
    freq: dict[str, int] = {}
    for t in terms:
        matched = escape_fts(t)
        in_text = {r[0] for r in conn.execute(sql, (f"text : {matched}",))}
        in_keys = {r[0]: r[1] for r in conn.execute(sql, (f"keys : {matched}",))}
        in_own = {r[0] for r in conn.execute(own_sql, (matched,))} if own_keys else set()
        ids[t] = in_text | set(in_keys)
        own[t] = in_own
        freq[t] = len(in_text) + len({p for i, p in in_keys.items() if i not in in_text})
    return ids, {t for t in terms if freq[t] <= most}, own


def _stems(terms: list[str]) -> dict[str, str]:
    """Each term's casefolded porter stem, from the index's own tokenizer."""
    scratch = sqlite3.connect(":memory:")
    try:
        scratch.execute("CREATE VIRTUAL TABLE s USING fts5(t, tokenize='porter')")
        scratch.execute("CREATE VIRTUAL TABLE v USING fts5vocab(s, 'row')")
        out: dict[str, str] = {}
        for t in terms:
            scratch.execute("DELETE FROM s")
            scratch.execute("INSERT INTO s(t) VALUES (?)", (t,))
            row = scratch.execute("SELECT term FROM v").fetchone()
            out[t] = row[0] if row else t.casefold()
        return out
    finally:
        scratch.close()


def _passes(matched: tuple[str, ...], rare: set[str], asked: int,
            stems: dict[str, str]) -> bool:
    """`asked` is distinct stems in the question; two matched terms with one stem count once."""
    words = len({stems.get(t, t.casefold()) for t in matched})
    return words >= min(2, asked) or any(t in rare for t in matched)


def question_words(query: str) -> tuple[int, Callable[[ClaimHit], int]]:
    """`(distinct question words, a function counting those a hit carries)`, counted as the floor counts."""
    terms = query_terms(query)
    stems = _stems(terms)
    return len(set(stems.values())), lambda hit: len({stems.get(t, t.casefold()) for t in hit.terms})


@functools.lru_cache(maxsize=1)
def _common() -> frozenset[bytes]:
    return privatemarks.common_list()[1]


def rare_words(query: str) -> Callable[[ClaimHit], int]:
    """How many non-generic question words a hit carries (generic: a common English word, or under four
    letters and not capitalised past the first word)."""
    @functools.cache
    def rare() -> dict[str, str]:
        terms = query_terms(query)
        stems = _stems(terms)
        common, first = _common(), next(iter(query.split()), "")

        def generic(term: str) -> bool:
            folded = term.casefold().encode()
            if len(folded) < 4:
                return term == term.casefold() or first.startswith(term)
            return folded in common or stems[term].encode() in common
        return {t: stems[t] for t in terms if not generic(t)}
    return lambda hit: len({rare()[t] for t in hit.terms if t in rare()})


def claim_paths(conn: sqlite3.Connection, *, exclude_path: str | None = None, exclude_paths: Sequence[str] = ()) -> list[str]:
    """Every note holding a live claim, uncapped, so "does any readable claim exist" is answered fully."""
    where, params = "claims.struck = 0", []
    if exclude_path:
        where += " AND claims.path != ?"
        params.append(exclude_path)
    leave_out, args = open_clause(conn, exclude_paths)
    return [r[0] for r in conn.execute(f"SELECT DISTINCT claims.path FROM claims WHERE {where}{leave_out}", (*params, *args))]


def person_notes(conn: sqlite3.Connection) -> list[Note]:
    """Every person note the index holds, read from the folder (`store.read`: its title and `aliases:`); one that cannot be read is left out."""
    notes = []
    for (path,) in conn.execute("SELECT DISTINCT path FROM notes WHERE path LIKE ?", (f"{claimid.PEOPLE_DIR}/%",)):
        try:
            notes.append(store.read(path))
        except (OSError, ValueError):
            continue
    return notes


def newest_claims(conn: sqlite3.Connection, *, limit: int,
                  exclude_path: str | None = None, exclude_paths: Sequence[str] = (),
                  since: str | None = None, until: str | None = None) -> list[ClaimHit]:
    """The most recent live claims, newest day then latest line; not a search.

    `exclude_path(s)`, `since` and `until` as in `search_claims`."""
    limit = max(1, limit)
    where, params = "claims.struck = 0", []
    if exclude_path:
        where += " AND claims.path != ?"
        params.append(exclude_path)
    leave_out, args = open_clause(conn, exclude_paths)
    where, params = where + leave_out, params + args
    if since or until:
        where += " AND COALESCE(claims.day, claims.as_of) BETWEEN ? AND ?"
        params += [since or "", until or "9999"]
    rows = conn.execute(
        f"""
        SELECT claims.id AS id, claims.path AS path, claims.line_no AS line_no, claims.day AS day,
               claims.text AS text, claims.source AS source,
               COALESCE(notes.title, '') AS title
        FROM claims
        LEFT JOIN notes ON notes.path = claims.path
        WHERE {where}
        ORDER BY COALESCE(claims.day, claims.as_of) DESC, claims.line_no DESC
        LIMIT ?
        """,
        (*params, limit),
    ).fetchall()
    return [ClaimHit(path=r["path"], line_no=r["line_no"], day=r["day"], text=r["text"],
                     source=r["source"] or "", score=0.0, title=r["title"], **replaced_fields(conn, r["id"], exclude_paths))
            for r in rows]


def count(conn: sqlite3.Connection, *, origin: str | None = None) -> int:
    if origin is None:
        return conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM notes WHERE origin = ?", (origin,)).fetchone()[0]


def note_identity(conn: sqlite3.Connection, ns: str, path: str) -> tuple[str | None, int | None]:
    """The (sha256, bytes) of one notes row: the loop's read seam (`core/agent/loop/replay.py`)."""
    row = conn.execute(
        "SELECT sha256, bytes FROM notes WHERE ns = ? AND path = ?", (ns, path)
    ).fetchone()
    if row is None:
        return None, None
    return row[0], int(row[1]) if row[1] is not None else None
