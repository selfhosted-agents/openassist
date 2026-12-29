"""The page reader role (`models.reader_class`): which model reads a fetched page is the owner's pick, and `auto` is Claude's own way (invariant 6)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core.config import routing as dial_mod
from core.inference import capability, modelcache, resolve as resolve_mod
from core.inference import model as model_mod
from core.settings import store as settings_mod
from core.tools.settingtypes import BadValue
from core.types import Capabilities
from tests.doubles import fresh_db

LOCAL_MODEL = "qwen2.5:14b"


KEY = resolve_mod.READER_KEY


@pytest.fixture
def conn(tmp_path, monkeypatch):
    overlay = tmp_path / "routing-overlay.json"
    overlay.write_text(json.dumps({"models": {"chain": ["anthropic/claude-sonnet-5-5"]}}))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=32.0))
    enrolled(monkeypatch, local=(LOCAL_MODEL,))
    db = fresh_db(tmp_path / "t.db")
    yield db
    db.close()


@pytest.fixture(autouse=True)
def every_local_model_is_chosen(monkeypatch):
    """The owner chose every model this machine lists: which ones auto may pick is `tests/inference/test_resolve.py`'s."""
    from core.inference import chosen as chosen_mod

    monkeypatch.setattr(chosen_mod, "held", lambda: {("ollama-local", m) for m in modelcache.models_for("ollama-local")})


def enrolled(monkeypatch, **by_slug) -> None:
    """What each provider last said it serves (`modelcache`), the source of the picker's rows."""
    held = {("ollama-local" if slug == "local" else slug): tuple(names) for slug, names in by_slug.items()}
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: held.get(slug, ()))


@pytest.fixture
def built(monkeypatch):
    """Every client the class asks for: `(provider, model, contained)`."""
    made = []

    def client_for(role="chat", *, provider=None, model="", contained=False, budget_remaining_usd=None, **_):
        made.append((provider, model, contained))
        return object()

    monkeypatch.setattr(model_mod, "client_for", client_for)
    return made


def _row(conn):
    (row,) = [r for r in settings_mod.describe(conn)["settings"] if r["key"] == KEY]
    return row


def _reads_on(conn):
    # The dial caches a file by its mtime, and two writes inside one filesystem tick (CI's) read as one: read the file as it is now.
    dial_mod._read.cache_clear()
    return model_mod.client_for_role("reader", budget_remaining_usd=1.0)[1]


def _set_in_the_file(conn, value: str) -> None:
    """A value written to the overlay by hand, past the lever's own choices."""
    path = Path(os.environ["OPENASSIST_ROUTING_OVERLAY"])
    path.write_text(json.dumps({"models": {"chain": ["anthropic/claude-sonnet-5-5"], "reader_class": value}}))
    dial_mod._read.cache_clear()


def _derived(chain: tuple[str, ...] = ()) -> str:
    """What `auto` reads with under the chat chain `chain`: `<slug>/<model>`, or "" when it reads with nothing."""
    members = resolve_mod.resolve("reader", dial=dial_mod.Dial({"models": {"chain": list(chain)}})).members
    return "/".join(members[0]) if members else ""


# ---------------------------------------------------------------------------------------- what auto is --


def _no_chat(conn) -> None:
    """The overlay with no chat chain: the case auto falls back to this machine's model in."""
    Path(os.environ["OPENASSIST_ROUTING_OVERLAY"]).write_text(json.dumps({"models": {}}))
    dial_mod._read.cache_clear()


def test_a_local_model_that_is_installed_is_read_on_even_when_the_batch_jobs_would_not_run_it(conn, built, monkeypatch):
    """`autos.background` keeps the background jobs off a local model the machine's memory cannot hold comfortably."""
    enrolled(monkeypatch, local=("llama3.3:70b",))
    monkeypatch.setattr(capability, "detect", lambda *a, **k: Capabilities(ram_gb=8.0))
    assert resolve_mod.resolve("background").members == (("anthropic", "claude-sonnet-5-5"),), \
        "the control: the background role's own gate refuses this machine"

    _no_chat(conn)
    assert _derived() == "ollama-local/llama3.3:70b"
    assert _reads_on(conn) == "llama3.3:70b" and built[-1] == ("ollama-local", "llama3.3:70b", True)
    assert "the local model llama3.3:70b" in _row(conn)["help"]
    settings_mod.set_value(conn, KEY, "local")
    assert _reads_on(conn) == "llama3.3:70b", "explicit local reads on the same model"


def test_a_custom_endpoint_chat_model_is_the_reader_too(conn, monkeypatch):
    """Auto reads with the owner's chat model on a custom endpoint, never the local one."""
    enrolled(monkeypatch, custom=("claude-haiku-4-5",), local=(LOCAL_MODEL,))
    got = resolve_mod.resolve("reader", dial=dial_mod.Dial({"models": {"chain": ["custom/claude-haiku-4-5", "ollama-local/qwen2.5:7b"]}}))
    assert got.members == (("custom", "claude-haiku-4-5"),) and got.rule == resolve_mod.RULE_AUTO


def test_with_no_chat_model_and_no_local_model_auto_is_a_refusal(conn, built, monkeypatch):
    enrolled(monkeypatch)
    _no_chat(conn)
    assert _derived() == ""
    with pytest.raises(model_mod.ModelUnavailable, match="no chat model is set"):
        _reads_on(conn)
    assert built == []


# ------------------------------------------------------------------------------------- the owner's pick --


def test_an_explicit_local_is_never_swapped_when_the_local_model_goes(conn, built, monkeypatch):
    settings_mod.set_value(conn, KEY, "local")
    enrolled(monkeypatch, anthropic=("claude-haiku-4-5",))

    with pytest.raises(model_mod.ModelUnavailable, match="no model on this machine is chosen"):
        _reads_on(conn)
    assert built == []


def test_an_explicit_pick_is_honoured_over_auto(conn, built, monkeypatch):
    """A named model, `local` or `chat` is what the reader reads on."""
    enrolled(monkeypatch, anthropic=("claude-sonnet-5-5", "claude-haiku-4-5"), openai=("gpt-4o-mini",),
             local=(LOCAL_MODEL,))
    for pick, reads in (("anthropic/claude-haiku-4-5", ("anthropic", "claude-haiku-4-5")),
                        ("local", ("ollama-local", LOCAL_MODEL)),
                        ("chat", ("anthropic", "claude-sonnet-5-5"))):
        settings_mod.set_value(conn, KEY, pick)
        _reads_on(conn)
        assert built[-1][:2] == reads, pick


@pytest.mark.parametrize("unknown", ["cheap", "premium", "gpt-5", "openai/", "/model", ""])
def test_an_unknown_class_is_refused_when_set(conn, unknown):
    with pytest.raises(BadValue):
        settings_mod.set_value(conn, KEY, unknown)
    assert _row(conn)["value"] == "auto"


@pytest.mark.parametrize("unknown", ["cheap", "openai/", "/model", "no-slash"])
def test_an_unknown_class_in_the_file_is_refused_at_the_door_not_read_as_another(conn, built, unknown):
    """The overlay is hand-editable. A value the picker never offered is not quietly replaced by `auto`'s."""
    with pytest.raises(model_mod.ModelUnavailable, match="not a reader class"):
        _set_in_the_file(conn, unknown)
        model_mod.client_for_role("reader", budget_remaining_usd=1.0)
    assert built == []


def test_a_named_model_still_goes_through_the_admission_door(conn, monkeypatch):
    """`model_mod.client_for` is the one place a client is built, and it refuses an unknown provider."""
    from core.security.admission import NotAdmitted

    with pytest.raises((NotAdmitted, model_mod.ModelUnavailable)):
        _set_in_the_file(conn, "no-such-provider/some-model")
        model_mod.client_for_role("reader", budget_remaining_usd=1.0)
