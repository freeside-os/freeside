# Freeside Developer and Builder Tools (fstools) Justfile module
set dotenv-load := false
set working-directory := ".."

# Compile the fstools host PEX zipapp and update the package spec manifest
build:
    @echo "=== [fstools] Syncing fstools Virtual Environment ==="
    cd fstools && uv sync --python 3
    @echo "=== [fstools] Building fstools Python ZipApp ==="
    mkdir -p build
    sudo chown "$(id -u):$(id -g)" build 2>/dev/null || true
    uvx pex \
        --venv-repository fstools/.venv \
        -c fstools \
        freeside-fstools \
        --python-shebang "/usr/bin/env python3" \
        -o build/fstools
    @echo "=== [fstools] Copying fstools to package directory ==="
    cp build/fstools packages/fstools/fstools
    @echo "=== [fstools] Updating packages/fstools/package.manifest ==="
    @CHECKSUM=$(sha256sum packages/fstools/fstools | awk '{print $1}'); \
    echo "New checksum: $CHECKSUM"; \
    sed -i -E "s/value = \"[a-f0-9]{64}\"/value = \"$CHECKSUM\"/g" packages/fstools/package.manifest
    @echo "=== [fstools] packages/fstools/package.manifest updated ==="

# Execute the local fstools binary with arbitrary parameters (e.g. just fstools run pkg list)
run *args:
    @if [ ! -f build/fstools ]; then just fstools::build; fi
    build/fstools {{args}}
