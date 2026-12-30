"""`.gitleaksignore` excuses only what the first public commit was reviewed with. A history entry must name that commit; a
tree entry must name a line whose text is, word for word, a line that commit's own entry names in the same file for the
same rule. So neither a second root nor an edited fixture line can carry an excuse to a new secret."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
#: The first public commit, reviewed line by line before the repository went public. Never derived from HEAD.
REVIEWED = "abd409c7a0b165ce6de7ca48d4457658961a6309"
_SHA = re.compile(r"[0-9a-f]{40}")


def _line(text: str, number: str) -> str | None:
    lines = text.splitlines()
    return lines[int(number) - 1] if number.isdigit() and 0 < int(number) <= len(lines) else None


def unexcusable(entries, reviewed, now, then):
    """The entries that excuse anything but the reviewed fixtures. `now(file)` and `then(file)` read a file in the tree
    and at the reviewed commit; a missing file reads as ''."""
    history, tree, bad = {}, [], []
    for entry in entries:
        parts = entry.split(":")
        if _SHA.fullmatch(parts[0]):
            if parts[0] != reviewed or len(parts) != 4:
                bad.append(entry)
            else:
                history.setdefault((parts[1], parts[2]), []).append(parts[3])
        else:
            tree.append(entry)
    for entry in tree:
        parts = entry.rsplit(":", 2)
        current = _line(now(parts[0]), parts[2]) if len(parts) == 3 else None
        if current is None or current not in {_line(then(parts[0]), n) for n in history.get((parts[0], parts[1]), [])}:
            bad.append(entry)
    return bad


def _now(file: str) -> str:
    path = ROOT / file
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def _then(file: str) -> str:
    out = subprocess.run(["git", "show", f"{REVIEWED}:{file}"], cwd=ROOT, capture_output=True)
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else ""


def test_every_entry_excuses_only_a_reviewed_fixture():
    entries = [ln for ln in (ROOT / ".gitleaksignore").read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    assert entries, "the reviewed fixtures are listed"
    assert unexcusable(entries, REVIEWED, _now, _then) == []


def test_another_root_or_an_edited_line_is_refused():
    other = "1" * 40
    reviewed = {"t.py": "a\nKEY=fake\n"}
    tree = {"t.py": "a\nKEY=fake\n", "u.py": "a\nKEY=fake\n"}
    entries = [f"{REVIEWED}:t.py:generic-api-key:2", f"{other}:t.py:generic-api-key:2",
               "t.py:generic-api-key:2", "t.py:generic-api-key:1", "u.py:generic-api-key:2"]
    assert unexcusable(entries, REVIEWED, lambda f: tree.get(f, ""), lambda f: reviewed.get(f, "")) == [
        f"{other}:t.py:generic-api-key:2", "t.py:generic-api-key:1", "u.py:generic-api-key:2"]
    edited = {"t.py": "a\nKEY=real\n"}
    assert unexcusable([f"{REVIEWED}:t.py:generic-api-key:2", "t.py:generic-api-key:2"], REVIEWED,
                       lambda f: edited.get(f, ""), lambda f: reviewed.get(f, "")) == ["t.py:generic-api-key:2"]
