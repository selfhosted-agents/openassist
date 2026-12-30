"""The LAN exception (`docs/specs/plugins.md`): a host of the owner's own network, named in the plugin's spec."""

from __future__ import annotations

import copy

import pytest

from core.plugins.app import roomspec
from core.plugins.domain import block, growth, installcard
from core.plugins.domain.canonical import seal
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.workload.lan import Lan, colon
from tests.contract.schema_oracle import check
from tests.plugins import widgets
from tests.plugins.test_install_room import World, entry_raw
from tests.plugins.labfile import make_ca

PIN = "sha256:" + "ab" * 32
#: Every `https` entry pins its host's certificate; `http` carries none (and is refused for a plugin that holds a secret).
PVE = {"host": "node1.home.arpa", "address": "10.123.0.10", "port": 8006, "scheme": "https", "tls": {"pin": PIN}}


def http(**change) -> dict:
    """`PVE` spoken to over plain http: no certificate to pin."""
    return {**{k: v for k, v in PVE.items() if k != "tls"}, "scheme": "http", **change}


def entry_with(*, hosts=("api.widgets.example",), lan=(PVE,), secrets=True, **more) -> dict:
    raw = entry_raw()
    server = raw["block"]["servers"]["widgets"]
    server["hosts"] = list(hosts)
    if lan is not None:
        server["lan"] = [dict(row) for row in lan]
    if not secrets:
        del server["secrets"]
    server.update(more)
    return raw


def parsed(**change):
    return block.parse_entry(entry_with(**change))


def test_a_home_name_is_refused_as_a_host_and_accepted_as_the_exact_host_of_a_lan_entry():
    with pytest.raises(ValueError, match="only this machine or its network answers"):
        parsed(hosts=("node1.home.arpa",), lan=None)
    (server,) = parsed().block.servers
    assert server.hosts == ("api.widgets.example",)
    assert [row.to_dict() for row in server.lan] == [PVE]


def test_the_second_host_of_the_same_spec_keeps_the_name_rule():
    with pytest.raises(ValueError, match="only this machine or its network answers"):
        parsed(hosts=("api.widgets.example", "node2.home.arpa"))


def test_a_name_in_both_lists_is_listed_in_one_place():
    """A public name pinned to a private address would be reached two ways: through the proxy's DNS and through its pin."""
    with pytest.raises(ValueError, match="also in hosts"):
        parsed(lan=({**PVE, "host": "api.widgets.example"},))


@pytest.mark.parametrize("name", ["node1.home.arpa", "homeassistant.local", "nas.lan", "grafana", "status.home.arpa", "kuma.internal"])
def test_the_names_a_home_network_answers_are_accepted_as_a_lan_host(name):
    (server,) = parsed(lan=({**PVE, "host": name},)).block.servers
    assert server.lan[0].host == name


@pytest.mark.parametrize("name", ["*.home.arpa", "NODE1.home.arpa", "node1.home.arpa:8006", "http://node1.home.arpa", "10.123.0.10", "10",
                                  "node1.0x7f", "localhost", "a.localhost", "node 1.home.arpa", "", ".home.arpa", "x" * 300])
def test_a_lan_host_is_one_exact_name(name):
    with pytest.raises(ValueError, match=r"lan[.:]"):
        parsed(lan=({**PVE, "host": name},))


@pytest.mark.parametrize("address", ["10.0.0.5", "10.255.255.254", "172.16.0.1", "172.20.1.1", "172.31.255.1", "10.123.0.10", "192.168.0.1",
                                     "fd00::1", "fc00::5", "fdaa:bbcc::10", "100.64.0.1", "100.100.100.100", "100.127.255.254"])
def test_the_three_private_classes_of_a_home_network_are_allowed(address):
    assert parsed(lan=({**PVE, "address": address},)).block.servers[0].lan[0].address == address


@pytest.mark.parametrize("address, why", [
    ("10.123.0.0/24", "one IP address"), ("10.123.0.*", "one IP address"), ("*", "one IP address"), ("10.0.0.0/8", "one IP address"),
    ("node1.home.arpa", "one IP address"), ("", "one IP address"), ("10.123.0.10 ", "one IP address"), ("010.0.0.1", "one IP address"),
    ("FD00::1", "its one spelling"), ("fd00:0:0:0:0:0:0:1", "its one spelling"), ("fd00::0001", "its one spelling"),
    ("127.0.0.1", "loopback"), ("127.1.2.3", "loopback"), ("::1", "loopback"),
    ("0.0.0.0", "unspecified"), ("::", "unspecified"),
    ("169.254.169.254", "link-local"), ("169.254.0.1", "link-local"), ("fe80::1", "link-local"),
    ("224.0.0.1", "multicast"), ("239.255.255.250", "multicast"), ("ff02::1", "multicast"),
    ("255.255.255.255", "broadcast"),
    ("8.8.8.8", "not a private address"), ("1.1.1.1", "not a private address"), ("172.32.0.1", "not a private address"),
    ("100.128.0.1", "not a private address"), ("192.169.0.1", "not a private address"), ("2001:db8::1", "not a private address"),
    ("::ffff:10.0.0.5", "IPv6 dress"), ("::ffff:10.123.0.10", "IPv6 dress"), ("2002:c0a8:10a::1", "IPv6 dress"),
    ("172.17.0.1", "Docker"), ("172.17.5.9", "Docker"), ("192.168.65.254", "Docker"), ("192.168.65.1", "Docker"),
])
def test_an_address_that_is_not_one_private_host_is_refused_at_parse(address, why):
    with pytest.raises(ValueError, match=why):
        parsed(lan=({**PVE, "address": address},))


@pytest.mark.parametrize("change", [{"port": 0}, {"port": 65536}, {"port": -1}, {"port": "8006"}, {"port": True}, {"port": 80.5},
                                    {"scheme": "ftp"}, {"scheme": "HTTP"}, {"scheme": ""}, {"extra": 1}])
def test_a_port_and_a_scheme_are_exact(change):
    with pytest.raises(ValueError, match=r"lan[.:]"):
        parsed(lan=({**PVE, **change},))


def test_an_entry_names_all_four_things():
    for key in ("host", "address", "port", "scheme"):
        with pytest.raises(ValueError, match=r"lan[.:]"):
            parsed(lan=({k: v for k, v in PVE.items() if k != key},))


def test_a_host_is_listed_once_and_at_most_eight_hosts():
    with pytest.raises(ValueError, match="listed once"):
        parsed(lan=(PVE, {**PVE, "address": "10.123.0.11"}))
    many = [{**PVE, "host": f"pve{i}.home.arpa"} for i in range(9)]
    with pytest.raises(ValueError, match="at most 8"):
        parsed(lan=many)
    assert len(parsed(lan=many[:8]).block.servers[0].lan) == 8


def spec_of(tmp_path, **change):
    tmp_path.mkdir(parents=True, exist_ok=True)
    world = World(tmp_path, entry_with(secrets=False, **change))
    return world, world.run()


def test_the_proposed_spec_seals_the_entry_and_the_digest_covers_it(tmp_path):
    _, done = spec_of(tmp_path)
    assert [row.to_dict() for row in done.spec.lan] == [PVE]
    assert done.spec.egress == ("api.widgets.example",)            # the name rule's list is not widened
    body = done.spec.to_dict()
    assert body["lan"] == [PVE] and WorkloadSpec.from_dict(body) == done.spec
    moved = seal(WorkloadSpec.from_dict({**body, "lan": [{**PVE, "address": "10.123.0.11"}]}))
    assert moved.identity.digest != done.spec.identity.digest


def test_a_spec_with_no_lan_entry_is_unchanged_and_writes_no_key(tmp_path):
    world = World(tmp_path)
    done = world.run()
    assert done.spec.lan == () and "lan" not in done.spec.to_dict()
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)
    assert "lan" not in card


def test_a_stored_spec_with_a_bad_lan_entry_is_not_read():
    body = widgets.spec_dict()
    for bad in ({**PVE, "address": "127.0.0.1"}, {**PVE, "address": "10.0.0.0/8"}, {**PVE, "host": "*.home.arpa"}):
        with pytest.raises(ValueError):
            WorkloadSpec.from_dict({**body, "lan": [bad]})
    with pytest.raises(ValueError, match="also in hosts"):
        WorkloadSpec.from_dict({**body, "lan": [{**PVE, "host": "api.widgets.example"}]})


def test_the_schema_and_the_dataclass_agree_on_a_lan_entry():
    body = {**widgets.spec_dict(), "lan": [PVE, http(host="ha.local", address="fd00::7", port=8123)]}
    body["secret_names"], body["secrets"] = [], []
    assert check(body, "workload-spec.schema.json") == []
    assert check({**body, "lan": [PVE]}, "workload-spec.schema.json") == []
    for bad in ({**PVE, "port": 0}, {**PVE, "scheme": "ftp"}, {**PVE, "host": "*.home.arpa"}, {**PVE, "extra": 1},
                {**PVE, "scheme": "http"}, {**PVE, "tls": {"pin": "md5:ab"}}, {k: v for k, v in PVE.items() if k != "tls"}):
        assert check({**body, "lan": [bad]}, "workload-spec.schema.json"), bad


def test_the_card_names_the_entry_in_can_and_in_its_own_list_and_does_not_widen_the_hosts(tmp_path):
    world, done = spec_of(tmp_path)
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)
    assert card["lan"] == [PVE] and card["hosts"] == ["api.widgets.example"]
    assert "reach node1.home.arpa on your own network, at 10.123.0.10 port 8006" in card["can"]
    assert "reach any other host" in card["cant"]
    text = installcard.text(card)
    assert "reach node1.home.arpa on your own network, at 10.123.0.10 port 8006" in text
    assert "checked at each start, the host's certificate must have this fingerprint: ab:ab:ab:ab" in text, "what is checked and when, not what was read"
    assert "this host's certificate:" not in text and "is accepted" not in text, "no claim about what else the room trusts: a runtime's own roots stay, and a connector's code can turn verification off"


def test_a_plugin_that_reaches_only_the_owners_network_says_so_and_not_that_it_reaches_no_host(tmp_path):
    _, done = spec_of(tmp_path, hosts=())
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)
    assert "reach no host" not in card["can"] and card["hosts"] == []
    assert "reach any other host" in card["cant"] and "reach the network" not in card["cant"]


def test_an_entry_over_http_says_it_is_unencrypted_across_the_network(tmp_path):
    _, done = spec_of(tmp_path, lan=(http(port=8123),))
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)
    assert "reach node1.home.arpa on your own network, at 10.123.0.10 port 8123, unencrypted across your network" in card["can"]


def test_the_sentinels_allowlist_is_not_asked_about_a_lan_host(tmp_path):
    world, done = spec_of(tmp_path)
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment, unadmitted=())
    assert card["unadmitted"] == []                        # `admission.unadmitted(spec.egress, ...)` is the sentinel's list, and a LAN host is not on it


def test_a_new_host_or_a_moved_address_port_or_scheme_is_a_new_tap(tmp_path):
    _, done = spec_of(tmp_path, lan=())
    plain = done.spec
    _, with_pve = spec_of(tmp_path / "b")
    assert growth.grown(plain, with_pve.spec) == ("reach node1.home.arpa on your own network at 10.123.0.10 port 8006",)
    assert growth.grown(with_pve.spec, with_pve.spec) == ()
    for number, moved_to in enumerate(({**PVE, "address": "10.123.0.11"}, {**PVE, "port": 8007}, {**PVE, "tls": {"pin": "sha256:" + "cd" * 32}}, http())):
        _, moved = spec_of(tmp_path / f"c{number}", lan=(moved_to,))
        assert growth.grown(with_pve.spec, moved.spec), moved_to
    assert growth.grown(with_pve.spec, plain) == ()        # taking an entry away grows nothing


def test_an_update_that_changes_what_a_host_is_trusted_by_says_so_with_both_fingerprints_and_not_only_that_it_reaches_the_host(tmp_path):
    """Proxmox moved from a leaf pin to a CA: the card must say that the plugin now trusts every certificate that CA issued, and which CA, where it trusted one certificate."""
    ca_a, ca_b = make_ca("CA a"), make_ca("CA b")
    pins_a, pins_b = (Lan.from_dict({**PVE, "tls": {"ca": ca}}).ca_pin for ca in (ca_a, ca_b))
    _, leaf = spec_of(tmp_path / "leaf", lan=(PVE,))
    _, by_a = spec_of(tmp_path / "a", lan=({**PVE, "tls": {"ca": ca_a}},))
    _, by_b = spec_of(tmp_path / "b", lan=({**PVE, "tls": {"ca": ca_b}},))
    assert growth.grown(leaf.spec, by_a.spec) == (f"trust node1.home.arpa by any certificate issued by the CA with fingerprint {colon(pins_a)}, where it trusted the one certificate with fingerprint {colon(PIN)}",)
    assert growth.grown(by_a.spec, by_b.spec) == (f"trust node1.home.arpa by any certificate issued by the CA with fingerprint {colon(pins_b)}, where it trusted any certificate issued by the CA with fingerprint {colon(pins_a)}",)
    _, moved = spec_of(tmp_path / "moved", lan=({**PVE, "address": "10.123.0.11", "tls": {"ca": ca_a}},))
    assert growth.grown(by_a.spec, moved.spec) == ("reach node1.home.arpa on your own network at 10.123.0.11 port 8006",), "the address moved and the trust did not: only the reach is said"


def test_an_entry_the_block_never_named_cannot_reach_the_spec(tmp_path):
    raw = copy.deepcopy(entry_with(secrets=False))
    del raw["block"]["servers"]["widgets"]["lan"]
    done = World(tmp_path, raw).run()
    assert done.spec.lan == ()


def test_the_room_a_stored_spec_makes_names_the_entry_and_the_ticket_is_on_it(tmp_path):
    """core derives the room for the sentinel's ticket from the stored spec and hostd derives it again from the same file (`roomspec.stored_room`): both carry the entry."""
    _, done = spec_of(tmp_path)
    allow = Settings.from_dict({"tools": {t["name"]: t["default_posture"] for t in installcard.build(
        done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)["tools"]}, "tier_override": None, "runtime": None, "files": []})
    room = roomspec.stored_room(done.spec, done.tools, allow)
    assert [row.to_dict() for row in room.spec.lan] == [PVE] and room.spec.hosts == ("api.widgets.example",)
    _, plain = spec_of(tmp_path / "plain", lan=())
    bare = roomspec.stored_room(plain.spec, plain.tools, allow)
    assert bare.spec.lan == () and bare.spec.digest() != room.spec.digest()


@pytest.mark.parametrize("secrets", [True, False])
def test_an_https_entry_with_no_pin_is_refused_whether_or_not_the_plugin_holds_a_secret(secrets):
    """A certificate that changes is a new tap; an entry with no pin cannot honour that. And a port that speaks http under an `https` entry would pass a secret in clear."""
    unpinned = {k: v for k, v in PVE.items() if k != "tls"}
    with pytest.raises(ValueError, match=r"lan\.tls: an https entry pins"):
        parsed(lan=(unpinned,), secrets=secrets)
    assert parsed(lan=(PVE,), secrets=secrets).block.servers[0].lan[0].pin == PIN


def test_an_http_entry_is_still_allowed_for_a_plugin_with_no_secret_and_carries_no_pin():
    assert parsed(lan=(http(),), secrets=False).block.servers[0].lan[0].pin == ""
    with pytest.raises(ValueError, match="holds a secret"):
        parsed(lan=(http(),), secrets=True)


def test_an_ssh_entry_is_allowed_with_a_secret_and_carries_no_certificate_pin():
    """An SSH key never crosses the wire, so the clear-text rule does not apply; a certificate pin has no meaning for it."""
    ssh = {"host": "node1.home.arpa", "address": "10.123.0.31", "port": 22, "scheme": "ssh"}
    (server,) = parsed(lan=(ssh,), secrets=True).block.servers
    assert (server.lan[0].scheme, server.lan[0].pin, server.lan[0].proxy_address) == ("ssh", "", "10.123.0.31:22")
    with pytest.raises(ValueError, match="https entry alone"):
        parsed(lan=({**ssh, "tls": {"pin": PIN}},), secrets=True)


SSH = {"host": "node1.home.arpa", "address": "10.123.0.31", "port": 22, "scheme": "ssh"}


@pytest.mark.parametrize("port", [80, 443, 2222, 8006, 21])
def test_an_ssh_entry_is_port_22_and_no_other_in_the_block_the_spec_and_the_room(port):
    """The proxy grants a raw CONNECT to `address:port` whatever the scheme says, so `ssh` on port 80 would be an unpinned, plaintext path that carries a secret."""
    with pytest.raises(ValueError, match=r"lan\.port"):
        parsed(lan=({**SSH, "port": port},), secrets=True)
    with pytest.raises(ValueError, match=r"lan\.port"):
        WorkloadSpec.from_dict({**widgets.spec_dict(), "lan": [{**SSH, "port": port}]})
    with pytest.raises(ValueError, match=r"lan\.port"):
        Lan.from_dict({**SSH, "port": port})


def test_an_ssh_entry_is_the_checked_lists_alone_and_a_package_block_with_one_is_refused():
    server = {"image": widgets.entry_dict()["block"]["servers"]["widgets"]["image"], "lan": [SSH]}
    with pytest.raises(ValueError, match="checked list"):
        block.parse({"version": 1, "servers": {"widgets": server}})
    with pytest.raises(ValueError, match=r"lan\.port"):
        block.parse({"version": 1, "servers": {"widgets": {**server, "lan": [{**SSH, "port": 80}]}}}, checked=True)
    assert block.parse({"version": 1, "servers": {"widgets": server}}, checked=True).servers[0].lan[0].scheme == "ssh"
    assert block.parse({"version": 1, "servers": {"widgets": {**server, "lan": [PVE]}}}).servers[0].lan[0].scheme == "https"


@pytest.mark.parametrize("origin, taken", [(None, True), ("checked:widgets", True), ("registry:example/widgets", False), (f"package:https://example.org/w.tgz#sha256={'ab' * 32}", False)])
def test_a_spec_that_did_not_come_from_the_checked_list_carries_no_ssh_entry(origin, taken):
    raw = {**widgets.spec_dict(), "lan": [SSH], **({"origin": origin} if origin else {})}
    if taken:
        assert WorkloadSpec.from_dict(raw).lan[0].scheme == "ssh"
    else:
        with pytest.raises(ValueError, match="checked list"):
            WorkloadSpec.from_dict(raw)


def test_a_plugin_that_holds_a_secret_ends_up_https_and_pinned_on_every_entry():
    second = {**PVE, "host": "ha.home.arpa", "address": "10.123.0.20", "port": 8123}
    (server,) = parsed(lan=(PVE, second), secrets=True).block.servers
    assert [(row.scheme, row.pin) for row in server.lan] == [("https", PIN)] * 2


def test_the_sealed_spec_and_its_room_refuse_an_unpinned_https_entry_too():
    unpinned = {k: v for k, v in PVE.items() if k != "tls"}
    with pytest.raises(ValueError, match=r"lan\.tls"):
        WorkloadSpec.from_dict({**widgets.spec_dict(), "lan": [unpinned]})


def test_a_plugin_that_reaches_only_the_owners_network_shows_the_exfil_and_untrusted_legs_on_its_card(tmp_path):
    """The legs are what the lethal trifecta is read from: a note carried out through a LAN host is carried out, and what comes back is text a stranger's device chose."""
    _, done = spec_of(tmp_path, hosts=())
    card = installcard.build(done.entry, done.origin, done.spec, done.tools, done.effects, done.assessment)
    legs = {tool["name"]: tool["legs"] for tool in card["tools"]}
    assert card["hosts"] == [] and legs["get_me"]["exfil"] is True and legs["get_me"]["untrusted"] is True
    assert legs["create_issue"]["exfil"] is True and legs["create_issue"]["untrusted"] is False
    _, none = spec_of(tmp_path / "none", hosts=(), lan=())
    bare = installcard.build(none.entry, none.origin, none.spec, none.tools, none.effects, none.assessment)
    assert {tool["name"]: tool["legs"]["exfil"] for tool in bare["tools"]}["get_me"] is False
