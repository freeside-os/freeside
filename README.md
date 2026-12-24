# Freeside OS Workspace

Freeside is a next-generation, independent Linux distribution engineered for resilience, absolute predictability, and zero-maintenance overhead. It utilizes a declarative, stateless core, a modern systemd stack, and isolated compiler sandboxes to prevent dynamic host library contamination.

---

## Workspace Layout

```text
freeside/ (Workspace Root)
├── bootstrap/                   # Stage 0 bootstrap engine (optional)
│   ├── justfile                 # Local build/clean targets
│   ├── Stage0.sh                # Host-driven environment download & assembly
│   ├── sources.txt              # Registry of pre-compiled musl assets
│   ├── packages.sh              # Central list of packages (Stage 0 APKs)
│   └── patches/                 # Architecture or musl-specific patches
├── docs/                        # Project technical specifications & designs
├── fstools/                     # Developer & builder CLI (pkg, initrd, image, sandbox)
├── installer/                   # Declarative interactive TUI installer (Python/Textual)
├── packages/                    # User-space package manifests & recipes
├── straylight/                  # Custom package manager CLI and state daemon (Rust)
└── wintermute/                  # Autonomous agentic development & packaging harness
```

---

## Workspace Setup & Bootstrapping

To bootstrap the developer workspace (create directories and clone the sub-repositories):

### Remote Bootstrapping (One-liner)
You can bootstrap the workspace in any empty directory using `uvx`:
```bash
uvx --from "git+https://github.com/freeside-os/freeside.git#subdirectory=fsdev" fsdev utils workspace init
```

### Local Bootstrapping (Existing Clone)
If you already cloned this repository, install `fsdev` on your `PATH` (or use `mise`) and run `fsdev utils workspace init`:
```bash
uv tool install --editable ./fsdev
fsdev utils workspace init
```
By default, the stage0/stage1 `bootstrap` repository is omitted. To include the `bootstrap` repository:
```bash
fsdev utils workspace init --include-bootstrap
```

---

## Build Prerequisites

To run the bootstrap pipeline, your host system must satisfy the following:
* **Operating System**: Arch Linux (x86_64-pc-linux-gnu)
* **Privileges**: Root/sudo access (required for `systemd-nspawn` container sandboxing and preserving SUID/SGID metadata)
* **Required Tools**: `just` (>= 1.51.0), `systemd` (with `systemd-nspawn` support), `curl`, `tar`

---

## Build Instructions

### 1. Build the Bootstrap Core
Freeside OS bootstrapping is a two-stage process:

* **Stage 0: Alpine Host Sandbox (One-time Setup)**
  Build the initial musl-based compiler sandbox core inside a Docker container:
  ```bash
  just bootstrap::build-sandbox
  ```
  This generates `build/bootstrap/sandbox-root.tgz`.

* **Stage 0 to Stage 1 Promotion (Manual Step)**
  Since Straylight expects the sandbox core at the root of the builder output, manually copy the sandbox tarball:
  ```bash
  cp build/bootstrap/sandbox-root.tgz build/sandbox-root.tgz
  ```

* **Stage 1: Pure Sandbox Recompilation & Assembly**
  To rebuild stale `base` and `builder` packages inside the isolated Freeside sandbox and assemble a pure environment:
  ```bash
  fsdev build sandbox
  ```
  This assembles the compiled `base` and `builder` packages into the final, pure `build/sandbox-root.tgz`.

### 2. Build Host Developer Tools
From the root of the monorepo, execute:
```bash
fsdev build tools         # Or: fsdev build straylight
```
This compiles the host tools (`straylight`, `fstools`, `installer`) into `build/` and syncs their package manifest checksums.

### 3. Running Package & Live ISO Builds
Use `fsdev` to plan and build only stale targets:
```bash
fsdev status              # Inspect freshness across host tools, packages, sandbox, and Live ISO
fsdev plan                # Preview minimal DAG rebuild plan
fsdev build --pkg <name>  # Build a package inside systemd-nspawn (supports --keep-sandbox)
fsdev build live-iso      # Build Live ISO
fsdev run                 # Build stale artifacts and boot QEMU (--installed boots disk directly)
```

### 4. Output Artifacts
Once completed, the final package will be created in:
* **Bootstrap Core Tarball**: `build/sandbox-root.tgz` *(ownership is automatically assigned back to the host user)*
* **Straylight CLI Binary**: `build/straylight`
* **Compiled User-space Packages**: `build/packages/`

### 5. Cleaning the Workspace
To purge transient host tool caches and intermediate build directories:
```bash
fsdev clean               # tools (default) | sandbox | live | packages | all
```

---

## Wintermute AI Harness

To use Wintermute from the workspace root, configure your Gemini API key in a git-ignored `.env` file (seeded from [.env-example](.env-example)) and launch the interactive REPL or one-shot CLI:

```bash
cp .env-example .env
# Edit .env and set GEMINI_API_KEY=...

just wintermute chat
just wintermute exec "Patch CVE in zlib" --domain packages --target zlib
```

See the [Wintermute Platform Guide](docs/guides/wintermute.md) and [wintermute/README.md](wintermute/README.md) for full configuration, pipeline, and REPL command details.


