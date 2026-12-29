"""Top-level verb commands delegating to Workspace, ProjectRegistry, and Artifacts."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Callable

import click

from rig.cli.app import cli_ctx, require_workspace
from rig.core.runner import is_non_interactive
from rig.core.ui import StepRunner, render_git_status, render_workspace_status
from rig.mcp.registry import tool_meta
from rig.projects.base import Project
from rig.projects.git import collect_git_status, git_diff, git_pull, git_tag
from rig.projects.registry import ProjectRegistry, resolve_standalone_ci_target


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
    ctx: click.Context,
    op_name: str,
    op_slug: str,
    projects: list[Project],
    runner_fn: Callable[[Project, bool], None],
    *,
    verbose: bool = False,
    fail_fast: bool = False,
) -> None:
    cli = cli_ctx(ctx)
    eff_verbose = verbose or cli.verbose
    log_dir = (cli.cfg.build_dir / "logs" / "rig") if cli.cfg is not None else None
    with StepRunner(
        title=op_name,
        total=len(projects),
        verbose=eff_verbose,
        log_dir=log_dir,
        op_slug=op_slug,
        fail_fast=fail_fast,
    ) as runner:
        for proj in projects:
            rerun_hint = (
                f"rig {op_slug} {proj.name}"
                if cli.cfg is not None
                else f"rig {op_slug} --path {proj.repo_dir}"
            )
            res = runner.run_step(
                proj.name,
                lambda p=proj: runner_fn(p, eff_verbose),
                rerun_hint=rerun_hint,
            )
            if fail_fast and res.status == "FAIL":
                break
    runner.raise_on_failure()


def register_commands(main: click.Group) -> None:
    """Register all top-level verb commands on `main`."""

    @main.command(name="status")
    @click.argument("group_arg", required=False)
    @click.option("--group", "group_opt", default=None, help="Filter package status by group.")
    @click.option("--repo", default=None, help="Filter repository git status to a single repo.")
    @click.option(
        "--repos-only",
        is_flag=True,
        help="Show only repository git status (skip artifact staleness checks).",
    )
    @click.option("-v", "--verbose", is_flag=True, help="Show all stale and missing items.")
    @click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def status_cmd(
        ctx: click.Context,
        group_arg: str | None,
        group_opt: str | None,
        repo: str | None,
        repos_only: bool,
        verbose: bool,
        as_json: bool,
    ) -> None:
        """Show freshness status of host tools, packages, sandbox, Live ISO, and git repos."""
        ws = require_workspace(ctx)
        if repos_only and (group_opt or group_arg):
            raise click.UsageError("Cannot combine --repos-only with a package group filter.")
        is_verbose = verbose or cli_ctx(ctx).verbose
        repos = collect_git_status(ws.cfg, as_json=as_json, repo=repo, fetch=True)
        if repos_only:
            if as_json:
                click.echo(json.dumps({"repos": repos}, indent=2))
                return
            render_git_status(repos, verbose=is_verbose)
            return

        group = group_opt or group_arg
        status = ws.evaluate_status(group=group)
        excluded_groups = ws.cfg.effective_exclude_groups()
        if group is None:
            pkg_groups = ws._load_package_groups()
            pkg_status = status["packages"]
            grouped: dict[str, dict[str, Any]] = {}

            def _grp_entry(gname: str) -> dict[str, Any]:
                if gname not in grouped:
                    grouped[gname] = {
                        "fresh": [],
                        "stale": [],
                        "missing": [],
                        "skipped": gname in excluded_groups,
                    }
                return grouped[gname]

            for name in pkg_status["fresh"]:
                _grp_entry(pkg_groups.get(name, "ungrouped"))["fresh"].append(name)
            for item in pkg_status["stale"]:
                _grp_entry(pkg_groups.get(item[0], "ungrouped"))["stale"].append(item)
            for name in pkg_status["missing"]:
                _grp_entry(pkg_groups.get(name, "ungrouped"))["missing"].append(name)

            group_order = ("base", "builder", "linux", "system", "live-image", "server", "extra")
            ordered_groups = {
                k: grouped[k]
                for k in sorted(
                    grouped.keys(),
                    key=lambda g: (group_order.index(g) if g in group_order else len(group_order), g),
                )
            }
            status["package_groups"] = ordered_groups

            if excluded_groups:
                skipped_pkgs: list[str] = []
                skipped_group_names: set[str] = set()
                new_fresh: list[str] = []
                for name in pkg_status["fresh"]:
                    g = pkg_groups.get(name)
                    if g in excluded_groups:
                        skipped_pkgs.append(name)
                        if g:
                            skipped_group_names.add(g)
                    else:
                        new_fresh.append(name)
                new_stale: list[tuple[str, str]] = []
                for item in pkg_status["stale"]:
                    name = item[0]
                    g = pkg_groups.get(name)
                    if g in excluded_groups:
                        skipped_pkgs.append(name)
                        if g:
                            skipped_group_names.add(g)
                    else:
                        new_stale.append(item)
                new_missing: list[str] = []
                for name in pkg_status["missing"]:
                    g = pkg_groups.get(name)
                    if g in excluded_groups:
                        skipped_pkgs.append(name)
                        if g:
                            skipped_group_names.add(g)
                    else:
                        new_missing.append(name)
                pkg_status["fresh"] = new_fresh
                pkg_status["stale"] = new_stale
                pkg_status["missing"] = new_missing
                if skipped_pkgs:
                    pkg_status["skipped"] = sorted(set(skipped_pkgs))
                    pkg_status["skipped_groups"] = sorted(skipped_group_names)
        if ws.cfg.live.skip_live_iso:
            status["live"] = {
                "state": "SKIPPED",
                "reasons": ["skipped via [live].skip_live_iso"],
                "stale_inputs": [],
                "missing_inputs": [],
            }
        status["repos"] = repos
        if as_json:
            click.echo(json.dumps(status, indent=2))
            return

        render_workspace_status(status, group=group, verbose=is_verbose)
        if not sys.stdout.isatty():
            click.echo()
        render_git_status(repos, verbose=is_verbose)

    @main.command(name="build")
    @click.argument("target", required=False, default=None)
    @click.option("--pkg", "pkg_name", default=None, help="Build a specific OS package inside the sandbox.")
    @click.option("--pkg-group", "pkg_group", default=None, help="Build all OS packages in a group.")
    @click.option("--dependents", default=None, help="Build all OS packages depending on PKG.")
    @click.option("--outdated", is_flag=True, help="Rebuild all stale/missing packages (respecting excluded groups).")
    @click.option("--keep-sandbox", is_flag=True, help="Keep sandbox directory after package build.")
    @click.option("--force", is_flag=True, help="Force host-tool rebuild even if up to date.")
    @click.option(
        "--skip-live-iso/--no-skip-live-iso",
        default=None,
        help="Skip building the live-image package group and Live ISO (defaults to [live].skip_live_iso in freeside.toml).",
    )
    @click.option("--no-sandbox-rebuild", is_flag=True, help="Do not auto-plan a sandbox-root.tgz rebuild after building package(s).")
    @click.option("--dry-run", is_flag=True, help="Preview the minimal DAG rebuild plan without executing.")
    @click.option("-v", "--verbose", is_flag=True, help="Stream full build output instead of capturing.")
    @click.pass_context
    @tool_meta(
        read_only=False,
        affected_repos=("straylight", "fstools", "installer", "packages"),
        lock_scope="pkg",
        agent_allowed=True,
        auto_yes=True,
    )
    def build_cmd(
        ctx: click.Context,
        target: str | None,
        pkg_name: str | None,
        pkg_group: str | None,
        dependents: str | None,
        outdated: bool,
        keep_sandbox: bool,
        force: bool,
        skip_live_iso: bool | None,
        no_sandbox_rebuild: bool,
        dry_run: bool,
        verbose: bool,
    ) -> None:
        """Build any target: all, tools, sandbox, live-iso, <tool>, --pkg <name>, --pkg-group <group>, or --outdated."""
        cli = cli_ctx(ctx)
        ws = require_workspace(ctx)
        kind, _ = ws.resolve_build_target(
            target, pkg=pkg_name, pkg_group=pkg_group, dependents=dependents, outdated=outdated
        )

        if skip_live_iso is None:
            effective_skip_live_iso = False if kind == "live-iso" else ws.cfg.live.skip_live_iso
        else:
            effective_skip_live_iso = skip_live_iso

        steps = ws.plan(
            target,
            pkg=pkg_name,
            pkg_group=pkg_group,
            dependents=dependents,
            outdated=outdated,
            force=force,
            explicit=True,
            skip_live_iso=effective_skip_live_iso,
            skip_sandbox_rebuild=no_sandbox_rebuild,
        )
        effective_dry_run = dry_run or cli.dry_run
        if (
            steps
            and not effective_dry_run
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
        flags["dry_run"] = effective_dry_run
        flags["verbose"] = verbose or cli.verbose
        ws.execute_plan(steps, keep_sandbox=keep_sandbox, **flags)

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
    @click.argument("target")
    @click.option("--disk", default=None, help="Override disk path for 'live'/'all' (block devices are never deleted).")
    @click.option("--include-disk", is_flag=True, help="Also delete the VM disk image when cleaning 'live' or 'all'.")
    @click.option(
        "--old",
        is_flag=True,
        help="When cleaning 'packages', only remove old/orphaned tarballs not matching current manifests.",
    )
    @click.option("--dry-run", is_flag=True, help="Preview paths and sizes to be deleted without removing anything.")
    @click.option("-y", "--yes", is_flag=True, help="Skip confirmation prompt.")
    @click.pass_context
    @tool_meta(
        read_only=False,
        affected_repos=("straylight", "fstools", "installer", "wintermute"),
        agent_allowed=False,
        mcp_blocked=True,
    )
    def clean_cmd(
        ctx: click.Context,
        target: str,
        disk: str | None,
        include_disk: bool,
        old: bool,
        dry_run: bool,
        yes: bool,
    ) -> None:
        """Clean workspace artifacts: tools, sandbox, live, packages, all, or <project>."""
        cli = cli_ctx(ctx)
        require_workspace(ctx).clean(
            target,
            disk_override=disk,
            include_disk=include_disk,
            old=old,
            dry_run=dry_run or cli.dry_run,
            yes=yes or cli.yes,
            non_interactive=cli.non_interactive,
            verbose=cli.verbose,
        )

    @main.command(name="lint")
    @click.argument("repo", required=False)
    @click.option("--all", "all_repos", is_flag=True, help="Run lint across all workspace repos (default when no repo is given).")
    @click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
    @click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
    @click.option("-v", "--verbose", is_flag=True, help="Stream full output instead of capturing.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def lint_cmd(
        ctx: click.Context,
        repo: str | None,
        all_repos: bool,
        path: Path | None,
        fail_fast: bool,
        verbose: bool,
    ) -> None:
        """Run linter checks (defaults to all repos, or pass a repo name / --path)."""
        projects = _resolve_ci_projects(ctx, repo=repo, all_repos=all_repos, path=path)
        _run_projects(
            ctx,
            "Lint",
            "lint",
            projects,
            lambda p, v: p.lint(verbose=v),
            verbose=verbose,
            fail_fast=fail_fast,
        )

    @main.command(name="test")
    @click.argument("repo", required=False)
    @click.option("--all", "all_repos", is_flag=True, help="Run test suites across all workspace repos (default when no repo is given).")
    @click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
    @click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
    @click.option("-v", "--verbose", is_flag=True, help="Stream full output instead of capturing.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def test_cmd(
        ctx: click.Context,
        repo: str | None,
        all_repos: bool,
        path: Path | None,
        fail_fast: bool,
        verbose: bool,
    ) -> None:
        """Run unit/integration tests (defaults to all repos, or pass a repo name / --path)."""
        projects = _resolve_ci_projects(ctx, repo=repo, all_repos=all_repos, path=path)
        _run_projects(
            ctx,
            "Test",
            "test",
            projects,
            lambda p, v: p.test(verbose=v),
            verbose=verbose,
            fail_fast=fail_fast,
        )

    @main.command(name="ci")
    @click.argument("repo", required=False)
    @click.option("--all", "all_repos", is_flag=True, help="Run CI checks across all workspace repos (default when no repo is given).")
    @click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
    @click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
    @click.option("-v", "--verbose", is_flag=True, help="Stream full output instead of capturing.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def ci_cmd(
        ctx: click.Context,
        repo: str | None,
        all_repos: bool,
        path: Path | None,
        fail_fast: bool,
        verbose: bool,
    ) -> None:
        """Run full CI verification (lint + test; defaults to all repos, or pass a repo name / --path)."""
        projects = _resolve_ci_projects(ctx, repo=repo, all_repos=all_repos, path=path)
        _run_projects(
            ctx,
            "CI",
            "ci",
            projects,
            lambda p, v: p.ci(verbose=v),
            verbose=verbose,
            fail_fast=fail_fast,
        )

    @main.command(name="mcp")
    @click.option("--include-all", is_flag=True, help="Expose commands marked agent_allowed=false (always excludes mcp_blocked commands such as clean).")
    @click.option(
        "--allow-root",
        "allow_roots",
        type=click.Path(path_type=Path),
        multiple=True,
        help="Additional allowed parent directory for _workspace/_build_root overrides.",
    )
    @click.pass_context
    def mcp_cmd(ctx: click.Context, include_all: bool, allow_roots: tuple[Path, ...]) -> None:
        """Start a multiplexed async stdio MCP server for rig tools."""
        from rig.mcp.server import serve_stdio

        asyncio.run(serve_stdio(cli_ctx(ctx).cfg, include_all=include_all, allowed_roots=allow_roots))

    @main.command(name="diff")
    @click.argument("repo", required=False)
    @click.option("--no-pager", is_flag=True, help="Disable paging of diff output on interactive terminals.")
    @click.pass_context
    @tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
    def diff_cmd(ctx: click.Context, repo: str | None, no_pager: bool) -> None:
        """Show git diff across workspace and configured repos, or a single repo."""
        git_diff(require_workspace(ctx).cfg, repo=repo, no_pager=no_pager)

    @main.command(name="pull")
    @click.argument("repo", required=False)
    @click.option("-v", "--verbose", is_flag=True, help="Stream full git pull output.")
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
    def pull_cmd(ctx: click.Context, repo: str | None, verbose: bool) -> None:
        """Fast-forward pull across workspace and configured repos, or a single repo."""
        cli = cli_ctx(ctx)
        git_pull(require_workspace(ctx).cfg, verbose=verbose or cli.verbose, repo=repo)

    @main.command(name="tag")
    @click.argument("tag_name")
    @click.argument("repo", required=False)
    @click.pass_context
    @tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
    def tag_cmd(ctx: click.Context, tag_name: str, repo: str | None) -> None:
        """Create and push a git tag across all clean repos, or a single repo."""
        git_tag(require_workspace(ctx).cfg, tag_name, repo=repo)
