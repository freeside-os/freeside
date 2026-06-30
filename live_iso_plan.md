# Implementation Plan: Freeside Bootable Live ISO Image

This document details the step-by-step architecture and implementation plan for building a bootable live UEFI ISO image for Freeside OS using Straylight.

---

## 1. Group Configurations & Manifest Support

We will introduce one new group: `live-image`.

### A. Update Group Validation in Straylight
To prevent manifest validation errors when parsing the new group, we must add it to `VALID_GROUPS` in [packages/fspack.py](file:///home/dq/Code/freeside/packages/fspack.py#L23-L31):
```python
VALID_GROUPS = {
    "base", 
    "builder", 
    "system", 
    "linux",
    "server", 
    "desktop", 
    "extra",
    "live-image"
}
```

### B. Allocate Packages to Groups
*   **`dosfstools`**: Group `base` (since `mkfs.vfat` / `fsck.vfat` are target runtime dependencies for partitioning and formatting ESPs during installation).
*   **`mtools`**: Group `live-image` (utility for copying bootloader into the loopback FAT image during build).
*   **`xorriso`**: Group `live-image` (utility to compile ISO 9660 filesystem during build).
*   **`live-image`**: Group `live-image` (the meta-package that outputs `freeside-live.iso`).

---

## 2. Sandbox Integration (Dynamic Dependency Injection)

Because `mtools` and `xorriso` are part of the `live-image` group and listed as explicit build dependencies of the `live-image` package, Straylight will:
1.  Compile `mtools` and `xorriso` first.
2.  Dynamically extract their package tarballs directly into the active sandbox filesystem (populating `/usr/bin` and `/usr/lib` inside the sandbox) prior to running the `live-image` build target.

Note that because `dosfstools` belongs to the `base` group (runtime target), the builder sandbox must be rebuilt once:
```bash
just build-sandbox
```
to ensure `dosfstools` is compiled and its files (like `mkfs.vfat`) are layered into the sandbox root filesystem.

---

## 3. The `live-image` Package Architecture

We will create a new package `packages/live-image/` containing:
1.  `package.manifest`
2.  `package.justfile`

The entire staging, layout assembly, and ISO packaging logic will live directly in `package.justfile` as a sequential, easy-to-read bash script.

### A. Manifest (`packages/live-image/package.manifest`)
```toml
[package]
name = "live-image"
version = "1.0.0"
group = "live-image"
description = "Freeside OS Live Bootable ISO Image"

[build]
dependencies = ["linux-kernel", "base-initramfs", "mtools", "xorriso"]
```

### B. Build Script (`packages/live-image/package.justfile`)
```just
# Freeside OS Live ISO Image Assembly
set dotenv-load := false

build:
    #!/usr/bin/env bash
    set -euo pipefail

    STAGING="/tmp/iso_staging"
    rm -rf "$STAGING"
    mkdir -p "$STAGING/EFI/boot" "$STAGING/EFI/BOOT" "$STAGING/loader/entries"

    # 1. Copy Kernel and Initramfs (from sandbox filesystem)
    KERNEL_PATH=$(ls /boot/vmlinuz-* | head -n1)
    INITRD_PATH="/usr/lib/freeside/initramfs-base.cpio.gz"

    cp "$KERNEL_PATH" "$STAGING/vmlinuz"
    cp "$INITRD_PATH" "$STAGING/initramfs.cpio.gz"

    # 2. Write systemd-boot Loader Configurations
    echo "default live" > "$STAGING/loader/loader.conf"
    echo "timeout 3" >> "$STAGING/loader/loader.conf"

    {
        echo "title   Freeside OS Live Installer"
        echo "linux   /vmlinuz"
        echo "initrd  /initramfs.cpio.gz"
        echo "options console=ttyS0 quiet"
    } > "$STAGING/loader/entries/live.conf"

    # 3. Assemble the UEFI FAT boot image (efiboot.img)
    BOOTLOADER="/usr/lib/systemd/boot/efi/systemd-bootx64.efi"
    EFIBOOT="$STAGING/EFI/boot/efiboot.img"

    # Create an empty 4MB FAT image file
    dd if=/dev/zero of="$EFIBOOT" bs=1M count=4
    mkfs.vfat -F 12 -n "FSEFIBOOT" "$EFIBOOT"

    # Populate the FAT image using mtools (requires zero loopback mounts)
    mmd -i "$EFIBOOT" ::/EFI
    mmd -i "$EFIBOOT" ::/EFI/BOOT
    mcopy -i "$EFIBOOT" "$BOOTLOADER" ::/EFI/BOOT/BOOTX64.EFI

    # 4. Copy bootloader directly to staging for standard UEFI directory loading
    cp "$BOOTLOADER" "$STAGING/EFI/BOOT/BOOTX64.EFI"

    # 5. Compile the final ISO with UEFI boot parameters using xorriso
    xorrisofs \
        -as mkisofs \
        -R -J -joliet-long \
        -volid "FREESIDE_LIVE" \
        -eltorito-alt-boot \
        -e EFI/boot/efiboot.img \
        -no-emul-boot \
        -isohybrid-gpt-basdat \
        -output "$DESTDIR/freeside-live.iso" \
        "$STAGING"

    # Cleanup temporary staging directories
    rm -rf "$STAGING"

package:
    # Straylight expects a package target. Since build generates the .iso directly in DESTDIR, 
    # the package target can be a placeholder.
    echo "Live ISO generated successfully."
```

---

## 4. Execution Workflow

When a build is initiated, Straylight will execute in the following sequence:

1.  **Build package group**:
    ```bash
    just build-package-group live-image
    ```
2.  **Topological dependency sorting**: Straylight compiles and stages `linux-kernel`, `base-initramfs`, `mtools`, and `xorriso` first.
3.  **Execute build**: Straylight launches the sandbox, extracts the compiled dependencies directly into it, and executes the `live-image` assembly.
4.  **Boot simulation**:
    ```bash
    qemu-system-x86_64 \
        -enable-kvm -cpu host -m 2G \
        -bios /usr/share/ovmf/x64/OVMF.4m.fd \
        -cdrom build/packages/live-image/freeside-live.iso \
        -nographic -serial mon:stdio
    ```
