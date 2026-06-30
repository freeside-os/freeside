"""Provisioning service: offline system configuration via systemd primitives.

ProvisioningService handles baking identity, locale, and user accounts
directly into the target root filesystem using systemd-firstboot and
useradd, ensuring a clean first boot with no transitional scripts.
"""

from __future__ import annotations

import logging
from pathlib import Path

from freeside_installer.services.runner import CommandRunner

logger = logging.getLogger(__name__)


class ProvisioningService:
    """Provisions system identity, locale, and user accounts offline.

    Uses systemd-firstboot for locale/timezone/hostname and useradd
    for admin account creation, both targeting the mounted root.

    Usage:
        prov = ProvisioningService(runner)
        prov.run_firstboot(target_root, locale="en_US.UTF-8", ...)
        prov.create_user(target_root, username="case", ...)
        prov.stage_installation_plan(target_root, plan_path)
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def run_firstboot(
        self,
        target_root: Path,
        *,
        locale: str,
        timezone: str,
        hostname: str,
        keymap: str,
    ) -> None:
        """Invoke systemd-firstboot to configure locale, timezone, hostname, keymap."""
        logger.info("Running systemd-firstboot for %s", hostname)
        self._runner.run(
            [
                "systemd-firstboot",
                f"--root={target_root}",
                f"--locale={locale}",
                f"--timezone={timezone}",
                f"--hostname={hostname}",
                f"--keymap={keymap}",
            ],
            sudo=True,
        )

    def create_user(
        self,
        target_root: Path,
        *,
        username: str,
        password_hash: str,
        home_dir: str,
        shell: str,
    ) -> None:
        """Create an admin user account offline via useradd --root."""
        logger.info("Creating user account: %s", username)
        self._runner.run(
            [
                "useradd",
                "--root", str(target_root),
                "--create-home",
                "--home-dir", home_dir,
                "--shell", shell,
                "--groups", "wheel,video,audio,render",
                "--password", password_hash,
                username,
            ],
            sudo=True,
        )

    def stage_installation_plan(self, target_root: Path, plan_path: Path) -> None:
        """Copy the installation plan TOML to the target's /var/lib/freeside/."""
        dest_dir = target_root / "var" / "lib" / "freeside"
        dest_file = dest_dir / "installation-plan.toml"
        logger.info("Staging installation plan → %s", dest_file)
        self._runner.run(["mkdir", "-p", str(dest_dir)], sudo=True)
        self._runner.run(["cp", str(plan_path), str(dest_file)], sudo=True)
