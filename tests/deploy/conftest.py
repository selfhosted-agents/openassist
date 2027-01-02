"""The journey as the wall tests drive it: freshly loaded for each test, so one may patch it."""

from __future__ import annotations

import pytest

from tests.deploy import journey_view


@pytest.fixture
def journey():
    return journey_view.load()
