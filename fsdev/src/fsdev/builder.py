"""Host tool compilation, package manifest checksum syncing, and fstools/straylight delegation."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import click
from rich.console import Console

from fsdev.config import FsdevConfig, RepoConfig, read_pyproject_pex_meta
from fsdev.host_meta import record_host_tool_build
from fsdev.locks import build_lock


def _run(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    verbose: bool = False,
) -> None:
    if verbose:
        proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env)
        if proc.returncode != 0:
            raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}")
        return

    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if proc.returncode != 0:
        if proc.stdout:
            click.echo(proc.stdout.rstrip("\n"), err=True)
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}")


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sync_manifest_checksum(manifest_path: Path, filename: str, sha256: str) -> None:
    """Update the SHA256 checksum for a specific [[sources]] file entry in package.manifest."""
    text = manifest_path.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(file\s*=\s*"'
        + re.escape(filename)
        + r'"\s*\n\s*checksum\s*=\s*\{\s*algorithm\s*=\s*"sha256",\s*value\s*=\s*")[0-9a-f]{64}(")',
        re.MULTILINE,
    )
    new_text, count = pattern.subn(rf"\g<1>{sha256}\g<2>", text, count=1)
    if count != 1:
        raise ValueError(
            f"Could not find unique [[sources]] block for file={filename!r} in {manifest_path}"
        )
    manifest_path.write_text(new_text, encoding="utf-8")


def _ensure_build_dir_writable(build_dir: Path) -> None:
    build_dir.mkdir(parents=True, exist_ok=True)
    if not os.access(build_dir, os.W_OK):
        uid, gid = os.getuid(), os.getgid()
        subprocess.run(["sudo", "chown", f"{uid}:{gid}", str(build_dir)], check=False)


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
    archive_path.write_bytes(gz_proc.stdout)


def _resolve_manifest_version(manifest_path: Path) -> str:
    with open(manifest_path, "rb") as f:
        data = tomllib.load(f)
    ver = str(data.get("package", {}).get("version", "")).strip()
    if not ver:
        raise ValueError(f"Missing [package].version in {manifest_path}")
    return ver


def _build_rust_repo(
    cfg: FsdevConfig,
    rc: RepoConfig,
    repo_dir: Path,
    *,
    run_tests: bool,
    verbose: bool = False,
) -> None:
    if run_tests:
        _run(["cargo", "test"], cwd=repo_dir, verbose=verbose)
    _run(["cargo", "build", "--release", "--bins"], cwd=repo_dir, verbose=verbose)
    for binary in rc.binaries:
        dst = cfg.build_dir / binary
        if dst.exists():
            dst.unlink()
        shutil.copy2(repo_dir / "target" / "release" / binary, dst)

    if rc.package_sync and rc.package_sync.mode == "source-tarball":
        pkg_dir = cfg.packages_dir / rc.package_sync.pkg
        manifest_path = pkg_dir / "package.manifest"
        archive = rc.package_sync.archive or f"{rc.package_sync.pkg}-{_resolve_manifest_version(manifest_path)}.tar.gz"
        archive_path = pkg_dir / archive
        _create_deterministic_tarball(cfg.workspace_root, rc.path, archive_path)
        sync_manifest_checksum(manifest_path, archive, compute_sha256(archive_path))


def _build_python_pex_repo(
    cfg: FsdevConfig,
    rc: RepoConfig,
    repo_dir: Path,
    *,
    verbose: bool = False,
) -> None:
    dist_name, entry = read_pyproject_pex_meta(repo_dir)
    _run(["uv", "sync"], cwd=repo_dir, verbose=verbose)
    out_pex = cfg.build_dir / entry
    _run(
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
        cwd=repo_dir,
        verbose=verbose,
    )
    if rc.package_sync and rc.package_sync.mode == "binary":
        pkg_dir = cfg.packages_dir / rc.package_sync.pkg
        dst_bin = pkg_dir / entry
        shutil.copy2(out_pex, dst_bin)
        sync_manifest_checksum(pkg_dir / "package.manifest", entry, compute_sha256(dst_bin))


def build_host_repo(
    cfg: FsdevConfig,
    repo_name: str,
    *,
    run_tests: bool = True,
    verbose: bool = False,
) -> None:
    """Build a host tool repo (rust or python-pex), copy artifacts to build/, and sync package manifest."""
    _ensure_build_dir_writable(cfg.build_dir)
    t0 = time.monotonic()

    def _do_build() -> None:
        with build_lock(cfg.build_dir, "host"):
            rc = cfg.repos[repo_name]
            repo_dir = cfg.repo_dir(repo_name)
            if rc.kind == "rust":
                _build_rust_repo(cfg, rc, repo_dir, run_tests=run_tests, verbose=verbose)
            elif rc.kind == "python-pex":
                _build_python_pex_repo(cfg, rc, repo_dir, verbose=verbose)
            else:
                raise ValueError(f"Repository {repo_name!r} (kind={rc.kind!r}) is not a buildable host tool.")
            record_host_tool_build(cfg, repo_name)

    if not verbose and sys.stdout.isatty():
        with Console().status(f"Building {repo_name}..."):
            _do_build()
    else:
        click.echo(f"=== [fsdev] Building host tool: {repo_name} ===")
        _do_build()

    elapsed = time.monotonic() - t0
    click.secho(f"✓ Built {repo_name} ({elapsed:.1f}s)", fg="green")


def run_straylight_pkg_build(cfg: FsdevConfig, args: list[str], *, keep_sandbox: bool = False) -> None:
    straylight_bin = cfg.build_dir / "straylight"
    cmd = ["sudo", "-E", str(straylight_bin), "pkg", "build", *args]
    if keep_sandbox:
        cmd.append("--keep-sandbox")
    _run(cmd, cwd=cfg.workspace_root, env=cfg.straylight_env())


def run_fstools_cmd(cfg: FsdevConfig, args: list[str], *, use_sudo: bool = False) -> None:
    fstools_bin = cfg.build_dir / "fstools"
    if fstools_bin.is_file():
        base = [str(fstools_bin), *args]
    else:
        base = ["uv", "run", "--project", str(cfg.repo_dir("fstools")), "fstools", *args]

    if use_sudo:
        cmd = ["sudo", "env", "PEX_ROOT=/tmp/pex_build", "PEX_EMIT_WARNINGS=false", *base]
    else:
        cmd = base
    _run(cmd, cwd=cfg.workspace_root, env=cfg.straylight_env())
