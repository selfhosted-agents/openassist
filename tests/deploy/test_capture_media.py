"""`make screens` publishes pictures that carry only what draws them: a PNG with a text, time or EXIF chunk comes out with none, and the same pixels."""

from __future__ import annotations

import importlib.util
import struct
import subprocess
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("capture_media", REPO / "deploy" / "capture" / "media.py")
media = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(media)


def _png(extra: list[tuple[bytes, bytes]]) -> bytes:
    """A 2x2 RGB picture with `extra` chunks between its header and its pixels."""
    rows = b"".join(b"\x00" + bytes([r, g, b] * 2) for r, g, b in ((255, 0, 0), (0, 0, 255)))
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    chunks = [(b"IHDR", ihdr), *extra, (b"IDAT", zlib.compress(rows, 1)), (b"IEND", b"")]
    return media.SIGNATURE + b"".join(media.chunk(kind, body) for kind, body in chunks)


def test_strip_drops_every_chunk_that_does_not_draw_the_picture():
    noisy = _png([(b"tEXt", b"Author\x00someone"), (b"tIME", b"\x07\xea\x0c\x1c\x16\x00\x00"), (b"eXIf", b"MM\x00*"), (b"iCCP", b"p\x00\x00x")])
    clean = media.strip(noisy)
    assert [kind for kind, _ in media.chunks(clean)] == [b"IHDR", b"IDAT", b"IEND"]
    assert b"someone" not in clean


def test_strip_keeps_the_pixels_and_the_palette_and_transparency():
    plain = _png([(b"PLTE", b"\x00\x00\x00"), (b"tRNS", b"\x00")])
    clean = media.strip(plain)

    def pixels(data: bytes) -> bytes:
        return zlib.decompress(b"".join(body for kind, body in media.chunks(data) if kind == b"IDAT"))

    assert pixels(clean) == pixels(plain)
    assert [kind for kind, _ in media.chunks(clean)] == [b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"]


def test_publish_pictures_writes_each_png_stripped_and_nothing_else(tmp_path: Path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    (raw / "chat.png").write_bytes(_png([(b"tEXt", b"Comment\x00x")]))
    (raw / "demo.webm").write_bytes(b"not a picture")
    assert media.publish_pictures(raw, out) == 1
    assert [p.name for p in out.iterdir()] == ["chat.png"]
    assert b"Comment" not in (out / "chat.png").read_bytes()


def test_a_partial_capture_replaces_its_own_pictures_and_keeps_the_rest(tmp_path: Path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    out.mkdir()
    (out / "approval.png").write_bytes(b"kept: this run did not take it")
    (raw / "chat.png").write_bytes(_png([]))
    assert media.publish_pictures(raw, out) == 1
    assert (out / "approval.png").read_bytes() == b"kept: this run did not take it" and (out / "chat.png").exists()


_seed_spec = importlib.util.spec_from_file_location("capture_seed", REPO / "deploy" / "capture" / "seed.py")
seed = importlib.util.module_from_spec(_seed_spec)
_seed_spec.loader.exec_module(seed)


def test_the_notes_folder_is_made_only_if_absent_and_removed_only_by_the_run_that_made_it(tmp_path: Path):
    import pytest

    root, home, other = tmp_path / "oa-screens", tmp_path / "home", tmp_path / "other-home"
    home.mkdir()
    other.mkdir()
    assert not seed.remove_the_notes_folder(home, root), "a run that failed before making it removes nothing"
    seed.make_the_notes_folder(home, root)
    assert sorted(p.name for p in (root / "Notes").iterdir()) == sorted(seed.FOLDER_FILES)
    with pytest.raises(SystemExit, match="exists already"):
        seed.make_the_notes_folder(other, root)
    assert not seed.remove_the_notes_folder(other, root) and (root / "Notes").is_dir(), "another run's teardown leaves it"
    (root / "Notes" / "mine.txt").write_text("not the capture's")
    assert seed.remove_the_notes_folder(home, root)
    assert (root / "Notes" / "mine.txt").exists() and not (root / seed.OWNER_MARK).exists(), "only the files it wrote go"


def test_publishing_a_capture_with_no_recording_publishes_the_pictures_and_no_demo(tmp_path: Path, monkeypatch):
    import sys

    sys.path.insert(0, str(REPO / "deploy"))
    spec = importlib.util.spec_from_file_location("capture_screens", REPO / "deploy" / "capture_screens.py")
    screens = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(screens)
    monkeypatch.setattr(screens, "OUT", tmp_path / "assets")
    monkeypatch.setattr(screens.media, "publish_demo", lambda *a: (_ for _ in ()).throw(AssertionError("no recording to encode")))
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "chat.png").write_bytes(_png([]))
    assert screens.publish(raw) == (1, 0.0)


def _screens(monkeypatch, tmp_path: Path):
    import sys

    sys.path.insert(0, str(REPO / "deploy"))
    spec = importlib.util.spec_from_file_location("capture_screens", REPO / "deploy" / "capture_screens.py")
    screens = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(screens)
    monkeypatch.setattr(screens.seed, "NOTES_FOLDER", tmp_path / "oa-screens" / "Notes")
    return screens


def test_shoot_empties_only_a_new_empty_or_earlier_shoots_folder(tmp_path: Path, monkeypatch):
    import pytest

    screens = _screens(monkeypatch, tmp_path)
    published = tmp_path / "assets"
    published.mkdir()
    (published / "demo.gif").write_bytes(b"GIF89a")
    with pytest.raises(SystemExit, match="did not leave"):
        screens.claim_shots(published)
    assert (published / "demo.gif").exists(), "a folder of other files is never emptied"
    raw = tmp_path / "raw"
    screens.claim_shots(raw)
    (raw / "old.png").write_bytes(b"x")
    screens.claim_shots(raw)
    assert sorted(p.name for p in raw.iterdir()) == [screens.SHOTS_MARK], "an earlier shoot's folder is emptied"


def test_a_capture_refused_at_its_start_leaves_the_running_ones_stack_alone(tmp_path: Path, monkeypatch):
    screens = _screens(monkeypatch, tmp_path)
    calls: list[object] = []
    monkeypatch.setattr(screens.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(screens.seed, "remove_the_rooms", lambda say: calls.append("rooms"))
    monkeypatch.setattr(screens, "mint", lambda home: (_ for _ in ()).throw(AssertionError("minted before taking the lock")))
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    screens.seed.make_the_notes_folder(first)  # the capture that is running
    assert screens._all(second, tmp_path / "shots") == 1
    assert calls == [], "neither the rooms nor `down -v` of the running capture"
    assert screens.seed.owns_the_notes_folder(first)
    screens.tear_down(first)
    assert calls[0] == "rooms" and "down" in calls[1], "the owner still tears down"


def test_the_lock_outlives_the_teardown_so_no_second_capture_starts_on_a_project_being_deleted(tmp_path: Path, monkeypatch):
    screens = _screens(monkeypatch, tmp_path)
    held: list[bool] = []
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(screens.seed, "remove_the_rooms", lambda say: None)

    def down(code):  # noqa: ANN001, ANN202
        def run(cmd, **kw):  # noqa: ANN001, ANN003, ANN202
            held.append(screens.seed.owns_the_notes_folder(home))
            if code is None:
                raise subprocess.TimeoutExpired(cmd, 1)
            return subprocess.CompletedProcess(cmd, code)
        return run

    for code in (1, None):                   # `down -v` failed, or ran out of time: the project may still be there
        screens.seed.make_the_notes_folder(home)
        monkeypatch.setattr(screens.subprocess, "run", down(code))
        screens.tear_down(home)
        assert screens.seed.owns_the_notes_folder(home), "the lock stays while the project may still exist"
        screens.seed.remove_the_notes_folder(home)
    screens.seed.make_the_notes_folder(home)
    monkeypatch.setattr(screens.subprocess, "run", down(0))
    screens.tear_down(home)
    assert held == [True, True, True], "`down -v` always runs while this capture holds the lock"
    assert not screens.seed.owns_the_notes_folder(home), "and the lock goes once the project has"
