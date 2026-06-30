# QEMU Integration Testing

This directory contains the automated QEMU integration test harness for the Freeside installer.

## Files

- `test_plan.toml` — Predefined installation plan used by the QEMU test harness.
- `qemu_test.sh` — Shell script that boots a Live ISO in QEMU, runs the installer with the test plan, and validates the result.

## Running

```bash
# Requires: qemu-system-x86_64, OVMF firmware, a Freeside Live ISO
./tests/integration/qemu_test.sh --iso /path/to/freeside-live.iso
```

The test creates a temporary qcow2 virtual disk, runs the installer with `FREESIDE_INSTALLER_UNSAFE=1` to bypass the Live ISO guard, and validates the resulting disk layout.
