"""Who writes the capability cache, and how (`core/inference/capability.py` `save_cache`): a service, by
`atomic_write_bytes`, in its folder's shape; a role-less process in a container (an exec) never, since the volume
initializer would then rewrite a file it did not expect (`deploy/journey/uids.py`)."""

from __future__ import annotations

import stat

import pytest

from core import runtime
from core.inference import capability
from core.types import Capabilities


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return tmp_path


def _as(monkeypatch, *, container: bool, role: str | None) -> None:
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1" if container else "")
    monkeypatch.setattr(runtime, "_role", role)


def test_a_role_less_process_in_a_container_probes_and_writes_nothing(data, monkeypatch):
    _as(monkeypatch, container=True, role=None)
    capability.save_cache(Capabilities())
    assert not list(data.glob("capabilities*.json")), "a docker compose exec leaves no file on the shared volume"


def test_a_service_in_a_container_writes_its_own_file_in_the_folders_shape(data, monkeypatch):
    _as(monkeypatch, container=True, role="agent")
    data.chmod(0o2770)
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    capability.save_cache(Capabilities())
    written = data / "capabilities-agent.json"
    assert capability.load_cached(ttl_s=900) is not None
    assert stat.S_IMODE(written.stat().st_mode) & 0o070 == 0o060, "group read and write: the other writer of the volume can replace it"
    assert not stat.S_IMODE(written.stat().st_mode) & 0o007


def test_outside_a_container_a_role_less_process_keeps_its_cache(data, monkeypatch):
    _as(monkeypatch, container=False, role=None)
    capability.save_cache(Capabilities())
    assert (data / "capabilities.json").exists() and capability.load_cached(ttl_s=900) is not None
