# Freeside System and Workspace Orchestration
set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

# Bootstrap the developer workspace (clone repositories, create directories)
setup:
    @./setup.sh

# Build the compiler sandbox: compile packages using straylight and assemble the final rootfs
build-sandbox:
    #!/usr/bin/env bash
    set -euo pipefail
    
    just straylight::build

    if [ "{{keep_sandbox}}" != "true" ]; then
        echo "=== [Root Coordinator] Cleaning previous Sandbox ==="
        sudo rm -rf build/sandbox
    else
        echo "=== [Root Coordinator] Keeping previous Sandbox ==="
    fi
    mkdir -p build/packages

    echo "=== [Root Coordinator] Building base packages inside sandbox ==="
    STRAYLIGHT_PACKAGES_ROOT="$(pwd)/packages" \
    STRAYLIGHT_BUILDER_ROOT="$(pwd)/build" \
    STRAYLIGHT_BUILDER_OUTPUT_ROOT="$(pwd)/build/packages" \
    sudo -E build/straylight build --group base

    echo "=== [Root Coordinator] Building builder packages inside sandbox ==="
    STRAYLIGHT_PACKAGES_ROOT="$(pwd)/packages" \
    STRAYLIGHT_BUILDER_ROOT="$(pwd)/build" \
    STRAYLIGHT_BUILDER_OUTPUT_ROOT="$(pwd)/build/packages" \
    sudo -E build/straylight build --group builder

    echo "=== [Root Coordinator] Creating final sandbox tarball ==="
    OUTPUT="$(pwd)/build/sandbox-root.tgz"
    sudo tar -czf "${OUTPUT}" -C "$(pwd)/build/sandbox" .
    
    USER_UID="${SUDO_UID:-$(id -u)}"
    USER_GID="${SUDO_GID:-$(id -g)}"
    sudo find "$(pwd)/build" -xdev -exec chown -h "${USER_UID}:${USER_GID}" {} +

    tarball_size="$(du -h "${OUTPUT}" | awk '{print $1}')"
    echo "================================================================"
    echo "Sandbox rootfs assembled successfully!"
    echo "  Tarball:   ${OUTPUT}"
    echo "  Size:      ${tarball_size}"
    echo "================================================================"

# Clean all subprojects and local build workspaces recursively
clean:
    @echo "=== [Root Coordinator] Cleaning Multi-Repo Workspace ==="
    just straylight::clean
    @echo "=== [Bootstrap] Purging sandbox build artifacts ==="
    just bootstrap::clean
    @echo "=== [Root Coordinator] Purging build logs ==="
    sudo rm -f build/*.log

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

