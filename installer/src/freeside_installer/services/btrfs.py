"""Btrfs service: filesystem pool, subvolume, and mount management.

BtrfsService encapsulates Btrfs formatting, subvolume creation, and
mount operations. It tracks active mount points internally so
unmount_all() can clean up reliably.
"""

from __future__ import annotations

import logging
from pathlib import Path

from freeside_installer.services.runner import CommandRunner

logger = logging.getLogger(__name__)


class BtrfsService:
    """Manages Btrfs pool creation, subvolumes, and mount state.

    Tracks active mount points internally. Call unmount_all() in a
    finally block to guarantee cleanup on partial failures.

    Usage:
        btrfs = BtrfsService(runner)
        btrfs.format_pool("/dev/mapper/freeside_crypt", label="freeside_system")
        btrfs.mount_pool("/dev/mapper/freeside_crypt", Path("/mnt/freeside-install"))
        btrfs.create_subvolumes(Path("/mnt/freeside-install"), create_home=True)
        btrfs.mount_target_layout("/dev/mapper/freeside_crypt", Path("/mnt/freeside-target"), create_home=True)
        # ... do work ...
        btrfs.unmount_all()
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner
        self._active_mounts: list[Path] = []

    @property
    def active_mounts(self) -> list[Path]:
        """Currently active mount points (LIFO order for safe unmounting)."""
        return list(self._active_mounts)

    def format_pool(self, device: str, *, label: str = "freeside_system") -> None:
        """Format a block device as a Btrfs filesystem."""
        logger.info("Formatting Btrfs pool on %s (label=%s)", device, label)
        self._runner.run(["mkfs.btrfs", "-L", label, device], sudo=True)

    def mount_pool(self, device: str, mountpoint: Path) -> None:
        """Mount a Btrfs pool with zstd compression for subvolume creation."""
        logger.info("Mounting Btrfs pool %s → %s", device, mountpoint)
        self._runner.run(["mkdir", "-p", str(mountpoint)], sudo=True)
        self._runner.run(
            ["mount", "-o", "compress=zstd:3", device, str(mountpoint)],
            sudo=True,
        )
        self._active_mounts.append(mountpoint)

    def create_subvolumes(self, mountpoint: Path, *, create_home: bool = False) -> None:
        """Create the Freeside subvolume topology (@usr_gen0, @var, optionally @home)."""
        logger.info("Creating Btrfs subvolumes under %s", mountpoint)
        for subvol in ["@usr_gen0", "@var"]:
            self._runner.run(
                ["btrfs", "subvolume", "create", str(mountpoint / subvol)],
                sudo=True,
            )
        if create_home:
            self._runner.run(
                ["btrfs", "subvolume", "create", str(mountpoint / "@home")],
                sudo=True,
            )

    def mount_target_layout(
        self, device: str, target_root: Path, *, create_home: bool = False
    ) -> None:
        """Mount subvolumes to their target directory structure.

        Mounts @usr_gen0 at target_root, @var at target_root/var,
        and optionally @home at target_root/home.
        """
        logger.info("Mounting target layout at %s", target_root)
        self._runner.run(["mkdir", "-p", str(target_root)], sudo=True)

        # Mount root subvolume
        self._runner.run(
            ["mount", "-o", "subvol=@usr_gen0,compress=zstd:3", device, str(target_root)],
            sudo=True,
        )
        self._active_mounts.append(target_root)

        # Mount @var
        var_dir = target_root / "var"
        self._runner.run(["mkdir", "-p", str(var_dir)], sudo=True)
        self._runner.run(
            ["mount", "-o", "subvol=@var,compress=zstd:3", device, str(var_dir)],
            sudo=True,
        )
        self._active_mounts.append(var_dir)

        # Mount @home if present
        if create_home:
            home_dir = target_root / "home"
            self._runner.run(["mkdir", "-p", str(home_dir)], sudo=True)
            self._runner.run(
                ["mount", "-o", "subvol=@home,compress=zstd:3", device, str(home_dir)],
                sudo=True,
            )
            self._active_mounts.append(home_dir)

    def unmount_all(self) -> None:
        """Unmount all active mounts in reverse order. Safe to call multiple times."""
        for mount in reversed(list(self._active_mounts)):
            try:
                self._runner.run(["umount", str(mount)], sudo=True, check=False)
            except Exception:
                logger.warning("Failed to unmount: %s", mount)
        self._active_mounts.clear()
