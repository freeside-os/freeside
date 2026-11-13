# Freeside Live ISO Image & QEMU Orchestration
import 'common.just'

set dotenv-load := false
set working-directory := ".."

qemu_accel := if os() == "linux" { "-enable-kvm" } else if os() == "macos" { "-accel hvf" } else { "" }

# Backward-compatible alias forwarding to installer::build
build-installer:
    just installer::build

# Build the live CD ISO image using fstools
build:
    #!/usr/bin/env bash
    set -euo pipefail

    {{ ensure_artifact("build/straylight", "straylight::build") }}
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    {{ ensure_artifact("build/freeside-install", "installer::build") }}

    echo "=== [live] Building live-image group dependencies ==="
    sudo -E build/straylight build --group live-image

    echo "=== [live] Assembling Live ISO ==="
    sudo env \
        PEX_ROOT="/tmp/pex_build" \
        PEX_EMIT_WARNINGS=false \
        "$(pwd)/build/fstools" image build \
        --packages-dir "$(pwd)/packages" \
        --build-dir "$(pwd)/build" \
        --output "$(pwd)/build/freeside-live.iso" \
        --groups base --groups system

    sudo chown "$(id -u):$(id -g)" build/freeside-live.iso
    echo "=== [live] Live ISO ready at build/freeside-live.iso ==="

# Run the live CD ISO image inside QEMU, booting from USB thumbdrive
run:
    @{{ ensure_artifact("build/freeside-live.iso", "live::build") }}
    @{{ ensure_artifact("build/disk.img", "live::create-disk") }}
    @echo "=== [live] Starting QEMU VM (Live ISO) ==="
    @qemu-system-x86_64 \
        {{qemu_accel}} -M q35 -cpu host -m 2G \
        -bios /usr/share/ovmf/x64/OVMF.4m.fd \
        -device ahci,id=sata \
        -drive file=build/disk.img,id=primary_disk,format=raw,if=none \
        -device ide-hd,bus=sata.0,drive=primary_disk,bootindex=2 \
        -device qemu-xhci,id=xhci \
        -drive file=build/freeside-live.iso,id=usbkey,format=raw,if=none \
        -device usb-storage,bus=xhci.0,drive=usbkey,removable=on,bootindex=1 \
        -nographic -serial mon:stdio

# Boot the installed system (build/disk.img) inside QEMU directly (bypassing USB live media)
boot-system:
    @{{ ensure_artifact("build/disk.img", "live::create-disk") }}
    @echo "=== [live] Starting QEMU VM (Booting installed system on disk.img) ==="
    @qemu-system-x86_64 \
        {{qemu_accel}} -M q35 -cpu host -m 2G \
        -bios /usr/share/ovmf/x64/OVMF.4m.fd \
        -device ahci,id=sata \
        -drive file=build/disk.img,id=primary_disk,format=raw,if=none \
        -device ide-hd,bus=sata.0,drive=primary_disk,bootindex=1 \
        -nographic -serial mon:stdio

alias boot := boot-system

# Create a sparse virtual disk image for VM installations
create-disk:
    @echo "=== [live] Creating virtual disk image ==="
    @qemu-img create -f raw build/disk.img 10G

# Update the UKI (Unified Kernel Image) inside build/disk.img's EFI system partition
update-uki:
    #!/usr/bin/env bash
    set -euo pipefail
    
    if [ ! -f build/disk.img ]; then
        echo "Error: build/disk.img does not exist." >&2
        exit 1
    fi

    LATEST_UKI_TARBALL="$(ls -t build/packages/linux-uki-*.tar.gz 2>/dev/null | head -1 || true)"
    if [ -z "$LATEST_UKI_TARBALL" ]; then
        echo "Error: No linux-uki package tarball found in build/packages/." >&2
        exit 1
    fi

    echo "=== [live] Extracting UKI from ${LATEST_UKI_TARBALL} ==="
    TMPDIR="$(mktemp -d)"
    trap 'rm -rf "$TMPDIR"' EXIT

    tar -xzf "$LATEST_UKI_TARBALL" -C "$TMPDIR" --wildcards "*/usr/lib/kernel/*.efi"
    EFI_FILE="$(find "$TMPDIR" -name "*.efi" | head -1)"

    if [ -z "$EFI_FILE" ]; then
        echo "Error: No .efi file found in ${LATEST_UKI_TARBALL}" >&2
        exit 1
    fi

    echo "=== [live] Updating build/disk.img ESP (::EFI/Linux/freeside.efi) ==="
    MTOOLS_SKIP_CHECK=1 mdel -i build/disk.img@@1048576 ::EFI/Linux/freeside.efi 2>/dev/null || true
    MTOOLS_SKIP_CHECK=1 mcopy -i build/disk.img@@1048576 "$EFI_FILE" ::EFI/Linux/freeside.efi
    echo "=== [live] UKI update complete! ==="

# Clean live build artifacts and virtual disk image
clean:
    @echo "=== [live] Cleaning live build artifacts ==="
    @rm -rf build/freeside-live.iso
    @rm -rf build/disk.img
