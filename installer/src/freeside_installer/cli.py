"""Freeside OS Installer CLI entry point.

Provides three operation modes:
  - Interactive TUI wizard (default or --plan-only)
  - Direct plan execution (--from-plan)
  - Post-boot hydration (--finish-install)
"""

from __future__ import annotations

import sys
from pathlib import Path

import click

from freeside_installer.guards import assert_installed_environment, assert_live_environment


@click.command()
@click.option("--plan-only", is_flag=True, help="Run TUI wizard, write plan to disk, and exit.")
@click.option(
    "--from-plan",
    type=click.Path(exists=True),
    help="Skip TUI wizard. Parse TOML plan and execute Stage 1 immediately.",
)
@click.option(
    "--finish-install",
    is_flag=True,
    help="Stage 2: Post-boot profile hydration via straylight sync.",
)
def main(plan_only: bool, from_plan: str | None, finish_install: bool) -> None:
    """Freeside OS Installation & Provisioning Terminal."""
    if finish_install and (plan_only or from_plan):
        click.echo("Error: --finish-install cannot be combined with --plan-only or --from-plan.", err=True)
        sys.exit(1)

    if finish_install:
        # Stage 2: hydration on an installed Freeside system
        from freeside_installer.usecases.stage2 import execute_stage2
        execute_stage2()
        return

    if from_plan:
        # Stage 1: direct execution from a pre-built plan
        assert_live_environment()
        from freeside_installer.plan_io import read_plan
        from freeside_installer.usecases.stage1 import execute_stage1

        plan = read_plan(Path(from_plan))
        passphrase = click.prompt("LUKS passphrase", hide_input=True)
        execute_stage1(plan, passphrase=passphrase)
        return

    # Interactive TUI wizard
    assert_live_environment()
    from freeside_installer.usecases.plan_wizard import run_wizard
    from freeside_installer.usecases.stage1 import execute_stage1

    plan = run_wizard(plan_only=plan_only)
    if plan_only or plan is None:
        return

    # User confirmed — execute Stage 1 using passphrase captured in TUI
    from freeside_installer.tui.app import FreesideInstallerApp
    execute_stage1(plan, passphrase=getattr(FreesideInstallerApp, "passphrase", ""))


if __name__ == "__main__":
    main()
