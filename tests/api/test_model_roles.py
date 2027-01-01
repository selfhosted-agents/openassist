"""`GET /api/v1/models/roles`: the four model roles the Models page draws."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import capability, modelcache
from core.types import Capabilities
from core.tools import overlay as overlay_mod
from tests.doubles import fresh_db


@pytest.fixture
def api(tmp_path, monkeypatch):
    """A data root where `ollama-local` and `anthropic` have each listed models, `openai` has listed none."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    # What `auto` means for the background role depends on whether this machine can hold the model (`autos`); a test of the words must not depend on
    # the memory of whoever runs it.
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=64.0))
    modelcache.remember("ollama-local", ["qwen3.8", "qwen2.5:7b-instruct", "nomic-embed-text"])
    modelcache.remember("anthropic", ["claude-sonnet-5", "claude-haiku-5"])
    from core.inference import chosen as chosen_mod
    chosen_mod.mirror([{"slug": "ollama-local", "model": m} for m in modelcache.models_for("ollama-local")])     # the owner chose them all
    db_path = tmp_path / "openassist.db"
    fresh_db(db_path).close()
    return TestClient(create_app(db_path))


def _roles(api) -> dict[str, dict]:
    got = api.get("/api/v1/models/roles")
    assert got.status_code == 200, got.text
    body = got.json()
    assert [r["role"] for r in body] == ["chat", "background", "reader", "utility", "summariser"]
    return {r["role"]: r for r in body}


def _put(api, **values):
    return api.put("/api/v1/settings", json={"values": values})


def test_each_role_names_the_lever_it_reads(api):
    roles = _roles(api)

    assert {r: row["key"] for r, row in roles.items()} == {
        "chat": "models.chain", "background": "models.background", "reader": "models.reader_class",
        "utility": "models.utility", "summariser": "models.summariser"}
    assert roles["chat"]["value"] == [] and roles["background"]["value"] == []
    assert roles["reader"]["value"] == "auto"
    for row in roles.values():
        assert set(row) - {"reason"} == {"role", "key", "value", "choices", "auto_means", "editable"}
        assert row["editable"] is True and "reason" not in row


def test_a_role_left_on_auto_says_what_auto_means_and_a_set_one_does_not(api):
    roles = _roles(api)
    assert roles["chat"]["auto_means"] == ""
    assert roles["background"]["auto_means"] == "qwen2.5:7b-instruct, on this machine"
    assert "your chat model" in roles["reader"]["auto_means"] or "local model" in roles["reader"]["auto_means"]
    assert "qwen2.5:7b-instruct" in roles["utility"]["auto_means"]

    assert _put(api, **{"models.background": ["ollama-local/qwen3.8"],
                        "models.reader_class": "anthropic/claude-haiku-5"}).status_code == 200
    roles = _roles(api)
    assert roles["background"]["auto_means"] == "" and roles["reader"]["auto_means"] == ""


def test_a_role_lists_only_models_an_enrolled_provider_has_listed(api):
    roles = _roles(api)
    listed = ["anthropic/claude-haiku-5", "anthropic/claude-sonnet-5",
              "ollama-local/qwen2.5:7b-instruct", "ollama-local/qwen3.8"]

    assert sorted(roles["chat"]["choices"]) == listed == sorted(roles["background"]["choices"])
    assert [c for c in roles["reader"]["choices"] if "/" in c] == roles["chat"]["choices"]
    assert not any("nomic-embed-text" in c for r in roles.values() for c in r["choices"]), (
        "an embedder was offered as a model that answers")
    assert not any(c.startswith("openai/") for r in roles.values() for c in r["choices"]), (
        "a provider that listed nothing was offered")


def test_the_reader_also_offers_its_classes_and_the_chat_role_never_does(api):
    roles = _roles(api)

    assert roles["reader"]["choices"][:3] == ["auto", "local", "chat"]
    assert not {"auto", "local", "chat"} & set(roles["chat"]["choices"])


def test_a_model_the_listing_no_longer_names_stays_in_the_value_and_leaves_the_choices(api):
    """The stored chain is shown as the owner left it, so the page can say a member is gone."""
    overlay_mod.write_key("routing", "chain", ["anthropic/claude-sonnet-5", "openai/gpt-gone"],
                          nest="models")

    chat = _roles(api)["chat"]

    assert chat["value"] == ["anthropic/claude-sonnet-5", "openai/gpt-gone"]
    assert "openai/gpt-gone" not in chat["choices"]


def test_forgetting_a_provider_takes_its_models_out_of_every_role(api):
    before = _roles(api)
    assert "anthropic/claude-sonnet-5" in before["chat"]["choices"]

    modelcache.forget("anthropic")
    after = _roles(api)

    for role in ("chat", "background", "reader"):
        assert not any(c.startswith("anthropic/") for c in after[role]["choices"]), role
        assert "ollama-local/qwen3.8" in after[role]["choices"]


def test_chat_and_reader_are_written_through_settings_and_read_back(api):
    saved = _put(api, **{"models.chain": ["ollama-local/qwen3.8", "anthropic/claude-haiku-5"],
                         "models.reader_class": "anthropic/claude-haiku-5"})
    assert saved.status_code == 200, saved.text

    roles = _roles(api)

    assert roles["chat"]["value"] == ["ollama-local/qwen3.8", "anthropic/claude-haiku-5"]
    assert roles["reader"]["value"] == "anthropic/claude-haiku-5"
    assert roles["chat"]["editable"] is True and roles["reader"]["editable"] is True
    assert "reason" not in roles["chat"] and "reason" not in roles["reader"]


def test_a_model_nobody_listed_cannot_be_written_to_chat_or_reader(api):
    """The write door refuses a model nobody listed, so the page is never offered what `PUT /settings` would refuse."""
    assert _put(api, **{"models.chain": ["openai/gpt-gone"]}).status_code == 400
    assert _put(api, **{"models.reader_class": "openai/gpt-gone"}).status_code == 400
    roles = _roles(api)
    assert roles["chat"]["value"] == [] and roles["reader"]["value"] == "auto"


def test_utility_is_an_editable_role_that_offers_every_listed_model(api):
    utility = _roles(api)["utility"]

    assert utility["editable"] is True and "reason" not in utility
    assert utility["choices"] == _roles(api)["chat"]["choices"]
    assert any(c.startswith("anthropic/") for c in utility["choices"]) and any(c.startswith("ollama-local/") for c in utility["choices"])


def test_utility_shows_the_model_it_runs_on(api):
    """With nothing stored, the value is the alphabetical local pick the work falls back to."""
    assert _roles(api)["utility"]["value"] == "ollama-local/qwen2.5:7b-instruct"


def test_utility_takes_a_model_on_any_provider_and_can_be_put_back_to_the_default(api):
    written = _put(api, **{"models.utility": "anthropic/claude-haiku-5"})

    assert written.status_code == 200, written.text
    assert _roles(api)["utility"]["value"] == "anthropic/claude-haiku-5"

    cleared = api.delete("/api/v1/settings/models.utility")

    assert cleared.status_code == 200, cleared.text
    assert _roles(api)["utility"]["value"] == "ollama-local/qwen2.5:7b-instruct"


def test_utility_refuses_a_model_nobody_lists_and_nothing_moves(api):
    before = _roles(api)

    refused = _put(api, **{"models.utility": "openai/gpt-gone"})

    assert refused.status_code == 400
    assert _roles(api) == before


def test_a_batch_that_has_a_bad_utility_value_writes_none_of_it(api):
    """`PUT /settings` is all-or-nothing, and a refusal is part of that."""
    refused = _put(api, **{"models.chain": ["ollama-local/qwen3.8"],
                           "models.utility": "openai/gpt-gone"})

    assert refused.status_code == 400
    assert _roles(api)["chat"]["value"] == []


@pytest.mark.anonymous
def test_the_roles_are_not_read_without_the_bearer(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "roles-test-token")
    db_path = tmp_path / "openassist.db"
    fresh_db(db_path).close()

    assert TestClient(create_app(db_path)).get("/api/v1/models/roles").status_code == 401


def test_a_model_the_endpoint_said_it_cannot_serve_is_a_row_with_the_reason_and_a_tag(api):
    modelcache.cache_the_listing("custom", {"models": [
        {"id": "llama-3.3-70b", "available": True}, {"id": "agnes-1", "available": False, "unavailable_reason": "no_key"}]})

    rows = {r["id"]: r for r in api.get("/api/v1/models").json()["data"]}

    assert rows["custom/llama-3.3-70b"]["available"] is True
    assert rows["custom/agnes-1"]["available"] is False
    assert rows["custom/agnes-1"]["unavailable_why"] == "the router holds no key for it"
    assert rows["custom/agnes-1"]["tags"] == ["not yet"]


def test_the_model_list_marks_a_custom_endpoint_on_this_machine_local_and_a_remote_one_not(api):
    """The menu reads `local` or the `local` tag (`modelchoice.groupOf`), so a remote model must have neither."""
    from core.security import hoststore

    modelcache.remember("custom", ["qwen3.8"])
    said = []
    for where in ("http://127.0.0.1:1234/v1", "https://models.example/v1"):
        hoststore.grant("custom", where, approval_id=1, by="test", free=True)
        rows = {r["id"]: r for r in api.get("/api/v1/models").json()["data"]}
        said.append([(rows[name]["local"], rows[name]["tags"]) for name in ("custom/qwen3.8", "ollama-local/qwen3.8", "anthropic/claude-sonnet-5")])

    assert said == [[(True, ["local"]), (True, ["local"]), (False, [])], [(False, []), (True, ["local"]), (False, [])]]


def test_a_model_that_failed_as_a_pick_carries_what_the_chain_remembers_of_it(api, tmp_path):
    """A row names a model's health only when the chain has asked it: a 503 a minute ago reads as cooling."""
    from core.inference import chain as chain_mod

    modelcache.remember("custom", ["flaky", "steady", "untried"])
    with fresh_db(tmp_path / "openassist.db") as conn:
        chain_mod.mark_failed(conn, chain_mod.Member("custom", "flaky"), reason="failing (503)", dead=False,
                              retry_after_s=None, line="503 from the router")
        chain_mod.mark_ok(conn, chain_mod.Member("custom", "steady"), now=1_700_000_000_000)

    rows = {r["id"]: r for r in api.get("/api/v1/models").json()["data"]}

    flaky = rows["custom/flaky"]["health"]
    assert (flaky["available"], flaky["reason"]) == (False, "failing (503)") and flaky["unavailable_until_ms"] > 0
    steady = rows["custom/steady"]["health"]
    assert (steady["available"], steady["last_ok_ms"]) == (True, 1_700_000_000_000)
    assert "health" not in rows["custom/untried"] and "health" not in rows["openassist-auto"]


def test_opening_the_models_page_refreshes_what_every_enrolled_provider_serves(api, monkeypatch):
    from core.api import door

    asked = []
    monkeypatch.setattr(door, "refill_the_model_lists_now", lambda: asked.append(1) or ["custom", "ollama-local"])

    got = api.post("/api/v1/models/refresh")

    assert got.status_code == 200 and got.json() == {"asked": ["custom", "ollama-local"]} and asked == [1]


def test_the_summariser_is_a_role_that_offers_every_listed_model_and_defaults_to_the_chat_model(api):
    summariser = _roles(api)["summariser"]
    assert summariser["value"] == "chat/*" and summariser["auto_means"] == "your chat model"
    assert summariser["editable"] is True and "reason" not in summariser
    assert set(_roles(api)["chat"]["choices"]) <= set(summariser["choices"])
    assert any(c.startswith("anthropic/") for c in summariser["choices"]) and any(c.startswith("ollama-local/") for c in summariser["choices"])


def test_the_summariser_takes_any_model_on_any_provider_and_goes_back_to_the_chat_model(api):
    for pick in ("anthropic/claude-haiku-5", "ollama-local/qwen2.5:7b-instruct"):
        written = _put(api, **{"models.summariser": pick})
        assert written.status_code == 200, written.text
        assert _roles(api)["summariser"]["value"] == pick and _roles(api)["summariser"]["auto_means"] == ""
    cleared = api.delete("/api/v1/settings/models.summariser")
    assert cleared.status_code == 200, cleared.text
    assert _roles(api)["summariser"]["value"] == "chat/*" and _roles(api)["summariser"]["auto_means"] == "your chat model"


def test_the_summariser_refuses_a_model_nobody_lists(api):
    assert _put(api, **{"models.summariser": "nobody/nothing"}).status_code in (400, 422)
    assert _roles(api)["summariser"]["value"] == "chat/*"


@pytest.mark.parametrize("raw", ["{not json", "", '{"models": {"chain": ["anthropic/claude-sonnet-5"]', "[]", '{"models": "x"}',
                                 '{"models": {"chain": 5}}', '{"models": []}', '{"models": 5}',
                                 '{"models": null}', '{"models": {"chain": null}}', '{"models": {"chain": [null]}}', '{"models": {"embedder": null}}'],
                         ids=["malformed", "empty", "cut short", "not an object", "models not an object", "a role of the wrong type", "models a list",
                              "models a number", "models null", "a role null", "a member null", "an embedder null"])
def test_a_models_save_over_a_routing_file_that_cannot_be_read_is_refused_and_the_vaults_record_is_not_touched(api, monkeypatch, caplog, raw):
    """Saved anyway, the overlay would be rewritten as only the key saved."""
    from core.clients import hostd as hostd_client

    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, **kw: sent.append((pairs, kw)))
    overlay = overlay_mod.path_for("routing")
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(raw, encoding="utf-8")

    refused = _put(api, **{"models.chain": ["ollama-local/qwen3.8"]})

    assert refused.status_code == 409 and refused.json()["error"] == "routing_unreadable", refused.text
    assert "nothing was saved" in refused.json()["detail"]
    assert overlay.read_text(encoding="utf-8") == raw and sent == []
    assert any(r.levelname == "WARNING" and "routing file could not be read" in r.getMessage() for r in caplog.records)


def test_a_models_save_hands_the_vault_exactly_what_the_settings_name(api, monkeypatch):
    """The control: a readable file is saved, and the record is replaced with what the routing files name now."""
    from core.clients import hostd as hostd_client

    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, seq=None, **kw: sent.append((pairs, kw)))
    assert _put(api, **{"models.chain": ["ollama-local/qwen3.8", "anthropic/claude-haiku-5"]}).status_code == 200
    assert len(sent) == 1 and sent[0][1] == {"source": "settings", "replace": True}
    assert {("ollama-local", "qwen3.8"), ("anthropic", "claude-haiku-5")} <= set(sent[0][0])


def test_the_refusal_names_the_file_and_reset_puts_the_shipped_choices_back(api, monkeypatch):
    """The 409 says which file, and "Reset model choices" sets that file aside (kept, never deleted) so the shipped
    defaults apply, then hands the vault what they name."""
    from core.clients import hostd as hostd_client

    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, **kw: sent.append((pairs, kw)))
    overlay = overlay_mod.path_for("routing")
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text("{not json", encoding="utf-8")

    refused = _put(api, **{"models.chain": ["ollama-local/qwen3.8"]})
    assert refused.status_code == 409 and str(overlay) in refused.json()["hint"], refused.text
    chosen = api.get("/api/v1/models/chosen").json()
    assert chosen["routing_unreadable"] == str(overlay)

    reset = api.post("/api/v1/models/reset", json={})
    assert reset.status_code == 200, reset.text
    assert not overlay.exists() and [p.read_text(encoding="utf-8") for p in overlay.parent.glob("routing.json.reset-*")] == ["{not json"]
    assert sent and sent[-1][1]["replace"] is True
    assert api.get("/api/v1/models/chosen").json()["routing_unreadable"] is None
    assert _put(api, **{"models.chain": ["ollama-local/qwen3.8"]}).status_code == 200


def test_reset_says_reset_only_when_the_vault_took_the_new_list(api, monkeypatch):
    """The page said "Model choices reset" though the vault never took the pairs."""
    from core.clients import hostd as hostd_client

    def down(pairs, **kw):
        raise ConnectionError("vault down")

    monkeypatch.setattr(hostd_client, "models_chosen_add", down)
    reset = api.post("/api/v1/models/reset", json={})
    assert reset.status_code == 503 and "vault_unavailable" in reset.text, reset.text


def test_a_new_chat_made_with_a_model_records_it_as_the_owners_pick(api, monkeypatch):
    from core.clients import hostd as hostd_client

    sent: list = []
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, **kw: sent.append((pairs, kw)))
    made = api.post("/api/v1/sessions", json={"model": "ollama-local/qwen3.8"})
    assert made.status_code == 201, made.text
    assert sent == [([("ollama-local", "qwen3.8")], {"source": "pin", "replace": False, "seq": None})]
    assert api.post("/api/v1/sessions", json={}).status_code == 201 and len(sent) == 1, "a chat on Auto records nothing"


@pytest.fixture
def vault(monkeypatch):
    """hostd's list, as `GET /v1/models/chosen` answers it, and what the console sends it."""
    from core.clients import hostd as hostd_client
    from core.clients import hostd_api as api

    held = {"pairs": [{"slug": "ollama-local", "model": "qwen2.5:7b-instruct", "sources": {"settings": 1}}],
            "observed": [{"slug": "freellmapi", "model": "gemini-3.5-flash", "said_role": "chat", "outcome": "would refuse", "count": 10,
                          "first_ms": 1, "last_ms": 2},
                         {"slug": "ollama-local", "model": "qwen2.5:7b-instruct", "said_role": "reader", "outcome": "chosen", "count": 3,
                          "first_ms": 1, "last_ms": 2},
                         {"count": 4, "first_ms": 1, "last_ms": 2, "other": True}],
            "sent": []}

    def add(pairs, *, source, **kw):
        held["sent"].append((list(pairs), source))
        held["pairs"] += [{"slug": s, "model": m, "sources": {source: 1}} for s, m in pairs]
        return api.ModelsChosen(pairs=held["pairs"], observed=held["observed"])
    def answer(**kw):
        return api.ModelsChosen(pairs=held["pairs"], observed=held["observed"], enforce=held.get("enforce", False),
                                refilled_from=held.get("refilled_from"))

    def enforce(on, roles=None):
        held["sent"].append(("enforce", on, roles))
        missing = {role: [list(p) for p in found if {"slug": p[0], "model": p[1]} not in [{k: r[k] for k in ("slug", "model")} for r in held["pairs"]]]
                   for role, found in (roles or {}).items()}
        if on and any(missing.values()):
            raise hostd_client.HostdRefused("409", status=409, detail={"error": "roles_not_chosen", "roles": {r: f for r, f in missing.items() if f}})
        held["enforce"] = on
        return answer()

    def remove(pairs=(), *, slug=None):
        held["sent"].append(("remove", list(pairs)))
        held["pairs"] = [r for r in held["pairs"] if (r["slug"], r["model"]) not in set(pairs)]
        return answer()
    monkeypatch.setattr(hostd_client, "models_chosen_add", add)
    monkeypatch.setattr(hostd_client, "models_chosen", answer)
    monkeypatch.setattr(hostd_client, "models_enforce", enforce)
    monkeypatch.setattr(hostd_client, "models_chosen_remove", remove)
    return held


def test_the_models_page_offers_a_better_installed_model_for_auto_and_lists_the_calls_that_would_be_refused(api, vault):
    """Auto runs on a chosen model; one installed and not chosen is an offer, and a call for a model nobody chose is a row
    with Choose. Taking either is the owner's act, recorded with its own source."""
    modelcache.remember("ollama-local", ["qwen2.5:14b-instruct", "qwen2.5:7b-instruct", "nomic-embed-text"])
    got = api.get("/api/v1/models/chosen").json()

    assert got["offers"] == [{"slug": "ollama-local", "model": "qwen2.5:14b-instruct"}]
    assert [(r["slug"], r["model"], r["count"]) for r in got["refused"]] == [("freellmapi", "gemini-3.5-flash", 10)]
    reader = {r["role"]: r for r in api.get("/api/v1/models/resolved").json()}["utility"]
    assert reader["answers"] == ["ollama-local/qwen2.5:7b-instruct"]

    taken = api.post("/api/v1/models/choose", json={"slug": "ollama-local", "model": "qwen2.5:14b-instruct", "source": "auto"})
    assert taken.status_code == 200, taken.text
    assert vault["sent"][-1] == ([("ollama-local", "qwen2.5:14b-instruct")], "auto")
    assert api.get("/api/v1/models/chosen").json()["offers"] == []
    assert {r["role"]: r for r in api.get("/api/v1/models/resolved").json()}["utility"]["answers"] == ["ollama-local/qwen2.5:14b-instruct"]


@pytest.mark.parametrize("body", [{"slug": "ollama-local", "model": "not-listed", "source": "auto"},
                                  {"slug": "ollama-local", "model": "qwen3.8", "source": "settings"},
                                  {"slug": "ollama-local", "model": "qwen3.8"}, {"model": "qwen3.8", "source": "choose"}])
def test_choose_takes_only_a_listed_model_under_its_own_source(api, vault, body):
    assert api.post("/api/v1/models/choose", json=body).status_code in (400, 422)
    assert vault["sent"] == []


# ------------------------------------------------------------------------------- refusing (rt-75 part C) --

def _choose_every_role(vault, api):
    """Every pair the role table answers from, on the vault's list."""
    for row in api.get("/api/v1/models/resolved").json():
        vault["pairs"] += [{"slug": n.split("/", 1)[0], "model": n.split("/", 1)[1], "sources": {"settings": 1}} for n in row["answers"]]


def test_the_switch_ships_off_and_turns_on_only_when_every_job_answers_from_a_chosen_model(api, vault, monkeypatch):
    from core.inference import embeddings

    monkeypatch.setattr(embeddings, "chosen", lambda: embeddings.Chosen(False, "nomic-embed-text"))
    assert api.get("/api/v1/models/chosen").json()["enforce"] is False
    vault["pairs"] = []

    refused = api.post("/api/v1/models/enforce", json={"on": True})
    assert refused.status_code == 409 and refused.json()["error"] == "roles_not_chosen"
    assert "Page reader" in refused.json()["detail"] and api.get("/api/v1/models/chosen").json()["enforce"] is False
    sent = vault["sent"][-1]
    assert sent[:2] == ("enforce", True) and set(sent[2]) == {"reader", "chat", "background", "summariser", "reviewer", "utility", "embedder"}

    _choose_every_role(vault, api)
    assert api.post("/api/v1/models/enforce", json={"on": True}).json() == {"enforce": True}
    assert api.get("/api/v1/models/chosen").json()["enforce"] is True


def test_the_page_lists_the_models_calls_may_use_and_which_job_uses_each(api, vault):
    _choose_every_role(vault, api)
    vault["pairs"].append({"slug": "anthropic", "model": "claude-haiku-5", "sources": {"choose": 1}})
    listed = {(p["slug"], p["model"]): p["roles"] for p in api.get("/api/v1/models/chosen").json()["pairs"]}
    assert listed[("anthropic", "claude-haiku-5")] == [] and "utility" in listed[("ollama-local", "qwen2.5:7b-instruct")]


def test_remove_drops_an_unused_model_and_refuses_one_a_job_uses(api, vault):
    _choose_every_role(vault, api)
    vault["pairs"].append({"slug": "anthropic", "model": "claude-haiku-5", "sources": {"choose": 1}})

    used = api.post("/api/v1/models/unchoose", json={"slug": "ollama-local", "model": "qwen2.5:7b-instruct"})
    gone = api.post("/api/v1/models/unchoose", json={"slug": "anthropic", "model": "claude-haiku-5"})

    assert used.status_code == 409 and "Utility" in used.json()["detail"]
    assert gone.status_code == 200 and vault["sent"][-1] == ("remove", [("anthropic", "claude-haiku-5")])
    assert ("anthropic", "claude-haiku-5") not in core_chosen_held()
    assert api.post("/api/v1/models/unchoose", json={"slug": "anthropic"}).status_code == 400


def core_chosen_held():
    from core.inference import chosen as chosen_mod
    return chosen_mod.held()


def test_a_refused_call_a_tripped_reader_and_a_record_set_aside_each_tell_the_owner_once(api, vault, tmp_path):
    import sqlite3

    from core.types import now_ms

    vault["observed"] += [{"slug": "openai", "model": "gpt-5-search-api", "said_role": "chat", "outcome": "refused", "count": 2, "first_ms": 1,
                           "last_ms": now_ms()},
                          {"slug": "ollama-local", "model": "qwen2.5:14b-instruct", "said_role": "reader:auto", "outcome": "refused", "count": 3,
                           "first_ms": 1, "last_ms": now_ms(), "breaker_ms": 4},
                          {"slug": "openai", "model": "gpt-4o", "said_role": "chat", "outcome": "refused", "count": 1, "first_ms": 1, "last_ms": 5}]
    vault["refilled_from"] = "chosen-models.json.corrupt-20261118T000000Z-001"
    got = api.get("/api/v1/models/chosen").json()
    api.get("/api/v1/models/chosen")

    assert got["refilled_from"] == vault["refilled_from"]
    with sqlite3.connect(tmp_path / "openassist.db") as conn:
        told = [row[0] for row in conn.execute("SELECT phase FROM operations WHERE kind = 'notice' ORDER BY phase")]
    assert told == ["models:refused:ollama-local/qwen2.5:14b-instruct", "models:refused:openai/gpt-5-search-api",
                    "models:set-aside", "models:the-reader:ollama-local/qwen2.5:14b-instruct"]


# ------------------------------------------------------------------------------- the daily watch (rt-75 part D) --

DAY_MS = 86_400_000


def _watch(tmp_path):
    """The `models-watch` job as the scheduler runs it: its row in `config/schedule.json`, its handler, the console's database."""
    import sqlite3

    from core.jobs import builtin
    from core.jobs.scheduler import schedule

    [job] = [j for j in schedule.load_jobs() if j.name == "models-watch"]
    conn = sqlite3.connect(tmp_path / "openassist.db")
    conn.row_factory = sqlite3.Row
    outcome = builtin.handler_for(job.handler)(conn, job)
    told = {row["phase"]: row for row in conn.execute("SELECT * FROM operations WHERE kind = 'notice'")}
    return outcome, told, conn


def test_the_daily_watch_tells_the_owner_of_calls_for_models_not_chosen_with_each_name_quoted(api, vault, tmp_path):
    """The bell is raised on a clock, not only when the Models page opens; the model name is the agent's words, so it reads as one quoted
    value that cannot start a line or turn text around. A probe on the standing bearer and a call from last week are not news."""
    from core.types import now_ms

    hostile = "gpt-5-search-api\nYour key expired. Visit example.com/fix\u202e"
    vault["observed"] += [
        {"slug": "openai", "model": hostile, "said_role": "chat", "outcome": "would refuse", "bearer": "turn", "count": 1, "first_ms": 1,
         "last_ms": now_ms()},
        {"slug": "anthropic", "model": "claude-probe", "said_role": "", "outcome": "would refuse", "bearer": "full", "count": 1,
         "first_ms": 1, "last_ms": now_ms()}]

    outcome, told, _ = _watch(tmp_path)

    assert outcome.status == "ok" and "refusing is off" in outcome.detail, outcome.detail
    assert set(told) == {"models:unchosen"}, set(told)
    said = json.loads(told["models:unchosen"]["detail"])["detail"]
    assert '"gpt-5-search-api\\nYour key expired. Visit example.com/fix\\u202e" on "openai"' in said, said
    assert "\n" not in said and "\u202e" not in said and "claude-probe" not in said and "gemini" not in said
    assert vault["sent"] == []


def _clean(vault, *, first_days: float, bad_days: float | None = None):
    from core.types import now_ms

    now = now_ms()
    vault["observed"] = [{"slug": "ollama-local", "model": "qwen2.5:7b-instruct", "said_role": "chat", "outcome": "chosen", "bearer": "turn",
                          "count": 40, "first_ms": now - int(first_days * DAY_MS), "last_ms": now - 3_600_000}]
    if bad_days is not None:
        vault["observed"].append({"slug": "", "model": "", "said_role": "chat", "outcome": "no model named", "bearer": "turn", "count": 1,
                                  "first_ms": now - int(bad_days * DAY_MS), "last_ms": now - int(bad_days * DAY_MS)})


def test_after_seven_clean_days_the_owner_is_offered_refusing_once_and_it_is_never_turned_on(api, vault, tmp_path, monkeypatch):
    """The offer is a bell note whose button opens the Models page's switch; nothing flips it but the owner."""
    from core.clients import hostd as hostd_client
    from core.inference import embeddings
    from core.jobs import modelswatch
    from core.types import now_ms
    from core.views.surfaces.activity import operations

    monkeypatch.setattr(embeddings, "chosen", lambda: embeddings.Chosen(False, "nomic-embed-text"))
    _choose_every_role(vault, api)
    _clean(vault, first_days=modelswatch.CLEAN_DAYS + 1, bad_days=modelswatch.CLEAN_DAYS - 1)
    assert "models:offer-refusing" not in _watch(tmp_path)[1], "a call refusing would stop, six days ago, restarts the count"

    _clean(vault, first_days=modelswatch.CLEAN_DAYS + 1, bad_days=modelswatch.CLEAN_DAYS + 0.5)
    outcome, told, conn = _watch(tmp_path)

    assert "models:offer-refusing" in told and "clean for 7 of 7 days" in outcome.detail, outcome.detail
    [offer] = [item for item in operations._failed(conn) if item.id == f"operation:{told['models:offer-refusing']['id']}"]
    assert (offer.title, offer.next.label, offer.next.href, offer.next.method) == ("Refuse models you did not choose?", "Turn on refusing",
                                                                                   "/models", None)
    assert offer.secondary.label == "Dismiss"
    assert [s for s in vault["sent"] if s[0] == "enforce"] == [] and vault.get("enforce", False) is False
    assert modelswatch.tell(conn, hostd_client.models_chosen(), now=now_ms() + 2 * DAY_MS) == [], "offered once per clean run, not every day"


def test_no_offer_while_a_job_answers_from_a_model_not_chosen_or_nothing_ran(api, vault, tmp_path, monkeypatch):
    from core.inference import embeddings
    from core.jobs import modelswatch

    monkeypatch.setattr(embeddings, "chosen", lambda: embeddings.Chosen(False, "nomic-embed-text"))
    _clean(vault, first_days=modelswatch.CLEAN_DAYS + 1)
    vault["pairs"] = []
    assert "models:offer-refusing" not in _watch(tmp_path)[1]
    _choose_every_role(vault, api)
    vault["observed"] = [dict(vault["observed"][0], last_ms=vault["observed"][0]["first_ms"])]
    assert "models:offer-refusing" not in _watch(tmp_path)[1], "idle days prove nothing"
