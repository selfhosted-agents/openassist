"""`actual_cost` stops being a constant, and the command that proves a provider works."""

from __future__ import annotations

import argparse

import pytest

from core.cost import metering
from core.inference.model import ChatResult
from tests.doubles import fresh_db

PRICED = "claude-sonnet-5"

TOKEN = "ledger-honesty-token"


@pytest.fixture
def seeded_events_client(tmp_path, monkeypatch):
    """A real app over a real database with two model_call rows in it."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.types import now_ms

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db = tmp_path / "openassist.db"
    monkeypatch.setenv("OPENASSIST_DB", str(db))
    conn = fresh_db(db)
    for span, model in (("s-1", "qwen2.5:7b-instruct"), ("s-2", PRICED)):
        conn.execute(
            "INSERT INTO events (trace_id, span_id, ts, kind, model, ns, provider) "
            "VALUES (?, ?, ?, 'model_call', ?, 'work', 'ollama')",
            ("t-ledger", span, now_ms(), model))
    conn.commit()
    conn.close()
    return TestClient(create_app()), {"Authorization": f"Bearer {TOKEN}"}


def result(**kwargs) -> ChatResult:
    base = dict(text="ok", model=PRICED, provider="openai", tokens_in=1000,
                tokens_out=500, latency_ms=100, status="ok", metered=True)
    return ChatResult(**{**base, **kwargs})


def test_the_priced_fixture_is_actually_priced():
    """Anti-vacuity: if this model leaves the book."""
    assert metering.estimate_cost(PRICED, 1000, 500) is not None


def test_a_cloud_call_is_priced_from_the_book_and_not_recorded_as_free():
    """The whole of the pricing rule in one assertion: tokens times what this model charges."""
    event = metering.event_for(result(), trace_id="t1")
    book = metering.estimate_cost(PRICED, 1000, 500)

    assert event.cost == pytest.approx(book)
    assert event.cost > 0, "a cloud call recorded at zero is the claim inverted"


def test_a_local_call_costs_exactly_nothing(db):
    """The other direction, so the test above cannot pass by pricing everything."""
    event = metering.event_for(
        result(provider="ollama", model="qwen2.5:7b-instruct", metered=False), trace_id="t1")
    assert event.cost == 0.0
    assert event.model == "qwen2.5:7b-instruct" and event.tier == "cheap", (
        "the row still says what ran and at what weight — costing nothing is not the same "
        "as being invisible")


def test_the_default_is_unmetered_so_every_older_producer_stays_correct():
    """`metered` defaults False on `ChatResult`."""
    assert ChatResult(text="", model="m", provider="ollama").metered is False
    event = metering.event_for(ChatResult(text="", model="qwen2.5:7b-instruct",
                                          provider="ollama", tokens_in=10, tokens_out=10),
                               trace_id="t1")
    assert event.cost == 0.0


def test_an_unpriced_metered_model_falls_to_the_tier_estimate_and_never_to_zero():
    """It should be unreachable — the admission gate refuses an unpriced metered model before the call."""
    event = metering.event_for(result(model="a-model-nobody-priced"), trace_id="t1")
    assert event.cost > 0, 'an unpriced metered call recorded at zero reads as free'


def test_the_provider_client_carries_whether_it_bills(monkeypatch):
    """The flag has to arrive from the producer, because the ledger cannot work it out."""
    from core.inference.model import client_for

    assert client_for("x", provider="ollama-local").metered is False
    # The off-box arm is refused by the factory — that is the factory's contract — so the
    # metered path is constructed directly here, which is also the honest way to say that
    # nothing in this build can yet produce one through `client_for`.
    from core.inference.model import ProviderClient

    assert ProviderClient("openai", metered=True).metered is True


@pytest.mark.parametrize("free,metered", [(True, False), (False, True)])
def test_a_declared_free_endpoint_is_not_metered_either(tmp_path, monkeypatch, free, metered):
    """THE LEDGER HALF OF 5.4, and the only place it is decided."""
    from core.inference.model import client_for
    from core.security import hoststore

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    url = "https://api.freellm.example/v1"
    hoststore.grant("custom", url, approval_id=1, by="test", free=free)

    if metered:
        # The paid twin cannot be built at all: an unpriced model is refused by the gate,
        # which is the other half of the same declaration. Its refusal IS the assertion.
        from core.security.admission import NotAdmitted

        with pytest.raises(NotAdmitted, match="has no price for"):
            client_for("x", provider="custom", model="a-model-nobody-priced",
                       enrolled=True, contained=False, budget_remaining_usd=5.0)
        return
    # `contained=False` because this is the off-box lane, which is the lane the flag is
    # about: a contained caller refuses any endpoint that is not this machine, free or not.
    client = client_for("x", provider="custom", model="a-model-nobody-priced",
                        enrolled=True, contained=False, budget_remaining_usd=None)
    assert client.metered is False, (
        "a call to an endpoint the owner declared free of charge would be priced from the "
        "book and recorded as money spent")


def test_providers_test_refuses_to_guess_which_model_it_would_bill(capsys):
    from core.cli.providers import _cmd_providers

    args = argparse.Namespace(action="test", slug="openai", model=None, base_url=None,
                              budget=None, local_only=False)
    assert _cmd_providers(args) == 2
    assert "--model is required" in capsys.readouterr().err


def test_providers_test_reprints_the_gates_own_sentence(tmp_path, monkeypatch, capsys):
    """A "test connection" that says only "failed" sends somebody to a vendor status page for a configuration
    problem."""
    from core.cli import providers as providers_mod
    from core.inference import model as model_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(model_mod, "_enrolled_through_credentials", lambda slug: (False, ""))
    args = argparse.Namespace(action="test", slug="openai", model=PRICED, base_url=None,
                              budget=None, local_only=False)
    assert providers_mod._cmd_providers(args) == 1
    assert "needs a key and none is enrolled" in capsys.readouterr().err


def test_providers_test_says_which_of_the_four_cost_situations_it_is_in(monkeypatch, capsys):
    """Collapsing them is how a cost line starts lying: free-because-local, free-because-you-said-so, priced."""
    from core.cli import providers as providers_mod
    from core.inference import probe as probe_mod

    def answer(model, priced="book"):
        return lambda *a, **k: {"text": "ok", "model": model, "tokens_in": 1000,
                                "tokens_out": 500, "latency_ms": 10, "wire": "openai-compat",
                                "priced": priced}

    monkeypatch.setattr(probe_mod, "probe", answer("qwen2.5:7b-instruct", "on-machine"))
    providers_mod._cmd_providers(argparse.Namespace(
        action="test", slug="ollama-local", model="qwen2.5:7b-instruct", base_url=None,
        budget=None, local_only=True))
    local = capsys.readouterr().out
    assert "0.0000 USD" in local and "nothing was billed" in local

    monkeypatch.setattr(probe_mod, "probe", answer(PRICED))
    providers_mod._cmd_providers(argparse.Namespace(
        action="test", slug="openai", model=PRICED, base_url=None, budget=10.0,
        local_only=False))
    metered = capsys.readouterr().out
    assert "0.0000 USD" not in metered, "a metered call must print what it cost"
    assert " USD" in metered

    monkeypatch.setattr(probe_mod, "probe", answer("a-model-nobody-priced"))
    providers_mod._cmd_providers(argparse.Namespace(
        action="test", slug="openai", model="a-model-nobody-priced", base_url=None,
        budget=10.0, local_only=False))
    assert "UNPRICED" in capsys.readouterr().out

    # THE FOURTH, which is the one that also prints 0.0000 and must not read like the first.
    monkeypatch.setattr(probe_mod, "probe", answer("a-model-nobody-priced", "declared-free"))
    providers_mod._cmd_providers(argparse.Namespace(
        action="test", slug="custom", model="a-model-nobody-priced", base_url=None,
        budget=None, local_only=False))
    declared = capsys.readouterr().out
    assert "0.0000 USD" in declared and "you declared this endpoint free" in declared
    assert "UNPRICED" not in declared and "nothing was billed" not in declared, declared


def test_the_cli_test_sends_the_one_shared_probe_and_budget(fake_hostd, capsys):
    """The API route sends the same probe through the same seam."""
    import json

    from core.cli import providers as providers_mod
    from core.clients import hostd as hostd_client
    from tests.provider_replies import openai_completion

    fake_hostd.on("/v1/openai/ollama-local/chat/completions", openai_completion("ok", model="qwen3.8"))
    assert providers_mod._cmd_providers(argparse.Namespace(
        action="test", slug="ollama-local", model="qwen3.8", base_url=None,
        budget=None, local_only=True)) == 0
    sent = json.loads(fake_hostd.sent("/v1/openai/ollama-local/chat/completions")[-1].content)
    assert sent["messages"] == hostd_client.PROBE_MESSAGES
    assert sent["max_tokens"] == hostd_client.PROBE_MAX_TOKENS == 256
    out = capsys.readouterr().out
    assert "ollama-local answered on the openai-compat wire." in out
    assert "nothing was billed" in out and '"ok"' in out


def test_the_cli_says_when_the_router_substituted_a_model(fake_hostd, capsys):
    """The router's `auto` row can answer with a different model than the one asked for."""
    from core.cli import providers as providers_mod
    from tests.provider_replies import openai_completion

    path = "/v1/openai/ollama-local/chat/completions"
    ask = argparse.Namespace(action="test", slug="ollama-local", model="qwen3.8", base_url=None,
                             budget=None, local_only=True)
    fake_hostd.on(path, openai_completion("ok", model="qwen3.5"))
    providers_mod._cmd_providers(ask)
    out = capsys.readouterr().out
    assert "asked for qwen3.8; qwen3.5 answered instead" in out

    # THE ORDINARY CASE PRINTS NOTHING EXTRA — a card that says so on every call would bury
    # the one time it means something.
    fake_hostd.on(path, openai_completion("ok", model="qwen3.8"))
    providers_mod._cmd_providers(ask)
    assert "asked for" not in capsys.readouterr().out


def test_providers_test_has_no_way_to_name_another_endpoint(fake_hostd, capsys):
    """`--base-url` is `enrol`'s: it files a card showing the host and nothing reaches it until a person taps."""
    from core.cli import providers as providers_mod

    assert providers_mod._cmd_providers(argparse.Namespace(
        action="test", slug="custom", model="m", base_url="http://elsewhere.invalid/v1",
        budget=None, local_only=False)) == 2
    err = capsys.readouterr().err
    assert "enrolled" in err and "providers enrol custom --base-url" in err
    assert fake_hostd.requests == []


def test_enrolling_reads_the_key_from_stdin_and_never_from_argv():
    """argv is world-readable through `ps` for as long as the process lives."""
    from core.cli import build_parser

    parsed = build_parser().parse_args(["providers", "enrol", "openai"])
    assert not any(name.startswith("key") or name.endswith("key")
                   for name in vars(parsed)), (
        f"`openassist providers enrol` accepts a key on the command line: {sorted(vars(parsed))}")

    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "core" / "cli" / "providers.py").read_text(
        encoding="utf-8")
    assert "sys.stdin.read()" in source


def test_the_state_words_are_one_vocabulary_and_failed_is_the_fall_through():
    """`failed` catches everything unlisted, deliberately: statuses are minted with detail (`error:rate_limited`,
    `error:budget_exceeded`), and a closed list would silently drop a new one out of every chip — a filter
    that hides exactly the rows somebody was looking for."""
    from core.views.surfaces.activity import RUN_STATES, run_state

    from core.db.run_stop import PARKED
    from core.runs.inflight import PAUSED_STATUSES

    assert run_state("needs_spec") == "waiting", f"run_state('needs_spec') returned {run_state('needs_spec')!r}"
    assert run_state("needs_approval") == "waiting", (
        f"run_state('needs_approval') returned {run_state('needs_approval')!r}: a run parked "
        f"on an approval reads waiting, never failed")
    for parked in PARKED:
        assert run_state(parked) == "waiting", f'run_state({parked!r}) returned {run_state(parked)!r}'
    # Negative control: the wider message-level pauses are not run statuses, so the set of
    # PAUSED_STATUSES that read waiting is exactly PARKED and no more.
    reading_waiting = {s for s in PAUSED_STATUSES if run_state(s) == "waiting"}
    assert reading_waiting == set(PARKED), (
        f"the pauses that read waiting are {sorted(reading_waiting)}, expected exactly "
        f"{sorted(PARKED)}: a `needs_` prefix would move needs_key and needs_you here")
    assert run_state("running") == "running"
    assert run_state("ok") == "ok" and run_state("ok:rate_limited") == "ok"
    assert run_state("refused") == "refused"
    for unlisted in ("error:rate_limited", "error:budget_exceeded", "boom"):
        assert run_state(unlisted) == "failed", f'{unlisted!r} fell out of every chip'
    assert run_state("cancelled") == "cancelled", "a stopped run is a thing the owner did, not a failure"
    for nothing in ("", "   ", None):
        assert run_state(nothing) == "unknown", f'{nothing!r} was reported as a failure'
    assert set(RUN_STATES) == {"waiting", "running", "ok", "refused", "cancelled", "failed", "unknown"}


def test_the_state_mapping_has_exactly_one_definition():
    """The SQL filter is built from `run_state` rather than from a CASE expression."""
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "core" / "runs" / "states.py").read_text(
        encoding="utf-8")
    filtering = (Path(__file__).resolve().parents[2] / "core" / "views" / "reads" / "runs.py").read_text(
        encoding="utf-8")
    # Aimed at the module that BUILDS the query, not at the one that owns the words.
    assert "case when" not in filtering.lower(), 'core/views/reads/runs.py has a second copy of the state mapping in SQL'
    assert 'run_state(row["status"]) == state' in filtering, 'the SQL filter must be built FROM `run_state`'
    assert "RUN_STATES" in source, "core/runs/states.py owns the words the filter is built from"


def test_the_events_filter_accepts_a_model(seeded_events_client):
    """One tuple entry."""
    client, auth = seeded_events_client
    body = client.get("/api/v1/events", headers=auth, params={"model": "qwen2.5:7b-instruct"}).json()
    assert body["total"] >= 1
    assert {row["model"] for row in body["events"]} == {"qwen2.5:7b-instruct"}

    none = client.get("/api/v1/events", headers=auth,
                      params={"model": "a-model-that-never-ran"}).json()
    assert none["total"] == 0, "an unmatched filter must narrow to nothing, not fall through"


def test_the_word_the_cli_prints_is_the_one_the_gate_decided(tmp_path, monkeypatch):
    """One decider, one word, and this is where the two halves are joined."""
    from core.security import admission as admission_mod
    from core.security import hoststore
    from hostd.routes.forward import how_priced

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    url = "https://api.freellm.example/v1"
    hoststore.grant("custom", url, approval_id=1, by="test", free=True)

    # The gate admits an unpriced model at this endpoint — that is the whole declaration —
    # and the word reported for the same call says why.
    _row, endpoint = admission_mod.assert_provider_admitted(
        "custom", model="a-model-nobody-priced", budget_remaining_usd=None, enrolled=True)
    assert how_priced("custom", endpoint) == "declared-free"

    # And the declaration is about THIS endpoint: another URL for the same slug is metered.
    assert how_priced("custom", "https://somewhere.else.example/v1") == "book"
    assert how_priced("custom", "http://127.0.0.1:11434/v1") == "on-machine"
