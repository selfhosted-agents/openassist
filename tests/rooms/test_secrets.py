"""A room gets the secrets its spec names, at its start, as the spec's mode says, and nothing else can reach them."""

from __future__ import annotations

import http.client
import io
import json
import logging
import tarfile
import urllib.error
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from core.plugins.domain import workload_spec
from core.rooms.adapters import engine as engine_mod
from core.rooms.adapters.http import create_app
from core.rooms.domain.grants import Grants
from core.rooms.adapters.vault import HostdVault
from core.workload.spec import Refused, SECRET_NAME, SECRETS_DIR, Mount, RoomSpecError, parse
from core.rooms.ports import EngineError, SecretsUnavailable
from core.rooms.app.broker import Broker
from tests.rooms.conftest import DIGEST, IMAGE, OWNER, TICKET, TOOLS, TRACE, VALUES, derived, wiring
from tests.security.attacks import attack

BASE = {"command": ["true"], "plugin": "time", "workload": DIGEST, "spec_digest": DIGEST, "secret_names": ["a"]}


def signed(raw: dict) -> dict:
    """The spec as core asks the sentinel for a ticket on it: `spec_digest` is the digest of the rest."""
    return {**raw, "spec_digest": parse(raw).digest()}


SPEC = signed(BASE)


@pytest.fixture
def served(broker):
    return broker


def environment(box) -> dict[str, str]:
    return box.kwargs["environment"]


def uploaded(box) -> dict[str, str]:
    """The files put on the room's secrets tmpfs, by name."""
    with tarfile.open(fileobj=io.BytesIO(box.archive)) as tar:
        return {m.name: tar.extractfile(m).read().decode() for m in tar.getmembers()}


def test_a_room_started_with_a_secret_holds_it_as_a_file_and_not_the_one_its_spec_did_not_name(served, fake_docker, vault):
    room = served.start(SPEC, TICKET, TRACE)
    (box,) = fake_docker.created
    assert uploaded(box) == {"a": VALUES["a"], engine_mod.READY: ""}
    assert not any(value in json.dumps(box.kwargs, default=str) for value in VALUES.values()), "a value is in what docker inspect shows"
    assert vault.asked == [(room, "time", SPEC["spec_digest"], ("a",), TICKET, TRACE, IMAGE)], (
        "the vault was asked for more than the spec names")


def test_a_second_room_with_no_secrets_has_no_file_and_is_asked_of_the_vault_for_none(served, fake_docker, vault):
    """Every start asks hostd, which re-derives the room whatever it holds; a room that names no secret is handed none."""
    served.start(signed({**BASE, "secret_names": ["a", "b"]}), TICKET, TRACE)
    served.start(derived(), TICKET, TRACE)
    first, second = fake_docker.created
    assert set(uploaded(first)) == {"a", "b", engine_mod.READY} and second.uploads == [] and "entrypoint" not in second.kwargs
    assert not any(value in json.dumps(second.kwargs, default=str) for value in VALUES.values())
    assert [asked[3] for asked in vault.asked] == [("a", "b"), ()]


def test_a_file_secret_is_a_0400_file_of_the_rooms_on_a_bounded_noexec_tmpfs_the_command_waits_for(
        served, fake_docker):
    served.start(signed({**BASE, "secret_names": ["a", "b"]}), TICKET, TRACE)
    (box,) = fake_docker.created
    (mount,) = box.kwargs["mounts"]
    options = mount["VolumeOptions"]["DriverConfig"]["Options"]
    assert (mount["Type"], mount["Target"], mount.get("Source")) == ("volume", SECRETS_DIR, None)
    assert {"size=1m", "noexec", "nosuid", "nodev", "uid=65520", "gid=65520", "mode=0500"} <= set(options["o"].split(","))
    assert options["type"] == options["device"] == "tmpfs"
    assert mount["VolumeOptions"]["NoCopy"] is True, "an image's own .ready would be copied into the fresh volume"
    assert box.kwargs["entrypoint"][:2] == ["/bin/sh", "-c"] and box.kwargs["command"] == ["true"]
    assert "A" not in environment(box) and environment(box)["OPENASSIST_SECRETS_DIR"] == SECRETS_DIR
    assert box.archive_path == SECRETS_DIR and box.archive_status == "running"
    with tarfile.open(fileobj=io.BytesIO(box.archive)) as tar:
        members = tar.getmembers()
        assert [(m.name, m.mode, m.uid, m.gid) for m in members] == [
            ("a", 0o400, 65520, 65520), ("b", 0o400, 65520, 65520), (".ready", 0o400, 65520, 65520)]
        assert [tar.extractfile(m).read().decode() for m in members[:2]] == [VALUES["a"], VALUES["b"]]
    assert not any(value in json.dumps(box.kwargs, default=str) for value in VALUES.values())


@pytest.mark.parametrize("change", [
    {"secret_names": ["A"]}, {"secret_names": ["s" * 33]}, {"secret_names": [f"s{i}" for i in range(17)]},
    {"secret_mode": "file"}, {"command": []}, {"plugin": ""}, {"workload": ""},
    {"spec_digest": "short"}, {"workload": "short"}, {"plugin": "Time"},
])
def test_a_malformed_secret_spec_is_refused_before_anything_starts(served, fake_docker, vault, change):
    with pytest.raises(RoomSpecError):
        served.start({**SPEC, **change}, TICKET, TRACE)
    assert fake_docker.created == [] and vault.asked == []


def test_a_name_with_a_dot_is_a_secret():
    assert parse({**SPEC, "secret_names": ["oauth-client.google"]}).secret_names == ("oauth-client.google",)


def test_a_secrets_name_has_the_grammar_of_a_workload_specs_because_it_is_the_same_pattern():
    assert workload_spec.SECRET == SECRET_NAME.pattern


def test_no_ticket_no_start_and_nothing_is_asked_or_written(served, fake_docker, vault, journal):
    with pytest.raises(Refused) as refused:
        served.start(SPEC)
    assert refused.value.code == "ticket_required"
    assert fake_docker.created == [] and vault.asked == [] and journal.live() == []


def test_a_vault_refusal_starts_no_container_and_closes_the_row(served, fake_docker, vault, journal):
    vault.refuse = "the connector's accepted spec has not this digest"
    with pytest.raises(Refused) as refused:
        served.start(SPEC, TICKET, TRACE)
    assert refused.value.code == "secret_refused"
    assert fake_docker.created == [] and journal.live() == []


def test_a_vault_that_cannot_answer_starts_no_container_and_closes_the_row(served, fake_docker, vault, journal):
    vault.fail = "the vault did not answer (OSError)"
    with pytest.raises(SecretsUnavailable):
        served.start(SPEC, TICKET, TRACE)
    assert fake_docker.created == [] and journal.live() == []


def test_the_engines_own_words_never_leave_while_a_room_has_secrets_whatever_spelling_they_quote(
        served, fake_docker, journal, vault):
    vault.values["a"] = 'p"ass\\word\u00e9'
    fake_docker.refuse_start = True
    fake_docker.start_error = f"bad environment A={vault.values['a']} {json.dumps(vault.values['a'])} {vault.values['a'].encode()!r}"
    with pytest.raises(EngineError) as failed:
        served.start(SPEC, TICKET, TRACE)
    assert str(failed.value) == "the engine did not start the room (a secret's gate needs /bin/sh in the image)"
    assert failed.value.__cause__ is None, "the chained engine error would carry the value into a traceback"
    assert journal.live() == []


def test_a_daemon_that_sets_a_log_buffer_size_is_named_for_a_room_with_secrets_too_and_still_none_of_the_engines_words_leave(
        served, fake_docker, vault):
    """The refusal is the daemon's, not the secret gate's: the sentence is ours, so the room's own secrets are no reason to name the gate."""
    vault.values["a"] = "a-secret-value"
    fake_docker.refuse_start = True
    fake_docker.start_error = ("400 Client Error: Bad Request (\"logger: max-buffer-size option is only supported with 'mode=non-blocking'\") "
                               f"A={vault.values['a']}")  # the engine's line as Docker 29.6.2 words it
    with pytest.raises(EngineError) as failed:
        served.start(SPEC, TICKET, TRACE)
    said = str(failed.value)
    assert "max-buffer-size" in said and "log-opts" in said and "/bin/sh" not in said and "busybox" not in said
    assert vault.values["a"] not in said and failed.value.__cause__ is None


def test_a_room_with_no_secrets_still_gets_the_engines_words(served, fake_docker):
    fake_docker.refuse_start, fake_docker.start_error = True, "no such image"
    with pytest.raises(EngineError, match="no such image"):
        served.start(derived(), TICKET, TRACE)


def test_a_failed_upload_removes_the_room_and_its_volume_and_says_nothing_the_engine_said(
        served, fake_docker, journal):
    fake_docker.refuse_upload = "upload refused"
    with pytest.raises(EngineError) as failed:
        served.start(SPEC, TICKET, TRACE)
    assert "upload refused" not in str(failed.value) and "/bin/sh" in str(failed.value)
    assert fake_docker.live == {} and fake_docker.volumes == set() and journal.live() == []


def test_a_stop_removes_the_rooms_secret_volume_with_it(served, fake_docker):
    room = served.start(SPEC, TICKET, TRACE)
    assert len(fake_docker.volumes) == 1
    served.stop(room)
    assert fake_docker.volumes == set(), "the volume outlived the room: remove(v=True) was not asked for"


@pytest.mark.parametrize("dst", ["/run/secrets", "/run/secrets/", "/run/secrets/.ready", "/run/secrets/a", "//run/secrets/x",
                                 "/run/./secrets", "/run/x/../secrets/y"])
def test_no_mount_is_at_or_below_the_secrets_directory(dst):
    with pytest.raises(RoomSpecError, match="mounts: dst"):
        parse({**SPEC, "mounts": [{"src": "/data/workspace", "dst": dst}]})
    with pytest.raises(RoomSpecError, match="mounts: dst"):
        parse({"image": IMAGE, "command": ["true"], "mounts": [{"src": "/data/workspace", "dst": dst}]})


@pytest.mark.parametrize("dst", ["/run", "/run/secret", "/run/secrets-other", "/run/secretsx/a", "/"])
def test_a_mount_beside_the_secrets_directory_is_not_refused(dst):
    assert parse({**SPEC, "mounts": [{"src": "/data/workspace", "dst": dst}]}).mounts[0].dst == dst


def test_a_ticket_on_another_spec_buys_nothing_for_this_one(served, fake_docker, vault, journal):
    """Minted for digest A, shown with a start whose own digest is B: the same plugin, names and ticket, another command."""
    other = signed({**BASE, "env": {"TASK": "7"}})
    wrong = {**BASE, "spec_digest": parse({**BASE, "command": ["sh"]}).digest()}
    assert parse(wrong).digest() != wrong["spec_digest"] and other["spec_digest"] != wrong["spec_digest"]
    with pytest.raises(Refused) as refused:
        served.start(wrong, TICKET, TRACE)
    assert refused.value.code == "digest_mismatch"
    assert vault.asked == [] and fake_docker.created == []
    row = journal.get("0000000000000001")
    assert row is not None and row.stopped is not None and row.secrets == ("a",), "the refused start left no audit row"
    assert served.start(other, TICKET, TRACE)                                                  # control: its own digest


def test_a_value_is_in_no_row_log_digest_or_answer_and_the_row_names_the_secrets(
        served, fake_docker, journal, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    room = served.start(signed({**BASE, "secret_names": ["a", "b"]}), TICKET, TRACE)
    record, _ = served.get(room)
    assert record.secrets == ("a", "b") and journal.get(room).secrets == ("a", "b")
    dumped = repr(record) + caplog.text + (tmp_path / "rooms" / "rooms.db").read_bytes().decode("latin-1")
    served.stop(room)
    dumped += repr(journal.get(room)) + caplog.text + (tmp_path / "rooms" / "rooms.db").read_bytes().decode("latin-1")
    assert not any(value in dumped for value in VALUES.values())


def test_the_spec_digest_covers_names_and_never_values(served, journal, vault):
    one = served.start(SPEC, TICKET, TRACE)
    vault.values["a"] = "another-value-for-a-not-real"
    two = served.start(SPEC, TICKET, TRACE)
    other = served.start(signed({**BASE, "secret_names": ["a", "b"]}), TICKET, TRACE)
    assert journal.get(one).digest == journal.get(two).digest != journal.get(other).digest


@attack("rt-44")
@pytest.mark.parametrize("name", ["https-proxy", "https_proxy", "http.proxy", "no-proxy", "http-proxy"])
def test_a_secret_named_like_a_proxy_variable_is_a_file_and_the_rooms_proxy_settings_stay_the_brokers(
        served, fake_docker, vault, name):
    """A secret reaches a room as a file, never as a variable named after it, so no name can take the place of the proxy settings."""
    vault.values[name] = "http://not-a-proxy.example"
    served.start(signed({**BASE, "secret_names": [name], "hosts": ["example.org"]}), TICKET, TRACE)
    (box,) = [b for b in fake_docker.created if not b.name.endswith("-proxy")]
    assert set(uploaded(box)) == {name, engine_mod.READY}
    assert environment(box)["HTTPS_PROXY"] == f"http://{box.name}-proxy:4750"
    assert "not-a-proxy.example" not in json.dumps(box.kwargs["environment"])


@pytest.fixture
def client(served, images):
    return TestClient(create_app(served, images, Grants()), client=("agent", 50000))


def test_the_ticket_rides_a_header_and_the_record_shows_names_and_no_value(client, vault):
    reply = client.post("/v1/rooms", json=SPEC, headers={"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE})
    assert reply.status_code == 201 and vault.asked[0][4:6] == (TICKET, TRACE)
    shown = client.get(f"/v1/rooms/{reply.json()['room']}")
    assert shown.json()["secrets"] == ["a"] and not any(v in shown.text for v in VALUES.values())


def test_a_start_with_no_ticket_is_a_403_and_a_vault_that_is_down_a_502(client, vault, fake_docker):
    headers = {"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE}
    missing = client.post("/v1/rooms", json=SPEC)
    assert (missing.status_code, missing.json()["error"]["code"]) == (403, "ticket_required")
    vault.refuse = "no live decision"
    refused = client.post("/v1/rooms", json=SPEC, headers=headers)
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "secret_refused")
    vault.refuse, vault.fail = "", "the vault did not answer (OSError)"
    down = client.post("/v1/rooms", json=SPEC, headers=headers)
    assert (down.status_code, down.json()["error"]["code"]) == (502, "secrets") and fake_docker.created == []


class Opener:
    def __init__(self, answer=None, raises=None):
        self.answer, self.raises, self.sent = answer, raises, []

    def open(self, request, timeout):
        self.sent.append((request.full_url, request.get_method(), json.loads(request.data), timeout))
        if self.raises:
            raise self.raises
        return io.BytesIO(json.dumps(self.answer).encode()) if self.answer is not None else io.BytesIO(b"")


def failure(code, body=b"{}"):
    return urllib.error.HTTPError("http://vault", code, "x", {}, io.BytesIO(body))


def test_the_vault_is_asked_for_the_room_the_plugin_the_trace_the_digest_and_exactly_the_names_with_the_ticket():
    opener = Opener({"secrets": {"a": VALUES["a"]}, "tools": list(TOOLS)})
    got = HostdVault("http://vault", opener=opener).hand_over("0123456789abcdef", parse(SPEC), TICKET, TRACE)
    assert (got.secrets, got.tools) == ({"a": VALUES["a"]}, TOOLS)
    ((url, method, sent, _),) = opener.sent
    assert (url, method) == ("http://vault/v1/rooms/0123456789abcdef/secrets", "POST")
    assert sent == {"plugin": "time", "trace": TRACE, "spec_digest": SPEC["spec_digest"], "secret_names": ["a"],
                    "ticket": TICKET}


def test_a_room_that_names_no_secret_is_asked_for_none_and_is_answered_its_tools():
    opener = Opener({"secrets": {}, "tools": ["now"]})
    got = HostdVault("http://vault", opener=opener).hand_over("0123456789abcdef", parse(derived()), TICKET, TRACE)
    assert (got.secrets, got.tools) == ({}, ("now",)) and opener.sent[0][2]["secret_names"] == []


def test_an_install_room_that_holds_no_secret_and_reaches_no_host_is_answered_no_tools_and_is_offered_none():
    """hostd offers the install room none (`roomspec.install_room`): it lists a server's tools and calls nothing."""
    opener = Opener({"secrets": {}, "tools": []})
    got = HostdVault("http://vault", opener=opener).hand_over("0123456789abcdef", parse(derived()), TICKET, TRACE)
    assert (got.secrets, got.tools) == ({}, ())


@pytest.mark.parametrize("room, answer", [
    (derived(secret_names=["a"]), {"secrets": {"a": VALUES["a"]}, "tools": []}),
    (derived(hosts=["api.example.test"]), {"secrets": {}, "tools": []}),
    (derived(), {"secrets": {}}),
    (derived(), {"secrets": {}, "tools": None}),
    (derived(), {"secrets": {}, "tools": [None]}),
    (derived(), {"secrets": {}, "tools": [""]}),
    (derived(), {"secrets": {}, "tools": ["now", ""]}),
], ids=["a secret", "a host", "no tools key", "tools null", "a tool that is no name", "the empty name", "an empty name among others"])
def test_a_room_with_a_secret_or_a_host_is_refused_an_empty_list_and_a_reply_with_no_usable_list_is_no_answer(room, answer):
    """The rule the empty list is the install room's exception to: a secret is handed only to a room whose tools were cleared."""
    with pytest.raises(SecretsUnavailable, match="named no tools"):
        HostdVault("http://vault", opener=Opener(answer)).hand_over("0123456789abcdef", parse(room), TICKET, TRACE)


def test_a_room_that_is_given_a_folder_is_named_a_tool_like_one_that_holds_a_secret():
    """The broker joins the owner's folders before it asks the vault: an empty list for a room that will hold one is no install room's."""
    room = replace(parse(derived()), mounts=(Mount("/srv/notes", "/mnt", "ro"),))
    with pytest.raises(SecretsUnavailable, match="given a folder"):
        HostdVault("http://vault", opener=Opener({"secrets": {}, "tools": []})).hand_over("0123456789abcdef", room, TICKET, TRACE)
    got = HostdVault("http://vault", opener=Opener({"secrets": {}, "tools": ["read_text_file"]})).hand_over("0123456789abcdef", room, TICKET, TRACE)
    assert got.tools == ("read_text_file",)


@pytest.mark.parametrize("opener, raises, code", [
    (Opener(raises=failure(403, b'{"detail": {"error": "no accepted spec"}}')), Refused, "secret_refused"),
    (Opener(raises=failure(401, b'{"detail": "service-not-granted: x"}')), Refused, "secret_refused"),
    (Opener(raises=failure(409)), Refused, "secret_refused"),
    (Opener(raises=failure(503)), SecretsUnavailable, None),
    (Opener(raises=OSError("no socket")), SecretsUnavailable, None),
    (Opener(raises=http.client.BadStatusLine("not http")), SecretsUnavailable, None),
    (Opener(raises=http.client.IncompleteRead(b"par")), SecretsUnavailable, None),
    (Opener(answer={"secrets": {"a": VALUES["a"], "b": VALUES["b"]}, "tools": ["x"]}), SecretsUnavailable, None),
    (Opener(answer={"secrets": {"a": 1}, "tools": ["x"]}), SecretsUnavailable, None),
    (Opener(answer={"secrets": {"a": VALUES["a"]}}), SecretsUnavailable, None),
    (Opener(answer={"secrets": {"a": VALUES["a"]}, "tools": [1]}), SecretsUnavailable, None),
    (Opener(answer=None), SecretsUnavailable, None),
])
def test_a_refusal_is_the_vaults_own_words_and_anything_else_is_a_vault_that_could_not_answer(opener, raises, code):
    with pytest.raises(raises) as failed:
        HostdVault("http://vault", opener=opener).hand_over("0123456789abcdef", parse(SPEC), TICKET, TRACE)
    assert getattr(failed.value, "code", None) == code
    assert not any(value in str(failed.value) for value in VALUES.values())
    if code:
        assert "no accepted spec" in str(failed.value) or "service-not-granted" in str(failed.value) or "HTTP 409" in str(failed.value)


def test_a_garbled_vault_reply_closes_the_row_instead_of_leaving_it_open(fake_docker, journal, clock, policy):
    broker = Broker(engine_mod.DockerEngine(client=fake_docker, owner=OWNER), journal, policy,
                    HostdVault("http://vault", opener=Opener(raises=http.client.BadStatusLine("not http"))), clock=clock,
                    new_id=lambda: "0000000000000001", **wiring())
    with pytest.raises(SecretsUnavailable):
        broker.start(SPEC, TICKET, TRACE)
    assert fake_docker.created == [] and journal.live() == []
    assert journal.get("0000000000000001").stopped is not None
