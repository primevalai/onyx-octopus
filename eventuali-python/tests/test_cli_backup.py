"""The backup and restore commands refuse to run, because they do not work."""

import asyncio
import json
import subprocess
import sys
from typing import List

import pytest
from click.testing import CliRunner

from eventuali import Aggregate, Event, EventStore, cli

SECRET = "example-password"
POSTGRES_URL = f"postgresql://user:{SECRET}@127.0.0.1:1/events"
OLD_BACKUP = json.dumps({"metadata": {}, "events": [{"aggregate_id": "a"}]})


class Order(Aggregate):
    events: List[Event] = []

    def apply_event(self, event):
        self.events.append(event)


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run a CLI command in an empty folder; the config folder is another one."""
    monkeypatch.setattr(cli.cli_config, "config_dir", tmp_path / "config")
    monkeypatch.setattr(cli.cli_config, "config_file", tmp_path / "config/config.json")
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")

    def run(*args):
        result = CliRunner().invoke(cli.main, args)
        # The terminal width decides where a line ends
        return result, " ".join(result.output.split())

    return run


@pytest.fixture
def database(tmp_path):
    """A database file with three real events."""
    path = tmp_path / "events.db"

    async def save_events():
        store = await EventStore.create(f"sqlite:///{path}")
        order = Order(id="real-order")
        for _ in range(3):
            order.apply(Event())
        await store.save(order)

    asyncio.run(save_events())
    return path


READ_ROWS = """
import sqlite3, sys
for row in sqlite3.connect(sys.argv[1]).execute("SELECT * FROM events ORDER BY id"):
    print(row)
"""


def read_rows(path):
    """Read in another process: two SQLite libraries in one process can crash it."""
    command = [sys.executable, "-c", READ_ROWS, str(path)]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.splitlines()


def check_refusal(result, output, command):
    assert result.exit_code == 1
    assert f"'eventuali {command}' does not work in this version" in output
    assert "completed" not in output
    assert SECRET not in output


@pytest.mark.parametrize("output_name", ["backup.json", "new-folder/backup.csv"])
def test_backup_refuses_and_changes_nothing(run, tmp_path, database, output_name):
    rows = read_rows(database)
    assert len(rows) == 3

    result, output = run(
        "backup", "--database-url", f"sqlite:///{database}", "--output", output_name
    )

    check_refusal(result, output, "backup")
    assert "Nothing was saved" in output
    assert "Copy the database with the tools of that database" in output
    assert "Backup files from older versions do not hold your events" in output
    assert list((tmp_path / "work").iterdir()) == []
    assert read_rows(database) == rows


def test_backup_keeps_an_existing_output_file(run, tmp_path, database):
    path = tmp_path / "work/backup.json"
    path.write_text("an older file")

    result, output = run("backup", "-d", f"sqlite:///{database}", "-o", "backup.json")

    check_refusal(result, output, "backup")
    assert path.read_text() == "an older file"


@pytest.mark.parametrize("options", [[], ["--dry-run"]])
@pytest.mark.parametrize("content", [OLD_BACKUP, "no JSON", None])
def test_restore_refuses_and_changes_nothing(run, tmp_path, database, options, content):
    rows = read_rows(database)
    path = tmp_path / "work/old.json"
    if content is not None:
        path.write_text(content)

    result, output = run(
        "restore", "--database-url", f"sqlite:///{database}", "--input", "old.json", *options
    )

    check_refusal(result, output, "restore")
    assert "Nothing was restored" in output
    assert "Copy the database with the tools of that database" in output
    # The answer is the same for each file, because the command does not read it
    assert "not found" not in output
    assert "Backup created" not in output
    assert read_rows(database) == rows


@pytest.mark.parametrize("args", [
    ["backup"],
    ["backup", "--output", "backup.json", "--format", "csv", "--limit", "5"],
    ["restore"],
    ["restore", "--input", "old.json"],
    ["restore", "--input", "old.json", "--dry-run"],
])
def test_a_refusal_does_not_open_the_database(run, tmp_path, monkeypatch, args):
    opened = []

    async def create(url):
        opened.append(url)
        raise RuntimeError("the command opened the database")

    monkeypatch.setattr(cli.EventStore, "create", create)

    result, output = run(*args, "--database-url", POSTGRES_URL)

    check_refusal(result, output, args[0])
    assert opened == []
    # Also no config folder
    assert list(tmp_path.rglob("*")) == [tmp_path / "work"]


@pytest.mark.parametrize("command", ["backup", "restore"])
def test_the_help_says_that_the_command_does_not_work(run, command):
    result, output = run(command, "--help")

    assert result.exit_code == 0
    assert "This command does not work in this version" in output
    assert "Copy the database with the tools of that database" in output
    if command == "backup":
        assert "Backup files from older versions do not hold your events" in output
