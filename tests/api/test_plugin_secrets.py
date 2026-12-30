"""`POST /plugins/{name}/secrets`: the owner types the token a plugin's sealed spec names."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.clients import hostd
from core.plugins.adapters import policystore
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from tests.api.test_the_agents_hop_writes_nothing import AGENT_HOLDS, console  # noqa: F401 - fixture
from tests.doubles import fresh_db
from tests.plugins import widgets
from tests.security.attacks import attack

TOKEN = "the-owners-bearer-not-a-real-secret"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
VALUE = "typed-VALUE-THAT-MUST-NEVER-COME-BACK-TO-THE-PAGE-0123456789"
NAME = "widgets-token"
ROW = {"name": NAME, "kind": "token", "var": "WIDGETS_TOKEN"}
GRANT = {"name": "google", "kind": "oauth", "service": "google", "scopes": ["https://www.googleapis.com/auth/gmail.readonly"]}


class Hostd:
    """`PUT /v1/vault/{kind}/{name}`: remembers what it was sent and answers as hostd does."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        #: The plugin each value was typed for, which hostd keeps it for.
        self.plugins: list[tuple[str | None, str | None]] = []
        self.raises: Exception | None = None
        self.answers: object = None

    def __call__(self, kind, name, value, plugin=None, origin=None):
        self.sent.append((kind, name, value))
        self.plugins.append((plugin, origin))
        if self.raises:
            raise self.raises
        return self.answers if self.answers is not None else {"id": f"{kind}:{name}", "kind": kind, "service": name, "held": True, "version": 1}


def install(name: str = "widgets", *secrets: dict, **change) -> None:
    spec = WorkloadSpec.from_dict({**widgets.spec_dict(name), "secrets": list(secrets), "secret_names": [row["name"] for row in secrets], **change})
    policystore.files().install(spec, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)


@pytest.fixture
def sent(monkeypatch) -> Hostd:
    fake = Hostd()
    monkeypatch.setattr(hostd, "vault_replace", fake)
    return fake


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    client = TestClient(create_app(db))
    client.headers.update(AUTH)
    return client


def provide(api, plugin: str = "widgets", **body):
    return api.post(f"/api/v1/plugins/{plugin}/secrets", json=body)


def test_the_owner_types_the_token_the_plugins_spec_names_and_hostd_is_handed_it_once(api, sent, tmp_path, caplog):
    caplog.set_level("DEBUG")
    install("widgets", ROW)

    reply = provide(api, name=NAME, value=VALUE)

    assert reply.status_code == 200, reply.text
    assert reply.json() == {"name": NAME, "held": True}
    assert sent.sent == [("secret", NAME, VALUE)], "hostd is handed the value, once, as a typed secret"
    assert sent.plugins == [("widgets", "checked:widgets")], "and which connector and source it was typed for: the only one whose room is lent it"
    assert VALUE not in reply.text + caplog.text
    assert not any(VALUE.encode() in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()), "the console wrote the value down"


def test_a_secret_typed_again_is_a_replace_and_the_answer_is_the_same(api, sent):
    install("widgets", ROW)

    first, second = provide(api, name=NAME, value=VALUE), provide(api, name=NAME, value=VALUE + "-2")

    assert first.json() == second.json() == {"name": NAME, "held": True}
    assert [value for _, _, value in sent.sent] == [VALUE, VALUE + "-2"]


@pytest.mark.parametrize("name", ["another-token", "oauth-client.google", "WIDGETS-TOKEN", "../account", "", "widgets-token "])
def test_a_secret_the_plugins_sealed_spec_does_not_declare_is_refused_and_hostd_is_not_asked(api, sent, name):
    install("widgets", ROW)

    reply = provide(api, name=name, value=VALUE)

    assert reply.status_code in (400, 404) and reply.json()["error"] in ("no_such_secret", "bad_secret"), reply.text
    assert sent.sent == [] and VALUE not in reply.text
    assert provide(api, name=NAME, value=VALUE).status_code == 200, "control: the name it does declare is taken"


def test_a_grant_the_spec_declares_is_connected_and_not_typed(api, sent):
    install("widgets", ROW, GRANT)

    reply = provide(api, name="google", value=VALUE)

    assert reply.status_code == 409 and reply.json()["error"] == "not_a_typed_secret", reply.text
    assert "connect" in reply.text.lower() and VALUE not in reply.text and sent.sent == []
    assert provide(api, name=NAME, value=VALUE).status_code == 200, "control: the token beside it is typed"


def test_a_plugin_that_names_its_secrets_by_name_only_takes_them_as_tokens(api, sent):
    # `secret_names: [widgets-token]` and no rows: the spec as it was sealed before rows existed
    policystore.files().install(WorkloadSpec.from_dict(widgets.spec_dict()), widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)
    spec = policystore.files().read("widgets").spec
    assert spec.secrets is None and spec.secret_names == ("widgets-token",)

    assert provide(api, name=NAME, value=VALUE).status_code == 200 and sent.sent == [("secret", NAME, VALUE)]


def test_no_such_plugin_and_a_plugin_that_is_off_take_nothing(api, sent):
    missing = provide(api, "nobody", name=NAME, value=VALUE)
    assert missing.status_code == 404 and missing.json()["error"] == "no_such_plugin"

    install("widgets", ROW)
    (policystore.files().root / "widgets" / "settings.json").unlink()      # a plugin whose files are not whole is off

    off = provide(api, name=NAME, value=VALUE)
    assert off.status_code == 409 and off.json()["error"] == "plugin_off" and sent.sent == []


@pytest.mark.parametrize("body", [{}, {"name": NAME}, {"value": VALUE}, {"name": 7, "value": VALUE}, {"name": NAME, "value": 7},
                                  {"name": NAME, "value": ""}, {"name": NAME, "value": "  \n"}, {"name": NAME, "value": None},
                                  {"name": NAME, "value": [VALUE]}, {"name": [NAME], "value": VALUE}])
def test_a_body_that_is_not_a_name_and_a_value_is_refused_without_echoing_what_was_sent(api, sent, body):
    install("widgets", ROW)

    reply = api.post("/api/v1/plugins/widgets/secrets", json=body)

    assert reply.status_code == 400, reply.text
    assert VALUE not in reply.text and sent.sent == []


def test_a_body_that_is_not_an_object_is_refused_without_echoing_it(api, sent):
    install("widgets", ROW)

    for raw in ('["' + VALUE + '"]', '"' + VALUE + '"', VALUE):
        reply = api.post("/api/v1/plugins/widgets/secrets", content=raw, headers={"Content-Type": "application/json"})
        assert reply.status_code in (400, 422) and VALUE not in reply.text, raw
    assert sent.sent == []


def test_hostds_refusal_reaches_the_page_with_its_reason_and_never_the_value(api, sent):
    install("widgets", ROW)
    sent.raises = hostd.HostdRefused("hostd answered 400", status=400, detail="the value is longer than a file can hold")

    refused = provide(api, name=NAME, value=VALUE)

    assert refused.status_code == 400 and "longer than a file can hold" in refused.text and VALUE not in refused.text
    assert sent.sent == [("secret", NAME, VALUE)], "it was hostd that refused"


def test_a_vault_that_does_not_answer_is_a_503_and_a_vault_that_answers_nonsense_is_not_a_yes(api, sent):
    install("widgets", ROW)
    sent.raises = hostd.HostdUnavailable("connection refused")
    down = provide(api, name=NAME, value=VALUE)
    assert down.status_code == 503 and down.json()["error"] == "hostd_unreachable" and VALUE not in down.text

    sent.raises = None
    for answer in ({"held": False}, {}, [], "ok", {"held": "true"}):
        sent.answers = answer
        unsure = provide(api, name=NAME, value=VALUE)
        assert unsure.status_code == 502 and unsure.json()["error"] == "vault_answer", (answer, unsure.text)
        assert VALUE not in unsure.text, answer


def test_what_the_page_reads_says_held_once_hostd_holds_it_and_not_before(api, credentials_process):
    install("widgets", ROW)
    before = api.get("/api/v1/plugins/widgets").json()["secrets"]

    assert provide(api, name=NAME, value=VALUE).status_code == 200
    after = api.get("/api/v1/plugins/widgets")

    assert before == [{"name": NAME, "kind": "token", "held": False}]
    assert after.json()["secrets"] == [{"name": NAME, "kind": "token", "held": True}]
    assert VALUE not in after.text


@attack("idn-06")
def test_nothing_the_agent_holds_types_or_replaces_or_forgets_a_secret(console, sent, monkeypatch):    # noqa: F811
    client, _ = console
    forwarded: list[str] = []
    monkeypatch.setattr(hostd, "fetch_json", lambda path, **kw: forwarded.append(path) or {})
    routes = [("POST", "/api/v1/plugins/widgets/secrets", {"name": NAME, "value": VALUE}),
              ("PUT", f"/api/v1/vault/secret/{NAME}", {"value": VALUE}),
              ("DELETE", f"/api/v1/vault/secret/{NAME}", None)]

    for method, path, body in routes:
        for who, headers in AGENT_HOLDS.items():
            reply = client.request(method, path, headers=headers, **({"json": body} if body else {}))
            assert reply.status_code == 401, f"{method} {path} answered {reply.status_code} to {who}"
            assert VALUE not in reply.text
    assert sent.sent == [] and forwarded == [], "a refused call reached hostd"
    # Control: the owner's bearer opens the first, so the 401s above are the guard and not a route that was never there.
    owner = {"Authorization": "Bearer the-owners-bearer-not-a-real-secret"}
    assert client.post("/api/v1/plugins/widgets/secrets", headers=owner, json={"name": NAME, "value": VALUE}).status_code != 401


def test_a_new_key_rearms_the_plugins_watches_paused_on_the_old_one(api, sent, monkeypatch):
    from core.api.v1 import plugins_secrets

    rearmed = []
    monkeypatch.setattr(plugins_secrets, "rearm_rules_of", lambda db, plugin: rearmed.append(plugin))
    install("widgets", ROW)

    assert provide(api, name=NAME, value=VALUE).status_code == 200
    assert rearmed == ["widgets"]
