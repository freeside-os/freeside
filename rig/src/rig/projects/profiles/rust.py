"""Rust project profile (Cargo)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from rig.core.locks import build_lock
from rig.core.runner import (
    build_progress,
    compute_sha256,
    ensure_dir_writable,
    run_cmd,
    sync_manifest_checksum,
)
from rig.projects.base import Project


def _resolve_manifest_version(manifest_path: Path) -> str:
    with open(manifest_path, "rb") as f:
        data = tomllib.load(f)
    ver = str(data.get("package", {}).get("version", "")).strip()
    if not ver:
        raise ValueError(f"Missing [package].version in {manifest_path}")
    return ver


def _create_deterministic_tarball(workspace_root: Path, rel_path: str, archive_path: Path) -> None:
    tar_cmd = [
        "tar",
        "--exclude=.git",
        "--exclude=target",
        "--exclude=.straylight",
        "--exclude=.cargo",
        "--sort=name",
        "--owner=0",
        "--group=0",
        "--numeric-owner",
        "--mtime=@0",
        "-cf",
        "-",
        "-C",
        str(workspace_root),
        rel_path,
    ]
    tar_proc = subprocess.run(tar_cmd, capture_output=True, check=True)
    gz_proc = subprocess.run(["gzip", "-n"], input=tar_proc.stdout, capture_output=True, check=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=archive_path.parent,
            prefix=f".{archive_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(gz_proc.stdout)
        os.replace(tmp_path, archive_path)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


class RustProject(Project):
    """Profile for Rust / Cargo repositories (e.g. straylight)."""

    is_buildable = True
    source_inputs = ("Cargo.toml", "Cargo.lock", "build.rs", "src")

    def expected_artifacts(self) -> list[Path]:
        assert self.cfg is not None
        return [self.cfg.build_dir / b for b in self.repo_cfg.binaries]

    def lint_commands(self) -> list[tuple[str, list[str]]]:
        return [
            ("cargo fmt", ["cargo", "fmt", "--check"]),
            ("cargo clippy", ["cargo", "clippy", "--all-targets", "--", "-D", "warnings"]),
        ]

    def test_commands(self) -> list[tuple[str, list[str]]]:
        return [("cargo test", ["cargo", "test"])]

    def build(self, *, verbose: bool = False) -> None:
        assert self.cfg is not None
        ensure_dir_writable(self.cfg.build_dir)
        with build_progress(self.name, verbose=verbose):
            with build_lock(self.cfg.build_dir, "host"):
                run_cmd(["cargo", "build", "--release", "--bins"], cwd=self.repo_dir, verbose=verbose)

                for binary in self.repo_cfg.binaries:
                    dst = self.cfg.build_dir / binary
                    if dst.exists():
                        dst.unlink()
                    shutil.copy2(self.repo_dir / "target" / "release" / binary, dst)

                sync = self.repo_cfg.package_sync
                if sync and sync.mode == "source-tarball":
                    pkg_dir = self.cfg.packages_dir / sync.pkg
                    manifest_path = pkg_dir / "package.manifest"
                    archive = sync.archive or f"{sync.pkg}-{_resolve_manifest_version(manifest_path)}.tar.gz"
                    archive_path = pkg_dir / archive
                    _create_deterministic_tarball(self.cfg.workspace_root, self.repo_cfg.path, archive_path)
                    sync_manifest_checksum(manifest_path, archive, compute_sha256(archive_path))
                    for old_archive in pkg_dir.glob(f"{sync.pkg}-*.tar.gz"):
                        if old_archive != archive_path and old_archive.is_file():
                            old_archive.unlink()

                self.record_build()

    def clean_paths(self) -> list[Path]:
        target_dir = self.repo_dir / "target"
        return [target_dir] if self.exists() and target_dir.exists() else []

    def clean(self) -> None:
        if self.exists():
            subprocess.run(["cargo", "clean"], cwd=str(self.repo_dir), check=False)
