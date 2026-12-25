# Eventuali Package Publishing Guide

This guide explains how to publish all Eventuali packages to PyPI, similar to npm for Node.js and NuGet for .NET.

## Package Ecosystem

**Eventuali consists of three separate PyPI packages:**
- **eventuali**: Core event sourcing library (Rust + Python bindings)
- **eventuali-api-server**: FastAPI REST API server  
- **eventuali-mcp-server**: Model Context Protocol server

## Quick Summary

**Like npm/NuGet, but for Python:**
- **Repository**: PyPI (Python Package Index) - equivalent to npmjs.com or nuget.org
- **Install Commands**: 
  - `pip install eventuali` (core library)
  - `pip install eventuali-api-server` (includes eventuali)
  - `pip install eventuali-mcp-server` (includes both)
- **Publishing Tools**: 
  - `maturin publish` (for eventuali core with Rust bindings)
  - `uv publish` (for API and MCP servers)
- **Testing**: TestPyPI (staging) → PyPI (production)

## Publishing Workflow Overview

```mermaid
graph LR
    A[Local Development] --> B[TestPyPI]
    B --> C[Validation]
    C --> D[PyPI Production]
    D --> E[pip install eventuali]
```

## Prerequisites

### 1. Account Setup (Manual - One Time)

You'll need accounts on both platforms:

**TestPyPI (Staging)**:
- Visit: https://test.pypi.org/account/register/
- Create account: `username@primeval.ai`
- Purpose: Test package uploads safely

**PyPI (Production)**:
- Visit: https://pypi.org/account/register/
- Create account: `username@primeval.ai` 
- Purpose: Production package distribution

### 2. Configure Trusted Publishing (Recommended 2025 Security)

**You need to set up trusted publishing for ALL THREE packages:**

**TestPyPI Setup**:
1. Go to: https://test.pypi.org/manage/account/publishing/
2. Add three publishers:
   - Repository: `primevalai/onyx-octopus`, Project: `eventuali`, Workflow: `publish.yml`, Environment: `testpypi`
   - Repository: `primevalai/onyx-octopus`, Project: `eventuali-api-server`, Workflow: `publish.yml`, Environment: `testpypi`  
   - Repository: `primevalai/onyx-octopus`, Project: `eventuali-mcp-server`, Workflow: `publish.yml`, Environment: `testpypi`

**PyPI Setup**:
1. Go to: https://pypi.org/manage/account/publishing/
2. Add three publishers:
   - Repository: `primevalai/onyx-octopus`, Project: `eventuali`, Workflow: `publish.yml`, Environment: `pypi`
   - Repository: `primevalai/onyx-octopus`, Project: `eventuali-api-server`, Workflow: `publish.yml`, Environment: `pypi`
   - Repository: `primevalai/onyx-octopus`, Project: `eventuali-mcp-server`, Workflow: `publish.yml`, Environment: `pypi`

*Note: Trusted publishing eliminates the need for API tokens - GitHub generates short-lived tokens automatically.*

## Automated Publishing (GitHub Actions)

### Current Configuration

The project now includes automated CI/CD workflows:

**📁 `.github/workflows/publish.yml`**:
- **Triggers**: Push to master (TestPyPI), Release tags (PyPI)
- **Packages**: All three packages published automatically
- **Core Library**: Windows x86_64, macOS arm64 and Linux (x86_64 + aarch64, manylinux2014) wheels
- **API/MCP Servers**: Platform-independent pure Python wheels
- **Python versions**: 3.9+ (eventuali), 3.9+ (api-server), 3.10+ (mcp-server)
- **Testing**: Each wheel is tested on Python 3.9 and 3.15 in the job that builds it. Only these tested wheels are published.
- **Versions**: `scripts/set_version.py` writes the version before each build. A release takes it from the tag, which must be `vX.Y.Z` or `X.Y.Z`, and its servers require that version of our other packages or later.
- **Rust packages**: Each build job saves its `Cargo.lock` as a workflow artifact
- **Security**: Trusted publishing (no stored secrets)

### Automated Workflow Triggers

1. **Development**: Every push to `master` → TestPyPI
2. **Production**: Create GitHub release → PyPI
3. **Validation**: PR builds test wheels but don't publish

## Manual Publishing (Local Development)

### TestPyPI (Staging)

```bash
# Build the package
cd eventuali-python
uv run maturin build --release

# Publish to TestPyPI
uv run maturin publish --repository testpypi
```

#### Test an installation from TestPyPI

Do not use TestPyPI as a package index, also not as an extra index. Anyone can upload a package there under the name of one of our dependencies, and an install can run its code. Take only our own wheel from TestPyPI, and all dependencies from PyPI:

1. Open `https://test.pypi.org/project/<package>/<version>/#files` and copy the URL of the wheel for your platform. Without the version, the page can show an older release.
2. Get the expected SHA-256 from the build, not from TestPyPI. For a wheel from GitHub Actions, download the `dist-*` artifact of that run and use `sha256sum` on the wheel. For a local build, use the wheel in `target/wheels/`.
3. Download the wheel, compare the hash, and install the file. Stop if the hash is different.

```bash
unset UV_INDEX UV_EXTRA_INDEX_URL UV_FIND_LINKS UV_CONFIG_FILE

curl -fLO "<wheel URL>" &&
  echo "<expected SHA-256>  <wheel file>" | sha256sum --check &&
  uv venv test-env &&
  uv pip install --no-config --python test-env --default-index https://pypi.org/simple/ --only-binary :all: "./<wheel file>" &&
  uv run --no-project --python test-env python -c "import eventuali"
```

The `&&` signs stop the block if the hash is different. The first line and `--no-config` ignore other indexes from your own `uv` settings.

To test a server package, download and check the wheel of each of our packages that it needs. Continue only if every hash is correct. Then give all the wheel files to one `uv pip install` command, and import the server module also, for example `eventuali_api_server`.

### PyPI (Production)

```bash
# Build the package  
cd eventuali-python
uv run maturin build --release

# Publish to PyPI
uv run maturin publish

# Verify installation
pip install eventuali
```

## Release Process

### Using the Release Preparation Script

```bash
# Test what would change
uv run python scripts/prepare-release.py --version 0.2.0 --dry-run

# Execute the release preparation
uv run python scripts/prepare-release.py --version 0.2.0 --execute
```

### Manual Release Steps

1. **Prepare Release**:
   ```bash
   # Update version numbers
   # eventuali-python/pyproject.toml: version = "0.2.0"
   # eventuali-core/Cargo.toml: version = "0.2.0"  
   # eventuali-python/Cargo.toml: version = "0.2.0"
   
   # Test everything works
   uv run python examples/01_basic_event_store_simple.py
   cargo test --workspace
   uv run pytest eventuali-python/tests/
   ```

2. **Create Release**:
   ```bash
   # Commit version changes
   git add .
   git commit -m "chore: bump version to 0.2.0"
   
   # Create and push tag
   git tag v0.2.0
   git push origin v0.2.0
   
   # Create GitHub release (triggers PyPI publish)
   gh release create v0.2.0 --title "Eventuali v0.2.0" --notes-file release-notes-0.2.0.md
   ```

3. **Verify Publication**:
   ```bash
   # Check PyPI page
   open https://pypi.org/project/eventuali/
   
   # Test installation
   pip install eventuali==0.2.0
   ```

## Package Distribution

### Installation Methods

Once published, users can install any or all Eventuali packages:

```bash
# Core event sourcing library only
pip install eventuali
uv add eventuali

# FastAPI REST API server (includes eventuali)
pip install eventuali-api-server  
uv add eventuali-api-server

# MCP server (includes eventuali + eventuali-api-server)
pip install eventuali-mcp-server
uv add eventuali-mcp-server

# Install all packages separately (if needed)
pip install eventuali eventuali-api-server eventuali-mcp-server
uv add eventuali eventuali-api-server eventuali-mcp-server

# With specific versions
pip install eventuali==0.2.0 eventuali-api-server==0.1.0
uv add eventuali==0.2.0 eventuali-api-server==0.1.0

# Development installation
pip install eventuali[dev] eventuali-api-server[dev] eventuali-mcp-server[dev]
uv add eventuali[dev] eventuali-api-server[dev] eventuali-mcp-server[dev]
```

### Dependency Structure

```
eventuali-mcp-server
├── eventuali-api-server  
│   └── eventuali (core)
└── mcp>=1.30.0,<2

eventuali-api-server  
├── eventuali (core)
├── fastapi>=0.100.0
└── uvicorn>=0.23.0

eventuali (core)
├── pydantic>=2.0.0
└── [Rust binary components]
```

### Platform Support

**Supported Platforms** (via automated wheels):
- **Linux**: x86_64, aarch64 (manylinux2014+)
- **macOS**: Apple Silicon (arm64)
- **Windows**: x86_64
- **Python**: 3.9 or later

**Fallback**: Source distribution (sdist) compiles on any platform with Rust toolchain.

## Performance & Features

### Installation Speed
- **Wheels**: Instant installation (pre-compiled)
- **Source**: ~2-3 minutes (Rust compilation)
- **Size**: ~15-25MB (includes Rust binary)

### Key Selling Points
- **10-60x faster** than pure Python event sourcing
- **Drop-in replacement** for pyeventsourcing
- **Multi-database**: PostgreSQL, SQLite built-in
- **Enterprise ready**: Security, compliance, multi-tenancy

## Troubleshooting

### Common Issues

**"No matching wheel found"**:
- Platform not supported → Install from source
- Python version too old → Upgrade to 3.9+

**"Failed building wheel"**:
- Missing Rust toolchain → Install via rustup.rs
- Missing protobuf → Install protobuf-compiler

**"Import error after installation"**:
- ABI compatibility issue → Reinstall with `--force-reinstall`
- Check Python version compatibility

### Development Issues

**Local publishing test**:
```bash
# Test build locally before publishing
cd eventuali-python
uv run maturin develop --release
uv run python -c "import eventuali; print('✓ Local build works')"
```

## Comparison to npm/NuGet

| Feature | npm (Node.js) | NuGet (.NET) | PyPI (Python) |
|---------|---------------|---------------|---------------|
| **Registry** | npmjs.com | nuget.org | pypi.org |
| **Install** | `npm install pkg` | `dotnet add package Pkg` | `pip install pkg` |
| **Publish** | `npm publish` | `nuget push` | `maturin publish` |
| **Staging** | npm tags | NuGet preview | TestPyPI |
| **Config** | package.json | .csproj | pyproject.toml |
| **CI/CD** | GitHub Actions | GitHub Actions | GitHub Actions |

## Next Steps

1. **Setup accounts** on PyPI and TestPyPI
2. **Configure trusted publishing** in repository settings
3. **Test workflow** with a push to master, which publishes to TestPyPI; a GitHub pre-release publishes nothing. A pre-release that you later change to a full release also publishes nothing. Create a new release.
4. **Go live** with v0.1.0 release

After setup, releasing new versions is as simple as creating a GitHub release - just like publishing to npm or NuGet registries.