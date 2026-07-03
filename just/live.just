# Freeside Live ISO Image
set dotenv-load := false
set working-directory := ".."

# Build the live CD ISO image using fsimage.py
build:
    #!/usr/bin/env bash
    set -euo pipefail

    echo "=== [Root Coordinator] Building live-image group dependencies ==="
    STRAYLIGHT_PACKAGES_ROOT="$(pwd)/packages" \
    STRAYLIGHT_BUILDER_ROOT="$(pwd)/build" \
    STRAYLIGHT_BUILDER_OUTPUT_ROOT="$(pwd)/build/packages" \
    sudo -E build/straylight build --group live-image

    echo "=== [Root Coordinator] Assembling Live ISO ==="
    sudo -E python3 packages/fsimage.py \
        --packages-dir "$(pwd)/packages" \
        --build-dir "$(pwd)/build" \
        --output "$(pwd)/build/freeside-live.iso" \
        --groups base system

    sudo chown "$(id -u):$(id -g)" build/freeside-live.iso

# Run the live CD ISO image inside QEMU
run:
    qemu-system-x86_64 \
        -enable-kvm -cpu host -m 2G \
        -bios /usr/share/ovmf/x64/OVMF.4m.fd \
        -device ahci,id=sata \
        -drive file=build/freeside-live.iso,id=livecd,format=raw,if=none \
        -device ide-hd,bus=sata.0,drive=livecd \
        -nographic -serial mon:stdio
