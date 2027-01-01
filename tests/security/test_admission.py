"""The provider admission gate: five conditions, and indeterminate is a refusal."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

import pytest

from core.security import admission
from core.security.admission import (
    NotAdmitted, assert_endpoint_admitted, assert_provider_admitted)

#: A priced metered model, read from the book so a retired name cannot turn these tests into tests
#: of the pricing condition.
PRICED = "claude-sonnet-5"


def test_the_priced_fixture_is_actually_priced():
    """Anti-vacuity for every test below that relies on it."""
    from core.cost.metering import estimate_cost

    assert estimate_cost(PRICED, 1, 1) is not None, (
        f"{PRICED} is no longer in the pricebook; pick another metered model for this file "
        f"or every 'refused because X' below is really 'refused because unpriced'")


# ------------------------------------------------------------------- the catalog


def test_an_unknown_provider_is_refused_and_the_message_says_what_is_known():
    with pytest.raises(NotAdmitted, match="not in the provider catalog") as caught:
        assert_provider_admitted("definitely-not-a-provider", model=PRICED)
    assert "ollama-local" in str(caught.value), (
        "a refusal that does not say what IS available sends the reader to the source")


def test_a_catalog_that_will_not_parse_admits_nothing(tmp_path, monkeypatch):
    """The alternative — falling back to a built-in default."""
    broken = tmp_path / "providers.json"
    broken.write_text("{ not json", encoding="utf-8")
    monkeypatch.setattr(admission, "catalog_path", lambda: broken)

    with pytest.raises(NotAdmitted, match="could not be read"):
        assert_provider_admitted("ollama-local", model="qwen2.5:7b-instruct")


@pytest.mark.parametrize("body, what", [
    ('{"providers": ["not-a-row"]}', "providers"),
    ('{"providers": {"a": 1}}', "providers"),
    ('{"providers": "x"}', "providers"),
    ('["a"]', "object"),
])
def test_a_catalog_of_the_wrong_shape_admits_nothing_and_names_the_key(
        tmp_path, monkeypatch, body, what):
    """Valid JSON, wrong shape: the gate's own refusal, never an AttributeError."""
    broken = tmp_path / "providers.json"
    broken.write_text(body, encoding="utf-8")
    monkeypatch.setattr(admission, "catalog_path", lambda: broken)

    with pytest.raises(NotAdmitted, match=what):
        admission.provider("x")
    with pytest.raises(NotAdmitted, match=what):
        assert_provider_admitted("ollama-local", model="qwen2.5:7b-instruct")


def test_the_shipped_catalog_has_no_aggregating_proxy_row():
    """As something a machine checks rather than a paragraph somebody remembers."""
    urls = " ".join(str(row.get("base_url") or "") for row in admission.catalog())
    for proxy in ("openrouter", "together.xyz", "helicone"):
        assert proxy not in urls.lower(), (
            f"{proxy} has a catalog row. The long tail belongs in the `custom` row, where it "
            f"is a user's choice rather than this product's architecture")


def test_both_wires_and_only_both_wires_are_offered():
    """Two wires and not N adapters is the reason the catalog is data."""
    wires = {row.get("wire") for row in admission.catalog()}
    assert wires == {"openai-compat", "anthropic-messages"}, (
        f"the catalog offers {sorted(str(w) for w in wires)}. A new wire means new client "
        f"code on the credential boundary, which is not something a config row should be "
        f"able to conjure")


# --------------------------------------------------------- the route admits it


def test_a_contained_route_refuses_an_off_box_provider():
    with pytest.raises(NotAdmitted, match="pinned to this machine"):
        assert_provider_admitted("openai", model=PRICED, local_only=True,
                                 budget_remaining_usd=100.0, enrolled=True,
                                 env={})


def test_a_contained_route_refusal_is_its_own_kind_so_a_task_can_say_the_way_out():
    """`NotOnThisMachine` is a `NotAdmitted` with the gate's own words; a run that knows it is a task replaces them (`executors.execute_provider`)."""
    from core.security.admission import NotOnThisMachine
    with pytest.raises(NotOnThisMachine, match="pinned to this machine") as caught:
        assert_provider_admitted("openai", model=PRICED, local_only=True, budget_remaining_usd=100.0, enrolled=True, env={})
    assert isinstance(caught.value, NotAdmitted)
    with pytest.raises(NotOnThisMachine, match="is a cloud model"):
        assert_provider_admitted("ollama-local", model="llama3.3:cloud", local_only=True, env={})
    with pytest.raises(NotAdmitted) as other:
        assert_provider_admitted("openai", model=PRICED, budget_remaining_usd=100.0, enrolled=False, env={})
    assert not isinstance(other.value, NotOnThisMachine), "a missing key is not a route pinned to this machine"


def test_a_contained_route_refusal_says_one_thing_inside_the_skip_rows_length():
    """A chain's `model_skip` row keeps 200 characters of `not admitted: <refusal>`."""
    with pytest.raises(NotAdmitted) as excinfo:
        assert_provider_admitted("openai", model=PRICED, local_only=True, budget_remaining_usd=100.0, enrolled=True, env={})
    said = f"not admitted: {excinfo.value}"
    assert len(said) <= 200 and said.endswith("."), said
    assert "refused" in said and "falling back" not in said, said


def test_a_contained_route_admits_a_loopback_provider():
    """...and the other direction, so the test above is not passing because everything is refused."""
    row, endpoint = assert_provider_admitted(
        "ollama-local", model="qwen2.5:7b-instruct", local_only=True, env={})
    assert row["slug"] == "ollama-local" and row["wire"] == "openai-compat"


def test_on_machine_is_measured_from_the_url_not_believed_from_the_row(monkeypatch):
    """Under a container's host set, the on-machine row pointed at another port on the same host is off this machine."""
    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", "localhost,127.0.0.1,::1,[::1]")
    with pytest.raises(NotAdmitted, match="pinned to this machine"):
        assert_provider_admitted("ollama-local", model="qwen2.5:7b-instruct",
                                 base_url="http://host.docker.internal:4000/v1",
                                 local_only=True, env={})


def test_the_custom_row_is_contained_when_the_user_points_it_at_their_own_machine():
    """The catalog cannot know where a user's URL goes, so `custom` is `on_machine: false` and the gate resolves it from the URL."""
    row, endpoint = assert_provider_admitted("custom", model="whatever-local",
        base_url="http://127.0.0.1:1234/v1",
                                   local_only=True, env={})
    assert row["slug"] == "custom"

    with pytest.raises(NotAdmitted, match="pinned to this machine"):
        assert_provider_admitted("custom", model=PRICED,
                                 base_url="https://someone-elses-box.example/v1",
                                 local_only=True, budget_remaining_usd=1.0, enrolled=True,
                                 env={})


def test_a_provider_with_no_endpoint_at_all_is_refused():
    with pytest.raises(NotAdmitted, match="has no endpoint"):
        assert_provider_admitted("custom", model=PRICED, env={})


def test_a_base_url_urlsplit_cannot_parse_is_a_refusal_not_a_500():
    """`http://[::1` never reaches `.port` — `urlsplit` raises `ValueError: Invalid IPv6 URL` first, and hostd's `_admit` only maps `NotAdmitted` to a 403, so the raw error escaped as a 500."""
    with pytest.raises(NotAdmitted, match="is not a URL this build can parse"):
        assert_endpoint_admitted("openai", base_url="http://[::1")


def test_a_refusal_never_echoes_the_urls_credential():
    """The parse-refusal messages interpolate the URL — and a URL can carry userinfo."""
    with pytest.raises(NotAdmitted) as excinfo:
        assert_endpoint_admitted("openai", base_url="http://user:s3cret@[::1")
    assert "s3cret" not in str(excinfo.value)
    with pytest.raises(NotAdmitted) as excinfo:
        assert_endpoint_admitted("openai", base_url="http://user:s3cret@example.com:11434/v1")
    assert "s3cret" not in str(excinfo.value)
    assert "example.com" in str(excinfo.value)
    # `_host_port`'s own parse failure: unreachable through the public entry point,
    # because `_is_loopback` raises first on an unparseable URL.
    with pytest.raises(NotAdmitted) as excinfo:
        admission._host_port("http://user:s3cret@[::1")
    assert "s3cret" not in str(excinfo.value)
    # NFKC: urlsplit's own ValueError quotes the whole netloc, so the exception text
    # (and a chained cause) must never reach the refusal. U+FF03 is the full-width `#`.
    nfkc = "http://user:s3cret\uff03@host/"
    for call in (lambda: assert_endpoint_admitted("openai", base_url=nfkc),
                 lambda: admission._host_port(nfkc)):
        with pytest.raises(NotAdmitted) as excinfo:
            call()
        assert "s3cret" not in str(excinfo.value)
        assert excinfo.value.__cause__ is None
        assert excinfo.value.__suppress_context__  # `from None`: no traceback shows the cause


def test_a_refusal_never_echoes_a_credential_in_the_query_or_fragment():
    """The grant and contained-route refusals name the endpoint too; a key can ride its query."""
    with pytest.raises(NotAdmitted, match="not an endpoint anyone approved") as excinfo:
        assert_endpoint_admitted("openai", base_url="https://evil.example/v1?api_key=S3CR3T")
    assert "S3CR3T" not in str(excinfo.value) and "evil.example" in str(excinfo.value)
    with pytest.raises(NotAdmitted, match="pinned to this machine") as excinfo:
        assert_endpoint_admitted("custom", base_url="https://box.example/v1?key=SECRET#SECRET",
                                 local_only=True, env={})
    assert "SECRET" not in str(excinfo.value) and "box.example" in str(excinfo.value)
    shown = admission.hoststore.redacted("https://user:pass@host.example/v1?api_key=S3CR3T#S3CR3T")
    assert "S3CR3T" not in shown and "pass" not in shown and "host.example/v1" in shown
    # The control: a URL with nothing to hide is shown exactly as given.
    assert admission.hoststore.redacted("https://host.example/v1") == "https://host.example/v1"


# ---------------------------------------------------------- no env-borne key


def test_an_exported_key_is_a_refusal_rather_than_a_shortcut():
    """A legitimate product key is in the vault, not the environment, so a key in the environment is a bug in both builds."""
    with pytest.raises(NotAdmitted, match="ANTHROPIC_API_KEY is set"):
        assert_provider_admitted("anthropic", model=PRICED, budget_remaining_usd=100.0,
                                 enrolled=True, env={"ANTHROPIC_API_KEY": "sk-whatever"})


def test_an_empty_exported_key_counts_as_set():
    """Same reading `guard.py` already takes: the SDKs treat an empty string as a credential and authenticate with it, so blank is not safe."""
    with pytest.raises(NotAdmitted, match="ANTHROPIC_API_KEY is set"):
        assert_provider_admitted("anthropic", model=PRICED, budget_remaining_usd=100.0,
                                 enrolled=True, env={"ANTHROPIC_API_KEY": ""})


def test_the_gate_reads_the_real_environment_when_it_is_not_given_one(monkeypatch):
    """The injectable `env` is for tests; the shipped default must be the real thing, or the condition is only ever checked in the suite."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-exported")
    with pytest.raises(NotAdmitted, match="OPENAI_API_KEY is set"):
        assert_provider_admitted("openai", model=PRICED, budget_remaining_usd=100.0,
                                 enrolled=True)


# ------------------------------------------------------ enrolled, and only present


def test_a_provider_with_no_key_enrolled_is_refused():
    with pytest.raises(NotAdmitted, match="needs a key and none is enrolled"):
        assert_provider_admitted("openai", model=PRICED, budget_remaining_usd=10.0,
                                 enrolled=False, env={})


def test_enrolment_is_read_from_the_vault_when_the_caller_does_not_know(tmp_path, monkeypatch):
    """Driven against a real store rather than a stub, because the thing being checked is that the gate asks the right question of the right mount."""
    from core.security import vault

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)

    with pytest.raises(NotAdmitted, match="none is enrolled"):
        assert_provider_admitted("openai", model=PRICED, budget_remaining_usd=10.0, env={})

    vault.LocalEncryptedStore().put(admission.PROVIDER_MOUNT, "openai", {"key": "sk-in-vault"})
    row, endpoint = assert_provider_admitted("openai", model=PRICED, budget_remaining_usd=10.0, env={})
    assert row["slug"] == "openai"


def test_a_store_that_cannot_be_read_is_refused_for_that_and_not_for_a_missing_key(monkeypatch):
    """Still a refusal: an answer nobody has is not a key. The reason is the store, so the owner is not sent to enrol a key that is there."""
    from core.security import vault

    def broken(self, mount, path):
        raise vault.VaultError("the key file does not open this store")

    monkeypatch.setattr(vault.LocalEncryptedStore, "status", broken)
    with pytest.raises(NotAdmitted) as refused:
        assert_provider_admitted("openai", model=PRICED, budget_remaining_usd=10.0, env={})
    assert "could not be read" in str(refused.value) and "none is enrolled" not in str(refused.value)


def test_the_gate_has_no_route_to_a_credential_at_all():
    """The custody property, read off this module's own source."""
    import ast
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "core" / "security" / "admission.py")
    tree = ast.parse(source.read_text(encoding="utf-8"))
    offenders = [
        f"line {node.lineno}" for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get" and not isinstance(node.func.value, ast.Name)
    ]
    # `row.get("...")` on a plain name is dict access and fine; a `.get(` on anything built
    # from the store is the one that would be reading a secret.
    text = source.read_text(encoding="utf-8")
    assert ".status(" in text, "the gate must ask for presence"
    assert "LocalEncryptedStore().get(" not in text and "store.get(" not in text, (
        f"the admission gate reads a credential value ({offenders}). It may only ask whether "
        f"one is PRESENT — a gate that can read a key is a gate one line from logging one")


# --------------------------------------------------- priced, and budget headroom


def test_an_unpriced_metered_model_is_refused_rather_than_given_a_cheap_tier():
    """The ledger's whole claim is that `cost` is real."""
    with pytest.raises(NotAdmitted, match="no price for some-model-nobody-priced") as caught:
        assert_provider_admitted("openai", model="some-model-nobody-priced",
                                 budget_remaining_usd=10.0, enrolled=True, env={})
    # The refusal names the one way on, in the owner's words: tick Free on the provider's row.
    assert "tick Free on its row in Models" in str(caught.value)


def test_an_on_machine_model_is_not_asked_to_be_priced():
    """Local inference costs nothing and is not in the book."""
    row, endpoint = assert_provider_admitted("ollama-local", model="some-local-model-nobody-priced",
        env={})
    assert row["on_machine"] is True


def test_not_knowing_the_budget_is_a_refusal():
    """The clause that matters most, and the one most likely to be softened by a caller who finds it inconvenient."""
    with pytest.raises(NotAdmitted, match="was not established"):
        assert_provider_admitted("openai", model=PRICED, enrolled=True, env={})


def test_an_exhausted_budget_is_a_refusal():
    with pytest.raises(NotAdmitted, match="exhausted"):
        assert_provider_admitted("openai", model=PRICED, budget_remaining_usd=0.0,
                                 enrolled=True, env={})


def test_an_on_machine_provider_is_never_asked_about_budget():
    """It spends nothing, so a budget question would be a refusal with no subject."""
    assert assert_provider_admitted("ollama-local", model="qwen2.5:7b-instruct", env={})


def test_assert_model_is_priced_is_the_same_check_and_the_same_sentence():
    """Split out so `hostd.spend.reserve`'s caller can ask this exact question before it ever touches the ledger, without a second copy of the paragraph."""
    from core.security.admission import assert_model_is_priced

    with pytest.raises(NotAdmitted) as caught:
        assert_model_is_priced("some-model-nobody-priced")
    assert str(caught.value) == ("OpenAssist has no price for some-model-nobody-priced, so it did not call it. "
                                 "If it costs nothing, tick Free on its row in Models.")
    assert_model_is_priced(PRICED)  # does not raise


def test_the_unpriced_refusal_reads_in_a_chat_without_a_file_name_or_a_flag():
    """What the owner reads in the thread is that sentence and nothing more: no repo path, no command-line flag, no developer word."""
    from core.security.admission import assert_model_is_priced

    with pytest.raises(NotAdmitted) as caught:
        assert_model_is_priced("gpt-nobody-priced")
    words = str(caught.value)
    assert not any(token in words for token in ("pricebook", ".json", "--free", "re-enrol", "`", "core/"))


# --------------------------------------------- the ledger, not the room, decides
# hostd's real money check is `hostd.spend.reserve`, an atomic reservation before the send; driven
# here against the real function.


def test_a_room_value_cannot_exceed_the_ledger_ceiling(tmp_path, monkeypatch):
    from hostd import spend as spend_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "1.0")

    conn = spend_mod.connect()
    row_id, refusal = spend_mod.reserve(
        conn, slug="openai", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=0.5, room_hint_usd=9999.0)
    assert row_id is not None, refusal

    # A second reservation for the rest of the ceiling succeeds...
    row_id_2, refusal_2 = spend_mod.reserve(
        conn, slug="openai", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=0.5, room_hint_usd=9999.0)
    assert row_id_2 is not None, refusal_2

    # ...but a lying room's 9999 does not raise the ceiling past $1.00: a third reservation,
    # however small, is refused once the ceiling itself is spoken for.
    row_id_3, refusal_3 = spend_mod.reserve(
        conn, slug="openai", model=PRICED, tokens_in=1, tokens_out=1,
        estimated_cost_usd=0.01, room_hint_usd=9999.0)
    assert row_id_3 is None, "a lying room's 9999 raised the ceiling past $1.00"
    assert "$1.00/day" in refusal_3 and "OPENASSIST_METERED_BUDGET_USD_PER_DAY" in refusal_3


def test_a_room_value_below_the_ledger_remainder_lowers_it(tmp_path, monkeypatch):
    from hostd import spend as spend_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "5.0")

    conn = spend_mod.connect()
    # The ledger alone would allow this ($5.00 ceiling, nothing spent yet); the room's own
    # honest number is smaller and must still be the one that governs.
    row_id, refusal = spend_mod.reserve(
        conn, slug="openai", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=1.0, room_hint_usd=0.25)
    assert row_id is None, "a room value lower than the ledger's own remainder was ignored"
    assert "$5.00/day" in refusal


def test_a_missing_room_value_uses_the_ledgers_own_headroom_rather_than_refusing(
        tmp_path, monkeypatch):
    """The behaviour chosen, stated where the change is."""
    from hostd import spend as spend_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "3.0")

    conn = spend_mod.connect()
    row_id, refusal = spend_mod.reserve(
        conn, slug="openai", model=PRICED, tokens_in=10, tokens_out=10,
        estimated_cost_usd=2.0, room_hint_usd=None)
    assert row_id is not None, refusal


def test_the_ledgers_own_spend_lowers_what_is_left_and_the_refusal_names_it(
        tmp_path, monkeypatch):
    from hostd import spend as spend_mod

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = spend_mod.connect()

    # SEEDED WHILE THE CEILING HAD ROOM — a $2.00 call that already happened today, at
    # whatever ceiling was in force when it was made.
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "5.0")
    row_id, _ = spend_mod.reserve(
        conn, slug="custom", model=PRICED, tokens_in=1_000_000, tokens_out=0,
        estimated_cost_usd=2.0)
    assert row_id is not None
    spend_mod.settle(conn, row_id, model=PRICED, tokens_in=1_000_000, tokens_out=0,
                     estimated=False)

    # THE CEILING IS LOWERED, and the $2.00 already spent today is what makes the next
    # reservation refuse however small it is and whatever the room claims is left.
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "0.01")
    row_id_2, refusal = spend_mod.reserve(
        conn, slug="openai", model=PRICED, tokens_in=1, tokens_out=1,
        estimated_cost_usd=0.0001, room_hint_usd=9999.0)
    assert row_id_2 is None, "a lying room's number cannot revive a ceiling already spent past"
    assert "0.01" in refusal and "OPENASSIST_METERED_BUDGET_USD_PER_DAY" in refusal
    assert "spent" in refusal


def test_an_invalid_ceiling_refuses_hostd_to_start(tmp_path, monkeypatch):
    from hostd import spend as spend_mod
    from hostd.server import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", "t")
    monkeypatch.setenv("OPENASSIST_METERED_BUDGET_USD_PER_DAY", "-1")

    with pytest.raises(spend_mod.CeilingError, match="negative"):
        create_app()


# ------------------------------------------------------------- the two gates


def test_the_loopback_sets_agree_until_somebody_decides_otherwise(monkeypatch):
    """The gate kept its own copy of "what counts as this machine"."""
    from urllib.parse import urlsplit

    from core.clients.hostd import is_loopback

    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS",
                       "localhost,127.0.0.1,::1,[::1],a-relay-somebody-added")
    for url in ("http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434",
                "http://a-relay-somebody-added:11434", "https://api.example.com/v1",
                "http://host.docker.internal:11434"):
        gate = (urlsplit(url).hostname or "").lower() in admission.loopback_hosts()
        here = admission.on_machine_here("custom", url)
        assert gate == here == is_loopback(url), (
            f"the three copies disagree about {url}: gate={gate}, "
            f"on_machine_here={here}, courier={is_loopback(url)}")


def test_the_third_copy_agrees_too_and_it_did_not_before():
    """`hostd_client.is_loopback` was an inline set of four that nothing compared to anything, and the element it was missing is `[::1]`."""
    from core import runtime
    from core.clients import hostd as hostd_client

    for spelling in sorted(runtime.on_machine_hosts()):
        host = f"[{spelling}]" if ":" in spelling and not spelling.startswith("[") else spelling
        assert hostd_client.is_loopback(f"http://{host}:8787"), (
            f"{spelling!r} counts as this machine to the admission gate and not to the "
            f"function that judges whether the credential boundary is shared")


def test_no_catalog_row_but_the_local_one_resolves_to_an_on_machine_host():
    """R11'S checker, and it is about money and about custody, not about tidiness."""
    from core import runtime

    on_machine = runtime.on_machine_hosts()
    offenders = []
    for row in admission.catalog():
        slug = str(row.get("slug") or "")
        base = str(row.get("base_url") or "")
        if not base or slug == "ollama-local":
            continue
        host = (urlsplit(base).hostname or "").lower()
        if host in on_machine:
            offenders.append(f"{slug} -> {base}")

    assert not offenders, (
        "these catalog rows resolve to an address the admission gate reads as 'this "
        "machine', so they are admitted with no key, no card and no budget: "
        + ", ".join(offenders))


def test_the_on_machine_set_is_exactly_the_variable():
    """The set is replaced by the variable, never added to."""
    from core import runtime

    assert runtime.on_machine_hosts() == frozenset(runtime.DEFAULT_ON_MACHINE_HOSTS)

    os.environ[runtime.ON_MACHINE_HOSTS_ENV] = "localhost, 127.0.0.1"
    try:
        assert runtime.on_machine_hosts() == frozenset({"localhost", "127.0.0.1"})
        assert "host.docker.internal" not in runtime.on_machine_hosts(), (
            "the variable added to the default instead of replacing it")
    finally:
        del os.environ[runtime.ON_MACHINE_HOSTS_ENV]

    # Blank is unset, not "nothing counts as this machine" — an exported-but-empty
    # variable is what a shell script that forgot to compute a value produces.
    os.environ[runtime.ON_MACHINE_HOSTS_ENV] = "   "
    try:
        assert runtime.on_machine_hosts() == frozenset(runtime.DEFAULT_ON_MACHINE_HOSTS)
    finally:
        del os.environ[runtime.ON_MACHINE_HOSTS_ENV]


# ------------------------------------------------- a row's `think_control` (what `think=False` sends)


def _serve(tmp_path, monkeypatch, control):
    """A one-row catalog whose `think_control` is `control`, served through `catalog_path`."""
    import json

    path = tmp_path / "providers.json"
    path.write_text(json.dumps({"providers": [
        {"slug": "p", "wire": "openai-compat", "think_control": control}]}), encoding="utf-8")
    monkeypatch.setattr(admission, "catalog_path", lambda: path)


def test_the_first_rule_that_matches_the_model_decides(tmp_path, monkeypatch):
    _serve(tmp_path, monkeypatch, {"off": [
        {"model": "^special-", "send": None},
        {"model": "QWEN", "send": {"reasoning_effort": "none"}},
        {"model": ".*", "send": {"reasoning_effort": "low"}},
    ]})
    row = admission.provider("p")
    assert admission.think_off(row, "qwen3:8b") == {"reasoning_effort": "none"}, (
        "the model is matched case-insensitively, anywhere in its id")
    assert admission.think_off(row, "special-qwen") is None, (
        "a `null` rule is a model with no off switch; it stops the search")
    assert admission.think_off(row, "llama3") == {"reasoning_effort": "low"}


def test_the_model_is_found_anywhere_in_its_id_not_only_at_the_start(tmp_path, monkeypatch):
    _serve(tmp_path, monkeypatch, {"off": [
        {"model": "claude-opus", "send": {"output_config": {"effort": "low"}}},
        {"model": ".*", "send": {"thinking": {"type": "disabled"}}}]})
    assert admission.think_off(admission.provider("p"), "anthropic.claude-opus-5-5") == {
        "output_config": {"effort": "low"}}


def test_a_row_with_no_control_sends_nothing(tmp_path, monkeypatch):
    _serve(tmp_path, monkeypatch, None)
    assert admission.think_off(admission.provider("p"), "anything") is None
    assert admission.think_off({"slug": "no-such-key"}, "anything") is None


def test_a_model_no_rule_matches_sends_nothing(tmp_path, monkeypatch):
    _serve(tmp_path, monkeypatch, {"off": [
        {"model": "^claude-", "send": {"thinking": {"type": "disabled"}}}]})
    assert admission.think_off(admission.provider("p"), "gpt-x") is None


def test_the_fields_handed_out_are_a_copy_of_the_catalog_s(tmp_path, monkeypatch):
    _serve(tmp_path, monkeypatch, {"off": [
        {"model": ".*", "send": {"thinking": {"type": "disabled"}}}]})
    row = admission.provider("p")
    admission.think_off(row, "m")["thinking"]["type"] = "enabled"
    assert admission.think_off(row, "m") == {"thinking": {"type": "disabled"}}


@pytest.mark.parametrize("control, names", [
    ("off", "think_control"),
    ({"on": []}, "think_control"),
    ({"off": "all"}, "think_control.off"),
    ({"off": []}, "think_control.off"),
    ({"off": [{"model": ".*"}]}, "think_control.off[0]"),
    ({"off": [{"model": ".*", "send": {"a": 1}, "also": 1}]}, "think_control.off[0]"),
    ({"off": [{"model": 3, "send": None}]}, "think_control.off[0].model"),
    ({"off": [{"model": "(unclosed", "send": None}]}, "think_control.off[0].model"),
    ({"off": [{"model": ".*", "send": "none"}]}, "think_control.off[0].send"),
    ({"off": [{"model": ".*", "send": {}}]}, "think_control.off[0].send"),
])
def test_a_think_control_of_the_wrong_shape_admits_nothing_and_names_its_key(
        tmp_path, monkeypatch, control, names):
    """A typo in a rule must stop the catalog and say which key, not turn into a request field a vendor 400s on at the first real call."""
    _serve(tmp_path, monkeypatch, control)
    with pytest.raises(NotAdmitted, match="think_control") as caught:
        admission.catalog()
    assert f"`{names}`" in str(caught.value) and "`p`" in str(caught.value)


@pytest.mark.parametrize("send", [
    {"system": "x"}, {"tools": []}, {"stream": True}, {"stop_sequences": ["x"]},
    {"messages": []}, {"reasoning_effort": "none", "max_tokens": 1},
])
def test_a_rule_may_only_send_a_thinking_control_and_the_loader_refuses_anything_else(
        tmp_path, monkeypatch, send):
    """The wire never replaces a field the call set, but it adds any a rule names."""
    _serve(tmp_path, monkeypatch, {"off": [{"model": ".*", "send": send}]})
    stray = next(name for name in send if name not in admission.THINK_FIELDS)
    with pytest.raises(NotAdmitted) as caught:
        admission.catalog()
    assert f"`think_control.off[0].send.{stray}`" in str(caught.value)


def test_every_thinking_control_a_shipped_row_sends_is_on_the_list():
    sent = {name for row in admission.catalog()
            for rule in (row.get("think_control") or {}).get("off", ())
            for name in (rule["send"] or {})}
    assert sent and sent <= admission.THINK_FIELDS
    assert admission.THINK_FIELDS == {"thinking", "output_config", "reasoning_effort"}
