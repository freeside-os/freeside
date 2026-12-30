"""OS packages artifact (straylight pkg build, packages-info.toml)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from rig.artifacts.base import Artifact, ensure_fstools_importable
from rig.core.locks import build_lock
from rig.core.runner import run0_cmd, run_cmd


class PackagesArtifact(Artifact):
    name = "packages"

    def status(self, *, group: str | None = None) -> dict[str, Any]:
        ensure_fstools_importable(self.cfg)
        from fstools.build_meta import evaluate_packages_status

        return evaluate_packages_status(
            str(self.cfg.packages_dir),
            str(self.cfg.build_dir),
            str(self.cfg.output_dir),
            group=group,
        )

    def build(
        self,
        *,
        pkg: str | None = None,
        group: str | None = None,
        dependents_of: str | None = None,
        stale: bool = False,
        keep_sandbox: bool = False,
        verbose: bool = True,
    ) -> None:
        if pkg:
            args = ["--pkg", pkg]
        elif group:
            args = ["--group", group]
        elif dependents_of:
            args = ["--dependents", dependents_of]
        elif stale:
            args = ["--stale"]
        else:
            raise ValueError("Specify pkg, group, dependents_of, or stale=True.")

        straylight_bin = self.cfg.build_dir / "straylight"
        sb = self.cfg.sandbox
        base_cmd = [
            str(straylight_bin),
            "pkg",
            "build",
            *args,
            "--sandbox-mode",
            sb.mode,
            f"--fetch-missing={'true' if sb.fetch_missing else 'false'}",
        ]
        if sb.mode == "packages" and sb.fetch_missing:
            base_cmd.extend(["--cache-dir", str(self.cfg.sandbox_cache_dir)])
            if sb.repo_url:
                base_cmd.extend(["--repo-url", sb.repo_url])
            if sb.branch:
                base_cmd.extend(["--branch", sb.branch])
            if sb.public_key:
                base_cmd.extend(["--public-key", sb.public_key])
            if sb.keys_dir:
                kd = Path(sb.keys_dir)
                resolved_kd = kd if kd.is_absolute() else self.cfg.workspace_root / kd
                base_cmd.extend(["--keys-dir", str(resolved_kd)])
            if sb.allow_unsigned:
                base_cmd.append("--allow-unsigned=true")
            if sb.allow_insecure_http:
                base_cmd.append("--allow-insecure-http=true")
        if keep_sandbox:
            base_cmd.append("--keep-sandbox")
        cmd = run0_cmd(base_cmd, env=self.cfg.straylight_env_overrides())

        with build_lock(self.cfg.build_dir, "pkg"):
            run_cmd(
                cmd,
                cwd=self.cfg.workspace_root,
                env=self.cfg.straylight_env(),
                verbose=verbose,
            )

    def old_tarballs(self) -> list[Path]:
        """Return tarballs in output_dir that do not match any current package manifest version."""
        if not self.cfg.output_dir.is_dir():
            return []
        ensure_fstools_importable(self.cfg)
        from fstools.pkg import load_all_manifests

        manifests = load_all_manifests(str(self.cfg.packages_dir))
        expected = {f"{name}-{m.package.version}-1.tar.gz" for name, m in manifests.items()}
        return sorted(
            p
            for p in self.cfg.output_dir.iterdir()
            if p.is_file() and p.name.endswith(".tar.gz") and p.name not in expected
        )

    def clean_old(self, paths: list[Path] | None = None) -> None:
        targets = self.old_tarballs() if paths is None else paths
        if not targets:
            return
        subprocess.run(run0_cmd(["rm", "-f", *(str(p) for p in targets)]), check=True)

    def clean_paths(self) -> list[Path]:
        candidates = (
            self.cfg.output_dir,
            self.cfg.build_dir / "meta" / "packages-info.toml",
        )
        return [p for p in candidates if p.exists()]

    def clean(self) -> None:
        subprocess.run(run0_cmd(["rm", "-rf", str(self.cfg.output_dir)]), check=False)
        meta = self.cfg.build_dir / "meta" / "packages-info.toml"
        if meta.exists():
            meta.unlink()
