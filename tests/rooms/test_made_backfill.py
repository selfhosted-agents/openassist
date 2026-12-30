"""The one-time backfill of `made` records an image only on the product's own proofs, removes nothing, and is idempotent (`core.rooms.app.madeback`)."""

from __future__ import annotations

from core.rooms.app import madeback
from core.rooms.ports import EngineError
from tests.rooms.conftest import OCI
from tests.rooms.test_images import _second_install

KEY = OCI["digest"].removeprefix("sha256:")
OTHER = {**OCI, "digest": "sha256:" + "f" * 64}
OTHER_KEY = "f" * 64


def from_before(journal) -> None:
    """The journal as a broker from before version 10 left it: the images it made carry no `made` row."""
    journal.unmade(journal.made_keys())


def test_an_image_made_here_and_accepted_is_recorded_and_then_removable(images, journal, fake_docker):
    images.create(OCI)
    from_before(journal)
    assert images.remove(KEY) is False and fake_docker.image_removals == [], "control: with no record it can never be removed"
    images.create(OCI)
    from_before(journal)
    said: list[str] = []
    assert madeback.backfill(images._store, journal, lambda: {KEY}, said.append) == 1
    assert journal.made_here(KEY) and said == [] and fake_docker.image_removals == [], "the pass removes nothing itself"
    assert images.remove(KEY) is True


def test_an_image_this_install_never_accepted_or_never_made_stays_unrecorded_and_is_named_once(images, journal, broker, fake_docker, bases, tmp_path):
    images.create(OCI)                                                   # made here, but no accepted plugin names it
    _second_install(broker, fake_docker, bases, tmp_path).create(OTHER)  # accepted here, but another install made it
    from_before(journal)
    said: list[str] = []
    assert madeback.backfill(images._store, journal, lambda: {OTHER_KEY}, said.append) == 0
    assert journal.made_keys() == frozenset()
    assert len(said) == 1 and said[0].startswith("2 image(s)") and KEY[:12] in said[0] and OTHER_KEY[:12] in said[0]
    assert images.remove(OTHER_KEY) is False and fake_docker.image_removals == []


def test_a_second_pass_changes_nothing(images, journal):
    images.create(OCI)
    from_before(journal)
    assert madeback.backfill(images._store, journal, lambda: {KEY}, lambda _: None) == 1
    journal.unmade({KEY})
    assert madeback.backfill(images._store, journal, lambda: {KEY}, lambda _: None) is None
    assert journal.made_keys() == frozenset(), "one pass: the second reads nothing and writes nothing"


class Down:
    def images(self):
        raise EngineError("the engine did not answer")


def test_an_engine_that_does_not_answer_is_a_no_op_tried_again_at_the_next_start(images, journal):
    images.create(OCI)
    from_before(journal)
    said: list[str] = []
    assert madeback.backfill(Down(), journal, lambda: {KEY}, said.append) is None  # type: ignore[arg-type]
    assert journal.made_keys() == frozenset() and not journal.noted(madeback.DONE) and len(said) == 1
    assert madeback.backfill(images._store, journal, lambda: {KEY}, said.append) == 1


def test_a_store_that_cannot_be_read_is_a_no_op_too(images, journal):
    images.create(OCI)
    from_before(journal)

    def unreadable():
        raise RuntimeError("the connector store could not be read")
    assert madeback.backfill(images._store, journal, unreadable, lambda _: None) is None
    assert journal.made_keys() == frozenset() and not journal.noted(madeback.DONE)
