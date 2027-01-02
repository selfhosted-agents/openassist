"""The levers the owner turns are data, not constants — and there are only the ones the settings screen draws."""


from __future__ import annotations


from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.settings import store as settings_mod
from core.api import create_app
from core.db import migrate as migrate_mod
from tests.doubles import fresh_db


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "openassist.db")
    return c


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "settings-test-token")
    path = tmp_path / "openassist.db"
    c = fresh_db(path)
    c.close()
    return TestClient(create_app(path))


AUTH = {"Authorization": "Bearer settings-test-token"}


def test_every_declared_setting_carries_what_a_ui_needs_to_render_it():
    """The premise behind the settings registry: a surface draws the screen from this."""
    assert settings_mod.REGISTRY, "an empty registry means nothing is configurable"
    for key, setting in settings_mod.REGISTRY.items():
        assert setting.label and setting.help, f"{key} would render unlabelled"
        assert setting.scopes, f"{key} can be set nowhere"
        assert set(setting.scopes) <= set(settings_mod.SCOPES), f"{key} has an unknown scope"
        if setting.kind in ("int", "float") and setting.key in ("subagents.slots", "retention.days"):
            # Its upper bound is a policy key (`max_subagent_slots`, `retention_days_max`), applied where the
            # value is used and said on the row (`slots_clamp_reason`), not a number here.
            assert setting.minimum is not None and setting.maximum is None
        elif setting.kind in ("int", "float"):
            assert setting.minimum is not None and setting.maximum is not None, f'{key} is unbounded'
            assert setting.minimum <= setting.default <= setting.maximum


def test_an_unset_setting_reports_its_default_and_says_so(conn):
    entry = settings_mod.effective(conn)["caps.metered_budget_usd_per_day"]
    assert entry == {"value": 5.0, "source": "default", "scope": None,
                     "set_by": None, "updated_ms": None}


@pytest.mark.parametrize("key,value", [
    ("caps.metered_budget_usd_per_day", -1),                         # under the floor
    ("caps.metered_budget_usd_per_day", 5000),                       # over the ceiling
    ("caps.metered_budget_usd_per_day", True),                       # a bool is not money, however much
    ("caps.metered_budget_usd_per_day", "lots"),                     # ... Python would like to read it as 1
    ("ask.shell", "allow"),              # the lever only narrows
    ("ask.read", "park"),                # `read` takes allow, ask and deny, and no other word
])
def test_a_value_outside_its_declared_bounds_is_refused(conn, key, value):
    with pytest.raises(settings_mod.BadValue):
        settings_mod.set_value(conn, key, value)


def test_an_undeclared_key_is_refused_rather_than_stored(conn):
    """An accepted unknown key is a setting that appears to work and controls nothing."""
    with pytest.raises(settings_mod.UnknownSetting):
        settings_mod.set_value(conn, "caps.max_tokns", 300_000)


def test_clearing_an_override_restores_the_declared_default(conn):
    settings_mod.set_value(conn, "caps.metered_budget_usd_per_day", 9.0)
    assert settings_mod.clear(conn, "caps.metered_budget_usd_per_day") is True
    assert settings_mod.effective(conn)["caps.metered_budget_usd_per_day"]["source"] == "default"


def test_an_unmigrated_store_reads_as_defaults_rather_than_failing(tmp_path):
    """A lever that can take the product down when its table is missing is worse than the constant it replaced."""
    bare = migrate_mod.connect(tmp_path / "bare.db")       # connected, never migrated
    assert settings_mod.get(bare, "caps.metered_budget_usd_per_day") == 5.0


def test_the_settings_endpoint_returns_the_registry_not_only_the_values(api):
    body = api.get("/api/v1/settings").json()
    row = next(s for s in body["settings"] if s["key"] == "caps.metered_budget_usd_per_day")
    assert {"label", "help", "minimum", "maximum", "unit", "kind", "scopes"} <= set(row)
    assert row["value"] == 5.0 and row["source"] == "default"


def test_naming_the_assistant_changes_the_prompt_it_is_given(api, conn):
    """The item's own done-when: a name set on the settings screen reaches the turn."""
    from core.agent.context import persona as persona_mod
    from core.settings import store as settings_mod

    assert "You are Assistant" in persona_mod.render(conn, name=settings_mod.get(
        conn, "assistant.name"))
    assert api.put("/api/v1/settings", headers=AUTH,
                   json={"values": {"assistant.name": "Ada"}}).status_code == 200
    assert settings_mod.get(conn, "assistant.name") == "Ada"
    assert "You are Ada" in persona_mod.render(conn, name=settings_mod.get(
        conn, "assistant.name"))


@pytest.mark.parametrize("bad", ["", "   ", "two\nlines", "x" * 41, 7, True])
def test_a_name_that_is_not_one_line_of_text_is_refused(api, bad):
    """Free text is the one kind with no bounds on the row, so the refusals are the contract."""
    assert api.put("/api/v1/settings", headers=AUTH,
                   json={"values": {"assistant.name": bad}}).status_code == 400


def test_proactivity_is_balanced_until_the_owner_turns_it_and_refuses_a_level_that_is_not_one(api, conn):
    """The dial Settings and first run draw: three levels, balanced to start, and a stored departure only when it is turned."""
    def row():
        return next(s for s in api.get("/api/v1/settings", headers=AUTH).json()["settings"] if s["key"] == "assistant.proactivity")
    assert (row()["value"], row()["choices"], row()["source"]) == ("balanced", ["quiet", "balanced", "proactive"], "default")
    assert api.put("/api/v1/settings", headers=AUTH, json={"values": {"assistant.proactivity": "pushy"}}).status_code == 400
    for level in ("quiet", "proactive", "balanced"):
        assert api.put("/api/v1/settings", headers=AUTH, json={"values": {"assistant.proactivity": level}}).status_code == 200
        assert row()["value"] == level and row()["group"] == "general"


def test_first_run_setup_is_new_until_it_is_finished_and_can_be_run_again(api, conn):
    """The state the Welcome flow reads and writes: new on a stack nobody has set up, done once it is finished or skipped, and new again when the owner runs setup again."""
    def row():
        return next(s for s in api.get("/api/v1/settings", headers=AUTH).json()["settings"] if s["key"] == "setup.state")
    assert (row()["value"], row()["choices"], row()["source"]) == ("new", ["new", "done"], "default")
    assert api.put("/api/v1/settings", headers=AUTH, json={"values": {"setup.state": "later"}}).status_code == 400
    for state in ("done", "new", "done"):
        assert api.put("/api/v1/settings", headers=AUTH, json={"values": {"setup.state": state}}).status_code == 200
        assert row()["value"] == state


def test_assistant_avatar_refuses_an_unknown_value_and_round_trips_mark_initial_glyph(api, conn):
    assert api.put("/api/v1/settings", headers=AUTH,
                   json={"values": {"assistant.avatar": "photo"}}).status_code == 400
    for value in ("mark", "initial", "glyph"):
        assert api.put("/api/v1/settings", headers=AUTH,
                       json={"values": {"assistant.avatar": value}}).status_code == 200
        row = next(s for s in api.get("/api/v1/settings", headers=AUTH).json()["settings"]
                   if s["key"] == "assistant.avatar")
        assert row["value"] == value and row["group"] == "general"


@pytest.mark.anonymous
def test_writing_a_setting_needs_the_token(api):
    assert api.put("/api/v1/settings", json={"values": {"caps.metered_budget_usd_per_day": 3.0}}
                   ).status_code == 401


def test_a_settings_write_is_all_or_nothing(api):
    """A form posting four fields with one typo must change nothing, rather than three-quarters of what was asked."""
    api.put("/api/v1/settings", json={"values": {"assistant.name": "Ada"}}, headers=AUTH)
    bad = api.put("/api/v1/settings", headers=AUTH, json={"values": {
        "assistant.name": "Grace", "caps.metered_budget_usd_per_day": 99_999}})
    assert bad.status_code == 400
    body = api.get("/api/v1/settings").json()
    row = next(s for s in body["settings"] if s["key"] == "assistant.name")
    assert row["value"] == "Ada", "the good half of a rejected write was applied anyway"


def test_a_settings_write_is_all_or_nothing_across_routing_bound_keys(api, monkeypatch):
    """The promise above held only by accident for two `routing`-bound keys."""
    from core.inference import modelcache

    modelcache.remember("ollama-local", ["qwen3.8"])
    bad = api.put("/api/v1/settings", headers=AUTH, json={"values": {
        "models.chain": ["ollama-local/qwen3.8"],
        "models.background": ["not-a-real-model-at-all"]}})
    assert bad.status_code == 400
    body = api.get("/api/v1/settings").json()
    chain_row = next(s for s in body["settings"] if s["key"] == "models.chain")
    assert chain_row["value"] == [] and chain_row["source"] == "default", (
        "models.chain was written to the overlay even though models.background in the same "
        "batch failed to validate")


def test_the_utility_model_takes_any_model_an_owner_names_and_refuses_one_nothing_lists(api):
    """`models.utility` is a role like the background chain (`tests/settings/test_utility_model.py`)."""
    from core.tools import overlay as overlay_mod

    refused = api.put("/api/v1/settings", headers=AUTH,
                      json={"values": {"models.utility": "anthropic/claude-opus-5"}})
    assert refused.status_code == 400
    assert refused.json()["error"] == "bad_value"

    overlay_mod.write_key("routing", "utility", "anthropic/claude-opus-5", nest="models")
    body = api.get("/api/v1/settings").json()
    row = next(s for s in body["settings"] if s["key"] == "models.utility")
    assert "anthropic/claude-opus-5" in row["choices"]
    assert row["source"] == "set"
    assert "inert" not in row


def test_an_unknown_key_is_a_404_that_names_what_is_known(api):
    """The app normalises every error to `{error, detail, hint?}` and drops any other key."""
    r = api.put("/api/v1/settings", json={"values": {"caps.nope": 1}}, headers=AUTH)
    assert r.status_code == 404
    body = r.json()
    assert body["error"] == "unknown_setting"
    assert "caps.metered_budget_usd_per_day" in body["hint"]


def test_the_read_path_and_the_write_path_share_one_registry():
    """The mechanism behind the test above."""
    import inspect

    source = inspect.getsource(settings_mod._rows)
    assert "REGISTRY.get(" not in source, '_rows validates against the static REGISTRY again'


def test_no_settings_label_speaks_the_routers_internal_tier_words():
    """The one-vocabulary rule: `cheap/mid/hard` are the router's slang and never a UI label."""
    from core.settings import store as settings_mod

    for setting in settings_mod.registry().values():
        label = setting.label.lower()
        for tier in ("cheap", " mid ", "hard"):
            assert tier.strip() not in label.split(), f'{setting.key}'


def test_who_moved_a_lever_and_when_reach_the_screen(conn):
    """The two provenance columns have always been WRITTEN and were never read back."""
    settings_mod.set_value(conn, "caps.metered_budget_usd_per_day", 7.5,
                           source="offer", now_ms=1_788_000_000_000)
    rows = {r["key"]: r for r in settings_mod.describe(conn)["settings"]}

    moved = rows["caps.metered_budget_usd_per_day"]
    assert moved["set_by"] == "offer", 'the hand that moved a lever does not reach the wire'
    assert moved["updated_ms"] == 1_788_000_000_000

    untouched = rows["assistant.name"]
    assert untouched["set_by"] is None and untouched["updated_ms"] is None, (
        "a lever nobody has moved carries a provenance, which is a date invented for a "
        "row that has none")


def test_a_file_backed_lever_admits_it_cannot_say_when(conn, monkeypatch):
    """A changed overlay lever says CHANGED and stays silent about the timestamp."""
    from core.security import gateway_client

    monkeypatch.setattr(gateway_client, "reload", lambda timeout_s=5.0: "")
    settings_mod.set_value(conn, "ask.shell", "deny", source="owner")
    row = {r["key"]: r for r in settings_mod.describe(conn)["settings"]}["ask.shell"]

    assert row["source"] == "set", "a changed file-backed lever must still read as changed"
    assert row["updated_ms"] is None, 'a file-backed lever reports a timestamp'


def test_the_lever_type_and_the_lever_catalogue_are_separate_modules():
    """`Setting` says what a lever IS; `settings.py` says which levers exist."""
    from core.tools import settingtypes

    for name in ("Setting", "Override", "UnknownSetting", "BadValue",
                 "GLOBAL", "CONVERSATION", "SCOPES", "SOURCES", "BINDINGS"):
        assert getattr(settings_mod, name) is getattr(settingtypes, name), (
            f"`settings.{name}` is no longer the one in `settingtypes` — there are two "
            f"declarations of it again, and callers will pick whichever they imported")

    assert not hasattr(settingtypes, "REGISTRY"), 'the catalogue moved into the type module, which is the split undone'


def test_the_registry_is_the_levers_the_settings_screen_draws():
    """Name, proactivity, chat chain, the background chain, the utility model, the page reader's model class."""
    assert set(settings_mod.registry()) == {
        "assistant.name", "assistant.avatar", "assistant.proactivity", "assistant.owner", "assistant.tz", "setup.state", "setup.preset", "models.chain", "models.background",
        "models.reader_class", "models.reviewer", "models.utility", "models.summariser", "models.embedder", "models.embedder_on",
        "caps.metered_budget_usd_per_day", "subagents.slots", "chat.mode", "retention.days", "retention.logs_days",
        "ntfy.topic", "approvals.reauth", "ask.read", "ask.write", "ask.send", "ask.spend", "ask.shell", "ask.private", "ask.unattended",
        *(f"models.effort.{role}" for role in ("chat", "background", "reader", "utility", "summariser"))}


def test_what_asks_first_offers_no_value_that_widens():
    """Every family is ask or deny; spend is allow (within the ceiling) or deny, and read passes by default
    (`allow`, the gateway's own: a public host not on the list is fetched) with `ask` bringing its card back."""
    reg = settings_mod.registry()
    for family in ("write", "send", "shell", "private"):
        assert reg[f"ask.{family}"].choices == ("ask", "deny")
        assert reg[f"ask.{family}"].default == "ask"
    assert reg["ask.read"].choices == ("allow", "ask", "deny")
    assert reg["ask.read"].default == "allow"
    assert reg["ask.spend"].choices == ("allow", "deny")
    assert reg["ask.spend"].default == "allow"
    # What a task does when nobody is there: a card for the morning, or a refusal. Neither lets a paused act through.
    assert reg["ask.unattended"].choices == ("park", "deny")
    assert reg["ask.unattended"].default == "park"


@pytest.mark.parametrize("lever,shipped,moved", [("shell", "ask", "deny"), ("read", "allow", "ask"),
                                                ("unattended", "park", "deny")])
def test_an_ask_lever_lands_in_the_guards_overlay_and_the_guard_is_told(conn, monkeypatch, lever, shipped, moved):
    """The gateway enforces it, so the write goes where the gateway reads and the gateway is asked to reload."""
    import json

    from core.security import gateway_client, rails

    told: list[bool] = []
    monkeypatch.setattr(gateway_client, "reload", lambda timeout_s=5.0: told.append(True) or "")
    key = f"ask.{lever}"
    assert settings_mod.get(conn, key) == shipped and rails.ask_posture(lever, shipped) == shipped

    settings_mod.set_value(conn, key, moved)
    assert json.loads(rails.overlay_path().read_text()) == {"ask": {lever: moved}}
    assert rails.ask_posture(lever, shipped) == moved and settings_mod.get(conn, key) == moved
    assert settings_mod.effective(conn)[key]["value"] == moved
    assert told == [True], "the lever moved and the guard was never asked to reload"

    settings_mod.set_value(conn, key, shipped)
    assert not rails.overlay_path().exists(), "the shipped posture was pinned, not removed"
    assert told == [True, True]


def test_spend_set_to_deny_leaves_no_budget_for_a_metered_call(conn, monkeypatch):
    """`spend` is the one family the loop reads rather than the guard."""
    from core.agent.loop import run as run_mod
    from core.security import gateway_client

    monkeypatch.setattr(gateway_client, "reload", lambda timeout_s=5.0: "")
    assert run_mod.budget_remaining(conn) == 5.0
    settings_mod.set_value(conn, "ask.spend", "deny")
    assert run_mod.budget_remaining(conn) == 0.0


def test_the_ceiling_a_page_is_shown_reads_nothing_left_for_a_zero_ceiling_or_a_spend_deny(conn, monkeypatch):
    """`budget.hint` is the console's cap as the Overview draws it: what `budget_remaining` refuses on."""
    from core.security import gateway_client
    from core.settings import budget

    monkeypatch.setattr(gateway_client, "reload", lambda timeout_s=5.0: "")
    assert budget.hint(conn) == 5.0
    settings_mod.set_value(conn, "caps.metered_budget_usd_per_day", 0)
    assert budget.hint(conn) == 0.0 and budget.budget_remaining(conn) == 0.0
    settings_mod.set_value(conn, "caps.metered_budget_usd_per_day", 7.5)
    assert budget.hint(conn) == 7.5
    settings_mod.set_value(conn, "ask.spend", "deny")
    assert budget.hint(conn) == 0.0 and budget.budget_remaining(conn) == 0.0
    monkeypatch.setattr(budget, "ceiling", lambda _conn: None)
    assert budget.hint(conn) is None and budget.budget_remaining(conn) is None


@pytest.mark.parametrize("word", ["ask", "allow", "yes", ""])
def test_the_unattended_lever_takes_park_or_deny_only(conn, word):
    """A word the gateway would refuse to load an overlay for is refused here, before it is written."""
    with pytest.raises(settings_mod.BadValue):
        settings_mod.set_value(conn, "ask.unattended", word)


def test_no_tool_may_move_a_models_lever():
    """The vault counts every model a `models.*` lever names as one the owner chose (rt-75), so the settings tool refuses all of them."""
    from core.settings import selfmanage

    levers = {key for key in settings_mod.registry() if key.startswith("models.")}
    assert levers and levers <= selfmanage.DENIED, sorted(levers - selfmanage.DENIED)
    for key in levers:
        change = selfmanage.plan_setting(None, key, "openai/gpt-5-search-api")
        assert change.verdict == "refuse" and "Settings → Models" in change.why, key


def test_the_daily_ceiling_says_it_cannot_raise_the_vaults_own_cap():
    """hostd reads its cap from its own environment (`hostd/spend.py`), never from this setting: a raise here alone lets nothing more through."""
    help_ = settings_mod.REGISTRY["caps.metered_budget_usd_per_day"].help
    assert "can lower the vault's own daily cap, never raise it" in help_
    page = " ".join((Path(__file__).resolve().parents[2] / "docs" / "running" / "configuration.md").read_text(encoding="utf-8").split())
    assert all(words in page for words in ("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "env/vault.env", "docker compose up -d --force-recreate vault"))
