"""Block device enumeration via lsblk."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass


@dataclass
class BlockDevice:
    """Represents a block device partition from lsblk."""

    name: str
    size: str
    device_type: str
    fstype: str | None = None
    uuid: str | None = None
    parttypename: str | None = None

    @property
    def path(self) -> str:
        """Full device path (e.g., /dev/nvme0n1p1)."""
        return f"/dev/{self.name}"


def enumerate_block_devices() -> list[BlockDevice]:
    """Enumerate block device partitions using lsblk --json.

    Returns only partitions (type == "part"), not whole disks.
    """
    result = subprocess.run(
        [
            "lsblk", "--json",
            "-o", "NAME,SIZE,TYPE,FSTYPE,UUID,PARTTYPENAME",
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    data = json.loads(result.stdout)

    devices: list[BlockDevice] = []
    for block in data.get("blockdevices", []):
        _collect_partitions(block, devices)
    return devices


def _collect_partitions(node: dict, out: list[BlockDevice]) -> None:
    """Recursively collect partition entries from lsblk JSON tree."""
    if node.get("type") == "part":
        out.append(
            BlockDevice(
                name=node.get("name", ""),
                size=node.get("size", ""),
                device_type=node.get("type", ""),
                fstype=node.get("fstype") or None,
                uuid=node.get("uuid") or None,
                parttypename=node.get("parttypename") or None,
            )
        )
    for child in node.get("children", []):
        _collect_partitions(child, out)
