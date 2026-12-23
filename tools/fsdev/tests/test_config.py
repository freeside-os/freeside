"""Unit tests for fsdev config loading, overrides, and single-repo detection."""

from pathlib import Path

from fsdev.config import detect_single_repo, load_config, read_pyproject_pex_meta


def test_load_config_with_local_override(tmp_path: Path):
    (tmp_path / "freeside.toml").write_text(
        """
[workspace]
org = "freeside-os"

[repos.straylight]
kind = "rust"
binaries = ["straylight"]

[live]
disk = "build/disk.img"

[live.qemu]
memory = "2G"

[live.qemu.network]
mode = "user"
hostfwd = ["tcp::2222-:22"]
""",
        encoding="utf-8",
    )
    (tmp_path / "freeside.local.toml").write_text(
        """
[live]
disk = "/dev/disk/by-id/usb-test"

[live.qemu]
memory = "8G"

[live.qemu.network]
mode = "bridge"
bridge = "br0"
""",
        encoding="utf-8",
    )

    cfg = load_config(tmp_path)
    assert cfg.live.disk == "/dev/disk/by-id/usb-test"
    assert cfg.live.qemu.memory == "8G"
    assert cfg.live.qemu.network.mode == "bridge"
    assert cfg.live.qemu.network.bridge == "br0"
    assert cfg.repos["straylight"].binaries == ("straylight",)


def test_read_pyproject_pex_meta(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "freeside-fstools"

[project.scripts]
fstools = "fstools.cli:main"
""",
        encoding="utf-8",
    )
    dist, entry = read_pyproject_pex_meta(tmp_path)
    assert dist == "freeside-fstools"
    assert entry == "fstools"


def test_detect_single_repo(tmp_path: Path):
    rust_dir = tmp_path / "my-rust"
    rust_dir.mkdir()
    (rust_dir / "Cargo.toml").write_text("[package]\nname='x'\n", encoding="utf-8")
    assert detect_single_repo(rust_dir).kind == "rust"

    py_dir = tmp_path / "my-py"
    py_dir.mkdir()
    (py_dir / "pyproject.toml").write_text("[project]\nname='y'\n", encoding="utf-8")
    assert detect_single_repo(py_dir).kind == "python"

    pkg_dir = tmp_path / "packages"
    (pkg_dir / "zlib").mkdir(parents=True)
    (pkg_dir / "zlib" / "package.manifest").write_text("", encoding="utf-8")
    assert detect_single_repo(pkg_dir).kind == "packages"
