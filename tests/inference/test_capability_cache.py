"""Who writes the capability cache, and how (`core/inference/capability.py` `save_cache`): the uid that owns the data
folder, by `atomic_write_bytes`, in its folder's shape; any other uid never, since the volume initializer gives every
file there to the folder's owner and would rewrite one another uid made (`deploy/journey/uids.py`)."""

from __future__ import annotations

import os
import stat

import pytest

from core import runtime
from core.inference import capability
from core.types import Capabilities


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runtime, "_role", "agent")
    return tmp_path


def test_a_process_whose_uid_does_not_own_the_folder_probes_and_writes_nothing(data, monkeypatch):
    """The agent (65544) on `state`, the console's (65541), or a `docker compose exec` under another uid."""
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.setattr(capability.os, "getuid", lambda: data.stat().st_uid + 1)
    capability.save_cache(Capabilities())
    assert not list(data.glob("capabilities*.json")), "the initializer would give the file to the folder's owner"


@pytest.mark.parametrize("container", [True, False])
def test_the_folders_owner_writes_its_file_where_or_not_it_runs_in_a_container(data, monkeypatch, container):
    monkeypatch.setattr(runtime, "in_container", lambda: container)
    data.chmod(0o2770)
    capability.save_cache(Capabilities())
    written = data / "capabilities-agent.json"
    assert capability.load_cached(ttl_s=900) is not None
    assert written.stat().st_uid == data.stat().st_uid == os.getuid()
    mode = stat.S_IMODE(written.stat().st_mode)
    assert not mode & 0o007
    if container:
        assert mode & 0o070 == 0o060, "the folder's shape: the volume's other writer can replace it"
