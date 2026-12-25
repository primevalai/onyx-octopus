"""Test for the package version."""

from importlib.metadata import version

import eventuali_mcp_server
from eventuali_mcp_server.main import mcp


def test_version_is_the_package_version():
    """The module shows the version of the installed package."""
    assert eventuali_mcp_server.__version__ == version("eventuali-mcp-server")


def test_clients_get_the_package_version():
    """The server sends the version of the installed package to its clients."""
    options = mcp._mcp_server.create_initialization_options()

    assert options.server_version == version("eventuali-mcp-server")
