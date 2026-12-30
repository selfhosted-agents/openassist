"""A room reaches exactly its spec's hosts: its own internal network, one smokescreen on it, the ACL rendered from the spec."""

from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import pytest
import yaml

from core.rooms.adapters.engine import LABEL, OWNER_LABEL, SMOKESCREEN_IMAGE, DockerEngine
from core.rooms.app.broker import ROOM_MAX_AGE_S, Broker
from core.workload import egress
from core.workload.spec import parse
from core.rooms.ports import EngineError
from tests.rooms.fakes import FakeContainer
from tests.rooms.conftest import IMAGE, OWNER, start, wiring
from tests.security.attacks import attack

CONFIG = Path(__file__).resolve().parents[2] / "config" / "smokescreen"
ROOM = "0000000000000001"
NAME, PROXY = f"oa-room-{ROOM}", f"oa-room-{ROOM}-proxy"
#: What a start changes from the derived room (`conftest.derived`); `ENGINE_WITH` is the same as the engine is handed it.
SPEC = {"command": ["true"], "env": {"TASK": "7"}}
WITH = {**SPEC, "hosts": ["gmail.googleapis.com", "example.org"]}
ENGINE_WITH = {"image": IMAGE, **WITH}


def go(broker, raw):
    return start(broker, **raw)


def _files(archive: bytes) -> dict[str, str]:
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return {m.name: tar.extractfile(m).read().decode() for m in tar.getmembers() if m.isfile()}  # type: ignore[union-attr]


def test_the_network_the_proxy_and_the_room_are_made_in_that_order_and_removed_in_reverse(broker, fake_docker):
    go(broker, WITH)
    assert fake_docker.events == [
        f"network.create {NAME}", f"container.create {PROXY}", f"network.connect bridge {PROXY}",
        f"container.start {PROXY}", f"container.logs {PROXY}", f"container.create {NAME}", f"container.start {NAME}", f"container.attach {NAME}"]
    fake_docker.events.clear()
    broker.stop(ROOM)
    assert fake_docker.events == [f"container.stop {NAME}", f"container.remove {NAME}", f"container.stop {PROXY}", f"container.logs {PROXY}",
                                  f"container.remove {PROXY}", f"network.remove {NAME}"], (
        "the room goes first so its tunnels close, the proxy is stopped (SIGTERM), the start of its log is looked at (nothing rotated away), then it is removed")
    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]


def test_the_network_is_internal_and_all_three_carry_the_rooms_id_and_the_brokers(broker, fake_docker):
    go(broker, WITH)
    net = fake_docker.nets[NAME]
    assert net.kwargs["internal"] is True and net.kwargs["driver"] == "bridge"
    assert not {"gateway", "ipam", "enable_ipv6", "attachable"} & set(net.kwargs)
    assert net.kwargs["options"] == {"com.docker.network.bridge.inhibit_ipv4": "true"}, (
        "an address on the bridge is an address on the host: a room could dial it past its proxy")
    mine = {LABEL: ROOM, OWNER_LABEL: OWNER}
    assert net.kwargs["labels"] == mine
    assert [fake_docker.live[n].labels for n in (NAME, PROXY)] == [mine] * 2


def test_the_room_has_exactly_one_network_and_its_only_peer_is_its_proxy(broker, fake_docker):
    go(broker, WITH)
    room, proxy = fake_docker.live[NAME], fake_docker.live[PROXY]
    assert room.networks == [NAME] and room.kwargs["network"] == NAME and "network_mode" not in room.kwargs
    assert proxy.networks == [NAME, "bridge"], "the proxy is the one container with a route out"
    on_the_room_network = [b.name for b in fake_docker.live.values() if NAME in b.networks]
    assert sorted(on_the_room_network) == [NAME, PROXY]


def test_the_proxy_variables_point_at_the_rooms_own_proxy_and_win_over_the_specs(broker, fake_docker):
    go(broker, {**WITH, "env": {"TASK": "7", "HTTPS_PROXY": "http://elsewhere:1"}})
    env = fake_docker.live[NAME].kwargs["environment"]
    url = f"http://{PROXY}:4750"
    assert {env[k] for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")} == {url}
    assert env["NO_PROXY"] == env["no_proxy"] == "localhost,127.0.0.1,::1" and env["TASK"] == "7"
    assert fake_docker.live[PROXY].name == PROXY


def test_the_rooms_resolver_forwards_to_nothing_and_the_proxys_is_the_engines(broker, fake_docker):
    go(broker, WITH)
    assert fake_docker.live[NAME].kwargs["dns"] == ["0.0.0.0"] and "dns" not in fake_docker.live[PROXY].kwargs


def test_the_acl_is_rendered_from_the_spec_in_the_shape_hostd_and_the_edge_use(broker, fake_docker):
    go(broker, WITH)
    proxy = fake_docker.live[PROXY]
    assert proxy.kwargs["image"] == SMOKESCREEN_IMAGE
    assert proxy.kwargs["command"] == ["--config-file", egress.CONFIG_PATH, "--egress-acl-file", egress.ACL_PATH]
    files = _files(proxy.archive)
    acl = yaml.safe_load(files[egress.ACL_PATH.lstrip("/")])
    assert acl["default"]["allowed_domains"] == ["example.org", "gmail.googleapis.com"]
    hostd = yaml.safe_load((CONFIG / "hostd.acl.yaml").read_text(encoding="utf-8"))
    assert {k: v for k, v in acl.items() if k != "default"} == {k: v for k, v in hostd.items() if k != "default"}
    assert set(acl["default"]) == set(hostd["default"]) and acl["default"]["action"] == "enforce"
    assert yaml.safe_load(files[egress.CONFIG_PATH.lstrip("/")]) == yaml.safe_load(
        (CONFIG / "smokescreen.yaml").read_text(encoding="utf-8")), "the shared config is the one the instances load"


def test_the_proxy_is_as_hardened_as_a_room_and_its_files_are_not_its_own(broker, fake_docker):
    go(broker, WITH)
    kwargs = fake_docker.live[PROXY].kwargs
    assert kwargs["cap_drop"] == ["ALL"] and kwargs["privileged"] is False
    assert kwargs["security_opt"] == ["no-new-privileges:true"] and kwargs["user"] != fake_docker.live[NAME].kwargs["user"]
    assert not kwargs.get("ports") and not kwargs.get("mounts") and kwargs["labels"] == {LABEL: ROOM, OWNER_LABEL: OWNER}
    with tarfile.open(fileobj=io.BytesIO(fake_docker.live[PROXY].archive)) as tar:
        assert {m.uid for m in tar.getmembers()} == {0} and {m.mode for m in tar.getmembers() if m.isfile()} == {0o444}


def test_hosts_repeated_or_out_of_order_are_one_set_and_one_digest(broker, journal):
    one = go(broker, {**SPEC, "hosts": ["b.example.org", "a.example.org", "b.example.org"]})
    two = go(broker, {**SPEC, "hosts": ["a.example.org", "b.example.org"]})
    assert journal.get(one).hosts == ("a.example.org", "b.example.org")
    assert journal.get(one).digest == journal.get(two).digest


def test_the_audit_row_says_what_the_room_could_reach(broker, journal):
    with_hosts, without = go(broker, WITH), go(broker, SPEC)
    assert journal.get(with_hosts).hosts == ("example.org", "gmail.googleapis.com")
    assert journal.get(without).hosts == ()


def test_a_room_with_hosts_and_one_without_differ_only_in_the_network_and_the_proxy_variables(broker, fake_docker):
    go(broker, SPEC)
    go(broker, WITH)
    bare, networked = (fake_docker.live[f"oa-room-{n:016x}"] for n in (1, 2))
    assert bare.kwargs["network_mode"] == "none" and "network" not in bare.kwargs
    assert networked.kwargs["network"] == f"oa-room-{2:016x}" and "network_mode" not in networked.kwargs
    proxy_vars = set(egress.proxy_env("x"))
    assert {k: v for k, v in networked.kwargs["environment"].items() if k not in proxy_vars} == bare.kwargs["environment"]
    ignored = {"name", "labels", "network", "network_mode", "environment", "dns"}
    assert {k: v for k, v in bare.kwargs.items() if k not in ignored} == {
        k: v for k, v in networked.kwargs.items() if k not in ignored}
    assert [b.name for b in fake_docker.created] == [bare.name, f"oa-room-{2:016x}-proxy", networked.name]


def test_a_room_with_no_hosts_makes_no_network_and_no_proxy(broker, fake_docker):
    go(broker, SPEC)
    assert list(fake_docker.nets) == ["bridge"] and len(fake_docker.created) == 1


@pytest.mark.parametrize("fails", [
    f"network.create {NAME}", f"container.create {PROXY}", f"network.connect bridge {PROXY}",
    f"container.start {PROXY}", f"container.create {NAME}", f"container.start {NAME}"])
def test_a_start_that_fails_at_any_step_leaves_nothing_behind(broker, fake_docker, journal, fails):
    fake_docker.failing.add(fails)
    with pytest.raises(EngineError):
        go(broker, WITH)
    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"] and journal.live() == []


#: Captured from Docker 29.6.2: `docker create --log-driver json-file --log-opt mode=blocking --log-opt max-buffer-size=4m <image> true`, as docker-py words the 400.
DAEMON_BUFFER = ('400 Client Error for http+docker://localhost/v1.47/containers/create: Bad Request '
                 '("logger: max-buffer-size option is only supported with \'mode=non-blocking\'")')


def test_a_daemon_that_sets_a_log_buffer_size_is_named_as_the_reason_a_room_with_hosts_did_not_start(broker, fake_docker, journal):
    """The proxy's log is pinned to blocking, and a daemon whose own `log-opts` set `max-buffer-size` has it copied onto that log, which the engine refuses: the owner is told whose setting it is."""
    fake_docker.refuse_start, fake_docker.start_error = True, DAEMON_BUFFER
    with pytest.raises(EngineError) as failed:
        go(broker, WITH)
    said = str(failed.value)
    assert "max-buffer-size" in said and "log-opts" in said and "Remove" in said
    assert "Client Error" not in said and "localhost" not in said, "the engine's own words are not quoted"
    assert fake_docker.live == {} and journal.live() == []


def test_an_exit_network_the_engine_does_not_have_fails_the_start_closed(journal, policy, fake_docker, vault):
    engine = DockerEngine(client=fake_docker, owner=OWNER, exit_network="no-such-network")
    with pytest.raises(EngineError):
        go(Broker(engine, journal, policy, vault, **wiring()), WITH)
    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]


def test_a_stop_that_failed_half_way_is_finished_by_the_next_one(broker, fake_docker, journal):
    room = go(broker, WITH)
    fake_docker.failing.add(f"network.remove {NAME}")
    with pytest.raises(EngineError):
        broker.stop(room)
    assert fake_docker.live == {} and NAME in fake_docker.nets and journal.get(room).stopped is None
    fake_docker.failing.clear()
    broker.stop(room)
    assert list(fake_docker.nets) == ["bridge"] and journal.get(room).stopped is not None


def test_the_sweep_removes_what_no_live_row_names_by_the_label_and_leaves_a_live_room(broker, fake_docker, journal, clock):
    kept = go(broker, WITH)
    lost = "ffffffffffffffff"
    DockerEngine(client=fake_docker, owner=OWNER).start(lost, parse(ENGINE_WITH))
    assert {n for n in fake_docker.live} == {NAME, PROXY, f"oa-room-{lost}", f"oa-room-{lost}-proxy"}
    broker.sweep()
    assert sorted(fake_docker.live) == [NAME, PROXY] and sorted(fake_docker.nets) == ["bridge", NAME]
    assert [r.room for r in journal.live()] == [kept]


def test_the_sweep_removes_its_own_network_with_no_room_and_leaves_one_that_is_not_the_brokers(
        broker, fake_docker):
    fake_docker.networks.create("someone-elses", internal=True)
    fake_docker.networks.create("no-owner", labels={LABEL: "unowned"})
    fake_docker.networks.create("oa-room-orphan", labels={LABEL: "orphan", OWNER_LABEL: OWNER})
    broker.sweep()
    assert sorted(fake_docker.nets) == ["bridge", "no-owner", "someone-elses"]


def test_the_sweep_leaves_another_brokers_room_alone_and_still_removes_its_own_orphan(broker, fake_docker):
    """A dev stack and a journey run a broker each on one engine; neither has a row for the other's rooms."""
    DockerEngine(client=fake_docker, owner="broker-b").start("bbbbbbbbbbbbbbbb", parse(ENGINE_WITH))
    DockerEngine(client=fake_docker, owner=OWNER).start("aaaaaaaaaaaaaaaa", parse(ENGINE_WITH))
    broker.sweep()
    assert sorted(fake_docker.live) == ["oa-room-bbbbbbbbbbbbbbbb", "oa-room-bbbbbbbbbbbbbbbb-proxy"]
    assert sorted(fake_docker.nets) == ["bridge", "oa-room-bbbbbbbbbbbbbbbb"]


def test_an_object_without_the_rooms_label_is_not_held_and_does_not_crash_the_sweep(broker, fake_docker):
    bare = FakeContainer(fake_docker, "bare", {"labels": {}})
    nulled = FakeContainer(fake_docker, "null", {"labels": None})  # the engine's JSON: `"Labels": null`
    fake_docker.containers.list = lambda **_kw: [bare, nulled]
    assert broker.sweep() == []


def test_an_engine_that_cannot_be_listed_leaves_an_orphan_for_the_next_sweep(broker, fake_docker):
    DockerEngine(client=fake_docker, owner=OWNER).start("ffffffffffffffff", parse(ENGINE_WITH))
    listing = fake_docker.containers.list
    fake_docker.containers.list = lambda **_kw: (_ for _ in ()).throw(OSError("down"))
    assert broker.sweep() == [] and len(fake_docker.live) == 2
    fake_docker.containers.list = listing
    broker.sweep()
    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]


def test_a_room_past_its_age_goes_with_its_proxy_and_network(broker, fake_docker, clock):
    go(broker, WITH)
    clock.now += ROOM_MAX_AGE_S + 1
    assert broker.sweep() == [ROOM] and fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]


@pytest.mark.parametrize("host", ["example.org", "api.github.com", "a-b.c-d.example.co.uk", "xn--bcher-kva.example",
                                  "h1.example.org", "x" * 63 + ".org"])
def test_a_name_the_acl_can_list_has_no_problem(host):
    assert egress.problem(host) is None


@pytest.mark.parametrize("host", ["0xa9.0xfe.0xa9.0xfe", "0x7f.0.0.0x1", "10.0.0.0x1", "0x7f000001", "0XA9.0XFE.0XA9.0XFE", "2130706433", "127.1", "0177.0.0.1",
                                  "a.b.0x", "example.0x7f", "example.12", "1.2.3.4.5"])
def test_a_host_whose_last_label_a_url_parser_reads_as_a_number_is_an_address_and_is_refused(host):
    """Node reads `0xa9.0xfe.0xa9.0xfe` as 169.254.169.254; the ACL would list only the name, and a card would call it a host."""
    found = egress.problem(host)
    assert found is not None and found[0] in ("host_syntax", "private_host")


@pytest.mark.parametrize("host", ["example.0xz", "example.x1", "0x.example.org", "0xa9.example.org", "a0x1.example.org", "x-1.example.org", "example.xn--abc", "example.com"])
def test_a_name_that_only_looks_like_a_number_is_a_name(host):
    assert egress.problem(host) is None


@attack("rt-57")
def test_the_proxys_config_allows_no_private_or_shared_range_so_the_default_deny_stands():
    """Smokescreen denies private, loopback, link-local and CGNAT (100.64.0.0/10) addresses and the IPv6 forms that embed an IPv4 one, unless the config names ranges to allow."""
    rendered = json.loads(egress.config())
    assert not {key for key in rendered if "allow" in key and key != "allow_missing_role"}
    assert "allow_ranges" not in rendered and "unsafe_allow_private_ranges" not in rendered and "deny_ranges" not in rendered


def test_the_rendered_acl_is_json_and_so_yaml_and_quotes_nothing_it_was_given():
    text = egress.acl(["b.example.org", "a.example.org"])
    assert json.loads(text) == yaml.safe_load(text)
    assert yaml.safe_load(text)["default"]["allowed_domains"] == ["a.example.org", "b.example.org"]


def test_the_proxys_log_names_every_option_it_relies_on_so_no_daemon_default_fills_one_in(broker, fake_docker):
    """A key the container leaves out is filled from the daemon's own `log-opts`, and a `mode` of `non-blocking` there makes the engine drop lines from a ring buffer with no."""
    go(broker, WITH)
    proxy = fake_docker.live[PROXY].kwargs["log_config"]
    assert (proxy.type, proxy.config) == ("json-file", {"max-size": "16m", "max-file": "2", "mode": "blocking"})
    room = fake_docker.live[NAME].kwargs["log_config"]
    assert room.type == "none", "a connector room's stdout is its answers, unstruck: the broker hears it on the attach, and the engine keeps none of it"


def test_a_one_shot_room_keeps_its_capped_log_which_is_how_its_output_is_read():
    from core.rooms.adapters import recipe
    from core.rooms.app.gated import deliver
    spec = parse({"image": IMAGE, "command": ["true"]})
    room = recipe.room_arguments(ROOM, spec, {}, deliver([], {}, {}, None))["log_config"]
    assert (room.type, room.config) == ("json-file", {"max-size": "1m", "max-file": "1"})
