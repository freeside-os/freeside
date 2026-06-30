"""Environment safety guards for the Freeside installer.

Prevents accidental execution of destructive operations outside
the correct runtime environment:

- Stage 1 (Live ISO): root must be mounted from squashfs/tmpfs.
- Stage 2 (--finish-install): root must be on Btrfs with @usr_gen0 subvolume.

Set FREESIDE_INSTALLER_UNSAFE=1 to bypass guards (for QEMU testing).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


class InstallerEnvironmentError(SystemExit):
    """Raised when the installer is invoked in the wrong environment."""

    def __init__(self, message: str) -> None:
        super().__init__(f"Environment guard failed: {message}")


def _root_fstype() -> str:
    """Read the filesystem type of / from /proc/mounts."""
    try:
        for line in Path("/proc/mounts").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "/":
                return parts[2]
    except OSError:
        pass
    return "unknown"


def _cmdline_contains(token: str) -> bool:
    """Check if /proc/cmdline contains a specific boot parameter."""
    try:
        return token in Path("/proc/cmdline").read_text()
    except OSError:
        return False


def _is_bypass_enabled() -> bool:
    """Check if the safety bypass environment variable is set."""
    return os.environ.get("FREESIDE_INSTALLER_UNSAFE", "") == "1"


def assert_live_environment() -> None:
    """Abort Stage 1 unless running from a Freeside Live ISO.

    Detection: root (/) is mounted from squashfs or tmpfs, OR
    /proc/cmdline contains 'freeside.live'. Bypassable with
    FREESIDE_INSTALLER_UNSAFE=1 for QEMU testing.
    """
    if _is_bypass_enabled():
        return

    fstype = _root_fstype()
    if fstype in ("squashfs", "tmpfs"):
        return
    if _cmdline_contains("freeside.live"):
        return

    raise InstallerEnvironmentError(
        "Stage 1 must run from a Freeside Live ISO "
        f"(root fstype is '{fstype}', expected squashfs or tmpfs). "
        "Set FREESIDE_INSTALLER_UNSAFE=1 to bypass."
    )


def assert_installed_environment() -> None:
    """Abort Stage 2 (--finish-install) unless on a real Freeside installation.

    Detection: root is on Btrfs and the @usr_gen0 subvolume exists.
    Must NOT be a live ISO environment.
    """
    if _is_bypass_enabled():
        return

    fstype = _root_fstype()

    # Must NOT be a live environment
    if fstype in ("squashfs", "tmpfs"):
        raise InstallerEnvironmentError(
            "Stage 2 (--finish-install) cannot run from a Live ISO. "
            "Boot into the installed system first."
        )

    # Must be on Btrfs
    if fstype != "btrfs":
        raise InstallerEnvironmentError(
            f"Stage 2 requires a Btrfs root filesystem (found '{fstype}'). "
            "Set FREESIDE_INSTALLER_UNSAFE=1 to bypass."
        )

    # Verify @usr_gen0 subvolume exists
    try:
        result = subprocess.run(
            ["btrfs", "subvolume", "list", "/"],
            capture_output=True,
            text=True,
            check=False,
        )
        if "@usr_gen0" not in result.stdout:
            raise InstallerEnvironmentError(
                "Stage 2 requires the @usr_gen0 Btrfs subvolume. "
                "This does not appear to be a Freeside installation."
            )
    except FileNotFoundError:
        raise InstallerEnvironmentError(
            "btrfs command not found. Cannot verify installation environment."
        )
