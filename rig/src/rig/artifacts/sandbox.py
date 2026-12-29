"""Compiler sandbox artifact (sandbox-root.tgz & systemd-nspawn interactive shell)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import click

from rig.artifacts.base import Artifact, ensure_fstools_importable
from rig.core.locks import build_lock
from rig.core.runner import run0_cmd
from rig.utils.pkg import run_fstools_cmd


class SandboxArtifact(Artifact):
    name = "sandbox"

    def status(self) -> dict[str, Any]:
        ensure_fstools_importable(self.cfg)
        from fstools.build_meta import evaluate_sandbox_status

        return evaluate_sandbox_status(
            str(self.cfg.packages_dir),
            str(self.cfg.build_dir),
            str(self.cfg.output_dir),
        )

    def build(self, *, verbose: bool = True) -> None:
        with build_lock(self.cfg.build_dir, "sandbox"):
            run_fstools_cmd(self.cfg, ["sandbox", "build"], verbose=verbose)

    def clean_paths(self) -> list[Path]:
        candidates = (
            self.cfg.build_dir / "sandbox",
            self.cfg.build_dir / "sandbox-root.tgz",
            self.cfg.build_dir / "meta" / "sandbox-info.toml",
        )
        return [p for p in candidates if p.exists()]

    def clean(self) -> None:
        subprocess.run(run0_cmd(["rm", "-rf", str(self.cfg.build_dir / "sandbox")]), check=False)
        for f in (
            self.cfg.build_dir / "sandbox-root.tgz",
            self.cfg.build_dir / "meta" / "sandbox-info.toml",
        ):
            if f.exists():
                f.unlink()

    def shell(self) -> None:
        sandbox_dir = self.cfg.build_dir / "sandbox"
        if not sandbox_dir.is_dir():
            raise click.ClickException("build/sandbox does not exist. Run 'rig build sandbox' first.")
        for sub in ("meta", "logs", "workspace", "packages"):
            (self.cfg.build_dir / sub).mkdir(parents=True, exist_ok=True)
        cmd = run0_cmd([
            "systemd-nspawn", "-D", str(sandbox_dir),
            "--bind-ro", f"{self.cfg.packages_dir}:/workspace/packages",
            "--bind", f"{self.cfg.build_dir / 'meta'}:/workspace/build/meta",
            "--bind", f"{self.cfg.build_dir / 'logs'}:/workspace/build/logs",
            "--bind", f"{self.cfg.build_dir / 'workspace'}:/workspace/build/workspace",
            "--bind", f"{self.cfg.output_dir}:/workspace/packages_output",
            "--as-pid2", "--register=no",
            "--setenv=STRAYLIGHT_PACKAGES_ROOT=/workspace/packages",
            "--setenv=STRAYLIGHT_BUILDER_ROOT=/workspace/build",
            "--setenv=STRAYLIGHT_BUILDER_OUTPUT_ROOT=/workspace/packages_output",
            "--setenv=PEX_EMIT_WARNINGS=false",
            "/bin/bash",
        ])
        subprocess.run(cmd, check=False)
        subprocess.run(run0_cmd(["rm", "-rf", str(sandbox_dir)]), check=False)
