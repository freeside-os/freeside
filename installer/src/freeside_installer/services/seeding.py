"""Seeding service: offline system archive extraction.

SeedingService handles extracting the base system archives from the
Live ISO media into the target root, and creating UsrMerge symlinks.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from freeside_installer.services.runner import CommandRunner

logger = logging.getLogger(__name__)

# Paths to system archives on the Live ISO media
ISO_IMAGES_ROOT = Path("/usr/lib/freeside/images")
BASE_ARCHIVE = ISO_IMAGES_ROOT / "freeside-base-v1.tar.zst"
SYSTEM_ARCHIVE = ISO_IMAGES_ROOT / "freeside-system-v1.tar.zst"


class SeedingService:
    """Extracts offline system archives into the target root.

    Validates archive existence before attempting extraction.
    Creates the UsrMerge symlink topology after extraction.

    Usage:
        seeding = SeedingService(runner)
        seeding.validate_archives()
        seeding.extract_system_archives(target_root)
        seeding.create_usrmerge_symlinks(target_root)
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def validate_archives(self) -> None:
        """Verify that required system archives exist on the Live ISO."""
        for archive in (BASE_ARCHIVE, SYSTEM_ARCHIVE):
            if not archive.exists():
                raise FileNotFoundError(
                    f"Required system archive not found: {archive}\n"
                    "Is the installer running from the Freeside Live ISO?"
                )
        logger.info("System archives validated: %s, %s", BASE_ARCHIVE, SYSTEM_ARCHIVE)

    def extract_system_archives(self, target_root: Path) -> None:
        """Extract base and system archives into the target root."""
        for archive in (BASE_ARCHIVE, SYSTEM_ARCHIVE):
            logger.info("Extracting %s → %s", archive.name, target_root)
            self._runner.run(
                ["tar", "--zstd", "-xf", str(archive), "-C", str(target_root)],
                sudo=True,
            )

    def create_usrmerge_symlinks(self, target_root: Path) -> None:
        """Create UsrMerge symlinks (bin→usr/bin, sbin→usr/sbin, lib→usr/lib).

        Uses relative symlink targets so they resolve correctly inside a chroot.
        This is a pure Python operation — no subprocess.
        """
        links = {
            "bin": "usr/bin",
            "sbin": "usr/sbin",
            "lib": "usr/lib",
        }
        for link_name, target in links.items():
            link_path = target_root / link_name
            if link_path.exists() or link_path.is_symlink():
                logger.debug("Symlink already exists, skipping: %s", link_path)
                continue
            logger.info("Creating UsrMerge symlink: %s → %s", link_path, target)
            os.symlink(target, link_path)
