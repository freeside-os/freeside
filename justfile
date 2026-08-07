# Freeside Workspace Master Orchestrator
set dotenv-load := false

# Centralized Workspace Environment Variables
export STRAYLIGHT_PACKAGES_ROOT := justfile_directory() + "/packages"
export STRAYLIGHT_BUILDER_ROOT := justfile_directory() + "/build"
export STRAYLIGHT_BUILDER_OUTPUT_ROOT := justfile_directory() + "/build/packages"

keep_sandbox := "false"

# Import shared functions
import 'just/common.just'

# Import sub-modules
mod? bootstrap 'bootstrap/justfile'
mod sys 'just/sys.just'
mod git 'just/git.just'
mod straylight 'just/straylight.just'
mod pkg 'just/pkg.just'
mod fstools 'just/fstools.justfile'
mod live 'just/live.just'
mod wintermute 'just/wintermute.just'

# Global entry points and backward-compatible aliases
alias clean := sys::clean
alias build-straylight := straylight::build
alias build-sandbox := sys::build-sandbox

