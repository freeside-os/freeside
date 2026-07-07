# Freeside Workspace Master Orchestrator
set dotenv-load := false

keep_sandbox := "false"

# Import sub-modules
mod bootstrap 'bootstrap/justfile'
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

