"""Unit tests for StorageService and BtrfsService."""

from __future__ import annotations

import pytest
from pathlib import Path

from freeside_installer.services.runner import CommandRunner
from freeside_installer.services.storage import StorageService
from freeside_installer.services.btrfs import BtrfsService


class TestStorageService:
    def setup_method(self):
        self.runner = CommandRunner(dry_run=True)
        self.storage = StorageService(self.runner)

    def test_format_esp_command(self):
        self.storage.format_esp("/dev/sda1")
        assert ["sudo", "mkfs.vfat", "-F32", "/dev/sda1"] in self.runner.history

    def test_luks_format_command(self):
        self.storage.luks_format("/dev/sda2", "passphrase")
        cmd = self.runner.history[0]
        assert cmd[0] == "sudo"
        assert "cryptsetup" in cmd
        assert "luksFormat" in cmd
        assert "--batch-mode" in cmd
        assert "/dev/sda2" in cmd

    def test_luks_open_tracks_mapper(self):
        self.storage.luks_open("/dev/sda2", "freeside_crypt", "pass")
        assert "freeside_crypt" in self.storage.active_mappers

    def test_luks_close_removes_mapper(self):
        self.storage.luks_open("/dev/sda2", "freeside_crypt", "pass")
        self.storage.luks_close("freeside_crypt")
        assert "freeside_crypt" not in self.storage.active_mappers

    def test_close_all_clears_mappers(self):
        self.storage.luks_open("/dev/sda2", "mapper1", "pass")
        self.storage.luks_open("/dev/sda3", "mapper2", "pass")
        self.storage.close_all()
        assert self.storage.active_mappers == []

    def test_close_all_reverse_order(self):
        self.storage.luks_open("/dev/sda2", "mapper1", "pass")
        self.storage.luks_open("/dev/sda3", "mapper2", "pass")
        self.storage.close_all()
        close_cmds = [h for h in self.runner.history if "close" in h]
        # mapper2 should be closed before mapper1 (reverse order)
        assert close_cmds[0][-1] == "mapper2"
        assert close_cmds[1][-1] == "mapper1"


class TestBtrfsService:
    def setup_method(self):
        self.runner = CommandRunner(dry_run=True)
        self.btrfs = BtrfsService(self.runner)

    def test_format_pool_command(self):
        self.btrfs.format_pool("/dev/mapper/crypt")
        cmd = self.runner.history[0]
        assert "mkfs.btrfs" in cmd
        assert "-L" in cmd
        assert "freeside_system" in cmd
        assert "/dev/mapper/crypt" in cmd

    def test_create_subvolumes_basic(self):
        self.btrfs.create_subvolumes(Path("/mnt/pool"))
        cmds = self.runner.history
        subvols = [c[-1] for c in cmds if "subvolume" in c]
        assert any("@usr_gen0" in s for s in subvols)
        assert any("@var" in s for s in subvols)

    def test_create_subvolumes_with_home(self):
        self.btrfs.create_subvolumes(Path("/mnt/pool"), create_home=True)
        subvols = [c[-1] for c in self.runner.history if "subvolume" in c]
        assert any("@home" in s for s in subvols)

    def test_create_subvolumes_no_home_by_default(self):
        self.btrfs.create_subvolumes(Path("/mnt/pool"), create_home=False)
        subvols = [c[-1] for c in self.runner.history if "subvolume" in c]
        assert not any("@home" in s for s in subvols)

    def test_mount_pool_tracks_mount(self):
        self.btrfs.mount_pool("/dev/mapper/crypt", Path("/mnt/pool"))
        assert Path("/mnt/pool") in self.btrfs.active_mounts

    def test_mount_target_layout_tracks_mounts(self):
        self.btrfs.mount_target_layout("/dev/mapper/crypt", Path("/mnt/target"), create_home=True)
        mounts = self.btrfs.active_mounts
        assert Path("/mnt/target") in mounts
        assert Path("/mnt/target/var") in mounts
        assert Path("/mnt/target/home") in mounts

    def test_unmount_all_clears_list(self):
        self.btrfs.mount_pool("/dev/mapper/crypt", Path("/mnt/pool"))
        self.btrfs.unmount_all()
        assert self.btrfs.active_mounts == []
