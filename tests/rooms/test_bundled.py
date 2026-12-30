"""A `bundled` image: first-party source the product ships, built over the lock of the pins it depends on (`core/rooms/app/images.py`, `adapters/sources.py`)."""

from __future__ import annotations

import pytest

from core.plugins.domain.image import Image
from core.rooms.adapters import sources
from core.rooms.app.images import Images
from core.rooms.domain.image import ImageError, parse
from core.workload.spec import Refused
from tests.rooms.conftest import GATE_IMAGE, OWNER, REPO, lock_room_says
from tests.rooms.fakes import closure_tar  # noqa: F401  (the fake engine exports a closure for the tree hash)

BUNDLED = {"kind": "bundled", "ref": "sample-mcp", "extra": ["asyncssh==2.24.1", "mcp==2.3.0"]}
TEMPLATE = REPO / "config" / "plugins" / "bundled.Dockerfile"
SOURCE = {"sample_mcp/__init__.py": b"", "sample_mcp/ops.py": b"print('ours')\n"}


@pytest.fixture
def built(broker, fake_docker, journal, bases):
    from core.rooms.adapters.engine import DockerEngine

    templates = {kind: (REPO / "config" / "plugins" / f"{kind}.Dockerfile").read_bytes() for kind in ("pypi", "npm", "bundled")}
    fake_docker.run = lock_room_says()
    asked: list[str] = []

    def source(ref: str):
        asked.append(ref)
        return SOURCE

    return Images(broker, DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), bases, templates, journal, source), fake_docker, asked


def test_the_lock_room_is_asked_for_the_dependencies_alone_and_never_for_the_plugins_own_name(built):
    images, docker, _ = built
    seen = []
    docker.run = lambda box: seen.append(box.kwargs["command"][4:]) or lock_room_says()(box)
    images.create(BUNDLED)
    assert seen == [["asyncssh==2.24.1", "mcp==2.3.0"]]


def test_the_build_context_is_the_template_the_lock_and_the_source_under_src(built):
    images, docker, asked = built
    images.create(BUNDLED)
    (build,) = docker.builds
    assert asked == ["sample-mcp"] and build["files"]["Dockerfile"] == TEMPLATE.read_bytes()
    assert sorted(build["files"]) == ["Dockerfile", "lock", "src/sample_mcp/__init__.py", "src/sample_mcp/ops.py"]
    assert build["files"]["src/sample_mcp/ops.py"] == SOURCE["sample_mcp/ops.py"]
    assert b"sample" not in build["files"]["Dockerfile"].split(b"ARG BASE")[1], "the template names no connector"


def test_the_template_is_the_pypi_one_with_the_source_copied_in_after_the_install():
    pypi = (REPO / "config" / "plugins" / "pypi.Dockerfile").read_text().split("ARG BASE\n")[1]
    bundled = TEMPLATE.read_text().split("ARG BASE\n")[1]
    assert bundled.replace("COPY src /mcp\n", "") == pypi and bundled.index("pip install") < bundled.index("COPY src /mcp")


def test_a_broker_with_no_first_party_source_refuses_a_bundled_request(broker, fake_docker, journal, bases):
    from core.rooms.adapters.engine import DockerEngine

    images = Images(broker, DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), bases, {"bundled": TEMPLATE.read_bytes()}, journal)
    with pytest.raises(Refused, match="ships no first-party"):
        images.create(BUNDLED)
    assert fake_docker.builds == []


@pytest.mark.parametrize("change", [{"extra": []}, {"extra": None}, {"digest": "sha256:" + "a" * 64}, {"ref": "../plugins"}, {"ref": "Sample"}, {"ref": "a/b"},
                                    {"extra": ["mcp"]}, {"extra": ["mcp>=2"]}, {"extra": ["m==1"] * 9}, {"extra2": 1}])
def test_a_bundled_request_names_a_directory_and_pins_what_it_depends_on(change):
    with pytest.raises(ImageError):
        parse({**BUNDLED, **change})


def test_a_bundled_request_parses_to_its_dependencies_as_its_pins():
    request = parse(BUNDLED)
    assert (request.kind, request.ref, request.pins) == ("bundled", "sample-mcp", ("asyncssh==2.24.1", "mcp==2.3.0"))


def test_the_plugin_store_reads_the_same_shape_and_needs_pins_to_be_bundled():
    assert Image.from_dict(BUNDLED).to_dict() == BUNDLED
    for bad in ({**BUNDLED, "extra": []}, {k: v for k, v in BUNDLED.items() if k != "extra"}, {**BUNDLED, "ref": "a_b"}, {**BUNDLED, "digest": "sha256:" + "a" * 64}):
        with pytest.raises(ValueError):
            Image.from_dict(bad)


def test_the_source_reader_gives_the_package_by_its_underscored_name_and_only_py_and_json_files(tmp_path):
    package = tmp_path / "my-plugin" / "my_plugin"
    (package / "sub").mkdir(parents=True)
    (package / "a.py").write_text("x")
    (package / "sub" / "b.json").write_text("{}")
    (package / "notes.md").write_text("no")
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "a.pyc").write_bytes(b"no")
    assert sorted(sources.read("my-plugin", tmp_path)) == ["my_plugin/a.py", "my_plugin/sub/b.json"]


def test_the_source_reader_refuses_a_plugin_that_is_not_shipped_is_empty_has_a_link_or_is_too_big(tmp_path):
    with pytest.raises(Refused, match="ships no connector"):
        sources.read("nothing", tmp_path)
    package = tmp_path / "p" / "p"
    package.mkdir(parents=True)
    with pytest.raises(Refused, match="empty"):
        sources.read("p", tmp_path)
    (package / "a.py").write_text("x")
    assert sorted(sources.read("p", tmp_path)) == ["p/a.py"]
    (package / "link.py").symlink_to(package / "a.py")
    with pytest.raises(Refused, match="link"):
        sources.read("p", tmp_path)
    (package / "link.py").unlink()
    (package / "big.py").write_bytes(b"x" * (sources.MAX_BYTES + 1))
    with pytest.raises(Refused, match="size"):
        sources.read("p", tmp_path)
