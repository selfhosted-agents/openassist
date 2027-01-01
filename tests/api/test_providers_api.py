"""`/api/v1/providers` end to end — the round trip rung 1a is finished by."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.clients import hostd as hostd_mod
from core.inference import listing as listing_mod
from core.inference import modelcache as modelcache_mod
from core.inference import ollama_reach
from core.security import admission as admission_mod
from core.security import hoststore
from tests.doubles import shown

TOKEN = "providers-api-test-token"
URL = "https://api.groq.com/openai/v1"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    return TestClient(create_app(db_path))


def _auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def _row(client, slug: str) -> dict:
    body = client.get("/api/v1/providers", headers=_auth()).json()
    return next(r for r in body["providers"] if r["slug"] == slug)


def test_the_listing_asks_hostd_what_is_held_once_and_not_once_per_row(client, monkeypatch):
    """The Models page polls this; hostd answers each ask from its vault, and a row per ask is a poll multiplied by the catalog."""
    asked = []

    def held(**_kw):
        asked.append(1)
        return {"custom": {"enrolled": True}, "openai": {"enrolled": False}}

    monkeypatch.setattr(hostd_mod, "providers_held", held)
    body = client.get("/api/v1/providers", headers=_auth()).json()["providers"]

    assert len([r for r in body if r["needs_key"]]) > 3, "control: the catalog has several rows that need a key"
    assert len(asked) == 1, f"hostd was asked {len(asked)} times for one listing"
    assert {r["slug"]: r["has_key"] for r in body if r["slug"] in ("custom", "openai")} == {"custom": True, "openai": False}


def test_a_hostd_that_does_not_answer_reads_as_no_key_held_in_one_ask(client, monkeypatch):
    asked = []

    def down(**_kw):
        asked.append(1)
        raise hostd_mod.HostdUnavailable("credentials is not answering")

    monkeypatch.setattr(hostd_mod, "providers_held", down)
    body = client.get("/api/v1/providers", headers=_auth()).json()["providers"]

    assert len(asked) == 1
    assert not [r for r in body if r["needs_key"] and r["has_key"]]


def test_the_whole_arc_from_typing_a_url_to_forgetting_it(client, monkeypatch,
                                                          credentials_process, no_network):
    """ENROL → CARD → TAP → GRANTED → ANSWERS → FORGOTTEN, in one test on purpose."""
    # Nothing yet: `custom` ships with a null `base_url` because the URL is the user's.
    assert _row(client, "custom")["state"] == "needs-endpoint"

    enrolled = client.post("/api/v1/providers/custom/enrol",
                           json={"key": "sk-not-a-real-key", "base_url": URL + "/"},
                           headers=_auth())
    assert enrolled.status_code == 200, enrolled.text
    got = enrolled.json()
    assert got["key_stored"] is True, "the key half is immediate — it widens nothing"
    assert got["base_url"] == URL, "the trailing slash was normalised at the door"
    assert "sk-not-a-real-key" not in enrolled.text, 'the enrol response echoed the key back'
    approval_id = got["approval"]
    assert isinstance(approval_id, int)

    # THE KEY IS IN AND THE ENDPOINT IS NOT. This is the state the asymmetry exists to
    # produce, and the one a reader is most likely to assume cannot happen.
    assert _row(client, "custom")["has_key"] is True
    assert hoststore.endpoint_for("custom") is None
    with pytest.raises(admission_mod.NotAdmitted, match="not an endpoint anyone approved"):
        admission_mod.assert_endpoint_admitted("custom", base_url=URL, enrolled=True)

    card = client.get(f"/api/v1/approvals/{approval_id}", headers=_auth()).json()
    assert "api.groq.com" in card["input_digest"], 'the card must show the host'

    # THE VENDOR STUB GOES IN BEFORE THE TAP, and that is necessary because approving an
    # endpoint asks it what it serves.
    monkeypatch.setattr(listing_mod, "list_models", lambda slug, **kw: {
        "provider": slug, "wire": "openai-compat", "models": [{"id": "llama-3.3-70b"}, {"id": "llama-3.1-8b"}]})

    decided = client.post(f"/api/v1/approvals/{approval_id}/decide",
                          json={"content_sha256": shown(client, approval_id), "decision": "approve"}, headers=_auth())
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "granted"

    assert hoststore.endpoint_for("custom") == URL
    row, endpoint = admission_mod.assert_endpoint_admitted("custom", enrolled=True)
    assert endpoint == URL and row["slug"] == "custom"

    after = _row(client, "custom")
    assert after["state"] == "ready"
    assert after["base_url"] == URL
    assert after["endpoint_source"] == "approved", (
        "the screen cannot tell a shipped endpoint from one somebody approved on Tuesday, "
        "and the second is the one that gets revoked")

    # It answers, through the vendor stub installed above the tap.
    listed = client.get("/api/v1/providers/custom/models", headers=_auth())
    assert listed.status_code == 200
    assert listed.json()["cached"] == 2
    assert modelcache_mod.models_for("custom") == ("llama-3.1-8b", "llama-3.3-70b")

    # `credentials_process` is a real hostd holding a real (fake) key, and every hop above is in-process — so
    # the only way a socket gets dialled here is if something walked out to the vendor.
    assert not no_network, f'this test dialled {no_network!r}; the suite is not supposed to leave the machine'

    forgotten = client.delete("/api/v1/providers/custom", headers=_auth())
    assert forgotten.status_code == 200
    assert forgotten.json() == {"slug": "custom", "key_forgotten": True,
                                "endpoint_forgotten": True,
                                "note": "forgotten — enrol again to use it"}
    # ALL THREE, not two.
    assert hoststore.endpoint_for("custom") is None
    assert modelcache_mod.models_for("custom") == ()
    assert _row(client, "custom")["state"] == "needs-endpoint"
    with pytest.raises(admission_mod.NotAdmitted):
        admission_mod.assert_endpoint_admitted("custom", base_url=URL, enrolled=True)


def test_a_denied_card_grants_nothing_and_leaves_the_key(client, credentials_process,
                                                        no_network):
    """The other half of the tap."""
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-nope", "base_url": URL}, headers=_auth()).json()
    assert not no_network, f"enrolling an unapproved endpoint dialled {no_network!r}"
    denied = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                         json={"decision": "deny"}, headers=_auth())
    assert denied.status_code == 200
    assert denied.json()["decision"] == "denied"
    assert hoststore.endpoint_for("custom") is None
    assert _row(client, "custom")["has_key"] is True


def test_a_row_says_its_address_was_not_allowed_after_a_no_and_not_after_a_yes(client, credentials_process, no_network, monkeypatch):
    """The row's `endpoint_denied` is the owner's last answer to its address card, so the screen can say "not allowed" rather than "no address yet"."""
    _hostd_serving(monkeypatch, ["stub-large"])  # an approval lists the endpoint's models; this one answers here
    assert _row(client, "custom")["endpoint_denied"] is False, "control: a provider nobody asked about is not denied"
    filed = client.post("/api/v1/providers/custom/enrol", json={"key": "sk-nope", "base_url": URL}, headers=_auth()).json()
    assert _row(client, "custom")["endpoint_denied"] is False, "a card still waiting is not a no"
    client.post(f"/api/v1/approvals/{filed['approval']}/decide", json={"decision": "deny"}, headers=_auth())
    assert _row(client, "custom")["endpoint_denied"] is True
    assert _row(client, "openai")["endpoint_denied"] is False, "another provider's row is not touched"
    again = client.post("/api/v1/providers/custom/enrol", json={"base_url": URL}, headers=_auth()).json()
    client.post(f"/api/v1/approvals/{again['approval']}/decide",
                json={"content_sha256": shown(client, again["approval"]), "decision": "approve"}, headers=_auth())
    assert _row(client, "custom")["endpoint_denied"] is False, "an address the owner then allowed is not one that was refused"
    assert not no_network, f"this test dialled {no_network!r}"


def test_the_card_for_a_host_a_provider_already_points_at_does_not_call_it_unused(client, credentials_process, no_network, monkeypatch):
    _hostd_serving(monkeypatch, ["stub-large"])  # an approval lists the endpoint's models; this one answers here
    def lines(slug):
        filed = client.post(f"/api/v1/providers/{slug}/enrol", json={"key": "sk-x", "base_url": URL}, headers=_auth()).json()
        card = next(c for c in client.get("/api/v1/approvals", headers=_auth()).json() if c["id"] == filed["approval"])
        return filed["approval"], card["lines"]

    first, said = lines("custom")
    assert said["why"] == "Questions would go to a host you haven't used"
    client.post(f"/api/v1/approvals/{first}/decide", json={"content_sha256": shown(client, first), "decision": "approve"}, headers=_auth())
    second, said = lines("freellmapi")
    assert said["why"] == "Another provider already points at this host"
    assert "haven't used" not in " ".join(said.values())
    client.post(f"/api/v1/approvals/{second}/decide", json={"decision": "deny"}, headers=_auth())
    # The same provider saving a changed declaration on its own host is told it is that provider's.
    again = client.post("/api/v1/providers/custom/enrol", json={"base_url": URL, "free": True}, headers=_auth()).json()
    card = next(c for c in client.get("/api/v1/approvals", headers=_auth()).json() if c["id"] == again["approval"])
    assert card["lines"]["why"] == "This provider already points at this host"
    assert not no_network, f"this test dialled {no_network!r}"


def test_the_card_compares_the_port_too_so_a_second_program_on_a_known_host_is_not_called_known(client, credentials_process, no_network, monkeypatch):
    """A second local server and FreeLLMAPI both answer on host.docker.internal, on their own ports: a card for a new port on a host another provider uses is a new address."""
    _hostd_serving(monkeypatch, ["stub-large"])

    def why(slug, url):
        filed = client.post(f"/api/v1/providers/{slug}/enrol", json={"key": "sk-x", "base_url": url}, headers=_auth()).json()
        card = next(c for c in client.get("/api/v1/approvals", headers=_auth()).json() if c["id"] == filed["approval"])
        return filed["approval"], card["lines"]["why"]

    first, said = why("freellmapi", "http://host.docker.internal:3001/v1")
    assert said == "Questions would go to a host you haven't used"
    client.post(f"/api/v1/approvals/{first}/decide", json={"content_sha256": shown(client, first), "decision": "approve"}, headers=_auth())
    same, said = why("custom", "http://host.docker.internal:3001/v1")
    assert said == "Another provider already points at this host", "control: the same host and port is known"
    client.post(f"/api/v1/approvals/{same}/decide", json={"decision": "deny"}, headers=_auth())
    _, said = why("custom", "http://host.docker.internal:8765/v1")
    assert said == "Questions would go to a host you haven't used", "a second port on the same host is a new address"
    assert not no_network, f"this test dialled {no_network!r}"


def test_a_failing_endpoints_words_end_in_one_full_stop_even_when_they_already_end_in_one(client, fake_hostd):
    import httpx2

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(500, json={"error": {"message": "The model is loading."}}))
    said = client.get("/api/v1/providers/ollama-local/models", headers=_auth()).json()["detail"]
    assert said.endswith("It said: \u201cThe model is loading.\u201d") and not said.endswith("\u201d.")


def test_the_card_for_a_host_the_catalog_ships_for_another_provider_does_not_call_it_unused_until_that_provider_is_moved(client, credentials_process, no_network, monkeypatch):
    """OpenAI ships api.openai.com, so Custom pointed at it is a second provider on a host the owner already uses: no approved address needed. An approved address wins over the shipped one."""
    _hostd_serving(monkeypatch, ["stub-large"])

    def why(slug, url):
        filed = client.post(f"/api/v1/providers/{slug}/enrol", json={"key": "sk-x", "base_url": url}, headers=_auth()).json()
        card = next(c for c in client.get("/api/v1/approvals", headers=_auth()).json() if c["id"] == filed["approval"])
        return filed["approval"], card["lines"]["why"]

    first, said = why("custom", "https://api.openai.com/v1")
    assert said == "Another provider already points at this host"
    client.post(f"/api/v1/approvals/{first}/decide", json={"decision": "deny"}, headers=_auth())
    _, said = why("custom", "https://box.example/v1")
    assert said == "Questions would go to a host you haven't used", "control: a host no row points at is new"

    moved, _ = why("openai", "https://other.example/v1")
    client.post(f"/api/v1/approvals/{moved}/decide", json={"content_sha256": shown(client, moved), "decision": "approve"}, headers=_auth())
    _, said = why("freellmapi", "https://api.openai.com/v1")
    assert said == "Questions would go to a host you haven't used", "OpenAI's approved address is other.example now, so api.openai.com is nobody's"
    _, said = why("anthropic", "https://other.example/v1")
    assert said == "Another provider already points at this host"
    assert not no_network, f"this test dialled {no_network!r}"


def _hostd_serving(monkeypatch, names, *, fail: bool = False) -> list[str]:
    """Answer the provider listing from here; every other call reaches the real one."""
    asked: list[str] = []

    def _list(slug, **kw):
        asked.append(slug)
        if fail:
            raise hostd_mod.HostdUnavailable("credentials is not answering")
        return {"models": [{"id": name} for name in names]}

    monkeypatch.setattr(listing_mod, "list_models", _list)
    return asked


def test_enrolling_a_key_fills_the_picker_without_a_second_press(client, monkeypatch,
                                                                 credentials_process):
    """A past defect: a key enrolled through the screen, a reload."""
    asked = _hostd_serving(monkeypatch, ["stub-large", "stub-small"])

    out = client.post("/api/v1/providers/custom/enrol",
                      json={"key": "sk-real"}, headers=_auth()).json()

    assert out["key_stored"] is True
    assert out["models_cached"] == 2, "enrolment did not fill the list the picker reads"
    assert asked == ["custom"]
    assert list(modelcache_mod.models_for("custom")) == ["stub-large", "stub-small"]


def test_an_endpoint_still_waiting_for_its_card_enrols_anyway(client, credentials_process,
                                                              no_network):
    """The listing is refused until the endpoint is approved, which is what the card is FOR."""
    out = client.post("/api/v1/providers/custom/enrol",
                      json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()

    assert out["key_stored"] is True
    assert out["approval"] is not None
    assert out["models_cached"] is None, 'a provider that could not be asked reported a count'
    assert not no_network, f"the enrol dialled {no_network!r} for an unapproved endpoint"


def test_approving_the_endpoint_fills_the_picker_too(client, monkeypatch,
                                                     credentials_process, no_network):
    """The tap is the first moment the list can be had, because the card is what was blocking the question."""
    # No stub before the tap: the real hostd refuses the listing for an unapproved endpoint,
    # which is why the cache is empty here.
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()
    assert not modelcache_mod.models_for("custom")
    assert not no_network, f"the enrol dialled {no_network!r} before anything was approved"

    asked = _hostd_serving(monkeypatch, ["stub-large"])
    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed['approval']), "decision": "approve"}, headers=_auth()).json()

    assert decided["decision"] == "approved"
    assert asked == ["custom"], "approving an endpoint did not ask it what it serves"
    assert list(modelcache_mod.models_for("custom")) == ["stub-large"]
    assert "It lists 1 model and it is in the pickers now." in decided["output"], (
        f"the sentence a person reads says {decided['output']!r}")


def test_the_console_answers_while_an_approved_endpoint_lists_its_models(client, tmp_path, monkeypatch, credentials_process):
    """The vault's proxy restarts to take a new host (`hostd.proxylist.SETTLE_S`), so the listing outwaits that, off the event loop and with no
    write held open on the database."""
    import asyncio
    import contextlib
    import sqlite3
    import threading

    import httpx

    from hostd.proxylist import SETTLE_S

    filed = client.post("/api/v1/providers/custom/enrol", json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()
    sha, asked, answered, waits = shown(client, filed["approval"]), threading.Event(), threading.Event(), []

    def listing(slug, *, timeout):
        waits.append(timeout)
        asked.set()
        return 3 if answered.wait(5) else None                            # None: the console said nothing until this gave up

    monkeypatch.setattr(modelcache_mod, "refresh_models", listing)

    async def tap_and_look():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app), base_url="http://127.0.0.1", headers=_auth()) as door:
            tap = asyncio.create_task(door.post(f"/api/v1/approvals/{filed['approval']}/decide", json={"content_sha256": sha, "decision": "approve"}))
            await asyncio.to_thread(asked.wait, 5)
            other = await door.get("/api/v1/approvals")
            with contextlib.closing(sqlite3.connect(tmp_path / "openassist.db", timeout=0.2)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                writer.rollback()
            answered.set()
            return other.status_code, (await tap).json()

    status, decided = asyncio.run(tap_and_look())
    assert status == 200 and decided["status"] == "granted"
    assert "It lists 3 models, and they are in the pickers now." in decided["output"], "the page was held until the listing gave up"
    assert waits[0] > SETTLE_S + 1, "the listing ends before the vault has sent it"


def test_a_provider_that_will_not_answer_does_not_fail_the_approval(client, monkeypatch,
                                                                    credentials_process):
    """The grant is the person's decision and is already recorded."""
    _hostd_serving(monkeypatch, [], fail=True)
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()
    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed['approval']), "decision": "approve"}, headers=_auth()).json()

    assert decided["decision"] == "approved"
    assert hoststore.endpoint_for("custom") is not None


@pytest.mark.parametrize("body,expected", [
    # A null body: benign, and the reason the parse reads `(answer or {})` at all.
    (None, 0),
    # The two shapes that RAISE in the parse, which is what the try is placed around.
    ({"models": ["bare-string"]}, None),
    ([{"id": "x"}], None),
])
def test_an_odd_answer_from_credentials_is_not_a_crash(monkeypatch, tmp_path, body, expected):
    """The listing does no shape check on what a 200 decoded to."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(listing_mod, "list_models", lambda *a, **kw: body)

    assert modelcache_mod.refresh_models("custom") == expected


def test_a_tap_survives_an_odd_answer_and_stays_granted(client, credentials_process,
                                                        monkeypatch, no_network):
    """The same thing where it costs something: the route the person is waiting on."""
    # Stubbed AHEAD of the enrol: that call fetches too now, and until the tap the endpoint is
    # ungranted, so the only thing between `Bearer sk-real` and a vendor is the admission gate.
    monkeypatch.setattr(listing_mod, "list_models", lambda *a, **kw: {"models": ["bare-string"]})
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()

    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed['approval']), "decision": "approve"}, headers=_auth())

    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "granted"
    assert "It lists" not in decided.json()["output"], 'a listing that could not be read was reported as one'
    assert not no_network, f"the arc dialled {no_network!r}"
    assert hoststore.endpoint_for("custom") == URL


def test_an_unattended_refresh_never_empties_a_full_list(monkeypatch, tmp_path):
    """`modelcache.remember` REPLACES."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache_mod.remember("custom", ["stub-large", "stub-small"])
    monkeypatch.setattr(listing_mod, "list_models", lambda *a, **kw: {})

    assert modelcache_mod.refresh_models("custom", keep_a_full_list=True) == 2
    assert list(modelcache_mod.models_for("custom")) == ["stub-large", "stub-small"]

    # And the button keeps replacing, because a person asking for the list is answering the
    # question "what does it serve NOW".
    assert modelcache_mod.refresh_models("custom") == 0
    assert not modelcache_mod.models_for("custom")


def test_boot_asks_every_enrolled_provider_and_nobody_else(monkeypatch, tmp_path):
    """The third fetch, and the only one nobody is present for."""
    from core import api as api_mod
    from core.clients import hostd as hostd_client

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(hostd_client, "providers_held",
                        lambda **kw: {"custom": {"enrolled": True},
                                      "openai": {"enrolled": False}})
    asked = _hostd_serving(monkeypatch, ["stub-large", "stub-small"])

    assert api_mod.refill_the_model_lists_now() == ["custom", "ollama-local"]
    assert asked == ["custom", "ollama-local"], "boot asked about a provider with no key enrolled"
    assert list(modelcache_mod.models_for("custom")) == ["stub-large", "stub-small"]


def test_boot_is_not_a_reason_to_fail_to_serve(monkeypatch, tmp_path):
    """Credentials down at startup is the ordinary case for a stack coming up."""
    from core import api as api_mod
    from core.clients import hostd as hostd_client

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))

    def _down(**kw):
        raise hostd_mod.HostdUnavailable("credentials is not answering")

    monkeypatch.setattr(hostd_client, "providers_held", _down)
    assert api_mod.refill_the_model_lists_now() == []


def test_an_empty_enrol_says_so_rather_than_reporting_success(client):
    empty = client.post("/api/v1/providers/custom/enrol", json={}, headers=_auth())
    assert empty.status_code == 400


def test_a_url_that_would_mislead_never_reaches_the_card(client):
    """`normalise_base_url`'s refusals, at the route."""
    # `example.com` for the credential-bearing one: `user@host` in a URL is also the shape
    # of a mailbox, and a fixture that spells a real one puts a reachable address in the tree.
    for bad in ("api.groq.com/openai/v1", "ftp://api.groq.com/v1",
                "https://sk-key@api.example.com/v1"):
        resp = client.post("/api/v1/providers/custom/enrol",
                           json={"base_url": bad}, headers=_auth())
        assert resp.status_code == 400, bad
    assert client.get("/api/v1/approvals", headers=_auth()).json() == []


def test_test_requires_a_model_because_it_bills_one(client):
    """"Test connection" with a guessed model name is a real call against a real key for a model nobody chose."""
    resp = client.post("/api/v1/providers/custom/test", json={}, headers=_auth())
    assert resp.status_code == 400
    assert "model name is required" in resp.json()["detail"]


def test_the_api_test_sends_the_one_shared_probe_and_budget(client, fake_hostd):
    """A reasoning model spends `max_tokens` thinking before it writes the answer."""
    import json

    from core.clients import hostd as hostd_mod
    from tests.provider_replies import openai_completion

    fake_hostd.on("/v1/openai/ollama-local/chat/completions", openai_completion("ok", model="qwen3.8"))
    resp = client.post("/api/v1/providers/ollama-local/test",
                       json={"model": "qwen3.8"}, headers=_auth())
    assert resp.status_code == 200, resp.text
    sent = json.loads(fake_hostd.sent("/v1/openai/ollama-local/chat/completions")[-1].content)
    assert sent["messages"] == hostd_mod.PROBE_MESSAGES
    assert sent["max_tokens"] == hostd_mod.PROBE_MAX_TOKENS == 256
    assert resp.json()["requested"] == "qwen3.8"
    assert resp.json()["substituted"] is False
    assert resp.json()["wire"] == "openai-compat"


def test_the_api_tool_test_answers_whether_the_model_called_the_one_tool_it_was_offered(client, fake_hostd):
    """The wizard's second question: a model that only chats is told so before the first task. Nothing runs and no card is filed."""
    import json

    from core.inference import probe
    from tests.provider_replies import openai_completion

    path = "/v1/openai/ollama-local/chat/completions"
    fake_hostd.on(path, openai_completion("", calls=[("c1", "make_file", {"path": "hello.txt", "content": "hello"})]), openai_completion("Let me proceed with that."))
    asked = {"model": "qwen3.8", "tools": True}
    can = client.post("/api/v1/providers/ollama-local/test", json=asked, headers=_auth())
    cannot = client.post("/api/v1/providers/ollama-local/test", json=asked, headers=_auth())
    assert (can.status_code, can.json()["tools"], cannot.json()["tools"]) == (200, True, False)
    assert [json.loads(sent.content)["tools"] for sent in fake_hostd.sent(path)] == [[probe.NOOP_TOOL]] * 2
    assert client.get("/api/v1/approvals", headers=_auth()).json() == []
    assert client.post("/api/v1/providers/ollama-local/test", json={"tools": True}, headers=_auth()).status_code == 400


def test_the_api_says_when_the_router_substituted_a_model(client, fake_hostd):
    """The router's `auto` row can answer with a model other than the one asked for."""
    from tests.provider_replies import openai_completion

    fake_hostd.on("/v1/openai/ollama-local/chat/completions", openai_completion("ok", model="qwen3.5"))
    resp = client.post("/api/v1/providers/ollama-local/test",
                       json={"model": "qwen3.8"}, headers=_auth())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["requested"] == "qwen3.8"
    assert body["model"] == "qwen3.5"
    assert body["substituted"] is True


def test_the_api_test_says_what_the_gate_or_the_provider_refused(client, fake_hostd, monkeypatch):
    """The sentence is the value: a bare "failed" sends somebody to a vendor status page for a configuration problem."""
    import httpx2

    from core.inference import sdk
    from tests.provider_replies import refusal

    refused = client.post("/api/v1/providers/openai/test", json={"model": "claude-sonnet-5"}, headers=_auth())
    assert refused.status_code == 400 and "needs a key and none is enrolled" in refused.json()["detail"]
    assert fake_hostd.requests == [], "the gate refuses before anything is sent"

    fake_hostd.on("/v1/openai/ollama-local/chat/completions", refusal(404, {"error": {"message": "model not found"}}))
    missing = client.post("/api/v1/providers/ollama-local/test", json={"model": "nope"}, headers=_auth())
    assert missing.status_code == 400 and "404" in missing.json()["detail"]
    assert missing.json()["error"] == "provider_refused", "the provider's words are coded as theirs, so no screen shows them as this product's sentence"
    assert refused.json()["error"] != "provider_refused", "the gate's refusal is this product's own sentence"

    def down(request):
        raise httpx2.ConnectError("refused")

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(down))
    unreachable = client.post("/api/v1/providers/ollama-local/test", json={"model": "qwen3.8"}, headers=_auth())
    assert unreachable.status_code == 503


def test_the_models_route_lists_through_the_sdk_and_caches_what_came_back(client, fake_hostd):
    """The screen's "Fetch available models": the SDK's `models.list` to hostd's route for the slug."""
    import httpx2

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(200, json={"object": "list", "data": [
        {"id": "qwen3.8", "object": "model", "created": 1, "owned_by": "library"},
        {"id": "llama3", "object": "model", "created": 2, "owned_by": "library"}]}))

    resp = client.get("/api/v1/providers/ollama-local/models", headers=_auth())

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["provider"], body["wire"], body["cached"]) == ("ollama-local", "openai-compat", 2)
    assert [m["id"] for m in body["models"]] == ["llama3", "qwen3.8"]
    assert modelcache_mod.models_for("ollama-local") == ("llama3", "qwen3.8")


def test_the_models_route_says_what_was_refused_and_when_hostd_is_down(client, fake_hostd, monkeypatch):
    import httpx2

    from core.inference import sdk

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(403, json={"detail": "no endpoint"}))
    refused = client.get("/api/v1/providers/ollama-local/models", headers=_auth())
    assert refused.status_code == 400 and "no endpoint" in refused.json()["detail"]

    def down(request):
        raise httpx2.ConnectError("refused")

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(down))
    assert client.get("/api/v1/providers/ollama-local/models", headers=_auth()).status_code == 503


def test_a_listing_403_that_names_the_host_is_not_a_refused_key_and_still_carries_the_endpoints_words(client, fake_hostd):
    """openai-shim answers a container that reached it as host.docker.internal with a 403 about the host: the screen says so, and the key is not marked refused for it."""
    import httpx2

    said = "Host host.docker.internal is not allowed. Without an API key this server only answers to localhost"
    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(403, json={"detail": said}))
    host = client.get("/api/v1/providers/ollama-local/models", headers=_auth())
    assert host.status_code == 400 and said in host.json()["detail"], "the endpoint's own words reach the screen"
    assert _row(client, "ollama-local")["last_auth"] == "unknown", "a refused host is not a refused key"

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(403, json={"detail": "bad or missing bearer token"}))
    assert client.get("/api/v1/providers/ollama-local/models", headers=_auth()).status_code == 400
    assert _row(client, "ollama-local")["last_auth"] == "refused", "control: a 403 that names nothing is still the key's"


def test_the_models_route_keeps_the_endpoints_own_message_when_it_is_failing_and_still_answers_502(client, fake_hostd):
    """An endpoint that answers a listing with a 500 and says why ("the model is loading"): the screen gets our sentence and the endpoint's words, redacted, in one 502."""
    import httpx2

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(500, json={"error": {"message": "the model is loading"}}))
    failing = client.get("/api/v1/providers/ollama-local/models", headers=_auth())
    assert failing.status_code == 502
    said = failing.json()["detail"]
    assert said.startswith("ollama-local answered 500 when asked what it serves: the endpoint is failing, not your request.")
    assert said.endswith("It said: \u201cthe model is loading\u201d."), said
    assert "{" not in said, "the body's braces never reach the screen"

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(500, json={"error": {"message": "key sk-ant-api03-" + "A" * 40 + " is failing"}}))
    assert "sk-ant-api03-AAAA" not in client.get("/api/v1/providers/ollama-local/models", headers=_auth()).json()["detail"], "a key in the endpoint's words is struck"

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(502, text="<html><head><title>502 Bad Gateway</title></head><body>nginx</body></html>"))
    page = client.get("/api/v1/providers/ollama-local/models", headers=_auth())
    assert page.status_code == 502 and page.json()["detail"] == "ollama-local answered 502 when asked what it serves: the endpoint is failing, not your request."


def test_the_models_route_says_in_a_sentence_that_a_provider_hostd_could_not_reach_is_not_answering(client, fake_hostd):
    """With Ollama stopped the page showed `the provider answered 502: {"detail":"ollama-local could not be reached."}` under the provider. hostd's own
    "could not be reached" is a sentence of ours, said plainly: no status, no braces, and a 503 (nothing answered), not the 400 of a request the owner got wrong."""
    from tests.provider_replies import refusal

    fake_hostd.on("/v1/openai/ollama-local/models", refusal(
        502, {"detail": "ollama-local could not be reached."}, **{"X-OA-Refused-By": "hostd", "X-OA-Not-Sent": "1"}))
    down = client.get("/api/v1/providers/ollama-local/models", headers=_auth())
    assert down.status_code == 503
    said = down.json()["detail"]
    assert said == ollama_reach.unreachable("Ollama on this machine") and down.json()["error"] == ollama_reach.CODE
    assert "{" not in said and "502" not in said
    assert len(said) <= 600, "ApiError cuts a message at SAID_MAX (600) characters, and the fix is at the end"


def test_the_models_route_names_the_docker_bridge_when_install_kept_it(client, fake_hostd, monkeypatch):
    """`install.sh` keeps the bridge's gateway in `.env` on Docker Engine and compose hands it to the console."""
    from tests.provider_replies import refusal

    monkeypatch.setenv(ollama_reach.BIND_ENV, "172.17.0.1")
    fake_hostd.on("/v1/openai/ollama-local/models", refusal(
        502, {"detail": "ollama-local could not be reached."}, **{"X-OA-Refused-By": "hostd", "X-OA-Not-Sent": "1"}))
    said = client.get("/api/v1/providers/ollama-local/models", headers=_auth()).json()["detail"]
    assert said == ollama_reach.unreachable("Ollama on this machine", "172.17.0.1")
    assert "Environment=OLLAMA_HOST=172.17.0.1:11434" in said and "usually" not in said and len(said) <= 600


def test_the_test_button_says_the_proxy_is_down_and_never_that_the_provider_refused(client, fake_hostd):
    """The model is not what failed: nothing was sent to it, so its refusal is never the line."""
    from core.inference import proxy_refusal
    from tests.provider_replies import refusal

    fake_hostd.on("/v1/openai/ollama-local/chat/completions", refusal(502, {"detail": "ollama-local could not be reached."}, **{
        "X-OA-Refused-By": "hostd", "X-OA-Not-Sent": "1", proxy_refusal.DOWN_HEADER: "1"}))
    down = client.post("/api/v1/providers/ollama-local/test", json={"model": "qwen3.8"}, headers=_auth())
    assert down.status_code == 503
    assert down.json()["detail"] == proxy_refusal.down_says() and down.json().get("error") != "provider_refused"


def test_the_test_message_is_not_chat_ready_when_ollama_holds_the_model_with_a_short_window(client, fake_hostd, monkeypatch):
    """Stock Ollama loads a model with 4,096 tokens: the probe answers."""
    from core.inference import daemon
    from tests.provider_replies import openai_completion

    fake_hostd.on("/v1/openai/ollama-local/chat/completions", openai_completion("ok", model="qwen3.8"))
    monkeypatch.setattr(daemon, "context_of", lambda slug, model: 4096)
    body = client.post("/api/v1/providers/ollama-local/test", json={"model": "qwen3.8"}, headers=_auth()).json()
    assert body["ok"] is True and "OLLAMA_CONTEXT_LENGTH" in body["window_short"] and "4,096" in body["window_short"]
    monkeypatch.setattr(daemon, "context_of", lambda slug, model: None)
    body = client.post("/api/v1/providers/ollama-local/test", json={"model": "qwen3.8"}, headers=_auth()).json()
    assert body["window_short"] is None


@pytest.mark.parametrize("target, named", [("host.docker.internal:11434", True), ("evil.example.com:443", False)])
def test_the_test_button_and_fetch_models_name_a_proxy_refusal_only_for_an_endpoint_the_owner_configured(client, fake_hostd, target, named):
    """The target is reported by the agent's side of the wire; the console names a host to add only when it is an endpoint the owner configured."""
    from core.inference import proxy_refusal
    from tests.provider_replies import refusal

    tags = {"X-OA-Refused-By": "hostd", "X-OA-Not-Sent": "1", proxy_refusal.HEADER: f"proxy_refused {target}"}
    for path in ("chat/completions", "models"):
        fake_hostd.on(f"/v1/openai/ollama-local/{path}", refusal(502, {"detail": "ollama-local could not be reached."}, **tags))
    tested = client.post("/api/v1/providers/ollama-local/test", json={"model": "qwen3.8"}, headers=_auth()).json()["detail"]
    listed = client.get("/api/v1/providers/ollama-local/models", headers=_auth()).json()["detail"]
    for said in (tested, listed):
        if named:
            assert said == proxy_refusal.says("host.docker.internal", 11434)
        else:
            assert "evil.example.com" not in said and proxy_refusal.FIX not in said and "could not be reached" in said


def test_forgetting_something_never_enrolled_is_not_an_error(client):
    """Withdrawing reach is always allowed and always succeeds — including when there was none."""
    resp = client.delete("/api/v1/providers/openai", headers=_auth())
    assert resp.status_code == 200
    assert resp.json()["note"] == "nothing was held for this provider"


def test_an_endpoint_saved_under_a_slug_the_catalog_retired_lists_as_a_custom_endpoint_and_forgets_like_one(client, monkeypatch):
    """The row `bridge` is no longer shipped. An install that saved an address under it sees it, with its key and its approval, as a Custom endpoint."""
    assert "bridge" not in [r["slug"] for r in client.get("/api/v1/providers", headers=_auth()).json()["providers"]], "control: an install that saved none sees no such row"
    hoststore.grant("bridge", "https://box.example:8443/v1", approval_id=7, by="test", free=True)
    monkeypatch.setattr(hostd_mod, "providers_held", lambda **_kw: {"bridge": {"enrolled": True}})

    row = _row(client, "bridge")
    assert (row["name"], row["group"], row["wire"], row["base_url"], row["endpoint_source"], row["has_key"], row["state"]) == (
        "Custom OpenAI-compatible endpoint (saved earlier)", "custom", "openai-compat", "https://box.example:8443/v1", "approved", True, "ready")
    assert _row(client, "custom")["state"] == "needs-endpoint", "Custom itself is untouched"

    gone = client.delete("/api/v1/providers/bridge", headers=_auth()).json()
    assert gone["endpoint_forgotten"] is True
    assert "bridge" not in [r["slug"] for r in client.get("/api/v1/providers", headers=_auth()).json()["providers"]]


def test_every_row_carries_what_the_screen_groups_and_shapes_by(client):
    body = client.get("/api/v1/providers", headers=_auth()).json()
    assert body["groups"] == ["local", "cloud", "custom"]
    for row in body["providers"]:
        assert row["group"] in body["groups"], row["slug"]
        assert row["kind"] == "api", row["slug"]
        assert row["state"] in ("ready", "needs-key", "needs-endpoint"), row["slug"]


def test_no_route_here_returns_a_key_shaped_field(client):
    """The custody argument as one property: this surface can say "configured" and cannot say what."""
    client.post("/api/v1/providers/openai/enrol",
                json={"key": "sk-the-owners-real-key"}, headers=_auth())
    body = client.get("/api/v1/providers", headers=_auth())
    assert "sk-the-owners-real-key" not in body.text
    for row in body.json()["providers"]:
        for field in row:
            assert field not in ("key", "api_key", "secret", "token"), row["slug"]


def test_the_local_row_is_ready_with_no_key_at_all(client):
    """An on-machine endpoint asks for nothing — the same clause in admission that exempts loopback from pricing."""
    row = _row(client, "ollama-local")
    assert row["on_machine"] is True
    assert row["needs_key"] is False
    assert row["state"] == "ready"


def test_the_state_a_card_shows_is_composed_from_the_vault_and_the_store(client, tmp_path):
    """`_row` directly, because the four states are the whole of what a provider card says and each one comes
    from a different place."""
    # `from … import _row`, not `from core.api.v1 import providers`: the package re-exports
    # each route module's own handler, so `core.api.v1.providers` resolves to the FUNCTION
    # behind `GET /providers` rather than to the module it lives in.
    from core.api.v1.providers import _row as providers_row

    # The fourth was `agent`, checked first because such a row had no endpoint and no key by construction, so
    # the ordinary readiness question did not apply to it.

    cloud = {"slug": "openai", "kind": "api", "group": "cloud", "needs_key": True,
             "base_url": "https://api.openai.com/v1"}
    assert providers_row(cloud, {}, {})["state"] == "needs-key"

    # A ROW WITH NO ENDPOINT IS NOT "NEEDS KEY", and the order matters: `custom` ships with a
    # null base_url, so the first thing it wants is a URL — and a card telling somebody to
    # paste a key first sends them to fetch a credential for a host they have not named.
    blank = {"slug": "custom", "kind": "api", "group": "custom", "needs_key": True}
    assert providers_row(blank, {}, {})["state"] == "needs-endpoint"

    granted = {"custom": {"slug": "custom", "base_url": "https://api.groq.com/openai/v1"}}
    assert providers_row(blank, granted, {})["state"] == "needs-key"
    assert providers_row(blank, granted, {})["endpoint_source"] == "approved"
    assert providers_row(cloud, {}, {})["endpoint_source"] == "shipped"

    # ON-MACHINE EXCUSES THE KEY, and this is the same clause that exempts loopback from
    # pricing and budget in admission: a call that cannot leave the box spends nothing and
    # exposes nothing, so a missing key there is a connection detail, not a safety condition.
    local = {"slug": "lm-studio", "kind": "api", "group": "local", "needs_key": True,
             "base_url": "http://127.0.0.1:1234/v1"}
    assert providers_row(local, {}, {})["on_machine"] is True
    assert providers_row(local, {}, {})["state"] == "ready"


def test_a_granted_endpoint_wins_over_the_catalogs_own(client):
    """A LAN Ollama is an approved `ollama-local` endpoint."""
    from core.api.v1.providers import _row as providers_row

    row = providers_row(
        {"slug": "ollama-local", "kind": "api", "group": "local", "needs_key": False,
         "base_url": "http://127.0.0.1:11434/v1"},
        {"ollama-local": {"slug": "ollama-local", "base_url": "http://10.0.0.4:11434/v1"}}, {})
    assert row["base_url"] == "http://10.0.0.4:11434/v1"
    assert row["on_machine"] is False, "measured from the URL, never from the catalog's own on_machine claim"


def test_the_host_models_daemon_a_container_reaches_is_on_this_machine_and_the_same_host_at_another_port_is_not(client, monkeypatch):
    """`host.docker.internal:11434` is how a container reaches the host's own Ollama."""
    from core.api.v1.providers import _row as providers_row

    monkeypatch.setenv("OPENASSIST_ON_MACHINE_HOSTS", "127.0.0.1,localhost")   # the compose deployment's own: only the exact shipped host and port besides loopback
    shipped = {"slug": "ollama-local", "kind": "api", "group": "local", "needs_key": False, "on_machine": True,
               "base_url": "http://host.docker.internal:11434/v1"}
    assert providers_row(shipped, {}, {})["on_machine"] is True
    elsewhere = {"ollama-local": {"slug": "ollama-local", "base_url": "http://host.docker.internal:8080/v1"}}
    assert providers_row(shipped, elsewhere, {})["on_machine"] is False
    unshipped = {**shipped, "on_machine": False}
    assert providers_row(unshipped, {}, {})["on_machine"] is False, "a row that does not ship as on this machine is not made one by its URL"


def test_declaring_an_endpoint_free_puts_it_on_the_card_and_then_on_the_row(
        client, monkeypatch, credentials_process, no_network):
    """The whole path, because every hop is a place the declaration could be dropped: the request says free."""
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": URL, "free": True},
                        headers=_auth()).json()
    assert not no_network, f"the enrol dialled {no_network!r}"

    card = client.get(f"/api/v1/approvals/{filed['approval']}", headers=_auth()).json()
    said = card.get("input_digest") or ""
    assert "free of charge" in said, f"the card does not say what is being declared: {said!r}"
    assert URL in said

    _hostd_serving(monkeypatch, ["stub-large"])
    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed['approval']), "decision": "approve"}, headers=_auth()).json()

    assert decided["decision"] == "approved"
    assert hoststore.free_for("custom") is True, "the tap did not carry the declaration"
    assert "free of charge" in decided["output"], f"the sentence a person reads says {decided['output']!r}"


def test_an_ordinary_enrolment_is_metered_all_the_way_through(client, credentials_process,
                                                              no_network):
    """The other half, or the test above passes with the flag hardcoded on."""
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()

    card = client.get(f"/api/v1/approvals/{filed['approval']}", headers=_auth()).json()
    assert "free of charge" not in (card.get("input_digest") or "")

    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed['approval']), "decision": "approve"}, headers=_auth()).json()
    assert decided["decision"] == "approved"
    assert hoststore.free_for("custom") is False
    assert "free of charge" not in decided["output"]


def test_declaring_an_already_granted_endpoint_free_is_a_decision_of_its_own(
        client, monkeypatch, credentials_process, no_network):
    """Every `host.docker.internal` grant is metered from 5.4 onward and has to be re-enrolled with `--free`."""
    first = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()
    _hostd_serving(monkeypatch, ["stub-large"])
    client.post(f"/api/v1/approvals/{first['approval']}/decide",
                json={"content_sha256": shown(client, first['approval']), "decision": "approve"}, headers=_auth())
    assert hoststore.free_for("custom") is False

    again = client.post("/api/v1/providers/custom/enrol",
                        json={"base_url": URL, "free": True}, headers=_auth()).json()

    assert again["approval"] is not None, f"declaring a granted endpoint free filed nothing: {again['note']!r}"
    card = client.get(f"/api/v1/approvals/{again['approval']}", headers=_auth()).json()
    assert "free of charge" in (card.get("input_digest") or "")

    client.post(f"/api/v1/approvals/{again['approval']}/decide",
                json={"content_sha256": shown(client, again['approval']), "decision": "approve"}, headers=_auth())
    assert hoststore.free_for("custom") is True
    assert not no_network, f"the re-enrolment dialled {no_network!r}"

    # And an unchanged URL with an unchanged declaration still files nothing.
    third = client.post("/api/v1/providers/custom/enrol",
                        json={"base_url": URL, "free": True}, headers=_auth()).json()
    assert third["approval"] is None and "nothing to approve" in third["note"]


def test_the_decide_call_cannot_declare_an_endpoint_free(client, credentials_process,
                                                         no_network):
    """The property the item rests on, driven rather than described."""
    filed = client.post("/api/v1/providers/custom/enrol",
                        json={"key": "sk-real", "base_url": URL}, headers=_auth()).json()

    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed['approval']), "decision": "approve", "free": True}, headers=_auth()).json()

    assert decided["decision"] == "approved"
    assert hoststore.free_for("custom") is False, (
        "the decide call declared an endpoint free that no card ever said was free")
    assert "free of charge" not in decided["output"]


def test_a_second_enrol_reads_the_waiting_card_before_saying_what_it_carries(client):
    """The note has to be about the card, not about the request that produced it."""
    first = client.post("/api/v1/providers/custom/enrol",
                        json={"base_url": "https://box.example/v1", "free": True})
    assert first.status_code == 200, first.text
    assert isinstance(first.json().get("approval"), int)

    same = client.post("/api/v1/providers/custom/enrol",
                       json={"base_url": "https://box.example/v1", "free": True})
    assert same.status_code == 200, same.text
    assert same.json().get("approval") is None, "a second card was filed for one decision"
    note = same.json().get("note") or ""
    assert "Already waiting" in note, note
    assert "does not carry" not in note, 'the waiting card DOES carry the declaration, and the reply says otherwise'

    # AND THE OTHER DIRECTION, which is what the sentence was written for: a card filed
    # WITHOUT the declaration cannot silently acquire one, so the re-ask has to say so.
    plain = client.post("/api/v1/providers/openai/enrol",
                        json={"base_url": "https://box.example/v1"})
    assert plain.status_code == 200, plain.text
    upgraded = client.post("/api/v1/providers/openai/enrol",
                           json={"base_url": "https://box.example/v1", "free": True})
    assert "does not carry this declaration" in (upgraded.json().get("note") or ""), (
        upgraded.json().get("note"))


@pytest.mark.parametrize("free,admitted", [(True, True), (False, False)])
def test_moving_ollama_to_another_computer_keeps_it_free_only_when_the_card_says_so(
        client, monkeypatch, credentials_process, no_network, free, admitted):
    """Models' Edit sheet moves `ollama-local` to another computer and sends `free: true` with the address."""
    moved = "http://ollama.lan:11434/v1"
    body = {"base_url": moved, **({"free": True} if free else {})}
    filed = client.post("/api/v1/providers/ollama-local/enrol", json=body, headers=_auth()).json()
    assert filed["approval"] is not None, filed
    _hostd_serving(monkeypatch, ["qwen2.5:7b-instruct"])
    decided = client.post(f"/api/v1/approvals/{filed['approval']}/decide",
                          json={"content_sha256": shown(client, filed["approval"]), "decision": "approve"}, headers=_auth()).json()
    assert decided["decision"] == "approved"
    assert admission_mod.on_machine_here("ollama-local", moved) is False

    def call():
        return admission_mod.assert_provider_admitted("ollama-local", model="qwen2.5:7b-instruct", budget_remaining_usd=None, enrolled=True)

    if admitted:
        _row, endpoint = call()
        assert endpoint == moved
    else:
        with pytest.raises(admission_mod.NotAdmitted):
            call()


def test_the_models_route_never_offers_a_model_that_cannot_chat(client, fake_hostd):
    """The wizard and the Models page listed `nomic-embed-text` as a chat model."""
    import httpx2

    fake_hostd.on("/v1/openai/ollama-local/models", httpx2.Response(200, json={"object": "list", "data": [
        {"id": "qwen3.8", "object": "model", "created": 1, "owned_by": "library"},
        {"id": "nomic-embed-text:latest", "object": "model", "created": 2, "owned_by": "library"}]}))
    body = client.get("/api/v1/providers/ollama-local/models", headers=_auth()).json()
    assert [m["id"] for m in body["models"]] == ["qwen3.8"]
    assert "nomic-embed-text:latest" in modelcache_mod.models_for("ollama-local")
