"""An installed plugin whose image is gone is made ready again by the door an install uses (`core/plugins/app/prepare.py`). The plugin store is the
product's own on a temporary directory; the rooms broker is a stand-in that holds images by key and records each pull."""

from __future__ import annotations

import pytest

from core.plugins.app.prepare import BACKOFF_S, FAILED, PREPARING, RECENT_S, Prepare, Preparing
from core.plugins.ports import Held, Unavailable
from tests.plugins.test_uninstall import KEY, World


class Broker:
    """Holds images by key; a pull of the image puts `key` back unless told it comes out as another."""

    def __init__(self, held: set[str]) -> None:
        self.keys, self.pulled = held, []
        self.down = self.pull_fails = False
        self.comes_out_as: str | None = None

    def held(self) -> frozenset[str]:
        if self.down:
            raise Unavailable("the rooms broker could not be reached")
        return frozenset(self.keys)

    def pull(self, image) -> Held:
        self.pulled.append(image.ref)
        if self.pull_fails:
            raise Unavailable("the engine did not pull the image: manifest unknown")
        self.keys.add(self.comes_out_as or KEY)
        return Held({})


@pytest.fixture
def world(tmp_path) -> World:
    one = World(tmp_path)
    one.install("widgets")
    return one


def test_a_plugin_whose_image_is_held_is_not_pulled_and_has_no_state(world):
    broker = Broker({KEY})
    prepare = Prepare(world.store, broker)
    prepare.check()
    assert broker.pulled == [] and prepare.state("widgets") is None


def test_a_lost_image_is_pulled_again_by_the_install_door_and_the_plugin_is_ready(world):
    broker = Broker(set())
    prepare = Prepare(world.store, broker)
    prepare.check()
    assert broker.pulled == ["ghcr.io/example/widget-mcp-server"] and KEY in broker.keys
    assert prepare.state("widgets") is None


def test_a_pull_that_fails_says_plainly_what_to_do_and_try_again_works(world):
    broker = Broker(set())
    broker.pull_fails = True
    prepare = Prepare(world.store, broker)
    prepare.check(["widgets"])
    said = prepare.state("widgets")
    assert said is not None and said.state == FAILED
    assert "Widgets could not be made ready again" in said.says and "Try again" in said.says and "remove Widgets and add it again" in said.says
    assert "broker" not in said.says.split(":", 1)[0]
    ran: list = []
    prepare.kick("widgets", spawn=ran.append)
    assert ran == [], "a failed connector is not pulled again on every read of its page"
    broker.pull_fails = False
    prepare.kick("widgets", force=True, spawn=lambda job: job())
    assert prepare.state("widgets") is None and KEY in broker.keys


def test_an_image_that_comes_out_different_is_said_and_never_adopted(world):
    broker = Broker(set())
    broker.comes_out_as = "ee" * 32
    prepare = Prepare(world.store, broker)
    prepare.check()
    said = prepare.state("widgets")
    assert said is not None and said.state == FAILED and "different from the version you accepted" in said.says


def test_a_broker_that_cannot_be_asked_changes_nothing(world):
    broker = Broker(set())
    broker.down = True
    prepare = Prepare(world.store, broker)
    prepare.check()
    assert broker.pulled == [] and prepare.state("widgets") is None


def test_one_pull_of_a_plugin_at_a_time_and_the_page_says_preparing_meanwhile(world):
    broker = Broker(set())
    prepare = Prepare(world.store, broker)
    seen: list = []
    real = broker.pull

    def slow(image):
        seen.append(prepare.state("widgets"))
        prepare.kick("widgets", force=True, spawn=lambda job: job())      # a second ask while the first runs
        return real(image)

    broker.pull = slow
    prepare.check()
    assert seen == [Preparing(PREPARING)] and broker.pulled == ["ghcr.io/example/widget-mcp-server"]
    assert Preparing(FAILED, "x").to_dict() == {"state": FAILED, "says": "x"} and Preparing(PREPARING).to_dict() == {"state": PREPARING}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_page_read_says_preparing_at_once_though_the_pull_runs_later(world):
    """The pull runs on its own thread: the read that started it already says `preparing`, and the Try again answer is never `null` for a lost image."""
    broker = Broker(set())
    prepare = Prepare(world.store, broker)
    later: list = []
    prepare.kick("widgets", spawn=later.append)
    assert prepare.state("widgets") == Preparing(PREPARING) and broker.pulled == [], "claimed before the thread ran"
    prepare.kick("widgets", force=True, spawn=later.append)
    assert len(later) == 1, "one pull of a connector at a time"
    later[0]()
    assert prepare.state("widgets") is None and KEY in broker.keys


def test_a_held_image_is_never_said_to_be_preparing(world):
    prepare = Prepare(world.store, Broker({KEY}))
    later: list = []
    prepare.kick("widgets", spawn=later.append)
    assert later == [] and prepare.state("widgets") is None


@pytest.mark.parametrize("boom", [TypeError("a reply that is not an object"), KeyError("key")])
def test_any_error_of_the_pull_ends_at_failed_and_never_leaves_it_preparing(world, boom):
    broker = Broker(set())

    def pull(image):
        raise boom

    broker.pull = pull
    prepare = Prepare(world.store, broker)
    prepare.check()
    said = prepare.state("widgets")
    assert said is not None and said.state == FAILED and type(boom).__name__ in said.says


def test_a_failure_backs_off_ten_minutes_then_thirty_then_two_hours_and_try_again_starts_over(world):
    broker = Broker(set())
    broker.pull_fails = True
    clock = Clock()
    prepare = Prepare(world.store, broker, clock=clock)
    prepare.check()
    assert len(broker.pulled) == 1
    for wait in BACKOFF_S + (BACKOFF_S[-1],):
        clock.now += wait - 1
        prepare.check()
        tried = len(broker.pulled)
        clock.now += 1
        prepare.check()
        assert len(broker.pulled) == tried + 1, f"tried again after {wait}s and not before"
    assert BACKOFF_S == (600.0, 1800.0, 7200.0)
    clock.now += 1
    prepare.kick("widgets", force=True, spawn=lambda job: job())
    assert len(broker.pulled) == tried + 2, "Try again does not wait"
    clock.now += BACKOFF_S[0]
    prepare.check()
    assert len(broker.pulled) == tried + 3, "and the count started over at ten minutes"


def test_a_page_read_soon_after_the_last_check_asks_the_broker_nothing(world):
    broker = Broker({KEY})
    asked = []
    real = broker.held
    broker.held = lambda: (asked.append(1), real())[1]
    clock = Clock()
    prepare = Prepare(world.store, broker, clock=clock)
    prepare.kick("widgets", spawn=lambda job: job())
    clock.now += RECENT_S - 0.1
    prepare.kick("widgets", spawn=lambda job: job())
    assert len(asked) == 1
    clock.now += 0.2
    prepare.kick("widgets", spawn=lambda job: job())
    assert len(asked) == 2


class Without:
    """The store after the plugin went (`read` is None) or after its spec lost its image (`image` None): what a check reads in place of `world.store`."""

    def __init__(self, store, *, removed: bool) -> None:
        self.store, self.removed = store, removed

    def names(self):
        return [] if self.removed else self.store.names()

    def read(self, name):
        if self.removed:
            return None
        found = self.store.read(name)
        return type("NoImage", (), {"spec": type("Spec", (), {"image": None, "pins": found.spec.pins})()})()


@pytest.mark.parametrize("removed", [True, False], ids=["the connector went", "its spec names no image"])
def test_a_failure_that_no_longer_applies_is_cleared_at_the_next_check(world, removed):
    broker = Broker(set())
    broker.pull_fails = True
    now = [world.store]
    prepare = Prepare(lambda: now[0], broker)
    prepare.check(["widgets"])
    assert prepare.state("widgets").state == FAILED                      # type: ignore[union-attr]
    now[0] = Without(world.store, removed=removed)
    prepare.check(["widgets"])
    assert prepare.state("widgets") is None, "a failure for an image the connector no longer has is not shown"


def test_a_restart_brings_a_plugin_left_failed_or_preparing_back_to_a_check_that_says_what_happened(world):
    """The state is this process's."""
    broker = Broker(set())
    before = Prepare(world.store, broker)
    before.kick("widgets", spawn=lambda job: None)                       # the pull never ran: the process stopped
    assert before.state("widgets") == Preparing(PREPARING)
    broker.pull_fails = True
    after = Prepare(world.store, broker)
    assert after.state("widgets") is None
    after.check()
    said = after.state("widgets")
    assert said is not None and said.state == FAILED and "Try again" in said.says
    broker.pull_fails = False
    again = Prepare(world.store, broker)
    again.check()
    assert again.state("widgets") is None and KEY in broker.keys
