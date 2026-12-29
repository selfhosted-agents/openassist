"""Write `docs/reference/security-coverage.md` from the attack catalogue: what OpenAssist stops, what it only narrows, and what is open.

    uv run python tools/gen_security_coverage.py           # rewrite the page
    uv run python tools/gen_security_coverage.py --check   # exit 1 when the page is not what the catalogue makes

Reads `security/attacks/catalogue.json` (the rows), `security/attacks/owasp.json` (the 20 OWASP ids),
`security/attacks/public.json` (one public sentence per open row) and `security/attacks/boundaries.json` (each boundary
`docs/security.md` states, with the tests that hold it). The page is short on purpose: one table with a line per row
(id, attack class, severity, status, and the proving test's file), two OWASP summary tables of ids only, the public
sentences of the open rows, and the tests behind each boundary. It prints no issue number: the tracker behind a row is not public.
A row's control and residual stay in the catalogue, which the page links to. An open row (`hole`) never shows its
internal note, file lines or a payload; an open row with no public sentence fails the run, and a sentence for a row
that is no longer open is warned about. A `not_applicable` row describes a design this product does not have (the
microVM box lane): it stays on the page, so the old design's attacks stay on record, but it is not counted as unbuilt.
`status_table` is the summary table that `docs/security.md` carries, in the page's own status words. Stdlib only, deterministic: the page is a function of the three
files, held by `tests/repo/test_security_coverage_page.py`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ATTACKS = ROOT / "security" / "attacks"
PAGE = ROOT / "docs" / "reference" / "security-coverage.md"
CATALOGUE_LINK = "../../security/attacks/catalogue.json"

#: Catalogue status -> the page's word, in the page's order.
STATUS_WORDS = {"hole": "open", "interim": "narrowed", "accepted": "accepted limit", "closed": "closed", "planned": "not built",
                "not_applicable": "not applicable"}
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
#: Marks a closed row whose catalogue note states its scope or a limit, so "closed" never reads as "nothing remains".
NOTED = "†"
#: An attack class is the row's title up to its first clause break, at most this many words.
CLASS_WORDS = 12


def boundaries() -> list[dict]:
    return json.loads((ATTACKS / "boundaries.json").read_text(encoding="utf-8"))["boundaries"]


def wall(ref: str) -> str:
    """One test of a boundary as the page prints it: a live-stack check names the journey it runs in."""
    if ref.startswith("journey:"):
        return f"`{ref.removeprefix('journey:')}` (live stack, `deploy/journey.py`)"
    return f"`{ref}`"


def load() -> tuple[list[dict], dict, dict]:
    catalogue = json.loads((ATTACKS / "catalogue.json").read_text(encoding="utf-8"))["attacks"]
    owasp = json.loads((ATTACKS / "owasp.json").read_text(encoding="utf-8"))["lists"]
    public = json.loads((ATTACKS / "public.json").read_text(encoding="utf-8"))["rows"]
    return catalogue, owasp, public


def cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def attack_class(title: str) -> str:
    head = re.split(r":\s|;\s|\s\(", title, maxsplit=1)[0]
    words = head.split()
    return " ".join(words[:CLASS_WORDS]) + (" …" if len(words) > CLASS_WORDS else "")


def proof_files(row: dict) -> str:
    """The files (Python) or Go packages that hold a row's walls, by name only."""
    names = []
    for wall in row["walls"]:
        name = Path(wall.split("::")[0]).name if "::" in wall else f"{wall.split(':')[0].rsplit('/', 1)[-1]} (Go)"
        if name not in names:
            names.append(name)
    return ", ".join(f"`{n}`" for n in names)


#: What the "Held by" cell says for a row no test holds: no issue number, which would point into a tracker nobody can read.
UNHELD = {"hole": "open; no test holds it yet", "planned": "planned", "not_applicable": "none; the design is not in this product"}


def held_by(row: dict) -> str:
    if row["status"] in ("closed", "interim"):
        return proof_files(row)
    if row["status"] == "accepted":
        return "the limit is in the catalogue"
    return UNHELD[row["status"]]


def status_word(row: dict) -> str:
    if row["status"] == "not_applicable":
        return f"{STATUS_WORDS['not_applicable']}: Docker design"
    return STATUS_WORDS[row["status"]] + (f" {NOTED}" if row["status"] == "closed" and row.get("note") else "")


def are(count: int, one: str, many: str) -> str:
    """`1 is open`, `3 are open`: the count with the verb that agrees with it."""
    return f"{count} is {one}" if count == 1 else f"{count} are {many}"


def headline(rows: list[dict]) -> str:
    """The counts sentence at the top of the page."""
    n = {s: sum(r["status"] == s for r in rows) for s in STATUS_WORDS}
    unmitigated = [r for r in rows if r["status"] == "planned"]
    sev = {s: sum(r["severity"] == s for r in unmitigated) for s in ("critical", "high")}
    return (f"{len(rows)} listed attacks; {n['closed'] + n['interim']} have a test that holds a control"
            f" ({n['closed']} closed, {n['interim']} narrowed). {are(n['hole'], 'open', 'open')},"
            f" {are(n['accepted'], 'an accepted limit', 'accepted limits')},"
            f" and {are(n['planned'], 'not built', 'not built')}, which means nothing mitigates them today"
            f" ({sev['critical']} of those are critical and {sev['high']} high)."
            f" {n['not_applicable']} more are not applicable: they describe a microVM design that this Docker product does not have.")


def table(header: list[str], lines: list[list[str]]) -> list[str]:
    return (["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
            + ["| " + " | ".join(cell(c) for c in line) + " |" for line in lines])


#: The summary table's statuses in its order, each with what it means: `docs/security.md` carries it, held by the test beside this tool.
SUMMARY_MEANINGS = {"closed": "a test holds the control", "interim": "a test holds a control; a known residual remains",
                    "hole": "a known way through, nothing enforced", "planned": "nothing mitigates it yet",
                    "accepted": "a stated limit, by decision",
                    "not_applicable": "a microVM design this Docker product does not have"}


def status_table(rows: list[dict]) -> str:
    """The rows per status and how many of them are critical, as the table `docs/security.md` shows under "Where it stands"."""
    lines = [[STATUS_WORDS[status], meaning, str(sum(r["status"] == status for r in rows)),
              str(sum(r["status"] == status and r["severity"] == "critical" for r in rows))]
             for status, meaning in SUMMARY_MEANINGS.items()]
    return "\n".join(table(["Status", "Meaning", "Rows", "Critical"], lines))


def render() -> str:
    rows, owasp, public = load()
    open_ids = {r["id"] for r in rows if r["status"] == "hole"}
    missing = sorted(open_ids - set(public))
    if missing:
        raise SystemExit(f"open rows need a public sentence in security/attacks/public.json: {missing}")
    stale = sorted(set(public) - open_ids)
    if stale:
        print(f"public.json holds sentences for rows that are no longer open (remove them): {stale}", file=sys.stderr)
    rank = {s: i for i, s in enumerate(STATUS_WORDS)}
    ordered = sorted(rows, key=lambda r: (rank[r["status"]], SEVERITY_ORDER[r["severity"]], r["id"]))
    out = [
        "# Security coverage",
        "",
        "<!-- Generated by tools/gen_security_coverage.py from security/attacks/catalogue.json, owasp.json and public.json."
        " Do not edit by hand: edit those files and run the tool. -->",
        "",
        "What OpenAssist stops, what it only narrows, and what is still open. " + headline(rows)
        + " A test on every merge holds each closed or narrowed row.",
        "",
        f"Every row is a line of [`security/attacks/catalogue.json`]({CATALOGUE_LINK}), which holds its control, what"
        " remains and its walls by name; its rules are in [`security/attacks/README.md`](../../security/attacks/README.md)."
        " [The security model](../security.md) says which controls are boundaries and which are heuristics;"
        " [`SECURITY.md`](../../SECURITY.md) says how to report a vulnerability. Open rows show what an attacker gains and"
        " what bounds it today, not how to do it.",
        "",
        "## Every attack",
        "",
        "Open first, then narrowed, accepted limits, closed, not built and not applicable. Held by: the test files (or Go"
        " packages) that hold a closed or narrowed row. Not built means unmitigated today. Not applicable means the row"
        " describes a microVM design this product, which runs on Docker, does not have.",
        "",
        f"{NOTED} Closed, with a stated limit: the row's note in [the catalogue]({CATALOGUE_LINK}) says what the control covers"
        " and what remains.",
        "",
    ]
    out += table(["ID", "Attack", "Severity", "Status", "Held by"],
                 [[r["id"], attack_class(r["title"]), r["severity"], status_word(r), held_by(r)]
                  for r in ordered])
    out.append("")
    for key in sorted(owasp):
        out += [f"## {owasp[key]['name']}", ""]
        lines = []
        for oid, name in owasp[key]["ids"].items():
            tagged = [r for r in ordered if oid in r["owasp"]]
            lines.append([f"{oid} {name}", *(str(sum(r["status"] == s for r in tagged)) for s in STATUS_WORDS),
                          ", ".join(r["id"] for r in tagged)])
        out += table(["OWASP id", *STATUS_WORDS.values(), "Attacks"], lines)
        out.append("")
    out += ["## The open attacks", ""]
    for r in ordered:
        if r["status"] == "hole":
            out += [f"**{r['id']}** ({r['severity']}). {cell(public[r['id']]['sentence'])}", ""]
    out += ["## The tests behind each boundary", "",
            "Each boundary and heuristic [the security model](../security.md) states, and the tests that hold it, from"
            " [`security/attacks/boundaries.json`](../../security/attacks/boundaries.json). A live-stack check runs against"
            " a running install (`make journey`); the rest run on every merge.", ""]
    for b in boundaries():
        out += [f"**{b['name']}.** " + ", ".join(wall(w) for w in b["walls"]) + ".", ""]
    return "\n".join(out).rstrip("\n") + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when the committed page is stale")
    args = parser.parse_args(argv)
    page = render()
    if args.check:
        if not PAGE.exists() or PAGE.read_text(encoding="utf-8") != page:
            print(f"{PAGE.relative_to(ROOT)} is stale: run `uv run python tools/gen_security_coverage.py`", file=sys.stderr)
            return 1
        return 0
    PAGE.write_text(page, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
