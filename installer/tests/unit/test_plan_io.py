"""Unit tests for TOML plan I/O round-trips."""

from __future__ import annotations

import pytest
from pathlib import Path

from freeside_installer.models import (
    CryptoConfig,
    IdentityConfig,
    InstallationPlan,
    LocaleConfig,
    StorageConfig,
    UserConfig,
)
from freeside_installer.plan_io import PLAN_HEADER, read_plan, write_plan


def make_valid_plan() -> InstallationPlan:
    return InstallationPlan(
        storage=StorageConfig(
            efi_partition="/dev/sda1",
            root_partition="/dev/sda2",
            format_efi=True,
            create_btrfs_home_subvolume=True,
        ),
        crypto=CryptoConfig(tpm2_enroll=True),
        identity=IdentityConfig(hostname="testnode", profile="desktop"),
        user=UserConfig(
            username="case",
            password_hash="$6$rounds=656000$salt$hash",
            home_dir="/home/case",
        ),
        localization=LocaleConfig(timezone="America/New_York", keymap="us"),
    )


class TestPlanIO:
    def test_round_trip(self, tmp_path: Path):
        plan = make_valid_plan()
        out = tmp_path / "plan.toml"
        write_plan(plan, out)
        reloaded = read_plan(out)

        assert reloaded.storage.efi_partition == plan.storage.efi_partition
        assert reloaded.storage.root_partition == plan.storage.root_partition
        assert reloaded.storage.format_efi == plan.storage.format_efi
        assert reloaded.storage.create_btrfs_home_subvolume == plan.storage.create_btrfs_home_subvolume
        assert reloaded.crypto.tpm2_enroll == plan.crypto.tpm2_enroll
        assert reloaded.identity.hostname == plan.identity.hostname
        assert reloaded.identity.profile == plan.identity.profile
        assert reloaded.user.username == plan.user.username
        assert reloaded.user.password_hash == plan.user.password_hash
        assert reloaded.user.home_dir == plan.user.home_dir
        assert reloaded.user.shell == plan.user.shell
        assert reloaded.localization.timezone == plan.localization.timezone
        assert reloaded.localization.keymap == plan.localization.keymap
        assert reloaded.localization.locale == plan.localization.locale

    def test_header_comment_in_file(self, tmp_path: Path):
        plan = make_valid_plan()
        out = tmp_path / "plan.toml"
        write_plan(plan, out)
        content = out.read_text()
        assert "FREESIDE SYSTEM CONSTRUCT DEPLOYMENT BLUEPRINT" in content

    def test_atomic_write_uses_temp_file(self, tmp_path: Path):
        """write_plan should produce no .tmp file after completion."""
        plan = make_valid_plan()
        out = tmp_path / "plan.toml"
        write_plan(plan, out)
        assert out.exists()
        assert not (tmp_path / "plan.toml.tmp").exists()

    def test_read_missing_file_raises(self, tmp_path: Path):
        with pytest.raises(FileNotFoundError):
            read_plan(tmp_path / "nonexistent.toml")

    def test_read_invalid_toml_raises(self, tmp_path: Path):
        bad = tmp_path / "bad.toml"
        bad.write_text("this is not { valid toml")
        with pytest.raises(Exception):
            read_plan(bad)

    def test_read_invalid_plan_raises_value_error(self, tmp_path: Path):
        """A TOML file with invalid content fails validation."""
        bad = tmp_path / "bad.toml"
        bad.write_text("[storage]\nefi_partition = 'not-a-dev-path'\nroot_partition = ''\n")
        with pytest.raises(ValueError):
            read_plan(bad)
