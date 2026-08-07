# Straylight Package Manager compiler targets
set dotenv-load := false
set working-directory := ".."

export RUSTFLAGS := "-L " + justfile_directory() + "/straylight/lib"

# Build the straylight package manager CLI
build:
    @echo "=== [Root Coordinator] Building Straylight CLI ==="
    cargo test --manifest-path straylight/Cargo.toml -- --test-threads=1
    cargo build --manifest-path straylight/Cargo.toml --release
    mkdir -p build
    sudo chown "$(id -u):$(id -g)" build
    rm -f build/straylight
    cp straylight/target/release/straylight build/straylight
    @echo "=== Build Completed! Binary ready at build/straylight ==="

# Run the straylight package manager tests
test:
    @echo "=== [Straylight] Running Straylight CLI Tests ==="
    cargo test --manifest-path straylight/Cargo.toml -- --test-threads=1

# Clean straylight build artifacts and target files
clean:
    @echo "=== [Straylight] Purging Cargo target and build cache ==="
    rm -rf straylight/target
    rm -rf .straylight
    rm -rf build/straylight
