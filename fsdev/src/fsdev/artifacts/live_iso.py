"""Live ISO artifact and strict QEMU VM runner."""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path
from typing import Any

import click

from fsdev.artifacts.base import Artifact, ensure_fstools_importable
from fsdev.config import FsdevConfig
from fsdev.core.locks import build_lock
from fsdev.core.runner import chown_to_user
from fsdev.utils.disk import (
    check_block_device_safe,
    ensure_file_disk,
    is_block_device,
    resolve_disk_path,
)
from fsdev.utils.pkg import run_fstools_cmd


def _qemu_escape_value(val: str) -> str:
    """Escape commas for QEMU key=value option strings."""
    return val.replace(",", ",,")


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
        "-drive", f"file={_qemu_escape_value(str(disk_path))},id=primary_disk,format=raw,if=none",
        "-device", f"ide-hd,bus=sata.0,drive=primary_disk,bootindex={'1' if installed else '2'}",
    ])

    if not installed:
        argv.extend([
            "-device", "qemu-xhci,id=xhci",
            "-drive", f"file={_qemu_escape_value(str(iso_path))},id=usbkey,format=raw,if=none",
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


class LiveIsoArtifact(Artifact):
    name = "live-iso"

    def status(self) -> dict[str, Any]:
        ensure_fstools_importable(self.cfg)
        from fstools.build_meta import evaluate_live_status

        return evaluate_live_status(
            str(self.cfg.packages_dir),
            str(self.cfg.build_dir),
            str(self.cfg.output_dir),
            groups=list(self.cfg.live.groups),
            image_path=str(self.cfg.workspace_root / self.cfg.live.iso),
        )

    def build(self, *, verbose: bool = True) -> None:
        with build_lock(self.cfg.build_dir, "live"):
            args = [
                "image",
                "build",
                "--packages-dir",
                str(self.cfg.packages_dir),
                "--build-dir",
                str(self.cfg.build_dir),
                "--output",
                str(self.cfg.workspace_root / self.cfg.live.iso),
            ]
            for grp in self.cfg.live.groups:
                args.extend(["--groups", grp])
            run_fstools_cmd(self.cfg, args, use_sudo=True, verbose=verbose)
            chown_to_user(self.cfg.workspace_root / self.cfg.live.iso)
            chown_to_user(self.cfg.build_dir / "meta" / "live-info.toml")

    def clean_paths(self, *, disk_override: str | None = None, include_disk: bool = False) -> list[Path]:
        iso_path = self.cfg.workspace_root / self.cfg.live.iso
        meta_path = self.cfg.build_dir / "meta" / "live-info.toml"
        disk_path = resolve_disk_path(self.cfg, disk_override)
        paths = [p for p in (iso_path, meta_path) if p.exists()]
        if include_disk and not (is_block_device(disk_path) or str(disk_path).startswith("/dev/")) and disk_path.exists():
            paths.append(disk_path)
        return paths

    def clean(self, *, disk_override: str | None = None, include_disk: bool = False) -> None:
        iso_path = self.cfg.workspace_root / self.cfg.live.iso
        meta_path = self.cfg.build_dir / "meta" / "live-info.toml"
        disk_path = resolve_disk_path(self.cfg, disk_override)

        if iso_path.exists():
            iso_path.unlink()
        if meta_path.exists():
            meta_path.unlink()

        if include_disk:
            if is_block_device(disk_path) or str(disk_path).startswith("/dev/"):
                click.secho(f"Skipping block device {disk_path} during clean.", fg="yellow")
            elif disk_path.exists():
                disk_path.unlink()

    def run(
        self,
        *,
        installed: bool = False,
        disk_override: str | None = None,
        memory_override: str | None = None,
        yes: bool = False,
        non_interactive: bool = False,
    ) -> None:
        disk_path = resolve_disk_path(self.cfg, disk_override)
        is_blk = is_block_device(disk_path)
        if is_blk:
            check_block_device_safe(disk_path, yes=yes, non_interactive=non_interactive)
        else:
            ensure_file_disk(disk_path, self.cfg.live.disk_size)

        argv = build_qemu_argv(
            self.cfg,
            installed=installed,
            disk_override=disk_override,
            memory_override=memory_override,
        )
        if is_blk and not os.access(disk_path, os.R_OK | os.W_OK):
            argv = ["sudo", *argv]

        mode_label = "Installed System" if installed else "Live ISO"
        click.echo(f"=== [live] Starting QEMU VM ({mode_label}) ===")
        proc = subprocess.run(argv, cwd=str(self.cfg.workspace_root))
        if proc.returncode != 0:
            raise SystemExit(proc.returncode)
