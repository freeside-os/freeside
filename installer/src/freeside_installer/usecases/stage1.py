"""Stage 1 use case: Offline hardware provisioning from Live ISO.

This use case function coordinates all services to execute the complete
Stage 1 installation pipeline. It wires services together, runs them
in sequence, and ensures cleanup on failure.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from freeside_installer.guards import assert_live_environment
from freeside_installer.models import InstallationPlan
from freeside_installer.plan_io import write_plan
from freeside_installer.services.bootloader import BootloaderService
from freeside_installer.services.btrfs import BtrfsService
from freeside_installer.services.provisioning import ProvisioningService
from freeside_installer.services.runner import CommandRunner
from freeside_installer.services.seeding import SeedingService
from freeside_installer.services.storage import StorageService

logger = logging.getLogger(__name__)

# Staging paths used during installation
STAGING_POOL_MOUNT = Path("/mnt/freeside-install")
TARGET_ROOT = Path("/mnt/freeside-target")
MAPPER_NAME = "freeside_crypt"


def execute_stage1(
    plan: InstallationPlan,
    *,
    passphrase: str = "",
    dry_run: bool = False,
) -> None:
    """Execute the complete Stage 1 offline provisioning pipeline.

    Coordinates all services in sequence:
      1. Environment guard check (must be on Live ISO)
      2. StorageService: ESP formatting, LUKS2 encryption
      3. BtrfsService: Pool creation, subvolume slicing, mount layout
      4. SeedingService: Archive extraction, UsrMerge symlinks
      5. ProvisioningService: systemd-firstboot, user creation, plan staging
      6. BootloaderService: systemd-boot, UKI, TPM2 enrollment
      7. Cleanup: unmount all, close LUKS (guaranteed via try/finally)

    Args:
        plan: Validated InstallationPlan to execute.
        passphrase: LUKS2 encryption passphrase (not stored in plan).
        dry_run: If True, log commands without executing.
    """
    assert_live_environment()
    plan.validate()

    runner = CommandRunner(dry_run=dry_run)
    storage = StorageService(runner)
    btrfs = BtrfsService(runner)
    seeding = SeedingService(runner)
    provisioning = ProvisioningService(runner)
    bootloader = BootloaderService(runner)

    mapper_device = f"/dev/mapper/{MAPPER_NAME}"
    create_home = bool(plan.storage.create_btrfs_home_subvolume)

    try:
        # ── Step 1: Storage ───────────────────────────────────────────────
        logger.info("Stage 1 / Step 1: Storage")
        if plan.storage.format_efi:
            storage.format_esp(plan.storage.efi_partition)
        storage.luks_format(plan.storage.root_partition, passphrase)
        storage.luks_open(plan.storage.root_partition, MAPPER_NAME, passphrase)

        # ── Step 2: Btrfs ─────────────────────────────────────────────────
        logger.info("Stage 1 / Step 2: Btrfs pool & subvolumes")
        btrfs.format_pool(mapper_device)
        btrfs.mount_pool(mapper_device, STAGING_POOL_MOUNT)
        btrfs.create_subvolumes(STAGING_POOL_MOUNT, create_home=create_home)
        # Unmount the staging pool so we can remount by subvolume
        btrfs.unmount_all()
        btrfs.mount_target_layout(mapper_device, TARGET_ROOT, create_home=create_home)

        # ── Step 3: Seeding ───────────────────────────────────────────────
        logger.info("Stage 1 / Step 3: Offline core seeding")
        seeding.extract_system_archives(TARGET_ROOT)
        seeding.create_usrmerge_symlinks(TARGET_ROOT)

        # ── Step 4: Provisioning ──────────────────────────────────────────
        logger.info("Stage 1 / Step 4: Offline declarative provisioning")
        provisioning.run_firstboot(
            TARGET_ROOT,
            locale=plan.localization.locale,
            timezone=plan.localization.timezone,
            hostname=plan.identity.hostname,
            keymap=plan.localization.keymap,
        )
        provisioning.create_user(
            TARGET_ROOT,
            username=plan.user.username,
            password_hash=plan.user.password_hash,
            home_dir=plan.user.home_dir,
            shell=plan.user.shell,
        )

        # Write plan to a temp file, then stage it
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".toml", delete=False, prefix="freeside-plan-"
        ) as f:
            plan_tmp = Path(f.name)
        write_plan(plan, plan_tmp)
        provisioning.stage_installation_plan(TARGET_ROOT, plan_tmp)

        # ── Step 5: Bootloader & TPM2 ─────────────────────────────────────
        logger.info("Stage 1 / Step 5: Bootloader & hardware keys")
        bootloader.install_systemd_boot(TARGET_ROOT)
        bootloader.deploy_uki(TARGET_ROOT)
        if plan.crypto.tpm2_enroll:
            bootloader.enroll_tpm2(plan.storage.root_partition)

        logger.info("Stage 1 complete. Unmounting and sealing.")

    finally:
        # Always clean up, even on failure
        btrfs.unmount_all()
        storage.close_all()
