"""Workspace bootstrap and multi-repo git management over ProjectRegistry."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from rig.config import RigConfig
from rig.core.ui import StepRunner, StepSkipped, render_git_diff, render_git_status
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


_AHEAD_RE = re.compile(r"ahead (\d+)")
_BEHIND_RE = re.compile(r"behind (\d+)")


def _parse_branch_header(header: str) -> str:
    line = header.removeprefix("## ").strip()
    if line.startswith("No commits yet on "):
        branch = line.removeprefix("No commits yet on ") + " (init)"
        return branch
    head_part, _, track_part = line.partition(" [")
    branch = head_part.split("...", 1)[0]
    arrows: list[str] = []
    if track_part:
        if m := _AHEAD_RE.search(track_part):
            arrows.append(f"↑{m.group(1)}")
        if m := _BEHIND_RE.search(track_part):
            arrows.append(f"↓{m.group(1)}")
    return f"{branch} {' '.join(arrows)}".strip()


def git_status(cfg: RigConfig) -> None:
    entries: list[dict[str, Any]] = []
    for label, rdir in _iter_git_repos(cfg):
        res = subprocess.run(
            ["git", "-C", str(rdir), "status", "--porcelain=v1", "-b"],
            capture_output=True,
            text=True,
            check=True,
        )
        lines = res.stdout.splitlines()
        branch = _parse_branch_header(lines[0]) if lines else "unknown"
        files = lines[1:] if len(lines) > 1 else []
        entries.append(
            {
                "label": label,
                "branch": branch,
                "clean": len(files) == 0,
                "files": files,
            }
        )
    render_git_status(entries)


def git_diff(cfg: RigConfig) -> None:
    repos = _iter_git_repos(cfg)
    color_flag = "--color=always" if sys.stdout.isatty() else "--color=never"
    diffs: list[tuple[str, str, str]] = []
    for label, rdir in repos:
        stat = subprocess.run(
            ["git", "-C", str(rdir), "diff", color_flag, "--stat"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        patch = subprocess.run(
            ["git", "-C", str(rdir), "diff", color_flag],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        if stat.strip() or patch.strip():
            diffs.append((label, stat, patch))
    render_git_diff(diffs, total_repos=len(repos))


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

    with StepRunner(
        title=f"Git Tag ({tag_name})",
        total=len(repos),
        verbose=False,
        log_dir=cfg.build_dir / "logs" / "rig",
        op_slug="git-tag",
    ) as runner:
        for label, rdir in repos:
            def _tag_and_push(d: Path = rdir, lbl: str = label) -> str:
                runner.run_subprocess(["git", "-C", str(d), "tag", tag_name], label=f"tag {lbl}")
                runner.run_subprocess(
                    ["git", "-C", str(d), "push", "origin", tag_name],
                    label=f"push {lbl}",
                )
                return f"tagged {tag_name}"

            runner.run_step(label, _tag_and_push)
    runner.raise_on_failure()
