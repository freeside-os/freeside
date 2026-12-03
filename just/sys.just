# Freeside System and Workspace Orchestration
import 'common.just'

set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

# Bootstrap the developer workspace (clone repositories, create directories)
setup *args="":
    @./setup.sh {{args}}

# Show freshness status of packages, compiler sandbox, and live ISO image
status *args="":
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools status {{args}}

# Clean all subprojects and local build workspaces recursively
clean:
    @echo "=== [Root Coordinator] Cleaning Multi-Repo Workspace ==="
    just straylight::clean
    just fstools::clean
    just installer::clean
    just wintermute::clean
    @if [ -d "bootstrap" ]; then \
        echo "=== [Bootstrap] Purging sandbox build artifacts ==="; \
        just bootstrap::clean; \
    fi
    @echo "=== [Root Coordinator] Purging build logs ==="
    sudo rm -f build/*.log

# --- Backward-Compatible Sandbox Delegations ---

# Assemble the compiler sandbox (forwarded to sandbox::build)
build-sandbox:
    just sandbox::build

# Purge active build sandbox directory (forwarded to sandbox::clean)
purge-sandbox:
    just sandbox::clean

# Start an interactive shell inside sandbox container (forwarded to sandbox::shell)
run-sandbox:
    just sandbox::shell
