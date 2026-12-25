"""Tests for set_version.py."""
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "set_version.py"
PACKAGES = ["eventuali-python", "eventuali-api-server", "eventuali-mcp-server"]


@pytest.fixture
def source(tmp_path):
    for package in PACKAGES:
        (tmp_path / package).mkdir()
        shutil.copy(ROOT / package / "pyproject.toml", tmp_path / package)
    return tmp_path


def set_version(source, *arguments):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        cwd=source,
        capture_output=True,
        text=True,
    )


def read(source, package):
    return (source / package / "pyproject.toml").read_text(encoding="utf-8")


def versions(source):
    return [
        re.findall(r'^version = "(.*)"$', read(source, package), re.MULTILINE)
        for package in PACKAGES
    ]


def test_dev_version_changes_only_the_version(source):
    before = {package: read(source, package) for package in PACKAGES}

    result = set_version(source, "0.2.2.dev7")

    assert result.returncode == 0, result.stderr
    assert versions(source) == [["0.2.2.dev7"]] * 3
    for package in PACKAGES:
        changed = set(read(source, package).splitlines()) - set(
            before[package].splitlines()
        )
        assert changed == {'version = "0.2.2.dev7"'}


def test_release_servers_require_the_released_core(source):
    result = set_version(source, "0.3.0", "--require-core")

    assert result.returncode == 0, result.stderr
    assert versions(source) == [["0.3.0"]] * 3
    for package in PACKAGES[1:]:
        assert '    "eventuali>=0.3.0",\n' in read(source, package)
        assert '    "eventuali",\n' not in read(source, package)
    assert '    "eventuali-api-server",\n' in read(source, "eventuali-mcp-server")


def test_a_version_that_is_already_set_is_replaced(source):
    first = set_version(source, "0.2.0")
    second = set_version(source, "0.3.0")

    assert (first.returncode, second.returncode) == (0, 0), second.stderr
    assert versions(source) == [["0.3.0"]] * 3


@pytest.mark.parametrize(
    "line, arguments",
    [
        ('version = "0.0.0"\n', ["0.3.0"]),
        ('    "eventuali",\n', ["0.3.0", "--require-core"]),
    ],
)
def test_a_missing_line_is_an_error(source, line, arguments):
    path = source / "eventuali-mcp-server" / "pyproject.toml"
    path.write_text(path.read_text(encoding="utf-8").replace(line, ""), encoding="utf-8")

    result = set_version(source, *arguments)

    assert result.returncode == 1
    assert "eventuali-mcp-server/pyproject.toml: expected one line" in result.stderr
