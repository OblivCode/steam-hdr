"""Provide isolated command and display state for each launcher test."""

import pytest
from support import LauncherHarness


@pytest.fixture
def launcher(tmp_path):
    harness = LauncherHarness(tmp_path)
    try:
        yield harness
    finally:
        harness.cleanups.close()
