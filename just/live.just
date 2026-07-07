# Freeside Live ISO Image
set dotenv-load := false
set working-directory := ".."

# Build the installer executable zipapp using pex
build-installer:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "=== [Live] Syncing Installer Virtual Environment ==="
    python_version=$(python3 -c "import tomllib, re; req = tomllib.load(open('installer/pyproject.toml', 'rb'))['project']['requires-python']; m = re.search(r'\d+\.\d+', req); print(m.group(0) if m else '3')")
    (cd installer && uv sync --python "${python_version}")
    echo "=== [Live] Building Installer Python ZipApp ==="
    mkdir -p build
    sudo chown "$(id -u):$(id -g)" build 2>/dev/null || true
    uvx pex \
        --venv-repository installer/.venv \
        -c freeside-install \
        freeside-installer \
        --python-shebang "/usr/bin/env python${python_version}" \
        -o build/freeside-install
    echo "=== Build Completed! ZipApp ready at build/freeside-install ==="

# Build the live CD ISO image using fsimage.py
build: build-installer
    #!/usr/bin/env bash
    set -euo pipefail

    echo "=== [Root Coordinator] Building fstools ==="
    just fstools::build

    echo "=== [Root Coordinator] Building live-image group dependencies ==="
    FSTOOLS_PATH="$(pwd)/build/fstools" \
    STRAYLIGHT_FSTOOLS_PATH="$(pwd)/build/fstools" \
    STRAYLIGHT_PACKAGES_ROOT="$(pwd)/packages" \
    STRAYLIGHT_BUILDER_ROOT="$(pwd)/build" \
    STRAYLIGHT_BUILDER_OUTPUT_ROOT="$(pwd)/build/packages" \
    sudo -E build/straylight build --group live-image

    echo "=== [Root Coordinator] Assembling Live ISO ==="
    FSTOOLS_PACKAGES_DIR="$(pwd)/packages" \
    FSTOOLS_BUILD_DIR="$(pwd)/build" \
    FSTOOLS_OUTPUT_DIR="$(pwd)/build/packages" \
    sudo -E build/fstools image build \
        --packages-dir "$(pwd)/packages" \
        --build-dir "$(pwd)/build" \
        --output "$(pwd)/build/freeside-live.iso" \
        --groups base --groups system

    sudo chown "$(id -u):$(id -g)" build/freeside-live.iso

# Run the live CD ISO image inside QEMU, booting from USB thumbdrive
run:
    @echo "=== [Live] Starting QEMU VM ==="
    @qemu-system-x86_64 \
        -enable-kvm -cpu host -m 2G \
        -bios /usr/share/ovmf/x64/OVMF.4m.fd \
        -device ahci,id=sata \
        -drive file=build/disk.img,id=primary_disk,format=raw,if=none \
        -device ide-hd,bus=sata.0,drive=primary_disk,bootindex=2 \
        -device qemu-xhci,id=xhci \
        -drive file=build/freeside-live.iso,id=usbkey,format=raw,if=none \
        -device usb-storage,bus=xhci.0,drive=usbkey,removable=on,bootindex=1 \
        -nographic -serial mon:stdio

create-disk:
    @echo "=== [Live] Creating virtual disk image ==="
    @qemu-img create -f raw build/disk.img 10G
