# Freeside Workspace Master Orchestrator
set dotenv-load := false

# Centralized Workspace Environment Variables
export STRAYLIGHT_PACKAGES_ROOT := env_var_or_default("STRAYLIGHT_PACKAGES_ROOT", justfile_directory() + "/packages")
export STRAYLIGHT_BUILDER_ROOT := env_var_or_default("STRAYLIGHT_BUILDER_ROOT", justfile_directory() + "/build")
export STRAYLIGHT_BUILDER_OUTPUT_ROOT := env_var_or_default("STRAYLIGHT_BUILDER_OUTPUT_ROOT", justfile_directory() + "/build/packages")

keep_sandbox := "false"

# Import shared functions
import 'just/common.just'

# --- Subprojects (Developer Tools & Infrastructure) ---
mod? bootstrap 'bootstrap/justfile'
mod straylight 'straylight/justfile'
mod installer 'installer/justfile'
mod fstools 'fstools/justfile'
mod wintermute 'wintermute/justfile'

# --- OS Domains (Freeside Distribution Pipelines) ---
mod pkg 'just/pkg.just'
mod sandbox 'just/sandbox.just'
mod live 'just/live.just'
mod git 'just/git.just'
mod sys 'just/sys.just'

# --- Global Convenience Aliases & Shortcuts ---
alias setup := sys::setup
alias clean := sys::clean
alias build-straylight := straylight::build
alias build-installer := installer::build
alias build-sandbox := sandbox::build
alias build-status := sys::status
alias status := git::status

# Unconditionally rebuild all host developer tools (straylight, installer, fstools)
build-tools:
    @echo "=== Building all host tools (straylight, installer, fstools) ==="
    just straylight::build
    just installer::build
    just fstools::build
    @echo "=== All host tools built successfully! ==="

# Run test suites across all core subprojects
test-all:
    @echo "=== Running all subproject test suites ==="
    just straylight::test
    just fstools::test
    just installer::test
    just wintermute::test
    @echo "=== All test suites passed! ==="
