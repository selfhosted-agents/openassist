"""`GET /api/v1/health/checks`: one row per thing the owner relies on, each from its own source, and `unknown` where a source cannot be asked."""

from __future__ import annotations

import sys
import time

import pytest
from fastapi.testclient import TestClient

from core import outcome as outcome_mod
from core.api import create_app
from core.api.v1 import ops
from core.clients.hostd import HostdUnavailable
from tests.doubles import fresh_db

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _member(model="ollama-local/qwen", *, available=True, last_ok_ms=None, last_failed=None, reason=None, last_error=None):
    return {"model": model, "available": available, "last_ok_ms": last_ok_ms, "last_failed": last_failed, "reason": reason, "last_error": last_error}


def test_a_service_that_does_not_answer_is_a_fail_with_the_command_that_restarts_it():
    rows = ops.service_checks({"sentinel": True, "agent": False})
    assert [(r["id"], r["state"]) for r in rows] == [("service:sentinel", "ok"), ("service:agent", "fail")]
    assert "fix" not in rows[0] and "docker compose up -d --wait agent" in rows[1]["fix"]
    assert ops.service_checks({"channels": False})[0]["name"] == "Chat channels service"


def test_a_runner_behind_a_silent_agent_is_not_known_and_one_the_agent_says_is_down_is_a_fail():
    """The runner is asked through the agent (`ready.boundary`), so a silent agent says nothing about it."""
    agent, runner = ops.service_checks({"agent": False, "runner": False})
    assert agent["state"] == "fail" and runner["state"] == "unknown"
    assert "agent" in runner["sentence"] and "fix" not in runner, "the agent's row has the one command that helps"
    down = ops.service_checks({"agent": True, "runner": False})[1]
    assert down["state"] == "fail" and "docker compose up -d --wait runner" in down["fix"]


def test_failed_ticks_are_a_fail_even_while_the_clock_beats():
    row = ops.scheduler_check({"alive": True, "detail": "the scheduler checked in 3s ago", "failed_ticks": 4, "tick_error": "OperationalError: locked"})
    assert row["state"] == "fail" and "4 ticks failed" in row["sentence"] and "locked" in row["sentence"]
    assert "restart console" in row["fix"] and "agent" not in row["fix"], "the scheduler is the console's child process (docker-compose.yml)"
    assert ops.scheduler_check({"alive": None, "detail": "no pulse table"})["state"] == "unknown"
    assert ops.scheduler_check({"alive": False, "by_design": True, "detail": "off"})["state"] == "ok"


def test_a_model_nobody_asked_is_unknown_never_ok():
    assert ops.model_check("chat", "Chat", [_member()])["state"] == "unknown"
    assert ops.model_check("chat", "Chat", [_member(last_ok_ms=5)])["state"] == "ok"
    failed = ops.model_check("chat", "Chat", [_member(available=False, reason="unreachable", last_error="connection refused")])
    assert failed["state"] == "fail" and "unreachable" in failed["sentence"] and "connection refused" in failed["sentence"] and failed["fix"]


def test_a_fresh_install_is_one_warn_row_and_after_that_only_chat_with_no_model_is_a_fail():
    """A fresh install has chosen no model for any job: the owner's next step, one warn row. Once a job has one, chat with none is a fail (nothing can be asked)."""
    empty = [("chat", "Chat", []), ("reviewer", "Safety check", []), ("summariser", "Summariser", [])]
    first = ops.model_rows(empty)
    assert [(r["id"], r["state"], r["fix"]) for r in first] == [("model:unchosen", "warn", "Settings › Models: choose one")]
    assert first[0]["sentence"] == "no model is chosen for chat, safety check and summariser"
    rows = ops.model_rows([empty[0], ("reader", "Page reader", [_member(last_ok_ms=5)]), empty[1]])
    assert [(r["id"], r["state"]) for r in rows] == [("model:unchosen", "fail"), ("model:unset", "unset"), ("model:reader", "ok")]
    assert rows[0]["sentence"] == "no model is chosen for chat" and rows[1]["sentence"] == "no model is chosen for safety check"
    assert ops.model_rows([("chat", "Chat", [])])[0]["sentence"] == "no model is chosen for chat"
    chosen = [("chat", "Chat", [_member(last_ok_ms=5)]), ("utility", "Utility", [_member()])]
    assert ops.model_rows(chosen) == [ops.model_check(role, f"{name} model", members) for role, name, members in chosen]


def test_a_helper_nobody_chose_is_not_set_and_never_red():
    """#199: a chat model chosen and no utility model is the owner's own setup, not a job that lost its model: grey, with the way to choose one."""
    rows = ops.model_rows([("chat", "Chat", [_member(last_ok_ms=5)]), ("utility", "Utility", []), ("background", "Background tasks", [])])
    assert [r["id"] for r in rows] == ["model:unset", "model:chat"]
    unset = rows[0]
    assert (unset["state"], unset["sentence"]) == (ops.UNSET, "no model is chosen for utility and background tasks")
    assert unset["fix"].startswith("Settings › Models: choose one")
    assert ops.FAIL not in {r["state"] for r in rows}


def test_a_scheduler_that_is_off_by_design_is_green_only_while_no_task_waits_on_it():
    off = {"alive": False, "by_design": True, "detail": "the scheduler is off on this instance, so nothing will fire"}
    assert ops.scheduler_check(off)["state"] == "ok" and ops.scheduler_check(off, 0)["state"] == "ok"
    one, two = ops.scheduler_check(off, 1), ops.scheduler_check(off, 2)
    assert one["state"] == two["state"] == "warn"
    assert one["sentence"].endswith("and 1 task switched on will not run") and two["sentence"].endswith("and 2 tasks switched on will not run")
    assert "OPENASSIST_SCHEDULER=1" in one["fix"]


def test_the_tasks_row_is_green_only_while_a_model_can_run_every_task_that_is_on(tmp_path, monkeypatch):
    from tests.doubles import a_model_runs_tasks

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    mine = {"name": "morning_brief", "model": "", "allow_cloud": False, "kind": ""}
    assert ops.tasks_check([])["state"] == "ok" and "none of your tasks" in ops.tasks_check([])["sentence"]
    stuck = ops.tasks_check([mine, {**mine, "name": "evening_note"}])
    assert stuck["state"] == "warn" and stuck["sentence"].startswith("2 of your 2 switched-on tasks cannot run: morning_brief. No model is set up")
    assert stuck["to"] == "/models"
    a_model_runs_tasks()
    assert ops.tasks_check([mine])["state"] == "ok" and ops.tasks_check([mine])["sentence"].endswith("and a model can run it")
    assert ops.tasks_check([mine, {**mine, "name": "evening_note"}])["sentence"].endswith("and a model can run each")
    assert ops.tasks_check([{**mine, "kind": "reminder"}])["state"] == "ok", "a reminder asks no model"


def test_with_refusing_on_a_job_whose_model_is_not_on_the_list_is_a_fail_that_says_how_to_choose_it():
    jobs = {"chat": [_member("openai/gpt-4o-2024-08-06")], "reader": [_member("ollama-local/qwen")], "empty": []}
    held = {("openai", "gpt-4o")}
    assert ops.refused_jobs(jobs, False, set()) == {}
    assert ops.refused_jobs(jobs, True, held) == {"reader": "ollama-local/qwen"}        # a dated release of a chosen name is chosen
    assert ops.refused_jobs({"chat": [_member("openai/gpt-4o-search-preview")]}, True, held) == {"chat": "openai/gpt-4o-search-preview"}
    rows = ops.model_rows([("chat", "Chat", [_member(last_ok_ms=5)]), ("reader", "Page reader", [_member(last_ok_ms=5)])],
                          {"reader": "ollama-local/qwen"})
    assert [(r["id"], r["state"]) for r in rows] == [("model:chat", ops.OK), ("model:reader", ops.FAIL)]
    assert rows[1]["sentence"] == "ollama-local/qwen is not on your list of models, so the vault refuses its calls"
    assert rows[1]["fix"].startswith("Settings › Models: choose it")


def test_the_member_the_chain_asks_first_is_judged_so_a_cooling_unchosen_head_with_a_chosen_backup_answers():
    held = {("openai", "gpt-x")}
    cooling_head = [_member("ollama-local/qwen", available=False), _member("openai/gpt-x")]
    assert ops.refused_jobs({"chat": cooling_head}, True, held) == {}
    assert ops.refused_jobs({"chat": [_member("ollama-local/qwen", available=False)]}, True, held) == {"chat": "ollama-local/qwen"}




def test_the_embedder_row_reads_the_meaning_arms_own_health():
    assert ops.embedder_check({"on": True, "model": "nomic-embed-text", "present": False})["fix"] == "ollama pull nomic-embed-text"
    assert ops.embedder_check({"on": True, "model": "m", "present": None, "done": 0, "total": 0, "last_error": None})["state"] == "unknown"
    assert ops.embedder_check({"on": True, "model": "m", "present": True, "last_error": {"reason": "did not embed"}})["state"] == "warn"
    assert ops.embedder_check({"on": True, "model": "m", "present": True, "done": 3, "total": 4, "last_error": None})["sentence"].startswith("3 of 4")


def test_a_plugin_says_why_it_cannot_run_in_plain_words():
    page = {"name": "files", "title": "Files", "state": "installed", "tools": []}
    assert ops.plugin_check({**page, "sentinel": "unreachable"}, {})["state"] == "unknown"
    off = ops.plugin_check({**page, "state": "off", "code": "host_not_admitted"}, {})
    assert off["state"] == "fail" and "host this machine does not admit" in off["sentence"]
    refused = ops.plugin_check({**page, "last_refusal": {"at": 20, "code": "x", "sentence": "the image is gone"}}, {"ok": 10})
    assert refused["state"] == "fail" and "the image is gone" in refused["sentence"]
    on_but_stuck = ops.plugin_check({**page, "tools": [{"name": "write", "posture": "allow", "refused_by": "send"}]}, {"ok": 30})
    assert on_but_stuck["state"] == "warn" and "write" in on_but_stuck["sentence"]
    assert ops.plugin_check(page, {"ok": 10, "error": 20})["state"] == "warn"
    assert ops.plugin_check(page, {"ok": 30, "error": 20})["state"] == "ok"


def test_a_channel_that_is_not_connected_says_why():
    rows = ops.channel_checks({"channels": [{"binding": {"platform": "discord"}, "connected": False, "closed": "token refused"}]})
    assert rows[0]["state"] == "fail" and "token refused" in rows[0]["sentence"]


def test_the_route_answers_every_row_and_a_source_it_cannot_ask_is_unknown(tmp_path, monkeypatch):
    fresh_db(tmp_path / "h.db").close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setattr(ops.ready_mod, "boundary", lambda: {"sentinel": True, "vault": False})
    monkeypatch.setenv("OPENASSIST_CHANNELS_URL", "http://channels")

    def away(*_a, **_kw):
        raise HostdUnavailable("no socket")
    monkeypatch.setattr(sys.modules["core.api.v1.channels"], "fetch", away)
    client = TestClient(create_app(tmp_path / "h.db"))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    rows = {row["id"]: row for row in client.get("/api/v1/health/checks").json()["rows"]}
    assert rows["service:vault"]["state"] == "fail" and rows["scheduler"]["state"] in ("fail", "ok")
    assert rows["channels"]["state"] == "unknown" and "docker compose restart channels" in rows["channels"]["sentence"]
    assert rows["model:unchosen"]["state"] == "warn" and "chat" in rows["model:unchosen"]["sentence"], "a fresh database has chosen no chat model"
    assert rows["model:refusing"]["state"] == "unknown", "a vault that cannot be asked is never a silent OK"
    assert all(row["state"] in ("ok", "warn", "fail", "unknown") for row in rows.values())


def test_a_stopped_vault_is_one_models_row_that_is_not_known_and_no_row_says_a_key_is_missing(tmp_path, monkeypatch):
    """Issue #216: five red rows said that a key was not enrolled while it was in the vault that did not answer."""
    from core import runtime
    from core.clients import hostd as hostd_client
    from core.inference import enrolment

    fresh_db(tmp_path / "h.db").close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")

    def away(**_kw):
        raise HostdUnavailable("no socket")
    monkeypatch.setattr(hostd_client, "providers_held", away)
    monkeypatch.setattr(hostd_client, "models_chosen", away)
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.setattr(enrolment, "_enrolled_seen", {})
    monkeypatch.setattr(ops.ready_mod, "boundary", lambda: {"sentinel": True, "vault": False})
    monkeypatch.setattr(ops.modelswatch, "role_pairs", lambda: {
        "chat": [("anthropic", "claude-sonnet-5")], "reader": [("openai", "gpt-4o")], "utility": [("ollama-local", "qwen")]})
    client = TestClient(create_app(tmp_path / "h.db"))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    rows = [r for r in client.get("/api/v1/health/checks").json()["rows"] if r["id"].startswith(("model:", "service:vault"))]
    assert [(r["id"], r["state"]) for r in rows] == [("service:vault", "fail"), ("model:utility", "unknown"), ("model:refusing", "unknown")]
    assert "the vault" in rows[-1]["sentence"] and "Chat" in rows[-1]["sentence"] and "Page reader" in rows[-1]["sentence"]
    assert not any("enrolled" in r["sentence"] for r in rows)


def test_a_fresh_install_beside_an_ollama_with_models_pulled_has_no_failing_model_row(tmp_path, monkeypatch):
    """First run: the host's Ollama lists models nobody chose and the vault refuses any model not chosen (rt-75). No job may answer
    from a listed model the vault would refuse, so the rows say only that choosing is the next step."""
    from core.clients import hostd as hostd_client
    from core.clients import hostd_api as api
    from core.inference import modelcache

    fresh_db(tmp_path / "h.db").close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    pulled = ("llama3.2:3b", "qwen2.5:14b-instruct", "nomic-embed-text:latest")
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: pulled if slug == "ollama-local" else ())
    monkeypatch.setattr(hostd_client, "models_chosen", lambda **_kw: api.ModelsChosen(
        pairs=[{"slug": "ollama-local", "model": "nomic-embed-text"}], enforce=True))
    client = TestClient(create_app(tmp_path / "h.db"))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    rows = [row for row in client.get("/api/v1/health/checks").json()["rows"] if row["id"].startswith("model:")]
    assert [(r["id"], r["state"], r.get("fix")) for r in rows] == [("model:unchosen", "warn", "Settings › Models: choose one")]
    assert {"page reader", "utility"} <= set(rows[0]["sentence"].removeprefix("no model is chosen for ").replace(" and ", ", ").split(", "))


def test_a_plugins_last_good_and_last_failed_call_are_read_by_plugin(tmp_path):
    from core.views import reads

    conn = fresh_db(tmp_path / "e.db")
    for ts, tool, status in ((10, "mcp__files__list", "ok"), (30, "mcp__files__read", "ok"), (20, "mcp__files__read", "error"),
                             (40, "mcp__mail__send", "needs_approval"), (50, "bash", "error")):
        conn.execute("INSERT INTO events (ts, kind, tool, status, outcome) VALUES (?, 'tool_call', ?, ?, ?)", (ts, tool, status, outcome_mod.of(None, status).value))
    assert reads.plugin_tool_outcomes(conn) == {"files": {"ok": 30, "error": 20}}
    conn.close()


def test_the_disk_row_warns_and_then_fails_as_the_data_folders_disk_fills():
    assert ops.disk_check(ops.DISK_WARN_BYTES)["state"] == "ok"
    warn = ops.disk_check(ops.DISK_WARN_BYTES - 1)
    assert warn["state"] == "warn" and "GiB free" in warn["sentence"] and "never add --volumes" in warn["fix"]
    assert ops.disk_check(ops.DISK_FAIL_BYTES - 1)["state"] == "fail"


def test_the_backup_row_says_no_backup_yet_and_warns_once_the_newest_is_a_week_old():
    day, now = 86_400, 1_793_000_000.0
    never = ops.backup_check(None, now)
    assert (never["state"], never["sentence"]) == ("warn", "no backup yet") and "bash deploy/backup.sh" in never["fix"]
    assert ops.backup_check(now - 3600, now) == {"id": "backup", "name": "Last backup", "state": "ok", "sentence": "made today"}
    assert ops.backup_check(now - 2 * day, now)["sentence"] == "made 2 days ago"
    stale = ops.backup_check(now - (ops.BACKUP_WARN_DAYS + 1) * day, now)
    assert stale["state"] == "warn" and stale["sentence"] == f"made {ops.BACKUP_WARN_DAYS + 1} days ago"
    assert ops.backup_check(now - ops.BACKUP_WARN_DAYS * day, now)["state"] == "warn", "a week old is a week old"
    assert ops.backup_check(now - (ops.BACKUP_WARN_DAYS - 1) * day, now)["state"] == "ok"


def test_the_route_reads_the_disk_and_the_stamp_make_backup_leaves_in_the_data_folder(tmp_path, monkeypatch):
    from core.db.backup.archive import LAST

    fresh_db(tmp_path / "h.db").close()
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_BACKUP_DIR", raising=False)
    monkeypatch.setattr(ops.ready_mod, "boundary", lambda: {"sentinel": True})
    client = TestClient(create_app(tmp_path / "h.db"))
    client.headers.update({"Authorization": "Bearer test-token-abc"})

    def rows():
        return {row["id"]: row for row in client.get("/api/v1/health/checks").json()["rows"]}
    assert rows()["backup"]["sentence"] == "no backup yet" and rows()["disk"]["state"] in ("ok", "warn", "fail")
    (tmp_path / LAST).write_text(f"{int(time.time()) - 60}\n")
    assert rows()["backup"] == {"id": "backup", "name": "Last backup", "state": "ok", "sentence": "made today"}
