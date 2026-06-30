"""Unit tests for environment safety guards."""

from __future__ import annotations

import pytest
from unittest.mock import patch, MagicMock

from freeside_installer.guards import (
    InstallerEnvironmentError,
    assert_live_environment,
    assert_installed_environment,
)


class TestAssertLiveEnvironment:
    def test_bypassed_with_unsafe_env(self, monkeypatch):
        monkeypatch.setenv("FREESIDE_INSTALLER_UNSAFE", "1")
        assert_live_environment()  # Should not raise

    def test_passes_on_squashfs_root(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="squashfs"):
            assert_live_environment()  # Should not raise

    def test_passes_on_tmpfs_root(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="tmpfs"):
            assert_live_environment()

    def test_rejects_ext4_root(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="ext4"):
            with patch("freeside_installer.guards._cmdline_contains", return_value=False):
                with pytest.raises(InstallerEnvironmentError, match="squashfs"):
                    assert_live_environment()

    def test_rejects_btrfs_root(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="btrfs"):
            with patch("freeside_installer.guards._cmdline_contains", return_value=False):
                with pytest.raises(InstallerEnvironmentError):
                    assert_live_environment()

    def test_passes_when_cmdline_has_freeside_live(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="ext4"):
            with patch("freeside_installer.guards._cmdline_contains", return_value=True):
                assert_live_environment()


class TestAssertInstalledEnvironment:
    def test_bypassed_with_unsafe_env(self, monkeypatch):
        monkeypatch.setenv("FREESIDE_INSTALLER_UNSAFE", "1")
        assert_installed_environment()  # Should not raise

    def test_rejects_squashfs_root(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="squashfs"):
            with pytest.raises(InstallerEnvironmentError, match="Stage 2"):
                assert_installed_environment()

    def test_rejects_tmpfs_root(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="tmpfs"):
            with pytest.raises(InstallerEnvironmentError, match="Stage 2"):
                assert_installed_environment()

    def test_rejects_non_btrfs_root(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        with patch("freeside_installer.guards._root_fstype", return_value="ext4"):
            with pytest.raises(InstallerEnvironmentError, match="Btrfs"):
                assert_installed_environment()

    def test_passes_on_btrfs_with_usr_gen0(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        mock_result = MagicMock()
        mock_result.stdout = "ID 256 gen 10 top level 5 path @usr_gen0\n"
        with patch("freeside_installer.guards._root_fstype", return_value="btrfs"):
            with patch("subprocess.run", return_value=mock_result):
                assert_installed_environment()  # Should not raise

    def test_rejects_btrfs_without_usr_gen0(self, monkeypatch):
        monkeypatch.delenv("FREESIDE_INSTALLER_UNSAFE", raising=False)
        mock_result = MagicMock()
        mock_result.stdout = "ID 256 gen 10 top level 5 path @something_else\n"
        with patch("freeside_installer.guards._root_fstype", return_value="btrfs"):
            with patch("subprocess.run", return_value=mock_result):
                with pytest.raises(InstallerEnvironmentError, match="@usr_gen0"):
                    assert_installed_environment()
