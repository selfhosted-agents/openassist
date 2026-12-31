"""The card of a package install, from the filing to the end of the card (`docs/specs/plugins.md`, PNP-25)."""

from __future__ import annotations

import contextlib
import importlib
import json
import time

import pytest

from core.plugins.adapters import policystore
from core.plugins.app.install import InstallError
from core.plugins.app.installs import ACCEPTING, FAILED, NEEDS_ACCEPT, Installs, Sweep, execute
from core.security import audit as audit_mod
from tests.api.test_plugins_install import (  # noqa: F401  (the fixtures)
    api, card_of, connect, db_of, events, job_of, sentinel, tap, vault, world)
from tests.plugins.test_package_install import BLOCK, URL, files, source_of, tarball

install_routes = importlib.import_module("core.api.v1.plugins_install")
GIZMOS = "https://downloads.example.org/gizmos-1.0.tgz"


def package(world, name: str = "gadgets", url: str = URL, secret: str | None = None) -> str:
    """A package of the given name, one skill, one host and a secret of its own (`<name>-token`, or `secret`), offered at `url`; its source."""
    token = {"name": secret or f"{name}-token", "kind": "token", "var": "PACKAGE_TOKEN"}
    block = {"version": 1, "servers": {"worker": {**BLOCK["servers"]["worker"], "secrets": [token]}}}
    data = tarball(files(**{"plugin.json": json.dumps({"name": name, "version": "1.0"}).encode(),
                            "io.openassist/permissions.json": json.dumps(block).encode()}))
    world.packages[url] = data
    return source_of(data, url)


def staged(tmp_path) -> set[str]:
    """The jobs that have a skill staged between an install and its tap."""
    return {path.relative_to(tmp_path / "plugin-skills").parts[0] for path in (tmp_path / "plugin-skills").rglob("SKILL.md")}


def end(api, card_id: int) -> None:
    """The card ends without a tap, as a withdrawal or an expiry ends it: it is decided, and nothing acted on it."""
    with db_of(api) as conn:
        conn.execute("UPDATE approvals SET decided_at = 1, decision = 'withdrawn' WHERE id = ?", (card_id,))
        conn.commit()


def test_a_declined_card_takes_what_its_package_staged_with_it(api, world, tmp_path):
    card = card_of(api, package(world))
    assert staged(tmp_path) == {job_of(api, card)}
    assert tap(api, card, "deny").json()["decision"] == "denied"
    assert staged(tmp_path) == set()
    assert policystore.files().names() == ()


def test_a_decline_clears_the_install_the_console_holds_for_that_card_and_never_a_job_the_row_names(api, world, tmp_path):
    """The approvals table is writable by the agent's side: a row that names another install's job, or a path, takes nothing of theirs."""
    first, second = card_of(api, package(world)), card_of(api, package(world, "gizmos", GIZMOS))
    other = job_of(api, second)
    with db_of(api) as conn:
        conn.execute("UPDATE approvals SET input_digest = ? WHERE id = ?", (json.dumps({"job": other, "plugin": {}}, sort_keys=True), first))
        conn.commit()
    assert tap(api, first, "deny").json()["decision"] == "denied"
    assert staged(tmp_path) == {other}, "the first install's own staging went, and the second's stayed"
    assert tap(api, second, "deny").json()["decision"] == "denied"
    assert staged(tmp_path) == set()


def test_an_install_whose_card_could_not_be_filed_leaves_nothing_staged(api, world, tmp_path, monkeypatch):
    source = package(world)
    monkeypatch.setattr(audit_mod, "file_plugin_install", lambda *args, **kwargs: None)
    job = api.post("/api/v1/plugins/install", json={"source": source}).json()["job"]
    got = {}
    for _ in range(500):
        got = api.get(f"/api/v1/plugins/install/{job}").json()
        if got["state"] != "installing":
            break
    assert got["state"] == "failed" and "could not be filed" in got["error"]
    for _ in range(500):                                                  # the install's thread clears staging just after it says failed
        if not staged(tmp_path):
            break
        time.sleep(0.01)
    assert staged(tmp_path) == set()


def test_a_card_that_replaces_the_pending_card_of_the_same_plugin_takes_the_old_ones_staging_at_once(api, world, tmp_path):
    first = card_of(api, package(world))
    again = card_of(api, package(world, url=GIZMOS))
    assert again != first and staged(tmp_path) == {job_of(api, again)}, "the withdrawn card's skills went when the new card was filed"
    assert tap(api, first).status_code == 409, "the old card is gone: a tap on it is refused"


def test_a_card_that_ended_without_a_tap_is_swept_with_the_next_install_and_the_one_that_waits_stays(api, world, tmp_path):
    gone, waiting = card_of(api, package(world)), card_of(api, package(world, "gizmos", GIZMOS))
    kept = job_of(api, waiting)
    end(api, gone)
    assert len(staged(tmp_path)) == 2, "nothing has swept yet: the card ended and its skills wait for the next install or the hourly sweep"
    api.post("/api/v1/plugins/install", json={"source": "checked:widgets"})
    assert staged(tmp_path) == {kept}


def test_the_hourly_sweep_removes_what_an_expired_card_left_and_keeps_a_card_that_waits(api, world, tmp_path):
    gone, waiting = card_of(api, package(world)), card_of(api, package(world, "gizmos", GIZMOS))
    kept = job_of(api, waiting)
    end(api, gone)
    install_routes.sweep_staged(api.app.state.plugin_installs, api.app.state.openassist_db)
    assert staged(tmp_path) == {kept}
    end(api, waiting)
    install_routes.sweep_staged(api.app.state.plugin_installs, api.app.state.openassist_db)
    assert staged(tmp_path) == set()


def test_a_sweep_that_races_an_install_that_has_begun_leaves_its_staging():
    """`begin` sweeps under the lock it records the install under."""
    installs, swept = Installs(), []
    sweep = Sweep(lambda _id: False, swept.append)
    first, _ = installs.begin("package:a", lambda _id: False, sweep=sweep)
    assert swept == [{first.id}]
    second, _ = installs.begin("package:b", lambda _id: False, sweep=sweep)
    assert swept[-1] == {first.id, second.id}, "a running install is live whether or not its card exists"


def test_a_card_that_is_approved_and_not_yet_claimed_keeps_its_staging_through_a_sweep(api, world, tmp_path):
    """The decision is recorded before the accept claims the install."""
    card = card_of(api, package(world))
    with db_of(api) as conn:
        conn.execute("UPDATE approvals SET decided_at = 1, decision = 'approved' WHERE id = ?", (card,))
        conn.commit()
    install_routes.sweep_staged(api.app.state.plugin_installs, api.app.state.openassist_db)
    assert staged(tmp_path) == {job_of(api, card)}
    end(api, card)
    install_routes.sweep_staged(api.app.state.plugin_installs, api.app.state.openassist_db)
    assert staged(tmp_path) == set()


def test_an_install_a_tap_claimed_before_the_execute_looked_is_not_cleared_under_the_accept(tmp_path):
    """After the card is filed the install is the accept's: `execute` clears only an install that FAILED."""
    from tests.plugins.test_install_room import World

    class Tapped(Installs):
        def settle(self, install_id, state, **fields):
            super().settle(install_id, state, **fields)
            if state == NEEDS_ACCEPT:
                self.claim(install_id, fields["card_id"])

    cleared = []

    class Bundles:
        def keep(self, jobs):
            pass

        def clear(self, job):
            cleared.append(job)

    world, installs = World(tmp_path), Tapped()
    waiting, _ = installs.begin("checked:widgets", lambda _id: True)
    execute(installs, waiting, load=lambda: world.listed, file=lambda job, card: 7, bundles=Bundles(), **world.wiring())
    assert installs.get(waiting.id).state == ACCEPTING and cleared == [], "a claimed install keeps what it staged"
    failing, _ = installs.begin("checked:nothing", lambda _id: True)
    execute(installs, failing, load=lambda: world.listed, file=lambda job, card: None, bundles=Bundles(), **world.wiring())
    assert installs.get(failing.id).state == FAILED and cleared == [failing.id], "an install that failed is cleared"


def test_a_packages_card_says_its_host_is_the_taps_to_admit_for_its_room_alone_whatever_the_machines_list_says(api, world):
    """A package's hosts are admitted per room from the spec the tap seals (`gateway/internal/policy/pluginfile.go`)."""
    shown = []
    for admitted in ([".github.com"], [], ["api.gadgets.example"]):
        world.admitted = admitted
        shown.append(api.get(f"/api/v1/approvals/{card_of(api, package(world))}").json()["preview"]["plugin"])
    assert [card["unadmitted"] for card in shown] == [[], [], []] and not any(line.startswith("start:") for card in shown for line in card["cant"])
    assert shown[0]["can"] == shown[1]["can"] == shown[2]["can"]
    assert "reach api.gadgets.example (this tap lets only this connector's room reach it)" in shown[0]["can"]
    queue = api.get("/api/v1/approvals").json()
    assert "this tap lets only this connector's room reach it" in next(a for a in queue if a["preview"].get("plugin"))["preview"]["card_text"]


def test_the_tap_on_a_package_admits_its_hosts_for_its_room_and_adds_none_to_anything_the_agent_may_reach(api, world, sentinel, tmp_path):
    world.admitted = []
    body = tap(api, card_of(api, package(world))).json()
    assert body["status"] == "installed" and "gadgets" not in body["output"], "the card's page names it once, by its title: the result never says it again under its slug"
    assert "It is ready to use." in body["output"] and "It is off" not in body["output"]
    assert policystore.files().read("gadgets").spec.egress == ("api.gadgets.example",), "its host is in its own sealed spec, which the sentinel reads for its room"
    assert sentinel.asked == [("gadgets",)]
    assert not any(tmp_path.rglob("*overlay*")), "no host was added to anything the agent may reach"


def test_a_package_may_not_name_a_secret_that_a_card_waiting_for_its_tap_would_hold(api, world):
    card_of(api, package(world))
    job = api.post("/api/v1/plugins/install", json={"source": package(world, "gizmos", GIZMOS, secret="gadgets-token")}).json()["job"]
    got = {}
    for _ in range(500):
        got = api.get(f"/api/v1/plugins/install/{job}").json()
        if got["state"] != "installing":
            break
    assert got["state"] == "failed" and "gadgets-token" in got["error"] and "declares" in got["error"]


def test_a_newer_package_of_the_same_plugin_may_name_the_secret_of_the_card_it_replaces(api, world):
    first = card_of(api, package(world))
    assert card_of(api, package(world, url=GIZMOS)) != first


def test_two_cards_that_both_got_through_the_read_cannot_both_be_tapped_for_one_secret(api, world, sentinel):
    """The read is early feedback; the tap is the commit. A plugin installed while another card waited, and naming the same secret, refuses it."""
    from core.plugins.domain.workload_spec import WorkloadSpec
    from core.plugins.domain.settings import Settings
    from tests.plugins import widgets
    card = card_of(api, package(world))
    spec = WorkloadSpec.from_dict({**widgets.spec_dict("other"), "secret_names": ["gadgets-token"]})
    policystore.files().install(spec, widgets.TOOLS, Settings.from_dict(widgets.SETTINGS), rev=None)
    reply = tap(api, card).json()
    assert reply["status"] == "failed" and "gadgets-token" in reply["output"] and "already installed declares" in reply["output"]
    assert policystore.files().names() == ("other",) and sentinel.asked == []


def test_a_failure_of_the_build_does_not_overwrite_an_install_a_tap_has_claimed():
    installs = Installs()
    kept, _ = installs.begin("package:a", lambda _id: True)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=7, result=None)
    installs.settle(kept.id, ACCEPTING, card_id=7)
    installs.fail(kept.id, "the build stopped")
    assert installs.get(kept.id).state == ACCEPTING, "an accepting install is the accept's"
    other, _ = installs.begin("package:b", lambda _id: True)
    installs.fail(other.id, "the build stopped")
    assert (installs.get(other.id).state, installs.get(other.id).error) == (FAILED, "the build stopped")


def test_a_sweep_that_cannot_read_its_cards_does_not_fail_the_install_it_follows(tmp_path):
    from tests.plugins.test_install_room import World

    class Broken:
        def keep(self, jobs):
            pass

        def clear(self, job):
            raise AssertionError("an install that waits is not cleared")

    def unreadable(_id):
        raise OSError("the approvals could not be read")

    world, installs = World(tmp_path), Installs()
    waiting, _ = installs.begin("package:other", lambda _id: True)
    installs.settle(waiting.id, NEEDS_ACCEPT, card_id=9)          # a card the sweep has to look up, and cannot
    kept, _ = installs.begin("checked:widgets", lambda _id: True)
    execute(installs, kept, load=lambda: world.listed, file=lambda job, card: 7, bundles=Broken(), sweep=Sweep(unreadable, Broken().keep),
            **world.wiring())
    assert installs.get(kept.id).state == NEEDS_ACCEPT and installs.get(kept.id).card_id == 7


def test_a_begin_whose_sweep_cannot_read_its_cards_still_begins_and_removes_nothing():
    """The sweep is a clean-up."""
    installs, swept = Installs(), []
    waiting, _ = installs.begin("package:other", lambda _id: True)
    installs.settle(waiting.id, NEEDS_ACCEPT, card_id=9)

    def unreadable(_id):
        raise OSError("the approvals could not be read")

    kept, fresh = installs.begin("package:a", lambda _id: True, sweep=Sweep(unreadable, swept.append))
    assert fresh and kept.state == "installing" and swept == [], "nothing was removed: what stands could not be told"
    again, fresh = installs.begin("package:a", lambda _id: True, sweep=Sweep(lambda _id: True, swept.append))
    assert again is kept and not fresh, "the source is the one install, not a second one behind a stuck record"
    installs.fail(kept.id, "ended")
    third, fresh = installs.begin("package:a", lambda _id: True)
    assert fresh and third is not kept, "and when it ends the source can be added again"


def test_an_install_waits_for_its_tap_before_the_sweep_runs_so_a_tap_in_the_gap_after_the_filing_is_not_missed(tmp_path):
    from tests.plugins.test_install_room import World

    world, installs, seen = World(tmp_path), Installs(), []
    kept, _ = installs.begin("checked:widgets", lambda _id: True)
    sweep = Sweep(lambda _id: True, lambda jobs: seen.append(kept.state))     # not `installs.get`: the sweep holds the lock
    execute(installs, kept, load=lambda: world.listed, file=lambda job, card: 7, sweep=sweep, **world.wiring())
    assert seen == [NEEDS_ACCEPT], "settle, then sweep: the longer the sweep takes, the later nothing is left unclaimable"


def test_a_tap_before_the_install_waits_is_refused_with_the_true_sentence_and_ends_the_install_that_then_waits_on_its_card():
    """The decision is recorded before the accept claims the install."""
    installs = Installs()
    kept, _ = installs.begin("package:a", lambda _id: True)
    with pytest.raises(InstallError, match="was not ready for a tap yet when the card was answered.*Add the connector again"):
        installs.claim(kept.id, 7)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=7, result=None)
    got = installs.get(kept.id)
    assert got.state == FAILED and "was not ready for a tap when the card was answered" in got.error and "Add the connector again" in got.error
    with pytest.raises(InstallError, match="not waiting for a tap"):
        installs.claim(kept.id, 7)
    other, _ = installs.begin("package:b", lambda _id: True)
    with pytest.raises(InstallError):
        installs.claim(other.id, 9)
    installs.settle(other.id, NEEDS_ACCEPT, card_id=8, result=None)
    assert installs.get(other.id).state == NEEDS_ACCEPT, "a refused tap for another card does not end the install"


def test_execute_ends_an_install_whose_card_was_tapped_in_the_gap_and_clears_what_it_staged(tmp_path):
    from tests.plugins.test_install_room import World

    cleared, world, installs = [], World(tmp_path), Installs()

    class Bundles:
        def keep(self, jobs):
            pass

        def clear(self, job):
            cleared.append(job)

    kept, _ = installs.begin("checked:widgets", lambda _id: True)

    def filed_then_tapped(job, card):
        with contextlib.suppress(InstallError):
            installs.claim(job, 7)               # the owner's tap, refused: the install is still being made
        return 7

    execute(installs, kept, load=lambda: world.listed, file=filed_then_tapped, bundles=Bundles(), **world.wiring())
    assert installs.get(kept.id).state == FAILED and cleared == [kept.id]
    assert installs.declared(lambda _id: True, "other") == frozenset(), "and it reserves no secret name"
    waiting, _ = installs.begin("checked:widgets", lambda _id: True)
    execute(installs, waiting, load=lambda: world.listed, file=lambda job, card: 8, bundles=Bundles(), **world.wiring())
    assert installs.get(waiting.id).state == NEEDS_ACCEPT, "a card nobody tapped early is left waiting"


def test_a_tap_that_claims_the_install_once_it_waits_is_the_accepts_and_nothing_ends_it(tmp_path):
    from tests.plugins.test_install_room import World

    class Tapped(Installs):
        def settle(self, install_id, state, **fields):
            super().settle(install_id, state, **fields)
            if state == NEEDS_ACCEPT:
                self.claim(install_id, fields["card_id"])

    world, installs, cleared = World(tmp_path), Tapped(), []

    class Bundles:
        def keep(self, jobs):
            pass

        def clear(self, job):
            cleared.append(job)

    kept, _ = installs.begin("checked:widgets", lambda _id: True)
    execute(installs, kept, load=lambda: world.listed, file=lambda job, card: 7, bundles=Bundles(), **world.wiring())
    assert installs.get(kept.id).state == ACCEPTING and cleared == []


def test_a_package_card_tapped_the_moment_it_was_filed_is_not_left_waiting_with_its_secret_reserved(api, world, tmp_path, monkeypatch):
    real = audit_mod.file_plugin_install

    def filed_then_tapped(conn, **kwargs):
        card = real(conn, **kwargs)
        with contextlib.suppress(InstallError):
            api.app.state.plugin_installs.claim(kwargs["job"], card)       # what the accept does first; the install is still being made
        return card

    monkeypatch.setattr(audit_mod, "file_plugin_install", filed_then_tapped)
    job = api.post("/api/v1/plugins/install", json={"source": package(world)}).json()["job"]
    got = {}
    for _ in range(500):
        got = api.get(f"/api/v1/plugins/install/{job}").json()
        if got["state"] != "installing":
            break
    assert got["state"] == "failed" and "was not ready for a tap when the card was answered" in got["error"] and staged(tmp_path) == set()
    monkeypatch.setattr(audit_mod, "file_plugin_install", real)
    assert card_of(api, package(world, "gizmos", GIZMOS, secret="gadgets-token")), "the secret name is free again, without a restart"


def test_taps_on_forged_rows_cannot_fill_the_memory_of_early_taps():
    """A cap on what an install remembers could be filled by taps on rows naming its job."""
    installs = Installs()
    kept, _ = installs.begin("package:a", lambda _id: True)
    for forged in range(100, 140):
        with pytest.raises(InstallError):
            installs.claim(kept.id, forged)
    with pytest.raises(InstallError):
        installs.claim(kept.id, 7)
    installs.settle(kept.id, NEEDS_ACCEPT, card_id=7, result=None)
    assert installs.get(kept.id).state == FAILED
