"""What Mara Voss's console holds when a picture is taken of it, put there through the product's own doors.

Nothing here writes to a database or a volume directly: the account is made the way a browser makes it, the provider is enrolled and its card
tapped, her notes are written through the owner's note route, her chats are turns the stub answers from `deploy/capture/demo-book.json`, her task
is saved and switched on by its card, and her plugin is installed by the install route and its card. What the persona says and has is
fictional, from the memory benchmark's fixtures (`tests/fixtures/memory-bench/`) and the book.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import urllib.parse
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "memory-bench" / "memory"
#: Her notes: the head, a week of days, and the people she mentions most. The fixture's areas carry frontmatter the product writes itself, so the note route refuses them.
NOTES = ("MEMORY.md", "memory/2026-11-03.md", "memory/2026-11-05.md", "memory/2026-11-07.md", "memory/2026-11-08.md",
         "memory/2026-11-09.md", "memory/2026-11-10.md", "memory/people/petra.md", "memory/people/theo.md", "memory/people/kai.md")
MODEL = "custom/stub-large"
#: The folder her Filesystem plugin may read, on the host: fixed, so the path on the plugin's page is a tidy one. Made before the stack comes up and
#: emptied after it, and nothing outside it is touched.
NOTES_FOLDER = Path("/var/tmp/oa-screens/Notes")
FOLDER_FILES = {
    "trip-ideas.txt": "Lisbon weekend\n- flights: check Petra can do the 17th\n- book the tram tour\n",
    "house-jobs.txt": "Kitchen\n- the tiler measures on Thursday\n- ask for the quote in writing\n",
}
#: What the book answers (`deploy/capture/demo-book.json`) and the titles she gave the chats, oldest first; the first has the same
#: phrase as the book's entry, so a title and a question never need to be kept in step by anything but this list.
CHATS = (
    ("The week ahead", "What is on my plate this week?"),
    ("Kettle", "Search the web for how to descale a kettle and tell me the best method."),
    ("Friday dinner", "Plan a Friday dinner for friends who eat anything."),
)
#: Her standing tasks, said as a person says them: the product reads the sentence (`POST /schedule/tasks/understand`), the owner's tap turns each on.
TASKS = (
    "Every Monday at 8am, summarise my week from my notes and put it on Today",
    "Every Sunday at 6pm, remind me to plan the dinners for next week",
)
#: A line the fixture holds about health; the pictures are of her week, so it is left out of the note that heads her memory.
LEFT_OUT = "allerg"


#: The run that made the folder writes this token into it and into its home; only that run's teardown removes the folder.
OWNER_MARK = ".capture-run"
HOME_TOKEN = "notes-folder.token"


def make_the_notes_folder(home: Path, root: Path | None = None) -> None:
    """Her notes folder: two small text files, readable by a room's user and nobody's to write. The folder is made here or
    not at all: one that exists is another run's, or not ours, and is never written into."""
    root = root or NOTES_FOLDER.parent
    try:
        root.mkdir(mode=0o755)
    except FileExistsError:
        raise SystemExit(f"screens: {root} exists already. A run that failed left it, or it is not ours: look, remove it, "
                         "then run again (`down --home <dir>` removes one its own run made)") from None
    token = secrets.token_hex(16)
    (root / OWNER_MARK).write_text(token, encoding="utf-8")
    (home / HOME_TOKEN).write_text(token, encoding="utf-8")
    notes = root / NOTES_FOLDER.name
    notes.mkdir(mode=0o755)
    for parent in (root, notes):
        parent.chmod(0o755)
    for name, text in FOLDER_FILES.items():
        (notes / name).write_text(text, encoding="utf-8")
        (notes / name).chmod(0o644)


def owns_the_notes_folder(home: Path, root: Path | None = None) -> bool:
    """Whether the run kept in `home` made the folder: the folder is the capture's lock, so this is whether it owns the run."""
    root = root or NOTES_FOLDER.parent
    try:
        return (home / HOME_TOKEN).read_text(encoding="utf-8") == (root / OWNER_MARK).read_text(encoding="utf-8")
    except OSError:
        return False


def remove_the_notes_folder(home: Path, root: Path | None = None) -> bool:
    """The folder `make_the_notes_folder` made for this home, and only if its mark is this home's token: exactly the files
    written, the mark, then the folders if nothing else is in them. Whether it removed anything."""
    root = root or NOTES_FOLDER.parent
    if not owns_the_notes_folder(home, root):
        return False
    notes = root / NOTES_FOLDER.name
    for name in FOLDER_FILES:
        (notes / name).unlink(missing_ok=True)
    (root / OWNER_MARK).unlink(missing_ok=True)
    (home / HOME_TOKEN).unlink(missing_ok=True)
    for parent in (notes, root):
        try:
            parent.rmdir()
        except OSError:
            pass
    return True


def the_account(J, owner: str, password: str) -> str:
    """The account, made the way the browser makes it; the cookie it signs in with."""
    code, said, headers = J.form_post(f"http://127.0.0.1:{J.PORT}/api/v1/setup", {"username": owner, "password": password, "confirm": password})
    cookie = J.cookie_from(headers)
    J.say("the account is made and signed in", code == 303 and bool(cookie), f"HTTP {code}: {said[:120]}")
    return cookie


def enrol_the_stub(J, bearer: str) -> None:
    """The stub's two models in the picker and as the chain: key in, card tapped, chain written, the stub the reader of pages."""
    code, out = J._enrol(bearer, free=True)
    card = (J._the_card(bearer).get("rows") or [{}])[0]
    J.say("the stub is enrolled and its card waits", code == 200 and "id" in card, json.dumps(out)[:160])
    tapped = J._approve(bearer, card.get("id", 0))
    rows = sorted(r for r in J._picker_rows(bearer) if r.startswith("custom/"))
    J.say("the tap fills the picker with the stub's models", tapped.get("http") == 200 and rows == sorted(J.CHAIN), f"{tapped.get('http')}: {rows}")
    code, said, _ = J.call(J._door("/settings"), method="PUT", bearer=bearer, body={"values": {
        "models.chain": J.CHAIN, "models.background": [MODEL], "models.reader_class": MODEL}})
    J.say("the chain, the background models and the page reader are the stub's", code == 200, f"HTTP {code}: {said[:160]}")


def write_the_notes(J, bearer: str) -> None:
    """Her memory folder, a file at a time through the owner's note route."""
    for name in NOTES:
        text = "".join(line for line in (FIXTURE / name).read_text(encoding="utf-8").splitlines(keepends=True) if LEFT_OUT not in line.lower())
        code, said, _ = J.call(J._door("/memory/notes/" + urllib.parse.quote(name)), method="PUT", bearer=bearer, body={"text": text})
        J.say(f"the note {name} is written", code == 200, f"HTTP {code}: {said[:160]}")


def hold_the_chats(J, bearer: str) -> None:
    """Her older chats: each a session of its own and one turn the stub answers from the book, so the list and the threads are not empty."""
    for title, question in CHATS:
        session = J.a_session(bearer, title)
        turn = J.a_turn(bearer, session, {"content": question, "model": MODEL}) if session else {"failed": "no session"}
        J.say(f"the chat {title!r} is answered", bool(session) and not turn["failed"] and "done" in turn["names"], str(turn["failed"])[:160])


def set_the_tasks(J, bearer: str) -> None:
    """Each sentence read by the product, saved, and its one card tapped: a task is written off, and the tap is what turns it on."""
    for sentence in TASKS:
        code, said, _ = J.call(J._door("/schedule/tasks/understand"), method="POST", bearer=bearer, body={"sentence": sentence, "tz": "UTC"})
        fields = (J.last_json(said) or {}).get("fields")
        J.say(f"the product reads {sentence[:40]!r}", code == 200 and bool(fields), f"HTTP {code}: {said[:160]}")
        if not fields:
            continue
        code, said, _ = J.call(J._door("/schedule/tasks"), method="POST", bearer=bearer, body=fields)
        saved = J.last_json(said) or {}
        J.say(f"the task {fields['name']} is saved", code == 201, f"HTTP {code}: {said[:160]}")
        if saved.get("approval"):
            J.say("its card is tapped", J._approve(bearer, saved["approval"]).get("http") == 200)


def everything(J, bearer: str, say: Callable[[str], None]) -> None:
    enrol_the_stub(J, bearer)
    write_the_notes(J, bearer)
    hold_the_chats(J, bearer)
    set_the_tasks(J, bearer)


def remove_the_rooms(say: Callable[[str], None]) -> None:
    """The rooms this stack's own broker started, by its owner label: a room is not a compose service, so `down -v` leaves it, and the engine
    is shared, so nothing is removed by a name pattern. The broker's owner is read from its own journal; a stack that is already gone has none."""
    from journey import hops, kit as J  # noqa: PLC0415

    try:
        owner = (J.in_rooms(hops._BROKER_OWNER).strip().splitlines() or [""])[-1]
    except (subprocess.SubprocessError, OSError):
        owner = ""
    if len(owner) != 16 or any(c not in "0123456789abcdef" for c in owner):
        return
    shown = J._docker("ps", "-a", "--filter", f"label=openassist.room.owner={owner}", "--format", '{{.Label "openassist.room"}}').stdout or ""
    for room in sorted(set(shown.split())):
        if len(room) == 16 and room not in J.ROOMS_STARTED:
            J.ROOMS_STARTED.append(room)
    if J.ROOMS_STARTED:
        say(f"removing {len(J.ROOMS_STARTED)} room(s) this stack's broker started")
    J.remove_the_rooms_this_run_started()
