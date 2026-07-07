# Freeside Package Compilation
set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

# Compile a user-space package by name
build pkg_name:
    #!/usr/bin/env bash
    set -euo pipefail
    
    just straylight::build
    just fstools::build
    
    FLAGS=""
    if [ "{{keep_sandbox}}" = "true" ]; then
        FLAGS="--keep-sandbox"
    fi
    
    FSTOOLS_PATH="$(pwd)/build/fstools" \
    STRAYLIGHT_FSTOOLS_PATH="$(pwd)/build/fstools" \
    FSTOOLS_PACKAGES_DIR="$(pwd)/packages" \
    FSTOOLS_BUILD_DIR="$(pwd)/build" \
    FSTOOLS_OUTPUT_DIR="$(pwd)/build/packages" \
    STRAYLIGHT_PACKAGES_ROOT="$(pwd)/packages" \
    STRAYLIGHT_BUILDER_ROOT="$(pwd)/build" \
    STRAYLIGHT_BUILDER_OUTPUT_ROOT="$(pwd)/build/packages" \
    sudo -E build/straylight build --pkg "{{pkg_name}}" $FLAGS

# Compile all user-space packages belonging to a specific group inside a single sandbox
build-group group_name:
    #!/usr/bin/env bash
    set -euo pipefail
    
    just straylight::build
    just fstools::build
    
    FLAGS=""
    if [ "{{keep_sandbox}}" = "true" ]; then
        FLAGS="--keep-sandbox"
    fi

    FSTOOLS_PATH="$(pwd)/build/fstools" \
    STRAYLIGHT_FSTOOLS_PATH="$(pwd)/build/fstools" \
    FSTOOLS_PACKAGES_DIR="$(pwd)/packages" \
    FSTOOLS_BUILD_DIR="$(pwd)/build" \
    FSTOOLS_OUTPUT_DIR="$(pwd)/build/packages" \
    STRAYLIGHT_PACKAGES_ROOT="$(pwd)/packages" \
    STRAYLIGHT_BUILDER_ROOT="$(pwd)/build" \
    STRAYLIGHT_BUILDER_OUTPUT_ROOT="$(pwd)/build/packages" \
    sudo -E build/straylight build --group "{{group_name}}" $FLAGS

# Clean compiled user-space packages
clean:
    @echo "=== [Root Coordinator] Purging compiled user-space packages ==="
    sudo rm -rf build/packages
