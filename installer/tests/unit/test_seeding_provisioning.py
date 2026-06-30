"""Unit tests for SeedingService and ProvisioningService."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from freeside_installer.services.runner import CommandRunner
from freeside_installer.services.seeding import SeedingService, BASE_ARCHIVE, SYSTEM_ARCHIVE
from freeside_installer.services.provisioning import ProvisioningService


class TestSeedingService:
    def setup_method(self):
        self.runner = CommandRunner(dry_run=True)
        self.seeding = SeedingService(self.runner)

    def test_validate_archives_raises_when_missing(self):
        with patch.object(Path, "exists", return_value=False):
            with pytest.raises(FileNotFoundError, match="freeside"):
                self.seeding.validate_archives()

    def test_validate_archives_passes_when_present(self):
        with patch.object(Path, "exists", return_value=True):
            self.seeding.validate_archives()  # Should not raise

    def test_extract_archives_produces_two_tar_commands(self):
        self.seeding.extract_system_archives(Path("/mnt/target"))
        tar_cmds = [h for h in self.runner.history if "tar" in h]
        assert len(tar_cmds) == 2
        # Both must reference /mnt/target
        assert all("/mnt/target" in c for c in tar_cmds)
        # Both must use --zstd
        assert all("--zstd" in c for c in tar_cmds)

    def test_extract_base_archive_first(self):
        self.seeding.extract_system_archives(Path("/mnt/target"))
        tar_cmds = [h for h in self.runner.history if "tar" in h]
        assert "freeside-base-v1.tar.zst" in " ".join(tar_cmds[0])
        assert "freeside-system-v1.tar.zst" in " ".join(tar_cmds[1])

    def test_usrmerge_symlinks_created(self, tmp_path: Path):
        seeding = SeedingService(CommandRunner(dry_run=True))
        seeding.create_usrmerge_symlinks(tmp_path)
        assert (tmp_path / "bin").is_symlink()
        assert (tmp_path / "sbin").is_symlink()
        assert (tmp_path / "lib").is_symlink()
        assert os.readlink(tmp_path / "bin") == "usr/bin"
        assert os.readlink(tmp_path / "sbin") == "usr/sbin"
        assert os.readlink(tmp_path / "lib") == "usr/lib"

    def test_usrmerge_skips_existing_symlinks(self, tmp_path: Path):
        """Should not raise if symlink already exists."""
        (tmp_path / "bin").symlink_to("usr/bin")
        seeding = SeedingService(CommandRunner(dry_run=True))
        seeding.create_usrmerge_symlinks(tmp_path)  # Should not raise


class TestProvisioningService:
    def setup_method(self):
        self.runner = CommandRunner(dry_run=True)
        self.prov = ProvisioningService(self.runner)

    def test_run_firstboot_command(self):
        self.prov.run_firstboot(
            Path("/mnt/target"),
            locale="en_US.UTF-8",
            timezone="America/New_York",
            hostname="wintermute",
            keymap="us",
        )
        cmd = self.runner.history[0]
        assert "systemd-firstboot" in cmd
        assert "--root=/mnt/target" in cmd
        assert "--hostname=wintermute" in cmd
        assert "--timezone=America/New_York" in cmd
        assert "--locale=en_US.UTF-8" in cmd
        assert "--keymap=us" in cmd

    def test_create_user_command(self):
        self.prov.create_user(
            Path("/mnt/target"),
            username="case",
            password_hash="$6$hash",
            home_dir="/home/case",
            shell="/bin/fish",
        )
        cmd = self.runner.history[0]
        assert "useradd" in cmd
        assert "--root" in cmd
        assert "/mnt/target" in cmd
        assert "--create-home" in cmd
        assert "--groups" in cmd
        groups_idx = cmd.index("--groups")
        assert "wheel" in cmd[groups_idx + 1]
        assert "case" == cmd[-1]

    def test_stage_installation_plan_commands(self):
        self.prov.stage_installation_plan(Path("/mnt/target"), Path("/tmp/plan.toml"))
        cmds = self.runner.history
        # First: mkdir -p
        assert any("mkdir" in c for c in cmds)
        # Second: cp
        assert any("cp" in c for c in cmds)
        cp_cmd = next(c for c in cmds if "cp" in c)
        assert "/tmp/plan.toml" in cp_cmd
        assert "installation-plan.toml" in cp_cmd[-1]
