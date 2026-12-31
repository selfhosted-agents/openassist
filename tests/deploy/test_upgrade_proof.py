"""`deploy/upgrade_proof.py`: what the weekly's `upgrade` job writes before an update and looks for after it, driven here against a stand-in
for the journey's kit that holds the stack's state in a dict, so what `check` refuses is shown without a Docker engine."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import socket
import sys
import types
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "deploy")]
SPEC = importlib.util.spec_from_file_location("upgrade_proof_under_test", REPO / "deploy" / "upgrade_proof.py")
proof = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(proof)
_STUB_SPEC = importlib.util.spec_from_file_location("stub_provider_for_upgrade", REPO / "deploy" / "stub_provider.py")
stub_provider = importlib.util.module_from_spec(_STUB_SPEC)
_STUB_SPEC.loader.exec_module(stub_provider)


#: What `host.docker.internal` is inside the containers of a Docker Engine install: where the stub listens, never on every interface.
STUB_HOST = "172.17.0.1"


class FakeKit:
    """The parts of `deploy/journey/kit.py` the proof calls, answering from `self.stack` as the product's routes would."""

    PORT = 18081
    CHAIN = ["custom/stub-large", "custom/stub-small"]
    STUB_KEY = stub_provider.KEY   # the journey's one documented fake key, named once in deploy/stub_provider.py
    STUB_BASE_URL = "http://host.docker.internal:3001/v1"

    def __init__(self, stack: dict):
        self.stack, self.CHECKS, self.FAILURES = stack, 0, []

    @staticmethod
    def _door(path):
        return f"http://127.0.0.1:18081/api/v1{path}"

    @staticmethod
    def last_json(said):
        return json.loads(said)

    @staticmethod
    def cookie_from(headers):
        return "oa_session=x" if headers else ""

    def say(self, label, ok, detail=""):
        self.CHECKS += 1
        if not ok:
            self.FAILURES.append(label)

    def get(self, url, *, bearer="", timeout=10):
        s = self.stack
        if url.endswith("/health"):
            return 200, json.dumps({"ready": True, **s["identity"]})
        if "/memory/claims" in url:
            return 200, json.dumps({"claims": [{"text": t} for t in s["notes"]]})
        if "/sessions/" in url:
            return 200, json.dumps({"messages": s["messages"]})
        if url.endswith("/providers"):
            return 200, json.dumps({"providers": [{"slug": "custom", **s["provider"]}]})
        if url.endswith("/settings"):
            return 200, json.dumps({"settings": [{"key": k, "value": v} for k, v in s["settings"].items()]})
        raise AssertionError(url)

    def call(self, url, *, method="GET", body=None, extra=None, **_):
        return (200, "{}", {"Set-Cookie": "x"}) if self.stack["owner_signs_in"] else (401, "{}", None)

    def a_turn(self, bearer, session_id, body, timeout=240):
        word = body["content"].split()[-4]
        self.stack["messages"] += [{"role": "user", "content": body["content"]}, {"role": "assistant", "content": f"stub-large says {word}"}]
        return {"names": ["accepted", "done"], "failed": None}


class FakeAnswer:
    """What `urlopen` gives back for the stub's `/_seen`: the last five characters of the key it was sent."""

    def __init__(self, bearer_tail):
        self.bearer_tail = bearer_tail

    def read(self):
        return json.dumps({"bearer": self.bearer_tail}).encode()


def _healthy() -> dict:
    return {"identity": {"version": "v0.0.0-rc.1", "build_hash": "b" * 12}, "notes": ["the note"], "owner_signs_in": True,
            "messages": [{"role": "user", "content": "say hello, and keep CODEWORD-ABC in your answer"},
                         {"role": "assistant", "content": "stub-large says CODEWORD-ABC"}],
            "provider": {"has_key": True, "endpoint_source": "approved", "base_url": FakeKit.STUB_BASE_URL},
            "settings": {"models.chain": FakeKit.CHAIN, "models.reader_class": "custom/stub-large"}}


def _state(tmp_path) -> Path:
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"before": {"version": "v0.2.0", "build_hash": "a" * 12}, "note": "the note", "session": "s1", "word": "CODEWORD-ABC",
                                "user": "say hello, and keep CODEWORD-ABC in your answer", "answer": "stub-large says CODEWORD-ABC",
                                "chain": FakeKit.CHAIN, "reader": "custom/stub-large"}), encoding="utf-8")
    return path


@pytest.fixture
def journeys(monkeypatch):
    """No stub process and no HTTP to one: `the_stub` is a no-op and the stub reports the key the vault should have sent. Answers `ui_journeys`' stand-in."""
    monkeypatch.setattr(proof, "the_stub", lambda host, port: contextlib.nullcontext())
    monkeypatch.setattr(proof.urllib.request, "urlopen", lambda *a, **k: FakeAnswer(FakeKit.STUB_KEY[-5:]))
    return types.SimpleNamespace(OWNER="uijourneys", PASSWORD="ui-journeys-password-7HX2M")


def test_an_update_that_kept_everything_passes_every_check(tmp_path, journeys):
    kit = FakeKit(_healthy())
    proof.check(kit, journeys, "bearer", STUB_HOST, 3001, _state(tmp_path))
    assert kit.FAILURES == [] and kit.CHECKS == 8


@pytest.mark.parametrize("what, damage, refused", [
    ("an update that changed nothing", lambda s: s.update(identity={"version": "v0.2.0", "build_hash": "a" * 12}), "it is not the build"),
    ("a lost account", lambda s: s.update(owner_signs_in=False), "signs in"),
    ("a lost note", lambda s: s.update(notes=[]), "note is still kept"),
    ("a lost chat", lambda s: s.update(messages=[]), "chat reads back"),
    ("a question cut to its codeword", lambda s: s["messages"][0].update(content="CODEWORD-ABC"), "chat reads back"),
    ("an answer cut to its codeword", lambda s: s["messages"][1].update(content="CODEWORD-ABC"), "chat reads back"),
    ("an answer cut short", lambda s: s["messages"][1].update(content="stub-large says"), "chat reads back"),
    ("a lost key", lambda s: s["provider"].update(has_key=False), "key is still held"),
    ("a moved endpoint", lambda s: s["provider"].update(base_url="http://elsewhere/v1"), "key is still held"),
    ("a reset chain", lambda s: s["settings"].update({"models.chain": []}), "choices are as they were"),
])
def test_each_thing_an_update_can_lose_turns_the_check_red(tmp_path, journeys, what, damage, refused):
    stack = _healthy()
    damage(stack)
    kit = FakeKit(stack)
    proof.check(kit, journeys, "bearer", STUB_HOST, 3001, _state(tmp_path))
    assert any(refused in label for label in kit.FAILURES), (what, kit.FAILURES)


def test_a_vault_that_lost_the_key_is_seen_by_the_model_not_hearing_it(tmp_path, monkeypatch, journeys):
    monkeypatch.setattr(proof.urllib.request, "urlopen", lambda *a, **k: FakeAnswer("wrong"))
    kit = FakeKit(_healthy())
    proof.check(kit, journeys, "bearer", STUB_HOST, 3001, _state(tmp_path))
    assert kit.FAILURES == ["on the key the vault held through the update"]


def test_write_leaves_the_file_check_reads_and_keeps_all_four(tmp_path, journeys):
    stack = _healthy()
    stack.update(notes=[], messages=[])
    kit = FakeKit(stack)
    kit.post = lambda url, body, bearer="": (stack["notes"].append(body["text"]), (200, "{}"))[1]
    kit.a_session = lambda bearer, title: "s1"
    state = tmp_path / "state.json"
    journeys.make_the_account = lambda J: "cookie"
    journeys.enrol_the_stub = lambda J, bearer: None
    proof.write(kit, journeys, "bearer", 3001, state)
    kept = json.loads(state.read_text(encoding="utf-8"))
    assert kept["session"] == "s1" and kept["note"] in stack["notes"] and kept["word"].startswith("CODEWORD-")
    assert kept["user"] == f"say hello, and keep {kept['word']} in your answer" and kept["answer"] == f"stub-large says {kept['word']}", (
        "the whole texts the chat read back, which `check` compares and not only the word in them")
    assert kept["chain"] == FakeKit.CHAIN and kept["before"]["version"] == "v0.0.0-rc.1" and kit.FAILURES == []
    assert kit.STUB_BASE_URL == "http://host.docker.internal:3001/v1", "the model is the one on this machine, by the name a container reaches it by"


@pytest.mark.parametrize("environ, host", [
    ({"UPGRADE_STUB_HOST": "172.17.0.1"}, "172.17.0.1"),
    ({"UPGRADE_STUB_HOST": " 0.250.250.254 "}, "0.250.250.254"),
])
def test_the_stub_listens_where_it_is_told(environ, host):
    assert proof.machine_host(environ) == host


def test_the_stub_listens_where_the_install_says_the_containers_reach_the_machine(tmp_path):
    """The address the installer asked the engine for and wrote to `.env` is the one the vault's proxy maps `host.docker.internal` to."""
    (tmp_path / ".env").write_text("OPENASSIST_PORT=18081\nOPENASSIST_MACHINE_HOST_IP=172.17.0.1  # asked of the engine\n", encoding="utf-8")
    assert proof.machine_host({"OPENASSIST_DIR": str(tmp_path)}) == "172.17.0.1"
    assert proof.machine_host({"OPENASSIST_DIR": str(tmp_path), "UPGRADE_STUB_HOST": "0.250.250.254"}) == "0.250.250.254", "a named address wins"


@pytest.mark.parametrize("dotenv, why", [
    (None, "no .env at all"),
    ("OPENASSIST_PORT=18081\n", "an install that never asked the engine"),
    ("OPENASSIST_MACHINE_HOST_IP=\n", "an empty value"),
    ("OPENASSIST_MACHINE_HOST_IP=host.docker.internal\n", "a name, not an address"),
    ("OPENASSIST_MACHINE_HOST_IP=0.0.0.0\n", "every interface"),
])
def test_the_stub_is_never_given_every_interface_or_a_guess(tmp_path, dotenv, why):
    if dotenv is not None:
        (tmp_path / ".env").write_text(dotenv, encoding="utf-8")
    with pytest.raises(SystemExit, match="upgrade-proof: the stub"):
        proof.machine_host({"OPENASSIST_DIR": str(tmp_path)})
    with pytest.raises(SystemExit, match="upgrade-proof: the stub"):
        proof.machine_host({})
    with pytest.raises(SystemExit, match="every interface"):
        proof.machine_host({"UPGRADE_STUB_HOST": "0.0.0.0"})


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_the_real_stub_listens_on_the_one_address_it_is_given_and_not_on_every_interface():
    """Run for real on loopback: it answers there, and a second loopback address (every 127.x address is this machine's on Linux) finds the port free,
    which a wildcard listener would have taken."""
    port = _free_port()
    with proof.the_stub("127.0.0.1", port):
        assert json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/_seen", timeout=10).read().decode()) is not None
        with socket.socket() as other:
            try:
                other.bind(("127.0.0.2", port))
            except OSError as exc:
                if exc.errno == 98 or exc.errno == 48:   # EADDRINUSE: the stub holds the port on every address
                    pytest.fail("the stub listens on every interface, not only on the address it was given")
                pytest.skip(f"127.0.0.2 is not an address of this machine ({exc})")


def test_the_stub_without_a_host_keeps_listening_on_every_interface_inside_its_container():
    """The journey runs it in a container, where the wildcard is right (AGENTS.md, invariant 3); only a run on a host names an address."""
    spec = importlib.util.spec_from_file_location("stub_default_host", REPO / "deploy" / "stub_provider.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.HOST == "0.0.0.0"
    source = (REPO / "deploy" / "stub_provider.py").read_text(encoding="utf-8")
    assert source.count('"0.0.0.0"') == 1, "one place spells the wildcard; the listeners take HOST"
