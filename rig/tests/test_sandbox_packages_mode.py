"""Tests for [sandbox] config, packages mode planning, status, and straylight CLI forwarding."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from rig.artifacts.packages import PackagesArtifact
from rig.artifacts.sandbox import SandboxArtifact
from rig.config import LiveConfig, RigConfig, SandboxConfig, WorkspaceConfig, load_config
from rig.planner import PackageGraph, compute_plan


def _write_ws(root: Path, main_toml: str, local_toml: str | None = None) -> Path:
    (root / "freeside.toml").write_text(main_toml, encoding="utf-8")
    if local_toml is not None:
        (root / "freeside.local.toml").write_text(local_toml, encoding="utf-8")
    return root


def _make_cfg(tmp_path: Path, sandbox: SandboxConfig | None = None) -> RigConfig:
    return RigConfig(
        workspace_root=tmp_path,
        workspace=WorkspaceConfig(),
        repos={},
        live=LiveConfig(),
        sandbox=sandbox or SandboxConfig(),
    )


def test_sandbox_config_defaults_and_local_override(tmp_path: Path):
    ws = _write_ws(
        tmp_path,
        """
[workspace]
org = "freeside-os"

[sandbox]
mode = "tarball"
fetch_missing = false
""",
        local_toml="""
[sandbox]
mode = "packages"
fetch_missing = true
repo_url = "https://repo.freeside.os"
branch = "staging"
cache_dir = "build/custom-cache"
""",
    )
    cfg = load_config(ws)
    assert cfg.sandbox.mode == "packages"
    assert cfg.sandbox.fetch_missing is True
    assert cfg.sandbox.repo_url == "https://repo.freeside.os"
    assert cfg.sandbox.branch == "staging"
    assert cfg.sandbox_cache_dir == tmp_path / "build/custom-cache"


def test_sandbox_config_rejects_invalid_mode(tmp_path: Path):
    ws = _write_ws(
        tmp_path,
        """
[sandbox]
mode = "auto"
""",
    )
    with pytest.raises(ValueError, match="Invalid \\[sandbox\\]\\.mode"):
        load_config(ws)


def test_packages_artifact_forwards_sandbox_flags(tmp_path: Path):
    cfg = _make_cfg(
        tmp_path,
        SandboxConfig(
            mode="packages",
            fetch_missing=True,
            repo_url="https://repo.freeside.os",
            branch="main",
            cache_dir="build/cache/packages",
            public_key="a" * 64,
            keys_dir="keys",
            allow_unsigned=True,
            allow_insecure_http=True,
        ),
    )
    art = PackagesArtifact(cfg)
    captured: list[list[str]] = []

    def fake_run_cmd(cmd, **kwargs):
        captured.append(list(cmd))

    with (
        patch("rig.artifacts.packages.run0_cmd", side_effect=lambda c, env=None: list(c)),
        patch("rig.artifacts.packages.run_cmd", side_effect=fake_run_cmd),
    ):
        art.build(pkg="zlib", keep_sandbox=True, verbose=False)

    assert len(captured) == 1
    cmd = captured[0]
    assert "--sandbox-mode" in cmd
    assert cmd[cmd.index("--sandbox-mode") + 1] == "packages"
    assert "--fetch-missing=true" in cmd
    assert "--cache-dir" in cmd
    assert cmd[cmd.index("--cache-dir") + 1] == str(tmp_path / "build/cache/packages")
    assert "--repo-url" in cmd
    assert cmd[cmd.index("--repo-url") + 1] == "https://repo.freeside.os"
    assert "--branch" in cmd
    assert cmd[cmd.index("--branch") + 1] == "main"
    assert "--public-key" in cmd
    assert "--keys-dir" in cmd
    assert cmd[cmd.index("--keys-dir") + 1] == str(tmp_path / "keys")
    assert "--allow-unsigned=true" in cmd
    assert "--allow-insecure-http=true" in cmd
    assert "--keep-sandbox" in cmd


def test_packages_artifact_tarball_mode_explicitly_passes_tarball_and_false(tmp_path: Path):
    cfg = _make_cfg(tmp_path, SandboxConfig(mode="tarball", fetch_missing=False))
    art = PackagesArtifact(cfg)
    captured: list[list[str]] = []

    with (
        patch("rig.artifacts.packages.run0_cmd", side_effect=lambda c, env=None: list(c)),
        patch("rig.artifacts.packages.run_cmd", side_effect=lambda cmd, **kw: captured.append(list(cmd))),
    ):
        art.build(pkg="zlib", verbose=False)

    cmd = captured[0]
    assert cmd[cmd.index("--sandbox-mode") + 1] == "tarball"
    assert "--fetch-missing=false" in cmd
    assert "--cache-dir" not in cmd


def test_sandbox_status_packages_mode_local_vs_fetch_missing(tmp_path: Path):
    cfg_local = _make_cfg(tmp_path, SandboxConfig(mode="packages", fetch_missing=False))
    cfg_fetch = _make_cfg(tmp_path, SandboxConfig(mode="packages", fetch_missing=True))

    with (
        patch("rig.artifacts.sandbox.ensure_fstools_importable"),
        patch("fstools.pkg.resolve_dependencies", return_value=["musl", "clang"]),
        patch(
            "fstools.build_meta.evaluate_packages_status",
            return_value={"fresh": ["musl"], "stale": [], "missing": ["clang", "kitty"]},
        ),
    ):
        st_local = SandboxArtifact(cfg_local).status()
        assert st_local["state"] == "MISSING"
        assert st_local["mode"] == "packages"
        assert st_local["missing_inputs"] == ["clang"]

        st_fetch = SandboxArtifact(cfg_fetch).status()
        assert st_fetch["state"] == "UP-TO-DATE"
        assert st_fetch["mode"] == "packages"
        assert "fetch-missing" in st_fetch["reasons"][0]

    with (
        patch("rig.artifacts.sandbox.ensure_fstools_importable"),
        patch("fstools.pkg.resolve_dependencies", return_value=["musl", "clang"]),
        patch(
            "fstools.build_meta.evaluate_packages_status",
            return_value={"fresh": ["musl"], "stale": [("clang", "recipe changed")], "missing": []},
        ),
    ):
        st_fetch_stale = SandboxArtifact(cfg_fetch).status()
        assert st_fetch_stale["state"] == "STALE"
        assert st_fetch_stale["stale_inputs"] == [("clang", "recipe changed")]


def test_planner_packages_mode_skips_sandbox_tarball_step(tmp_path: Path):
    graph = PackageGraph(
        groups={"musl": "base", "clang": "builder", "kitty": "apps"},
        reverse_deps={"musl": {"clang", "kitty"}, "clang": set(), "kitty": set()},
    )
    status = {
        "host_tools": {},
        "packages": {"fresh": ["musl"], "stale": [("clang", "recipe changed")], "missing": []},
        "sandbox": {"state": "STALE", "reasons": ["1 sandbox package(s) stale"], "mode": "packages"},
        "live": {"state": "UP-TO-DATE", "reasons": []},
    }

    # packages mode + fetch_missing=False: rebuilds stale builder group, NO sandbox-root.tgz step
    cfg_local = _make_cfg(tmp_path, SandboxConfig(mode="packages", fetch_missing=False))
    steps = compute_plan("pkg", "kitty", cfg=cfg_local, status=status, graph=graph)
    assert [(s.kind, s.target) for s in steps] == [
        ("package_group", "builder"),
        ("package", "kitty"),
    ]

    # packages mode + fetch_missing=True with missing (not stale) base/builder: straight to kitty
    status_missing = {
        "host_tools": {},
        "packages": {"fresh": [], "stale": [], "missing": ["musl", "clang"]},
        "sandbox": {"state": "UP-TO-DATE", "reasons": ["packages mode (fetch-missing)"], "mode": "packages"},
        "live": {"state": "UP-TO-DATE", "reasons": []},
    }
    cfg_fetch = _make_cfg(tmp_path, SandboxConfig(mode="packages", fetch_missing=True))
    steps_fetch = compute_plan("pkg", "kitty", cfg=cfg_fetch, status=status_missing, graph=graph)
    assert [(s.kind, s.target) for s in steps_fetch] == [("package", "kitty")]

    # Explicit `rig build sandbox` still builds sandbox-root.tgz when missing
    steps_explicit_sb = compute_plan("sandbox", "sandbox", cfg=cfg_fetch, status=status_missing, graph=graph)
    assert ("sandbox", "sandbox-root.tgz") in [(s.kind, s.target) for s in steps_explicit_sb]
