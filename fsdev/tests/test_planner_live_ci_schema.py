"""Unit tests for DAG planning, confirmation policies, QEMU argv, CI, and schema export."""

from pathlib import Path
from unittest.mock import patch

import pytest

from fsdev.ci import lint_commands_for, test_commands_for as _test_commands_for
from fsdev.cli import main
from fsdev.config import RepoConfig, load_config
from fsdev.live import build_qemu_argv, live_clean
from fsdev.planner import PlanStep, build_plan, confirm_and_execute
from fsdev.schema import export_schema


def _make_cfg(tmp_path: Path, extra_toml: str = "", disk: str = "build/disk.img") -> object:
    (tmp_path / "freeside.toml").write_text(
        f"""
[repos.straylight]
kind = "rust"
binaries = ["straylight"]

[repos.fstools]
kind = "python-pex"

[repos.installer]
kind = "python-pex"

[live]
iso = "build/freeside-live.iso"
disk = "{disk}"
{extra_toml}
""",
        encoding="utf-8",
    )
    return load_config(tmp_path)


def test_build_plan_live_with_stale_host_and_sandbox(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "STALE", "reasons": ["source files modified"]},
        },
        "packages": {"fresh": [], "stale": [], "missing": []},
        "sandbox": {"state": "STALE", "reasons": ["base changed"]},
        "live": {"state": "STALE", "reasons": ["installer changed"], "stale_inputs": [], "missing_inputs": []},
    }
    with patch("fsdev.planner.evaluate_workspace_status", return_value=fake_status):
        explicit_steps = build_plan(cfg, "live", explicit=True)
        implicit_steps = build_plan(cfg, "live", explicit=False)

    assert [(s.kind, s.target, s.requires_confirm) for s in explicit_steps] == [
        ("host_tool", "installer", False),
        ("sandbox", "sandbox-root.tgz", True),
        ("package_group", "live-image", True),
        ("live_iso", "build/freeside-live.iso", False),
    ]
    assert [(s.kind, s.target, s.requires_confirm) for s in implicit_steps] == [
        ("host_tool", "installer", False),
        ("sandbox", "sandbox-root.tgz", True),
        ("package_group", "live-image", True),
        ("live_iso", "build/freeside-live.iso", True),
    ]


def test_build_plan_pkg_explicit_vs_transitive_fstools_invalidation(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    fresh_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": [], "stale": [], "missing": ["zlib"]},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    with patch("fsdev.planner.evaluate_workspace_status", return_value=fresh_status):
        steps = build_plan(cfg, "pkg", pkg_name="zlib")
    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("package", "zlib", False),
    ]

    # When fstools is stale, sandbox must be transitively invalidated and require confirmation
    stale_fstools = {
        **fresh_status,
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "STALE", "reasons": ["source changed"]},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
    }
    with patch("fsdev.planner.evaluate_workspace_status", return_value=stale_fstools):
        steps2 = build_plan(cfg, "pkg", pkg_name="zlib")
    assert [(s.kind, s.target, s.requires_confirm) for s in steps2] == [
        ("host_tool", "fstools", False),
        ("sandbox", "sandbox-root.tgz", True),
        ("package", "zlib", False),
    ]


def test_live_update_uki_checks_block_device_and_uses_esp_offset(tmp_path: Path):
    import tarfile
    from fsdev.live import live_update_uki

    fake_dev = tmp_path / "fake_dev"
    fake_dev.write_bytes(b"")
    cfg = _make_cfg(tmp_path, disk=str(fake_dev))
    pkg_dir = tmp_path / "build" / "packages"
    pkg_dir.mkdir(parents=True)
    uki_src = tmp_path / "freeside.efi"
    uki_src.write_bytes(b"efi")
    tar_path = pkg_dir / "linux-uki-6.12.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(uki_src, arcname="data/usr/lib/kernel/freeside.efi")

    calls: list[list[str]] = []
    real_run = __import__("subprocess").run

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "tar":
            return real_run(cmd, **kwargs)
        return None

    with (
        patch("fsdev.live.is_block_device", return_value=True),
        patch("fsdev.live.check_block_device_safe") as mock_safe,
        patch("fsdev.live.get_esp_offset", return_value=2097152),
        patch("fsdev.live.subprocess.run", side_effect=fake_run),
    ):
        live_update_uki(cfg, yes=True)

    mock_safe.assert_called_once_with(fake_dev, yes=True, non_interactive=False)
    mcopy_calls = [c for c in calls if c[0] == "mcopy"]
    assert len(mcopy_calls) == 2
    assert all(f"{fake_dev}@@2097152" in c for c in mcopy_calls)


def test_confirm_and_execute_non_interactive_refuses_heavy(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    steps = [PlanStep(kind="sandbox", target="sandbox-root.tgz", reason="stale", requires_confirm=True)]
    with pytest.raises(SystemExit) as exc:
        confirm_and_execute(cfg, steps, yes=False, non_interactive=True)
    assert exc.value.code == 2


def test_qemu_argv_installed_and_networking(tmp_path: Path):
    cfg = _make_cfg(
        tmp_path,
        """
[live.qemu]
memory = "4G"
cpus = 4
accel = "none"

[live.qemu.network]
mode = "user"
model = "virtio-net-pci"
hostfwd = ["tcp::2222-:22", "tcp::8080-:80"]
""",
    )
    argv_live = build_qemu_argv(cfg, installed=False)
    assert "-m" in argv_live and "4G" in argv_live
    assert "-smp" in argv_live and "4" in argv_live
    assert "usb-storage,bus=xhci.0,drive=usbkey,removable=on,bootindex=1" in argv_live
    assert "-nic" in argv_live
    assert "user,model=virtio-net-pci,hostfwd=tcp::2222-:22,hostfwd=tcp::8080-:80" in argv_live

    argv_inst = build_qemu_argv(cfg, installed=True)
    assert not any("usbkey" in a for a in argv_inst)
    assert "ide-hd,bus=sata.0,drive=primary_disk,bootindex=1" in argv_inst


def test_live_clean_never_deletes_dev_path(tmp_path: Path):
    cfg = _make_cfg(tmp_path, disk="/dev/sdz99")
    (tmp_path / "build").mkdir()
    iso = tmp_path / "build" / "freeside-live.iso"
    iso.write_text("iso", encoding="utf-8")
    live_clean(cfg)
    assert not iso.exists()


def test_ci_commands_by_kind(tmp_path: Path):
    rust_rc = RepoConfig(name="straylight", kind="rust", path="straylight", repo="straylight")
    py_rc = RepoConfig(name="wintermute", kind="python", path="wintermute", repo="wintermute")
    assert [lbl for lbl, _ in lint_commands_for(rust_rc, tmp_path)] == ["cargo fmt", "cargo clippy"]
    assert [lbl for lbl, _ in _test_commands_for(rust_rc)] == ["cargo test"]
    assert lint_commands_for(py_rc, tmp_path) == [("ruff check", ["uvx", "ruff", "check", "."])]
    assert [lbl for lbl, _ in _test_commands_for(py_rc)] == ["pytest"]


def test_resolve_build_target_and_default_all_ci(tmp_path: Path):
    from fsdev.ci import resolve_ci_targets
    from fsdev.planner import resolve_build_target

    cfg = _make_cfg(tmp_path)
    (tmp_path / "straylight").mkdir()
    (tmp_path / "fstools").mkdir()
    (tmp_path / "installer").mkdir()

    assert resolve_build_target(cfg, None) == ("all", "all")
    assert resolve_build_target(cfg, "tools") == ("tools", "tools")
    assert resolve_build_target(cfg, "sandbox") == ("sandbox", "sandbox")
    assert resolve_build_target(cfg, "live") == ("live-iso", "live-iso")
    assert resolve_build_target(cfg, "live-iso") == ("live-iso", "live-iso")
    assert resolve_build_target(cfg, "stale") == ("stale", "stale")
    assert resolve_build_target(cfg, "straylight") == ("tool", "straylight")
    assert resolve_build_target(cfg, None, pkg="zlib") == ("pkg", "zlib")
    assert resolve_build_target(cfg, None, pkg="straylight") == ("pkg", "straylight")
    assert resolve_build_target(cfg, None, pkg_group="base") == ("group", "base")
    assert resolve_build_target(cfg, None, dependents="openssl") == ("dependents", "openssl")

    with pytest.raises(ValueError):
        resolve_build_target(cfg, "nonexistent")
    with pytest.raises(ValueError):
        resolve_build_target(cfg, None, pkg="zlib", pkg_group="base")

    # resolve_ci_targets defaults to all repos when repo is omitted
    ci_targets = resolve_ci_targets(cfg)
    assert {rc.name for rc, _ in ci_targets} == {"straylight", "fstools", "installer"}


def test_schema_export_flags(tmp_path: Path):
    import json

    cfg = _make_cfg(tmp_path)
    schema = export_schema(main, cfg)
    assert json.loads(json.dumps(schema))["version"] == 1
    by_id = {c["id"]: c for c in schema["commands"]}
    assert "schema" not in main.commands
    assert "sandbox" not in main.commands
    assert "live" not in main.commands
    assert "pkg" not in main.commands
    assert "disk" not in main.commands
    assert "utils" in main.commands
    assert by_id["status"]["read_only"] is True
    assert by_id["utils pkg verify"]["read_only"] is True
    assert by_id["build"]["lock_scope"] == "pkg"
    assert by_id["run"]["agent_allowed"] is False
    assert by_id["shell"]["agent_allowed"] is False
    assert by_id["clean"]["agent_allowed"] is False
    assert by_id["git tag"]["agent_allowed"] is False
    inspect_params = {p["name"] for p in by_id["utils disk inspect"]["parameters"]}
    assert "passphrase" not in inspect_params
