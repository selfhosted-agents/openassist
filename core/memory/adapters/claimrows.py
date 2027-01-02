"""The `claims` table read as `ClaimView`s (`SqlClaims`), and the folder and index behind the claim verbs (`FolderNotes`).

Pages run in `(day, path, line)` order, cut by row-value comparison, so a cursor survives a reindex. A verb
finds a claim by id in the index, then rereads it from its note: the file is the truth.
"""

from __future__ import annotations

import re
import sqlite3

from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.adapters import safe_write as sw
from core.memory.adapters import store
from core.memory.domain.fts import escape_fts, query_terms
from core.memory.app import areas, curate, pending
from core.memory.app.claim_actions import Changed, Located
from core.memory.claimverbs import ClaimGone, IndexBehind
from core.memory.domain import claimedit, claimid, lineage
from core.memory.domain.claimview import ClaimView, Key, RosterEntry, Scope, Totals, View
from core.types import MEMORY_NS

__all__ = ["OWNER_ACTOR", "DIGEST_ACTOR", "FolderNotes", "SqlClaims", "actor_of"]

_DAY = "COALESCE(c.day, '')"
#: Every read of a claim also reads the digest of its note.
_SELECT = (f"SELECT c.*, n.sha256 AS note_sha FROM claims c "
           f"LEFT JOIN notes n ON n.ns = '{MEMORY_NS}' AND n.path = c.path")

#: A view's condition on `claims c`. `recent` has none. The persona note is no tier of the page.
_SCOPE = {
    "pinned": "c.pinned = 1",
    "head": "c.kind = 'head' AND c.pinned = 0",
    "area": "c.kind = 'area' AND c.area = ?",
    "person": "c.kind = 'person' AND c.path = ?",
    "people": "c.kind = 'person'",
    "areas": "c.kind = 'area'",
    "days": "c.kind IN ('day', 'note')",
}



def _again(cut: str, *, people: bool) -> str:
    """The condition that a claim `c` is a fact a copy in the same listing (`cut`) already shows: a day's line with a filed copy and,
    with `people`, a person's copy of a line in the head. A copy the listing leaves out (a sealed area's) hides nothing."""
    copy = (f"EXISTS (SELECT 1 FROM claims f WHERE f.state = 'live' AND {cut.replace('c.', 'f.')} AND f.kind IN ('head', 'area', 'person') AND ")
    again = f"(c.kind = 'day' AND {copy}f.parent = c.claim_id))"
    if not people:
        return again
    return f"({again} OR (c.kind = 'person' AND c.parent != '' AND {copy}f.kind = 'head' AND f.parent = c.parent AND f.text_key = c.text_key)))"


#: How deep "built on" is followed; a longer chain is a loop or a mistake.
_DEPTH = 6
#: The scope of a listing that leaves nothing out.
_EVERYTHING = Scope((), inside=False)


def _view(row: sqlite3.Row, derived: int = 0, pin: str = "") -> ClaimView:
    return ClaimView(id=row["claim_id"], text=row["text"], source=row["source"] or "",
                     path=row["path"], line=row["line_no"], day=row["day"], kind=row["kind"],
                     area=row["area"] or None, pinned=bool(row["pinned"]), state=row["state"],
                     sha256=row["note_sha"] or "", parent=row["parent"] or "", derived=derived,
                     pin=pin)


def _in_areas(scope: Scope) -> tuple[str, list[str]]:
    """The condition that cuts a listing to a space's areas, or to everything else."""
    if not scope.areas:
        return ("0", []) if scope.inside else ("1", [])
    marks = ", ".join("?" * len(scope.areas))
    inside = f"(c.kind = 'area' AND c.area IN ({marks}))"
    return (inside if scope.inside else f"NOT {inside}"), list(scope.areas)


class SqlClaims:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def page(self, view: View, q: str, after: Key | None, limit: int,
             scope: Scope | None = None) -> list[ClaimView]:
        if view.name == "held":
            return _held(q, after, limit)
        where: list[str] = ["c.state = 'live'"]
        args: list[str | int] = []
        if view.name in _SCOPE:
            where.append(_SCOPE[view.name])
        if view.name == "area":
            args.append(view.arg)
        elif view.name == "person":
            try:
                args.append(folder.person_path(view.arg))
            except ValueError:      # a name with no letter or digit in it names no file
                return []
        cut, cut_args = _in_areas(scope or _EVERYTHING)
        where.append(cut)
        args.extend(cut_args)
        if view.name == "days" and not q:       # a search still finds the day's own line
            where.append(f"NOT {_again(cut, people=False)}")
            args.extend(cut_args)
        join = ""
        if q:
            match = escape_fts(q)
            if not match:
                return []
            join = "JOIN claims_fts ON claims_fts.rowid = c.id"
            where.append("claims_fts MATCH ?")
            args.append(match)
        if after:
            where.append(f"({_DAY}, c.path, c.line_no) < (?, ?, ?)")
            args.extend(after)
        rows = self._conn.execute(
            f"{_SELECT} {join} WHERE {' AND '.join(where)} "
            f"ORDER BY {_DAY} DESC, c.path DESC, c.line_no DESC LIMIT ?", (*args, limit)).fetchall()
        ids = [r["claim_id"] for r in rows]
        built, pins = self._built_on(ids), self._pins_of(ids)
        return [_view(r, built.get(r["claim_id"], 0), pins.get(r["claim_id"], "")) for r in rows]

    def _built_on(self, ids: list[str]) -> dict[str, int]:
        """How many live claims were built on each of `ids`."""
        if not ids:
            return {}
        marks = ", ".join("?" * len(ids))
        return {r[0]: r[1] for r in self._conn.execute(
            f"SELECT parent, COUNT(*) FROM claims WHERE state = 'live' AND parent IN ({marks}) "
            f"GROUP BY parent", ids)}

    def _pins_of(self, ids: list[str]) -> dict[str, str]:
        """The live pin copying each of `ids`; pins are few, so all are read and matched here."""
        if not ids:
            return {}
        wanted = set(ids)
        out: dict[str, str] = {}
        for r in self._conn.execute(
                "SELECT claim_id, source FROM claims WHERE pinned = 1 AND state = 'live'"):
            origin = claimedit.pin_origin(r["source"] or "")
            if origin in wanted:
                out[origin] = r["claim_id"]
        return out

    def derived_of(self, claim_id: str) -> list[ClaimView]:
        """Every live claim built on this one, transitively, nearest first, each once, to `_DEPTH`."""
        seen = {claim_id}
        level, out = [claim_id], []
        for _ in range(_DEPTH):
            if not level:
                break
            marks = ", ".join("?" * len(level))
            rows = self._conn.execute(
                f"{_SELECT} WHERE c.state = 'live' AND c.parent IN ({marks}) "
                f"ORDER BY {_DAY} DESC, c.path DESC, c.line_no DESC", level).fetchall()
            level = []
            for r in rows:
                if r["claim_id"] in seen:
                    continue
                seen.add(r["claim_id"])
                level.append(r["claim_id"])
                out.append(_view(r, pin=self._pins_of([r["claim_id"]]).get(r["claim_id"], "")))
        return out

    def totals(self, scope: Scope | None = None) -> Totals:
        """The live facts of the page's tiers, counted by label: one a tidy filed is counted once. The persona note is no tier."""
        cut, args = _in_areas(scope or _EVERYTHING)
        rows = self._conn.execute(f"SELECT c.source FROM claims c WHERE c.state = 'live' AND c.kind != 'persona' AND {cut} "
                                  f"AND NOT {_again(cut, people=True)}", args * 3)
        counts = {label: 0 for label in (*lineage.LABELS, lineage.UNLABELED)}
        total = 0
        for (source,) in rows:
            counts[lineage.of(source or "")] += 1
            total += 1
        return Totals(claims=total, own=counts[lineage.OWN], outside=counts[lineage.OUTSIDE],
                      tainted=counts[lineage.DERIVED], imported=counts[lineage.IMPORTED],
                      unlabeled=counts[lineage.UNLABELED])

    def at(self, path: str, line_no: int) -> ClaimView:
        """The claim on that line of that note, struck or not."""
        row = self._conn.execute(f"{_SELECT} WHERE c.path = ? AND c.line_no = ?",
                                 (path, line_no)).fetchone()
        if row is None:     # `memory reindex` heals it
            raise IndexBehind(f"{path}:{line_no} is not in the claim index")
        return _view(row)

    def pin_of(self, origin_id: str) -> ClaimView | None:
        """The live pin whose source carries `origin_id`, if there is one."""
        row = self._conn.execute(
            f"{_SELECT} WHERE c.pinned = 1 AND c.state = 'live' AND c.source LIKE ?",
            (f"%{claimedit.PIN_MARK}{origin_id},%",)).fetchone()
        return _view(row) if row else None

    def roster(self, kind: str) -> list[RosterEntry]:
        """The areas or people holding a live claim; an area carries its banner."""
        name = claimid.area_of if kind == "area" else claimid.person_of
        rows = self._conn.execute(
            "SELECT path, COUNT(*) AS n, MAX(COALESCE(as_of, day)) AS as_of, "
            "MAX(as_of) AS noted, MAX(volatility) AS volatility FROM claims "
            "WHERE kind = ? AND state = 'live' GROUP BY path ORDER BY path", (kind,))
        return [RosterEntry(name(r["path"]), r["n"], r["as_of"],
                            areas.confirmed(r["volatility"], r["noted"]) if kind == "area" else "")
                for r in rows]


def _held(q: str, after: Key | None, limit: int) -> list[ClaimView]:
    """The live lines of `PENDING-HEAD.md`, labelled as a keep would stamp them; read here, as it is never indexed."""
    lines = folder.claims(folder.PENDING_FILE)
    ids = dict(zip((c.line_no for c in lines),
                   claimid.claim_ids(folder.PENDING_FILE, [c.text for c in lines]), strict=True))
    terms = [t.casefold() for t in query_terms(q)] if q else []
    out = []
    for h in pending.held():
        if h.line not in ids:       # the file moved between the two reads
            continue
        area = h.kind.removeprefix("area ") if h.kind.startswith("area ") else None
        stamped = lineage.stamp(f"curation, from {h.source_path}", h.lineage)
        view = ClaimView(id=ids[h.line], text=h.claim, source=f"{stamped}, {h.day}",
                         path=folder.PENDING_FILE, line=h.line, day=h.day,
                         kind="area" if area else "person" if h.kind.startswith(
                             pending.PERSON_KIND) else "head", area=area, state="held")
        if (not terms or any(t in view.text.casefold() for t in terms)) \
                and (after is None or view.key < after):
            out.append(view)
    return sorted(out, key=lambda v: v.key, reverse=True)[:limit]


#: A file name holds 255 bytes: a longer stem fails at `open()` as a 500, so a name is refused first.
_STEM_MAX = 200

#: The actor of every write the owner's page makes: `MEMORY.md` admits it (`folder.MEMORY_WRITERS`).
OWNER_ACTOR = "owner:api"
#: The actor of a write the digest's Undo and That's wrong make, ending in the owner's word for it (`fate.UNDONE`, `fate.WRONG`): `agreement` counts a claim put back by it.
DIGEST_ACTOR = "owner:digest"


def actor_of(why: str) -> str:
    """Who writes: the owner's page, or the owner through the digest when `why` is their word for the act."""
    return f"{DIGEST_ACTOR}:{why}" if why else OWNER_ACTOR


#: The day note a promoted claim says it came from (`curate._promote`'s source: `curation, from memory/<day>.md`).
_PROMOTED_FROM = re.compile(r"\bfrom (?P<path>memory/\d{4}-\d{2}-\d{2}\.md)\b")


class FolderNotes:
    def __init__(self, conn: sqlite3.Connection, actor: str = OWNER_ACTOR) -> None:
        self._conn = conn
        self._rows = SqlClaims(conn)
        self._actor = actor

    def locate(self, claim_id: str, *, struck: bool = False) -> Located:
        """Index a note edited outside the app before looking in it: the file wins."""
        row = self._conn.execute(
            "SELECT path FROM claims WHERE claim_id = ? AND state = ?", (claim_id, "superseded" if struck else "live")).fetchone()
        if row is not None:
            path = row["path"]
            sha, block, body = sw.read_for_write(path)
            if index_mod.note_identity(self._conn, MEMORY_NS, path)[0] != sha:
                index_mod.upsert(self._conn, path)
            note = block + body
            found = folder.claims(path, note)
            pins = claimid.pins_of(path, note)
            ids = claimid.claim_ids(path, [c.text for c in found],
                                    [c.line_no in pins for c in found])
            live = tuple((c.line_no, c.text) for c in found if not c.struck)
            for claim, cid in zip(found, ids, strict=True):
                if cid == claim_id and claim.struck == struck:
                    return Located(path, claim.line_no, claim.text, claim.source, sha, note, live, claim.struck_why)
        raise ClaimGone(claim_id)

    def origins(self, at: Located) -> list[str]:
        """The day-note line a promotion's id names, else the live lines the copy says as curate matches a copy to its day (`curate.ECHO_AT`)."""
        found = _PROMOTED_FROM.search(at.source)
        if found is None:
            return []
        claims = folder.claims(found["path"])
        ids = claimid.claim_ids(found["path"], [c.text for c in claims])
        day = [(cid, c) for cid, c in zip(ids, claims, strict=True) if not c.struck]
        parent = claimedit.parent_of(at.source)
        return [cid for cid, _ in day if cid == parent] or [cid for cid, c in day if curate.containment(at.text, c.text) >= curate.ECHO_AT]

    def read(self, path: str) -> tuple[str, str]:
        sha, block, body = sw.read_for_write(path)
        if sha == sw.NEW_FILE:
            if path == folder.MEMORY_FILE:
                return sha, f"{folder.MEMORY_HEADING}\n"
            if slug := claimid.area_of(path):
                return sha, store.render_block(areas.new_meta(slug, folder.today())) \
                    + areas.new_body(slug)
        return sha, block + body

    def write(self, path: str, text: str, *, expect: str, trace_id: str) -> None:
        try:
            if expect == sw.NEW_FILE and claimid.area_of(path):    # opens with `read`'s frontmatter
                block, body = sw.split_frontmatter(text)
                sw.safe_write(path, expected_sha256=expect, body=body, block=block or None,
                              trace_id=trace_id, actor=self._actor)
                folder.settle(self._conn, path)
            else:
                folder.write(self._conn, path, text, actor=self._actor, trace_id=trace_id,
                             expected_sha256=expect)
        except sw.Diverged as exc:
            raise Changed(expect, exc.found or sw.NEW_FILE) from exc

    def target(self, *, area: str, person: str) -> tuple[str, str]:
        """A new area note only for a slug on `areas.slugs()` (or an existing note); a stem past `_STEM_MAX` is none."""
        if len(folder.file_stem(person or area)) > _STEM_MAX:
            raise ValueError("that name is too long to be a note's name")
        if person:
            return folder.person_path(person), f"# {person.strip()}"
        slug = folder.file_stem(area)
        path = areas.path_of(slug)
        if not slug:
            raise ValueError(f"{area!r} is not a usable area name")
        if slug not in areas.slugs(self._conn) and sw.read_for_write(path)[0] == sw.NEW_FILE:
            raise ValueError(f"{slug!r} is not one of the areas ({', '.join(areas.slugs(self._conn))})")
        return path, areas.CLAIMS_HEADING

    def refuse_secret(self, text: str) -> None:
        """`folder.append_claim`'s check: a credential-shaped claim is not written, whoever asks."""
        if curate.is_sensitive(text):
            raise folder.SensitiveClaim("that reads like a secret (a password, key or token), not "
                                        "a fact worth keeping; it is not written")

    def view_at(self, path: str, line_no: int) -> ClaimView:
        """Read the index only once it holds the note as written; a failed pass leaves stale rows."""
        if index_mod.note_identity(self._conn, MEMORY_NS, path)[0] != sw.read_for_write(path)[0]:
            raise IndexBehind(f"the claim index does not hold {path} as it is on disk: "
                              "`openassist memory reindex` rebuilds the index from the notes")
        return self._rows.at(path, line_no)

    def day_note(self) -> tuple[str, str]:
        day = folder.today()
        return folder.daily_path(day), f"# {day}"

    def pin_of(self, origin_id: str) -> ClaimView | None:
        return self._rows.pin_of(origin_id)

    def derived_of(self, claim_id: str) -> list[ClaimView]:
        return self._rows.derived_of(claim_id)

    def today(self) -> str:
        return folder.today()
