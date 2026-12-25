"""The CLI does not show the connection string, which can hold a password."""

import json

import pytest
from click.testing import CliRunner
from rich.console import Console

from eventuali import cli

SECRET = "example-password"
POSTGRES_URL = f"postgresql://user:{SECRET}@127.0.0.1:1/events"


class FakeStore:
    """A store that answers without a database."""

    async def save(self, aggregate):
        pass

    async def load(self, aggregate_class, aggregate_id):
        return aggregate_class(id=aggregate_id)

    async def load_events(self, aggregate_id, from_version=None):
        return []

    async def load_events_by_type(self, aggregate_type, from_version=None):
        return []

    async def get_aggregate_version(self, aggregate_id):
        return None


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run a CLI command with its own config folder and a wide terminal."""
    monkeypatch.setattr(cli.cli_config, "config_dir", tmp_path)
    monkeypatch.setattr(cli.cli_config, "config_file", tmp_path / "config.json")

    def run(*args, **kwargs):
        runner = CliRunner()
        with monkeypatch.context() as patch:
            patch.setattr(cli, "console", Console(width=400))
            return runner.invoke(cli.main, args, **kwargs)

    return run


@pytest.fixture
def store(monkeypatch):
    """Let the CLI create a store without a database."""
    async def create(url):
        return FakeStore()

    monkeypatch.setattr(cli.EventStore, "create", create)


COMMANDS = {
    "init": [],
    "migrate": [],
    "query": [],
    "replay": [],
    "benchmark": ["--duration", "1"],
    "health": [],
    "backup": ["--output", "backup.json"],
    "restore": ["--input", "old.json", "--dry-run"],
    "rollback": ["--to-version", "0.9.0", "--dry-run"],
    "monitor": ["--duration", "1", "--interval", "1"],
}


@pytest.mark.parametrize("command", COMMANDS)
def test_commands_name_only_the_database_type(
    run, store, tmp_path, monkeypatch, command
):
    """Each command names the type of the database and nothing more of the URL."""
    monkeypatch.chdir(tmp_path)
    old = {"metadata": {"source_database": POSTGRES_URL}, "events": []}
    (tmp_path / "old.json").write_text(json.dumps(old))

    result = run(command, "--database-url", POSTGRES_URL, *COMMANDS[command])

    assert "postgresql" in result.output
    assert SECRET not in result.output
    assert "127.0.0.1" not in result.output


def test_health_names_only_the_type_of_a_slow_database(run, store, monkeypatch):
    """The health table of a slow connection does not show the URL."""
    times = iter(range(0, 10_000, 10))
    monkeypatch.setattr(cli.time, "time", lambda: next(times))

    result = run("health", "--database-url", POSTGRES_URL)

    assert "Slow connection to postgresql" in result.output
    assert SECRET not in result.output


def test_backup_file_names_only_the_database_type(run, store, tmp_path):
    """A backup file does not hold the URL of its source."""
    path = tmp_path / "backup.json"

    run("backup", "--database-url", POSTGRES_URL, "--output", str(path))

    assert json.loads(path.read_text())["metadata"]["source_database"] == "postgresql"
    assert SECRET not in path.read_text()


@pytest.mark.parametrize("source, shown", [
    (POSTGRES_URL, "Source database: postgresql"),
    (f"postgres://user:{SECRET}@127.0.0.1/events", "Source database: postgresql"),
    ("sqlite", "Source database: sqlite"),
    (None, "Source database: unknown"),
])
def test_restore_names_only_the_type_of_the_source(run, tmp_path, source, shown):
    """A backup file of an older version can hold the full URL."""
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"metadata": {"source_database": source}, "events": []}))

    result = run("restore", "--input", str(path), "--dry-run")

    assert shown in result.output
    assert SECRET not in result.output


@pytest.mark.parametrize("args", [
    ["--verbose", "config", "--list"],
    ["config", "--list"],
    ["config", "--key", "database_url"],
    ["config", "--key", "database_url", "--value", POSTGRES_URL],
])
def test_config_output_names_only_the_database_type(run, tmp_path, args):
    """The config file keeps the URL, but no command prints it."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"database_url": POSTGRES_URL}))

    result = run(*args)

    assert result.exit_code == 0
    assert "postgresql" in result.output
    assert SECRET not in result.output
    assert json.loads(path.read_text())["database_url"] == POSTGRES_URL


@pytest.mark.parametrize("args", [
    ["--verbose", "config", "--list"],
    ["config", "--list"],
    ["config", "--key", "DATABASE_URL"],
    ["config", "--key", "DATABASE_URL", "--value", POSTGRES_URL],
])
@pytest.mark.parametrize("value", [POSTGRES_URL, {"main": [POSTGRES_URL]}])
def test_config_output_hides_a_url_under_another_name(run, tmp_path, args, value):
    """A URL can stand under a key that the CLI does not know."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"DATABASE_URL": value}))

    result = run(*args)

    assert result.exit_code == 0
    assert "DATABASE_URL" in result.output
    assert SECRET not in result.output
    assert "127.0.0.1" not in result.output


def test_config_output_shows_other_values(run):
    """Only the URL is replaced."""
    assert "output_format = table" in run("config", "--key", "output_format").output


@pytest.mark.parametrize("url", [
    f"postgresql://user:{SECRET}@127.0.0.1:1/events?sslmode={SECRET}",
    f"sqlite://none/file.db?key={SECRET}",
    "sqlite://none/file.db?key=example%2Dpassword",
    f"mysql://user:{SECRET}@127.0.0.1/events",
    f"user:{SECRET}@127.0.0.1/events",
])
@pytest.mark.parametrize("command", ["migrate", "health"])
def test_a_failed_connection_does_not_show_the_url(run, command, url):
    """An error of the store can repeat a part of the URL."""
    result = run(command, "--database-url", url)

    assert result.exit_code == 1
    assert SECRET not in result.output


@pytest.mark.parametrize("url", [
    f"{POSTGRES_URL}?sslmode=hidden{mark}secret"
    for mark in ("+", '"', "%22", "\\", "%5C", "%0A", "#")
] + ["sqlite://events.db?hiddensecret", f"{POSTGRES_URL}?port=hiddensecret"])
def test_a_failed_connection_does_not_show_a_changed_value(
    run, tmp_path, monkeypatch, url
):
    """The driver decodes, escapes or cuts a value before it repeats it."""
    monkeypatch.chdir(tmp_path)

    result = run("migrate", "--database-url", url)

    assert result.exit_code == 1
    assert (
        "the driver refuses the database URL or a key file that it names; "
        "encode special characters in the password"
    ) in result.output
    assert "error with configuration" not in result.output
    assert "hidden" not in result.output
    assert "secret" not in result.output


@pytest.mark.parametrize("command", COMMANDS)
def test_no_command_shows_an_error_that_repeats_the_password(
    run, tmp_path, monkeypatch, command
):
    """Each command checks the error of the store before it prints it."""
    async def create(url):
        raise RuntimeError(f"bad value {SECRET}")

    monkeypatch.setattr(cli.EventStore, "create", create)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "old.json").write_text(json.dumps({"metadata": {}, "events": []}))
    options = [o for o in COMMANDS[command] if o != "--dry-run"]
    if command == "rollback":
        options.append("--force")
    if command == "health":
        options.append("--verbose")

    result = run("--verbose", command, "--database-url", POSTGRES_URL, *options)

    assert result.exit_code == 1
    assert "repeats a part of the connection string" in result.output
    assert SECRET not in result.output


@pytest.mark.parametrize("failing_call", [1, 4, 6, 8])
def test_no_health_check_shows_an_error_that_repeats_the_password(
    run, store, monkeypatch, failing_call
):
    """Each check of the health command can fail; the clock fails here."""
    calls = iter(range(1, 100))

    def clock():
        call = next(calls)
        if call == failing_call:
            raise RuntimeError(f"bad value {SECRET}")
        return call / 1000

    monkeypatch.setattr(cli.time, "time", clock)

    result = run("health", "--verbose", "--database-url", POSTGRES_URL)

    assert "repeats a part of the connection string" in result.output
    assert SECRET not in result.output


def test_restore_does_not_show_an_aggregate_error_with_the_password(
    run, store, tmp_path, monkeypatch
):
    """The warning about one aggregate does not repeat the password."""
    real_print = cli.print_info

    def print_info(message):
        if message.startswith("Restored"):
            raise RuntimeError(f"bad value {SECRET}")
        real_print(message)

    monkeypatch.setattr(cli, "print_info", print_info)
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"metadata": {}, "events": [{"aggregate_id": "a"}]}))

    result = run("restore", "--input", str(path), "--database-url", POSTGRES_URL)

    assert "Failed to restore aggregate a: the reason repeats" in result.output
    assert SECRET not in result.output


@pytest.mark.parametrize("force", [[], ["--force"]])
def test_init_does_not_show_the_url_of_an_existing_file(
    run, store, tmp_path, monkeypatch, force
):
    """The messages about an existing file do not repeat its URL."""
    monkeypatch.chdir(tmp_path)
    name = f"events.db?key={SECRET}"
    (tmp_path / name).touch()

    result = run("init", "--database-url", f"sqlite://{name}", *force)

    assert "existing database" in result.output
    assert (tmp_path / name).exists() == (not force)
    assert SECRET not in result.output


def test_a_failed_login_keeps_its_reason(run, monkeypatch):
    """An error that is not about the URL stays readable."""
    async def create(url):
        raise RuntimeError("password authentication failed")

    monkeypatch.setattr(cli.EventStore, "create", create)

    result = run("migrate", "--database-url", f"{POSTGRES_URL}?sslmode=require")

    assert "Migration failed: password authentication failed" in result.output
    assert SECRET not in result.output


def test_init_does_not_show_the_parameters_of_a_file_url(run, tmp_path, monkeypatch):
    """The file path of an SQLite URL can end with secret parameters."""
    monkeypatch.chdir(tmp_path)

    result = run("init", "--database-url", f"sqlite://events.db?key={SECRET}")

    assert SECRET not in result.output


@pytest.mark.parametrize("name, force", [
    ("hidden-file/events.db", []),
    ("hidden-folder", ["--force"]),
    ("hidden" * 50, []),
])
def test_init_does_not_show_the_path_of_a_file_error(
    run, tmp_path, monkeypatch, name, force
):
    """A file error gives its reason, without a traceback or the path."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "hidden-file").touch()
    (tmp_path / f"hidden-folder?key={SECRET}").mkdir()

    result = run("init", "--database-url", f"sqlite://{name}?key={SECRET}", *force)

    # Any other exception reaches the user as a traceback
    assert isinstance(result.exception, SystemExit)
    assert result.exit_code == 1
    assert "Database initialization failed: " in result.output
    assert "failed: None" not in result.output
    assert "hidden" not in result.output
    assert SECRET not in result.output


def test_init_does_not_name_the_folder_that_it_creates(
    run, store, tmp_path, monkeypatch
):
    """The message about a new folder does not repeat its path."""
    monkeypatch.chdir(tmp_path)

    result = run("init", "--database-url", "sqlite://hidden/events.db")

    assert (tmp_path / "hidden").is_dir()
    assert "Created the directory of the database file" in result.output
    assert "hidden" not in result.output


HIDDEN = "the reason repeats a part of the connection string and is not shown"


@pytest.mark.parametrize("url, reason, shown", [
    ("postgresql://user:p%40w@host/events", "bad value p%40w", HIDDEN),
    ("postgresql://user:p%40w@host/events", "bad value p@w", HIDDEN),
    ("postgresql://user:p?w@host/events", "bad value p?w", HIDDEN),
    ("postgresql://user:p@w@host/events", "bad value p@w", HIDDEN),
    ("postgresql://user:pw@host/events?options=a@b", "bad value pw", HIDDEN),
    ("postgresql://user:p/w@host/events?options=a@b", "bad value p/w", HIDDEN),
    ("postgresql://user:pw@host/a@b", "bad value pw", HIDDEN),
    ("postgresql://user:p@w@host/events", "permission denied", "permission denied"),
    ("user:pw@host/events", "bad value pw", HIDDEN),
    ("postgresql://host/events", "connection refused", "connection refused"),
    ("postgresql://user@host/events", "connection refused", "connection refused"),
])
def test_describe_error_hides_only_a_secret(url, reason, shown):
    """The CLI finds the password in each form of the URL."""
    assert cli.describe_error(RuntimeError(reason), url) == shown
