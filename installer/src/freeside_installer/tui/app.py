"""Freeside Installer Textual App shell."""

from __future__ import annotations

from textual.app import App, ComposeResult
from textual.widgets import Header, Footer

from freeside_installer.models import InstallationPlan
from freeside_installer.tui.theme import CYBERDECK_CSS


class FreesideInstallerApp(App):
    """Main Textual application for the Freeside installer.

    Supports two modes:
      - mode="wizard": Interactive 5-screen installation wizard.
      - mode="hydration": Jump directly to the Stage 2 hydration screen.
    """

    CSS = CYBERDECK_CSS
    TITLE = "FREESIDE OS INSTALLER"
    SUB_TITLE = "System Construct Deployment Interface v0.1.0"

    def __init__(
        self,
        *,
        mode: str = "wizard",
        plan_only: bool = False,
    ) -> None:
        super().__init__()
        self.mode = mode
        self.plan_only = plan_only
        self.plan: InstallationPlan = InstallationPlan()
        self.passphrase: str = ""
        self.result_plan: InstallationPlan | None = None

    def on_mount(self) -> None:
        if self.mode == "hydration":
            from freeside_installer.tui.screens.hydration import HydrationScreen
            self.push_screen(HydrationScreen())
        else:
            from freeside_installer.tui.screens.partitions import PartitionsScreen
            self.push_screen(PartitionsScreen())
