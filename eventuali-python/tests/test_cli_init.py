"""The init command says that --force deletes the events of an SQLite file."""

import pytest
from click.testing import CliRunner

from eventuali import cli


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run a CLI command in an empty folder with its own config folder."""
    monkeypatch.setattr(cli.cli_config, "config_dir", tmp_path)
    monkeypatch.setattr(cli.cli_config, "config_file", tmp_path / "config.json")
    monkeypatch.chdir(tmp_path)

    def run(*args):
        result = CliRunner().invoke(cli.main, args)
        # The terminal width decides where a line ends
        return result, " ".join(result.output.split())

    return run


def test_the_help_says_that_force_deletes_the_events(run):
    result, output = run("init", "--help")

    assert result.exit_code == 0
    assert "Delete an existing SQLite file with all its events" in output


def test_the_hint_says_that_force_deletes_the_events(run, tmp_path):
    path = tmp_path / "events.db"
    path.write_text("existing events")

    result, output = run("init", "--database-url", "sqlite://events.db")

    assert result.exit_code == 1
    assert "--force deletes this file with all its events" in output
    assert path.read_text() == "existing events"
