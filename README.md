# cli-manager

Unified CLI version tracker and local binary installer for **Windows (`windows-x64`)** and **macOS Apple Silicon (`macos-arm64`)**.

All CLI tools and their approved baseline versions are declared in `cli-config.yaml`. Binaries are downloaded directly from official upstream releases into `cli-exec/<platform>/` on each machine (ignored by Git) and exposed globally via a single user `PATH` shim directory (`cli-exec/<platform>/bin/`), so both humans and AI coding agents can invoke tools from any working directory without `cd`-ing into this repository.

## Features

- **Single Configuration (`cli-config.yaml`)**: Declares which CLI tools to manage, their pinned current versions, official links, and per-OS download assets.
- **Global Shims for AI & Terminal Use**: `setup-path` registers `cli-exec/<platform>/bin` and creates the `cli` command. Installing a tool adds its command to that directory.
- **Zero Third-Party Python Dependencies**: Written in pure Python 3 standard library (`urllib`, `zipfile`, `tarfile`, `hashlib`, etc.).
- **Weekly Version Dashboard (GitHub Pages)**: A single scheduled GitHub Actions workflow checks upstream latest versions weekly, updates `site/data.json`, and publishes the status dashboard to GitHub Pages without touching your pinned versions.

## Repository Layout

```text
cli-manager/
├── README.md
├── cli-config.yaml                # CLI definitions, current versions, and upstream URLs
├── scripts/
│   ├── common.py                  # Config parser, platform detection, download & checksum helpers
│   ├── cli.py                     # Local installer: setup-path / install / update / list / doctor
│   └── check_versions.py          # Upstream version checker for GitHub Pages
├── cli-exec/                      # Local downloaded binaries & shims (gitignored)
│   ├── windows-x64/
│   │   ├── <tool>/                # Extracted tool payload
│   │   └── bin/                   # Command shims (.cmd) added to user PATH
│   └── macos-arm64/
│       ├── <tool>/                # Extracted tool payload
│       └── bin/                   # Symlink shims added to user PATH
├── site/                          # GitHub Pages dashboard (Current vs. Latest + Official URL)
│   ├── favicon.svg
│   ├── index.html
│   ├── style.css
│   ├── app.js
│   └── data.json
├── .github/
│   └── workflows/
│       └── check-versions.yml     # Weekly upstream version check & Pages deployment
└── LICENSE
```

## Quick Start

The configured commands are `gh`, `oc`, `elastic` (the new `@elastic/cli`), `vercel`, `wrangler`, `tccli`, and `aws` (AWS CLI v2). Use Python 3.10+ with pip for `tccli`; the three npm tools (`elastic`, `vercel`, and `wrangler`) also require a compatible Node.js and npm on PATH. Packages are installed inside the checkout, not globally.

### 1. Register the shim directory in your user `PATH` (once per machine)

**Windows (PowerShell or Git Bash):**

```bash
py scripts/cli.py setup-path
```

**macOS (Apple Silicon):**

```bash
python3 scripts/cli.py setup-path
```

Restart your terminal (or coding agent) once so the updated `PATH` takes effect. After that, the `cli` command and all installed CLI shims are available from any directory.

### 2. Install or update CLI tools

```bash
# Install all tools configured in cli-config.yaml
cli install --all

# Install or update a single tool
cli install gh
cli update oc

# Re-download all tools to match cli-config.yaml
cli update --all
```

### 3. Inspect installed status & PATH health

```bash
# Compare configured versions with locally installed versions
cli list

# Verify PATH registration and check if any tool is shadowed by another installation
cli doctor
cli doctor --json
```

## Upgrading a CLI Version

1. Check the GitHub Pages dashboard (or run `python3 scripts/check_versions.py`) to compare **Current Version** against **Latest Version**.
2. When you decide to upgrade a tool, update its `version` field in `cli-config.yaml` and commit the change.
3. On each machine, pull the repository and run `cli update <tool>` (or `cli update --all`).

Each platform inherits the tool's `version`. To pin a different release for one OS, add `version: "..."` inside its existing `assets.macos-arm64` or `assets.windows-x64` mapping. The installer, `cli list`, and dashboard use the same effective pin. The dashboard lists both pins and counts a tool once if either platform is behind; it does not collect installed versions from your computers.

## License

[MIT](LICENSE) © 2026 OrekiYuta
