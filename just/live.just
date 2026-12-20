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
    sudo -E build/straylight pkg build --group live-image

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
    if [ -f build/meta/live-info.toml ]; then sudo chown "$(id -u):$(id -g)" build/meta/live-info.toml; fi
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
        -nic user,model=virtio-net-pci \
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
        -nic user,model=virtio-net-pci \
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

    UKI_BASENAME="$(basename "$EFI_FILE")"
    echo "=== [live] Updating build/disk.img ESP (::EFI/freeside/${UKI_BASENAME} & ::EFI/BOOT/BOOTX64.EFI) ==="
    MTOOLS_SKIP_CHECK=1 mmd -i build/disk.img@@1048576 ::EFI/freeside 2>/dev/null || true
    MTOOLS_SKIP_CHECK=1 mdel -i build/disk.img@@1048576 "::EFI/freeside/${UKI_BASENAME}" 2>/dev/null || true
    MTOOLS_SKIP_CHECK=1 mcopy -i build/disk.img@@1048576 "$EFI_FILE" "::EFI/freeside/${UKI_BASENAME}"
    MTOOLS_SKIP_CHECK=1 mdel -i build/disk.img@@1048576 ::EFI/BOOT/BOOTX64.EFI 2>/dev/null || true
    MTOOLS_SKIP_CHECK=1 mcopy -i build/disk.img@@1048576 "$EFI_FILE" ::EFI/BOOT/BOOTX64.EFI
    echo "=== [live] UKI update complete! ==="

# Inspect a disk image (GPT, FAT32 ESP, LUKS2 header, and decrypted Btrfs subvolumes) strictly read-only
inspect action="summary" path="/" subvol="@rootfs_gen0" passphrase="" image="build/disk.img":
    #!/usr/bin/env bash
    set -euo pipefail

    ACTION="{{action}}"
    REQ_PATH="{{path}}"
    SUBVOL="{{subvol}}"
    PASSPHRASE="{{passphrase}}"
    IMAGE="{{image}}"

    if [ ! -f "$IMAGE" ]; then
        echo "Error: Disk image not found: $IMAGE" >&2
        exit 1
    fi

    case "$REQ_PATH" in
        ..|../*|*/../*|*/..)
            echo "Error: Invalid path '$REQ_PATH' (path traversal '..' is not allowed)." >&2
            exit 1
            ;;
    esac

    PASS="$PASSPHRASE"
    if [ -z "$PASS" ]; then
        PASS="${LUKS_PASSPHRASE:-}"
    fi
    MAPPER_NAME="freeside_inspect_$$"
    LOOP_DEV=""
    LUKS_PART=""
    MNT_DIR=""
    LUKS_OPENED=0

    cleanup() {
        set +e
        if [ -n "$MNT_DIR" ] && mountpoint -q "$MNT_DIR" 2>/dev/null; then
            sudo -n umount "$MNT_DIR" >/dev/null 2>&1 || true
        fi
        if [ "$LUKS_OPENED" -eq 1 ]; then
            sudo -n cryptsetup close "$MAPPER_NAME" >/dev/null 2>&1 || true
        fi
        if [ -n "$LOOP_DEV" ]; then
            sudo -n losetup -d "$LOOP_DEV" >/dev/null 2>&1 || true
        fi
        if [ -n "$MNT_DIR" ] && [ -d "$MNT_DIR" ]; then
            rmdir "$MNT_DIR" >/dev/null 2>&1 || true
        fi
    }
    trap cleanup EXIT INT TERM

    get_esp_offset() {
        local start_sector
        start_sector="$(sfdisk -d "$IMAGE" 2>/dev/null | awk -F'start=|,' '/1[[:space:]]*:/ {gsub(/[[:space:]]/, "", $2); print $2; exit}' || true)"
        if [[ "$start_sector" =~ ^[0-9]+$ ]] && [ "$start_sector" -gt 0 ]; then
            echo $((start_sector * 512))
        else
            echo 1048576
        fi
    }

    require_sudo() {
        if ! sudo -n true 2>/dev/null; then
            echo "Error: Passwordless sudo (sudo -n) is required for LUKS2/Btrfs inspection." >&2
            echo "Note: Rootless actions 'esp-ls' and 'esp-cat' work without sudo." >&2
            echo "" >&2
            echo "To enable passwordless sudo for inspection, add a minimal /etc/sudoers.d/freeside-inspect:" >&2
            echo "  <user> ALL=(root) NOPASSWD: /usr/sbin/losetup, /usr/sbin/cryptsetup, /usr/bin/mount, /usr/bin/umount, /usr/bin/btrfs" >&2
            exit 1
        fi
    }

    attach_loop_and_find_luks() {
        LOOP_DEV="$(sudo -n losetup --read-only --partscan --find --show "$IMAGE")"
        if [ -b "${LOOP_DEV}p2" ] && sudo -n cryptsetup isLuks "${LOOP_DEV}p2" 2>/dev/null; then
            LUKS_PART="${LOOP_DEV}p2"
            return 0
        fi
        for part in "${LOOP_DEV}p"*; do
            if [ -b "$part" ] && sudo -n cryptsetup isLuks "$part" 2>/dev/null; then
                LUKS_PART="$part"
                return 0
            fi
        done
        echo "Error: No LUKS2 partition found on $IMAGE ($LOOP_DEV)." >&2
        return 1
    }

    open_luks_and_mount() {
        local luks_part="$1"
        local target_subvol="$2"
        if [ -z "$PASS" ]; then
            echo "Error: Passphrase required for '$ACTION'. Pass passphrase=... or set LUKS_PASSPHRASE." >&2
            exit 1
        fi
        printf '%s' "$PASS" | sudo -n cryptsetup open --readonly --key-file=- "$luks_part" "$MAPPER_NAME"
        LUKS_OPENED=1

        MNT_DIR="$(mktemp -d)"
        local mount_opts="ro,norecovery"
        if [ "$target_subvol" != "default" ] && [ -n "$target_subvol" ]; then
            mount_opts="ro,norecovery,subvol=${target_subvol}"
        fi

        if ! sudo -n mount -o "$mount_opts" "/dev/mapper/${MAPPER_NAME}" "$MNT_DIR" 2>/dev/null; then
            local fallback_opts="ro"
            if [ "$target_subvol" != "default" ] && [ -n "$target_subvol" ]; then
                fallback_opts="ro,subvol=${target_subvol}"
            fi
            sudo -n mount -o "$fallback_opts" "/dev/mapper/${MAPPER_NAME}" "$MNT_DIR"
        fi
    }

    case "$ACTION" in
        esp-ls)
            ESP_OFFSET="$(get_esp_offset)"
            MTOOLS_SKIP_CHECK=1 mdir -i "${IMAGE}@@${ESP_OFFSET}" "::${REQ_PATH#/}"
            ;;
        esp-cat)
            ESP_OFFSET="$(get_esp_offset)"
            TMP_OUT="$(MTOOLS_SKIP_CHECK=1 mtype -i "${IMAGE}@@${ESP_OFFSET}" "::${REQ_PATH#/}")"
            TOTAL_LINES="$(printf '%s\n' "$TMP_OUT" | wc -l)"
            printf '%s\n' "$TMP_OUT" | head -n 400
            if [ "$TOTAL_LINES" -gt 400 ]; then
                echo "... [truncated: showing 400 of ${TOTAL_LINES} lines]"
            fi
            ;;
        luks-dump)
            require_sudo
            attach_loop_and_find_luks
            sudo -n cryptsetup luksDump "$LUKS_PART"
            ;;
        summary)
            echo "=== [inspect] Partition Table ($IMAGE) ==="
            sfdisk -l "$IMAGE"
            echo ""
            echo "=== [inspect] FAT32 ESP Listing ==="
            ESP_OFFSET="$(get_esp_offset)"
            MTOOLS_SKIP_CHECK=1 mdir -i "${IMAGE}@@${ESP_OFFSET}" "::/EFI" 2>/dev/null \
                || MTOOLS_SKIP_CHECK=1 mdir -i "${IMAGE}@@${ESP_OFFSET}" "::/"
            echo ""
            if sudo -n true 2>/dev/null; then
                echo "=== [inspect] LUKS2 Header ==="
                attach_loop_and_find_luks
                sudo -n cryptsetup luksDump "$LUKS_PART"
                if [ -n "$PASS" ]; then
                    echo ""
                    echo "=== [inspect] Btrfs Subvolumes ==="
                    open_luks_and_mount "$LUKS_PART" "default"
                    sudo -n btrfs subvolume list "$MNT_DIR"
                    echo ""
                    echo "=== [inspect] Default Subvolume ==="
                    sudo -n btrfs subvolume get-default "$MNT_DIR"
                    echo ""
                    echo "=== [inspect] Key Root Metadata ==="
                    for meta in /etc/os-release /etc/fstab /etc/crypttab; do
                        for base in "$MNT_DIR" "${MNT_DIR}/@rootfs_gen0"; do
                            if [ -f "${base}${meta}" ]; then
                                echo "--- ${meta} ---"
                                head -n 50 "${base}${meta}"
                                break
                            fi
                        done
                    done
                else
                    echo ""
                    echo "=== [inspect] Btrfs Subvolumes (skipped: no passphrase / LUKS_PASSPHRASE) ==="
                fi
            else
                echo "=== [inspect] LUKS2 / Btrfs (skipped: passwordless sudo not available) ==="
            fi
            ;;
        ls)
            require_sudo
            attach_loop_and_find_luks
            open_luks_and_mount "$LUKS_PART" "$SUBVOL"
            TARGET="${MNT_DIR}/${REQ_PATH#/}"
            ls -la "$TARGET"
            ;;
        cat)
            require_sudo
            attach_loop_and_find_luks
            open_luks_and_mount "$LUKS_PART" "$SUBVOL"
            TARGET="${MNT_DIR}/${REQ_PATH#/}"
            if [ ! -f "$TARGET" ]; then
                echo "Error: File not found in subvol '$SUBVOL': $REQ_PATH" >&2
                exit 1
            fi
            TOTAL_LINES="$(wc -l < "$TARGET")"
            head -n 400 "$TARGET"
            if [ "$TOTAL_LINES" -gt 400 ]; then
                echo "... [truncated: showing 400 of ${TOTAL_LINES} lines]"
            fi
            ;;
        find)
            require_sudo
            attach_loop_and_find_luks
            open_luks_and_mount "$LUKS_PART" "$SUBVOL"
            TARGET="${MNT_DIR}/${REQ_PATH#/}"
            find "$TARGET" -maxdepth 4 | head -n 200
            ;;
        *)
            echo "Usage: just live::inspect action=<summary|esp-ls|esp-cat|luks-dump|ls|cat|find> [path=/] [subvol=@rootfs_gen0] [passphrase=...] [image=build/disk.img]" >&2
            exit 1
            ;;
    esac

# Clean live build artifacts and virtual disk image
clean:
    @echo "=== [live] Cleaning live build artifacts ==="
    @rm -rf build/freeside-live.iso
    @rm -rf build/disk.img
    @rm -f build/meta/live-info.toml
