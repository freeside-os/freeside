"""Click CLI entrypoint for fsdev."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import click

from fsdev.builder import build_host_repo, run_fstools_cmd
from fsdev.ci import resolve_ci_targets, run_ci, run_lint, run_test
from fsdev.config import FsdevConfig, RepoConfig, find_workspace_root, load_config
from fsdev.git_ops import git_diff, git_pull, git_status, git_tag, setup_workspace
from fsdev.live import live_clean, live_inspect, live_run, live_update_uki
from fsdev.planner import build_plan, confirm_and_execute, evaluate_workspace_status
from fsdev.schema import export_schema, tool_meta


@dataclass(frozen=True)
class CliContext:
    cfg: FsdevConfig | None
    yes: bool = False
    no_rebuild: bool = False
    dry_run: bool = False
    non_interactive: bool = False
    verbose: bool = False

    def plan_flags(self) -> dict[str, bool]:
        return {
            "yes": self.yes,
            "no_rebuild": self.no_rebuild,
            "dry_run": self.dry_run,
            "non_interactive": self.non_interactive,
            "verbose": self.verbose,
        }


def _cli_ctx(ctx: click.Context) -> CliContext:
    return ctx.obj["CLI"]


def _require_cfg(ctx: click.Context) -> FsdevConfig:
    cfg = _cli_ctx(ctx).cfg
    if cfg is None:
        raise click.ClickException("Could not find freeside.toml in current directory or any parent.")
    return cfg


def _state_color(state: str) -> str:
    if state == "UP-TO-DATE":
        return "green"
    return "yellow" if state == "MISSING" else "red"


def _echo_artifact_status(label: str, st: dict, *, width: int = 14, indent: str = "") -> None:
    click.echo(f"{indent}{label:<{width}} ", nl=False)
    click.secho(st["state"], fg=_state_color(st["state"]), bold=True)
    for reason in st.get("reasons", []):
        click.echo(f"{indent}  - {reason}")


@click.group()
@click.option("--workspace", type=click.Path(path_type=Path), default=None, help="Path to freeside workspace root.")
@click.option("-y", "--yes", is_flag=True, help="Auto-confirm heavy rebuild steps (packages, sandbox, ISO).")
@click.option("--no-rebuild", is_flag=True, help="Skip heavy rebuild steps and proceed with existing artifacts.")
@click.option("--dry-run", is_flag=True, help="Print execution plan without running commands.")
@click.option("--non-interactive", is_flag=True, help="Never prompt; fail cleanly if confirmation is required.")
@click.option("-v", "--verbose", is_flag=True, help="Stream full build output instead of capturing.")
@click.pass_context
def main(ctx: click.Context, workspace: Path | None, yes: bool, no_rebuild: bool, dry_run: bool, non_interactive: bool, verbose: bool) -> None:
    """Freeside OS Developer Workspace Conductor."""
    ctx.ensure_object(dict)
    root = workspace or find_workspace_root()
    ctx.obj["CLI"] = CliContext(
        cfg=load_config(root, explicit_workspace=(workspace is not None)) if root else None,
        yes=yes,
        no_rebuild=no_rebuild,
        dry_run=dry_run,
        non_interactive=non_interactive,
        verbose=verbose,
    )


# ---------------------------------------------------------------------------
# Workspace Status, Planning, Schema, Setup, Build, Clean
# ---------------------------------------------------------------------------

@main.command(name="status")
@click.option("--group", default=None, help="Filter package status by group.")
@click.option("-v", "--verbose", is_flag=True, help="Show all stale and missing items.")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def status_cmd(ctx: click.Context, group: str | None, verbose: bool, as_json: bool) -> None:
    """Show freshness status of host tools, packages, compiler sandbox, and Live ISO."""
    cfg = _require_cfg(ctx)
    status = evaluate_workspace_status(cfg, group=group)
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

    for label, key in (("Sandbox:", "sandbox"), ("Live ISO:", "live")):
        _echo_artifact_status(label, status[key], width=14)


@main.command(name="plan")
@click.argument("target")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def plan_cmd(ctx: click.Context, target: str) -> None:
    """Preview the minimal DAG rebuild plan for a target (live, sandbox, pkg, host:<repo>)."""
    cfg = _require_cfg(ctx)
    steps = build_plan(cfg, target)
    confirm_and_execute(cfg, steps, dry_run=True)


@main.command(name="schema")
@click.option("--json", "as_json", is_flag=True, help="Emit JSON tool schema.")
@click.pass_context
def schema_cmd(ctx: click.Context, as_json: bool) -> None:
    """Export declarative command metadata schema for Wintermute."""
    cfg = _cli_ctx(ctx).cfg
    payload = export_schema(main, cfg)
    click.echo(json.dumps(payload, indent=2))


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
    from fsdev.mcp_server import serve_stdio

    asyncio.run(serve_stdio(_cli_ctx(ctx).cfg, include_all=include_all, allowed_roots=allow_roots))


@main.command(name="build")
@click.argument("target", default="tools")
@click.option("--no-tests", is_flag=True, help="Skip cargo test when building Rust host tools.")
@click.option("-v", "--verbose", is_flag=True, help="Stream full build output instead of capturing.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=("straylight", "fstools", "installer", "packages"), lock_scope="host", agent_allowed=True)
def build_cmd(ctx: click.Context, target: str, no_tests: bool, verbose: bool) -> None:
    """Build host tools ('tools' or repo name: straylight, fstools, installer)."""
    cli = _cli_ctx(ctx)
    cfg = _require_cfg(ctx)
    eff_verbose = verbose or cli.verbose
    if target == "tools":
        for name, rc in cfg.repos.items():
            if rc.kind in ("rust", "python-pex") and cfg.repo_dir(name).is_dir():
                build_host_repo(cfg, name, run_tests=not no_tests, verbose=eff_verbose)
        return
    if target in cfg.repos:
        build_host_repo(cfg, target, run_tests=not no_tests, verbose=eff_verbose)
        return
    raise click.ClickException(f"Unknown build target {target!r}.")


@main.command(name="setup")
@click.option("--only", multiple=True, help="Clone only specified repo(s).")
@click.option("--include-bootstrap", is_flag=True, help="Also clone optional bootstrap repository.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
def setup_cmd(ctx: click.Context, only: tuple[str, ...], include_bootstrap: bool) -> None:
    """Bootstrap the workspace by cloning freeside (if needed) and configured sub-repos."""
    cfg = _cli_ctx(ctx).cfg
    if cfg is None:
        dest = Path.cwd() / "freeside"
        if not dest.exists():
            click.echo("--> Cloning workspace configuration into ./freeside...")
            subprocess.run(["git", "clone", "git@github.com:freeside-os/freeside.git", str(dest)], check=True)
        cfg = load_config(dest)
    setup_workspace(cfg, only=only, include_bootstrap=include_bootstrap)
    if (cfg.workspace_root / "fsdev" / "pyproject.toml").is_file():
        subprocess.run(["uv", "sync", "--project", str(cfg.workspace_root / "fsdev"), "--all-groups"], check=False)


@main.command(name="clean")
@click.pass_context
@tool_meta(read_only=False, affected_repos=("straylight", "fstools", "installer", "wintermute"), agent_allowed=False)
def clean_cmd(ctx: click.Context) -> None:
    """Clean build artifacts across host tools and workspace."""
    cfg = _require_cfg(ctx)
    for name, rc in cfg.repos.items():
        rdir = cfg.repo_dir(name)
        if not rdir.is_dir():
            continue
        if rc.kind == "rust":
            subprocess.run(["cargo", "clean"], cwd=str(rdir), check=False)
        elif rc.kind in ("python", "python-pex"):
            for sub in (".venv", ".pytest_cache", "dist"):
                p = rdir / sub
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)


# ---------------------------------------------------------------------------
# Lint / Test / CI
# ---------------------------------------------------------------------------

def _run_targets(
    op_name: str,
    targets: list[tuple[RepoConfig, Path]],
    runner: Callable[[RepoConfig, Path], None],
    *,
    fail_fast: bool = False,
) -> None:
    if len(targets) <= 1 or fail_fast:
        for rc, rdir in targets:
            runner(rc, rdir)
        return

    passed: list[str] = []
    failed: list[tuple[str, str]] = []
    for rc, rdir in targets:
        try:
            runner(rc, rdir)
            passed.append(rc.name)
        except Exception as exc:
            click.secho(f"✗ {rc.name}: {exc}", fg="red", err=True)
            failed.append((rc.name, str(exc)))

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


@main.command(name="lint")
@click.argument("repo", required=False)
@click.option("--all", "all_repos", is_flag=True, help="Run lint across all workspace repos.")
@click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
@click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def lint_cmd(ctx: click.Context, repo: str | None, all_repos: bool, path: Path | None, fail_fast: bool) -> None:
    """Run linter checks for a repo, --all, or --path."""
    cfg = _cli_ctx(ctx).cfg
    targets = resolve_ci_targets(cfg, repo=repo, all_repos=all_repos, path=path)
    _run_targets("Lint", targets, lambda rc, rdir: run_lint(rc, rdir, cfg=cfg), fail_fast=fail_fast)


@main.command(name="test")
@click.argument("repo", required=False)
@click.option("--all", "all_repos", is_flag=True, help="Run test suites across all workspace repos.")
@click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
@click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def test_cmd(ctx: click.Context, repo: str | None, all_repos: bool, path: Path | None, fail_fast: bool) -> None:
    """Run unit/integration tests for a repo, --all, or --path."""
    cfg = _cli_ctx(ctx).cfg
    targets = resolve_ci_targets(cfg, repo=repo, all_repos=all_repos, path=path)
    _run_targets("Test", targets, lambda rc, rdir: run_test(rc, rdir), fail_fast=fail_fast)


@main.command(name="ci")
@click.argument("repo", required=False)
@click.option("--all", "all_repos", is_flag=True, help="Run CI checks across all workspace repos.")
@click.option("--path", type=click.Path(path_type=Path), default=None, help="Explicit repo directory path.")
@click.option("--fail-fast", is_flag=True, help="Stop on first failing repository.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def ci_cmd(ctx: click.Context, repo: str | None, all_repos: bool, path: Path | None, fail_fast: bool) -> None:
    """Run full CI verification (lint + test) for a repo, --all, or --path."""
    cfg = _cli_ctx(ctx).cfg
    targets = resolve_ci_targets(cfg, repo=repo, all_repos=all_repos, path=path)
    _run_targets("CI", targets, lambda rc, rdir: run_ci(rc, rdir, cfg=cfg), fail_fast=fail_fast)


# ---------------------------------------------------------------------------
# Package Group
# ---------------------------------------------------------------------------

@main.group(name="pkg")
def pkg_group() -> None:
    """Freeside OS package lifecycle & authoring commands."""


@pkg_group.command(name="build")
@click.argument("pkg_name", required=False)
@click.option("--group", "group_name", default=None, help="Build all packages in a group.")
@click.option("--dependents", "dependents_of", default=None, help="Build dependents of a package.")
@click.option("--stale", is_flag=True, help="Build all stale packages.")
@click.option("--keep-sandbox", is_flag=True, help="Keep sandbox directory after build.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=("packages", "fstools"), lock_scope="pkg", agent_allowed=True)
def pkg_build_cmd(
    ctx: click.Context,
    pkg_name: str | None,
    group_name: str | None,
    dependents_of: str | None,
    stale: bool,
    keep_sandbox: bool,
) -> None:
    """Build a package, group, dependents, or all stale packages."""
    cfg = _require_cfg(ctx)
    if not any([pkg_name, group_name, dependents_of, stale]):
        raise click.ClickException("Specify PKG_NAME, --group, --dependents, or --stale.")
    steps = build_plan(
        cfg,
        "pkg",
        pkg_name=pkg_name,
        group_name=group_name,
        dependents_of=dependents_of,
    )
    confirm_and_execute(cfg, steps, keep_sandbox=keep_sandbox, **_cli_ctx(ctx).plan_flags())


@pkg_group.command(name="verify")
@click.argument("pkg_name", required=False)
@click.option("--all", "verify_all", is_flag=True, help="Verify all packages.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_verify_cmd(ctx: click.Context, pkg_name: str | None, verify_all: bool) -> None:
    """Verify package manifest and package.justfile compliance."""
    cfg = _require_cfg(ctx)
    args = ["pkg", "verify", "--all"] if (verify_all or not pkg_name) else ["pkg", "verify", pkg_name]
    run_fstools_cmd(cfg, args)


@pkg_group.command(name="resolve")
@click.argument("pkg_name", required=False)
@click.option("--dependents", default=None, help="Resolve reverse dependents.")
@click.option("--stale", is_flag=True, help="Resolve stale packages.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_resolve_cmd(ctx: click.Context, pkg_name: str | None, dependents: str | None, stale: bool) -> None:
    """Resolve topological build order."""
    cfg = _require_cfg(ctx)
    if stale:
        args = ["pkg", "resolve", "--stale"]
    elif dependents:
        args = ["pkg", "resolve", "--dependents", dependents]
    elif pkg_name:
        args = ["pkg", "resolve", "--pkg", pkg_name]
    else:
        raise click.ClickException("Specify PKG_NAME, --dependents, or --stale.")
    run_fstools_cmd(cfg, args)


@pkg_group.command(name="info")
@click.argument("pkg_name")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_info_cmd(ctx: click.Context, pkg_name: str) -> None:
    """Inspect package metadata, dependencies, and sources."""
    run_fstools_cmd(_require_cfg(ctx), ["pkg", "info", pkg_name])


@pkg_group.command(name="list")
@click.option("--group", default=None, help="Filter by package group.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_list_cmd(ctx: click.Context, group: str | None) -> None:
    """List packages and package groups."""
    args = ["pkg", "list", "--group", group] if group else ["pkg", "list"]
    run_fstools_cmd(_require_cfg(ctx), args)


@pkg_group.command(name="create")
@click.argument("pkg_name")
@click.option("--version", default="1.0.0", help="Initial package version.")
@click.option("--group", default="extra", help="Package group.")
@click.option("--description", default="", help="Package description.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=("packages",), agent_allowed=True)
def pkg_create_cmd(ctx: click.Context, pkg_name: str, version: str, group: str, description: str) -> None:
    """Create a new package skeleton in packages/<pkg_name>."""
    run_fstools_cmd(
        _require_cfg(ctx),
        ["pkg", "create", pkg_name, "--version", version, "--group", group, "--description", description],
    )


@pkg_group.command(name="check-updates")
@click.option("--group", default=None, help="Check updates for a package group.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_check_updates_cmd(ctx: click.Context, group: str | None) -> None:
    """Check upstream versions for packages."""
    args = ["pkg", "check-updates", "--group", group] if group else ["pkg", "check-updates", "--all"]
    run_fstools_cmd(_require_cfg(ctx), args)


@pkg_group.command(name="audit")
@click.argument("target", default="--all")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_audit_cmd(ctx: click.Context, target: str) -> None:
    """Audit a package (or --all) against OSV security feeds."""
    run_fstools_cmd(_require_cfg(ctx), ["pkg", "audit", target])


@pkg_group.command(name="checksum")
@click.argument("target")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_checksum_cmd(ctx: click.Context, target: str) -> None:
    """Fetch a source URL or local file and compute its SHA256."""
    run_fstools_cmd(_require_cfg(ctx), ["pkg", "checksum", target])


@pkg_group.command(name="logs")
@click.argument("pkg_name")
@click.option("--tail", default=120, type=int, help="Lines to display.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_logs_cmd(ctx: click.Context, pkg_name: str, tail: int) -> None:
    """Read the latest build failure log for a package."""
    run_fstools_cmd(_require_cfg(ctx), ["pkg", "logs", pkg_name, "--tail", str(tail)])


# ---------------------------------------------------------------------------
# Sandbox Group
# ---------------------------------------------------------------------------

@main.group(name="sandbox")
def sandbox_group() -> None:
    """Compiler sandbox assembly and management."""


@sandbox_group.command(name="build")
@click.pass_context
@tool_meta(read_only=False, affected_repos=("fstools", "packages"), lock_scope="sandbox", agent_allowed=False)
def sandbox_build_cmd(ctx: click.Context) -> None:
    """Build compiler sandbox (rebuilding stale base/builder inputs if needed)."""
    cfg = _require_cfg(ctx)
    steps = build_plan(cfg, "sandbox")
    confirm_and_execute(cfg, steps, **_cli_ctx(ctx).plan_flags())


@sandbox_group.command(name="clean")
@click.pass_context
@tool_meta(read_only=False, affected_repos=("fstools",), lock_scope="sandbox", agent_allowed=False)
def sandbox_clean_cmd(ctx: click.Context) -> None:
    """Purge active build sandbox directory and metadata."""
    cfg = _require_cfg(ctx)
    subprocess.run(["sudo", "rm", "-rf", str(cfg.build_dir / "sandbox")], check=False)
    meta = cfg.build_dir / "meta" / "sandbox-info.toml"
    if meta.exists():
        meta.unlink()


@sandbox_group.command(name="shell")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), lock_scope="sandbox", agent_allowed=False)
def sandbox_shell_cmd(ctx: click.Context) -> None:
    """Start an interactive bash shell inside build/sandbox."""
    cfg = _require_cfg(ctx)
    sandbox_dir = cfg.build_dir / "sandbox"
    if not sandbox_dir.is_dir():
        raise click.ClickException("build/sandbox does not exist. Run 'fsdev sandbox build' first.")
    for sub in ("meta", "logs", "workspace", "packages"):
        (cfg.build_dir / sub).mkdir(parents=True, exist_ok=True)
    cmd = [
        "sudo", "systemd-nspawn", "-D", str(sandbox_dir),
        "--bind-ro", f"{cfg.packages_dir}:/workspace/packages",
        "--bind", f"{cfg.build_dir / 'meta'}:/workspace/build/meta",
        "--bind", f"{cfg.build_dir / 'logs'}:/workspace/build/logs",
        "--bind", f"{cfg.build_dir / 'workspace'}:/workspace/build/workspace",
        "--bind", f"{cfg.output_dir}:/workspace/packages_output",
        "--as-pid2", "--register=no",
        "--setenv=STRAYLIGHT_PACKAGES_ROOT=/workspace/packages",
        "--setenv=STRAYLIGHT_BUILDER_ROOT=/workspace/build",
        "--setenv=STRAYLIGHT_BUILDER_OUTPUT_ROOT=/workspace/packages_output",
        "--setenv=PEX_EMIT_WARNINGS=false",
        "/bin/bash",
    ]
    subprocess.run(cmd, check=False)
    subprocess.run(["sudo", "rm", "-rf", str(sandbox_dir)], check=False)


# ---------------------------------------------------------------------------
# Live Group
# ---------------------------------------------------------------------------

@main.group(name="live")
def live_group() -> None:
    """Live ISO, QEMU VM execution, UKI updates, and disk inspection."""


@live_group.command(name="build")
@click.pass_context
@tool_meta(read_only=False, affected_repos=("installer", "packages"), lock_scope="live", agent_allowed=True)
def live_build_cmd(ctx: click.Context) -> None:
    """Ensure host tools, packages, sandbox, and Live ISO are up to date."""
    cfg = _require_cfg(ctx)
    steps = build_plan(cfg, "live")
    confirm_and_execute(cfg, steps, **_cli_ctx(ctx).plan_flags())


@live_group.command(name="run")
@click.option("--installed", is_flag=True, help="Boot the installed system on disk directly (skip Live ISO).")
@click.option("--disk", default=None, help="Override disk file or block device path.")
@click.option("--memory", default=None, help="Override QEMU memory (e.g. 4G).")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), lock_scope="live", agent_allowed=False)
def live_run_cmd(ctx: click.Context, installed: bool, disk: str | None, memory: str | None) -> None:
    """Ensure artifacts are fresh and boot QEMU (Live ISO or --installed)."""
    cfg = _require_cfg(ctx)
    if not installed:
        steps = build_plan(cfg, "live", explicit=False)
        confirm_and_execute(cfg, steps, **_cli_ctx(ctx).plan_flags())
    cli_c = _cli_ctx(ctx)
    live_run(
        cfg,
        installed=installed,
        disk_override=disk,
        memory_override=memory,
        yes=cli_c.yes,
        non_interactive=cli_c.non_interactive,
    )


@live_group.command(name="update-uki")
@click.option("--disk", default=None, help="Override disk file or block device path.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), lock_scope="live", agent_allowed=True)
def live_update_uki_cmd(ctx: click.Context, disk: str | None) -> None:
    """Update the UKI inside the target disk's EFI system partition."""
    cli_c = _cli_ctx(ctx)
    live_update_uki(
        _require_cfg(ctx),
        disk_override=disk,
        yes=cli_c.yes,
        non_interactive=cli_c.non_interactive,
    )


@live_group.command(name="inspect")
@click.option("--action", default="summary", help="summary|esp-ls|esp-cat|luks-dump|ls|cat|find")
@click.option("--path", "req_path", default="/", help="Target path inside ESP or Btrfs subvolume.")
@click.option("--subvol", default="@rootfs_gen0", help="Btrfs subvolume name.")
@click.option("--disk", default=None, help="Override disk image or block device path.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def live_inspect_cmd(
    ctx: click.Context,
    action: str,
    req_path: str,
    subvol: str,
    disk: str | None,
) -> None:
    """Inspect disk image / USB drive strictly read-only (reads LUKS_PASSPHRASE from env)."""
    live_inspect(
        _require_cfg(ctx),
        action=action,
        req_path=req_path,
        subvol=subvol,
        disk_override=disk,
    )


@live_group.command(name="clean")
@click.option("--disk", default=None, help="Override disk path (block devices are never deleted).")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), lock_scope="live", agent_allowed=False)
def live_clean_cmd(ctx: click.Context, disk: str | None) -> None:
    """Clean Live ISO, metadata, and file-backed virtual disk."""
    live_clean(_require_cfg(ctx), disk_override=disk)


# ---------------------------------------------------------------------------
# Git Group
# ---------------------------------------------------------------------------

@main.group(name="git")
def git_group() -> None:
    """Multi-repository git operations."""


@git_group.command(name="status")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def git_status_cmd(ctx: click.Context) -> None:
    """List git status across workspace and all configured repos."""
    git_status(_require_cfg(ctx))


@git_group.command(name="diff")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def git_diff_cmd(ctx: click.Context) -> None:
    """Show git diff across workspace and all configured repos."""
    git_diff(_require_cfg(ctx))


@git_group.command(name="pull")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
def git_pull_cmd(ctx: click.Context) -> None:
    """Fast-forward pull across workspace and all configured repos."""
    git_pull(_require_cfg(ctx))


@git_group.command(name="tag")
@click.argument("tag_name")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
def git_tag_cmd(ctx: click.Context, tag_name: str) -> None:
    """Create and push a git tag across all clean repos."""
    git_tag(_require_cfg(ctx), tag_name)


def cli_entry(args: list[str] | None = None) -> None:
    """Top-level CLI entrypoint suppressing raw tracebacks for operational errors."""
    try:
        main.main(args=args, prog_name="fsdev", standalone_mode=False)
    except click.ClickException as exc:
        exc.show()
        sys.exit(exc.exit_code)
    except click.Abort:
        click.secho("Aborted.", fg="yellow", err=True)
        sys.exit(1)
    except SystemExit:
        raise
    except (RuntimeError, FileNotFoundError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        if os.environ.get("FSDEV_DEBUG") == "1":
            raise
        click.secho(f"Error: {exc}", fg="red", err=True)
        rc = getattr(exc, "returncode", 1)
        sys.exit(rc if isinstance(rc, int) and rc != 0 else 1)


if __name__ == "__main__":
    cli_entry()
