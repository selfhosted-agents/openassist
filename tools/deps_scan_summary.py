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


def _dicts(value: Any) -> list[dict[str, Any]]:
    """The dict entries of a list, or of a name -> dict mapping (npm), with the name kept."""
    if isinstance(value, dict):
        value = [{"name": k, **v} for k, v in value.items() if isinstance(v, dict)]
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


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
    if not isinstance(doc, dict) or "dependencies" not in doc:
        return None
    return sorted({f"{d.get('name', '?')} {d.get('version', '?')}: {v.get('id', '?')}"
                   for d in _dicts(doc["dependencies"]) for v in _dicts(d.get("vulns"))})


def npm(doc: Any) -> list[str] | None:
    if not isinstance(doc, dict) or "vulnerabilities" not in doc:
        return None
    return sorted(f"{v.get('name', '?')}: {v.get('severity', '?')}" for v in _dicts(doc["vulnerabilities"]))


def go(stream: list[dict[str, Any]]) -> list[str] | None:
    """Advisories whose vulnerable symbol the code calls: the only level govulncheck's text mode
    counts. Without a `config` message the scan did not run to the end."""
    if not any("config" in m for m in stream):
        return None
    traces = [(m["finding"].get("osv", "?"), _dicts(m["finding"].get("trace"))) for m in stream
              if isinstance(m.get("finding"), dict)]
    return sorted({f"{osv} in {t[0].get('module', '?')}" for osv, t in traces if t and t[0].get("function")})


def sections(reports: Path) -> dict[str, list[str] | None]:
    """Each scanner's findings, or None when its report cannot be read."""
    return {
        "Python (pip-audit)": pip(_load(reports / "pip-audit.json")),
        "npm (npm audit --omit=dev)": npm(_load(reports / "npm-audit.json")),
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
