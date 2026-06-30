#!/usr/bin/env bash
qemu-system-x86_64 \
    -enable-kvm -cpu host -m 2G \
    -bios /usr/share/ovmf/x64/OVMF.4m.fd \
    -cdrom build/freeside-live.iso \
    -nographic -serial mon:stdio
