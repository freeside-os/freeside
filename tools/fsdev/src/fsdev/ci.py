"""Type-driven lint, test, and CI runner for Freeside repositories."""

from __future__ import annotations

import subprocess
from pathlib import Path

import click

from fsdev.config import FsdevConfig, RepoConfig, detect_single_repo


def _run_step(cmd: list[str], cwd: Path, label: str) -> None:
    import os

    click.secho(f"=== [ci] {label}: {' '.join(cmd)} ===", fg="cyan")
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    proc = subprocess.run(cmd, cwd=str(cwd), env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"{label} failed (exit {proc.returncode}): {' '.join(cmd)}")


def check_no_file_links(path: Path) -> None:
    """Fail if any markdown file contains a forbidden file:// link."""
    bad: list[str] = []
    for md in path.rglob("*.md"):
        if any(part in {".git", ".venv", "node_modules", "target"} for part in md.parts):
            continue
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for idx, line in enumerate(text.splitlines(), 1):
            if "file://" in line:
                bad.append(f"{md.relative_to(path)}:{idx}: {line.strip()}")
    if bad:
        raise RuntimeError("Forbidden file:// links found:\n" + "\n".join(bad))


def lint_commands_for(
    repo_cfg: RepoConfig,
    path: Path,
    cfg: FsdevConfig | None = None,
) -> list[tuple[str, list[str]]]:
    kind = repo_cfg.kind
    if kind == "rust":
        return [
            ("cargo fmt", ["cargo", "fmt", "--check"]),
            ("cargo clippy", ["cargo", "clippy", "--all-targets", "--", "-D", "warnings"]),
        ]
    if kind in ("python", "python-pex"):
        return [("ruff check", ["uvx", "ruff", "check", "."])]
    if kind == "packages":
        if cfg and (cfg.build_dir / "fstools").is_file():
            return [("pkg verify", [str(cfg.build_dir / "fstools"), "pkg", "verify", "--all"])]
        if cfg and cfg.repo_dir("fstools").is_dir():
            return [("pkg verify", ["uv", "run", "--project", str(cfg.repo_dir("fstools")), "fstools", "pkg", "verify", "--all"])]
        return [("pkg verify", ["uvx", "--from", "git+https://github.com/freeside-os/fstools.git", "fstools", "pkg", "verify", "--all"])]
    if kind == "meta":
        return [("yamllint", ["uvx", "yamllint", "-d", "{extends: relaxed, rules: {line-length: disable}}", "."])]
    return []


def test_commands_for(repo_cfg: RepoConfig) -> list[tuple[str, list[str]]]:
    if repo_cfg.kind == "rust":
        return [("cargo test", ["cargo", "test"])]
    if repo_cfg.kind in ("python", "python-pex"):
        return [("pytest", ["uv", "run", "--all-groups", "pytest"])]
    return []


def run_lint(repo_cfg: RepoConfig, path: Path, cfg: FsdevConfig | None = None) -> None:
    if repo_cfg.kind in ("docs", "meta"):
        check_no_file_links(path)
    for label, cmd in lint_commands_for(repo_cfg, path, cfg=cfg):
        _run_step(cmd, path, f"{repo_cfg.name} {label}")


def run_test(repo_cfg: RepoConfig, path: Path) -> None:
    cmds = test_commands_for(repo_cfg)
    if not cmds:
        click.echo(f"=== [ci] No test suite defined for {repo_cfg.name} (kind={repo_cfg.kind}) ===")
        return
    for label, cmd in cmds:
        _run_step(cmd, path, f"{repo_cfg.name} {label}")


def run_ci(repo_cfg: RepoConfig, path: Path, cfg: FsdevConfig | None = None) -> None:
    run_lint(repo_cfg, path, cfg=cfg)
    run_test(repo_cfg, path)


def resolve_ci_targets(
    cfg: FsdevConfig | None,
    *,
    repo: str | None = None,
    all_repos: bool = False,
    path: Path | None = None,
) -> list[tuple[RepoConfig, Path]]:
    if path is not None:
        target = path.resolve()
        if cfg is not None:
            for rc in cfg.repos.values():
                if cfg.repo_dir(rc.name).resolve() == target:
                    return [(rc, target)]
            if target == (cfg.workspace_root / "tools" / "fsdev").resolve():
                return [(RepoConfig(name="fsdev", kind="python", path="tools/fsdev", repo="freeside"), target)]
        return [(detect_single_repo(target), target)]

    if cfg is None:
        raise RuntimeError("No freeside.toml found; pass --path <dir> for standalone execution.")

    if repo == "fsdev":
        return [(RepoConfig(name="fsdev", kind="python", path="tools/fsdev", repo="freeside"), cfg.workspace_root / "tools" / "fsdev")]

    if all_repos:
        targets: list[tuple[RepoConfig, Path]] = []
        for rc in cfg.repos.values():
            rdir = cfg.repo_dir(rc.name)
            if rdir.is_dir():
                targets.append((rc, rdir))
        fsdev_dir = cfg.workspace_root / "tools" / "fsdev"
        if fsdev_dir.is_dir():
            targets.append((RepoConfig(name="fsdev", kind="python", path="tools/fsdev", repo="freeside"), fsdev_dir))
        return targets

    if repo:
        if repo not in cfg.repos:
            raise KeyError(f"Unknown repository {repo!r} in freeside.toml")
        rdir = cfg.repo_dir(repo)
        if not rdir.is_dir():
            raise FileNotFoundError(f"Repository directory does not exist: {rdir}")
        return [(cfg.repos[repo], rdir)]

    raise ValueError("Specify a repo name, --all, or --path <dir>.")
