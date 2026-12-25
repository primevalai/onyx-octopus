# Eventuali CLI Documentation

The Eventuali CLI is a comprehensive command-line interface for managing event sourcing operations, including database initialization, migrations, querying, replay, and performance benchmarking.

## Installation

The CLI is automatically installed when you install the Eventuali package:

```bash
cd eventuali-python
uv sync
uv run maturin develop
```

The `eventuali` command will be available via UV. Test it:

```bash
# Test the CLI is working
uv run eventuali --help
uv run eventuali config --list
```

**Important**: Always use `uv run eventuali` (not just `eventuali`) to ensure you're using the correct environment.

## Basic Usage

```bash
eventuali --help
```

All commands support verbose output with the `-v` or `--verbose` flag:

```bash
eventuali -v <command> [options]
```

## Configuration

The CLI uses a configuration file stored at `~/.eventuali/config.json` with the following default settings:

```json
{
  "database_url": "sqlite://:memory:",
  "migration_version": "1.0.0",
  "benchmark_duration": 10,
  "benchmark_events_per_second": 1000,
  "output_format": "table"
}
```

### Managing Configuration

```bash
# List current configuration
eventuali config --list

# Set a configuration value
eventuali config --key database_url --value "postgresql://user:pass@localhost/events"

# Get a specific configuration value
eventuali config --key output_format
```

### Passwords in the Database URL

The configuration file keeps the full `database_url`, also after `eventuali init`. If the URL holds a password, let only your own user read the file.

In its own messages, the CLI prints only the database type, not the URL. `config --list`, `config --key` and `--verbose` do the same for each value that contains `://`.

The reason of a database error comes from the driver or the server. The CLI does not print it if it repeats the password or a parameter value as the URL holds it. This can also hide a useful reason, for example if the password is also the user name. If the driver refuses the URL, the CLI prints only `the driver refuses the database URL or a key file that it names; encode special characters in the password`.

Some output can still show a part of the URL:

- A database error can repeat the user name, the database name, or a part of the `options` parameter. Put no secret there.
- If a password or parameter of an SQLite URL holds a `/`, an error about its folder can show a part of it.
- If you forget `--database-url` before a URL, or give a URL to another option, the usage error repeats what you typed. The log of a CI job can keep it.

Backup files from version 0.2.2 and older hold the full URL. If you gave such a file or old CLI output to another person, change the database password.

## Commands

### init - Initialize Database

Initialize a new event store database with the required schema.

```bash
eventuali init [OPTIONS]
```

**Options:**
- `-d, --database-url TEXT`: Database URL (e.g., postgresql://user:pass@host/db)
- `-f, --force`: Delete an existing SQLite file with all its events, then create a new one. There is no question first. This option changes nothing for PostgreSQL.
- `--help`: Show help message

**Examples:**

```bash
# Initialize with SQLite in-memory database
eventuali init --database-url "sqlite://:memory:"

# Initialize with PostgreSQL
eventuali init --database-url "postgresql://user:password@localhost/eventuali"

# Start again with an empty file: this deletes test.db with all its events
eventuali init --database-url "sqlite://test.db" --force
```

**What it does:**
- Creates the event store schema
- Tests basic operations (create/save/load)
- Updates CLI configuration with new database URL
- Provides verification that the setup is working correctly

### migrate - Schema Migrations

Run database schema migrations to upgrade the event store structure.

```bash
eventuali migrate [OPTIONS]
```

**Options:**
- `-v, --version TEXT`: Migration version to apply
- `-d, --database-url TEXT`: Database URL override
- `--help`: Show help message

**Examples:**

```bash
# Migrate to specific version
eventuali migrate --version 2.0.0

# Migrate using different database
eventuali migrate --database-url "postgresql://user:pass@host/db" --version 1.5.0
```

**What it does:**
- Applies schema changes for version compatibility
- Updates database structure for new features
- Maintains backward compatibility where possible
- Updates configuration with new migration version

### query - Event Stream Inspection

Query and inspect stored events with flexible filtering options.

```bash
eventuali query [OPTIONS]
```

**Options:**
- `-a, --aggregate-id TEXT`: Specific aggregate ID to query
- `-f, --from-version INTEGER`: Start from specific version
- `-t, --to-version INTEGER`: End at specific version
- `-l, --limit INTEGER`: Maximum number of events (default: 100)
- `-o, --output [table|json]`: Output format
- `-d, --database-url TEXT`: Database URL override
- `--help`: Show help message

**Examples:**

```bash
# Query all events (shows sample data)
eventuali query

# Query specific aggregate
eventuali query --aggregate-id user-123

# Query version range
eventuali query --aggregate-id user-123 --from-version 5 --to-version 10

# Limit results and use JSON output
eventuali query --limit 50 --output json

# Query from specific database
eventuali query --database-url "sqlite:///events.db" --aggregate-id order-456
```

**Output Example:**

```
+----------------+-----------+------------------+----------------------------+
| aggregate_id   |   version | event_type       | timestamp                  |
+================+===========+==================+============================+
| user-123       |         1 | UserRegistered   | 2024-03-15T10:30:00.000Z   |
+----------------+-----------+------------------+----------------------------+
| user-123       |         2 | EmailChanged     | 2024-03-15T11:15:30.000Z   |
+----------------+-----------+------------------+----------------------------+
| user-123       |         3 | UserDeactivated  | 2024-03-15T14:45:00.000Z   |
+----------------+-----------+------------------+----------------------------+
```

### replay - Event Replay and Projection Rebuilding

Replay events from specific positions to rebuild projections or recover state.

```bash
eventuali replay [OPTIONS]
```

**Options:**
- `-p, --projection TEXT`: Projection name to rebuild
- `-f, --from-position INTEGER`: Start replay from specific position
- `-a, --aggregate-id TEXT`: Replay events for specific aggregate
- `-d, --database-url TEXT`: Database URL override
- `--help`: Show help message

**Examples:**

```bash
# Global replay (all events)
eventuali replay

# Rebuild specific projection
eventuali replay --projection user-analytics

# Replay specific aggregate from position
eventuali replay --aggregate-id user-123 --from-position 5

# Replay with custom database
eventuali replay --database-url "postgresql://user:pass@host/db" --projection sales-summary
```

**What it does:**
- Replays events in chronological order
- Rebuilds projections with fresh data
- Supports partial replay from specific positions
- Shows progress with visual progress bars
- Validates event consistency during replay

### benchmark - Performance Testing

Run comprehensive performance benchmarks against the event store.

```bash
eventuali benchmark [OPTIONS]
```

**Options:**
- `-d, --duration INTEGER`: Benchmark duration in seconds
- `-r, --events-per-second INTEGER`: Target events per second
- `-ops, --operations [create|persist|load|all]`: Operations to benchmark (default: all)
- `-o, --output [table|json]`: Output format
- `-d_url, --database-url TEXT`: Database URL override
- `--help`: Show help message

**Examples:**

```bash
# Run full benchmark suite
eventuali benchmark

# Quick 30-second benchmark
eventuali benchmark --duration 30 --events-per-second 5000

# Test only event creation
eventuali benchmark --operations create --duration 10

# Benchmark against PostgreSQL
eventuali benchmark --database-url "postgresql://user:pass@localhost/test" --duration 60

# Get JSON results for analysis
eventuali benchmark --output json --duration 15
```

**Benchmark Results Example:**

```
Benchmark Results:
+-------------------+-------------------+---------------+----------------------+--------------+---------------+
| operation         |   duration_seconds |   total_events |   events_per_second |   target_eps | efficiency    |
+===================+===================+===============+======================+==============+===============+
| Event Creation    |               10.0 |          8543 |              854.30 |         1000 | 85.4%         |
+-------------------+-------------------+---------------+----------------------+--------------+---------------+
| Event Persistence|               10.0 |           127 |               12.70 |          100 | 127.0%        |
+-------------------+-------------------+---------------+----------------------+--------------+---------------+
| Event Loading     |               10.0 |           456 |               45.60 |          200 | 22.8%         |
+-------------------+-------------------+---------------+----------------------+--------------+---------------+

Benchmark Summary:
┏━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Metric                   ┃ Value                   ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ Total Events Processed   │ 9126                    │
│ Average Efficiency       │ 78.4%                   │
│ Database Backend         │ SQLITE                  │
│ Benchmark Duration       │ 10s                     │
└──────────────────────────┴─────────────────────────┘
```

### backup and restore - Do Not Work

`eventuali backup` and `eventuali restore` do not work in this version. Both stop with an error and exit code 1. They do not open the database, read a file or write a file. This also applies to `restore --dry-run`.

Copy the database with the tools of that database, for example `pg_dump` for PostgreSQL or the `.backup` command of the `sqlite3` program for SQLite. Restore the copy into an empty database and check it before you rely on it.

**Backup files from version 0.2.2 and older do not hold your events.** In those versions, `backup` added five demo users (`backup-demo-0` to `backup-demo-4`) to the database and saved only those. `restore` reported success but stored nothing. If you used these commands, make a real copy of the database now. Do this before you remove the demo users.

## Database Support

The CLI supports multiple database backends:

### SQLite

```bash
# In-memory (for testing)
eventuali init --database-url "sqlite://:memory:"

# File-based
eventuali init --database-url "sqlite:///path/to/events.db"
```

**Do not open the same SQLite file with Python's `sqlite3` module in a process that uses the event store.** Saved events can be lost without an error, or the process can crash. Read the file from another process instead, for example with the `sqlite3` program.

In a test, two processes saved to one file, and each also read it with the `sqlite3` module. In each of 2 of 200 runs, 19 saves that had reported success were missing, and SQLite's integrity check found no fault. When another process read the file, 100 runs lost nothing. Version 0.1.1 has the same fault: 9 of 200 runs lost saves.

### PostgreSQL

```bash
# Basic connection
eventuali init --database-url "postgresql://username:password@localhost/eventuali"

# With custom port and options
eventuali init --database-url "postgresql://user:pass@localhost:5433/events?sslmode=require"
```

## Performance Optimization Tips

### For SQLite
- Use file-based SQLite for persistence: `sqlite:///events.db`
- Enable WAL mode for better concurrency
- Consider periodic VACUUM operations

### For PostgreSQL
- Use connection pooling for high-throughput scenarios
- Optimize `work_mem` and `shared_buffers` settings
- Consider partitioning for very large event tables

## Common Workflows

### Development Setup

```bash
# 1. Initialize development database
eventuali init --database-url "sqlite:///dev_events.db"

# 2. Run benchmarks to validate performance
eventuali benchmark --duration 30

# 3. Query events during development
eventuali query --limit 20
```

### Production Deployment

```bash
# 1. Initialize production database
eventuali init --database-url "postgresql://user:pass@prod-db/events"

# 2. Run migrations for schema updates
eventuali migrate --version 2.1.0

# 3. Set up monitoring queries
eventuali query --from-version 1000 --limit 100 --output json > recent_events.json
```

Do not run `eventuali benchmark` on a production database. It leaves test users there (see [Known Faults](#known-faults)).

### Disaster Recovery

Restore the database from a copy that you made with the tools of that database, and check it with those tools. `eventuali backup` and `eventuali restore` do not work. `eventuali replay` does not rebuild a projection, and `eventuali query` does not show stored events (see [Known Faults](#known-faults)).

## Troubleshooting

### Connection Issues

Do not use `eventuali init` to test a connection. It writes a test user, and with `--force` it deletes an existing SQLite file with all its events. Older versions of this guide gave that advice.

```bash
# Check configuration
eventuali config --list
```

### Performance Issues

Run these commands only on a test database, because they leave test users there.

```bash
# Run diagnostics
eventuali benchmark --operations all --duration 60

# Check for slow operations
eventuali benchmark --operations persist --duration 30
```

### Data Issues

```bash
# Inspect specific aggregate
eventuali query --aggregate-id problematic-id

# Check event consistency
eventuali replay --aggregate-id problematic-id --from-position 0
```

## Known Faults

These commands do not do what their messages, or other parts of this guide, say:

- `replay` replays no events and rebuilds no projection, but reports success.
- `migrate` runs no migration. It creates missing tables, changes the version in the configuration file, and accepts any version.
- `rollback` does not change the database. It changes only the version in the configuration file.
- `benchmark` leaves test users (`persist-user-<number>` and `load-user-<number>`) in the database. A second run on the same database can fail with a version conflict.
- `init` leaves the test user `test-init-user` in the database. A second `init` on the same PostgreSQL database fails with a version conflict.
- `query` with an aggregate ID finds no events, also if they are stored. Without an ID, it shows sample data, not your events.
- `health` takes the migration status from the configuration file, not from the database. It also creates a missing SQLite file or missing tables, and changes an SQLite file to WAL mode.

## Integration with CI/CD

### GitHub Actions Example

```yaml
name: Eventuali CLI Tests
on: [push, pull_request]

jobs:
  test-cli:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v3
      - name: Setup Eventuali
        run: |
          cd eventuali-python
          uv sync
          uv run maturin develop
      
      - name: Test CLI Commands
        run: |
          uv run eventuali init --database-url "sqlite://:memory:"
          uv run eventuali benchmark --duration 10 --operations create
          uv run eventuali query --limit 5
```

### Docker Integration

```dockerfile
FROM python:3.11-slim

# Install Eventuali
COPY eventuali-python /app/eventuali-python
WORKDIR /app/eventuali-python
RUN pip install uv && uv sync && uv run maturin develop

# CLI is now available
ENTRYPOINT ["uv", "run", "eventuali"]
```

## Advanced Configuration

### Environment Variables

The CLI respects these environment variables:

- `EVENTUALI_DATABASE_URL`: Default database URL
- `EVENTUALI_LOG_LEVEL`: Logging level (DEBUG, INFO, WARNING, ERROR)
- `EVENTUALI_CONFIG_DIR`: Custom configuration directory

### Custom Configuration File

```bash
# Use custom config file
eventuali --config /path/to/custom-config.json init
```

### Batch Operations

```bash
# Run multiple commands in sequence
eventuali init --database-url "sqlite:///batch.db" && \
eventuali benchmark --duration 30 && \
eventuali replay --projection analytics
```

## API Integration

The CLI can be used programmatically:

```python
import subprocess
import json

# Run benchmark and parse results
result = subprocess.run(
    ['uv', 'run', 'eventuali', 'benchmark', '--output', 'json', '--duration', '10'],
    capture_output=True,
    text=True
)

benchmark_data = json.loads(result.stdout)
print(f"Events per second: {benchmark_data[0]['events_per_second']}")
```

## Version Information

```bash
# Check CLI version
eventuali --version

# Get detailed version information
eventuali config --list | grep version
```

## Support and Development

- **Source Code**: https://github.com/primevalai/eventuali
- **Issues**: Report bugs and feature requests via GitHub Issues
- **Documentation**: Additional docs available in the repository
- **Examples**: See the `examples/` directory for usage patterns

The Eventuali CLI provides a powerful interface for managing event sourcing operations from development through production deployment. Its comprehensive feature set supports the full lifecycle of event-driven applications.