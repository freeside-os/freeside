"""Unit tests for block device enumeration."""

from __future__ import annotations

import json
from unittest.mock import patch

from freeside_installer.utils.block_devices import BlockDevice, _collect_partitions, enumerate_block_devices


LSBLK_OUTPUT = {
    "blockdevices": [
        {
            "name": "sda",
            "size": "256G",
            "type": "disk",
            "fstype": None,
            "uuid": None,
            "parttypename": None,
            "children": [
                {
                    "name": "sda1",
                    "size": "512M",
                    "type": "part",
                    "fstype": "vfat",
                    "uuid": "ABCD-1234",
                    "parttypename": "EFI System",
                },
                {
                    "name": "sda2",
                    "size": "255.5G",
                    "type": "part",
                    "fstype": "crypto_LUKS",
                    "uuid": "abcd-5678",
                    "parttypename": "Linux filesystem",
                },
            ],
        }
    ]
}


class TestBlockDevices:
    def test_enumerate_returns_only_partitions(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = json.dumps(LSBLK_OUTPUT)
            devices = enumerate_block_devices()
        assert len(devices) == 2
        assert all(d.device_type == "part" for d in devices)

    def test_correct_device_paths(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = json.dumps(LSBLK_OUTPUT)
            devices = enumerate_block_devices()
        paths = [d.path for d in devices]
        assert "/dev/sda1" in paths
        assert "/dev/sda2" in paths
        assert "/dev/sda" not in paths  # Whole disk excluded

    def test_optional_fields_are_none_when_missing(self):
        node = {
            "name": "sda1",
            "size": "512M",
            "type": "part",
            "fstype": None,
            "uuid": None,
            "parttypename": None,
        }
        out: list[BlockDevice] = []
        _collect_partitions(node, out)
        assert out[0].fstype is None
        assert out[0].uuid is None
        assert out[0].parttypename is None

    def test_efi_partition_fields(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value.stdout = json.dumps(LSBLK_OUTPUT)
            devices = enumerate_block_devices()
        efi = next(d for d in devices if d.name == "sda1")
        assert efi.size == "512M"
        assert efi.fstype == "vfat"
        assert efi.uuid == "ABCD-1234"
        assert efi.parttypename == "EFI System"
