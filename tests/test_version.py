"""Verify that the public version follows the installed distribution."""

from importlib.metadata import version

import justmyresource


def test_distribution_version() -> None:
    assert justmyresource.__version__ == version("justmyresource")
