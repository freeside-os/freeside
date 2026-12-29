"""Unit tests for Workspace DAG planning, Project profiles, Artifacts, QEMU argv, and MCP registry."""

from pathlib import Path
from unittest.mock import patch

import pytest

from rig.artifacts.live_iso import LiveIsoArtifact, build_qemu_argv
from rig.cli.app import main
from rig.config import RepoConfig, load_config
from rig.mcp.registry import export_tool_registry
from rig.projects.profiles.python import PythonPexProject, PythonProject
from rig.projects.profiles.rust import RustProject
from rig.projects.registry import ProjectRegistry
from rig.workspace import PlanStep, Workspace


def _make_cfg(tmp_path: Path, extra_toml: str = "", disk: str = "build/disk.img") -> object:
    (tmp_path / "freeside.toml").write_text(
        f"""
[repos.straylight]
kind = "rust"
binaries = ["straylight"]
package_sync = {{ pkg = "straylight", mode = "source-tarball" }}

[repos.fstools]
kind = "python-pex"
package_sync = {{ pkg = "fstools", mode = "binary" }}

[repos.installer]
kind = "python-pex"
package_sync = {{ pkg = "freeside-installer", mode = "binary" }}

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
    ws = Workspace(cfg)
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
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(
            ws,
            "_load_package_groups",
            return_value={"straylight": "system", "freeside-installer": "live-image"},
        ),
    ):
        explicit_steps = ws.plan("live-iso", explicit=True)
        implicit_steps = ws.plan("live-iso", explicit=False)

    assert [(s.kind, s.target, s.requires_confirm) for s in explicit_steps] == [
        ("host_tool", "installer", False),
        ("sandbox", "sandbox-root.tgz", True),
        ("package_group", "live-image", True),
        ("live_iso", "build/freeside-live.iso", False),
    ]
    assert implicit_steps[-1].requires_confirm is True


def test_build_plan_live_with_stale_straylight_plans_system_group(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "STALE", "reasons": ["source files modified"]},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": ["straylight"], "stale": [], "missing": []},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(
            ws,
            "_load_package_groups",
            return_value={"straylight": "system", "freeside-installer": "live-image"},
        ),
    ):
        steps = ws.plan("live-iso", explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("host_tool", "straylight", False),
        ("package_group", "system", True),
        ("live_iso", "build/freeside-live.iso", False),
    ]
    assert "straylight" in steps[1].reason


def test_build_plan_live_with_stale_fstools_skips_sandbox_when_system_group(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "STALE", "reasons": ["source files modified"]},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": ["fstools"], "stale": [], "missing": []},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(
            ws,
            "_load_package_groups",
            return_value={"fstools": "system", "straylight": "system", "freeside-installer": "live-image"},
        ),
    ):
        steps = ws.plan("live-iso", explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("host_tool", "fstools", False),
        ("package_group", "system", True),
        ("live_iso", "build/freeside-live.iso", False),
    ]


def test_build_plan_stale_and_dependents_clean_step_kinds(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {
            "fresh": ["musl"],
            "stale": [("freeside-installer", "dep changed")],
            "missing": ["podman-compose"],
        },
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(
            ws,
            "_load_package_groups",
            return_value={"freeside-installer": "live-image", "podman-compose": "server"},
        ),
    ):
        outdated_steps = ws.plan(outdated=True, explicit=True)
        dep_steps = ws.plan(dependents="openssl", explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in outdated_steps] == [
        ("package_group", "live-image", True),
        ("package_group", "server", True),
    ]

    # Respects excluded groups via skip_live_iso and [workspace].exclude_groups.
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(
            ws,
            "_load_package_groups",
            return_value={"freeside-installer": "live-image", "podman-compose": "server"},
        ),
    ):
        skipped_steps = ws.plan(outdated=True, skip_live_iso=True, explicit=True)
    assert [(s.kind, s.target, s.requires_confirm) for s in skipped_steps] == [
        ("package_group", "server", True),
    ]

    assert [(s.kind, s.target, s.requires_confirm) for s in dep_steps] == [
        ("dependents", "openssl", False),
    ]
    assert "--dependents" not in dep_steps[0].target


def test_build_plan_outdated_runs_packages_before_stale_sandbox(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": [], "stale": [("musl", "changed"), ("jq", "changed")], "missing": []},
        "sandbox": {"state": "STALE", "reasons": ["1 input package(s) stale"]},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(ws, "_load_package_groups", return_value={"musl": "base", "jq": "server"}),
    ):
        steps = ws.plan(outdated=True, explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("package_group", "base", True),
        ("package_group", "server", True),
        ("sandbox", "sandbox-root.tgz", True),
    ]


def test_build_plan_pkg_rebuilds_stale_base_before_sandbox(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": [], "stale": [("musl", "changed")], "missing": []},
        "sandbox": {"state": "STALE", "reasons": ["1 input package(s) stale"]},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(ws, "_load_package_groups", return_value={"musl": "base", "jq": "server"}),
    ):
        steps = ws.plan(pkg="jq", explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("package_group", "base", True),
        ("sandbox", "sandbox-root.tgz", True),
        ("package", "jq", False),
    ]


def test_build_plan_live_rebuilds_stale_base_before_sandbox_without_duplicating_base(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": [], "stale": [("musl", "changed"), ("systemd", "changed")], "missing": []},
        "sandbox": {"state": "STALE", "reasons": ["1 input package(s) stale"]},
        "live": {"state": "STALE", "reasons": ["inputs stale"], "stale_inputs": ["musl"], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(ws, "_load_package_groups", return_value={"musl": "base", "systemd": "system"}),
    ):
        steps = ws.plan("live-iso", explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("package_group", "base", True),
        ("sandbox", "sandbox-root.tgz", True),
        ("package_group", "system", True),
        ("live_iso", "build/freeside-live.iso", False),
    ]


def test_build_plan_live_missing_iso_still_rebuilds_stale_sandbox_and_packages(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": [], "stale": [("libcap", "changed")], "missing": ["llvm"]},
        "sandbox": {"state": "STALE", "reasons": ["1 input package(s) missing"]},
        "live": {"state": "MISSING", "reasons": ["artifact does not exist"], "stale_inputs": [], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(ws, "_load_package_groups", return_value={"llvm": "builder", "libcap": "system"}),
    ):
        steps = ws.plan("all", explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("package_group", "builder", True),
        ("sandbox", "sandbox-root.tgz", True),
        ("package_group", "system", True),
        ("live_iso", "build/freeside-live.iso", False),
    ]


def test_confirm_and_execute_non_interactive_refuses_heavy(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    steps = [PlanStep(kind="sandbox", target="sandbox-root.tgz", reason="stale", requires_confirm=True)]
    with pytest.raises(SystemExit) as exc:
        ws.execute_plan(steps, yes=False, non_interactive=True)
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


def test_live_clean_never_deletes_dev_path_and_preserves_disk_by_default(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    (tmp_path / "build").mkdir()
    iso = tmp_path / "build" / "freeside-live.iso"
    disk = tmp_path / "build" / "disk.img"
    iso.write_text("iso", encoding="utf-8")
    disk.write_text("disk", encoding="utf-8")

    LiveIsoArtifact(cfg).clean()
    assert not iso.exists()
    assert disk.exists()

    LiveIsoArtifact(cfg).clean(include_disk=True)
    assert not disk.exists()

    cfg_dev = _make_cfg(tmp_path, disk="/dev/sdz99")
    iso.write_text("iso", encoding="utf-8")
    LiveIsoArtifact(cfg_dev).clean(include_disk=True)
    assert not iso.exists()


def test_project_registry_profiles_and_clean(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    (tmp_path / "straylight").mkdir()
    (tmp_path / "fstools").mkdir()
    (tmp_path / "installer").mkdir()
    (tmp_path / "installer" / ".pytest_cache").mkdir()

    reg = ProjectRegistry(cfg)
    assert isinstance(reg.require("straylight"), RustProject)
    assert isinstance(reg.require("fstools"), PythonPexProject)
    assert reg.require("straylight").lint_commands() == [
        ("cargo fmt", ["cargo", "fmt", "--check"]),
        ("cargo clippy", ["cargo", "clippy", "--all-targets", "--", "-D", "warnings"]),
    ]
    assert reg.require("straylight").test_commands() == [("cargo test", ["cargo", "test"])]

    py_proj = PythonProject(cfg, RepoConfig(name="wintermute", kind="python", path="wintermute", repo="wintermute"), tmp_path / "wintermute")
    assert py_proj.lint_commands() == [("ruff check", ["uvx", "ruff", "check", "."])]
    assert py_proj.test_commands() == [("pytest", ["uv", "run", "--all-groups", "pytest"])]

    ws = Workspace(cfg)
    ws.clean("installer", yes=True)
    assert not (tmp_path / "installer" / ".pytest_cache").exists()


def test_clean_guardrails_required_target_dry_run_confirm(tmp_path: Path):
    from click.testing import CliRunner

    cfg = _make_cfg(tmp_path)
    cache_dir = tmp_path / "installer" / ".pytest_cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "state").write_text("cached", encoding="utf-8")

    runner = CliRunner()

    # Bare `rig clean` requires an explicit target
    res_missing = runner.invoke(main, ["--workspace", str(cfg.workspace_root), "clean"])
    assert res_missing.exit_code == 2
    assert cache_dir.exists()

    # `--dry-run` previews paths and sizes without deleting
    res_dry = runner.invoke(
        main, ["--workspace", str(cfg.workspace_root), "clean", "installer", "--dry-run"]
    )
    assert res_dry.exit_code == 0
    assert "Clean plan for 'installer'" in res_dry.output
    assert cache_dir.exists()

    # Non-interactive without `--yes` refuses with exit code 2
    res_nonint = runner.invoke(
        main, ["--workspace", str(cfg.workspace_root), "--non-interactive", "clean", "installer"]
    )
    assert res_nonint.exit_code == 2
    assert cache_dir.exists()

    # `--yes` deletes the target
    res_yes = runner.invoke(
        main, ["--workspace", str(cfg.workspace_root), "clean", "installer", "--yes"]
    )
    assert res_yes.exit_code == 0
    assert not cache_dir.exists()


def test_clean_packages_old_dry_run_and_validation(tmp_path: Path, monkeypatch):
    import subprocess as sp
    from click.testing import CliRunner

    cfg = _make_cfg(tmp_path)
    (cfg.packages_dir / "fish").mkdir(parents=True)
    (cfg.packages_dir / "fish" / "package.manifest").write_text(
        '[package]\nname = "fish"\nversion = "4.10.0"\ndescription = "fish"\ngroup = "system"\n',
        encoding="utf-8",
    )
    cfg.output_dir.mkdir(parents=True)
    cur_tb = cfg.output_dir / "fish-4.10.0-1.tar.gz"
    old_tb = cfg.output_dir / "fish-4.9.3-1.tar.gz"
    orphan_tb = cfg.output_dir / "removed-1.0.0-1.tar.gz"
    cur_tb.write_bytes(b"current")
    old_tb.write_bytes(b"old")
    orphan_tb.write_bytes(b"orphan")

    # Point fstools import at real workspace fstools/src
    real_fstools_src = Path(__file__).resolve().parents[2] / "fstools" / "src"
    (tmp_path / "fstools").mkdir(parents=True, exist_ok=True)
    (tmp_path / "fstools" / "src").symlink_to(real_fstools_src)

    runner = CliRunner()

    # --old is rejected for non-packages targets
    res_bad = runner.invoke(
        main, ["--workspace", str(cfg.workspace_root), "clean", "sandbox", "--old"]
    )
    assert res_bad.exit_code != 0

    # --dry-run previews only old/orphaned tarballs and keeps all files
    res_dry = runner.invoke(
        main, ["--workspace", str(cfg.workspace_root), "clean", "packages", "--old", "--dry-run"]
    )
    assert res_dry.exit_code == 0, res_dry.output
    assert "fish-4.9.3-1.tar.gz" in res_dry.output
    assert "removed-1.0.0-1.tar.gz" in res_dry.output
    assert "fish-4.10.0-1.tar.gz" not in res_dry.output
    assert cur_tb.exists() and old_tb.exists() and orphan_tb.exists()

    # --yes deletes only the old/orphaned tarballs via run0 -- rm -f
    removed: list[str] = []

    def fake_run(cmd, *args, **kwargs):
        if cmd[:4] == ["run0", "--", "rm", "-f"]:
            for item in cmd[4:]:
                removed.append(item)
                Path(item).unlink(missing_ok=True)
        return sp.CompletedProcess(cmd, 0)

    monkeypatch.setattr("rig.artifacts.packages.subprocess.run", fake_run)

    res_yes = runner.invoke(
        main, ["--workspace", str(cfg.workspace_root), "clean", "packages", "--old", "--yes"]
    )
    assert res_yes.exit_code == 0, res_yes.output
    assert cur_tb.exists()
    assert not old_tb.exists()
    assert not orphan_tb.exists()
    assert sorted(Path(p).name for p in removed) == [
        "fish-4.9.3-1.tar.gz",
        "removed-1.0.0-1.tar.gz",
    ]


def test_resolve_build_target_and_default_all_ci(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    (tmp_path / "straylight").mkdir()
    (tmp_path / "fstools").mkdir()
    (tmp_path / "installer").mkdir()
    ws = Workspace(cfg)

    assert ws.resolve_build_target(None) == ("all", "all")
    assert ws.resolve_build_target("tools") == ("tools", "tools")
    assert ws.resolve_build_target("sandbox") == ("sandbox", "sandbox")
    assert ws.resolve_build_target("live") == ("live-iso", "live-iso")
    assert ws.resolve_build_target("live-iso") == ("live-iso", "live-iso")
    assert ws.resolve_build_target(None, outdated=True) == ("outdated", "outdated")
    assert ws.resolve_build_target("straylight") == ("tool", "straylight")
    assert ws.resolve_build_target(None, pkg="zlib") == ("pkg", "zlib")
    assert ws.resolve_build_target(None, pkg="straylight") == ("pkg", "straylight")
    assert ws.resolve_build_target(None, pkg_group="base") == ("group", "base")
    assert ws.resolve_build_target(None, dependents="openssl") == ("dependents", "openssl")

    with pytest.raises(ValueError):
        ws.resolve_build_target("stale")
    with pytest.raises(ValueError):
        ws.resolve_build_target("nonexistent")
    with pytest.raises(ValueError):
        ws.resolve_build_target(None, pkg="zlib", pkg_group="base")
    with pytest.raises(ValueError, match="Cannot combine"):
        ws.resolve_build_target("tools", pkg="zlib")

    ci_targets = ws.projects.resolve_ci_targets()
    assert {p.name for p in ci_targets} == {"straylight", "fstools", "installer"}


def test_mcp_tool_registry_flags(tmp_path: Path):
    import json

    cfg = _make_cfg(tmp_path)
    registry = export_tool_registry(main, cfg)
    assert json.loads(json.dumps(registry))["version"] == 1
    by_id = {c["id"]: c for c in registry["commands"]}
    assert "schema" not in main.commands
    assert "plan" not in main.commands
    assert "setup" not in main.commands
    assert "sandbox" not in main.commands
    assert "live" not in main.commands
    assert "pkg" not in main.commands
    assert "disk" not in main.commands
    assert "utils" in main.commands
    assert by_id["status"]["read_only"] is True
    assert by_id["utils pkg verify"]["read_only"] is True
    assert by_id["build"]["lock_scope"] == "pkg"
    assert by_id["build"]["auto_yes"] is True
    assert by_id["build"]["mcp_blocked"] is False
    build_params = {p["name"] for p in by_id["build"]["parameters"]}
    assert "no_tests" not in build_params
    assert "dry_run" in build_params
    assert "skip_live_iso" in build_params
    assert by_id["run"]["agent_allowed"] is False
    assert by_id["shell"]["agent_allowed"] is False
    assert by_id["clean"]["agent_allowed"] is False
    assert by_id["clean"]["mcp_blocked"] is True
    assert by_id["utils disk update-uki"]["auto_yes"] is False
    assert "git" not in main.commands
    assert "tag" in main.commands
    assert by_id["tag"]["agent_allowed"] is False
    assert by_id["utils workspace init"]["agent_allowed"] is False
    assert by_id["utils registry generate"]["agent_allowed"] is True
    assert by_id["utils registry pubkey"]["read_only"] is True
    assert by_id["utils registry serve"]["agent_allowed"] is False
    inspect_params = {p["name"] for p in by_id["utils disk inspect"]["parameters"]}
    assert "passphrase" not in inspect_params


def test_disk_subvol_injection_and_symlink_escape_rejected(tmp_path: Path):
    from rig.utils.disk import _resolve_confined_path, _validate_subvol

    assert _validate_subvol("@rootfs_gen0") == "@rootfs_gen0"
    for bad in ("@rootfs,rw", "@rootfs,exec", "../escape", "sub vol", ""):
        with pytest.raises(ValueError, match="Invalid Btrfs subvolume"):
            _validate_subvol(bad)

    mnt = tmp_path / "mnt"
    mnt.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    (mnt / "inside.txt").write_text("ok", encoding="utf-8")
    (mnt / "escape_link").symlink_to(outside)

    assert _resolve_confined_path(str(mnt), "/inside.txt") == (mnt / "inside.txt").resolve()
    with pytest.raises(ValueError, match="escapes mounted filesystem root"):
        _resolve_confined_path(str(mnt), "/escape_link")


def test_qemu_argv_escapes_commas_in_paths(tmp_path: Path):
    cfg = _make_cfg(tmp_path, disk="build/my,disk.img")
    argv = build_qemu_argv(cfg, installed=True)
    assert any("file=" in a and "my,,disk.img" in a for a in argv)


def test_dry_run_heavy_build_allowed_in_non_interactive(tmp_path: Path):
    from click.testing import CliRunner

    cfg = _make_cfg(tmp_path)
    fake_status = {
        "host_tools": {},
        "packages": {"fresh": [], "stale": [], "missing": []},
        "sandbox": {"state": "MISSING", "reasons": ["missing"]},
        "live": {"state": "MISSING", "reasons": ["missing"], "stale_inputs": [], "missing_inputs": []},
    }
    runner = CliRunner()
    with (
        patch("rig.workspace.Workspace.evaluate_status", return_value=fake_status),
        patch("rig.workspace.Workspace._load_package_groups", return_value={}),
    ):
        res = runner.invoke(main, ["--workspace", str(cfg.workspace_root), "--non-interactive", "--dry-run", "build", "sandbox"])
        res_sub = runner.invoke(main, ["--workspace", str(cfg.workspace_root), "--non-interactive", "build", "sandbox", "--dry-run"])
    assert res.exit_code == 0
    assert "Plan (" in res.output
    assert res_sub.exit_code == 0
    assert "Plan (" in res_sub.output


def test_cli_build_skip_live_iso_dry_run_and_reject_live_iso(tmp_path: Path):
    from click.testing import CliRunner

    cfg = _make_cfg(tmp_path)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "STALE", "reasons": ["source changed"]},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": [], "stale": [], "missing": []},
        "sandbox": {"state": "STALE", "reasons": ["base changed"]},
        "live": {"state": "MISSING", "reasons": ["missing"], "stale_inputs": [], "missing_inputs": []},
    }
    runner = CliRunner()
    with (
        patch("rig.workspace.Workspace.evaluate_status", return_value=fake_status),
        patch(
            "rig.workspace.Workspace._load_package_groups",
            return_value={"straylight": "system"},
        ),
    ):
        res = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "build", "--skip-live-iso", "--dry-run"],
        )
        res_bad = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "build", "live-iso", "--skip-live-iso"],
        )

    assert res.exit_code == 0
    assert "Plan (" in res.output
    assert "straylight" in res.output
    assert "sandbox-root.tgz" in res.output
    assert "live_iso" not in res.output

    assert res_bad.exit_code != 0
    assert isinstance(res_bad.exception, ValueError)


def test_cli_build_respects_config_skip_live_iso_default_and_overrides(tmp_path: Path):
    from click.testing import CliRunner

    cfg = _make_cfg(tmp_path)
    (cfg.workspace_root / "freeside.local.toml").write_text(
        "[live]\nskip_live_iso = true\n",
        encoding="utf-8",
    )
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": [], "stale": [], "missing": ["freeside-installer"]},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {
            "state": "MISSING",
            "reasons": ["missing"],
            "stale_inputs": [],
            "missing_inputs": ["freeside-installer"],
        },
    }
    runner = CliRunner()
    with (
        patch("rig.workspace.Workspace.evaluate_status", return_value=fake_status),
        patch(
            "rig.workspace.Workspace._load_package_groups",
            return_value={"freeside-installer": "live-image"},
        ),
    ):
        res_default = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "build", "--dry-run"],
        )
        res_no_skip = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "build", "--no-skip-live-iso", "--dry-run"],
        )
        res_explicit_live = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "build", "live-iso", "--dry-run"],
        )

    assert res_default.exit_code == 0
    assert "UP-TO-DATE" in res_default.output

    assert res_no_skip.exit_code == 0
    assert "live-image" in res_no_skip.output
    assert "live_iso" in res_no_skip.output

    assert res_explicit_live.exit_code == 0
    assert "live-image" in res_explicit_live.output
    assert "live_iso" in res_explicit_live.output


def test_cli_status_respects_config_skip_live_iso(tmp_path: Path):
    import json

    from click.testing import CliRunner

    cfg = _make_cfg(tmp_path)
    (cfg.workspace_root / "freeside.local.toml").write_text(
        "[live]\nskip_live_iso = true\n",
        encoding="utf-8",
    )
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {
            "fresh": ["musl"],
            "stale": [],
            "missing": ["freeside-installer"],
        },
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {
            "state": "MISSING",
            "reasons": ["artifact does not exist"],
            "stale_inputs": [],
            "missing_inputs": ["freeside-installer"],
        },
    }
    runner = CliRunner()
    with (
        patch("rig.workspace.Workspace.evaluate_status", return_value=fake_status),
        patch(
            "rig.workspace.Workspace._load_package_groups",
            return_value={"musl": "base", "freeside-installer": "live-image"},
        ),
        patch("rig.cli.commands.collect_git_status", return_value=[]),
    ):
        res_text = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "status"],
        )
        res_json = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "status", "--json"],
        )

    assert res_text.exit_code == 0
    assert "pkg: base      UP-TO-DATE (1 built)" in res_text.output
    assert "pkg: live-image SKIPPED (1 skipped)" in res_text.output
    assert "Live ISO       SKIPPED (skipped via [live].skip_live_iso)" in res_text.output
    assert "missing:" not in res_text.output

    assert res_json.exit_code == 0
    data = json.loads(res_json.output)
    assert data["packages"]["missing"] == []
    assert data["packages"]["skipped"] == ["freeside-installer"]
    assert data["packages"]["skipped_groups"] == ["live-image"]
    assert data["live"]["state"] == "SKIPPED"


def test_cli_status_respects_workspace_exclude_groups(tmp_path: Path):
    import json

    from click.testing import CliRunner

    cfg = _make_cfg(tmp_path)
    (cfg.workspace_root / "freeside.local.toml").write_text(
        '[workspace]\nexclude_groups = ["server", "extra"]\n',
        encoding="utf-8",
    )
    fake_status = {
        "host_tools": {
            "straylight": {"state": "UP-TO-DATE", "reasons": []},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {
            "fresh": ["musl"],
            "stale": [],
            "missing": ["podman", "mise"],
        },
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    runner = CliRunner()
    with (
        patch("rig.workspace.Workspace.evaluate_status", return_value=fake_status),
        patch(
            "rig.workspace.Workspace._load_package_groups",
            return_value={"musl": "base", "podman": "server", "mise": "extra"},
        ),
        patch("rig.cli.commands.collect_git_status", return_value=[]),
    ):
        res_text = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "status"],
        )
        res_json = runner.invoke(
            main,
            ["--workspace", str(cfg.workspace_root), "status", "--json"],
        )

    assert res_text.exit_code == 0
    assert "pkg: base      UP-TO-DATE (1 built)" in res_text.output
    assert "pkg: server    SKIPPED (1 skipped)" in res_text.output
    assert "pkg: extra     SKIPPED (1 skipped)" in res_text.output
    assert "missing:" not in res_text.output

    assert res_json.exit_code == 0
    data = json.loads(res_json.output)
    assert data["packages"]["missing"] == []
    assert data["packages"]["skipped"] == ["mise", "podman"]
    assert data["packages"]["skipped_groups"] == ["extra", "server"]


def test_rust_build_does_not_run_cargo_test(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    repo_dir = tmp_path / "straylight"
    (repo_dir / "src").mkdir(parents=True)
    (repo_dir / "Cargo.toml").write_text("[package]\nname = \"straylight\"\nversion = \"0.1.0\"\n", encoding="utf-8")
    (repo_dir / "target" / "release").mkdir(parents=True)
    (repo_dir / "target" / "release" / "straylight").write_text("bin", encoding="utf-8")

    proj = RustProject(
        cfg,
        RepoConfig(name="straylight", kind="rust", path="straylight", repo="straylight", binaries=("straylight",)),
        repo_dir,
    )
    calls: list[list[str]] = []

    def fake_run_cmd(cmd, **kwargs):
        calls.append(cmd)

    with patch("rig.projects.profiles.rust.run_cmd", side_effect=fake_run_cmd):
        proj.build()

    assert calls == [["cargo", "build", "--release", "--bins"]]


def test_build_plan_live_propagates_host_tool_sync_to_reverse_dependents(tmp_path: Path):
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    fake_status = {
        "host_tools": {
            "straylight": {"state": "STALE", "reasons": ["source changed"]},
            "fstools": {"state": "UP-TO-DATE", "reasons": []},
            "installer": {"state": "UP-TO-DATE", "reasons": []},
        },
        "packages": {"fresh": ["straylight", "freeside-installer"], "stale": [], "missing": []},
        "sandbox": {"state": "UP-TO-DATE", "reasons": []},
        "live": {"state": "UP-TO-DATE", "reasons": [], "stale_inputs": [], "missing_inputs": []},
    }
    with (
        patch.object(ws, "evaluate_status", return_value=fake_status),
        patch.object(
            ws,
            "_load_package_groups",
            return_value={"straylight": "system", "freeside-installer": "live-image"},
        ),
        patch.object(
            ws,
            "_expand_reverse_dependents",
            side_effect=lambda pkgs: pkgs | ({"freeside-installer"} if "straylight" in pkgs else set()),
        ),
    ):
        steps = ws.plan("live-iso", explicit=True)

    assert [(s.kind, s.target, s.requires_confirm) for s in steps] == [
        ("host_tool", "straylight", False),
        ("package_group", "system", True),
        ("package_group", "live-image", True),
        ("live_iso", "build/freeside-live.iso", False),
    ]


def test_expand_reverse_dependents_collects_transitive_runtime_and_build_deps(tmp_path: Path):
    real_fstools_src = Path(__file__).resolve().parents[2] / "fstools" / "src"
    pkgs_dir = tmp_path / "packages"
    for name, rdeps, bdeps, group in [
        ("fstools", [], [], "system"),
        ("straylight", ["fstools"], [], "system"),
        ("freeside-installer", [], ["straylight"], "live-image"),
        ("unrelated", [], [], "system"),
    ]:
        pdir = pkgs_dir / name
        pdir.mkdir(parents=True)
        (pdir / "package.manifest").write_text(
            f'[package]\nname = "{name}"\nversion = "1.0.0"\ndescription = "x"\n'
            f"dependencies = {rdeps!r}\ngroup = \"{group}\"\n\n[build]\ndependencies = {bdeps!r}\n",
            encoding="utf-8",
        )

    (tmp_path / "fstools").symlink_to(real_fstools_src.parent)
    cfg = _make_cfg(tmp_path)
    ws = Workspace(cfg)
    assert ws._expand_reverse_dependents({"fstools"}) == {
        "fstools",
        "straylight",
        "freeside-installer",
    }
    assert ws._expand_reverse_dependents(set()) == set()
