"""Workspace bootstrap and multi-repo git management over ProjectRegistry."""

from __future__ import annotations

import subprocess
from pathlib import Path

import click

from rig.config import RigConfig
from rig.core.ui import StepRunner, StepSkipped
from rig.projects.base import Project
from rig.projects.registry import ProjectRegistry


def _iter_git_repos(cfg: RigConfig) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = [("workspace", cfg.workspace_root)]
    registry = ProjectRegistry(cfg)
    for proj in registry.all():
        if (proj.repo_dir / ".git").exists():
            out.append((proj.repo_cfg.path, proj.repo_dir))
    return out


def setup_workspace(
    cfg: RigConfig,
    *,
    only: tuple[str, ...] = (),
    include_bootstrap: bool = False,
    verbose: bool = False,
) -> None:
    cfg.build_dir.mkdir(parents=True, exist_ok=True)
    selected = set(only)
    registry = ProjectRegistry(cfg)
    targets: list[Project] = []
    for proj in registry.all():
        rc = proj.repo_cfg
        if selected and proj.name not in selected and rc.repo not in selected:
            continue
        if rc.optional and not include_bootstrap and proj.name not in selected:
            continue
        targets.append(proj)

    with StepRunner(
        title="Setup",
        total=len(targets),
        verbose=verbose,
        log_dir=cfg.build_dir / "logs" / "rig",
        op_slug="setup",
    ) as runner:
        for proj in targets:
            def _clone(p: Project = proj) -> str:
                if p.repo_dir.exists():
                    raise StepSkipped("already exists")
                url = f"git@github.com:{cfg.workspace.org}/{p.repo_cfg.repo}.git"
                runner.run_subprocess(
                    ["git", "clone", url, str(p.repo_dir)],
                    label=f"clone {p.repo_cfg.path}",
                )
                return "cloned"

            runner.run_step(proj.repo_cfg.path, _clone)
    runner.raise_on_failure()


def git_status(cfg: RigConfig) -> None:
    for label, rdir in _iter_git_repos(cfg):
        click.echo(f"=== Repository: {label} ===")
        subprocess.run(["git", "-C", str(rdir), "status", "-sb"], check=True)
        click.echo("")


def git_diff(cfg: RigConfig) -> None:
    for label, rdir in _iter_git_repos(cfg):
        click.echo(f"=== Diff for: {label} ===")
        subprocess.run(["git", "-C", str(rdir), "diff", "--stat"], check=True)
        subprocess.run(["git", "-C", str(rdir), "diff"], check=True)
        click.echo("")


def git_pull(cfg: RigConfig, *, verbose: bool = False) -> None:
    repos = _iter_git_repos(cfg)
    with StepRunner(
        title="Git Pull",
        total=len(repos),
        verbose=verbose,
        log_dir=cfg.build_dir / "logs" / "rig",
        op_slug="git-pull",
    ) as runner:
        for label, rdir in repos:
            def _pull(d: Path = rdir, lbl: str = label) -> str:
                out = runner.run_subprocess(
                    ["git", "-C", str(d), "pull", "--ff-only"],
                    label=f"pull {lbl}",
                )
                return "already up to date" if "Already up to date." in out else "updated"

            runner.run_step(label, _pull, rerun_hint="rig git pull")
    runner.raise_on_failure()


def git_tag(cfg: RigConfig, tag_name: str) -> None:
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
