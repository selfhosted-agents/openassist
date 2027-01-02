"""A test here that starts a run leaves no thread behind it; see `threads_end_with_the_test`."""

import pytest

from tests.doubles import fresh_db


@pytest.fixture(autouse=True)
def _threads_end_with_the_test(threads_end_with_the_test):
    yield


@pytest.fixture
def brain(tmp_path, monkeypatch):
    """A database in a data folder of the test's own."""
    monkeypatch.setenv("OPENASSIST_BRAINS_DIR", str(tmp_path / "brains"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "m.db")
    return conn
