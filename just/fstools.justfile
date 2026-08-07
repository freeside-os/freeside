# Freeside Developer and Builder Tools (fstools) Justfile module
import 'common.just'

set dotenv-load := false
set working-directory := ".."

# Compile the fstools host PEX zipapp and update the package spec manifest
build:
    @echo "=== [fstools] Syncing fstools Virtual Environment ==="
    cd fstools && uv sync --python 3 --reinstall-package freeside-fstools && uv pip install --reinstall-package freeside-fstools -e .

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
    @echo "New checksum: {{ sha256_file("packages/fstools/fstools") }}"
    sed -i -E 's/value = "[a-f0-9]{64}"/value = "{{ sha256_file("packages/fstools/fstools") }}"/g' packages/fstools/package.manifest
    @echo "=== [fstools] Removing stale package tarballs ==="
    rm -f build/packages/fstools-*.tar.gz
    @echo "=== [fstools] packages/fstools/package.manifest updated ==="


# Execute the local fstools binary with arbitrary parameters (e.g. just fstools run pkg list)
run *args:
    @{{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools {{ quote(args) }}
