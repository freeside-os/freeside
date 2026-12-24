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


def test_setup_workspace_respects_only_and_optional(tmp_path: Path):
    from unittest.mock import patch
    from fsdev.projects.git import setup_workspace

    (tmp_path / "freeside.toml").write_text(
        """
[workspace]
org = "freeside-os"

[repos.straylight]
kind = "rust"

[repos.bootstrap]
kind = "custom"
optional = true
""",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)
    cloned: list[str] = []

    def fake_run(cmd, **kwargs):
        cloned.append(cmd[2])
        return ""

    with patch("fsdev.core.ui.StepRunner.run_subprocess", side_effect=fake_run):
        setup_workspace(cfg)
        assert cloned == ["git@github.com:freeside-os/straylight.git"]

        cloned.clear()
        setup_workspace(cfg, include_bootstrap=True)
        assert len(cloned) == 2

        cloned.clear()
        setup_workspace(cfg, only=("bootstrap",))
        assert cloned == ["git@github.com:freeside-os/bootstrap.git"]


def test_explicit_workspace_ignores_unrelated_straylight_env(tmp_path: Path, monkeypatch):
    (tmp_path / "freeside.toml").write_text("[workspace]\norg = 'freeside-os'\n", encoding="utf-8")
    unrelated_pkgs = tmp_path.parent / "unrelated_pkgs"
    unrelated_build = tmp_path.parent / "unrelated_build"

    monkeypatch.setenv("STRAYLIGHT_PACKAGES_ROOT", str(unrelated_pkgs))
    monkeypatch.setenv("STRAYLIGHT_BUILDER_ROOT", str(unrelated_build))
    monkeypatch.delenv("FSDEV_EXPLICIT_BUILD_ROOT", raising=False)

    cfg = load_config(tmp_path, explicit_workspace=True)
    assert cfg.packages_dir == (tmp_path / "packages").resolve()
    assert cfg.build_dir == (tmp_path / "build").resolve()

    # When FSDEV_EXPLICIT_BUILD_ROOT=1 is set (e.g. MCP _build_root hook), honor STRAYLIGHT_BUILDER_ROOT
    monkeypatch.setenv("FSDEV_EXPLICIT_BUILD_ROOT", "1")
    cfg_explicit_build = load_config(tmp_path, explicit_workspace=True)
    assert cfg_explicit_build.build_dir == unrelated_build.resolve()
    assert cfg_explicit_build.packages_dir == (tmp_path / "packages").resolve()

    # Paths inside workspace_root are also honored without FSDEV_EXPLICIT_BUILD_ROOT
    monkeypatch.delenv("FSDEV_EXPLICIT_BUILD_ROOT", raising=False)
    inside_build = tmp_path / "custom_build"
    monkeypatch.setenv("STRAYLIGHT_BUILDER_ROOT", str(inside_build))
    cfg_inside = load_config(tmp_path, explicit_workspace=True)
    assert cfg_inside.build_dir == inside_build.resolve()
