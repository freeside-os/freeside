#!/usr/bin/env bash
# setup.sh — Bootstraps the Freeside OS development workspace
set -euo pipefail

# 1. Determine if we are running inside an existing clone or bootstrapping a new folder
if [ -f "freeside.toml" ] && [ -x "fsdev" ]; then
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

# 2. Delegate repository cloning to fsdev (driven by freeside.toml)
./fsdev setup "$@"

echo ""
echo "=== Workspace Setup Complete ==="
if [ "${WORKSPACE_DIR}" != "." ]; then
    echo "  cd ${WORKSPACE_DIR}"
fi
echo "  ./fsdev status          - Check freshness of host tools, packages, sandbox, and Live ISO"
echo "  ./fsdev plan live       - Preview minimal DAG rebuild plan for the Live ISO"
echo "  ./fsdev live run        - Build stale artifacts and boot QEMU"
