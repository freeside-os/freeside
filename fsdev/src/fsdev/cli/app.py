"""Click root application, CliContext, and top-level error boundary."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import click

from fsdev.config import FsdevConfig, find_workspace_root, load_config
from fsdev.workspace import Workspace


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


def cli_ctx(ctx: click.Context) -> CliContext:
    return ctx.obj["CLI"]


def require_workspace(ctx: click.Context) -> Workspace:
    cfg = cli_ctx(ctx).cfg
    if cfg is None:
        raise click.ClickException("Could not find freeside.toml in current directory or any parent.")
    return Workspace(cfg)


@click.group()
@click.option("--workspace", type=click.Path(path_type=Path), default=None, help="Path to freeside workspace root.")
@click.option("-y", "--yes", is_flag=True, help="Auto-confirm heavy rebuild steps (packages, sandbox, ISO).")
@click.option("--no-rebuild", is_flag=True, help="Skip heavy rebuild steps and proceed with existing artifacts.")
@click.option("--dry-run", is_flag=True, help="Print execution plan without running commands.")
@click.option("--non-interactive", is_flag=True, help="Never prompt; fail cleanly if confirmation is required.")
@click.option("-v", "--verbose", is_flag=True, help="Stream full build output instead of capturing.")
@click.pass_context
def main(
    ctx: click.Context,
    workspace: Path | None,
    yes: bool,
    no_rebuild: bool,
    dry_run: bool,
    non_interactive: bool,
    verbose: bool,
) -> None:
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


def _register_all() -> None:
    from fsdev.cli.commands import register_commands
    from fsdev.cli.utils import utils_group

    register_commands(main)
    main.add_command(utils_group)


_register_all()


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
