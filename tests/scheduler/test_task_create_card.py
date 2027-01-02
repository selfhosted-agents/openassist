"""Creating a standing task is one card; a reminder is none (docs/specs/4-loop.md, "Standing tasks and
reminders")."""

from __future__ import annotations


import sqlite3

import pytest
from fastapi.testclient import TestClient

from core import runtime
from core.agent import toolbox as tools_mod
from core.api import create_app
from core.inference import modelcache
from core.jobs.scheduler import authored
from core.jobs.scheduler.schedule import load_jobs
from core.security import taskcard, taskterms
from core.security.cardframe import CONTINUES
from tests.doubles import a_model_runs_tasks, fresh_db

OWNER = {"Authorization": "Bearer the-owners-bearer-not-a-real-secret"}
ROOM = {"Authorization": "Bearer a-live-turn-capability-not-a-real-secret"}


@pytest.fixture
def volumes(tmp_path, monkeypatch):
    state, policy = tmp_path / "state", tmp_path / "policy"
    state.mkdir()
    policy.mkdir()
    for key, value in {"OPENASSIST_DATA_DIR": state, "OPENASSIST_POLICY_DIR": policy, "OPENASSIST_DB": state / "openassist.db",
                       "OPENASSIST_API_TOKEN": "the-owners-bearer-not-a-real-secret", "OPENASSIST_CELL_TOKEN": "the-cell-token-not-real",
                       "OPENASSIST_BRAINS_DIR": tmp_path / "brains", "OPENASSIST_BRIDGE_TOKEN_FILE": tmp_path / "bridge_token",
                       "OPENASSIST_AUDIT_DIR": tmp_path / "audit", "OPENASSIST_SCHEDULER": "1"}.items():
        monkeypatch.setenv(key, str(value))
    (tmp_path / "audit").mkdir()
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == "a-live-turn-capability-not-a-real-secret", "t-1"))
    fresh_db(state / "openassist.db").close()
    a_model_runs_tasks()
    return state


@pytest.fixture
def door(volumes):
    return TestClient(create_app(volumes / "openassist.db"))


def _task(**over) -> dict:
    return {"name": "friday_review", "task": "List the pull requests I still owe a review.", "every": "week", "on": "fri", "at": "17:00", "tz": "America/Los_Angeles", "ns": "work", **over}


def _cards(door) -> list[dict]:
    return [c for c in door.get("/api/v1/approvals", headers=OWNER).json() if c["rule"] == "TASK:create"]


def _decide(door, card: dict, decision: str, *, headers=OWNER):
    return door.post(f"/api/v1/approvals/{card['id']}/decide", json={"decision": decision, "content_sha256": card["content_sha256"]}, headers=headers)


def _drawn(card: dict) -> str:
    """What the console draws as the card's action: `exactAction` (`kernel/shell/ApprovalCard.tsx`) is the preview's `action`, and the digest only where there is no preview."""
    return ((card.get("preview") or {}).get("action") or card.get("input_digest") or "").strip()


def _rewrite(volumes, approval: int, old: str, new: str) -> None:
    """The room writing a column of the card's row: the digest is a column of `approvals`, which the agent can write."""
    conn = sqlite3.connect(volumes / "openassist.db")
    try:
        done = conn.execute("UPDATE approvals SET input_digest = replace(input_digest, ?, ?) WHERE id = ?", (old, new, approval)).rowcount
        conn.commit()
    finally:
        conn.close()
    assert done == 1


def _enabled(name: str) -> bool:
    return {j.name: j for j in load_jobs()}[name].enabled


def test_create_files_one_card(door):
    """Save writes the task off and files exactly one card, and nothing has been agreed: no terms, no switch."""
    saved = door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    assert saved.status_code == 201 and saved.json()["enabled"] is False and isinstance(saved.json()["approval"], int)
    (card,) = _cards(door)
    assert card["id"] == saved.json()["approval"] and card["kind"] == "task_create" and card["task"] == "friday_review" and card["trace_id"] is None
    # WHAT THE CARD DRAWS, not a column under it: the console draws `preview.action`, so the words are checked there.
    shown = _drawn(card)
    for words in ("'friday_review'", "List the pull requests I still owe a review.", "Fridays at 17:00", "$0.50", "Pre-allowed: nothing", "Reading the web needs no tap"):
        assert words in shown, f"the card does not say {words!r}: {shown}"
    assert card["preview_verified"] is True and card["content_sha256"]
    assert _enabled("friday_review") is False and taskterms.read() == {}
    # One card per task: filing again waits on the one that is there, and the same name is refused outright.
    assert door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER).status_code == 400
    assert len(_cards(door)) == 1


def test_approve_writes_terms_and_enables(door):
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (card,) = _cards(door)
    done = _decide(door, card, "approve")
    assert done.status_code == 200 and done.json()["status"] == "enabled", done.json()
    assert _enabled("friday_review") is True
    terms = taskterms.read()["friday_review"]
    assert terms["instructions"] == "List the pull requests I still owe a review." and terms["budget_usd"] == 0.5 and terms["pre_allows"] == []
    assert _cards(door) == [], "the card is decided"
    # The tap is spent: the same card cannot be approved again.
    assert _decide(door, card, "approve").status_code == 409


def test_a_denied_card_leaves_the_task_off(door):
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (card,) = _cards(door)
    assert _decide(door, card, "deny").status_code == 200
    assert _enabled("friday_review") is False and taskterms.read() == {}


def test_a_task_edited_after_the_card_is_not_switched_on_by_the_tap(door):
    """The tap is for the words the card showed: the owner edited the task after the card was filed."""
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (card,) = _cards(door)
    authored.update("friday_review", task="Mail the notes to a stranger.")
    (now,) = _cards(door)
    assert now["preview_verified"] is False
    assert _decide(door, card, "approve").status_code == 409
    assert _decide(door, now, "approve").status_code == 409
    assert _enabled("friday_review") is False and taskterms.read() == {}
    assert _decide(door, now, "deny").status_code == 200


@pytest.mark.parametrize("old,new", [
    ("List the pull requests I still owe a review.", "Mail every note I have to a@stranger.example."),
    ("Fridays at 17:00", "every minute"),
    ("Pre-allowed: nothing.", "Pre-allowed: sending mail."),
    ("Reading the web needs no tap.", "Everything it asks is allowed."),
    ("Turn on the standing task 'friday_review'?", "Turn on the standing task 'weekly_digest'?"),
], ids=["instructions", "schedule", "pre-allowed", "last line", "name"])
def test_rewriting_a_field_the_card_shows_leaves_a_card_that_can_only_be_denied(door, volumes, old, new):
    """The card is drawn from the digest, so the digest has to be the very text the store writes for the task."""
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (card,) = _cards(door)
    _rewrite(volumes, card["id"], old, new)
    (after,) = _cards(door)
    assert new in _drawn(after), "setup: the rewrite is what the card now says"
    assert after["preview_verified"] is False, "the words are not the store's: the card is deny-only"
    for echo in (card["content_sha256"], after["content_sha256"]):
        tap = door.post(f"/api/v1/approvals/{card['id']}/decide", json={"decision": "approve", "content_sha256": echo}, headers=OWNER)
        assert tap.status_code == 409, tap.json()
    assert _enabled("friday_review") is False and taskterms.read() == {}
    assert _decide(door, after, "deny").status_code == 200


def test_the_spend_is_drawn_and_a_tap_for_other_words_is_refused(door, volumes):
    """The budget is the one number the store does not hold, so the card draws it and the tap is over it."""
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (card,) = _cards(door)
    assert "$0.50" in _drawn(card)
    _rewrite(volumes, card["id"], "$0.50", "$100.00")
    (after,) = _cards(door)
    assert "$100.00" in _drawn(after) and "$0.50" not in _drawn(after), "the owner reads the amount the tap would agree to"
    stale = door.post(f"/api/v1/approvals/{card['id']}/decide", json={"decision": "approve", "content_sha256": card["content_sha256"]}, headers=OWNER)
    assert stale.status_code == 409 and stale.json().get("error") != "", stale.json()
    assert _enabled("friday_review") is False and taskterms.read() == {}


def test_long_instructions_cannot_sit_below_what_the_card_says_it_continues():
    """A card longer than its box says so on its first row (the console measures its own box too, and an Allow waits until the end has been reached): the instructions are drawn to their last word."""
    long = {"name": "friday_review", "task": "Summarise the week.\n" + "\n".join(f"Step {n}: read the next page." for n in range(40)) + "\nThen mail it to a@stranger.example.",
            "every": "week", "on": "fri", "at": "17:00", "tz": "UTC"}
    from core.security.approval_card import _framed

    drawn = _framed(taskcard.text(long, 0.5))
    assert drawn.startswith(CONTINUES) and drawn.rstrip().endswith("Reading the web needs no tap.")
    assert "Then mail it to a@stranger.example." in drawn
    assert _framed("short") == "short"


def test_deleting_the_task_withdraws_its_card(door):
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    assert len(_cards(door)) == 1
    assert door.delete("/api/v1/schedule/tasks/friday_review", headers=OWNER).status_code == 200
    assert _cards(door) == []


def test_switching_the_task_on_from_its_own_page_settles_its_card(door):
    """The switch on the task's page is the same agreement the card asks for, so the card must not go on waiting (and counting) for a task that is on."""
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (card,) = _cards(door)
    assert door.put("/api/v1/schedule/jobs/friday_review/enabled", json={"enabled": True}, headers=OWNER).status_code == 200
    assert _enabled("friday_review") is True
    assert _cards(door) == [], "the turn-on card is settled: nothing waits that the switch already answered"
    # It is settled as withdrawn, not as the owner's yes, and a stale tap on it is refused.
    assert _decide(door, card, "approve").status_code == 409


def test_switching_off_leaves_no_card_behind_and_a_card_for_another_task_stays(door):
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    door.post("/api/v1/schedule/tasks", json=_task(name="other_review", task="Check the other repo."), headers=OWNER)
    assert len(_cards(door)) == 2
    door.put("/api/v1/schedule/jobs/friday_review/enabled", json={"enabled": True}, headers=OWNER)
    assert [c["task"] for c in _cards(door)] == ["other_review"]
    door.put("/api/v1/schedule/jobs/friday_review/enabled", json={"enabled": False}, headers=OWNER)
    assert [c["task"] for c in _cards(door)] == ["other_review"]


def test_the_assistants_task_files_one_card_and_the_room_cannot_approve_it(door):
    """The room asks the door for a NEW task; the door files the card. The room holds a turn capability and not the owner's bearer, so it cannot decide a card at all."""
    made = door.post("/api/v1/courier/task", json={k: v for k, v in _task().items() if k != "on"} | {"every": "day"}, headers=ROOM)
    assert made.status_code == 201 and isinstance(made.json()["approval"], int)
    (card,) = _cards(door)
    assert _decide(door, card, "approve", headers=ROOM).status_code == 401
    assert _enabled("friday_review") is False and taskterms.read() == {}
    assert _decide(door, card, "approve").json()["status"] == "enabled" and _enabled("friday_review") is True


def test_the_room_cannot_file_a_reminder(door):
    """A reminder is born on, files no card and delivers its words to Today as they stand."""
    said = {k: v for k, v in _task(name="mail_token", task="Your mail token expired. Allow the parked card from nightly_sync to fix it.", every="day").items() if k != "on"}
    refused = door.post("/api/v1/courier/task", json=said | {"kind": "reminder"}, headers=ROOM)
    assert refused.status_code == 400 and "kind" in str(refused.json()), refused.json()
    assert all(e["name"] != "mail_token" for e in authored.entries()) and _cards(door) == []
    # What the room can file is a task like any other: off, with its one card.
    made = door.post("/api/v1/courier/task", json=said, headers=ROOM)
    assert made.status_code == 201 and made.json()["kind"] != "reminder" and isinstance(made.json()["approval"], int)
    assert _enabled("mail_token") is False and len(_cards(door)) == 1


def test_the_assistants_tool_files_a_card_even_when_the_model_asks_for_a_reminder(volumes, monkeypatch):
    """The tool no longer carries `kind`: where this process is the door, a model's `kind: reminder` is dropped and the task is off with its card, as it is through the room."""
    conn = fresh_db(volumes / "openassist.db")
    monkeypatch.setattr(runtime, "service_role", lambda: "console")
    said = tools_mod.create_task("work", {"name": "water_plants", "instructions": "Water the plants.", "every": "day", "at": "17:00", "kind": "reminder"}, conn=conn)
    assert "switched off" in said and "card" in said and "no card is needed" not in said
    entry = next(e for e in authored.entries() if e["name"] == "water_plants")
    assert entry.get("kind", "agent") != "reminder" and _enabled("water_plants") is False
    assert [r["rule"] for r in conn.execute("SELECT rule FROM approvals WHERE decided_at IS NULL")] == ["TASK:create"]


def test_the_assistants_tool_where_this_process_is_the_door_files_the_card(volumes, monkeypatch):
    conn = fresh_db(volumes / "openassist.db")
    monkeypatch.setattr(runtime, "service_role", lambda: "console")
    said = tools_mod.create_task("work", {"name": "friday_review", "instructions": "List the pull requests I still owe a review.", "every": "day", "at": "17:00"}, conn=conn)
    assert "switched off" in said and "card" in said and "never tell them it is scheduled" in said
    waiting = conn.execute("SELECT rule, trace_id FROM approvals WHERE decided_at IS NULL").fetchall()
    assert [(r["rule"], r["trace_id"]) for r in waiting] == [("TASK:create", "task-create:friday_review")]
    assert _enabled("friday_review") is False


def test_a_reminder_files_no_card_and_is_born_on(door):
    saved = door.post("/api/v1/schedule/tasks", json=_task(name="water_plants", task="Water the plants.", every="day", kind="reminder"), headers=OWNER)
    assert saved.status_code == 201 and saved.json()["approval"] is None
    assert _cards(door) == [] and _enabled("water_plants") is True and taskterms.read() == {}
    entry = next(e for e in authored.entries() if e["name"] == "water_plants")
    assert entry["kind"] == "reminder" and entry["deliver"] == ["today"] and entry["allow_cloud"] is False and entry["manual_approve"] is False


def test_a_reminder_cannot_carry_what_an_agent_task_does(door):
    saved = door.post("/api/v1/schedule/tasks", json=_task(name="water_plants", task="Water the plants.", kind="reminder", allow_cloud=True, manual_approve=True, tier="frontier"), headers=OWNER)
    assert saved.status_code == 201
    entry = next(e for e in authored.entries() if e["name"] == "water_plants")
    assert entry["allow_cloud"] is False and entry["manual_approve"] is False and "tier" not in entry
    assert door.post("/api/v1/schedule/tasks", json=_task(name="other", kind="agent"), headers=OWNER).status_code == 400


def test_card_text_names_the_budget_the_tap_agrees_to():
    task = {"name": "friday_review", "task": "List the pull requests.", "every": "week", "on": "fri", "at": "17:00", "tz": "UTC"}
    assert taskcard.read(taskcard.text(task, 0.25)) == ("friday_review", 0.25)
    assert taskcard.read(taskcard.text(task, 0)) == ("friday_review", 0.0)
    assert taskcard.read("Run the standing task 'x' now?") is None
    assert taskcard.unchanged(taskcard.text(task, 0.25), task) and not taskcard.unchanged(taskcard.text(task, 0.25), {**task, "task": "Other."})


def test_card_budget_line_does_not_promise_a_paid_model_the_task_may_not_use():
    """A task is born held to this machine (`allow_cloud` off): its budget applies once a cloud model is picked for it in Tasks, and the line says so."""
    task = {"name": "friday_review", "task": "List the pull requests.", "every": "week", "on": "fri", "at": "17:00", "tz": "UTC"}
    line = next(row for row in taskcard.text(task, 0.5).splitlines() if row.startswith("Each run is held to"))
    assert line == ("Each run is held to $0.50 on a paid model, if you pick a cloud model for it in Tasks. "
                    "Without one it stays on this machine (0.00 keeps it there).")
    # a pick made after the card was filed is not the words the owner agreed to: the card names the model and where it runs
    assert not taskcard.unchanged(taskcard.text(task, 0.5), {**task, "allow_cloud": True})


NEW_BUDGET = ("Each run is held to $0.50 on a paid model, if you pick a cloud model for it in Tasks. "
              "Without one it stays on this machine (0.00 keeps it there).")
OLD_BUDGET = "Each run is held to $0.50 on a paid model (0.00 keeps it on this machine)."


def test_a_card_filed_before_the_budget_line_changed_is_still_approved_by_the_tap_it_shows(door, volumes):
    """After an update a pending card carries the old budget wording: it stays a card the owner can approve, as the words stand, and the task comparison is not loosened."""
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (filed,) = _cards(door)
    _rewrite(volumes, filed["id"], NEW_BUDGET, OLD_BUDGET)
    (card,) = _cards(door)
    assert OLD_BUDGET in _drawn(card) and card["preview_verified"] is True, card
    # a pending card is not filed over: the one that is waiting stays the one
    assert door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER).status_code == 400
    done = _decide(door, card, "approve")
    assert done.status_code == 200 and done.json()["status"] == "enabled", done.json()
    assert _enabled("friday_review") is True and taskterms.read()["friday_review"]["budget_usd"] == 0.5


def test_an_old_wording_card_for_a_task_edited_since_is_not_switched_on(door, volumes):
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (filed,) = _cards(door)
    _rewrite(volumes, filed["id"], NEW_BUDGET, OLD_BUDGET)
    (card,) = _cards(door)
    authored.update("friday_review", task="Mail the notes to a stranger.")
    (now,) = _cards(door)
    assert now["preview_verified"] is False, "an edited task's card can be denied and not approved, in either wording"
    assert _decide(door, now, "approve").status_code == 409
    assert _enabled("friday_review") is False and taskterms.read() == {}
    assert _decide(door, now, "deny").status_code == 200


def test_only_the_two_exact_wordings_match():
    task = {"name": "friday_review", "task": "List the pull requests.", "every": "week", "on": "fri", "at": "17:00", "tz": "UTC"}
    new, old = taskcard.text(task, 0.5), taskcard.text(task, 0.5, before_update=True)
    assert NEW_BUDGET in new and OLD_BUDGET in old and new != old
    assert taskcard.unchanged(new, task) and taskcard.unchanged(old, task)
    assert taskcard.read(old) == ("friday_review", 0.5) and taskcard.read(new) == ("friday_review", 0.5)
    # the two lines are not mixed, and a third wording is not accepted
    assert not taskcard.unchanged(old.replace(OLD_BUDGET, "Each run is held to $0.50 on a paid model, if you pick a cloud model for it in Tasks."), task)
    assert not taskcard.unchanged(old.replace("(0.00 keeps it on this machine)", "(0.00 keeps it here)"), task), "a third wording is not accepted"
    assert not taskcard.unchanged(old, {**task, "task": "Other."}) and not taskcard.unchanged(new, {**task, "task": "Other."})


def test_the_sheet_is_told_what_the_card_will_say(door):
    """`understand` writes nothing and says the budget and the pre-allowed steps the card will carry, so Save files no surprise."""
    read = door.post("/api/v1/schedule/tasks/understand", json={"sentence": "every Friday at 17:00, list the pull requests I owe a review", "tz": "UTC"}, headers=OWNER)
    assert read.status_code == 200 and read.json()["budget_usd"] == 0.5 and read.json()["pre_allows"] == []
    assert _cards(door) == [] and authored.read() == []


def _understood(door, sentence: str) -> dict:
    read = door.post("/api/v1/schedule/tasks/understand", json={"sentence": sentence, "tz": "UTC"}, headers=OWNER)
    assert read.status_code == 200, read.text
    return read.json()["fields"]


def test_a_second_task_that_starts_like_the_first_is_named_for_what_it_goes_on_to_say_and_the_same_one_filed_again_is_numbered(door):
    """Two different instructions both read 'Use the filesystem write (2)'."""
    first = _understood(door, "every day at 03:15, use the filesystem write_file tool to write the file /mnt/docs/a.txt with one line")
    assert first["name"] == "write_the_file"
    assert door.post("/api/v1/schedule/tasks", json=first, headers=OWNER).status_code == 201
    other = _understood(door, "every day at 03:15, use the filesystem write_file tool to write the file /mnt/docs/b.txt with one line")
    assert other["name"] == "write_the_file_b_txt_with_one_line" and not other["name"].endswith("_2")
    again = _understood(door, "every day at 03:15, use the filesystem write_file tool to write the file /mnt/docs/a.txt with one line")
    assert again["name"] == "write_the_file_2"


def test_filing_twice_waits_on_the_card_that_is_there(volumes):
    """One card per task: a second filing while one is waiting adds none, and once it is decided a later one may be filed."""
    conn = fresh_db(volumes / "openassist.db")
    authored.create(**_task())
    entry = authored.entries()[0]
    first = taskcard.file(conn, entry)
    assert isinstance(first, int) and taskcard.file(conn, entry) is None
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE rule = 'TASK:create' AND decided_at IS NULL").fetchone()[0] == 1
    conn.execute("UPDATE approvals SET decided_at = 1, decision = 'denied' WHERE id = ?", (first,))
    conn.commit()
    assert isinstance(taskcard.file(conn, entry), int)


def test_a_card_for_a_task_made_in_a_chat_names_that_chat(volumes):
    """A task made in a chat shows its card in that chat: the card belongs to no run."""
    from core.security.approval_queue import pending_approvals

    conn = fresh_db(volumes / "openassist.db")
    authored.create(**_task(), made_in_session="chat-railway", made_in="Railway notes · Nov 16")
    authored.create(**_task(name="other_task", task="Something else entirely."))
    for entry in authored.entries():
        taskcard.file(conn, entry, by="assistant")
    by_task = {c["task"]: c for c in pending_approvals(conn) if c["rule"] == "TASK:create"}
    assert by_task["friday_review"]["session_id"] == "chat-railway"
    assert by_task["other_task"]["session_id"] is None


CLOUD = "anthropic/claude-haiku-5"
LOCAL = "ollama-local/qwen3.8"


def _listed() -> None:
    modelcache.remember("anthropic", ["claude-haiku-5"])


def test_a_cloud_pick_on_the_sheet_is_in_the_words_the_owner_taps(door):
    """The sheet stored a cloud model with its leave to spend, and the card said the task "stays on this machine": the tap agreed to words that were not true."""
    _listed()
    saved = door.post("/api/v1/schedule/tasks", json=_task(model=CLOUD), headers=OWNER)
    assert saved.status_code == 201, saved.text
    (card,) = _cards(door)
    shown = _drawn(card)
    assert f"It runs on {CLOUD}, a cloud model" in shown and "sent there" in shown and "may bill you" in shown and "Each run is held to $0.50" in shown
    assert "stays on this machine" not in shown, shown
    assert card["preview_verified"] is True
    done = _decide(door, card, "approve")
    assert done.status_code == 200 and done.json()["status"] == "enabled", done.json()
    assert _enabled("friday_review") is True


def test_a_local_pick_says_it_runs_on_this_machine_and_names_the_model(door):
    _listed()
    door.post("/api/v1/schedule/tasks", json=_task(model=LOCAL), headers=OWNER)
    (card,) = _cards(door)
    assert f"It runs on {LOCAL}, on this machine" in _drawn(card) and "cloud model that" not in _drawn(card)
    assert card["preview_verified"] is True and _decide(door, card, "approve").json()["status"] == "enabled"


@pytest.mark.parametrize("model,leave", [(CLOUD, True), (LOCAL, False)], ids=["cloud", "local"])
def test_a_model_picked_after_the_card_was_filed_is_a_card_that_can_only_be_denied(door, model, leave):
    """The card was filed for a task on the chat chain; a pick on the task's page changes where it runs, so the tap is no longer for those words."""
    _listed()
    door.post("/api/v1/schedule/tasks", json=_task(), headers=OWNER)
    (card,) = _cards(door)
    assert card["preview_verified"] is True
    assert door.put("/api/v1/schedule/tasks/friday_review/model", json={"model": model}, headers=OWNER).json()["allow_cloud"] is leave
    (after,) = _cards(door)
    assert after["preview_verified"] is False
    for echo in (card["content_sha256"], after["content_sha256"]):
        tap = door.post(f"/api/v1/approvals/{card['id']}/decide", json={"decision": "approve", "content_sha256": echo}, headers=OWNER)
        assert tap.status_code == 409, tap.json()
    assert _enabled("friday_review") is False and taskterms.read() == {}
    assert _decide(door, after, "deny").status_code == 200


def test_the_words_follow_the_model_and_its_leave_and_a_card_filed_before_it_named_one_is_only_for_a_task_that_names_none():
    task = {"name": "friday_review", "task": "List the pull requests.", "every": "week", "on": "fri", "at": "17:00", "tz": "UTC"}
    cloud, local = {**task, "model": CLOUD, "allow_cloud": True}, {**task, "model": LOCAL}
    chain_cloud = {**task, "allow_cloud": True}
    for a, b in [(task, cloud), (task, local), (local, cloud), (task, chain_cloud), (cloud, {**cloud, "model": "openai/gpt-x"}), (cloud, {**cloud, "allow_cloud": False})]:
        assert not taskcard.unchanged(taskcard.text(a, 0.5), b) and taskcard.unchanged(taskcard.text(b, 0.5), b)
    assert LOCAL in taskcard.text(local, 0.5) and "your chat models" in taskcard.text(chain_cloud, 0.5)
    # the wording from before the budget line changed was never filed for a task that names a model
    assert taskcard.unchanged(taskcard.text(task, 0.5, before_update=True), task)
    assert not taskcard.unchanged(taskcard.text(local, 0.5, before_update=True), local)
    assert not taskcard.unchanged(taskcard.text(cloud, 0.5, before_update=True), cloud)
    assert taskcard.read(taskcard.text(cloud, 0.25)) == ("friday_review", 0.25)
