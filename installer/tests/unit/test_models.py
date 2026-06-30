"""Unit tests for InstallationPlan models and validation."""

from __future__ import annotations

import pytest

from freeside_installer.models import (
    CryptoConfig,
    IdentityConfig,
    InstallationPlan,
    LocaleConfig,
    StorageConfig,
    UserConfig,
)


def make_valid_plan(**overrides) -> InstallationPlan:
    """Construct a minimal valid InstallationPlan."""
    plan = InstallationPlan(
        storage=StorageConfig(
            efi_partition="/dev/sda1",
            root_partition="/dev/sda2",
            format_efi=True,
            create_btrfs_home_subvolume=True,
        ),
        crypto=CryptoConfig(tpm2_enroll=False),
        identity=IdentityConfig(hostname="testnode", profile="desktop"),
        user=UserConfig(
            username="case",
            password_hash="$6$rounds=656000$salt$hash",
            home_dir="/home/case",
        ),
        localization=LocaleConfig(timezone="UTC", keymap="us"),
    )
    for key, val in overrides.items():
        setattr(plan, key, val)
    return plan


class TestInstallationPlanValidation:
    def test_valid_plan_passes(self):
        plan = make_valid_plan()
        plan.validate()  # Should not raise

    def test_invalid_efi_partition(self):
        plan = make_valid_plan(
            storage=StorageConfig(
                efi_partition="sda1",  # missing /dev/
                root_partition="/dev/sda2",
                create_btrfs_home_subvolume=True,
            )
        )
        with pytest.raises(ValueError, match="efi_partition"):
            plan.validate()

    def test_invalid_root_partition(self):
        plan = make_valid_plan(
            storage=StorageConfig(
                efi_partition="/dev/sda1",
                root_partition="",
                create_btrfs_home_subvolume=True,
            )
        )
        with pytest.raises(ValueError, match="root_partition"):
            plan.validate()

    def test_no_home_config_raises(self):
        """Neither dedicated_home_partition nor create_btrfs_home_subvolume."""
        plan = make_valid_plan(
            storage=StorageConfig(
                efi_partition="/dev/sda1",
                root_partition="/dev/sda2",
                dedicated_home_partition="",
                create_btrfs_home_subvolume=False,
            )
        )
        with pytest.raises(ValueError, match="create_btrfs_home_subvolume"):
            plan.validate()

    def test_dedicated_home_partition_accepted(self):
        plan = make_valid_plan(
            storage=StorageConfig(
                efi_partition="/dev/sda1",
                root_partition="/dev/sda2",
                dedicated_home_partition="/dev/sda3",
                create_btrfs_home_subvolume=False,
            )
        )
        plan.validate()  # Should not raise

    def test_invalid_hostname(self):
        plan = make_valid_plan(
            identity=IdentityConfig(hostname="", profile="desktop")
        )
        with pytest.raises(ValueError, match="hostname"):
            plan.validate()

    def test_hostname_with_hyphen_prefix(self):
        plan = make_valid_plan(
            identity=IdentityConfig(hostname="-invalid", profile="desktop")
        )
        with pytest.raises(ValueError, match="hostname"):
            plan.validate()

    def test_invalid_profile(self):
        plan = make_valid_plan(
            identity=IdentityConfig(hostname="testnode", profile="gaming")
        )
        with pytest.raises(ValueError, match="profile"):
            plan.validate()

    def test_server_profile_accepted(self):
        plan = make_valid_plan(
            identity=IdentityConfig(hostname="testnode", profile="server")
        )
        plan.validate()

    def test_invalid_password_hash_prefix(self):
        plan = make_valid_plan(
            user=UserConfig(
                username="case",
                password_hash="not-a-sha512-hash",
                home_dir="/home/case",
            )
        )
        with pytest.raises(ValueError, match="password_hash"):
            plan.validate()

    def test_empty_username(self):
        plan = make_valid_plan(
            user=UserConfig(
                username="",
                password_hash="$6$rounds=656000$salt$hash",
                home_dir="/home/case",
            )
        )
        with pytest.raises(ValueError, match="username"):
            plan.validate()

    def test_multiple_errors_reported(self):
        plan = InstallationPlan()  # All defaults, nothing valid
        with pytest.raises(ValueError) as exc_info:
            plan.validate()
        error_msg = str(exc_info.value)
        assert "efi_partition" in error_msg
        assert "root_partition" in error_msg
