"""The dependency scan's job summary: `python3 tools/deps_scan_summary.py <reports-dir> [--fail]` prints Markdown.

Reads what the scanners of .github/workflows/deps-scan.yml wrote (pip-audit.json, npm-audit.json,
govulncheck.json) and counts findings. A report that is missing, truncated or of another shape is said so: an empty
summary would read as clean. It exits 0, or with `--fail` 1 when there is a finding or a report it cannot read, so an
open advisory turns the scheduled run red.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

MAX_ROWS = 50


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _records(value: Any) -> list[dict[str, Any]] | None:
    """A list of dicts, or None for anything else: a report of another shape is unreadable, never clean."""
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        return None
    return value


def _go_stream(path: Path) -> list[dict[str, Any]]:
    """govulncheck -format json is pretty-printed objects back to back, not one document."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    decoder, at, out = json.JSONDecoder(), 0, []
    try:
        while (at := len(text) - len(text[at:].lstrip())) < len(text):
            obj, at = decoder.raw_decode(text, at)
            out.append(obj)
    except ValueError:
        return []
    return [obj for obj in out if isinstance(obj, dict)]


def pip(doc: Any) -> list[str] | None:
    deps = _records(doc.get("dependencies")) if isinstance(doc, dict) else None
    if deps is None:
        return None
    rows = set()
    for dep in deps:
        vulns = _records(dep.get("vulns", []))
        if vulns is None:
            return None
        rows |= {f"{dep.get('name', '?')} {dep.get('version', '?')}: {v.get('id', '?')}" for v in vulns}
    return sorted(rows)


def npm(doc: Any) -> list[str] | None:
    vulns = doc.get("vulnerabilities") if isinstance(doc, dict) else None
    if not isinstance(vulns, dict) or not all(isinstance(v, dict) for v in vulns.values()):
        return None
    return sorted(f"{name}: {v.get('severity', '?')}" for name, v in vulns.items())


def go(stream: list[dict[str, Any]]) -> list[str] | None:
    """Advisories whose vulnerable symbol the code calls: the only level govulncheck's text mode
    counts. Without a `config` message the scan did not run to the end."""
    if not any("config" in m for m in stream):
        return None
    traces = [(m["finding"].get("osv", "?"), _records(m["finding"].get("trace")) or []) for m in stream
              if isinstance(m.get("finding"), dict)]
    return sorted({f"{osv} in {t[0].get('module', '?')}" for osv, t in traces if t and t[0].get("function")})


def sections(reports: Path) -> dict[str, list[str] | None]:
    """Each scanner's findings, or None when its report cannot be read."""
    return {
        "Python (pip-audit, dev included)": pip(_load(reports / "pip-audit.json")),
        "npm (npm audit, dev included)": npm(_load(reports / "npm-audit.json")),
        "Go (govulncheck, called symbols)": go(_go_stream(reports / "govulncheck.json")),
    }


def summarize(reports: Path) -> str:
    out = ["## Dependency scan", ""]
    found = sections(reports)
    for title, rows in found.items():
        out.append(f"### {title}: {'no usable report, see the step log' if rows is None else len(rows)}")
        out += [f"- {row}" for row in (rows or [])[:MAX_ROWS]]
    return "\n".join([*out, "", f"**Findings: {sum(len(r or []) for r in found.values())}**", ""])


def main(argv: list[str]) -> int:
    fail = "--fail" in argv
    reports = Path(next((a for a in argv if a != "--fail"), "reports"))
    sys.stdout.write(summarize(reports))
    return 1 if fail and any(rows is None or rows for rows in sections(reports).values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
