"""Bootloader service: systemd-boot, UKI deployment, and TPM2 enrollment.

BootloaderService handles installing the bootloader to the ESP,
deploying the Unified Kernel Image, and optionally enrolling
TPM2 hardware keys for automatic LUKS unsealing.
"""

from __future__ import annotations

import logging
from pathlib import Path

from freeside_installer.services.runner import CommandRunner

logger = logging.getLogger(__name__)


class BootloaderService:
    """Manages systemd-boot installation, UKI deployment, and TPM2 enrollment.

    Usage:
        boot = BootloaderService(runner)
        boot.install_systemd_boot(target_root)
        boot.deploy_uki(target_root)
        boot.enroll_tpm2("/dev/nvme0n1p2")
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def install_systemd_boot(self, target_root: Path) -> None:
        """Install systemd-boot to the target's ESP."""
        logger.info("Installing systemd-boot to %s/boot", target_root)
        self._runner.run(
            ["bootctl", f"--path={target_root}/boot", "install"],
            sudo=True,
        )

    def deploy_uki(self, target_root: Path) -> None:
        """Copy the UKI from the extracted tree to the ESP boot path."""
        src = target_root / "usr" / "lib" / "kernel" / "uki.efi"
        dest_dir = target_root / "boot" / "EFI" / "Linux"
        dest = dest_dir / "freeside-atomic.efi"
        logger.info("Deploying UKI: %s → %s", src, dest)
        self._runner.run(["mkdir", "-p", str(dest_dir)], sudo=True)
        self._runner.run(["cp", str(src), str(dest)], sudo=True)

    def enroll_tpm2(self, device: str) -> None:
        """Enroll TPM2 hardware keys for automatic LUKS2 unsealing."""
        logger.info("Enrolling TPM2 on %s", device)
        self._runner.run(
            [
                "systemd-cryptenroll",
                "--tpm2-device=auto",
                "--tpm2-pcrs=0+7",
                device,
            ],
            sudo=True,
        )
