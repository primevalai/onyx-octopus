"""Write one version into the three Python packages before a build.

Run it from the repository root with a version X.Y.Z or X.Y.Z.devN:

    uv run --no-project python scripts/set_version.py 0.3.0

A "v" before the version is allowed. For a version X.Y.Z, the servers require
that version of our other packages or later.
"""
import re
import sys
from pathlib import Path

NUMBER = "(0|[1-9][0-9]*)"
VERSION = rf"v?(?P<version>{NUMBER}\.{NUMBER}\.{NUMBER}(?P<dev>\.dev{NUMBER})?)"
REQUIREMENTS = {
    "eventuali-api-server": ["eventuali"],
    "eventuali-mcp-server": ["eventuali", "eventuali-api-server"],
}


def replace_line(path, pattern, line):
    text = path.read_text(encoding="utf-8")
    text, count = re.subn(pattern, line, text, flags=re.MULTILINE)
    if count != 1:
        sys.exit(f"{path.as_posix()}: expected one line {pattern}, found {count}")
    path.write_text(text, encoding="utf-8")


match = re.fullmatch(VERSION, sys.argv[1])
if match is None:
    sys.exit(f"Not a version X.Y.Z or X.Y.Z.devN: {sys.argv[1]!a}")
version = match["version"]

for package in ["eventuali-python", *REQUIREMENTS]:
    replace_line(
        Path(package, "pyproject.toml"),
        r'^version = ".*"$',
        f'version = "{version}"',
    )

if match["dev"] is None:
    for package, requirements in REQUIREMENTS.items():
        for requirement in requirements:
            replace_line(
                Path(package, "pyproject.toml"),
                rf'^    "{requirement}",$',
                f'    "{requirement}>={version}",',
            )
