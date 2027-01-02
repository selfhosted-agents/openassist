"""Memory tests prove what a write records and leaves, not that the drive flushed it."""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from core.memory.adapters import safe_write, write_audit
from tests.doubles import fresh_db

MEMORY_BENCH = Path(__file__).resolve().parents[2] / "tools" / "bench" / "memory_bench.py"


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch):
    """`F_FULLFSYNC` on Darwin is a drive-cache flush per note write, and the import and bench tests make thousands."""
    for module in (write_audit, safe_write):
        monkeypatch.setattr(module, "_fsync", lambda fd: None)
        monkeypatch.setattr(module, "_fsync_dir", lambda directory: None)


@pytest.fixture
def mem(tmp_path, monkeypatch):
    """A database and a memory folder of the test's own."""
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def mb():
    """`tools/bench/memory_bench.py` as a module."""
    spec = importlib.util.spec_from_file_location("memory_bench", MEMORY_BENCH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["memory_bench"] = module          # a dataclass finds its own module to read annotations from
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("memory_bench", None)


@dataclass(frozen=True)
class Seen:
    """What the turn has read so far, as the door asks it."""

    memory: bool = False
    internet: bool = False


class Scripted:
    """The utility model, giving one scripted answer to every call."""

    provider = "ollama-local"

    def __init__(self, answer: dict):
        self.answer = answer

    def chat(self, messages, **kwargs):
        from core.inference.model import ChatResult

        return ChatResult(text=json.dumps(self.answer), model="scripted",
                          provider=self.provider, tokens_in=10, tokens_out=10)
