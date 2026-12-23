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
        steps = build_plan(cfg, "live")

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("host_tool", "installer", False),
        ("sandbox", "sandbox-root.tgz", True),
        ("package_group", "live-image", True),
        ("live_iso", "build/freeside-live.iso", True),
    ]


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


def test_schema_export_flags(tmp_path: Path):
    import json

    cfg = _make_cfg(tmp_path)
    schema = export_schema(main, cfg)
    assert json.loads(json.dumps(schema))["version"] == 1
    by_id = {c["id"]: c for c in schema["commands"]}
    assert by_id["status"]["read_only"] is True
    assert by_id["pkg verify"]["read_only"] is True
    assert by_id["pkg build"]["lock_scope"] == "pkg"
    assert by_id["sandbox build"]["agent_allowed"] is False
    assert by_id["live run"]["agent_allowed"] is False
    assert by_id["git tag"]["agent_allowed"] is False
