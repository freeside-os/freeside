# Freeside OS Package Compilation
set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

flags := if keep_sandbox == "true" { "--keep-sandbox" } else { "" }

# Compile a user-space package by name
build pkg_name:
    just straylight::build
    just fstools::build
    sudo -E build/straylight build --pkg "{{pkg_name}}" {{flags}}

# Compile all user-space packages belonging to a specific group inside a single sandbox
build-group group_name:
    just straylight::build
    just fstools::build
    sudo -E build/straylight build --group "{{group_name}}" {{flags}}

alias group := build-group

# Clean compiled user-space packages
clean:
    @echo "=== [Root Coordinator] Purging compiled user-space packages ==="
    sudo rm -rf build/packages
