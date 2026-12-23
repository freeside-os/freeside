"""Live ISO, QEMU execution, block-device safety guards, UKI update, and disk inspection."""

from __future__ import annotations

import os
import platform
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import click

from fsdev.config import FsdevConfig

_DEFAULT_ESP_OFFSET = 1048576
_CAT_LINE_LIMIT = 400


def resolve_disk_path(cfg: FsdevConfig, disk_override: str | None = None) -> Path:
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


def check_block_device_safe(path: Path, *, yes: bool = False, non_interactive: bool = False) -> None:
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
        if non_interactive or os.environ.get("FSDEV_NON_INTERACTIVE") == "1":
            raise SystemExit(2)
        if not click.confirm(f"Pass {path} read-write to QEMU?", default=False):
            raise SystemExit(1)


def ensure_file_disk(disk_path: Path, size: str) -> None:
    if is_block_device(disk_path) or str(disk_path).startswith("/dev/"):
        if not disk_path.exists():
            raise FileNotFoundError(f"Block device {disk_path} does not exist.")
        return
    if not disk_path.exists():
        disk_path.parent.mkdir(parents=True, exist_ok=True)
        click.echo(f"=== [live] Creating virtual disk image ({size}) at {disk_path} ===")
        subprocess.run(["qemu-img", "create", "-f", "raw", str(disk_path), size], check=True)


def build_qemu_argv(
    cfg: FsdevConfig,
    *,
    installed: bool = False,
    disk_override: str | None = None,
    memory_override: str | None = None,
) -> list[str]:
    q = cfg.live.qemu
    disk_path = resolve_disk_path(cfg, disk_override)
    iso_path = cfg.workspace_root / cfg.live.iso
    memory = memory_override or q.memory

    argv = ["qemu-system-x86_64"]
    if q.accel == "auto":
        sys_name = platform.system().lower()
        if sys_name == "linux":
            argv.append("-enable-kvm")
        elif sys_name == "darwin":
            argv.extend(["-accel", "hvf"])
    elif q.accel and q.accel != "none":
        if q.accel == "kvm":
            argv.append("-enable-kvm")
        else:
            argv.extend(["-accel", q.accel])

    argv.extend([
        "-M", "q35",
        "-cpu", "host",
        "-m", memory,
        "-smp", str(q.cpus),
        "-bios", q.ovmf,
        "-device", "ahci,id=sata",
        "-drive", f"file={disk_path},id=primary_disk,format=raw,if=none",
        "-device", f"ide-hd,bus=sata.0,drive=primary_disk,bootindex={'1' if installed else '2'}",
    ])

    if not installed:
        argv.extend([
            "-device", "qemu-xhci,id=xhci",
            "-drive", f"file={iso_path},id=usbkey,format=raw,if=none",
            "-device", "usb-storage,bus=xhci.0,drive=usbkey,removable=on,bootindex=1",
        ])

    net = q.network
    if net.mode == "none":
        argv.extend(["-nic", "none"])
    elif net.mode == "bridge":
        br = f",br={net.bridge}" if net.bridge else ""
        argv.extend(["-nic", f"bridge{br},model={net.model}"])
    else:
        fwd = "".join(f",hostfwd={rule}" for rule in net.hostfwd)
        argv.extend(["-nic", f"user,model={net.model}{fwd}"])

    if q.display == "nographic":
        argv.extend(["-nographic", "-serial", "mon:stdio"])
    else:
        argv.extend(["-display", q.display])

    argv.extend(q.extra_args)
    return argv


def live_run(
    cfg: FsdevConfig,
    *,
    installed: bool = False,
    disk_override: str | None = None,
    memory_override: str | None = None,
    yes: bool = False,
    non_interactive: bool = False,
) -> None:
    disk_path = resolve_disk_path(cfg, disk_override)
    is_blk = is_block_device(disk_path)
    if is_blk:
        check_block_device_safe(disk_path, yes=yes, non_interactive=non_interactive)
    else:
        ensure_file_disk(disk_path, cfg.live.disk_size)

    argv = build_qemu_argv(
        cfg,
        installed=installed,
        disk_override=disk_override,
        memory_override=memory_override,
    )
    if is_blk and not os.access(disk_path, os.R_OK | os.W_OK):
        argv = ["sudo", *argv]

    mode_label = "Installed System" if installed else "Live ISO"
    click.echo(f"=== [live] Starting QEMU VM ({mode_label}) ===")
    proc = subprocess.run(argv, cwd=str(cfg.workspace_root))
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)


def live_clean(cfg: FsdevConfig, *, disk_override: str | None = None) -> None:
    iso_path = cfg.workspace_root / cfg.live.iso
    meta_path = cfg.build_dir / "meta" / "live-info.toml"
    disk_path = resolve_disk_path(cfg, disk_override)

    if iso_path.exists():
        iso_path.unlink()
    if meta_path.exists():
        meta_path.unlink()

    if is_block_device(disk_path) or str(disk_path).startswith("/dev/"):
        click.secho(f"Skipping block device {disk_path} during clean.", fg="yellow")
    elif disk_path.exists():
        disk_path.unlink()


def live_update_uki(
    cfg: FsdevConfig,
    *,
    disk_override: str | None = None,
    yes: bool = False,
    non_interactive: bool = False,
) -> None:
    disk_path = resolve_disk_path(cfg, disk_override)
    if not disk_path.exists():
        raise FileNotFoundError(f"Disk image not found: {disk_path}")
    if is_block_device(disk_path):
        check_block_device_safe(disk_path, yes=yes, non_interactive=non_interactive)

    tarballs = sorted(
        cfg.output_dir.glob("linux-uki-*.tar.gz"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not tarballs:
        raise FileNotFoundError(f"No linux-uki-*.tar.gz found in {cfg.output_dir}")

    latest = tarballs[0]
    offset = get_esp_offset(disk_path)
    click.echo(f"=== [live] Extracting UKI from {latest.name} ===")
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
        env = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}
        img_spec = f"{disk_path}@@{offset}"
        subprocess.run(["mmd", "-i", img_spec, "::EFI/freeside"], env=env, stderr=subprocess.DEVNULL)
        subprocess.run(["mdel", "-i", img_spec, f"::EFI/freeside/{uki_name}"], env=env, stderr=subprocess.DEVNULL)
        subprocess.run(["mcopy", "-i", img_spec, str(efi_file), f"::EFI/freeside/{uki_name}"], env=env, check=True)
        subprocess.run(["mdel", "-i", img_spec, "::EFI/BOOT/BOOTX64.EFI"], env=env, stderr=subprocess.DEVNULL)
        subprocess.run(["mcopy", "-i", img_spec, str(efi_file), "::EFI/BOOT/BOOTX64.EFI"], env=env, check=True)
    click.echo("=== [live] UKI update complete! ===")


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
            ["sudo", "-n", "cryptsetup", "isLuks", cand], capture_output=True
        ).returncode == 0:
            return cand
    raise RuntimeError(f"No LUKS2 partition found on {disk_path}")


def _mount_btrfs_readonly(mapper_name: str, mnt_dir: str, *, subvol: str, mount_default: bool) -> None:
    opts = "ro,norecovery" if (mount_default or subvol == "default") else f"ro,norecovery,subvol={subvol}"
    if subprocess.run(["sudo", "-n", "mount", "-o", opts, f"/dev/mapper/{mapper_name}", mnt_dir], capture_output=True).returncode != 0:
        fallback = "ro" if (mount_default or subvol == "default") else f"ro,subvol={subvol}"
        subprocess.run(["sudo", "-n", "mount", "-o", fallback, f"/dev/mapper/{mapper_name}", mnt_dir], check=True)


def _run_mounted_inspect_action(action: str, mnt_dir: str, req_path: str) -> None:
    if action == "summary":
        subprocess.run(["sudo", "-n", "btrfs", "subvolume", "list", mnt_dir], check=True)
        subprocess.run(["sudo", "-n", "btrfs", "subvolume", "get-default", mnt_dir], check=True)
    elif action == "ls":
        subprocess.run(["ls", "-la", str(Path(mnt_dir) / req_path.lstrip("/"))], check=True)
    elif action == "cat":
        target = Path(mnt_dir) / req_path.lstrip("/")
        _echo_truncated(target.read_text(encoding="utf-8", errors="replace"))
    elif action == "find":
        target = Path(mnt_dir) / req_path.lstrip("/")
        subprocess.run(["find", str(target), "-maxdepth", "4"], check=True)
    else:
        raise ValueError(f"Unknown inspect action: {action!r}")


def live_inspect(
    cfg: FsdevConfig,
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
        has_sudo = subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0
        if action == "summary":
            subprocess.run(["sfdisk", "-l", str(disk_path)], check=True)
            offset = get_esp_offset(disk_path)
            if subprocess.run(["mdir", "-i", f"{disk_path}@@{offset}", "::/EFI"], env=mtools_env).returncode != 0:
                subprocess.run(["mdir", "-i", f"{disk_path}@@{offset}", "::/"], env=mtools_env)
            if not has_sudo:
                click.echo("=== [inspect] LUKS2 / Btrfs (skipped: passwordless sudo not available) ===")
                return

        if not has_sudo:
            raise RuntimeError("Passwordless sudo (sudo -n) is required for LUKS2/Btrfs inspection.")

        loop_dev = subprocess.check_output(
            ["sudo", "-n", "losetup", "--read-only", "--partscan", "--find", "--show", str(disk_path)],
            text=True,
        ).strip()
        luks_part = _find_luks_partition(loop_dev, disk_path)

        if action == "luks-dump":
            subprocess.run(["sudo", "-n", "cryptsetup", "luksDump", luks_part], check=True)
            return
        if action == "summary":
            subprocess.run(["sudo", "-n", "cryptsetup", "luksDump", luks_part], check=True)
            if not pw:
                click.echo("=== [inspect] Btrfs Subvolumes (skipped: no passphrase / LUKS_PASSPHRASE) ===")
                return

        if not pw:
            raise RuntimeError(f"Passphrase required for {action!r}.")
        subprocess.run(
            ["sudo", "-n", "cryptsetup", "open", "--readonly", "--key-file=-", luks_part, mapper_name],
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
            subprocess.run(["sudo", "-n", "umount", mnt_dir], capture_output=True)
            shutil.rmtree(mnt_dir, ignore_errors=True)
        if luks_opened:
            subprocess.run(["sudo", "-n", "cryptsetup", "close", mapper_name], capture_output=True)
        if loop_dev:
            subprocess.run(["sudo", "-n", "losetup", "-d", loop_dev], capture_output=True)
