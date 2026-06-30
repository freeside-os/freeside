"""Plan wizard use case: Interactive TUI → InstallationPlan."""

from __future__ import annotations

import logging
from pathlib import Path

from freeside_installer.models import InstallationPlan

logger = logging.getLogger(__name__)

PLAN_ONLY_EXPORT_PATH = Path("/tmp/installation-plan.toml")


def run_wizard(*, plan_only: bool = False) -> InstallationPlan | None:
    """Launch the interactive TUI wizard and return the resulting plan.

    Walks the user through all wizard screens:
      1. Partition strategy selection
      2. Cryptographic interlocks (passphrase, TPM2)
      3. Identity & cowboy registration
      4. Locales & timezone
      5. Review & confirmation

    Args:
        plan_only: If True, exports plan to /tmp/installation-plan.toml
                   instead of returning it for Stage 1 execution.

    Returns:
        The validated InstallationPlan if the user confirmed execution,
        or None if the user quit or plan_only mode was used.
    """
    from freeside_installer.tui.app import FreesideInstallerApp
    from freeside_installer.plan_io import write_plan

    app = FreesideInstallerApp(mode="wizard", plan_only=plan_only)
    app.run()

    result = getattr(app, "result_plan", None)
    if result is None:
        logger.info("Wizard exited without confirmation.")
        return None

    if plan_only:
        write_plan(result, PLAN_ONLY_EXPORT_PATH)
        logger.info("Plan exported to %s", PLAN_ONLY_EXPORT_PATH)
        return None

    return result
