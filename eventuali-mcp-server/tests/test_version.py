"""Test for the package version."""

from importlib.metadata import version

import eventuali_mcp_server


def test_version_is_the_package_version():
    """The module shows the version of the installed package."""
    assert eventuali_mcp_server.__version__ == version("eventuali-mcp-server")
