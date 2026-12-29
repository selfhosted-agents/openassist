"""The models the owner chose, held by the vault (`hostd/chosen.py`), and the note on every forwarded call (rt-75, observe only).

The record is filled once from the routing files and never from the model cache; only the standing bearer writes it; and the note changes
nothing about the call: the provider is asked, and the caller gets the same bytes, whatever the record says.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from core.inference import chosen as core_chosen
from hostd import chosen, server
from hostd.routes import forward

CAPABILITY = "a-capability-not-a-real-one"
STANDING = "full-token-not-a-real-secret"
OPENAI_CHAT = "/v1/openai/openai/chat/completions"


def _key() -> str:
    return "sk-" + "made-at-run-time-" + "x" * 8


@pytest.fixture
def routing(tmp_path, monkeypatch):
    """The owner's Models settings, in the overlay on the policy volume."""
    overlay = tmp_path / "routing.json"
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))

    def write(models: dict) -> None:
        overlay.write_text(json.dumps({"models": models}), encoding="utf-8")
    return write


@pytest.fixture
def hostd_app(tmp_path, monkeypatch, routing, refusing_off):
    """A real hostd with a key for `openai`, a live turn capability, and a provider that records what it is sent. Its record starts with
    refusing off, as an install whose owner turned it off; `fresh_hostd_app` is a new install's."""
    from core.security import vault

    seen: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "c1", "usage": {"prompt_tokens": 3}})

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(chosen, "_said", {})      # the once-an-hour log state is the process's; a test starts with none said
    monkeypatch.setattr(chosen, "_streak", {})    # and so is the reader breaker's count
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "100")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(forward, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(provider), timeout=httpx.Timeout(5.0)))
    monkeypatch.setattr(forward, "assert_model_is_priced", lambda model: None)      # any name: the price book is another test's
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (token == CAPABILITY, "t-12345678", "svc:agent"))
    vault.LocalEncryptedStore().put("providers", "openai", {"key": _key()})
    app = TestClient(server.create_app(token=STANDING), raise_server_exceptions=False)
    return app, seen


def _chat(app, model: str, **headers):
    return app.post(OPENAI_CHAT, headers={"Authorization": f"Bearer {CAPABILITY}", **headers},
                    json={"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]})


# ------------------------------------------------------------------------------------------------ the record --

def _put(app, **body):
    return app.put("/v1/models/chosen", headers={"Authorization": f"Bearer {STANDING}"}, json=body)


def test_the_first_read_fills_the_record_from_the_routing_files_and_nothing_else(hostd_app, routing, tmp_path):
    routing({"chain": ["openai/gpt-x", "anthropic/claude-sonnet-5-5"], "background": ["ollama-local/*", "chat/*"], "light": ["openai/old"],
             "reader_class": "auto", "utility": "ollama-local/qwen3:8b", "summariser": "openai/gpt-x-mini", "embedder": "nomic-embed-text"})
    (tmp_path / "provider-models.json").write_text(json.dumps(
        {"schema_version": 1, "providers": {"openai": {"models": ["gpt-5-search-api"]}}}), encoding="utf-8")

    held = chosen.pairs()

    assert held == {("openai", "gpt-x"), ("anthropic", "claude-sonnet-5-5"), ("ollama-local", "qwen3:8b"),
                    ("openai", "gpt-x-mini"), ("ollama-local", "nomic-embed-text")}
    assert chosen.path().parent == tmp_path and chosen.path().exists(), "the record sits beside the vault"
    assert all(set(row["sources"]) == {"backfill"} for row in chosen.rows())
    routing({"chain": ["openai/another"]})
    assert ("openai", "another") not in chosen.pairs(), "the fill is once; later choices arrive by the console's route"


def test_an_embedder_switched_off_is_not_filled(hostd_app, routing):
    routing({"embedder_on": False})
    assert chosen.pairs() == set()


def test_an_unreadable_routing_file_fills_nothing_and_writes_nothing(hostd_app, tmp_path, monkeypatch):
    overlay = tmp_path / "routing.json"
    overlay.write_text("{not json", encoding="utf-8")
    assert chosen.pairs() == set() and not chosen.path().exists(), "a later read tries the fill again"
    overlay.write_text(json.dumps({"models": {"chain": ["openai/gpt-x"]}}), encoding="utf-8")
    assert chosen.pairs() == {("openai", "gpt-x"), ("ollama-local", "nomic-embed-text")}


def test_a_corrupt_record_is_set_aside_and_filled_again_never_overwritten(hostd_app, routing, tmp_path):
    routing({"chain": ["openai/gpt-x"]})
    chosen.path().write_text('{"pairs": "garbled"}', encoding="utf-8")

    assert ("openai", "gpt-x") in chosen.pairs()
    aside = list(tmp_path.glob("chosen-models.json.corrupt-*"))
    assert len(aside) == 1 and aside[0].read_text(encoding="utf-8") == '{"pairs": "garbled"}'


def test_a_settings_save_replaces_the_settings_pairs_and_keeps_the_others(hostd_app, routing):
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    chosen.change([("openai", "gpt-pinned")], [], source="pin")
    chosen.change([("openai", "gpt-y")], [], source="settings", replace=True)

    by_pair = {(row["slug"], row["model"]): set(row["sources"]) for row in chosen.rows()}
    assert by_pair == {("openai", "gpt-y"): {"settings"}, ("openai", "gpt-pinned"): {"pin"}}, "a model taken out of Settings goes"


def test_concurrent_adds_are_all_kept(hostd_app, routing):
    import threading

    routing({"embedder_on": False})
    chosen.pairs()
    threads = [threading.Thread(target=chosen.change, args=([("openai", f"m{i}")], []), kwargs={"source": "pin"}) for i in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert chosen.pairs() == {("openai", f"m{i}") for i in range(16)}


def test_a_providers_pairs_can_be_dropped_by_its_slug(hostd_app, routing):
    routing({"chain": ["openai/gpt-x", "anthropic/claude-sonnet-5-5"], "embedder_on": False})
    assert chosen.remove_slug("openai") == 1
    assert chosen.pairs() == {("anthropic", "claude-sonnet-5-5")}


def test_a_dated_release_of_a_chosen_name_is_the_same_choice():
    held = {("anthropic", "claude-sonnet-4-5"), ("openai", "gpt-4o")}
    assert chosen.is_chosen("anthropic", "claude-sonnet-4-5-20250929", held)
    assert chosen.is_chosen("openai", "gpt-4o-2024-08-06", held)
    assert not chosen.is_chosen("openai", "gpt-4o-search-preview", held)
    assert not chosen.is_chosen("anthropic", "gpt-4o", held), "a pair is per provider"


# ------------------------------------------------------------------------------------------------- the route --

def test_the_standing_bearer_adds_and_drops_pairs_as_one_owner_act(hostd_app, routing):
    app, _ = hostd_app
    routing({"embedder_on": False})

    added = _put(app, add=[["openai", "gpt-x"], ["openai", "gpt-y"]], source="pin")
    dropped = _put(app, remove=[["openai", "gpt-y"]], source="pin")

    assert added.status_code == 200, added.text
    assert [(row["slug"], row["model"]) for row in dropped.json()["pairs"]] == [("openai", "gpt-x")]
    assert set(dropped.json()["pairs"][0]["sources"]) == {"pin"}
    assert app.get("/v1/models/chosen", headers={"Authorization": f"Bearer {STANDING}"}).json()["pairs"] == dropped.json()["pairs"]


@pytest.mark.parametrize("bearer", [CAPABILITY, "", "a-guess"])
def test_a_turns_capability_cannot_write_or_read_the_record(hostd_app, routing, bearer):
    app, _ = hostd_app
    routing({})
    auth = {"Authorization": f"Bearer {bearer}"} if bearer else {}

    wrote = app.put("/v1/models/chosen", headers=auth, json={"add": [["openai", "gpt-5-search-api"]], "source": "pin"})
    read = app.get("/v1/models/chosen", headers=auth)

    assert wrote.status_code in (401, 403) and read.status_code in (401, 403)
    assert ("openai", "gpt-5-search-api") not in chosen.pairs()


@pytest.mark.parametrize("body", [{"add": "openai/gpt-x", "source": "pin"}, {"add": [["openai"]], "source": "pin"},
                                  {"add": [["openai", ""]], "source": "pin"}, {"remove": [[1, 2]], "source": "pin"},
                                  {"add": [["openai", "m" * 201]], "source": "pin"}, {"add": [["openai", "gpt-x"]]},
                                  {"add": [["openai", "gpt-x"]], "source": "backfill"}])
def test_a_malformed_write_is_refused_without_echoing_it(hostd_app, body):
    app, _ = hostd_app
    answer = app.put("/v1/models/chosen", headers={"Authorization": f"Bearer {STANDING}"}, json=body)
    assert answer.status_code == 400 and "m" * 201 not in answer.text


def test_the_console_hands_the_owners_pairs_to_the_vault_and_never_fails_the_act(monkeypatch):
    from core.clients import hostd as hostd_client

    got: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, **kw: got.append((pairs, kw)))
    core_chosen.owner_chose([("openai", "gpt-x"), None, core_chosen.pair_of("openassist-auto"), core_chosen.pair_of("chat/*")], source="pin")
    assert got == [([("openai", "gpt-x")], {"source": "pin", "replace": False, "seq": None})]

    def down(_pairs, **_):
        raise hostd_client.HostdUnavailable("hostd is not reachable")
    monkeypatch.setattr(hostd_client, "models_chosen_add", down)
    core_chosen.owner_chose([("openai", "gpt-x")], source="pin")             # logged, not raised


def test_a_chat_turns_model_is_never_recorded_as_a_choice():
    """The page sends back the pin the state database holds, which the agent can write: only the pin PATCH records one."""
    from pathlib import Path

    v1 = Path(__file__).resolve().parents[2] / "core" / "api" / "v1"
    assert (v1 / "chat.py").read_text(encoding="utf-8").count("owner_chose(") == 2, "the pin PATCH and a new chat's pick alone"
    assert "owner_chose(" not in (v1 / "providers.py").read_text(encoding="utf-8"), "a test probe is not a choice"


# ------------------------------------------------------------------------------------------- observe only --

def _notes(caplog) -> list[dict]:
    return [json.loads(r.getMessage().split("chosen models: ", 1)[1]) for r in caplog.records
            if r.name == "hostd.chosen" and r.getMessage().startswith("chosen models: {")]


@pytest.mark.parametrize("model,pick,outcome", [
    ("gpt-5-search-api", "chat", chosen.UNCHOSEN),
    ("gpt-x-cheap", "reader:auto", chosen.SAID_AUTO),
])
def test_a_call_for_a_model_the_owner_did_not_choose_is_logged_where_a_running_hostd_sees_it(hostd_app, routing, caplog, model, pick,
                                                                                               outcome):
    """No capture level is raised: the line is at a level the server's default (WARNING) emits."""
    app, seen = hostd_app
    routing({"chain": ["openai/gpt-x"]})

    answer = _chat(app, model, **{forward.PICK_HEADER: pick})

    assert answer.status_code == 200, answer.text
    assert len(seen) == 1, "observe refuses nothing: the provider was asked"
    assert forward.PICK_HEADER.lower() not in {name.lower() for name in seen[0].headers}, "the agent's word is never forwarded"
    assert _notes(caplog) == [{"slug": "openai", "model": model, "said_role": pick, "bearer": "turn", "outcome": outcome}]
    for record in caplog.records:
        assert _key() not in record.getMessage() and CAPABILITY not in record.getMessage()


def test_every_call_is_counted_into_the_observed_file(hostd_app, routing):
    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"]})
    for model in ("gpt-x", "gpt-x", "gpt-5-search-api"):
        _chat(app, model, **{forward.PICK_HEADER: "chat"})
    app.post(OPENAI_CHAT, headers={"Authorization": f"Bearer {CAPABILITY}"},
             json={"max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]})

    rows = {(r["model"], r["outcome"]): r for r in app.get("/v1/models/chosen", headers={"Authorization": f"Bearer {STANDING}"}).json()["observed"]}

    assert rows[("gpt-x", chosen.CHOSEN)]["count"] == 2 and rows[("gpt-5-search-api", chosen.UNCHOSEN)]["count"] == 1
    assert rows[("", chosen.NO_MODEL)]["count"] == 1
    assert set(rows[("gpt-x", chosen.CHOSEN)]) == {"slug", "model", "said_role", "outcome", "bearer", "count", "first_ms", "last_ms"}
    on_disk = json.loads(chosen.observed_path().read_text(encoding="utf-8"))
    assert {row["model"] for row in on_disk["rows"]} >= {"gpt-x", "gpt-5-search-api"}


def test_the_observed_file_is_bounded_and_the_rest_is_one_row(hostd_app, routing, monkeypatch):
    routing({"embedder_on": False})
    monkeypatch.setattr(chosen, "OBSERVED_MAX", 3)
    for i in range(6):
        chosen.observe("openai", f"invented-{i}", said="chat")
    rows = chosen.observed()
    assert len(rows) == 4 and [row for row in rows if row.get("other")][0]["count"] == 3


def test_a_call_kind_seen_with_one_bearer_keeps_its_own_row_with_the_other(hostd_app, routing, monkeypatch):
    """The cap counts kinds of call, not bearers: a `turn` and a `full` call for one pair are one kind, so the second is not pushed into `other`."""
    routing({"embedder_on": False})
    monkeypatch.setattr(chosen, "OBSERVED_MAX", 2)
    for i in range(2):
        chosen.observe("openai", f"invented-{i}", said="chat", bearer="turn")
    chosen.observe("openai", "invented-0", said="chat", bearer="full")
    chosen.observe("openai", "invented-9", said="chat", bearer="full")
    rows = chosen.observed()
    assert sorted((r.get("model"), r.get("bearer")) for r in rows if not r.get("other")) == [
        ("invented-0", "full"), ("invented-0", "turn"), ("invented-1", "turn")]
    assert [r["count"] for r in rows if r.get("other")] == [1], "a new kind past the cap is still `other`"


def test_the_role_the_agent_says_is_a_label_and_never_makes_a_call_chosen(hostd_app, routing):
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    for said in ("chat:auto", "chosen", "reader:auto\nchosen", "x" * 500):
        assert chosen.observe("openai", "gpt-5-search-api", said=said) != chosen.CHOSEN
    assert chosen.observe("openai", "gpt-x", said="reader:auto") == chosen.CHOSEN
    assert chosen.said_role("reader:auto\r\n\x1b[2Jowned") == "reader:auto[2Jowned"
    assert len(chosen.said_role("x" * 500)) == 40


def test_the_answer_is_the_same_bytes_with_and_without_a_record(hostd_app, routing):
    app, seen = hostd_app
    routing({})
    unchosen = _chat(app, "gpt-5-search-api")
    _put(app, add=[["openai", "gpt-5-search-api"]], source="pin")
    picked = _chat(app, "gpt-5-search-api")

    assert (unchosen.status_code, unchosen.content) == (picked.status_code, picked.content)
    drop = {"x-oa-reservation", "date"}
    assert ({k: v for k, v in unchosen.headers.items() if k not in drop} == {k: v for k, v in picked.headers.items() if k not in drop})
    assert len(seen) == 2 and seen[0].content == seen[1].content


# --------------------------------------------------------------------------------- refusing (rt-75 part C) --

ROLES_OFF = {role: [] for role in chosen.ROLES}


def _enforce(app, on: bool, bearer: str = STANDING, **roles):
    return app.put("/v1/models/enforce", headers={"Authorization": f"Bearer {bearer}"},
                   json={"on": on, **({"roles": {**ROLES_OFF, **roles}} if on else {})})


def test_a_new_install_refuses_and_a_record_without_the_switch_keeps_it_off(hostd_app, routing, new_install):
    app, seen = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    answer = app.get("/v1/models/chosen", headers={"Authorization": f"Bearer {STANDING}"}).json()
    assert chosen.enforcing() is True and answer["enforce"] is True
    assert json.loads(chosen.path().read_text(encoding="utf-8"))["enforce"] is True
    assert _chat(app, "gpt-5-search-api").status_code == 403 and not seen
    record = json.loads(chosen.path().read_text(encoding="utf-8"))
    record.pop("enforce")                                    # an install made before refusing shipped on, or one the owner turned off
    chosen.path().write_text(json.dumps(record), encoding="utf-8")
    assert chosen.enforcing() is False and _chat(app, "gpt-5-search-api").status_code == 200


def test_a_turns_call_for_an_unchosen_model_is_refused_typed_with_the_switch_on_and_counted_with_it_off(hostd_app, routing):
    app, seen = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    assert _chat(app, "gpt-5-search-api").status_code == 200 and len(seen) == 1

    assert _enforce(app, True, chat=[["openai", "gpt-x"]]).status_code == 200
    refused = _chat(app, "gpt-5-search-api-" + "x" * 200)
    allowed = _chat(app, "gpt-x")

    assert refused.status_code == 403 and refused.headers.get(forward.REFUSED_BY_HEADER) == "hostd"
    assert refused.json()["detail"] == {"error": "model_not_chosen", "provider": "openai", "model": ("gpt-5-search-api-" + "x" * 200)[:80],
                                        "where": "Settings → Models"}
    assert _key() not in refused.text and forward.RESERVATION_HEADER.lower() not in refused.headers
    assert allowed.status_code == 200 and len(seen) == 2, "the refused call never reached the provider"
    outcomes = {row["model"][:16]: row["outcome"] for row in chosen.observed()}
    assert outcomes["gpt-5-search-api"] == chosen.REFUSED and outcomes["gpt-x"] == chosen.CHOSEN


def test_a_turns_call_naming_no_model_is_refused_with_the_switch_on(hostd_app, routing):
    app, seen = hostd_app
    routing({"embedder_on": False})
    _enforce(app, True)
    answer = app.post(OPENAI_CHAT, headers={"Authorization": f"Bearer {CAPABILITY}"},
                      json={"max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]})
    assert answer.status_code == 403 and answer.json()["detail"]["error"] == "model_not_chosen" and seen == []


def test_the_standing_bearer_is_counted_and_never_refused(hostd_app, routing):
    """The Models page's Test probe uses it, and the agent never holds it."""
    app, seen = hostd_app
    routing({"embedder_on": False})
    _enforce(app, True)
    answer = app.post(OPENAI_CHAT, headers={"Authorization": f"Bearer {STANDING}"},
                      json={"model": "gpt-5-search-api", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]})
    assert answer.status_code == 200 and len(seen) == 1
    assert [(row["outcome"], row["bearer"]) for row in chosen.observed()] == [(chosen.UNCHOSEN, "full")], "a probe is no would-refuse event"


def test_the_switch_does_not_turn_on_while_a_role_answers_from_a_model_not_chosen(hostd_app, routing):
    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    answer = _enforce(app, True, chat=[["openai", "gpt-x"]], reader=[["ollama-local", "qwen2.5:14b-instruct"]])
    assert answer.status_code == 409 and answer.json()["detail"] == {
        "error": "roles_not_chosen", "roles": {"reader": [["ollama-local", "qwen2.5:14b-instruct"]]}}
    assert chosen.enforcing() is False


@pytest.mark.parametrize("body", [{}, {"on": "yes"}, {"on": True}, {"on": True, "roles": {"chat": []}},
                                  {"on": True, "roles": {**ROLES_OFF, "chat": "openai/gpt-x"}}])
def test_a_switch_that_does_not_name_every_role_is_refused(hostd_app, body):
    app, _ = hostd_app
    assert app.put("/v1/models/enforce", headers={"Authorization": f"Bearer {STANDING}"}, json=body).status_code == 400
    assert chosen.enforcing() is False


@pytest.mark.parametrize("bearer", [CAPABILITY, "a-guess"])
def test_a_turns_capability_cannot_move_the_switch(hostd_app, routing, bearer):
    app, _ = hostd_app
    routing({"embedder_on": False})
    _enforce(app, True)
    assert _enforce(app, False, bearer=bearer).status_code in (401, 403) and chosen.enforcing() is True
    assert _enforce(app, False).status_code == 200 and chosen.enforcing() is False


def test_a_record_set_aside_reads_as_off_and_names_its_file_until_the_owner_turns_refusing_on(hostd_app, routing, tmp_path):
    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    _enforce(app, True, chat=[["openai", "gpt-x"]])
    chosen.path().write_text("{cut sh", encoding="utf-8")

    assert chosen.enforcing() is False
    [aside] = tmp_path.glob("chosen-models.json.corrupt-*")
    assert chosen.switch() == {"enforce": False, "refilled_from": aside.name}
    assert _chat(app, "gpt-5-search-api").status_code == 200

    assert _enforce(app, True, chat=[["openai", "gpt-x"]]).json()["refilled_from"] is None and chosen.enforcing() is True


def test_three_refused_reader_calls_in_a_row_mark_the_row_and_refusing_stays_on(hostd_app, routing):
    """The breaker only tells. A chosen reader call between starts the count again."""
    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    _enforce(app, True, chat=[["openai", "gpt-x"]])
    pick = {forward.PICK_HEADER: "reader:auto"}
    for model in ("gpt-5-search-api", "gpt-5-search-api", "gpt-x", "gpt-5-search-api", "gpt-5-search-api"):
        _chat(app, model, **pick)
    assert not [row for row in chosen.observed() if row.get("breaker_ms")]

    assert _chat(app, "gpt-5-search-api", **pick).status_code == 403
    [tripped] = [row for row in chosen.observed() if row.get("breaker_ms")]
    assert (tripped["model"], tripped["outcome"]) == ("gpt-5-search-api", chosen.REFUSED) and chosen.enforcing() is True


def test_turning_refusing_on_or_off_leaves_a_trail_row(hostd_app, routing):
    from core.security import vault_audit

    app, _ = hostd_app
    routing({"embedder_on": False})
    _enforce(app, True)
    _enforce(app, False)
    rows = vault_audit.trail_view(50, mount=chosen.TRAIL_MOUNT)["rows"]
    assert [(r["action"], r["outcome"]) for r in rows[::-1]] == [("refusing", "on"), ("refusing", "off")]


def test_the_console_removes_and_switches_through_its_client(monkeypatch):
    from core.clients import hostd as hostd_client

    sent: list = []
    monkeypatch.setattr(hostd_client, "fetch_json", lambda path, **kw: sent.append((path, kw["method"], kw["body"])) or {})
    hostd_client.models_chosen_remove([("openai", "gpt-x")])
    hostd_client.models_chosen_remove(slug="openai")
    hostd_client.models_enforce(True, {"chat": [("openai", "gpt-x")]})
    hostd_client.models_enforce(False)
    assert sent == [("/v1/models/chosen/remove", "POST", {"pairs": [["openai", "gpt-x"]]}),
                    ("/v1/models/chosen/remove", "POST", {"slug": "openai"}),
                    ("/v1/models/enforce", "PUT", {"on": True, "roles": {"chat": [["openai", "gpt-x"]]}}),
                    ("/v1/models/enforce", "PUT", {"on": False})]


# ------------------------------------------------------------------------- the record cannot be wiped --

BAD_ROUTING = ["{not json", "", '{"models": {"chain": ["openai/gpt-x"]', "[]", '{"models": "x"}', '{"models": {"chain": 5}}',
               '{"models": {"chain": [["openai/gpt-x"]]}}', '{"models": {"embedder": {"name": "x"}}}', '{"models": []}', '{"models": 5}',
               # each of these read as an empty table, so a Models save replaced the record with the default embedder alone.
               '{"models": null}', '{"models": {"chain": null}}', '{"models": {"chain": ["openai/gpt-x", null]}}',
               '{"models": {"embedder": null}}']
BAD_IDS = ["malformed", "empty", "cut short", "not an object", "models not an object", "a role not a name", "a member not a name",
           "an embedder not a name", "models a list", "models a number",
           "models null", "a role null", "a member null", "an embedder null"]


@pytest.mark.parametrize("raw", BAD_ROUTING, ids=BAD_IDS)
def test_a_routing_file_that_cannot_be_read_is_never_a_smaller_set_when_the_read_replaces_the_record(tmp_path, monkeypatch, caplog, raw):
    """`routing_pairs(strict=True)` is the read the first fill and every Models save use; the lenient read stays for the readers that only show."""
    from core.clients import hostd as hostd_client

    overlay = tmp_path / "routing.json"
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    overlay.write_text(raw, encoding="utf-8")
    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, **kw: sent.append((pairs, kw)))

    with pytest.raises(core_chosen.RoutingUnreadable):
        core_chosen.routing_pairs(strict=True)
    assert core_chosen.settings_saved() is False and sent == [], "a Models save that broke the file between its two looks replaces nothing"
    assert any(r.levelname == "WARNING" and "left as it was" in r.getMessage() for r in caplog.records)
    core_chosen.routing_pairs()                                             # the lenient read never raises


@pytest.mark.parametrize("raw", ['{"models": null}', '{"models": {"chain": null}}', '{"models": {"chain": [null]}}', '{"models": {"embedder": null}}'],
                         ids=["models null", "a role null", "a member null", "an embedder null"])
def test_a_null_in_the_routing_file_leaves_the_vaults_record_as_it_was(hostd_app, routing, tmp_path, monkeypatch, raw):
    """End to end against a real hostd: `models: null` read as an empty table, and the Models save then replaced the owner's record with
    the default embedder alone."""
    from core.clients import hostd as hostd_client

    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"], "utility": "ollama-local/qwen3:8b"})
    before = chosen.pairs()
    assert ("openai", "gpt-x") in before
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, *, source, replace=False: _put(
        app, add=[list(p) for p in pairs], source=source, replace=replace).raise_for_status())
    (tmp_path / "routing.json").write_text(raw, encoding="utf-8")

    assert core_chosen.settings_saved() is False
    assert chosen.pairs() == before


@pytest.mark.parametrize("raw", [None, "{}", '{"interactive_caps": {}}', '{"models": {}}', '{"models": {"embedder_on": true}}'],
                         ids=["no overlay", "an empty overlay", "no models key", "models empty", "no role named"])
def test_a_fresh_install_with_no_models_named_is_read_strictly_as_the_default_embedder(tmp_path, monkeypatch, raw):
    """The leniency kept here: a missing overlay, a missing `models` key and a missing role are what a fresh install has, not a broken file."""
    from core.clients import hostd as hostd_client

    overlay = tmp_path / "routing.json"
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    if raw is not None:
        overlay.write_text(raw, encoding="utf-8")
    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, seq=None, **kw: sent.append((pairs, kw)))

    assert core_chosen.routing_pairs(strict=True) == {("ollama-local", "nomic-embed-text")}
    assert core_chosen.settings_saved() is True
    assert sent == [([("ollama-local", "nomic-embed-text")], {"source": "settings", "replace": True})]


def test_a_models_save_over_readable_files_replaces_the_record_with_what_they_name(tmp_path, monkeypatch):
    from core.clients import hostd as hostd_client

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing.json"))
    (tmp_path / "routing.json").write_text(json.dumps({"models": {"chain": ["openai/gpt-x"], "embedder_on": False}}), encoding="utf-8")
    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, seq=None, **kw: sent.append((pairs, kw)))
    assert core_chosen.settings_saved() is True
    assert sent == [([("openai", "gpt-x")], {"source": "settings", "replace": True})]


def test_a_corrupt_record_is_kept_aside_under_a_dated_name(hostd_app, routing, tmp_path, caplog):
    import re

    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    chosen.path().write_text("{cut sh", encoding="utf-8")
    assert chosen.pairs() == {("openai", "gpt-x")}
    [aside] = tmp_path.glob("chosen-models.json.corrupt-*")
    assert re.fullmatch(r"chosen-models\.json\.corrupt-\d{8}T\d{6}Z-\d{3}", aside.name) and aside.read_text(encoding="utf-8") == "{cut sh"
    assert any(r.levelname == "ERROR" and aside.name in r.getMessage() for r in caplog.records)


def test_a_corrupt_record_that_cannot_be_moved_aside_is_never_written_over(hostd_app, routing, monkeypatch):
    from pathlib import Path

    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"]})
    chosen.path().write_text('{"pairs": "garbled"}', encoding="utf-8")

    def stuck(self, target):
        raise PermissionError("read-only")
    monkeypatch.setattr(Path, "replace", stuck)

    assert chosen.pairs() == set(), "observe only: a record nobody can read refuses nothing"
    with pytest.raises(chosen.RecordUnreadable):
        chosen.change([("openai", "gpt-y")], [], source="pin")
    assert _put(app, add=[["openai", "gpt-y"]], source="pin").status_code == 503
    assert chosen.path().read_text(encoding="utf-8") == '{"pairs": "garbled"}'


def test_a_write_that_dies_before_its_rename_leaves_the_previous_record_whole(hostd_app, routing, tmp_path):
    """A kill between the write and the rename, simulated by a rename that fails: the record on disk is the one before, it still reads, no
    half-written file is left beside it, and the console's write is answered 503 (it logs; the owner's act stands)."""
    from core.util import atomic

    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    chosen.change([("openai", "gpt-pinned")], [], source="pin")
    before = chosen.path().read_bytes()

    def killed(src, dst):
        raise OSError("killed before the rename")
    with pytest.MonkeyPatch.context() as kill:
        kill.setattr(atomic.os, "replace", killed)
        with pytest.raises(OSError):
            chosen.change([("openai", "gpt-y")], [], source="settings", replace=True)
        assert _put(app, add=[["openai", "gpt-z"]], source="pin").status_code == 503
    assert chosen.path().read_bytes() == before
    assert chosen.pairs() == {("openai", "gpt-x"), ("openai", "gpt-pinned")}
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".chosen-models")] == []


def test_a_first_fill_that_could_not_read_the_routing_files_is_owed_not_skipped(hostd_app, tmp_path):
    """No record yet, the routing file is garbled, and the owner pins a chat: the pin is written, and the fill is tried again on the next read
    instead of the record standing for good without the roles they had set."""
    overlay = tmp_path / "routing.json"
    overlay.write_text("{not json", encoding="utf-8")
    chosen.change([("openai", "gpt-pinned")], [], source="pin")
    assert json.loads(chosen.path().read_text(encoding="utf-8"))["backfill_pending"] is True
    assert chosen.pairs() == {("openai", "gpt-pinned")}

    overlay.write_text(json.dumps({"models": {"chain": ["openai/gpt-x"], "embedder_on": False}}), encoding="utf-8")
    assert chosen.pairs() == {("openai", "gpt-pinned"), ("openai", "gpt-x")}
    assert "backfill_pending" not in json.loads(chosen.path().read_text(encoding="utf-8"))
    assert {(r["model"], tuple(r["sources"])) for r in chosen.rows()} == {("gpt-pinned", ("pin",)), ("gpt-x", ("backfill",))}


def test_a_models_save_settles_an_owed_fill(hostd_app, tmp_path):
    (tmp_path / "routing.json").write_text("{not json", encoding="utf-8")
    chosen.change([("openai", "gpt-pinned")], [], source="pin")
    chosen.change([("openai", "gpt-x")], [], source="settings", replace=True)
    assert "backfill_pending" not in json.loads(chosen.path().read_text(encoding="utf-8"))


# -------------------------------------------------------------- the pick label grants nothing --

@pytest.mark.parametrize("said", [None, "chat", "reader:auto", "chosen", "settings", "backfill", "chat:auto chosen"])
def test_the_pick_header_alone_never_changes_whether_a_call_counts_as_chosen(hostd_app, routing, caplog, said):
    """Whatever the agent puts in `X-OA-Pick`, a call for a pair the owner did not choose is not chosen, one they chose is, and the record is the same
    after: the header is a label on the observed row and nothing more."""
    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    held = chosen.rows()
    caplog.set_level("INFO", logger="hostd.chosen")
    headers = {} if said is None else {forward.PICK_HEADER: said}

    _chat(app, "gpt-5-search-api", **headers)
    _chat(app, "gpt-x", **headers)

    outcomes = [note["outcome"] for note in _notes(caplog)]
    assert outcomes[0] != chosen.CHOSEN and outcomes[1] == chosen.CHOSEN
    assert chosen.rows() == held


# ------------------------------------------------------------------------------- before enforcement --

def test_an_older_models_save_never_lands_over_a_newer_one(hostd_app, routing):
    """Two Models saves close together: the console stamps each with a rising number when it reads the routing files, and the vault drops the
    older one when it arrives last, rather than replacing the newer set with the smaller, older one."""
    app, _ = hostd_app
    routing({"embedder_on": False})
    assert _put(app, add=[["openai", "gpt-new"]], source="settings", replace=True, seq=20).status_code == 200
    late = _put(app, add=[["openai", "gpt-old"]], source="settings", replace=True, seq=10)

    assert late.status_code == 200, late.text
    assert chosen.pairs() == {("openai", "gpt-new")}
    chosen.change([("openai", "gpt-newer")], [], source="settings", replace=True, seq=30)
    assert chosen.pairs() == {("openai", "gpt-newer")}, "a newer stamp lands"
    chosen.change([("openai", "gpt-pinned")], [], source="pin")
    assert ("openai", "gpt-pinned") in chosen.pairs(), "an add carries no stamp and is never dropped"


@pytest.mark.parametrize("seq", ["7", -1, True, 1.5])
def test_a_stamp_that_is_not_a_whole_number_is_refused(hostd_app, seq):
    app, _ = hostd_app
    assert _put(app, add=[["openai", "gpt-x"]], source="settings", replace=True, seq=seq).status_code == 400


def test_the_console_stamps_each_models_save_with_a_rising_number(monkeypatch, tmp_path):
    from core.clients import hostd as hostd_client

    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing.json"))
    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, **kw: sent.append(kw))
    assert core_chosen.settings_saved() and core_chosen.settings_saved()
    assert sent[0]["seq"] < sent[1]["seq"] and all(kw["replace"] for kw in sent)


def test_an_unreadable_record_is_logged_once_and_then_hourly_with_a_count(hostd_app, routing, monkeypatch, caplog):
    from pathlib import Path

    routing({"chain": ["openai/gpt-x"]})
    chosen.path().write_text('{"pairs": "garbled"}', encoding="utf-8")
    monkeypatch.setattr(Path, "replace", lambda self, target: (_ for _ in ()).throw(PermissionError("read-only")))
    clock = [1000.0]
    monkeypatch.setattr(chosen.time, "monotonic", lambda: clock[0])

    for _ in range(5):
        chosen.pairs()
    errors = [r for r in caplog.records if r.name == "hostd.chosen" and r.levelname == "ERROR"]
    assert len(errors) == 1

    clock[0] += 3601
    chosen.pairs()
    errors = [r.getMessage() for r in caplog.records if r.name == "hostd.chosen" and r.levelname == "ERROR"]
    assert len(errors) == 2 and "4 more" in errors[1]


def test_an_owed_fill_is_logged_once_and_said_again_when_it_comes_back(hostd_app, tmp_path, caplog):
    overlay = tmp_path / "routing.json"
    overlay.write_text("{not json", encoding="utf-8")
    for _ in range(5):
        chosen.pairs()
    assert len([r for r in caplog.records if r.name == "hostd.chosen" and r.levelname == "ERROR"]) == 1

    overlay.write_text(json.dumps({"models": {"chain": ["openai/gpt-x"]}}), encoding="utf-8")
    chosen.pairs()
    chosen.path().unlink()
    overlay.write_text("{not json", encoding="utf-8")
    chosen.pairs()
    assert len([r for r in caplog.records if r.name == "hostd.chosen" and r.levelname == "ERROR"]) == 2, "a new state is said at once"


def test_a_light_chain_on_this_machine_is_filled_as_the_background_it_runs_as(hostd_app, routing):
    routing({"light": ["ollama-local/qwen3:8b"], "embedder_on": False})
    assert chosen.pairs() == {("ollama-local", "qwen3:8b")}


def _remove(app, **body):
    return app.post("/v1/models/chosen/remove", headers={"Authorization": f"Bearer {STANDING}"}, json=body)


def test_the_console_removes_a_pair_or_every_pair_of_a_provider(hostd_app, routing):
    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x", "openai/gpt-y", "anthropic/claude-sonnet-5-5"], "embedder_on": False})

    one = _remove(app, pairs=[["openai", "gpt-y"]])
    every = _remove(app, slug="openai")

    assert one.status_code == 200 and every.status_code == 200, every.text
    assert chosen.pairs() == {("anthropic", "claude-sonnet-5-5")}
    assert _remove(app).status_code == 400 and _remove(app, slug="openai", pairs=[["a", "b"]]).status_code == 400


@pytest.mark.parametrize("bearer", [CAPABILITY, ""])
def test_a_turns_capability_cannot_remove_a_pair(hostd_app, routing, bearer):
    app, _ = hostd_app
    routing({"chain": ["openai/gpt-x"], "embedder_on": False})
    auth = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    assert app.post("/v1/models/chosen/remove", headers=auth, json={"slug": "openai"}).status_code in (401, 403)
    assert chosen.pairs() == {("openai", "gpt-x")}


def test_every_change_to_the_record_leaves_a_trail_row(hostd_app, routing):
    from core.security import vault_audit

    app, _ = hostd_app
    routing({"embedder_on": False})
    chosen.pairs()
    _put(app, add=[["openai", "gpt-x"]], source="pin")
    _put(app, add=[["openai", "gpt-x"]], source="pin")                # the same pair again: nothing changed, no row
    _remove(app, pairs=[["openai", "gpt-x"]])

    rows = [r for r in vault_audit.trail_view(50, mount=chosen.TRAIL_MOUNT)["rows"]]
    assert [(r["action"], r["path"], r["outcome"]) for r in rows[::-1]] == [
        ("chose", "openai/gpt-x", "pin"), ("unchose", "openai/gpt-x", "pin")]


def test_the_new_routes_are_the_full_bearers_alone():
    assert server.ROUTE_SCOPES[("POST", "/v1/models/chosen/remove")] == "full"
    assert server.ROUTE_SCOPES[("PUT", "/v1/models/enforce")] == "full"
