# Freeside System and Workspace Orchestration
import 'common.just'

set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

# Bootstrap the developer workspace (clone repositories, create directories)
setup *args="":
    @./setup.sh {{args}}

# Assemble the compiler sandbox from pre-built base + builder packages
build-sandbox:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools sandbox build

# Clean all subprojects and local build workspaces recursively
clean:
    @echo "=== [Root Coordinator] Cleaning Multi-Repo Workspace ==="
    just straylight::clean
    @if [ -d "bootstrap" ]; then \
        echo "=== [Bootstrap] Purging sandbox build artifacts ==="; \
        just bootstrap::clean; \
    fi
    @echo "=== [Root Coordinator] Purging build logs ==="
    sudo rm -f build/*.log

# Purge active build sandbox directory
purge-sandbox:
    @echo "=== [sys] Purging active build sandbox ==="
    sudo rm -rf build/sandbox


# Start an interactive shell (bash) inside the sandbox container
run-sandbox:
    #!/usr/bin/env bash
    set -euo pipefail
    
    if [ ! -d "build/sandbox" ]; then
        echo "Active sandbox directory build/sandbox does not exist."
        echo "Please build a package or extract sandbox-root.tgz first."
        exit 1
    fi
    
    echo "=== [sys] Entering sandbox (interactive bash shell) ==="
    sudo systemd-nspawn \
        -D build/sandbox \
        --bind "$(pwd)/packages:/workspace/packages" \
        --bind "$(pwd)/build:/workspace/build" \
        --bind "$(pwd)/build/packages:/workspace/packages_output" \
        --as-pid2 \
        --register=no \
        --setenv=STRAYLIGHT_PACKAGES_ROOT=/workspace/packages \
        --setenv=STRAYLIGHT_BUILDER_ROOT=/workspace/build \
        --setenv=STRAYLIGHT_BUILDER_OUTPUT_ROOT=/workspace/packages_output \
        --setenv=PEX_EMIT_WARNINGS=false \
        /bin/bash
    echo "=== [sys] destroying sandbox ==="
    sudo rm -rf build/sandbox

