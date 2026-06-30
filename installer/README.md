# Freeside OS Installer

**`freeside-install`** — Declarative Installation & Hydration Pipeline for Freeside OS.

A Python CLI + Textual TUI application that orchestrates both the offline Stage 1 hardware provisioning (from the Live ISO) and the post-boot Stage 2 profile hydration (`--finish-install`).

## Usage

```bash
# Interactive TUI wizard → writes installation-plan.toml and executes Stage 1
freeside-install

# Generate plan only (no disk operations)
freeside-install --plan-only

# Execute from a pre-written plan (skip TUI)
freeside-install --from-plan /path/to/installation-plan.toml

# Post-boot hydration (called by freeside-hydrate.service)
freeside-install --finish-install
```

## Architecture

The codebase follows a **Service + Use Case** pattern:

- **Models / DTOs** (`models.py`) — Pure dataclass containers for `InstallationPlan` and its sub-configs.
- **Services** (`services/`) — Stateful classes injected with a shared `CommandRunner`. They encapsulate domains (storage, filesystem, provisioning), track internal state (open LUKS mappers, active mounts), and provide self-contained cleanup.
- **Use Cases** (`usecases/`) — Stateless workflow functions that instantiate services, wire dependencies, and coordinate execution sequences.
- **TUI** (`tui/`) — Textual screens that capture user input and produce an `InstallationPlan` DTO.

```
src/freeside_installer/
├── cli.py              # Click entry point
├── guards.py           # Live ISO / installed system environment guards
├── models.py           # InstallationPlan dataclass hierarchy (DTOs)
├── plan_io.py          # TOML serialization / deserialization
├── services/           # Stateful service classes
│   ├── runner.py       # CommandRunner: subprocess wrapper (sudo, dry-run)
│   ├── storage.py      # StorageService: LUKS2, ESP formatting
│   ├── btrfs.py        # BtrfsService: pool, subvolumes, mounts
│   ├── seeding.py      # SeedingService: archive extraction
│   ├── provisioning.py # ProvisioningService: firstboot, useradd
│   ├── bootloader.py   # BootloaderService: systemd-boot, UKI, TPM2
│   └── hydration.py    # HydrationService: network, straylight sync
├── usecases/           # Stateless workflow coordination
│   ├── plan_wizard.py  # TUI screens → InstallationPlan
│   ├── stage1.py       # Offline provisioning pipeline
│   └── stage2.py       # Post-boot hydration pipeline
├── tui/                # Textual TUI presentation layer
│   ├── app.py, theme.py, screens/, widgets/
└── utils/              # Block device enumeration, zoneinfo, password hashing
```

See the [Installer Specification](file:///home/dq/Code/freeside/installer.md) (FS-SPEC-007) for the full design.

## Development

```bash
# Install all deps (project + test group) into managed .venv
uv sync --group test

# Run unit tests
uv run pytest tests/unit/ -v

# Run a single test file
uv run pytest tests/unit/test_models.py -v

# Run all tests
uv run pytest -v

# Launch the installer CLI directly (bypass env guard for testing)
FREESIDE_INSTALLER_UNSAFE=1 uv run freeside-install --plan-only
```
