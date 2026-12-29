"""Target disk / USB drive inspection, UKI updates, and block-device safety guards."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import click

from rig.config import RigConfig
from rig.core.runner import is_non_interactive, run0_cmd

_DEFAULT_ESP_OFFSET = 1048576
_CAT_LINE_LIMIT = 400
_VALID_SUBVOL_RE = re.compile(r"^[A-Za-z0-9_@./-]+$")


def resolve_disk_path(cfg: RigConfig, disk_override: str | None = None) -> Path:
    raw = disk_override or cfg.live.disk
    p = Path(raw)
    if p.is_absolute():
        return p
    return cfg.workspace_root / p


def is_block_device(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        return stat.S_ISBLK(path.stat().st_mode)
    except OSError:
        return False


def get_esp_offset(disk_path: Path) -> int:
    """Detect partition 1 start byte offset via sfdisk, defaulting to 1 MiB."""
    res = subprocess.run(["sfdisk", "-d", str(disk_path)], capture_output=True, text=True)
    for line in res.stdout.splitlines():
        if "1 :" in line or "1:" in line:
            for part in line.split(","):
                if "start=" in part:
                    val = part.split("start=")[1].strip()
                    if val.isdigit() and int(val) > 0:
                        return int(val) * 512
    return _DEFAULT_ESP_OFFSET


def _echo_truncated(text: str, limit: int = _CAT_LINE_LIMIT) -> None:
    lines = text.splitlines()
    click.echo("\n".join(lines[:limit]))
    if len(lines) > limit:
        click.echo(f"... [truncated: showing {limit} of {len(lines)} lines]")


def check_block_device_safe(
    path: Path,
    *,
    yes: bool = False,
    non_interactive: bool = False,
    action_prompt: str = "Pass {path} read-write to QEMU?",
) -> None:
    """Verify no partitions on a block device are mounted and confirm before RW access."""
    mp_res = subprocess.run(
        ["lsblk", "-no", "MOUNTPOINT", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if mp_res.returncode != 0:
        raise RuntimeError(f"Failed to inspect block device {path}: {mp_res.stderr.strip()}")

    mounted = [m.strip() for m in mp_res.stdout.splitlines() if m.strip()]
    if mounted:
        raise RuntimeError(
            f"Refusing to use block device {path}: mounted partition(s) detected at {', '.join(mounted)}"
        )

    info_res = subprocess.run(
        ["lsblk", "-dno", "NAME,MODEL,SIZE", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    desc = info_res.stdout.strip() or str(path)
    click.secho(f"Target disk is a physical block device: {desc}", fg="yellow", bold=True)
    if not yes:
        if is_non_interactive(non_interactive):
            raise SystemExit(2)
        if not click.confirm(action_prompt.format(path=path), default=False):
            raise SystemExit(1)


def ensure_file_disk(disk_path: Path, size: str) -> None:
    if is_block_device(disk_path) or str(disk_path).startswith("/dev/"):
        if not disk_path.exists():
            raise FileNotFoundError(f"Block device {disk_path} does not exist.")
        return
    if not disk_path.exists():
        disk_path.parent.mkdir(parents=True, exist_ok=True)
        click.echo(f"=== [disk] Creating virtual disk image ({size}) at {disk_path} ===")
        subprocess.run(["qemu-img", "create", "-f", "raw", str(disk_path), size], check=True)


def update_uki(
    cfg: RigConfig,
    *,
    disk_override: str | None = None,
    yes: bool = False,
    non_interactive: bool = False,
) -> None:
    disk_path = resolve_disk_path(cfg, disk_override)
    if not disk_path.exists():
        raise FileNotFoundError(f"Disk image not found: {disk_path}")
    if is_block_device(disk_path):
        check_block_device_safe(
            disk_path,
            yes=yes,
            non_interactive=non_interactive,
            action_prompt="Write updated UKI to physical block device {path}?",
        )

    tarballs = sorted(
        cfg.output_dir.glob("linux-uki-*.tar.gz"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not tarballs:
        raise FileNotFoundError(f"No linux-uki-*.tar.gz found in {cfg.output_dir}")

    latest = tarballs[0]
    offset = get_esp_offset(disk_path)
    click.echo(f"=== [disk] Extracting UKI from {latest.name} ===")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            ["tar", "-xzf", str(latest), "-C", tmp, "--wildcards", "*/usr/lib/kernel/*.efi"],
            check=True,
        )
        efis = list(Path(tmp).rglob("*.efi"))
        if not efis:
            raise FileNotFoundError(f"No .efi file found in {latest}")
        efi_file = efis[0]
        uki_name = efi_file.name
        size_mib = efi_file.stat().st_size / (1024 * 1024)
        env = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}
        img_spec = f"{disk_path}@@{offset}"
        subprocess.run(
            ["mmd", "-D", "s", "-i", img_spec, "::/EFI/freeside"],
            env=env,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["mcopy", "-D", "o", "-i", img_spec, str(efi_file), f"::/EFI/freeside/{uki_name}"],
            env=env,
            stdin=subprocess.DEVNULL,
            check=True,
        )
    click.echo(f"=== [disk] Updated ::/EFI/freeside/{uki_name} ({size_mib:.1f} MiB) in {disk_path} ===")


def _inspect_esp(disk_path: Path, action: str, req_path: str, mtools_env: dict[str, str]) -> None:
    offset = get_esp_offset(disk_path)
    img_spec = f"{disk_path}@@{offset}"
    if action == "esp-ls":
        subprocess.run(["mdir", "-i", img_spec, f"::{req_path.lstrip('/')}"], env=mtools_env, check=True)
    else:
        res = subprocess.run(
            ["mtype", "-i", img_spec, f"::{req_path.lstrip('/')}"],
            env=mtools_env,
            capture_output=True,
            text=True,
            check=True,
        )
        _echo_truncated(res.stdout)


def _find_luks_partition(loop_dev: str, disk_path: Path) -> str:
    candidates = [f"{loop_dev}p2", *sorted(str(p) for p in Path("/dev").glob(f"{Path(loop_dev).name}p*"))]
    for cand in candidates:
        if Path(cand).exists() and subprocess.run(
            run0_cmd(["cryptsetup", "isLuks", cand], non_interactive=True), capture_output=True
        ).returncode == 0:
            return cand
    raise RuntimeError(f"No LUKS2 partition found on {disk_path}")


def _validate_subvol(subvol: str) -> str:
    if not subvol or not _VALID_SUBVOL_RE.match(subvol) or ".." in Path(subvol).parts:
        raise ValueError(f"Invalid Btrfs subvolume name: {subvol!r}")
    return subvol


def _resolve_confined_path(mnt_dir: str, req_path: str) -> Path:
    root = Path(mnt_dir).resolve()
    target = (root / req_path.lstrip("/")).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Path {req_path!r} escapes mounted filesystem root.")
    return target


def _mount_btrfs_readonly(mapper_name: str, mnt_dir: str, *, subvol: str, mount_default: bool) -> None:
    safe_subvol = _validate_subvol(subvol)
    opts = "ro,norecovery" if (mount_default or safe_subvol == "default") else f"ro,norecovery,subvol={safe_subvol}"
    if subprocess.run(run0_cmd(["mount", "-o", opts, f"/dev/mapper/{mapper_name}", mnt_dir], non_interactive=True), capture_output=True).returncode != 0:
        fallback = "ro" if (mount_default or safe_subvol == "default") else f"ro,subvol={safe_subvol}"
        subprocess.run(run0_cmd(["mount", "-o", fallback, f"/dev/mapper/{mapper_name}", mnt_dir], non_interactive=True), check=True)


def _run_mounted_inspect_action(action: str, mnt_dir: str, req_path: str) -> None:
    if action == "summary":
        subprocess.run(run0_cmd(["btrfs", "subvolume", "list", mnt_dir], non_interactive=True), check=True)
        subprocess.run(run0_cmd(["btrfs", "subvolume", "get-default", mnt_dir], non_interactive=True), check=True)
    elif action == "ls":
        target = _resolve_confined_path(mnt_dir, req_path)
        subprocess.run(["ls", "-la", "--", str(target)], check=True)
    elif action == "cat":
        target = _resolve_confined_path(mnt_dir, req_path)
        _echo_truncated(target.read_text(encoding="utf-8", errors="replace"))
    elif action == "find":
        target = _resolve_confined_path(mnt_dir, req_path)
        subprocess.run(["find", str(target), "-maxdepth", "4"], check=True)
    else:
        raise ValueError(f"Unknown inspect action: {action!r}")


def inspect_disk(
    cfg: RigConfig,
    *,
    action: str = "summary",
    req_path: str = "/",
    subvol: str = "@rootfs_gen0",
    passphrase: str = "",
    disk_override: str | None = None,
) -> None:
    disk_path = resolve_disk_path(cfg, disk_override)
    if not disk_path.exists():
        raise FileNotFoundError(f"Disk image not found: {disk_path}")
    if ".." in Path(req_path).parts:
        raise ValueError(f"Invalid path {req_path!r}: '..' is not allowed.")

    pw = passphrase or os.environ.get("LUKS_PASSPHRASE", "")
    mtools_env = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}

    if action in ("esp-ls", "esp-cat"):
        _inspect_esp(disk_path, action, req_path, mtools_env)
        return

    loop_dev = ""
    mapper_name = f"freeside_inspect_{os.getpid()}"
    luks_opened = False
    mnt_dir: str | None = None

    try:
        has_priv = (
            os.geteuid() == 0
            or subprocess.run(["run0", "-n", "true"], capture_output=True).returncode == 0
        )
        if action == "summary":
            subprocess.run(["sfdisk", "-l", str(disk_path)], check=True)
            offset = get_esp_offset(disk_path)
            if subprocess.run(["mdir", "-i", f"{disk_path}@@{offset}", "::/EFI"], env=mtools_env).returncode != 0:
                subprocess.run(["mdir", "-i", f"{disk_path}@@{offset}", "::/"], env=mtools_env)
            if not has_priv:
                click.echo("=== [inspect] LUKS2 / Btrfs (skipped: non-interactive run0 not available) ===")
                return

        if not has_priv:
            raise RuntimeError("Non-interactive run0 (run0 -n) or root is required for LUKS2/Btrfs inspection.")

        loop_dev = subprocess.check_output(
            run0_cmd(["losetup", "--read-only", "--partscan", "--find", "--show", str(disk_path)], non_interactive=True),
            text=True,
        ).strip()
        luks_part = _find_luks_partition(loop_dev, disk_path)

        if action == "luks-dump":
            subprocess.run(run0_cmd(["cryptsetup", "luksDump", luks_part], non_interactive=True), check=True)
            return
        if action == "summary":
            subprocess.run(run0_cmd(["cryptsetup", "luksDump", luks_part], non_interactive=True), check=True)
            if not pw:
                click.echo("=== [inspect] Btrfs Subvolumes (skipped: no passphrase / LUKS_PASSPHRASE) ===")
                return

        if not pw:
            raise RuntimeError(f"Passphrase required for {action!r}.")
        subprocess.run(
            run0_cmd(["cryptsetup", "open", "--readonly", "--key-file=-", luks_part, mapper_name], non_interactive=True),
            input=pw,
            text=True,
            check=True,
        )
        luks_opened = True
        mnt_dir = tempfile.mkdtemp()
        _mount_btrfs_readonly(mapper_name, mnt_dir, subvol=subvol, mount_default=(action == "summary"))
        _run_mounted_inspect_action(action, mnt_dir, req_path)
    finally:
        if mnt_dir:
            subprocess.run(run0_cmd(["umount", mnt_dir], non_interactive=True), capture_output=True)
            shutil.rmtree(mnt_dir, ignore_errors=True)
        if luks_opened:
            subprocess.run(run0_cmd(["cryptsetup", "close", mapper_name], non_interactive=True), capture_output=True)
        if loop_dev:
            subprocess.run(run0_cmd(["losetup", "-d", loop_dev], non_interactive=True), capture_output=True)
