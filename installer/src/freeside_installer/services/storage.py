"""Storage service: LUKS2 encryption and ESP partition management.

StorageService encapsulates all disk-level cryptographic and partition
formatting operations. It tracks active LUKS mappers internally so
cleanup is self-contained.
"""

from __future__ import annotations

import logging

from freeside_installer.services.runner import CommandRunner

logger = logging.getLogger(__name__)


class StorageService:
    """Manages LUKS2 encryption and ESP formatting.

    Tracks active LUKS mapper names internally. Call close_all() in a
    finally block to guarantee cleanup even on partial failures.

    Usage:
        storage = StorageService(runner)
        storage.format_esp("/dev/nvme0n1p1")
        storage.luks_format("/dev/nvme0n1p2", passphrase="...")
        storage.luks_open("/dev/nvme0n1p2", "freeside_crypt", passphrase="...")
        # ... do work ...
        storage.close_all()
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner
        self._active_mappers: list[str] = []

    @property
    def active_mappers(self) -> list[str]:
        """Currently open LUKS mapper names."""
        return list(self._active_mappers)

    def format_esp(self, device: str) -> None:
        """Format a partition as FAT32 for the EFI System Partition."""
        logger.info("Formatting ESP: %s", device)
        self._runner.run(["mkfs.vfat", "-F32", device], sudo=True)

    def luks_format(self, device: str, passphrase: str) -> None:
        """Initialize LUKS2 encryption with argon2id on a partition."""
        logger.info("Formatting LUKS2 container: %s", device)
        self._runner.run(
            [
                "cryptsetup", "luksFormat",
                "--type", "luks2",
                "--pbkdf", "argon2id",
                "--batch-mode",
                device,
            ],
            sudo=True,
            stdin_data=passphrase,
        )

    def luks_open(self, device: str, mapper_name: str, passphrase: str) -> None:
        """Open a LUKS container and track the mapper name for cleanup."""
        logger.info("Opening LUKS container %s → /dev/mapper/%s", device, mapper_name)
        self._runner.run(
            ["cryptsetup", "open", device, mapper_name],
            sudo=True,
            stdin_data=passphrase,
        )
        self._active_mappers.append(mapper_name)

    def luks_close(self, mapper_name: str) -> None:
        """Close a specific LUKS mapper and remove it from tracking."""
        logger.info("Closing LUKS mapper: %s", mapper_name)
        self._runner.run(["cryptsetup", "close", mapper_name], sudo=True)
        if mapper_name in self._active_mappers:
            self._active_mappers.remove(mapper_name)

    def close_all(self) -> None:
        """Close all active LUKS mappers. Safe to call multiple times."""
        for mapper in reversed(list(self._active_mappers)):
            try:
                self.luks_close(mapper)
            except Exception:
                logger.warning("Failed to close LUKS mapper: %s", mapper)
