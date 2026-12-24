"""Python and Python-PEX project profiles (uv / pytest / ruff / pex)."""

from __future__ import annotations

import shutil
from pathlib import Path

from fsdev.config import read_pyproject_pex_meta
from fsdev.core.locks import build_lock
from fsdev.core.runner import (
    build_progress,
    compute_sha256,
    ensure_dir_writable,
    run_cmd,
    sync_manifest_checksum,
)
from fsdev.projects.base import Project


class PythonProject(Project):
    """Profile for standard uv-managed Python repositories (e.g. wintermute, fsdev)."""

    is_buildable = False

    def lint_commands(self) -> list[tuple[str, list[str]]]:
        return [("ruff check", ["uvx", "ruff", "check", "."])]

    def test_commands(self) -> list[tuple[str, list[str]]]:
        return [("pytest", ["uv", "run", "--all-groups", "pytest"])]

    def clean_paths(self) -> list[Path]:
        if not self.exists():
            return []
        return [self.repo_dir / sub for sub in (".venv", ".pytest_cache", "dist") if (self.repo_dir / sub).exists()]

    def clean(self) -> None:
        if not self.exists():
            return
        for sub in (".venv", ".pytest_cache", "dist"):
            p = self.repo_dir / sub
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)


class PythonPexProject(PythonProject):
    """Profile for Python repositories packaged as host PEX executables (e.g. fstools, installer)."""

    is_buildable = True
    source_inputs = ("pyproject.toml", "uv.lock", "src")

    def expected_artifacts(self) -> list[Path]:
        assert self.cfg is not None
        if not (self.repo_dir / "pyproject.toml").is_file():
            return []
        _, entry = read_pyproject_pex_meta(self.repo_dir)
        return [self.cfg.build_dir / entry]

    def build(self, *, verbose: bool = False) -> None:
        assert self.cfg is not None
        ensure_dir_writable(self.cfg.build_dir)
        with build_progress(self.name, verbose=verbose):
            with build_lock(self.cfg.build_dir, "host"):
                dist_name, entry = read_pyproject_pex_meta(self.repo_dir)
                run_cmd(["uv", "sync"], cwd=self.repo_dir, verbose=verbose, strip_virtual_env=True)
                out_pex = self.cfg.build_dir / entry
                run_cmd(
                    [
                        "uvx",
                        "pex",
                        "--venv-repository",
                        ".venv",
                        "-c",
                        entry,
                        dist_name,
                        "--python-shebang",
                        "/usr/bin/env python3",
                        "-o",
                        str(out_pex),
                    ],
                    cwd=self.repo_dir,
                    verbose=verbose,
                    strip_virtual_env=True,
                )
                sync = self.repo_cfg.package_sync
                if sync and sync.mode == "binary":
                    pkg_dir = self.cfg.packages_dir / sync.pkg
                    dst_bin = pkg_dir / entry
                    shutil.copy2(out_pex, dst_bin)
                    sync_manifest_checksum(pkg_dir / "package.manifest", entry, compute_sha256(dst_bin))

                self.record_build()
