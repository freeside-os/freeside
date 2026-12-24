"""Workspace bootstrap and multi-repo git management over ProjectRegistry."""

from __future__ import annotations

import subprocess
from pathlib import Path

import click

from fsdev.config import FsdevConfig
from fsdev.projects.registry import ProjectRegistry


def _iter_git_repos(cfg: FsdevConfig) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = [("workspace", cfg.workspace_root)]
    registry = ProjectRegistry(cfg)
    for proj in registry.all():
        if (proj.repo_dir / ".git").exists():
            out.append((proj.repo_cfg.path, proj.repo_dir))
    return out


def setup_workspace(
    cfg: FsdevConfig,
    *,
    only: tuple[str, ...] = (),
    include_bootstrap: bool = False,
) -> None:
    cfg.build_dir.mkdir(parents=True, exist_ok=True)
    selected = set(only)
    registry = ProjectRegistry(cfg)
    for proj in registry.all():
        rc = proj.repo_cfg
        if selected and proj.name not in selected and rc.repo not in selected:
            continue
        if rc.optional and not include_bootstrap and proj.name not in selected:
            continue
        if proj.repo_dir.exists():
            click.echo(f"--> {rc.path} already exists. Skipping.")
            continue
        url = f"git@github.com:{cfg.workspace.org}/{rc.repo}.git"
        click.echo(f"--> Cloning {url} into {rc.path}...")
        subprocess.run(["git", "clone", url, str(proj.repo_dir)], check=True)


def git_status(cfg: FsdevConfig) -> None:
    for label, rdir in _iter_git_repos(cfg):
        click.echo(f"=== Repository: {label} ===")
        subprocess.run(["git", "-C", str(rdir), "status", "-sb"], check=True)
        click.echo("")


def git_diff(cfg: FsdevConfig) -> None:
    for label, rdir in _iter_git_repos(cfg):
        click.echo(f"=== Diff for: {label} ===")
        subprocess.run(["git", "-C", str(rdir), "diff", "--stat"], check=True)
        subprocess.run(["git", "-C", str(rdir), "diff"], check=True)
        click.echo("")


def git_pull(cfg: FsdevConfig) -> None:
    succeeded: list[str] = []
    failed: list[str] = []
    for label, rdir in _iter_git_repos(cfg):
        click.echo(f"=== Pulling: {label} ===")
        proc = subprocess.run(["git", "-C", str(rdir), "pull", "--ff-only"])
        if proc.returncode == 0:
            succeeded.append(label)
        else:
            failed.append(label)
        click.echo("")
    click.echo("=== Pull Summary ===")
    click.echo(f"✓ Succeeded ({len(succeeded)}): {' '.join(succeeded)}")
    if failed:
        click.secho(f"✗ Failed ({len(failed)}): {' '.join(failed)}", fg="red", err=True)
        raise SystemExit(1)


def git_tag(cfg: FsdevConfig, tag_name: str) -> None:
    repos = _iter_git_repos(cfg)
    for label, rdir in repos:
        res = subprocess.run(
            ["git", "-C", str(rdir), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        )
        if res.stdout.strip():
            raise RuntimeError(f"Repository {label!r} has uncommitted changes:\n{res.stdout}")

    for label, rdir in repos:
        click.echo(f"Tagging {label} with {tag_name}...")
        subprocess.run(["git", "-C", str(rdir), "tag", tag_name], check=True)
        subprocess.run(["git", "-C", str(rdir), "push", "origin", tag_name], check=True)
