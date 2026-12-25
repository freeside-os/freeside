"""Local package repository generation and HTTP registry server helpers."""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import click
from rich.console import Console

from rig.config import RigConfig
from rig.core.runner import run_cmd
from rig.core.ui import get_active_runner


def _require_registry_bin(cfg: RigConfig) -> Path:
    bin_path = cfg.build_dir / "straylight-registry"
    if not bin_path.is_file():
        raise click.ClickException(
            f"{bin_path} not found. Run 'rig build straylight' first."
        )
    return bin_path


def _require_profiles_toml(cfg: RigConfig) -> Path:
    profiles_path = cfg.workspace_root / "system" / "profiles.toml"
    if not profiles_path.is_file():
        raise click.ClickException(f"Profiles file not found: {profiles_path}")
    return profiles_path


def ensure_dev_keypair(
    cfg: RigConfig,
    *,
    keys_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Return an existing dev Ed25519 (key, pub) pair or generate one under build/repo-keys/."""
    kdir = keys_dir or (cfg.build_dir / "repo-keys")
    kdir.mkdir(parents=True, exist_ok=True)
    for key_path in sorted(kdir.glob("*.key")):
        pub_path = key_path.with_suffix(".pub")
        if pub_path.is_file():
            return key_path, pub_path

    bin_path = _require_registry_bin(cfg)
    run_cmd(
        [str(bin_path), "keygen", "--output-dir", str(kdir)],
        cwd=cfg.workspace_root,
        verbose=False,
        label="straylight-registry keygen",
    )
    for key_path in sorted(kdir.glob("*.key")):
        pub_path = key_path.with_suffix(".pub")
        if pub_path.is_file():
            return key_path, pub_path
    raise click.ClickException(f"straylight-registry keygen did not produce a keypair in {kdir}")


def get_dev_pubkey(
    cfg: RigConfig,
    *,
    keys_dir: Path | None = None,
) -> tuple[Path, str]:
    """Return (pub_path, pubkey_hex) for the workspace dev signing key."""
    _, pub_path = ensure_dev_keypair(cfg, keys_dir=keys_dir)
    return pub_path, pub_path.read_text(encoding="utf-8").strip()


def generate_local_repo(
    cfg: RigConfig,
    *,
    branch: str = "main",
    output_dir: Path | None = None,
    keys_dir: Path | None = None,
    no_copy: bool = False,
    verbose: bool = False,
) -> tuple[Path, Path]:
    """Generate and sign trees/ + branches/<branch>/head.toml from built package tarballs."""
    bin_path = _require_registry_bin(cfg)
    profiles_path = _require_profiles_toml(cfg)
    key_path, pub_path = ensure_dev_keypair(cfg, keys_dir=keys_dir)
    out_dir = output_dir or (cfg.build_dir / "repo")

    cmd = [
        str(bin_path),
        "generate",
        "--packages-dir",
        str(cfg.packages_dir),
        "--tarballs-dir",
        str(cfg.output_dir),
        "--profiles",
        str(profiles_path),
        "--output",
        str(out_dir),
        "--branch",
        branch,
        "--signing-key",
        str(key_path),
    ]
    if no_copy:
        cmd.append("--no-copy")

    t0 = time.monotonic()
    active = get_active_runner()
    status_msg = f"Generating signed repository metadata for '{branch}'..."
    if not verbose and active is None and sys.stdout.isatty():
        with Console().status(status_msg):
            run_cmd(
                cmd,
                cwd=cfg.workspace_root,
                env=cfg.straylight_env(),
                verbose=False,
                label="straylight-registry generate",
            )
    else:
        if active is None:
            click.echo(f"=== [rig] {status_msg} ===")
        run_cmd(
            cmd,
            cwd=cfg.workspace_root,
            env=cfg.straylight_env(),
            verbose=verbose,
            label="straylight-registry generate",
        )
    if active is None:
        elapsed = time.monotonic() - t0
        click.secho(f"✓ Generated repository metadata for '{branch}' ({elapsed:.1f}s)", fg="green")
    return out_dir, pub_path


def _detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("1.1.1.1", 80))
            return str(s.getsockname()[0])
    except OSError:
        return None


def serve_local_registry(
    cfg: RigConfig,
    *,
    listen: str = "0.0.0.0:8080",
    branch: str = "main",
    output_dir: Path | None = None,
    keys_dir: Path | None = None,
    admin_token: str = "dev",
    no_generate: bool = False,
    no_copy: bool = False,
    verbose: bool = False,
) -> None:
    """Ensure signed local repo metadata exists and run straylight-registry serve."""
    bin_path = _require_registry_bin(cfg)
    profiles_path = _require_profiles_toml(cfg)
    kdir = keys_dir or (cfg.build_dir / "repo-keys")
    out_dir = output_dir or (cfg.build_dir / "repo")

    head_file = out_dir / "branches" / branch / "head.toml"
    if not (no_generate and head_file.is_file()):
        generate_local_repo(
            cfg,
            branch=branch,
            output_dir=out_dir,
            keys_dir=kdir,
            no_copy=no_copy,
            verbose=verbose,
        )

    key_path, pub_path = ensure_dev_keypair(cfg, keys_dir=kdir)
    allowed_signers = kdir / "allowed_signers"
    allowed_signers.touch(exist_ok=True)

    port = listen.rsplit(":", 1)[-1] if ":" in listen else "8080"
    lan_ip = _detect_lan_ip()
    pub_val = pub_path.read_text(encoding="utf-8").strip()

    click.secho(f"=== Serving Freeside local registry on {listen} ===", fg="cyan", bold=True)
    click.echo(f"  Storage:    {out_dir}")
    click.echo(f"  QEMU URL:   http://10.0.2.2:{port}")
    if lan_ip:
        click.echo(f"  LAN URL:    http://{lan_ip}:{port}")
    click.echo(f"  Guest key:  /etc/freeside/keys/default/{pub_path.name}")
    click.echo(f"  Pubkey:     {pub_val}")
    click.echo("")

    cmd = [
        str(bin_path),
        "serve",
        "--storage-dir",
        str(out_dir),
        "--packages-repo",
        str(cfg.packages_dir),
        "--profiles",
        str(profiles_path),
        "--signing-key",
        str(key_path),
        "--authorized-builders",
        str(allowed_signers),
        "--listen",
        listen,
        "--admin-token",
        admin_token,
        "--static-read",
    ]
    try:
        proc = subprocess.run(cmd, cwd=str(cfg.workspace_root))
    except KeyboardInterrupt:
        return
    if proc.returncode not in (0, 130, -2):
        raise SystemExit(proc.returncode)
