"""Curation: the scheduled job that turns a day's claims into what is durable.

It reads one day's note and the people files, and changes only `MEMORY.md`, a person's file and an
area note: it promotes a claim (tagged with its source day), strikes a claim a newer one supersedes, and
opens `memory/people/<name>.md` when the day names a person twice. It never touches a daily note and
never removes a `MEMORY.md` line: every fact stays, struck or live.

Checks between the model's plan and the file: the secret shape (`is_sensitive`, first, never written
anywhere, the decision row carries `SENSITIVE_PLACEHOLDER`); grounding (`grounded` + `faithful`, so the
model's text says no more than its source); the echo (`ECHO_AT`); the forget (a claim struck on or
after the day is not promoted again); the private value (held for the owner's card); and placement.

The model is the jobs' asker; no model is `NO_MODEL`, an unusable answer sets `failed`, and a recipe whose
bytes do not match the policy pin is `RECIPE_REFUSED`. A promotion past `MEMORY_CAP_BYTES` is
`held-for-space`; one consolidation pass then runs, and still over the cap the run says `MEMORY_FULL`
rather than trimming the head. Every write is a compare-and-swap through `folder`; a lost race is
`dropped-diverged`. `Curated.decisions` is the per-claim record `/memory/changes` shows.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from core.memory.app import areas as areas_mod
from core.memory import ports
from core.memory.app import candidates as candidates_mod
from core.memory.domain import caps as caps_mod
from core.memory.domain import changes as changes_mod
from core.memory.domain import claimedit as claimedit_mod
from core.memory.domain import claimid as claimid_mod
from core.memory.domain import claimtext
from core.memory.domain import fate as fate_mod
from core.memory.adapters import clock
from core.memory.adapters import folder
from core.memory.domain import lineage as lineage_mod
from core.memory.domain import memcap as memcap_mod
from core.memory.app import pending as pending_mod
from core.memory.domain import personfile as personfile_mod
from core.memory.domain.shapes import LEFT_OVER
from core.memory.app import proposal
from core.memory.adapters import safe_write as sw
from core.memory.adapters import snapshot as snapshot_mod
from core.memory.app.pending import PENDING_HELD
from core.skills import bundled as bundled_mod

#: The claim-text tests live in `core.memory.domain.claimtext`; re-exported here for callers.
containment = claimtext.containment
content_share = claimtext.content_share
faithful = claimtext.faithful
grounded = claimtext.grounded
related = claimtext.related
#: The ask seam's names, re-exported for callers.
parse_json_object = proposal.parse_json_object
usable_list = proposal.usable_list
call_failed = proposal.call_failed
#: Old private names kept: `tests/memory/test_memory_caps.py` reads `curate._over_cap()`.
_over_cap = memcap_mod.over_cap
_would_exceed_cap = memcap_mod.would_exceed_cap

__all__ = ["Curated", "curate", "recipe", "RECIPE_REFUSED", "ECHO_AT", "CLAIM_IN_QUOTE_AT",
           "MEMORY_CAP_BYTES", "NO_MODEL", "PRIVATE_KIND", "UNUSABLE", "MEMORY_FULL", "SENSITIVE_PLACEHOLDER", "PENDING_HELD", "call_failed",
           "containment", "content_share", "faithful", "grounded", "is_sensitive",
           "parse_json_object", "related", "usable_list"]

#: A candidate whose content words `MEMORY.md` already holds at this share is an echo.
ECHO_AT = 0.90
CLAIM_IN_QUOTE_AT = claimtext.CLAIM_IN_QUOTE_AT
#: `MEMORY.md` never exceeds this; `caps.caps()["memory_md_bytes"]` overrides it at the read sites.
MEMORY_CAP_BYTES = 32 * 1024
#: What a run says when there is no local model to curate with.
NO_MODEL = "nothing curated: no local model"
#: What a run says when the local model answered with something that is not the JSON asked for.
UNUSABLE = proposal.UNUSABLE["curate"]
#: What a run says when `MEMORY.md` is still over its cap after the consolidation pass.
MEMORY_FULL = "MEMORY.md is full — consolidate by hand"
#: Recorded in place of a `dropped-sensitive` claim, so the record does not store the secret.
SENSITIVE_PLACEHOLDER = "[dropped: shaped like a credential]"
#: Why a pin a pin above it repeats word for word was struck (`_strike_repeated_pins`).
REPEAT_PIN = fate_mod.REPEAT_PIN
#: The kind a promotion carrying a private value (`candidates.private_value`) is held as: a `promote`, so the owner's Keep files it.
PRIVATE_KIND = "promote (private value)"
#: At most this many facts newly filed or held per run; each new one past it gets a `dropped-beyond-cap` decision.
#: `caps.caps()["facts_per_day"]` overrides it at `curate`'s read site.
MAX_PROMOTIONS = 12

_WS = re.compile(r"\s+")

_SECRET_WORDS = (r"password|passwd|passcode|passphrase|pwd|pw|pin|login|api[ -]?key|secret|"
                 r"token|private key")
#: Words ordinary prose goes on with after "the password is". Not a dictionary: a common password
#: or a spelled number must still refuse (`tests/memory/test_spelled_pin.py`).
_COMMON_WORDS = frozenset("""
    a an the this that these those my your his her its our their some any no every each all
    both either neither another other same such what which whose it i me you he she we they
    them him us someone something nothing anything everything
    in on at to for from with without by of under behind inside outside above below beside
    near into onto over after before since until about via per through across against along
    among around between beyond during except like off out up down within
    and or but so then because if as than though although unless while when where whether
    how why who is was are were be been being has have had do does did will would can could
    should must may might shall
    not never now still always also just only already usually often sometimes rarely
    probably definitely currently actually really very quite too again once soon later
    yesterday today tomorrow daily weekly monthly yearly annually automatically manually
    here there elsewhere nowhere somewhere almost exactly more less much many
    changed rotated reset renewed refreshed revoked expired expiring expires updated stored
    kept saved written taped hidden noted recorded listed printed shared sent emailed synced
    managed handled generated issued created set required needed used meant supposed known
    encrypted hashed protected locked unlocked disabled enabled active inactive valid invalid
    wrong correct different identical long short strong weak secure insecure simple easy
    hard good bad fine okay safe unsafe missing lost forgotten gone broken working blank
    empty due available unavailable optional mandatory temporary permanent new old current
    previous next last first tied linked attached bound scoped limited restricted
    leaked texted mailed messaged posted exposed compromised stolen given told typed entered
    copied pasted found
    changing rotating resetting renewing refreshing revoking updating storing keeping saving
    writing hiding printing sharing sending emailing texting mailing syncing leaking getting
    going
    """.split())
_COMMON_ALT = "|".join(sorted(_COMMON_WORDS, key=len, reverse=True))
#: A label, a connector, then a value ("the wifi password is X", "api key: X"). The value is prose only
#: when it is a common word and the sentence goes on past it; after a colon the next word must be
#: common too. Only the first word after the connector is read: a passphrase opening with a common
#: word passes, a known gap pinned by `tests/memory/test_spelled_pin.py`.
_SECRET_LABEL = re.compile(
    rf"\b({_SECRET_WORDS})\b\s*(?:is|was|:|=)\s*"
    r"(?:(?:now|still|currently|also|just|actually)\s+|(?:set|changed|reset|updated)\s+to\s+)*"
    rf"(?!(?:{_COMMON_ALT})(?:[.,;!?]*\s+\S|:\s+(?:{_COMMON_ALT})\b))\S+",
    re.IGNORECASE,
)
#: Four or more digits read aloud in a row: a spelled PIN or code, with or without a label. "oh"
#: counts inside a run, never first. Any such line refuses, and the importer refuses its folder.
_SPELLED_DIGIT = r"(?:zero|one|two|three|four|five|six|seven|eight|nine)"
_SPELLED_DIGITS = re.compile(
    rf"\b{_SPELLED_DIGIT}(?:[\s-]+(?:{_SPELLED_DIGIT}|oh)\b){{3,}}", re.IGNORECASE)
#: A door or gate code in digits. A bare `code` or one named by door, gate, alarm, lock or safe is a
#: secret; "zip code" and "area code" are categories.
_SECRET_CODE = re.compile(
    r"\b(?:door|gate|alarm|lock|safe)\s+code\s*(?:is|:|=)\s*[0-9]{4,}\b"
    r"|(?:^|[^\w\s])code\s*(?:is|:|=)\s*[0-9]{4,}\b",
    re.IGNORECASE)
#: A label straight before a value with a digit or symbol in it.
_SECRET_BARE = re.compile(rf"\b({_SECRET_WORDS})\s+\S*[0-9@#$%^&*!?]", re.IGNORECASE)
#: A URL carrying userinfo (`scheme://user:pass@host`, or a long token as the user).
_URL_USERINFO = re.compile(
    r"\b[A-Za-z][A-Za-z0-9+.\-]*://(?:[^\s/@:]+:[^\s/@]*|[A-Za-z0-9_\-]{16,})@")
#: An env-style credential name, then its value (`DB_PASSWORD=…`). Underscore names match in any
#: case; bare AUTH is uppercase-only and never the start of AUTHOR.
_SECRET_KEY = re.compile(r"\b[A-Za-z0-9_]*(?:(?i:_DSN|CONNECTION_STRING|_KEY|_SECRET|_TOKEN|"
                         r"_PASSWORD|_PASS|API_KEY)|(?i:AUTHORI[SZ]ATION)|"
                         r"AUTH(?!OR(?!I[SZ])))[A-Za-z0-9_]*\s*[:=]\s*\S+")
#: An `sk-…` token on its own: the `-` and `_` in vendor keys break `_SECRET_B64`'s runs.
_SECRET_SK = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9][A-Za-z0-9_-]{15,}")
#: A word spelled out one letter at a time — "p a s s w o r d" — read as the word it spells.
_SPACED = re.compile(r"(?<![\w'])(?:[a-z]\s){3,}[a-z](?![\w'])", re.IGNORECASE)
#: A run this long of hex characters is a credential shape ordinary prose does not produce.
_SECRET_HEX = re.compile(r"[0-9a-fA-F]{32,}")
#: Unless it is exactly a 40/64-long lowercase hex run (a git SHA or checksum) with a checksum word
#: near it (`_SHA_CONTEXT`) and no credential label (`_SHA_LABEL`): `openssl rand -hex 32` prints the
#: same shape, so the shape alone decides nothing. Bare "git", "hash" and "rev" sit beside keys too.
_SHA_LIKE = re.compile(r"(?<![A-Za-z0-9+/])(?:[0-9a-f]{40}|[0-9a-f]{64})(?![A-Za-z0-9+/=])")
_SHA_CONTEXT = re.compile(r"\b(?:commit(?:s|ted)?|checksums?|sha(?:-?(?:1|256|512))?(?:sums?)?|"
                          r"shasum|digests?|revision)\b", re.IGNORECASE)
_SHA_LABEL = re.compile(rf"\b(?:{_SECRET_WORDS}|keys?|hmac|signing|session)\b", re.IGNORECASE)
_SHA_NEAR = 48


def _strip_named_shas(body: str) -> str:
    """`body` without the 40/64-hex runs a nearby word calls a commit or checksum."""
    def strip(m: re.Match) -> str:
        before, after = body[max(0, m.start() - _SHA_NEAR):m.start()], body[m.end():][:_SHA_NEAR]
        near = f"{before} {after}"
        return "" if _SHA_CONTEXT.search(near) and not _SHA_LABEL.search(near) else m.group(0)
    return _SHA_LIKE.sub(strip, body)


#: A base64 run this long is a credential, unless `/` is why it is long (a path, `_path_shaped`).
_SECRET_B64 = re.compile(r"[A-Za-z0-9+/]{32,}={0,2}")
#: A path segment: one optional leading capital then lowercase, or digits alone. A base64 secret
#: with `/` in it still has a mixed-case segment.
_PATH_SEGMENT = re.compile(r"^[A-Z]?[a-z]+[0-9]*$|^[0-9]+$")


def _path_shaped(run: str) -> bool:
    """Is `run` a `/`-joined path rather than a credential? Only asked of a base64-shaped run."""
    segments = [s for s in run.split("/") if s]
    return bool(segments) and all(_PATH_SEGMENT.match(s) for s in segments)


def is_sensitive(text: str) -> bool:
    """A claim shaped like a secret (`dropped-sensitive` in `curate` and `extract`, never written).

    A script cannot judge whether a credential matters; it refuses anything shaped like one."""
    body = _SPACED.sub(lambda m: re.sub(r"\s", "", m.group(0)), text or "")
    # A git SHA or checksum the claim names as such is an ordinary thing to remember.
    unshad = _strip_named_shas(body)
    secret_run = bool(_SECRET_HEX.search(unshad)) or any(
        not _path_shaped(m.group(0)) for m in _SECRET_B64.finditer(unshad))
    return bool(_SECRET_LABEL.search(body) or _SECRET_BARE.search(body) or secret_run
                or _SPELLED_DIGITS.search(body) or _URL_USERINFO.search(body)
                or _SECRET_KEY.search(body) or _SECRET_SK.search(body)
                or _SECRET_CODE.search(body))


#: A decision row's words for a proposal the decoder voided (`core.memory.app.proposal`): nothing to quote.
MALFORMED_ITEM = "a proposal that was not in the shape asked for"


def _label_or_placeholder(label: str) -> str:
    """The proposal in words, or the placeholder when it is shaped like a secret: the refs are model-written too."""
    return SENSITIVE_PLACEHOLDER if is_sensitive(label) else label


#: The recipe is `core/skills/bundled/curate/SKILL.md`, pinned by hash in `config/policy.json`.
RECIPE_REFUSED = "the curation recipe was refused"


def recipe(section: str) -> tuple[str, str]:
    """`(text, "")` for one section of the bundled `curate` skill, or `("", why)`.

    The bytes must equal the policy pin, or the request is refused (`RECIPE_REFUSED`) with no built-in
    fallback. Used by curate and extract."""
    lead = f"{proposal.LEAD.get(section, 'nothing curated')}: {RECIPE_REFUSED}"
    try:
        text = bundled_mod.read("curate").sections.get(section)
    except (OSError, ValueError) as exc:
        return "", f"{lead}: {exc}"
    if text is None:
        return "", f"{lead}: the bundled skill has no {section!r} section"
    return text, ""


@dataclass
class Curated:
    """What one run did — the run's output line is `summary()`."""

    day: str
    promoted: list[str] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)
    ungrounded: int = 0
    echoes: int = 0
    #: Claims kept out because `MEMORY.md` holds them struck since the day (`dropped-struck`).
    forgotten: int = 0
    #: Writes a concurrent edit refused past every attempt (`dropped-diverged`).
    diverged: int = 0
    #: Refusals a write met before it landed, summed over the run.
    retried: int = 0
    #: Promotions held because they would pass the cap (`held-for-space`); not retried this run.
    held: int = 0
    #: Lines the consolidation pass changed, each a `consolidated` decision.
    consolidated: int = 0
    #: New facts left past `MAX_PROMOTIONS`, each a `dropped-beyond-cap` decision.
    capped: int = 0
    #: Head changes an unattended run held in `folder.PENDING_FILE`, not made.
    pending: int = 0
    #: How many more new facts the run may file or hold; what it did not use, once it is done.
    places: int = 0
    why: str = ""
    #: Why the run failed (model call or unusable JSON); `core.jobs.builtin` makes it `failed`.
    failed: str = ""
    #: One `{"claim", "decision", "audit_id"}` per claim decided, for `/memory/changes`; only a
    #: landed write carries an audit id.
    decisions: list[dict] = field(default_factory=list)
    #: A preview: every check and decision as the run would make it, nothing written (`core.jobs.tidyplan`).
    preview: bool = False
    #: The area notes as a preview's lines so far would leave them, as `safe_write.read_for_write` answers; a run has none.
    drafts: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    #: The holds a preview would have made so far (`pending.said`).
    would_hold: set[str] = field(default_factory=set)
    #: The `MEMORY.md` lines this pass struck, or would: consolidation leaves them out of its listing.
    head_struck: set[int] = field(default_factory=set)

    def summary(self) -> str:
        if self.why and self.why != MEMORY_FULL:
            return self.why
        parts = [f"from {folder.daily_path(self.day)}: promoted {len(self.promoted)} claim(s) "
                 f"into {folder.MEMORY_FILE}", f"superseded {len(self.superseded)}"]
        if self.people:
            parts.append(f"opened {', '.join(self.people)}")
        if self.ungrounded or self.echoes:
            parts.append(f"dropped {self.ungrounded} ungrounded and {self.echoes} already known")
        if self.forgotten:
            parts.append(f"kept out {self.forgotten} you had struck")
        if self.capped:
            parts.append(f"{self.capped} {LEFT_OVER.format(day=self.day)}")
        if self.diverged:
            parts.append(f"{self.diverged} write(s) refused: the file kept changing under them")
        if self.retried:
            parts.append(f"retried {self.retried} write(s) a concurrent edit had refused")
        if self.held:
            parts.append(f"{self.held} durable claim(s) held for space in {folder.MEMORY_FILE}")
        if self.consolidated:
            parts.append(f"consolidated {self.consolidated} line(s) of {folder.MEMORY_FILE} "
                         f"to make room")
        if self.pending:
            parts.append(f"{self.pending} head change(s) held pending in {folder.PENDING_FILE}")
        if self.why:
            parts.append(self.why)
        return " · ".join(parts)


def yesterday() -> str:
    """Yesterday in the OWNER's day, not the container's (`core.memory.adapters.clock`)."""
    return clock.memory_day()


def _copy_paths() -> list[str]:  # people files and area notes: copies besides `MEMORY.md`
    return [e["path"] for e in folder.tree()
            if e["path"].startswith((f"{folder.PEOPLE_DIR}/", f"{folder.AREAS_DIR}/"))]


def curate(conn: sqlite3.Connection | None, *, trace_id: str, day: str | None = None,
           attended: bool = True, snapshot: bool = True,
           asker: ports.Asker | None = None, preview: bool = False,
           session: str = "", promote: bool = True, places: int | None = None) -> Curated:
    """Curate one day's note into `MEMORY.md`.

    `asker` None is `NO_MODEL`. `preview=True` writes nothing. `places` is the rest of a night's limit, for its second day. `attended=False` holds every head write
    (`_hold_pending`) except an `[own]` promotion; `core/jobs/builtin.py` sets it from the run's
    provenance, never from a note or a model's answer. `session` keeps only the day claims one conversation said, and `promote=False` runs
    the supersede step alone: the flush's pass after a chat goes idle, so a corrected fact is corrected in minutes, not at 03:00.
    """
    day = day or yesterday()
    report = Curated(day=day, preview=preview, places=caps_mod.caps()["facts_per_day"] if places is None else places)
    try:
        return _curate_day(conn, report, trace_id=trace_id, day=day, attended=attended,
                           snapshot=snapshot and not preview, asker=asker, session=session, promote=promote)
    except Exception as exc:                                              # noqa: BLE001
        # What the run decided before the write that raised still reaches `memory_decisions`.
        report.failed = report.why = f"curation failed: {type(exc).__name__}: {exc}"[:240]
        return report


def _curate_day(conn, report: Curated, *, trace_id: str, day: str, attended: bool,
                snapshot: bool, asker: ports.Asker | None, session: str = "", promote: bool = True) -> Curated:
    if snapshot and (refusal := snapshot_mod.before_curate("manual curate")):
        report.why = report.failed = refusal
        return report
    # Consolidation asks about the head as this pass found it, so a run sends its preview's prompt.
    head = [c for c in folder.claims(folder.MEMORY_FILE) if not c.struck], _over_cap()
    source_path = folder.daily_path(day)
    in_day = folder.claims(source_path)
    # The flush's pass (`promote=False`) only keeps a supersede, which only the owner's own claims may make.
    day_claims = [c for c in in_day if not c.struck and (not session or _said_in(c, session)) and (promote or c.lineage == lineage_mod.OWN)]
    struck_today = [c for c in in_day if c.struck] if promote else []

    # A struck day-note claim strikes every copy promoted from it, no model: the owner's "forget …".
    copies = [c for path in (folder.MEMORY_FILE, *_copy_paths())
              for c in folder.claims(path) if not c.struck and source_path in c.source]
    for held in copies:
        if any(containment(held.text, gone.text) >= ECHO_AT for gone in struck_today):
            if not attended and held.path == folder.MEMORY_FILE:
                _hold_pending(conn, report, kind="strike", claim=held.text, day=day,
                              source_path=source_path, trace_id=trace_id)
                continue
            _strike(conn, held, f"{fate_mod.STRUCK_IN}{source_path}", trace_id, report)

    # A held line the day still says is not forgotten: an owner's edit struck the old wording only.
    live_today = [c.text for c in day_claims]

    def judged(_kind: str, text: str) -> bool:
        gone = max((containment(text, c.text) for c in struck_today), default=0.0)
        return gone >= ECHO_AT and gone > max((containment(text, said) for said in live_today), default=0.0)

    if attended and report.preview:  # the owner's strike also judges a held line, and the preview lists each it would strike
        report.decisions += [{"claim": claim, "decision": "struck", "audit_id": ""} for claim in pending_mod.would_strike(day=day, judged=judged)]
    elif attended:  # unattended never strikes one
        pending_mod.strike_held(conn, day=day, trace_id=trace_id, judged=judged)

    if not day_claims:
        if not promote:
            return report
        if attended:
            _strike_repeated_pins(conn, report, trace_id=trace_id)
        report.why = report.why or (f"nothing to curate in {source_path}"
                                    + (f" · superseded {len(report.superseded)}"
                                       if report.superseded else ""))
        _consolidate_or_block(conn, trace_id, report, attended=attended, asker=asker, head=head)
        return report

    if asker is None:
        report.why = NO_MODEL
        return report

    system, refused = recipe("curate")
    if refused:
        report.why = refused
        return report

    in_memory = folder.claims(folder.MEMORY_FILE)
    memory = [c for c in in_memory if not c.struck]
    forgotten = [c.text for c in in_memory if c.struck and (c.struck_on or "") >= day]
    day_claims, gone = candidates_mod.without_forgotten(day_claims, forgotten, ECHO_AT)
    report.forgotten += len(gone)
    report.decisions += [{"claim": c.text, "decision": "dropped-struck", "audit_id": ""}
                         for c in gone]
    names = personfile_mod.mentions(day_claims)     # echoes count: a person named twice is named twice
    day_claims, known = candidates_mod.without_standing(day_claims, memory, ECHO_AT)
    report.echoes += len(known)
    report.decisions += [{"claim": c.text, "decision": "echo", "audit_id": ""} for c in known]
    supersede_list, promote_list, outdated = [], [], set()
    # What a newer claim may make false is MEMORY.md and every other line of the owner's that a search for it finds (`candidates.related`).
    # An unattended run lists older lines only for the owner's own day claims: what a page said cannot choose which of the owner's lines are put up for striking.
    seeking = day_claims if attended else [c for c in day_claims if c.lineage == lineage_mod.OWN]
    older = [folder.Claim(h.path, h.line_no, h.text, h.source) for h in candidates_mod.related(conn, seeking, source_path=source_path)]
    if not promote and not (memory or older):       # the flush's pass: nothing stands that a new claim could make false, so the model is not asked
        return report
    for user in candidates_mod.asks(memory, day_claims, caps_mod.caps()["ask_claims"], areas_mod.slugs(conn), older):
        plan, failure = asker.ask("curate", system, user)
        more_super = usable_list(plan.get("supersede")) if plan is not None else None
        more_promote = usable_list(plan.get("promote")) if plan is not None else None
        if failure or more_super is None or more_promote is None:
            # `{"promote": "a string"}` iterates as invented characters: an unusable JSON shape.
            report.why = report.failed = failure or UNUSABLE
            return report
        supersede_list += more_super
        promote_list += more_promote
    if attended:        # after the asks: a confirmed tidy-up whose replay misses writes nothing (`core.jobs.tidyplan`)
        _strike_repeated_pins(conn, report, trace_id=trace_id)

    # Each day claim's id, so forgetting it reaches the promotion built on it.
    day_ids = dict(zip((c.line_no for c in in_day),
                       claimid_mod.claim_ids(source_path, [c.text for c in in_day]), strict=True))
    by_day = {f"D{i}": c for i, c in enumerate(day_claims, start=1)}
    by_memory = {f"M{i}": c for i, c in enumerate([*memory, *older], start=1)}
    struck_now: set[tuple[str, int]] = set()
    left_to_strike = caps_mod.caps()["facts_per_day"]      # what an unattended run may strike outside the head: the rest waits for the next pass or the owner
    for item in supersede_list:
        # A non-dict item is no proposal (skipped); a dict whose refs resolve to nothing is, and is said.
        if not isinstance(item, dict):
            continue
        memory_ref = str(item.get("memory") or "")
        day_ref = str(item.get("by") or "")
        held = by_memory.get(memory_ref)
        newer = by_day.get(day_ref)
        if held is None or newer is None:
            # An unknown or struck ref is named `dropped-unreferenced`, screened: refs are model-written.
            report.decisions.append({"claim": _label_or_placeholder(
                                        f"supersede {memory_ref} by {day_ref}"
                                        if memory_ref or day_ref else MALFORMED_ITEM),
                                     "decision": "dropped-unreferenced", "audit_id": ""})
            continue
        if not related(held.text, newer.text):
            report.decisions.append({"claim": held.text, "decision": "dropped-unrelated",
                                     "audit_id": ""})
            continue
        if claimedit_mod.later(held.source, day):     # an earlier day read late: the standing claim is the newer one
            outdated.add(newer.line_no)
            report.decisions.append({"claim": held.text, "decision": "dropped-unrelated", "audit_id": ""})
            continue
        if _cannot_replace(held, newer, source_path=source_path, day=day):
            report.decisions.append({"claim": held.text, "decision": "dropped-unrelated", "audit_id": ""})
            continue
        # ONLY THE OWNER'S OWN WORDS REPLACE THE OWNER'S OWN: a doubtful or unlabeled claim replaces no `[own]` line. A head line is the owner's card (an attended run
        # strikes it, else it is held); a line elsewhere is struck by an `[own]` claim only, and unattended only when the line is `[own]` too.
        owns = held.lineage == lineage_mod.OWN
        allowed = not owns or newer.lineage == lineage_mod.OWN
        if held.path == folder.MEMORY_FILE:
            if not (attended and allowed):
                _hold_pending(conn, report, kind="supersede", claim=held.text, day=day,
                              source_path=source_path, trace_id=trace_id, by=newer.text, label=newer.lineage)
                continue
        elif not (allowed and newer.lineage == lineage_mod.OWN and (attended or owns)):
            report.decisions.append({"claim": held.text, "decision": "dropped-not-owner", "audit_id": ""})
            continue
        elif not attended and left_to_strike <= 0:
            report.decisions.append({"claim": held.text, "decision": "dropped-beyond-cap", "audit_id": ""})
            continue
        else:
            left_to_strike -= 1
        struck_now.add((held.path, held.line_no))
        _strike(conn, held, fate_mod.superseded_reason(source_path, day_ids[newer.line_no], *fate_mod.change_of(newer.source)), trace_id, report)
        if not report.preview:
            pending_mod.strike_one(conn, "supersede", held.text, day, trace_id)

    if not promote:
        return report

    # The echo is asked of each standing claim, never of the file (dates and struck lines add tokens).
    standing = [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]
    # Only a fact newly filed or held takes one of the run's places, or the ones already filed would use them all up at every run.
    made = _made(report)
    for item in [*promote_list, None]:
        if (now := _made(report)) > made:
            report.places, made = report.places - 1, now
        if item is None:
            break
        item = item if isinstance(item, dict) else {}
        quote = candidates_mod.quote_of(item)
        origin = candidates_mod.origin(by_day, str(item.get("from") or ""), quote)
        claim = _WS.sub(" ", str(item.get("claim") or "")).strip()
        if origin is not None and (origin.path, origin.line_no) in struck_now:      # a line this run just replaced is not filed
            report.decisions.append({"claim": claim, "decision": "dropped-struck", "audit_id": ""})
            continue
        if is_sensitive(claim):
            report.decisions.append({"claim": SENSITIVE_PLACEHOLDER,
                                     "decision": "dropped-sensitive", "audit_id": ""})
            continue
        if origin is None or not claim or not grounded(quote, origin.text) \
                or not faithful(claim, quote):
            report.ungrounded += 1
            report.decisions.append({"claim": claim, "decision": "dropped-ungrounded",
                                     "audit_id": ""})
            continue
        # `extract._decide`'s full echo rule: a standing claim whole inside the quote is an echo.
        if origin.line_no in outdated or candidates_mod.is_echo(claim, quote, standing, ECHO_AT):
            report.echoes += 1
            report.decisions.append({"claim": claim, "decision": "echo", "audit_id": ""})
            continue
        if any(content_share(claim, gone) >= ECHO_AT for gone in forgotten):
            report.forgotten += 1
            report.decisions.append({"claim": claim, "decision": "dropped-struck",
                                     "audit_id": ""})
            continue
        derived = origin.lineage == lineage_mod.DERIVED
        # A private value is never filed as a plain fact: it waits for the owner's card.
        private = not derived and candidates_mod.private_value(claim)
        # A LINE THAT NAMES AN AREA (written from a chat in its space) IS FILED THERE, whatever the model chose: the head and the people are everyone's, and the seal is the area's.
        area = areas_mod.slug_of(claimedit_mod.area_of_source(origin.source), conn) or areas_mod.slug_of(item.get("area"), conn)
        parent = day_ids.get(origin.line_no, "")
        # A run that read outside content waits for the owner's card even when attended.
        hold = derived or private or not (attended or origin.lineage == lineage_mod.OWN)
        kind = f"area {area}" if area else "promote (tainted-derived)" if derived else PRIVATE_KIND if private else "promote"
        if report.places <= 0 and not (_waits(report, kind, claim) if hold else area and areas_mod.filed(report, area, claim, parent, day)):
            report.capped += 1
            report.decisions.append({"claim": claim, "decision": "dropped-beyond-cap", "audit_id": ""})
            continue
        if area and not hold:
            areas_mod.place(conn, report, slug=area, claim=claim, label=origin.lineage, day=day,
                            source_path=source_path, trace_id=trace_id, parent=parent, said_in=origin.source)
            continue            # an area note, never the head
        person = str(item.get("person") or "").strip()
        # Tokenised as `personfile.mentions()` counts; a tokenless name must not file.
        words = personfile_mod.person_words(person) if person else []
        if hold:
            _hold_pending(conn, report, kind=kind, claim=claim, day=day, source_path=source_path, trace_id=trace_id, parent=parent)
            if not area and words and all(names.get(word, 0) >= 2 for word in words):
                _hold_person(conn, report, person=person, claim=claim, day=day, trace_id=trace_id,
                             label=origin.lineage, parent=parent)
            continue
        if _would_exceed_cap(claim, source_path, day, origin.lineage):
            # Never trim the head to make room: the promotion waits, visibly, for freed space.
            report.held += 1
            report.decisions.append({"claim": claim, "decision": "held-for-space",
                                     "audit_id": ""})
            continue
        written = _promote(conn, day, claim, source_path, trace_id, report, origin.lineage,
                           "curation" if attended else pending_mod.UNATTENDED_ACTOR, parent)
        if written is None:
            continue
        if attended and not report.preview:
            pending_mod.strike_one(conn, "promote", claim, day, trace_id)
        standing.append(claim)
        report.promoted.append(claim)
        report.decisions.append({"claim": claim, "decision": "promoted",
                                 "audit_id": written.audit_id})
        if words and all(names.get(word, 0) >= 2 for word in words):
            personfile_mod.file_under(conn, day, person, claim, source_path, trace_id, report,
                        origin.lineage, parent)

    _consolidate_or_block(conn, trace_id, report, attended=attended, asker=asker, head=head)
    return report


def _said_in(claim: folder.Claim, session: str) -> bool:
    """Was `claim` said in conversation `session`: its source names the first eight characters of the id in the form a writer gives (`fate.change_of`), not anywhere in it."""
    return bool(session) and fate_mod.change_of(claim.source)[0] == session[:8]


def _cannot_replace(held: folder.Claim, newer: folder.Claim, *, source_path: str, day: str) -> bool:
    """Is `newer` the same line as `held`, the same words again, or not the later of the two? In one note the later line is the newer; across notes the held line's day may
    not come after the claim's. A line whose day is unknown is not shown to be newer."""
    if (held.path, held.line_no) == (source_path, newer.line_no) or claimtext.repeats(held.text, newer.text):
        return True
    if held.path == source_path:
        return held.line_no > newer.line_no
    held_day = lineage_mod.day_of(held.source)
    return bool(held_day) and held_day > (lineage_mod.day_of(newer.source) or day)


def _made(report: Curated) -> int:
    """How many facts this run has newly filed or held so far; one that already stood counts as none."""
    return len(report.promoted) + report.pending + sum(d["decision"] in areas_mod.LANDED for d in report.decisions)


def _strike_repeated_pins(conn, report: Curated, *, trace_id: str) -> None:
    """Strike a pin repeating the words of a pin above it, keeping the first. Attended runs only."""
    try:
        head = folder.read(folder.MEMORY_FILE)
    except FileNotFoundError:
        return
    pins, seen = claimid_mod.pins_of(folder.MEMORY_FILE, head), set()
    for pin in folder.claims(folder.MEMORY_FILE, head):
        if pin.struck or pin.line_no not in pins:
            continue
        words = claimid_mod.normalise(pin.text)
        if words in seen:
            _strike(conn, pin, REPEAT_PIN, trace_id, report)
        seen.add(words)


def _refused(report: Curated, claim: str) -> None:
    report.diverged += 1
    report.decisions.append({"claim": claim, "decision": "dropped-diverged", "audit_id": ""})


def _waits(report: Curated, kind: str, claim: str, by: str = "") -> bool:
    return pending_mod.said(kind, claim, by) in report.would_hold or pending_mod.standing(kind=kind, claim=claim, by=by)


def _hold_pending(conn, report: Curated, *, kind: str, claim: str, day: str, source_path: str,
                  trace_id: str, by: str = "", label: str = "", parent: str = "") -> None:
    """Hold a head or person-file write an unattended run may not make (`pending-head`, else `dropped-diverged`)."""
    label = pending_mod.origin_label(kind, claim, source_path, label, by)   # as Suggestions will read this line, whatever the caller knew of it
    if report.preview:      # one that waits already is no change to offer
        new = not _waits(report, kind, claim, by)
        report.would_hold.add(pending_mod.said(kind, claim, by))
        report.pending += new
        report.decisions.append({"claim": claim, "decision": PENDING_HELD if new else "echo", "audit_id": "",
                                 "outside": new and changes_mod.left_out(kind, label)})
        return None
    landed = pending_mod.hold(conn, kind=kind, claim=claim, day=day, source_path=source_path,
                              trace_id=trace_id, by=by, label=label, parent=parent)
    if not (landed or pending_mod.standing(kind=kind, claim=claim, by=by)):
        return _refused(report, claim)
    report.pending += landed
    report.decisions.append({"claim": claim, "decision": PENDING_HELD, "audit_id": ""})


def _hold_person(conn, report: Curated, *, person: str, claim: str, day: str, trace_id: str,
                 label: str, parent: str) -> None:
    """Hold a person's copy of a held head line as the owner's person card, reusing a waiting card with the same words."""
    stem = folder.file_stem(person)
    said = " ".join(claim.split()).replace("—", "-").casefold()
    if any(h.kind.startswith(f"{pending_mod.PERSON_KIND}{stem} (") and h.claim.casefold() == said
           for h in pending_mod.held()):
        report.decisions.append({"claim": claim, "decision": "echo" if report.preview else PENDING_HELD, "audit_id": ""})
        return
    _hold_pending(conn, report, kind=f"{pending_mod.PERSON_KIND}{stem} ({pending_mod.CURATION_POSTURE})", claim=claim,
                  day=day, source_path=folder.person_path(person), trace_id=trace_id, label=label, parent=parent)


def _promote(conn, day: str, claim: str, source_path: str, trace_id: str,
             report: Curated | None = None, label: str = lineage_mod.UNLABELED,
             actor: str = "curation", parent: str = "") -> folder.Written | None:
    """Append one claim to `MEMORY.md` through `folder.append_line` (compare-and-swap, retried).

    The source tag ends in `day` and carries `parent`, the day claim's id. `None` when refused (recorded on
    `report` as `dropped-diverged`); with no `report` the refusal is raised."""
    if report is not None and report.preview:
        return folder.Written(folder.MEMORY_FILE, 0, claim, "")
    try:
        source = claimedit_mod.derived_source(
            lineage_mod.stamp(f"curation, from {source_path}", label), parent)
        written = folder.append_line(conn, folder.MEMORY_FILE, claim, f"{source}, {day}",
                                     heading=folder.MEMORY_HEADING, actor=actor, trace_id=trace_id)
    except sw.Diverged:
        if report is None:
            raise
        _refused(report, claim)
        return None
    if report is not None:
        report.retried += written.retries
    return written


def _strike(conn, held: folder.Claim, why: str, trace_id: str, report: Curated, *,
           decision: str = "struck") -> None:
    """Strike one claim, following it if the file moved; `decision` is `"struck"` or `"consolidated"`."""
    if held.path == folder.MEMORY_FILE:
        report.head_struck.add(held.line_no)
    if report.preview:
        return _booked(report, held.text, decision)
    try:
        written = folder.supersede(conn, held.path, held.line_no, why, actor="curation",
                                   trace_id=trace_id, expect=held.text)
    except sw.Diverged:
        _refused(report, held.text)
        return
    if written.audit_id:
        _booked(report, held.text, decision, written.audit_id)


def _booked(report: Curated, claim: str, decision: str, audit_id: str = "") -> None:
    """A strike's decision on `report`: `struck` counts as superseded, `consolidated` as consolidated."""
    if decision == "struck":
        report.superseded.append(claim)
    else:
        report.consolidated += 1
    report.decisions.append({"claim": claim, "decision": decision, "audit_id": audit_id})


def _merge(conn, targets: list[folder.Claim], claim: str, trace_id: str,
          report: Curated) -> None:
    """One merge in one `folder.write`: a lost race strikes and records nothing."""
    if report.preview:
        for text in (*(t.text for t in targets), claim):
            _booked(report, text, "consolidated")
        return None
    expected, block, body = sw.read_for_write(folder.MEMORY_FILE)
    lines = (block + body).split("\n")
    if any(dict(enumerate(lines, 1)).get(t.line_no, "").strip() != f"- {t.text} — {t.source}"
           for t in targets):
        return _refused(report, claim)
    for t in targets:
        lines[t.line_no - 1] = (f"- ~~{lines[t.line_no - 1].strip()[2:]}~~ superseded "
                                f"{folder.today()} (merged by curation)")
    fact = " ".join((claim or "").split()).strip().replace("—", "-")
    source = lineage_mod.stamp("curation, merged", lineage_mod.weakest(t.lineage for t in targets))
    after = "\n".join(lines).rstrip("\n") + f"\n- {fact} — {source}, {report.day}\n"
    try:
        receipt = folder.write(conn, folder.MEMORY_FILE, after, actor="curation",
                               trace_id=trace_id, expected_sha256=expected)
    except sw.Diverged:
        return _refused(report, claim)
    report.consolidated += len(targets) + 1
    report.decisions += [{"claim": c, "decision": "consolidated", "audit_id": receipt.audit_id}
                         for c in (*(t.text for t in targets), claim)]


def _consolidate_or_block(conn, trace_id: str, report: Curated, *, attended: bool = True,
                          asker: ports.Asker | None = None, head: tuple[list, bool] | None = None) -> None:
    """When `MEMORY.md` is over its cap: one consolidation ask (merges, strikes), applied through
    `folder.supersede` and `folder.write`, never a line dropped. Still over the cap, the run says
    `MEMORY_FULL`. `attended=False` or no `asker` never asks. `head` is the listing as the pass found it,
    less this pass's strikes, so a run sends its preview's prompt."""
    found, full = head if head is not None else (None, _over_cap())
    if not full:
        return
    if not attended or asker is None:
        report.why = MEMORY_FULL
        return

    live = [c for c in (found if found is not None else folder.claims(folder.MEMORY_FILE)) if not c.struck and c.line_no not in report.head_struck]
    by_line = {f"L{i}": c for i, c in enumerate(live, start=1)}
    listing = "\n".join(f"L{i}: {c.text}" for i, c in enumerate(live, start=1)) or "(empty)"
    plan, failure = asker.ask("consolidate", memcap_mod.CONSOLIDATE_SYSTEM,
                              f"MEMORY.md's claims:\n{listing}")
    if plan is None:
        report.why = report.failed = failure
        return
    merges = usable_list(plan.get("merge"))
    supersedes = usable_list(plan.get("supersede"))
    if merges is not None and supersedes is not None:
        handled: set[int] = set()
        for item in merges:
            item = item if isinstance(item, dict) else {}
            refs = item.get("lines") if isinstance(item.get("lines"), list) else []
            claim = _WS.sub(" ", str(item.get("claim") or "")).strip()
            # Dedupe refs first: the same line named twice is a one-target "merge".
            picked: set[int] = set()
            targets = []
            for r in refs:
                target = by_line.get(str(r))
                if target is None or target.line_no in handled or target.line_no in picked:
                    continue
                picked.add(target.line_no)
                targets.append(target)
            if is_sensitive(claim):
                # The secret shape is never written, not even to the decision row.
                report.decisions.append({"claim": SENSITIVE_PLACEHOLDER,
                                         "decision": "dropped-sensitive", "audit_id": ""})
                continue
            if len(targets) < 2 or not claim:
                # A merge that cannot run is named, never silently dropped.
                ref_list = ", ".join(str(r) for r in refs)
                label = f"merge {ref_list}: {claim}" if claim else (
                    f"merge {ref_list}" if ref_list else MALFORMED_ITEM)
                report.decisions.append({"claim": _label_or_placeholder(label),
                                         "decision": "dropped-unreferenced", "audit_id": ""})
                continue
            if not faithful(claim, " ".join(t.text for t in targets)):
                # A merge may say no more than the lines it replaces.
                report.ungrounded += 1
                report.decisions.append({"claim": claim, "decision": "dropped-ungrounded",
                                         "audit_id": ""})
                continue
            _merge(conn, targets, claim, trace_id, report)
            handled.update(t.line_no for t in targets)
        for ref in supersedes:
            # Neither string nor dict: skipped, so one bad item cannot end the pass.
            if not isinstance(ref, (str, dict)):
                continue
            key = ref if isinstance(ref, str) else str(ref.get("line") or "")
            held = by_line.get(key)
            if held is None:
                # An unknown line gets its own `dropped-unreferenced` row; the key is screened first.
                report.decisions.append({"claim": _label_or_placeholder(
                                            f"supersede {key}" if key else MALFORMED_ITEM),
                                         "decision": "dropped-unreferenced", "audit_id": ""})
                continue
            if held.line_no in handled:
                continue
            _strike(conn, held, "superseded during consolidation", trace_id, report,
                   decision="consolidated")
            handled.add(held.line_no)

    if _over_cap():
        report.why = MEMORY_FULL
