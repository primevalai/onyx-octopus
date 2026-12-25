"""Write one version into the three Python packages before a build.

Run it from the repository root:

    uv run --no-project python scripts/set_version.py 0.3.0 --require-core
"""
import argparse
import re
import sys
from pathlib import Path

SERVERS = ["eventuali-api-server", "eventuali-mcp-server"]


def replace_line(path, pattern, line):
    text = path.read_text(encoding="utf-8")
    text, count = re.subn(pattern, line, text, flags=re.MULTILINE)
    if count != 1:
        sys.exit(f"{path.as_posix()}: expected one line {pattern}, found {count}")
    path.write_text(text, encoding="utf-8")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("version")
parser.add_argument(
    "--require-core",
    action="store_true",
    help="make the servers require this version of eventuali or later",
)
arguments = parser.parse_args()

for package in ["eventuali-python", *SERVERS]:
    replace_line(
        Path(package, "pyproject.toml"),
        r'^version = ".*"$',
        f'version = "{arguments.version}"',
    )

if arguments.require_core:
    for package in SERVERS:
        replace_line(
            Path(package, "pyproject.toml"),
            r'^    "eventuali",$',
            f'    "eventuali>={arguments.version}",',
        )
