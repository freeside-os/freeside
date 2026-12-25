"""Unit tests for rig.utils.registry (ensure_dev_keypair, generate_local_repo, serve, pubkey)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import click
import pytest

from rig.config import load_config
from rig.utils.registry import (
    ensure_dev_keypair,
    generate_local_repo,
    get_dev_pubkey,
    serve_local_registry,
)


def _make_ws(tmp_path: Path):
    (tmp_path / "freeside.toml").write_text("[workspace]\norg = 'freeside-os'\n", encoding="utf-8")
    (tmp_path / "system").mkdir(parents=True, exist_ok=True)
    (tmp_path / "system" / "profiles.toml").write_text("[profiles.core]\npackages = []\n", encoding="utf-8")
    (tmp_path / "packages").mkdir(parents=True, exist_ok=True)
    (tmp_path / "build").mkdir(parents=True, exist_ok=True)
    return load_config(tmp_path)


def test_missing_registry_binary_raises_click_exception(tmp_path: Path):
    cfg = _make_ws(tmp_path)
    with pytest.raises(click.ClickException, match="rig build straylight"):
        ensure_dev_keypair(cfg)


def test_ensure_dev_keypair_generates_once_and_reuses(tmp_path: Path):
    cfg = _make_ws(tmp_path)
    (cfg.build_dir / "straylight-registry").write_text("bin", encoding="utf-8")

    calls: list[list[str]] = []

    def fake_run_cmd(cmd, **kwargs):
        calls.append(cmd)
        kdir = Path(cmd[cmd.index("--output-dir") + 1])
        (kdir / "dev123.key").write_text("priv\n", encoding="utf-8")
        (kdir / "dev123.pub").write_text("abcdef0123456789\n", encoding="utf-8")

    with patch("rig.utils.registry.run_cmd", side_effect=fake_run_cmd):
        key1, pub1 = ensure_dev_keypair(cfg)
        key2, pub2 = ensure_dev_keypair(cfg)

    assert len(calls) == 1
    assert calls[0][1] == "keygen"
    assert key1 == key2 and pub1 == pub2
    pub_path, pub_val = get_dev_pubkey(cfg)
    assert pub_path == pub1
    assert pub_val == "abcdef0123456789"


def test_generate_local_repo_and_serve_argv(tmp_path: Path):
    cfg = _make_ws(tmp_path)
    (cfg.build_dir / "straylight-registry").write_text("bin", encoding="utf-8")
    kdir = cfg.build_dir / "repo-keys"
    kdir.mkdir(parents=True, exist_ok=True)
    (kdir / "dev123.key").write_text("priv\n", encoding="utf-8")
    (kdir / "dev123.pub").write_text("pubhex\n", encoding="utf-8")

    gen_calls: list[list[str]] = []
    with patch("rig.utils.registry.run_cmd", side_effect=lambda cmd, **kw: gen_calls.append(cmd)):
        out_dir, pub_path = generate_local_repo(cfg, branch="main", no_copy=True)

    assert out_dir == cfg.build_dir / "repo"
    assert pub_path == kdir / "dev123.pub"
    assert len(gen_calls) == 1
    gcmd = gen_calls[0]
    assert gcmd[1] == "generate"
    assert "--packages-dir" in gcmd and str(cfg.packages_dir) in gcmd
    assert "--tarballs-dir" in gcmd and str(cfg.output_dir) in gcmd
    assert "--profiles" in gcmd and str(cfg.workspace_root / "system" / "profiles.toml") in gcmd
    assert "--output" in gcmd and str(out_dir) in gcmd
    assert "--signing-key" in gcmd and str(kdir / "dev123.key") in gcmd
    assert "--no-copy" in gcmd

    # Create head.toml so --no-generate skips generate_local_repo
    head_dir = out_dir / "branches" / "main"
    head_dir.mkdir(parents=True, exist_ok=True)
    (head_dir / "head.toml").write_text("latest_tree = 'abc'\n", encoding="utf-8")

    serve_cmds: list[list[str]] = []

    def fake_subproc(cmd, **kwargs):
        serve_cmds.append(cmd)
        return SimpleNamespace(returncode=0)

    with (
        patch("rig.utils.registry.run_cmd") as mock_gen,
        patch("rig.utils.registry.subprocess.run", side_effect=fake_subproc),
    ):
        serve_local_registry(cfg, listen="0.0.0.0:9090", no_generate=True)
        mock_gen.assert_not_called()

    assert len(serve_cmds) == 1
    scmd = serve_cmds[0]
    assert scmd[1] == "serve"
    assert "--static-read" in scmd
    assert "--listen" in scmd and "0.0.0.0:9090" in scmd
    assert "--admin-token" in scmd and "dev" in scmd
    assert (kdir / "allowed_signers").is_file()


def test_registry_pubkey_cmd_prints_key_id_and_key(tmp_path: Path):
    from click.testing import CliRunner

    from rig.cli.app import main

    cfg = _make_ws(tmp_path)
    kdir = cfg.build_dir / "repo-keys"
    kdir.mkdir(parents=True, exist_ok=True)
    (kdir / "dev123.key").write_text("priv\n", encoding="utf-8")
    (kdir / "dev123.pub").write_text("abcdef0123456789\n", encoding="utf-8")

    runner = CliRunner()
    res = runner.invoke(main, ["--workspace", str(cfg.workspace_root), "utils", "registry", "pubkey"])
    assert res.exit_code == 0
    assert "Key ID:     dev123" in res.output
    assert "Public Key: abcdef0123456789" in res.output

    res_path = runner.invoke(
        main, ["--workspace", str(cfg.workspace_root), "utils", "registry", "pubkey", "--path-only"]
    )
    assert res_path.exit_code == 0
    assert res_path.output.strip() == str(kdir / "dev123.pub")


def test_generate_local_repo_emits_progress_feedback(tmp_path: Path, capsys):
    cfg = _make_ws(tmp_path)
    (cfg.build_dir / "straylight-registry").write_text("bin", encoding="utf-8")
    kdir = cfg.build_dir / "repo-keys"
    kdir.mkdir(parents=True, exist_ok=True)
    (kdir / "dev123.key").write_text("priv\n", encoding="utf-8")
    (kdir / "dev123.pub").write_text("pubhex\n", encoding="utf-8")

    with patch("rig.utils.registry.run_cmd"):
        generate_local_repo(cfg, branch="main", no_copy=True)

    captured = capsys.readouterr()
    assert "Generating signed repository metadata for 'main'..." in captured.out
    assert "✓ Generated repository metadata for 'main'" in captured.out
