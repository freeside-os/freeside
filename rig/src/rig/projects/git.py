"""Workspace bootstrap and multi-repo git management over ProjectRegistry."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from rig.config import RigConfig
from rig.core.ui import StepRunner, StepSkipped, render_git_diff, render_git_status
from rig.projects.base import Project
from rig.projects.registry import ProjectRegistry


def _iter_git_repos(cfg: RigConfig, repo: str | None = None) -> list[tuple[str, Path]]:
    registry = ProjectRegistry(cfg)
    if repo is not None:
        if repo in ("workspace", "."):
            return [("workspace", cfg.workspace_root)]
        for proj in registry.all():
            if repo in (proj.name, proj.repo_cfg.path, proj.repo_cfg.repo):
                if not proj.repo_dir.exists():
                    raise FileNotFoundError(f"Repository directory does not exist: {proj.repo_dir}")
                if not (proj.repo_dir / ".git").exists():
                    raise RuntimeError(
                        f"Repository {repo!r} is not a git repository: {proj.repo_dir}"
                    )
                return [(proj.repo_cfg.path, proj.repo_dir)]
        if repo == cfg.workspace_root.name:
            return [("workspace", cfg.workspace_root)]
        available = ["workspace", *(p.name for p in registry.all())]
        raise ValueError(f"Unknown repository {repo!r}. Expected one of: {', '.join(available)}")

    out: list[tuple[str, Path]] = [("workspace", cfg.workspace_root)]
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
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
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


def _parse_porcelain_entry(
    label: str,
    rel_path: str,
    is_root: bool,
    status_out: str,
    head_sha: str,
    error: str | None = None,
) -> dict[str, Any]:
    lines = status_out.splitlines()
    raw_branch = "unknown"
    branch = "unknown"
    tracking = ""
    ahead = 0
    behind = 0

    if lines and lines[0].startswith("## "):
        header = lines[0][3:].strip()
        raw_branch = _parse_branch_header(lines[0])
        if header.startswith("No commits yet on "):
            branch = header[len("No commits yet on ") :]
        elif "..." in header:
            branch_part, rest = header.split("...", 1)
            branch = branch_part.strip()
            tracking = rest.strip()
        else:
            branch = header.split(" ", 1)[0].strip()
        if m_a := _AHEAD_RE.search(header):
            ahead = int(m_a.group(1))
        if m_b := _BEHIND_RE.search(header):
            behind = int(m_b.group(1))
        files = lines[1:]
    else:
        files = lines

    staged_count = 0
    modified_count = 0
    untracked_count = 0
    changed_files: list[dict[str, str]] = []
    for line in files:
        if len(line) < 4:
            continue
        xy = line[:2]
        fpath = line[3:]
        if xy == "??":
            untracked_count += 1
        else:
            if xy[0] not in (" ", "?"):
                staged_count += 1
            if xy[1] not in (" ", "?"):
                modified_count += 1
        if len(changed_files) < 50:
            changed_files.append({"status": xy.strip() or "?", "path": fpath})

    total_changes = len(files)
    return {
        "label": label,
        "name": label,
        "rel_path": rel_path,
        "is_root": is_root,
        "branch": raw_branch,
        "branch_name": branch,
        "tracking": tracking,
        "ahead": ahead,
        "behind": behind,
        "head_sha": head_sha.strip(),
        "clean": total_changes == 0,
        "dirty": total_changes > 0,
        "staged_count": staged_count,
        "modified_count": modified_count,
        "untracked_count": untracked_count,
        "total_changes": total_changes,
        "files": files,
        "changed_files": changed_files,
        "error": error,
    }


def _fetch_repo(rdir: Path) -> str | None:
    """Best-effort `git fetch --quiet` without prompting for credentials."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        res = subprocess.run(
            ["git", "-C", str(rdir), "fetch", "--quiet"],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=env,
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "fetch timed out"
    except OSError as exc:
        return str(exc)
    if res.returncode != 0:
        return res.stderr.strip() or f"fetch exited {res.returncode}"
    return None


def collect_git_status(
    cfg: RigConfig,
    *,
    as_json: bool = False,
    repo: str | None = None,
    fetch: bool = False,
) -> list[dict[str, Any]]:
    """Collect git status entries for the workspace root and configured repos."""
    targets = _iter_git_repos(cfg, repo=repo)
    fetch_errors: dict[Path, str | None] = {}
    if fetch and targets:
        with ThreadPoolExecutor(max_workers=min(len(targets), 8)) as pool:
            futs = [(rdir, pool.submit(_fetch_repo, rdir)) for _, rdir in targets]
            for rdir, fut in futs:
                fetch_errors[rdir] = fut.result()

    entries: list[dict[str, Any]] = []
    for label, rdir in targets:
        is_root = rdir.resolve() == cfg.workspace_root.resolve()
        rel_path = "." if is_root else label
        display_name = (cfg.workspace_root.name or "workspace") if is_root else label
        try:
            res = subprocess.run(
                ["git", "-C", str(rdir), "status", "--porcelain=v1", "-b"],
                capture_output=True,
                text=True,
                check=False,
            )
            sha_res = subprocess.run(
                ["git", "-C", str(rdir), "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                check=False,
            )
            err = res.stderr.strip() if res.returncode != 0 else None
            sha = sha_res.stdout.strip() if sha_res.returncode == 0 else ""
            entry = _parse_porcelain_entry(
                label,
                rel_path,
                is_root,
                res.stdout,
                sha,
                error=err,
            )
            if fetch:
                entry["fetch_error"] = fetch_errors.get(rdir)
            if as_json:
                entry["name"] = display_name
                entry["branch"] = entry["branch_name"]
            entries.append(entry)
        except OSError as exc:
            entry = _parse_porcelain_entry(label, rel_path, is_root, "", "", error=str(exc))
            if fetch:
                entry["fetch_error"] = fetch_errors.get(rdir)
            if as_json:
                entry["name"] = display_name
                entry["branch"] = entry["branch_name"]
            entries.append(entry)
    return entries


def git_status(cfg: RigConfig, *, as_json: bool = False, repo: str | None = None) -> None:
    import json

    entries = collect_git_status(cfg, as_json=as_json, repo=repo)
    if as_json:
        print(json.dumps({"repos": entries}, indent=2))
        return
    render_git_status(entries)


def git_diff(cfg: RigConfig, *, repo: str | None = None, no_pager: bool = False) -> None:
    repos = _iter_git_repos(cfg, repo=repo)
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
    render_git_diff(diffs, total_repos=len(repos), pager=not no_pager)


def git_pull(cfg: RigConfig, *, verbose: bool = False, repo: str | None = None) -> None:
    repos = _iter_git_repos(cfg, repo=repo)
    with StepRunner(
        title="Pull",
        total=len(repos),
        verbose=verbose,
        log_dir=cfg.build_dir / "logs" / "rig",
        op_slug="pull",
    ) as runner:
        for label, rdir in repos:
            def _pull(d: Path = rdir, lbl: str = label) -> str:
                out = runner.run_subprocess(
                    ["git", "-C", str(d), "pull", "--ff-only"],
                    label=f"pull {lbl}",
                )
                return "already up to date" if "Already up to date." in out else "updated"

            runner.run_step(label, _pull, rerun_hint=f"rig pull {label}")
    runner.raise_on_failure()


def git_tag(cfg: RigConfig, tag_name: str, *, repo: str | None = None) -> None:
    repos = _iter_git_repos(cfg, repo=repo)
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
        title=f"Tag ({tag_name})",
        total=len(repos),
        verbose=False,
        log_dir=cfg.build_dir / "logs" / "rig",
        op_slug="tag",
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
