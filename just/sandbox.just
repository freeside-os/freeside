# Freeside Compiler Sandbox Orchestration
import 'common.just'

set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

# Assemble the compiler sandbox container from pre-built base + builder packages
build:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools sandbox build

# Start an interactive shell (bash) inside the sandbox container
shell:
    #!/usr/bin/env bash
    set -euo pipefail
    
    if [ ! -d "build/sandbox" ]; then
        echo "Active sandbox directory build/sandbox does not exist."
        echo "Please build a package or run 'just sandbox::build' first."
        exit 1
    fi
    
    mkdir -p build/meta build/logs build/workspace build/packages
    echo "=== [sandbox] Entering sandbox (interactive bash shell) ==="
    sudo systemd-nspawn \
        -D build/sandbox \
        --bind-ro "$(pwd)/packages:/workspace/packages" \
        --bind "$(pwd)/build/meta:/workspace/build/meta" \
        --bind "$(pwd)/build/logs:/workspace/build/logs" \
        --bind "$(pwd)/build/workspace:/workspace/build/workspace" \
        --bind "$(pwd)/build/packages:/workspace/packages_output" \
        --as-pid2 \
        --register=no \
        --setenv=STRAYLIGHT_PACKAGES_ROOT=/workspace/packages \
        --setenv=STRAYLIGHT_BUILDER_ROOT=/workspace/build \
        --setenv=STRAYLIGHT_BUILDER_OUTPUT_ROOT=/workspace/packages_output \
        --setenv=PEX_EMIT_WARNINGS=false \
        /bin/bash
    echo "=== [sandbox] destroying sandbox ==="
    sudo rm -rf build/sandbox

alias run := shell

# Purge active build sandbox directory and metadata
clean:
    @echo "=== [sandbox] Purging active build sandbox ==="
    sudo rm -rf build/sandbox
    @rm -f build/meta/sandbox-info.toml

alias purge := clean
