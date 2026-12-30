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
        if self.cfg.sandbox.mode == "packages":
            from fstools.build_meta import evaluate_packages_status
            from fstools.pkg import resolve_dependencies

            required = set(resolve_dependencies({"base", "builder"}, str(self.cfg.packages_dir)))
            pkg_st = evaluate_packages_status(
                str(self.cfg.packages_dir),
                str(self.cfg.build_dir),
                str(self.cfg.output_dir),
            )
            stale_inputs = [(p, r) for p, r in pkg_st.get("stale", []) if p in required]
            missing_inputs = [p for p in pkg_st.get("missing", []) if p in required]
            reasons: list[str] = []
            if self.cfg.sandbox.fetch_missing:
                if stale_inputs:
                    reasons.append(f"packages mode · {len(stale_inputs)} local sandbox package(s) stale")
                    state = "STALE"
                else:
                    reasons.append("packages mode (fetch-missing)")
                    state = "UP-TO-DATE"
            else:
                if missing_inputs:
                    reasons.append(f"packages mode · {len(missing_inputs)} sandbox package(s) missing locally")
                if stale_inputs:
                    reasons.append(f"packages mode · {len(stale_inputs)} sandbox package(s) stale")
                if missing_inputs:
                    state = "MISSING"
                elif stale_inputs:
                    state = "STALE"
                else:
                    reasons.append("packages mode")
                    state = "UP-TO-DATE"
            return {
                "state": state,
                "reasons": reasons,
                "changed": [],
                "stale_inputs": stale_inputs,
                "missing_inputs": missing_inputs,
                "mode": "packages",
                "fetch_missing": self.cfg.sandbox.fetch_missing,
            }

        from fstools.build_meta import evaluate_sandbox_status

        res = evaluate_sandbox_status(
            str(self.cfg.packages_dir),
            str(self.cfg.build_dir),
            str(self.cfg.output_dir),
        )
        res["mode"] = "tarball"
        return res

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
