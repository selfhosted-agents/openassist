"""`core.inference.resolve.resolve`: the one place a role's models are chosen, for the four roles the owner sees."""

from __future__ import annotations

import sqlite3

import pytest

from core.config import routing as dial_mod
from core.inference import autos, modelcache, resolve as resolve_mod
from core.inference import router as router_mod
from core.agent.subagents import route as subagentroute


@pytest.fixture(autouse=True)
def an_install_with_no_local_model(monkeypatch):
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ())


CHAT = [("anthropic", "claude-opus-5"), ("openai", "gpt-4o")]
BACKGROUND = [("ollama-local", "qwen3.8")]


def _dial(chain=("anthropic/claude-opus-5", "openai/gpt-4o"), background=None, reader=None, utility=None, summariser=None) -> dial_mod.Dial:
    models = {"chain": list(chain), "chain_kept": list(chain)}           # the owner wrote this chain (`Dial.chain_kept`)
    if background is not None:
        models["background"] = list(background)
    if reader is not None:
        models["reader_class"] = reader
    if utility is not None:
        models["utility"] = utility
    if summariser is not None:
        models["summariser"] = summariser
    return dial_mod.Dial({"models": models})


class _Request:
    def __init__(self, provider=None, role=None):
        self.provider, self.role = provider, role


def _local(monkeypatch, *models, chosen: bool = True):
    """This machine lists `models`; with `chosen`, the owner chose every one of them."""
    from core.inference import chosen as chosen_mod

    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: tuple(models) if slug == "ollama-local" else ())
    if chosen:
        monkeypatch.setattr(chosen_mod, "held", lambda: {("ollama-local", m) for m in models})


def test_turn_pick_beats_role_chain():
    got = resolve_mod.resolve("chat", request=_Request(provider=("openai", "gpt-4o-mini")), dial=_dial())
    assert got.members == (("openai", "gpt-4o-mini"),)
    assert got.rule == resolve_mod.RULE_TURN_PICK
    assert "gpt-4o-mini" in got.why


@pytest.mark.parametrize("role", ["reader", "utility"])
def test_a_turn_pick_never_reaches_a_role_that_reads_untrusted_text(role, monkeypatch):
    _local(monkeypatch, "qwen3.8")
    got = resolve_mod.resolve(role, request=_Request(provider=("openai", "gpt-4o-mini")), dial=_dial())
    assert ("openai", "gpt-4o-mini") not in got.members and got.rule != resolve_mod.RULE_TURN_PICK


def test_background_unset_is_auto_and_says_what_auto_means(monkeypatch):
    """Unset background is the chat chain, or the local model once one is installed."""
    got = resolve_mod.resolve("background", dial=_dial())
    assert got.members == tuple(CHAT) and got.rule == resolve_mod.RULE_AUTO
    assert got.auto_means == "your chat models" and "your chat models" in got.why
    _local(monkeypatch, "qwen3.8")
    got = resolve_mod.resolve("background", dial=_dial())
    assert got.members == (("ollama-local", "qwen3.8"),) and "qwen3.8" in got.auto_means


def test_background_set_is_the_owners_chain_and_has_no_auto():
    """A background chain the owner set is the chain, with no auto."""
    got = resolve_mod.resolve("background", dial=_dial(background=["ollama-local/qwen3.8"]))
    assert got.members == tuple(BACKGROUND) and got.rule == resolve_mod.RULE_ROLE_CHAIN and got.auto_means == ""


@pytest.mark.parametrize("background", [None, (resolve_mod.FOLLOWS_CHAT,)])
def test_a_backup_nobody_kept_answers_no_background_task_or_helper_either(monkeypatch, background):
    """A chain the owner never kept gives background work only its first model."""
    monkeypatch.setattr(autos, "local_model", lambda: None)
    models = {"chain": ["custom/haiku", "openai/gpt-4o-mini"]}
    if background is not None:
        models["background"] = list(background)
    dial = dial_mod.Dial({"models": models})
    assert resolve_mod.resolve("chat", dial=dial).members == (("custom", "haiku"),)
    assert resolve_mod.resolve("background", dial=dial).members == (("custom", "haiku"),)


def test_a_chain_role_with_nothing_set_refuses_naming_settings():
    got = resolve_mod.resolve("chat", dial=_dial(chain=()))
    assert got.members == () and got.rule == resolve_mod.RULE_REFUSE and got.auto_means == ""
    assert "Settings" in got.why and got.why == router_mod.NO_MODEL_REFUSAL


def test_utility_is_the_owners_local_model_else_the_first_local_model_by_name(monkeypatch):
    """Unset utility refuses with no local model, else takes the first local one by name."""
    got = resolve_mod.resolve("utility", dial=_dial())
    assert got.members == () and got.rule == resolve_mod.RULE_REFUSE and got.why == resolve_mod.NO_LOCAL_MODEL
    _local(monkeypatch, "qwen3.8", "llama3:8b")
    got = resolve_mod.resolve("utility", dial=_dial())
    assert got.members == (("ollama-local", "llama3:8b"),) and got.rule == resolve_mod.RULE_AUTO
    assert resolve_mod.resolve("utility", dial=_dial(utility="ollama-local/qwen3.8")).members == (("ollama-local", "qwen3.8"),)


def test_utility_is_whatever_the_owner_named_on_any_provider_and_the_local_default_only_when_unset(monkeypatch):
    """A utility model the owner named on any provider wins over the local default."""
    _local(monkeypatch, "qwen3.8")
    got = resolve_mod.resolve("utility", dial=_dial(utility="openai/gpt-4o"))
    assert got.members == (("openai", "gpt-4o"),) and got.rule == resolve_mod.RULE_ROLE_CHAIN
    got = resolve_mod.resolve("utility", dial=_dial())
    assert got.members == (("ollama-local", "qwen3.8"),) and got.rule == resolve_mod.RULE_AUTO


def test_reader_auto_is_the_chat_model_else_the_local_one_else_none(monkeypatch):
    """Unset reader is the chat model, else the local one, else a refusal."""
    got = resolve_mod.resolve("reader", dial=_dial())
    assert got.members == (("anthropic", "claude-opus-5"),) and "your chat model" in got.auto_means
    _local(monkeypatch, "qwen3.8")
    assert resolve_mod.resolve("reader", dial=_dial(chain=())).members == (("ollama-local", "qwen3.8"),)
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ())
    got = resolve_mod.resolve("reader", dial=_dial(chain=()))
    assert got.members == () and got.why == resolve_mod.NO_READER_MODEL


@pytest.mark.parametrize("value, members", [
    ("openai/gpt-4o-mini", (("openai", "gpt-4o-mini"),)),
    ("chat", (("anthropic", "claude-opus-5"),)),
    ("local", (("ollama-local", "qwen3.8"),)),
])
def test_reader_set_by_the_owner_is_honoured_and_has_no_auto(value, members, monkeypatch):
    """A reader the owner set is the reader."""
    _local(monkeypatch, "qwen3.8")
    got = resolve_mod.resolve("reader", dial=_dial(reader=value), rows={})
    assert got.members == members and got.rule == resolve_mod.RULE_ROLE_CHAIN and got.auto_means == ""


def test_reader_local_with_no_local_model_is_a_refusal_not_a_move():
    got = resolve_mod.resolve("reader", dial=_dial(reader="local"), rows={})
    assert got.members == () and got.why == resolve_mod.NO_LOCAL_MODEL


@pytest.mark.parametrize("unknown", ["cheap", "openai/", "/model", "no-slash"])
def test_reader_value_that_is_no_class_is_refused_and_names_what_to_pick(unknown):
    got = resolve_mod.resolve("reader", dial=_dial(reader=unknown), rows={})
    assert got.members == () and "not a reader class" in got.why


def test_resume_resolves_what_the_first_leg_resolved():
    """A parked background task resumes over the chain its first leg ran on; once cleared it reads as auto."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE runs (trace_id TEXT, route_why TEXT)")
    conn.execute("INSERT INTO runs VALUES ('t1', ?)", (subagentroute.WHY_BACKGROUND,))
    dial = _dial(background=["ollama-local/qwen3.8"])
    first = subagentroute.resolve(type("S", (), {"effort": "light"})(), None, dial=dial)
    assert first.role == "background"
    role = subagentroute.role_of_run(conn, "t1")
    assert resolve_mod.resolve(role, dial=dial).members == tuple(BACKGROUND)
    cleared = _dial()
    again = subagentroute.resolve(type("S", (), {"effort": "light"})(), None, dial=cleared)
    assert again.role == "chat", "a task only rides the background chain when the owner set one"
    assert resolve_mod.task_chain(role, dial=cleared).members == tuple(CHAT), "cleared while parked, it carries on over the chat chain"
    assert resolve_mod.task_chain(role, dial=dial).members == tuple(BACKGROUND)


def test_resolve_is_pure_given_a_dial(monkeypatch):
    def boom():
        raise AssertionError("resolve read the dial although it was handed one")

    monkeypatch.setattr(dial_mod, "current", boom)
    dial = _dial()
    for role in resolve_mod.ROLES:
        a = resolve_mod.resolve(role, request=_Request(), dial=dial, rows={})
        assert a == resolve_mod.resolve(role, request=_Request(), dial=dial, rows={})
    monkeypatch.undo()
    monkeypatch.setattr(dial_mod, "current", lambda: _dial())
    assert resolve_mod.resolve("chat").members == tuple(CHAT)


def test_role_model_is_the_head_of_the_chain_and_an_unreadable_dial_is_unset(monkeypatch):
    monkeypatch.setattr(dial_mod, "current", lambda: _dial())
    assert resolve_mod.role_model("chat") == ("anthropic", "claude-opus-5")
    monkeypatch.setattr(dial_mod, "current", lambda: _dial(("ollama-local/qwen3.8",)))
    assert resolve_mod.role_model("chat") == ("ollama-local", "qwen3.8")

    def unreadable():
        raise OSError("overlay gone")
    monkeypatch.setattr(dial_mod, "current", unreadable)
    assert resolve_mod.role_model("chat") == (None, None)


def test_auto_picks_only_among_what_is_installed_or_enrolled(monkeypatch):
    _local(monkeypatch, "qwen3.8")
    assert autos.local_model() == "qwen3.8"
    for role in ("background", "utility"):
        assert set(resolve_mod.resolve(role, dial=_dial()).members) <= {("ollama-local", "qwen3.8"), *CHAT}


def test_the_summariser_is_one_model_the_owner_names_on_any_provider_and_unset_it_is_the_chat_model():
    """The summariser is the model the owner named on any provider; unset it follows the chat model."""
    unset = resolve_mod.resolve("summariser", dial=_dial())
    assert unset.members == () and unset.rule == resolve_mod.RULE_AUTO and unset.auto_means == "your chat model" and unset.why
    for named in ("anthropic/claude-haiku-5", "ollama-local/qwen3.8", "custom/gpt-oss-120b"):
        got = resolve_mod.resolve("summariser", dial=_dial(summariser=named))
        assert got.members == (tuple(named.split("/", 1)),) and got.rule == resolve_mod.RULE_ROLE_CHAIN and got.auto_means == ""


def test_the_marker_that_means_follow_the_chat_model_reads_as_unset_and_a_stray_string_does_too():
    """The follow-chat marker and a malformed value both read as unset."""
    from core.config.roles import FOLLOWS_CHAT

    for value in (FOLLOWS_CHAT, "no-slash", "", "/x", "x/"):
        assert _dial(summariser=value).summariser() is None and _dial(summariser=value).model_chain("summariser") == (), value
        assert resolve_mod.resolve("summariser", dial=_dial(summariser=value)).members == ()


def test_a_turn_pick_never_reaches_the_summariser_and_it_is_not_a_chain():
    got = resolve_mod.resolve("summariser", request=_Request(provider=("openai", "gpt-4o-mini")), dial=_dial(summariser="anthropic/claude-haiku-5"))
    assert got.members == (("anthropic", "claude-haiku-5"),)


# ------------------------------------------------------------- auto picks only what the owner chose --

@pytest.fixture
def two_volumes(tmp_path, monkeypatch):
    """The agent's state volume and the console's policy volume, apart as in compose: a file on the first is the agent's to write."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "policy" / "routing.json"))
    (tmp_path / "state").mkdir()
    return tmp_path


def test_auto_picks_only_among_the_models_the_owner_chose_never_the_first_the_cache_lists(two_volumes, monkeypatch):
    """The cache sits on the agent's volume: `qwen2.5:14b-instruct` sorting first there made it auto's reader though nobody chose it."""
    import json

    from core.inference import chosen as chosen_mod

    _local(monkeypatch, "qwen2.5:14b-instruct", "qwen2.5:7b-instruct", chosen=False)
    chosen_mod.mirror([{"slug": "ollama-local", "model": "qwen2.5:7b-instruct", "sources": {"settings": 1}}])

    assert autos.local_model() == "qwen2.5:7b-instruct"
    assert resolve_mod.resolve("reader", dial=_dial(chain=())).members == (("ollama-local", "qwen2.5:7b-instruct"),)
    assert resolve_mod.resolve("utility", dial=_dial()).members == (("ollama-local", "qwen2.5:7b-instruct"),)
    assert autos.offers() == ["qwen2.5:14b-instruct"], "the better-sorting model is offered, never taken"

    (two_volumes / "state" / chosen_mod.MIRROR).write_text(json.dumps({"pairs": [["ollama-local", "qwen2.5:14b-instruct"]]}), encoding="utf-8")
    assert autos.local_model() == "qwen2.5:7b-instruct", "a copy on the agent's volume names nothing"


def test_a_chosen_model_that_is_not_installed_is_not_picked_and_none_chosen_is_none(two_volumes, monkeypatch):
    from core.inference import chosen as chosen_mod

    _local(monkeypatch, "qwen2.5:14b-instruct", chosen=False)
    chosen_mod.mirror([{"slug": "ollama-local", "model": "llama-not-here"}, {"slug": "anthropic", "model": "qwen2.5:14b-instruct"}])
    assert autos.local_model() is None
    got = resolve_mod.resolve("utility", dial=_dial())
    assert got.members == () and got.rule == resolve_mod.RULE_REFUSE


def test_before_the_console_has_read_the_vault_the_routing_files_are_the_list(two_volumes, monkeypatch):
    import json

    _local(monkeypatch, "qwen2.5:14b-instruct", "qwen2.5:7b-instruct", chosen=False)
    (two_volumes / "policy").mkdir()
    (two_volumes / "policy" / "routing.json").write_text(json.dumps({"models": {"utility": "ollama-local/qwen2.5:7b-instruct"}}), encoding="utf-8")
    assert autos.local_model() == "qwen2.5:7b-instruct"


def test_the_console_copies_the_vaults_answer_where_the_agent_reads_it(two_volumes, monkeypatch):
    from core.clients import hostd as hostd_client
    from core.clients import hostd_api as api
    from core.inference import chosen as chosen_mod

    held = [{"slug": "ollama-local", "model": "qwen2.5:7b-instruct", "sources": {"pin": 1}}]
    monkeypatch.setattr(hostd_client, "models_chosen_add", lambda pairs, **kw: api.ModelsChosen(pairs=held, observed=[]))
    assert chosen_mod.owner_chose([("ollama-local", "qwen2.5:7b-instruct")], source="pin") is True
    assert chosen_mod.held() == {("ollama-local", "qwen2.5:7b-instruct")}
    assert (two_volumes / "policy" / chosen_mod.MIRROR).exists() and not (two_volumes / "state" / chosen_mod.MIRROR).exists()


def test_a_default_install_upgraded_with_refusing_off_keeps_background_and_utility_on_its_local_model(two_volumes, monkeypatch):
    """The shipped routing names no model, so on upgrade the chosen list holds only the embedder. Until the owner chooses a model on
    this machine, an install that kept refusing off keeps auto where it was: never a silent move from this machine to the cloud."""
    from core.inference import capability
    from core.types import Capabilities

    from core.inference import chosen as chosen_mod

    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=64.0))
    _local(monkeypatch, "qwen2.5:7b-instruct", "nomic-embed-text", chosen=False)
    chosen_mod.mirror([{"slug": "ollama-local", "model": "nomic-embed-text", "sources": {"settings": 1}}], enforce=False)

    assert resolve_mod.resolve("background", dial=_dial()).members == (("ollama-local", "qwen2.5:7b-instruct"),)
    assert resolve_mod.resolve("utility", dial=_dial()).members == (("ollama-local", "qwen2.5:7b-instruct"),)
    assert autos.offers() == ["qwen2.5:7b-instruct"], "the Models page still offers it to choose"

    chosen_mod.mirror([{"slug": "ollama-local", "model": "nomic-embed-text"}, {"slug": "ollama-local", "model": "llama3.2:3b"}], enforce=False)
    assert autos.local_model() is None, "once the owner chose a model here, auto takes only what was chosen"


@pytest.mark.parametrize("told", [None, True, "a copy written before it said whether the vault refuses"])
def test_a_new_install_whose_vault_refuses_picks_no_model_nobody_chose_and_offers_them(two_volumes, monkeypatch, told):
    """A fresh install refuses a model nobody chose (rt-75), so auto never takes one the host's Ollama lists: the reader and utility
    roles say nothing is chosen, background rides the chat chain, and the Models page offers the listed models to choose."""
    import json

    from core.inference import chosen as chosen_mod

    _local(monkeypatch, "qwen2.5:14b-instruct", "llama3.2:3b", "nomic-embed-text", chosen=False)
    if told is True:
        chosen_mod.mirror([{"slug": "ollama-local", "model": "nomic-embed-text"}], enforce=True)
    elif told:
        (two_volumes / "policy").mkdir()
        (two_volumes / "policy" / chosen_mod.MIRROR).write_text(json.dumps({"pairs": [["ollama-local", "nomic-embed-text"]]}), encoding="utf-8")

    assert chosen_mod.refusing() is True and autos.local_model() is None
    reader = resolve_mod.resolve("reader", dial=_dial(chain=()))
    assert reader.members == () and reader.why == resolve_mod.NO_READER_MODEL
    utility = resolve_mod.resolve("utility", dial=_dial())
    assert utility.members == () and utility.why == resolve_mod.NO_LOCAL_MODEL
    assert resolve_mod.resolve("background", dial=_dial()).members == tuple(CHAT)
    assert autos.offers() == ["llama3.2:3b", "qwen2.5:14b-instruct"]


def test_turning_refusing_on_or_off_is_what_the_agents_copy_says(two_volumes):
    from core.inference import chosen as chosen_mod

    chosen_mod.mirror([], enforce=False)
    assert chosen_mod.refusing() is False
    chosen_mod.mirror([], enforce=True)
    assert chosen_mod.refusing() is True
