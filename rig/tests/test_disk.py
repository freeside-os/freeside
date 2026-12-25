"""Unit tests for rig.utils.disk."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path
from unittest.mock import patch

from rig.config import load_config
from rig.utils.disk import update_uki


def test_update_uki_uses_overwrite_and_preserves_bootx64(tmp_path: Path):
    (tmp_path / "freeside.toml").write_text(
        """
[workspace]
org = "freeside-os"
build_dir = "build"
packages_dir = "packages"
output_dir = "build/packages"

[live]
iso = "build/freeside-live.iso"
disk = "build/disk.img"
""",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)
    (tmp_path / "build" / "packages").mkdir(parents=True)
    (tmp_path / "build" / "disk.img").write_bytes(b"")

    tarball = tmp_path / "build" / "packages" / "linux-uki-7.1.3-1.tar.gz"
    efi_bytes = b"fake-uki-efi"
    with tarfile.open(tarball, "w:gz") as tf:
        info = tarfile.TarInfo("./usr/lib/kernel/uki-7.1.3.efi")
        info.size = len(efi_bytes)
        tf.addfile(info, io.BytesIO(efi_bytes))

    calls: list[list[str]] = []
    real_run = __import__("subprocess").run

    def fake_run(cmd, *args, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "tar":
            return real_run(cmd, *args, **kwargs)
        return __import__("subprocess").CompletedProcess(cmd, 0, stdout="", stderr="")

    with (
        patch("rig.utils.disk.get_esp_offset", return_value=1048576),
        patch("rig.utils.disk.subprocess.run", side_effect=fake_run),
    ):
        update_uki(cfg)

    mmd_calls = [c for c in calls if c[0] == "mmd"]
    assert len(mmd_calls) == 1
    assert mmd_calls[0][:4] == ["mmd", "-D", "s", "-i"]
    assert mmd_calls[0][-1] == "::/EFI/freeside"

    mcopy_calls = [c for c in calls if c[0] == "mcopy"]
    assert len(mcopy_calls) == 1
    assert mcopy_calls[0][:4] == ["mcopy", "-D", "o", "-i"]
    assert mcopy_calls[0][-1] == "::/EFI/freeside/uki-7.1.3.efi"
    assert not any("BOOTX64.EFI" in arg for cmd in calls for arg in cmd)
