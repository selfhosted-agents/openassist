"""The meaning arm's store: one vector per claim text in `claim_vectors`, ranked with sqlite-vec's scalar distance.

A plain table, not a `vec0` virtual table: a virtual table breaks any process that has not loaded the
extension, and a brute-force scan is the whole index at one owner's size. The extension loads per
connection, here only; without it the digest ranks by keyword alone.

Keyed by the claim's text (`claimid.text_key`), model and width, so a reindex or move keeps vectors; only
the owner's current model and width are read, and old sets are dropped (`keep_only`). Unit float32, and
never leave `openassist.db`: they are the owner's text in another form.
"""

from __future__ import annotations

import sqlite3
import struct
from collections.abc import Iterable, Sequence

from core.memory.adapters import index
from core.memory.adapters.index import ClaimHit
from core.types import now_ms

__all__ = ["ExtensionUnavailable", "availability", "pack", "put", "stored_dim", "missing", "coverage", "prune", "keep_only", "clear", "nearest"]


class ExtensionUnavailable(RuntimeError):
    """sqlite-vec did not load: a missing wheel, or an interpreter built without loadable extensions. Not a stopped embedder."""


def _load(conn: sqlite3.Connection) -> None:
    """Load sqlite-vec onto `conn` once, or raise `ExtensionUnavailable` naming which of the two causes it was."""
    try:
        conn.execute("SELECT vec_version()").fetchone()
        return
    except sqlite3.OperationalError:
        pass
    try:
        import sqlite_vec
    except ImportError as exc:
        raise ExtensionUnavailable("the sqlite-vec package is not installed in this interpreter") from exc
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
    except (AttributeError, sqlite3.OperationalError) as exc:
        raise ExtensionUnavailable(f"this interpreter's SQLite cannot load extensions ({exc})") from exc
    finally:
        try:
            conn.enable_load_extension(False)
        except (AttributeError, sqlite3.Error):
            pass


def availability(conn: sqlite3.Connection) -> str:
    """`""` when the vector arm can run on `conn`, else the one sentence that says why not."""
    try:
        _load(conn)
    except ExtensionUnavailable as exc:
        return str(exc)
    return ""


def pack(vector: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _checked(vector: Sequence[float], dim: int) -> bytes:
    if len(vector) != dim:
        raise ValueError(f"a vector of width {len(vector)} is not comparable with the width {dim} the arm is set to")
    return pack(vector)


def put(conn: sqlite3.Connection, rows: Iterable[tuple[str, Sequence[float]]], *, model: str, dim: int) -> None:
    """Keep `(text_key, vector)` for `model` at `dim`, replacing a vector already kept under the key. A vector of another width is refused."""
    at = now_ms()
    with conn:
        conn.executemany("INSERT OR REPLACE INTO claim_vectors (text_key, model, dim, vec, embedded_ms) VALUES (?, ?, ?, ?, ?)",
                         [(key, model, dim, _checked(vector, dim), at) for key, vector in rows])


def stored_dim(conn: sqlite3.Connection, model: str, at_most: int) -> int | None:
    """The widest kept width for `model` within `at_most`, or None; a lowered cap finds nothing until re-embedded."""
    row = conn.execute("SELECT MAX(dim) FROM claim_vectors WHERE model = ? AND dim <= ?", (model, at_most)).fetchone()
    return int(row[0]) if row and row[0] else None


def missing(conn: sqlite3.Connection, *, model: str, dim: int, limit: int) -> list[tuple[str, str]]:
    """`(text_key, text)` of up to `limit` distinct live claim texts that `model` at `dim` has not embedded, newest day first: what `core.jobs.embed` does next."""
    return [(key, text) for key, text in conn.execute(
        "SELECT c.text_key, c.text FROM claims c WHERE c.struck = 0 AND c.text_key != '' "
        "AND NOT EXISTS (SELECT 1 FROM claim_vectors v WHERE v.text_key = c.text_key AND v.model = ? AND v.dim = ?) "
        "GROUP BY c.text_key ORDER BY MAX(COALESCE(c.day, c.as_of, '')) DESC LIMIT ?", (model, dim, max(0, limit)))]


def coverage(conn: sqlite3.Connection, *, model: str, dim: int) -> tuple[int, int]:
    """`(live claim texts with a vector, live claim texts)`."""
    row = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(EXISTS (SELECT 1 FROM claim_vectors v WHERE v.text_key = t.text_key AND v.model = ? AND v.dim = ?)), 0) "
        "FROM (SELECT DISTINCT text_key FROM claims WHERE struck = 0 AND text_key != '') t", (model, dim)).fetchone()
    return int(row[1]), int(row[0])


def prune(conn: sqlite3.Connection) -> int:
    """`index.prune_vectors`: the vectors no live claim says the text of any more. Returns how many."""
    return index.prune_vectors(conn)


def keep_only(conn: sqlite3.Connection, *, model: str, dim: int) -> int:
    """Drop every vector that is not `model`'s at `dim`: what a model or width change leaves behind, which no turn ranks by any more. Returns how many."""
    with conn:
        return conn.execute("DELETE FROM claim_vectors WHERE NOT (model = ? AND dim = ?)", (model, dim)).rowcount


def clear(conn: sqlite3.Connection, *, model: str | None = None) -> int:
    """Drop every vector, or those of one model: `memory reindex --force` starts the set over. A model or width change does not need it (`keep_only`)."""
    with conn:
        if model is None:
            return conn.execute("DELETE FROM claim_vectors").rowcount
        return conn.execute("DELETE FROM claim_vectors WHERE model = ?", (model,)).rowcount


def nearest(conn: sqlite3.Connection, vector: Sequence[float], *, model: str, dim: int, limit: int, exclude_path: str | None = None,
            exclude_paths: Sequence[str] = (), stale_before: str | None = None, since: str | None = None, until: str | None = None) -> list[tuple[ClaimHit, float]]:
    """`(claim, cosine)` of the `limit` live claims nearest `vector`, best first; none without the extension.

    Exclusions apply in the query; `stale_before`, `since`, `until` as in `search_claims`."""
    blob = _checked(vector, dim)
    if availability(conn):
        return []
    where, params = "", []
    if exclude_path:
        where, params = " AND c.path != ?", [exclude_path]
    leave_out, args = index.open_clause(conn, exclude_paths, "c")
    where, params = where + leave_out, params + args
    if since or until:
        where += " AND COALESCE(c.day, c.as_of) BETWEEN ? AND ?"
        params += [since or "", until or "9999"]
    rows = conn.execute(
        f"""
        SELECT top.id, c.path, c.line_no, c.day, c.text, c.source, COALESCE(n.title, ''), c.as_of, c.area, c.volatility = 'fast',
               COALESCE(c.volatility = 'fast' AND c.as_of < ?, 0), 1.0 - top.d
        FROM (SELECT c.id AS id, vec_distance_cosine(v.vec, ?) AS d
              FROM claims c JOIN claim_vectors v ON v.text_key = c.text_key AND v.model = ? AND v.dim = ?
              WHERE c.struck = 0{where} ORDER BY d LIMIT ?) top
        JOIN claims c ON c.id = top.id LEFT JOIN notes n ON n.path = c.path ORDER BY top.d
        """, (stale_before, blob, model, dim, *params, max(1, limit))).fetchall()
    return [(ClaimHit(path=path, line_no=line_no, day=day, text=text, source=source or "", score=0.0, title=title, as_of=as_of or "", stale=bool(stale),
                      area=area or "", fast=bool(fast), **index.replaced_fields(conn, row_id, exclude_paths)), float(similarity))
            for row_id, path, line_no, day, text, source, title, as_of, area, fast, stale, similarity in rows]
