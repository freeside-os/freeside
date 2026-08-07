# Freeside Package Compilation
set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

flags := if keep_sandbox == "true" { "--keep-sandbox" } else { "" }

# Compile a user-space package by name
# Note: Sibling module targets (straylight::build, fstools::build) must be invoked explicitly in recipe body
# because Just isolated module scoping does not allow cross-module dependencies in recipe headers.
build pkg_name:
    just straylight::build
    just fstools::build
    sudo -E build/straylight build --pkg "{{pkg_name}}" {{flags}}

# Compile all user-space packages belonging to a specific group inside a single sandbox
build-group group_name:
    just straylight::build
    just fstools::build
    sudo -E build/straylight build --group "{{group_name}}" {{flags}}

# Clean compiled user-space packages
clean:
    @echo "=== [Root Coordinator] Purging compiled user-space packages ==="
    sudo rm -rf build/packages
