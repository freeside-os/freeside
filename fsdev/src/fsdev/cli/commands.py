"""Top-level verb commands delegating to Workspace, ProjectRegistry, and Artifacts."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Callable

import click

from fsdev.cli.app import cli_ctx, require_workspace
from fsdev.config import load_config
from fsdev.mcp.registry import tool_meta
from fsdev.projects.base import Project
from fsdev.projects.git import git_diff, git_pull, git_status, git_tag, setup_workspace
from fsdev.projects.registry import ProjectRegistry, resolve_standalone_ci_target
from fsdev.workspace import is_non_interactive


def _state_color(state: str) -> str:
    if state == "UP-TO-DATE":
        return "green"
    return "yellow" if state == "MISSING" else "red"


def _echo_artifact_status(label: str, st: dict, *, width: int = 14, indent: str = "") -> None:
    click.echo(f"{indent}{label:<{width}} ", nl=False)
    click.secho(st["state"], fg=_state_color(st["state"]), bold=True)
    for reason in st.get("reasons", []):
        click.echo(f"{indent}  - {reason}")


def _resolve_ci_projects(
    ctx: click.Context,
    *,
    repo: str | None,
    all_repos: bool,
    path: Path | None,
) -> list[Project]:
    cfg = cli_ctx(ctx).cfg
    if cfg is not None:
        return ProjectRegistry(cfg).resolve_ci_targets(
            repo=repo, all_repos=all_repos, path=path
        )
    if path is not None:
        return [resolve_standalone_ci_target(path)]
    raise RuntimeError("No freeside.toml found; pass --path <dir> for standalone execution.")


def _run_projects(
    op_name: str,
    projects: list[Project],
    runner: Callable[[Project], None],
    *,
    fail_fast: bool = False,
) -> None:
    if len(projects) <= 1 or fail_fast:
        for proj in projects:
            runner(proj)
        return

    passed: list[str] = []
    failed: list[tuple[str, str]] = []
    for proj in projects:
        try:
            runner(proj)
            passed.append(proj.name)
        except Exception as exc:
            click.secho(f"✗ {proj.name}: {exc}", fg="red", err=True)
            failed.append((proj.name, str(exc)))

    click.echo("")
    click.echo(f"=== {op_name} Summary ===")
    click.secho(
        f"✓ Passed ({len(passed)}): {', '.join(passed) if passed else 'none'}",
        fg="green",
    )
    if failed:
        click.secho(
            f"✗ Failed ({len(failed)}): {', '.join(n for n, _ in failed)}",
            fg="red",
            err=True,
        )
        for name, msg in failed:
            click.echo(f"  - {name}: {msg}", err=True)
        raise SystemExit(1)


def register_commands(main: click.Group) -> None:
    """Register all top-level verb commands and git subgroup on `main`."""

    @main.command(name="status")
    @click.argument("group_arg", required=False)
    @click.option("--group", "group_opt", default=None, help="Filter package status by group.")
    @click.option("-v", "--verbose", is_flag=True, help="Show all stale and missing items.")
    @click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def status_cmd(
        ctx: click.Context,
        group_arg: str | None,
        group_opt: str | None,
        verbose: bool,
        as_json: bool,
    ) -> None:
        """Show freshness status of host tools, packages, compiler sandbox, and Live ISO."""
        ws = require_workspace(ctx)
        group = group_opt or group_arg
        status = ws.evaluate_status(group=group)
        if as_json:
            click.echo(json.dumps(status, indent=2))
            return

        click.echo("Host tools:")
        for name, st in status["host_tools"].items():
            _echo_artifact_status(name, st, width=12, indent="  ")

        pkg = status["packages"]
        fresh_n = len(pkg["fresh"])
        stale_list = pkg["stale"]
        missing_list = pkg["missing"]
        pkg_label = f"Packages ({group}):" if group else "Packages:"
        click.echo(f"{pkg_label:<14} ", nl=False)
        if not stale_list and not missing_list:
            click.secho(f"UP-TO-DATE ({fresh_n} built)", fg="green", bold=True)
        else:
            click.secho(
                f"{fresh_n} fresh, {len(stale_list)} stale, {len(missing_list)} missing",
                fg="yellow" if not stale_list else "red",
                bold=True,
            )
            limit = len(stale_list) if verbose else 10
            for p_name, reason in stale_list[:limit]:
                click.echo(f"  - stale: {p_name} ({reason})")
            if missing_list:
                m_lim = len(missing_list) if verbose else 10
                click.echo(f"  - missing: {', '.join(missing_list[:m_lim])}")

        _echo_artifact_status("Sandbox:", status["sandbox"])
        _echo_artifact_status("Live ISO:", status["live"])

    @main.command(name="plan")
    @click.argument("target", required=False, default=None)
    @click.option("--pkg", "pkg_name", default=None, help="Plan building a specific OS package.")
    @click.option("--pkg-group", "pkg_group", default=None, help="Plan building an OS package group.")
    @click.option("--dependents", default=None, help="Plan reverse dependents of a package.")
    @click.option("--force", is_flag=True, help="Include forced host-tool rebuilds.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def plan_cmd(
        ctx: click.Context,
        target: str | None,
        pkg_name: str | None,
        pkg_group: str | None,
        dependents: str | None,
        force: bool,
    ) -> None:
        """Preview the minimal DAG rebuild plan (all, tools, sandbox, live-iso, stale, <tool>, --pkg, --pkg-group)."""
        ws = require_workspace(ctx)
        steps = ws.plan(
            target,
            pkg=pkg_name,
            pkg_group=pkg_group,
            dependents=dependents,
            force=force,
            explicit=True,
        )
        ws.execute_plan(steps, dry_run=True)

    @main.command(name="build")
    @click.argument("target", required=False, default=None)
    @click.option("--pkg", "pkg_name", default=None, help="Build a specific OS package inside the sandbox.")
    @click.option("--pkg-group", "pkg_group", default=None, help="Build all OS packages in a group.")
    @click.option("--dependents", default=None, help="Build all OS packages depending on PKG.")
    @click.option("--keep-sandbox", is_flag=True, help="Keep sandbox directory after package build.")
    @click.option("--no-tests", is_flag=True, help="Skip cargo test when building Rust host tools.")
    @click.option("--force", is_flag=True, help="Force host-tool rebuild even if up to date.")
    @click.option("-v", "--verbose", is_flag=True, help="Stream full build output instead of capturing.")
    @click.pass_context
    @tool_meta(
        read_only=False,
        affected_repos=("straylight", "fstools", "installer", "packages"),
        lock_scope="pkg",
        agent_allowed=True,
    )
    def build_cmd(
        ctx: click.Context,
        target: str | None,
        pkg_name: str | None,
        pkg_group: str | None,
        dependents: str | None,
        keep_sandbox: bool,
        no_tests: bool,
        force: bool,
        verbose: bool,
    ) -> None:
        """Build any target: all, tools, sandbox, live-iso, stale, <tool>, --pkg <name>, or --pkg-group <group>."""
        cli = cli_ctx(ctx)
        ws = require_workspace(ctx)
        kind, _ = ws.resolve_build_target(
            target, pkg=pkg_name, pkg_group=pkg_group, dependents=dependents
        )

        steps = ws.plan(
            target,
            pkg=pkg_name,
            pkg_group=pkg_group,
            dependents=dependents,
            force=force,
            explicit=True,
        )
        if (
            steps
            and not cli.dry_run
            and not cli.no_rebuild
            and kind in ("sandbox", "live-iso", "all")
            and is_non_interactive(cli.non_interactive)
            and not cli.yes
        ):
            click.secho(
                f"Refusing '{kind}' build in non-interactive mode without --yes.",
                fg="red",
                err=True,
            )
            raise SystemExit(2)

        flags = cli.plan_flags()
        flags["verbose"] = verbose or cli.verbose
        ws.execute_plan(steps, keep_sandbox=keep_sandbox, run_tests=not no_tests, **flags)

    @main.command(name="run")
    @click.option("--installed", is_flag=True, help="Boot the installed system on disk directly (skip Live ISO).")
    @click.option("--disk", default=None, help="Override disk file or block device path.")
    @click.option("--memory", default=None, help="Override QEMU memory (e.g. 4G).")
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=(), lock_scope="live", agent_allowed=False)
    def run_cmd(ctx: click.Context, installed: bool, disk: str | None, memory: str | None) -> None:
        """Ensure artifacts are fresh and boot QEMU (Live ISO or --installed)."""
        cli = cli_ctx(ctx)
        ws = require_workspace(ctx)
        if not installed:
            steps = ws.plan("live-iso", explicit=False)
            ws.execute_plan(steps, **cli.plan_flags())
        ws.live_iso.run(
            installed=installed,
            disk_override=disk,
            memory_override=memory,
            yes=cli.yes,
            non_interactive=cli.non_interactive,
        )

    @main.command(name="shell")
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=(), lock_scope="sandbox", agent_allowed=False)
    def shell_cmd(ctx: click.Context) -> None:
        """Start an interactive bash shell inside the compiler sandbox."""
        require_workspace(ctx).sandbox.shell()

    @main.command(name="clean")
    @click.argument("target", default="tools")
    @click.option("--disk", default=None, help="Override disk path for 'live'/'all' (block devices are never deleted).")
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=("straylight", "fstools", "installer", "wintermute"), agent_allowed=False)
    def clean_cmd(ctx: click.Context, target: str, disk: str | None) -> None:
        """Clean workspace artifacts: tools (default), sandbox, live, packages, all, or <project>."""
        require_workspace(ctx).clean(target, disk_override=disk)

    @main.command(name="lint")
    @click.argument("repo", required=False)
    @click.option("--all", "all_repos", is_flag=True, help="Run lint across all workspace repos (default when no repo is given).")
    @click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
    @click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def lint_cmd(ctx: click.Context, repo: str | None, all_repos: bool, path: Path | None, fail_fast: bool) -> None:
        """Run linter checks (defaults to all repos, or pass a repo name / --path)."""
        projects = _resolve_ci_projects(ctx, repo=repo, all_repos=all_repos, path=path)
        _run_projects("Lint", projects, lambda p: p.lint(verbose=True), fail_fast=fail_fast)

    @main.command(name="test")
    @click.argument("repo", required=False)
    @click.option("--all", "all_repos", is_flag=True, help="Run test suites across all workspace repos (default when no repo is given).")
    @click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
    @click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def test_cmd(ctx: click.Context, repo: str | None, all_repos: bool, path: Path | None, fail_fast: bool) -> None:
        """Run unit/integration tests (defaults to all repos, or pass a repo name / --path)."""
        projects = _resolve_ci_projects(ctx, repo=repo, all_repos=all_repos, path=path)
        _run_projects("Test", projects, lambda p: p.test(verbose=True), fail_fast=fail_fast)

    @main.command(name="ci")
    @click.argument("repo", required=False)
    @click.option("--all", "all_repos", is_flag=True, help="Run CI checks across all workspace repos (default when no repo is given).")
    @click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
    @click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def ci_cmd(ctx: click.Context, repo: str | None, all_repos: bool, path: Path | None, fail_fast: bool) -> None:
        """Run full CI verification (lint + test; defaults to all repos, or pass a repo name / --path)."""
        projects = _resolve_ci_projects(ctx, repo=repo, all_repos=all_repos, path=path)
        _run_projects("CI", projects, lambda p: p.ci(verbose=True), fail_fast=fail_fast)

    @main.command(name="setup")
    @click.option("--only", multiple=True, help="Clone only specified repo(s).")
    @click.option("--include-bootstrap", is_flag=True, help="Also clone optional bootstrap repository.")
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
    def setup_cmd(ctx: click.Context, only: tuple[str, ...], include_bootstrap: bool) -> None:
        """Bootstrap the workspace by cloning freeside (if needed) and configured sub-repos."""
        cfg = cli_ctx(ctx).cfg
        if cfg is None:
            dest = Path.cwd() / "freeside"
            if not dest.exists():
                click.echo("--> Cloning workspace configuration into ./freeside...")
                subprocess.run(["git", "clone", "git@github.com:freeside-os/freeside.git", str(dest)], check=True)
            cfg = load_config(dest)
        setup_workspace(cfg, only=only, include_bootstrap=include_bootstrap)
        if (cfg.workspace_root / "fsdev" / "pyproject.toml").is_file():
            subprocess.run(["uv", "sync", "--project", str(cfg.workspace_root / "fsdev"), "--all-groups"], check=False)

    @main.command(name="mcp")
    @click.option("--include-all", is_flag=True, help="Expose commands marked agent_allowed=false as well.")
    @click.option(
        "--allow-root",
        "allow_roots",
        type=click.Path(path_type=Path),
        multiple=True,
        help="Additional allowed parent directory for _workspace/_build_root overrides.",
    )
    @click.pass_context
    def mcp_cmd(ctx: click.Context, include_all: bool, allow_roots: tuple[Path, ...]) -> None:
        """Start a multiplexed async stdio MCP server for fsdev tools."""
        from fsdev.mcp.server import serve_stdio

        asyncio.run(serve_stdio(cli_ctx(ctx).cfg, include_all=include_all, allowed_roots=allow_roots))

    @main.group(name="git")
    def git_group() -> None:
        """Multi-repository git operations."""

    @git_group.command(name="status")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def git_status_cmd(ctx: click.Context) -> None:
        """List git status across workspace and all configured repos."""
        git_status(require_workspace(ctx).cfg)

    @git_group.command(name="diff")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def git_diff_cmd(ctx: click.Context) -> None:
        """Show git diff across workspace and all configured repos."""
        git_diff(require_workspace(ctx).cfg)

    @git_group.command(name="pull")
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
    def git_pull_cmd(ctx: click.Context) -> None:
        """Fast-forward pull across workspace and all configured repos."""
        git_pull(require_workspace(ctx).cfg)

    @git_group.command(name="tag")
    @click.argument("tag_name")
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
    def git_tag_cmd(ctx: click.Context, tag_name: str) -> None:
        """Create and push a git tag across all clean repos."""
        git_tag(require_workspace(ctx).cfg, tag_name)
