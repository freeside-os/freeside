#!/usr/bin/env bash
# setup.sh — Bootstraps the Freeside OS development workspace
set -euo pipefail

INCLUDE_BOOTSTRAP=false

usage() {
    echo "Usage: $0 [OPTIONS]"
    echo ""
    echo "Options:"
    echo "  --include-bootstrap  Include the stage0/stage1 bootstrap repository during clone"
    echo "  -h, --help           Show this help message"
    exit 0
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --include-bootstrap)
            INCLUDE_BOOTSTRAP=true
            shift
            ;;
        -h|--help)
            usage
            ;;
        *)
            echo "Error: Unknown option '$1'" >&2
            echo "Use --help for usage information." >&2
            exit 1
            ;;
    esac
done

# 1. Determine if we are running inside an existing clone or bootstrapping a new folder
if [ -f "justfile" ] && grep -q "Freeside Workspace Master Orchestrator" "justfile"; then
    echo "=== Running from within an existing Freeside workspace ==="
    WORKSPACE_DIR="."
else
    echo "=== Bootstrapping new Freeside workspace ==="
    if [ ! -d "freeside" ]; then
        echo "--> Cloning workspace configuration into ./freeside..."
        git clone git@github.com:freeside-os/freeside.git
    else
        echo "--> Directory ./freeside already exists."
    fi
    WORKSPACE_DIR="freeside"
fi

cd "${WORKSPACE_DIR}"

# 2. Create build directory
echo "--> Creating build directory..."
mkdir -p build

# 3. Clone sub-repositories
REPOS=(
    "git@github.com:freeside-os/packages.git"
    "git@github.com:freeside-os/straylight.git"
    "git@github.com:freeside-os/docs.git"
    "git@github.com:freeside-os/wintermute.git"
    "git@github.com:freeside-os/.github.git"
    "git@github.com:freeside-os/installer.git"
    "git@github.com:freeside-os/fstools.git"
)

if [ "${INCLUDE_BOOTSTRAP}" = true ]; then
    REPOS+=("git@github.com:freeside-os/bootstrap.git")
fi

for repo in "${REPOS[@]}"; do
    dir_name=$(basename "${repo}" .git)
    if [ ! -d "${dir_name}" ]; then
        echo "--> Cloning ${dir_name}..."
        git clone "${repo}"
    else
        echo "--> ${dir_name} already exists. Skipping."
    fi
done

echo ""
echo "=== Workspace Setup Complete ==="
echo "Next steps:"
if [ "${WORKSPACE_DIR}" != "." ]; then
    echo "  cd ${WORKSPACE_DIR}"
fi
echo "  just status             - Check status of all repositories"
echo "  just straylight::build  - Compile the Straylight CLI"
echo "  just sys::build-sandbox - Build the Freeside sandbox packages"

