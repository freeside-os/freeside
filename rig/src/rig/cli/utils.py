"""Targeted utility subcommands (`rig utils pkg`, `rig utils disk`, `rig utils registry`, `rig utils workspace`)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import click

from rig.cli.app import cli_ctx, require_workspace
from rig.config import load_config
from rig.mcp.registry import tool_meta
from rig.projects.git import setup_workspace
from rig.utils.disk import inspect_disk, update_uki
from rig.utils.pkg import run_fstools_cmd
from rig.utils.registry import generate_local_repo, get_dev_pubkey, serve_local_registry


@click.group(name="utils")
def utils_group() -> None:
    """Domain utilities: pkg, disk, registry, and workspace."""


@utils_group.group(name="pkg")
def pkg_group() -> None:
    """Package authoring, linting, dependency resolution, and diagnostics."""


@pkg_group.command(name="verify")
@click.argument("pkg_name", required=False)
@click.option("--all", "verify_all", is_flag=True, help="Verify all packages.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_verify_cmd(ctx: click.Context, pkg_name: str | None, verify_all: bool) -> None:
    """Verify package manifest and package.justfile compliance."""
    cfg = require_workspace(ctx).cfg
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
    cfg = require_workspace(ctx).cfg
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
    run_fstools_cmd(require_workspace(ctx).cfg, ["pkg", "info", pkg_name])


@pkg_group.command(name="list")
@click.option("--group", default=None, help="Filter by package group.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON inventory (manifests + built artifacts).")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_list_cmd(ctx: click.Context, group: str | None, as_json: bool) -> None:
    """List packages and package groups."""
    args = ["pkg", "list"]
    if group:
        args.extend(["--group", group])
    if as_json:
        args.append("--json")
    run_fstools_cmd(require_workspace(ctx).cfg, args)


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
        require_workspace(ctx).cfg,
        ["pkg", "create", pkg_name, "--version", version, "--group", group, "--description", description],
    )


@pkg_group.command(name="check-updates")
@click.argument("pkgnames", nargs=-1)
@click.option("--group", default=None, help="Check updates for a package group.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON output.")
@click.option("--timeout", default=None, type=int, help="Per-request HTTP timeout in seconds.")
@click.option("--workers", default=None, type=int, help="Maximum concurrent HTTP workers.")
@click.option("--include-prereleases", is_flag=True, help="Include prerelease versions as update candidates.")
@click.option("--ignore", "ignored_pkgs", multiple=True, help="Package name to mark as ignored (repeatable).")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_check_updates_cmd(
    ctx: click.Context,
    pkgnames: tuple[str, ...],
    group: str | None,
    as_json: bool,
    timeout: int | None,
    workers: int | None,
    include_prereleases: bool,
    ignored_pkgs: tuple[str, ...],
) -> None:
    """Check upstream versions for packages."""
    args = ["pkg", "check-updates"]
    if pkgnames:
        args.extend(pkgnames)
    elif group:
        args.extend(["--group", group])
    else:
        args.append("--all")
    if as_json:
        args.append("--json")
    if timeout is not None:
        args.extend(["--timeout", str(timeout)])
    if workers is not None:
        args.extend(["--workers", str(workers)])
    if include_prereleases:
        args.append("--include-prereleases")
    for pkg in ignored_pkgs:
        args.extend(["--ignore", pkg])
    run_fstools_cmd(require_workspace(ctx).cfg, args)


@pkg_group.command(name="audit")
@click.argument("target", default="--all")
@click.option("--group", default=None, help="Audit all packages in a specific group.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON output.")
@click.option(
    "--min-severity",
    type=click.Choice(["critical", "high", "medium", "low"], case_sensitive=False),
    default=None,
    help="Minimum CVE severity to report.",
)
@click.option("--only-fixed", is_flag=True, help="Only report CVEs that have a known fixed version.")
@click.option("--ignore", "ignored_pkgs", multiple=True, help="Package name to ignore (repeatable).")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_audit_cmd(
    ctx: click.Context,
    target: str,
    group: str | None,
    as_json: bool,
    min_severity: str | None,
    only_fixed: bool,
    ignored_pkgs: tuple[str, ...],
) -> None:
    """Audit packages for CVEs and missing checksums via fstools."""
    args = ["pkg", "audit"]
    if group:
        args.extend(["--group", group])
    else:
        args.append(target)
    if as_json:
        args.append("--json")
    if min_severity:
        args.extend(["--min-severity", min_severity])
    if only_fixed:
        args.append("--only-fixed")
    for pkg in ignored_pkgs:
        args.extend(["--ignore", pkg])
    run_fstools_cmd(require_workspace(ctx).cfg, args)


@pkg_group.command(name="checksum")
@click.argument("target")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_checksum_cmd(ctx: click.Context, target: str) -> None:
    """Fetch a source URL or local file and compute its SHA256."""
    run_fstools_cmd(require_workspace(ctx).cfg, ["pkg", "checksum", target])


@pkg_group.command(name="logs")
@click.argument("pkg_name")
@click.option("--tail", default=120, type=int, help="Lines to display.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=("packages", "fstools"), agent_allowed=True)
def pkg_logs_cmd(ctx: click.Context, pkg_name: str, tail: int) -> None:
    """Read the latest build failure log for a package."""
    run_fstools_cmd(require_workspace(ctx).cfg, ["pkg", "logs", pkg_name, "--tail", str(tail)])


@utils_group.group(name="disk")
def disk_group() -> None:
    """Inspect or update the configured target disk image / USB drive."""


@disk_group.command(name="inspect")
@click.option("--action", default="summary", help="summary|esp-ls|esp-cat|luks-dump|ls|cat|find")
@click.option("--path", "req_path", default="/", help="Target path inside ESP or Btrfs subvolume.")
@click.option("--subvol", default="@rootfs_gen0", help="Btrfs subvolume name.")
@click.option("--disk", default=None, help="Override disk image or block device path.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def disk_inspect_cmd(
    ctx: click.Context,
    action: str,
    req_path: str,
    subvol: str,
    disk: str | None,
) -> None:
    """Inspect disk image / USB drive strictly read-only (set LUKS_PASSPHRASE for Btrfs actions)."""
    inspect_disk(
        require_workspace(ctx).cfg,
        action=action,
        req_path=req_path,
        subvol=subvol,
        disk_override=disk,
    )


@disk_group.command(name="update-uki")
@click.option("--disk", default=None, help="Override disk file or block device path.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), lock_scope="live", agent_allowed=True)
def disk_update_uki_cmd(ctx: click.Context, disk: str | None) -> None:
    """Update the UKI inside the target disk's EFI system partition."""
    cli = cli_ctx(ctx)
    update_uki(
        require_workspace(ctx).cfg,
        disk_override=disk,
        yes=cli.yes,
        non_interactive=cli.non_interactive,
    )


@utils_group.group(name="workspace")
def workspace_group() -> None:
    """Workspace initialization and bootstrapping."""


@workspace_group.command(name="init")
@click.option("--only", multiple=True, help="Clone only specified repo(s).")
@click.option("--include-bootstrap", is_flag=True, help="Also clone optional bootstrap repository.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
def workspace_init_cmd(ctx: click.Context, only: tuple[str, ...], include_bootstrap: bool) -> None:
    """Bootstrap the workspace by cloning freeside (if needed) and configured sub-repos."""
    cli = cli_ctx(ctx)
    cfg = cli.cfg
    if cfg is None:
        dest = Path.cwd() / "freeside"
        if not dest.exists():
            click.echo("--> Cloning workspace configuration into ./freeside...")
            subprocess.run(["git", "clone", "git@github.com:freeside-os/freeside.git", str(dest)], check=True)
        cfg = load_config(dest)
    setup_workspace(cfg, only=only, include_bootstrap=include_bootstrap, verbose=cli.verbose)
    if (cfg.workspace_root / "rig" / "pyproject.toml").is_file():
        subprocess.run(["uv", "sync", "--project", str(cfg.workspace_root / "rig"), "--all-groups"], check=False)


@utils_group.group(name="registry")
def registry_group() -> None:
    """Local package repository generation, signing key, and HTTP registry server."""


@registry_group.command(name="generate")
@click.option("--branch", default="main", help="Target branch name.")
@click.option("--output", "output_dir", type=click.Path(path_type=Path), default=None, help="Output repo directory (default: build/repo).")
@click.option("--no-copy", is_flag=True, help="Generate metadata without copying tarballs into objects/tgz/.")
@click.option("-v", "--verbose", is_flag=True, help="Stream full generator output.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), lock_scope="pkg", agent_allowed=True)
def registry_generate_cmd(
    ctx: click.Context,
    branch: str,
    output_dir: Path | None,
    no_copy: bool,
    verbose: bool,
) -> None:
    """Generate and sign local repository metadata from built package tarballs."""
    cli = cli_ctx(ctx)
    out_dir, pub_path = generate_local_repo(
        require_workspace(ctx).cfg,
        branch=branch,
        output_dir=output_dir,
        no_copy=no_copy,
        verbose=verbose or cli.verbose,
    )
    click.secho(f"✓ Generated signed repo at {out_dir} (pubkey: {pub_path})", fg="green")


@registry_group.command(name="serve")
@click.option("--listen", default="0.0.0.0:8080", help="Address:port to bind HTTP server on.")
@click.option("--branch", default="main", help="Target branch name.")
@click.option("--output", "output_dir", type=click.Path(path_type=Path), default=None, help="Repository storage directory (default: build/repo).")
@click.option("--admin-token", default="dev", help="Admin bearer token for non-loopback registry writes.")
@click.option("--no-generate", is_flag=True, help="Skip regenerating repo metadata if branch head already exists.")
@click.option("--no-copy", is_flag=True, help="Generate metadata without copying tarballs into objects/tgz/.")
@click.pass_context
@tool_meta(read_only=False, affected_repos=(), agent_allowed=False)
def registry_serve_cmd(
    ctx: click.Context,
    listen: str,
    branch: str,
    output_dir: Path | None,
    admin_token: str,
    no_generate: bool,
    no_copy: bool,
) -> None:
    """Generate (if needed) and serve the local signed repository over HTTP."""
    cli = cli_ctx(ctx)
    serve_local_registry(
        require_workspace(ctx).cfg,
        listen=listen,
        branch=branch,
        output_dir=output_dir,
        admin_token=admin_token,
        no_generate=no_generate,
        no_copy=no_copy,
        verbose=cli.verbose,
    )


@registry_group.command(name="pubkey")
@click.option("--path-only", is_flag=True, help="Print the .pub file path instead of its contents.")
@click.pass_context
@tool_meta(read_only=True, affected_repos=(), agent_allowed=True)
def registry_pubkey_cmd(ctx: click.Context, path_only: bool) -> None:
    """Print the dev Ed25519 signing key ID and public key (or its path)."""
    pub_path, pub_val = get_dev_pubkey(require_workspace(ctx).cfg)
    if path_only:
        click.echo(str(pub_path))
        return
    click.echo(f"Key ID:     {pub_path.stem}")
    click.echo(f"Public Key: {pub_val}")
